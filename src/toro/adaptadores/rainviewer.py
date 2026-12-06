"""Radar via RainViewer (plano gratuito: zoom 7, uso pessoal/educacional).

Decodifica a cor de cada pixel do esquema "Universal Blue" em dBZ, usando a
tabela oficial de cores da RainViewer (config/rainviewer_cores.csv).
"""

from __future__ import annotations

import csv
import io
import math
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from ..dominio.modelos import AmostraRadar, Coordenada, PrevisaoRadar
from ..portas import ClienteHttp
from .radar_movimento import Grade, estimar_movimento, extrapolar

URL_META = "https://api.rainviewer.com/public/weather-maps.json"
ZOOM = 7
TAM_TILE = 256
ESQUEMA_UNIVERSAL_BLUE = 2
JANELA_MOVIMENTO_PX = 60  # ~70 km em volta do ponto, em zoom 7
DESLOC_MAX_PX = 20  # em 20 min: ~70 km/h, mais rápido que as frentes daqui
INTERVALO_MOVIMENTO_S = 20 * 60


class QuadroDTO(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    time: int = Field(gt=1_500_000_000)
    path: str = Field(pattern=r"^/v2/radar/[A-Za-z0-9_-]+$")


class RadarDTO(BaseModel):
    model_config = ConfigDict(extra="ignore")
    past: list[QuadroDTO] = Field(default_factory=list)


class MetaDTO(BaseModel):
    model_config = ConfigDict(extra="ignore")
    host: HttpUrl
    radar: RadarDTO


def carregar_paleta(caminho: Path, esquema: str = "Universal Blue") -> dict[tuple[int, int, int, int], int]:
    with caminho.open(newline="") as f:
        linhas = list(csv.reader(f))
    col = linhas[0].index(esquema)
    paleta: dict[tuple[int, int, int, int], int] = {}
    for linha in linhas[1:]:
        hexa = linha[col].lstrip("#")
        if len(hexa) != 8 or hexa.endswith("00"):
            continue
        paleta[(int(hexa[0:2], 16), int(hexa[2:4], 16), int(hexa[4:6], 16), int(hexa[6:8], 16))] = int(linha[0])
    if not paleta:
        raise ValueError(f"paleta '{esquema}' vazia em {caminho}")
    return paleta


def pixel_global(c: Coordenada) -> tuple[float, float]:
    n = 2**ZOOM * TAM_TILE
    x = (c.lon + 180) / 360 * n
    lat = math.radians(c.lat)
    y = (1 - math.log(math.tan(lat) + 1 / math.cos(lat)) / math.pi) / 2 * n
    return x, y


def coordenada_do_pixel(px: float, py: float) -> Coordenada:
    n = 2**ZOOM * TAM_TILE
    lon = px / n * 360 - 180
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * py / n))))
    return Coordenada(lat, lon)


