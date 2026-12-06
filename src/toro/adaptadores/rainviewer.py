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

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from ..dominio.modelos import AmostraRadar, Coordenada
from ..portas import ClienteHttp

URL_META = "https://api.rainviewer.com/public/weather-maps.json"
ZOOM = 7
TAM_TILE = 256
ESQUEMA_UNIVERSAL_BLUE = 2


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
        self.quadro = meta.radar.past[-1] if meta.radar.past else None
        self._tiles: dict[tuple[int, int], Image.Image] = {}

    @property
    def horario(self) -> datetime | None:
        return datetime.fromtimestamp(self.quadro.time, UTC) if self.quadro else None

    def _tile(self, tx: int, ty: int) -> Image.Image:
        if (tx, ty) not in self._tiles:
            assert self.quadro is not None
            url = f"{self.host}{self.quadro.path}/{TAM_TILE}/{ZOOM}/{tx}/{ty}/{ESQUEMA_UNIVERSAL_BLUE}/0_0.png"
            img = Image.open(io.BytesIO(self.http.obter_bytes(url))).convert("RGBA")
            if img.size != (TAM_TILE, TAM_TILE):
                raise ValueError(f"tile com tamanho inesperado: {img.size}")
            self._tiles[(tx, ty)] = img
        return self._tiles[(tx, ty)]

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
                cor = self._tile(px // TAM_TILE, py // TAM_TILE).getpixel((px % TAM_TILE, py % TAM_TILE))
                dbz = self.paleta.get((cor[0], cor[1], cor[2], cor[3])) if isinstance(cor, tuple) and len(cor) == 4 and cor[3] else None
                if dbz is None:
                    continue
                maior = dbz if maior is None else max(maior, dbz)
                if dbz >= dbz_forte and (km_forte is None or d < km_forte):
                    km_forte = round(d, 1)
        return AmostraRadar(maior, km_forte)
