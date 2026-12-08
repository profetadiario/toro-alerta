"""Radar via RainViewer (plano gratuito: zoom 7, uso pessoal/educacional).

Decodifica a cor de cada pixel do esquema "Universal Blue" em dBZ, usando a
tabela oficial de cores da RainViewer (config/rainviewer_cores.csv).
"""

from __future__ import annotations

import csv
import io
import math
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from ..dominio.modelos import AmostraRadar, Coordenada, PrevisaoRadar
from ..portas import ClienteHttp
from .radar_movimento import Grade, esta_crescendo, estimar_movimento, extrapolar

URL_META = "https://api.rainviewer.com/public/weather-maps.json"
ZOOM = 7
TAM_TILE = 256
ESQUEMA_UNIVERSAL_BLUE = 2
JANELA_MOVIMENTO_PX = 60  # ~70 km em volta do ponto, em zoom 7
DESLOC_MAX_PX = 20  # em 20 min: ~70 km/h, mais rápido que as frentes daqui
INTERVALO_MOVIMENTO_S = 20 * 60
# O quadro mais novo chega com 10-20 min de atraso; nesse tempo uma célula a 40 km/h
# anda ~10 km. Por isso o radar é "adiantado" até agora antes de medir distâncias.
ATRASO_MAX_MIN = 30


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