class RadarRainViewer:
    def __init__(self, http: ClienteHttp, caminho_paleta: Path) -> None:
        self.http = http
        self.paleta = carregar_paleta(caminho_paleta)
        meta = MetaDTO.model_validate(http.obter_json(URL_META))
        self.host = str(meta.host).rstrip("/")
        self.quadros = sorted(meta.radar.past, key=lambda q: q.time)
        self.quadro = self.quadros[-1] if self.quadros else None
        self._tiles: dict[tuple[str, int, int], Image.Image] = {}
        self._movimento: dict[tuple[int, int], tuple[float, float] | None] = {}

    @property
    def horario(self) -> datetime | None:
        return datetime.fromtimestamp(self.quadro.time, UTC) if self.quadro else None

    def _tile(self, tx: int, ty: int, quadro: QuadroDTO | None = None) -> Image.Image:
        q = quadro or self.quadro
        assert q is not None
        if (q.path, tx, ty) not in self._tiles:
            url = f"{self.host}{q.path}/{TAM_TILE}/{ZOOM}/{tx}/{ty}/{ESQUEMA_UNIVERSAL_BLUE}/0_0.png"
            img = Image.open(io.BytesIO(self.http.obter_bytes(url))).convert("RGBA")
            if img.size != (TAM_TILE, TAM_TILE):
                raise ValueError(f"tile com tamanho inesperado: {img.size}")
            self._tiles[(q.path, tx, ty)] = img
        return self._tiles[(q.path, tx, ty)]

    def _dbz(self, cor: object) -> int | None:
        if isinstance(cor, tuple) and len(cor) == 4 and cor[3]:
            return self.paleta.get((cor[0], cor[1], cor[2], cor[3]))
        return None

    def _grade(self, quadro: QuadroDTO, x0: int, y0: int, lado: int) -> Grade:
        """dBZ dos pixels [y0, y0+lado) x [x0, x0+lado); 0 onde não há eco."""
        grade = np.zeros((lado, lado))
        for ty in range(y0 // TAM_TILE, (y0 + lado - 1) // TAM_TILE + 1):
            for tx in range(x0 // TAM_TILE, (x0 + lado - 1) // TAM_TILE + 1):
                img = self._tile(tx, ty, quadro)
                for py in range(max(y0, ty * TAM_TILE), min(y0 + lado, (ty + 1) * TAM_TILE)):
                    for px in range(max(x0, tx * TAM_TILE), min(x0 + lado, (tx + 1) * TAM_TILE)):
                        dbz = self._dbz(img.getpixel((px % TAM_TILE, py % TAM_TILE)))
                        if dbz is not None and dbz > 0:
                            grade[py - y0, px - x0] = dbz
        return grade

    def _quadro_anterior(self) -> QuadroDTO | None:
        """O quadro de ~20 min antes do atual (aceita de 10 a 30 min)."""
        if self.quadro is None:
            return None
        alvo = self.quadro.time - INTERVALO_MOVIMENTO_S
        candidatos = [q for q in self.quadros if 600 <= self.quadro.time - q.time <= 1800]
        return min(candidatos, key=lambda q: abs(q.time - alvo), default=None)

    def previsao(self, centro: Coordenada) -> PrevisaoRadar | None:
        """Chuva agora no ponto e quando ela deve parar (ou chegar), pelo movimento recente."""
        if self.quadro is None:
            return None
        gx, gy = pixel_global(centro)
        lado = 2 * JANELA_MOVIMENTO_PX + 1
        x0, y0 = int(gx) - JANELA_MOVIMENTO_PX, int(gy) - JANELA_MOVIMENTO_PX
        atual = self._grade(self.quadro, x0, y0, lado)
        # o movimento é regional: calcula uma vez por área de ~35 km e reaproveita
        chave = (int(gx) // 30, int(gy) // 30)
        if chave not in self._movimento:
            anterior = self._quadro_anterior()
            vel = None
            if anterior is not None:
                desloc = estimar_movimento(self._grade(anterior, x0, y0, lado), atual, DESLOC_MAX_PX)
                if desloc is not None:
                    minutos = (self.quadro.time - anterior.time) / 60
                    vel = (desloc[0] / minutos, desloc[1] / minutos)
            self._movimento[chave] = vel
        return extrapolar(atual, gy - y0, gx - x0, self._movimento[chave])

    def amostrar(self, centro: Coordenada, raio_km: float, dbz_forte: int) -> AmostraRadar:
        if self.quadro is None:
            return AmostraRadar(None, None)
        gx, gy = pixel_global(centro)
        km_por_px = 40075 * math.cos(math.radians(centro.lat)) / (2**ZOOM * TAM_TILE)
        r = int(raio_km / km_por_px) + 1
        maior: int | None = None
        km_forte: float | None = None
        for dx in range(-r, r + 1):
            for dy in range(-r, r + 1):
                px, py = int(gx) + dx, int(gy) + dy
                d = centro.distancia_km(coordenada_do_pixel(px + 0.5, py + 0.5))
                if d > raio_km:
                    continue
                dbz = self._dbz(self._tile(px // TAM_TILE, py // TAM_TILE).getpixel((px % TAM_TILE, py % TAM_TILE)))
                if dbz is None:
                    continue
                maior = dbz if maior is None else max(maior, dbz)
                if dbz >= dbz_forte and (km_forte is None or d < km_forte):
                    km_forte = round(d, 1)
        return AmostraRadar(maior, km_forte)