def _codigo_cor(c: tuple[int, int, int, int]) -> int:
    return (c[0] << 24) | (c[1] << 16) | (c[2] << 8) | c[3]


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
    def __init__(self, http: ClienteHttp, caminho_paleta: Path, relogio: Callable[[], datetime] | None = None) -> None:
        self.http = http
        self.relogio = relogio or (lambda: datetime.now(UTC))
        self.paleta = carregar_paleta(caminho_paleta)
        meta = MetaDTO.model_validate(http.obter_json(URL_META))
        self.host = str(meta.host).rstrip("/")
        self.quadros = sorted(meta.radar.past, key=lambda q: q.time)
        self.quadro = self.quadros[-1] if self.quadros else None
        self._tiles: dict[tuple[str, int, int], Image.Image] = {}
        self._movimento: dict[tuple[int, int], tuple[float, float] | None] = {}
        self._grades: dict[tuple[str, int, int], Grade] = {}
        self._dbz_tiles: dict[tuple[str, int, int], Grade] = {}
        ordem = sorted(self.paleta.items(), key=lambda kv: _codigo_cor(kv[0]))
        self._cores = np.array([_codigo_cor(c) for c, _ in ordem], dtype=np.uint32)
        self._valores = np.array([v for _, v in ordem], dtype=np.float64)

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

    def _dbz_do_tile(self, tx: int, ty: int, quadro: QuadroDTO) -> Grade:
        """dBZ de cada pixel do tile (0 onde não há eco ou a cor não é da paleta)."""
        chave = (quadro.path, tx, ty)
        if chave not in self._dbz_tiles:
            rgba = np.asarray(self._tile(tx, ty, quadro), dtype=np.uint32)
            codigos = (rgba[..., 0] << 24) | (rgba[..., 1] << 16) | (rgba[..., 2] << 8) | rgba[..., 3]
            pos = np.clip(np.searchsorted(self._cores, codigos), 0, len(self._cores) - 1)
            achou = (self._cores[pos] == codigos) & (rgba[..., 3] > 0)
            self._dbz_tiles[chave] = np.where(achou & (self._valores[pos] > 0), self._valores[pos], 0.0)
        return self._dbz_tiles[chave]

    def _grade(self, quadro: QuadroDTO, x0: int, y0: int, lado: int) -> Grade:
        """dBZ dos pixels [y0, y0+lado) x [x0, x0+lado); 0 onde não há eco."""
        grade = np.zeros((lado, lado))
        for ty in range(y0 // TAM_TILE, (y0 + lado - 1) // TAM_TILE + 1):
            for tx in range(x0 // TAM_TILE, (x0 + lado - 1) // TAM_TILE + 1):
                tile = self._dbz_do_tile(tx, ty, quadro)
                ya, yb = max(y0, ty * TAM_TILE), min(y0 + lado, (ty + 1) * TAM_TILE)
                xa, xb = max(x0, tx * TAM_TILE), min(x0 + lado, (tx + 1) * TAM_TILE)
                oy, ox = ty * TAM_TILE, tx * TAM_TILE
                grade[ya - y0 : yb - y0, xa - x0 : xb - x0] = tile[ya - oy : yb - oy, xa - ox : xb - ox]
        return grade

    def _quadro_anterior(self) -> QuadroDTO | None:
        """O quadro de ~20 min antes do atual (aceita de 10 a 30 min)."""
        if self.quadro is None:
            return None
        alvo = self.quadro.time - INTERVALO_MOVIMENTO_S
        candidatos = [q for q in self.quadros if 600 <= self.quadro.time - q.time <= 1800]
        return min(candidatos, key=lambda q: abs(q.time - alvo), default=None)

    def _janela(self, quadro: QuadroDTO, gx: float, gy: float) -> tuple[Grade, int, int]:
        """Grade de ~70 km em volta do pixel (gx, gy) e o canto (x0, y0) dela."""
        x0, y0 = int(gx) - JANELA_MOVIMENTO_PX, int(gy) - JANELA_MOVIMENTO_PX
        chave = (quadro.path, x0, y0)
        if chave not in self._grades:
            self._grades[chave] = self._grade(quadro, x0, y0, 2 * JANELA_MOVIMENTO_PX + 1)
        return self._grades[chave], x0, y0

    def _velocidade(self, gx: float, gy: float) -> tuple[float, float] | None:
        """Movimento da chuva (px/min) na região do pixel; calculado uma vez por área de ~35 km."""
        assert self.quadro is not None
        chave = (int(gx) // 30, int(gy) // 30)
        if chave not in self._movimento:
            anterior = self._quadro_anterior()
            vel = None
            if anterior is not None:
                atual, _, _ = self._janela(self.quadro, gx, gy)
                antes, _, _ = self._janela(anterior, gx, gy)
                desloc = estimar_movimento(antes, atual, DESLOC_MAX_PX)
                if desloc is not None:
                    minutos = (self.quadro.time - anterior.time) / 60
                    vel = (desloc[0] / minutos, desloc[1] / minutos)
            self._movimento[chave] = vel
        return self._movimento[chave]

    def atraso_min(self) -> float:
        """Minutos entre o quadro mais novo e agora (0 a ATRASO_MAX_MIN)."""
        if self.quadro is None:
            return 0.0
        return max(0.0, min(ATRASO_MAX_MIN, (self.relogio().timestamp() - self.quadro.time) / 60))

    def _pixel_agora(self, centro: Coordenada) -> tuple[float, float]:
        """Pixel do quadro onde estava a chuva que, andando, deve estar sobre `centro` agora."""
        gx, gy = pixel_global(centro)
        vel = self._velocidade(gx, gy)
        if vel is None:
            return gx, gy
        atraso = self.atraso_min()
        return gx - vel[0] * atraso, gy - vel[1] * atraso

    def previsao(self, centro: Coordenada, dbz_moderada: int = 35, alcance_km: float = 10) -> PrevisaoRadar | None:
        """Chuva agora no ponto, quando ela deve parar (ou chegar) e se vem chuva moderada de perto."""
        if self.quadro is None:
            return None
        gx0, gy0 = pixel_global(centro)
        vel = self._velocidade(gx0, gy0)
        gx, gy = self._pixel_agora(centro)
        atual, x0, y0 = self._janela(self.quadro, gx0, gy0)
        km_por_px = 40075 * math.cos(math.radians(centro.lat)) / (2**ZOOM * TAM_TILE)
        p = extrapolar(atual, gy - y0, gx - x0, vel, dbz_moderada=dbz_moderada, alcance_px=alcance_km / km_por_px)
        anterior = self._quadro_anterior()
        if p is not None and vel is not None and p.min_ate_moderada is not None and anterior is not None:
            antes, _, _ = self._janela(anterior, gx0, gy0)
            minutos = (self.quadro.time - anterior.time) / 60
            if esta_crescendo(atual, antes, gy - y0, gx - x0, vel, minutos, p.min_ate_moderada):
                p = replace(p, crescendo=True)
        return p

    def amostrar(self, centro: Coordenada, raio_km: float, dbz_forte: int) -> AmostraRadar:
        if self.quadro is None:
            return AmostraRadar(None, None)
        try:
            gx, gy = self._pixel_agora(centro)
        except Exception:  # sem quadro anterior legível: mede no quadro como está
            gx, gy = pixel_global(centro)
        centro = coordenada_do_pixel(gx, gy)  # distâncias medidas na chuva "adiantada" até agora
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
