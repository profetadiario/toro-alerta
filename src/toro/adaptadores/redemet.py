"""Radar via REDEMET (Aeronáutica): radar de Pico do Couto (Petrópolis), ~80 km de JF.

Reserva da RainViewer (ver aplicacao/radar_reserva.py). A API dá, a cada ~20 min,
uma imagem MaxCAPPI de 400x400 px cobrindo 400 km em volta do radar (~2 km/px),
com os limites lat/lon. A imagem é feita para sobrepor um mapa web (Mercator):
linear na longitude e na coordenada Mercator da latitude. Conferido contra a
RainViewer: assim casa sem deslocamento; linear na latitude erra ~3 px (6 km).

A REDEMET não publica a escala de cores. A tabela config/redemet_cores.csv foi
calibrada em 21/12/2026 casando 12 quadros com a RainViewer no mesmo horário
(mesmos quantis, 20 a 200 km do radar). Assim os limites de dBZ do bot, ajustados
na RainViewer, valem igual aqui. Cor fora da tabela: a mais parecida; rosa/roxo
(acima do vermelho escuro, que não apareceu na calibração) conta como DBZ_TOPO.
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

URL = "https://api-redemet.decea.mil.br/produtos/radar/maxcappi"
AREA_PICO_DO_COUTO = "pc"
# A API conta "anima" em vagas de ~20 min que terminam no futuro e repete o último
# quadro nas vagas vazias; 6 vagas trazem com folga o atual e o de ~20 min antes.
QUADROS = 6
DBZ_TOPO = 60
DESLOC_MAX_PX = 12  # ~24 km em 20 min: ~70 km/h
JANELA_MOVIMENTO_PX = 35  # ~70 km em volta do ponto
ATRASO_MAX_MIN = 30


class QuadroRedemet(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)
    path: HttpUrl
    data: str = Field(pattern=r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
    lat_min: float = Field(ge=-90, le=90)
    lat_max: float = Field(ge=-90, le=90)
    lon_min: float = Field(ge=-180, le=180)
    lon_max: float = Field(ge=-180, le=180)

    @property
    def horario(self) -> datetime:
        return datetime.strptime(self.data, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC)


def _mercator(lat: float) -> float:
    return math.log(math.tan(math.pi / 4 + math.radians(lat) / 2))


def _lat_mercator(y: float) -> float:
    return math.degrees(2 * math.atan(math.exp(y)) - math.pi / 2)


def carregar_paleta(caminho: Path) -> dict[tuple[int, int, int], int]:
    with caminho.open(newline="") as f:
        paleta = {(int(lin["r"]), int(lin["g"]), int(lin["b"])): int(lin["dbz"]) for lin in csv.DictReader(f)}
    if not paleta:
        raise ValueError(f"paleta vazia em {caminho}")
    return paleta


def _quadros(resposta: object) -> list[QuadroRedemet]:
    if not isinstance(resposta, dict) or not isinstance(resposta.get("data"), dict):
        raise ValueError("resposta da REDEMET sem 'data'")
    vistos: dict[str, QuadroRedemet] = {}
    for grupo in resposta["data"].get("radar") or []:
        for item in grupo or []:
            q = QuadroRedemet.model_validate(item)
            vistos[str(q.path)] = q
    return sorted(vistos.values(), key=lambda q: q.horario)


class RadarRedemet:
    def __init__(
        self,
        http: ClienteHttp,
        chave: str,
        caminho_paleta: Path,
        relogio: Callable[[], datetime] | None = None,
        area: str = AREA_PICO_DO_COUTO,
    ) -> None:
        if not chave:
            raise ValueError("sem chave da REDEMET (REDEMET_API_KEY)")
        self.http = http
        self.relogio = relogio or (lambda: datetime.now(UTC))
        self.paleta = carregar_paleta(caminho_paleta)
        self._cores = np.array(list(self.paleta), dtype=np.int32)
        self._valores = np.array(list(self.paleta.values()), dtype=np.float64)
        resposta = http.obter_json(URL, {"area": area, "anima": QUADROS}, cabecalhos={"X-Api-Key": chave})
        self.quadros = _quadros(resposta)
        self.quadro = self.quadros[-1] if self.quadros else None
        self._grades: dict[str, Grade] = {}
        self._movimento: dict[tuple[int, int], tuple[float, float] | None] = {}

    @property
    def horario(self) -> datetime | None:
        return self.quadro.horario if self.quadro else None

    # ---------- imagem -> dBZ ----------

    def _decodificar(self, rgba: np.ndarray) -> Grade:
        alt, larg = rgba.shape[:2]
        rgb = rgba[..., :3].reshape(-1, 3).astype(np.int32)
        com_eco = rgba[..., 3].reshape(-1) > 0
        saida = np.zeros(alt * larg)
        if com_eco.any():
            cores = rgb[com_eco]
            unicas, inverso = np.unique(cores, axis=0, return_inverse=True)
            valores = np.array([self._dbz_da_cor((int(c[0]), int(c[1]), int(c[2]))) for c in unicas])
            saida[com_eco] = valores[inverso.reshape(-1)]
        return saida.reshape(alt, larg)

    def _dbz_da_cor(self, cor: tuple[int, int, int]) -> float:
        exato = self.paleta.get(cor)
        if exato is not None:
            return float(exato)
        r, _, b = cor
        if r > 150 and b > 150:  # rosa, roxo, branco: acima do vermelho
            return float(DBZ_TOPO)
        dist = ((self._cores - np.array(cor)) ** 2).sum(axis=1)
        return float(self._valores[int(dist.argmin())])

    def _grade(self, quadro: QuadroRedemet) -> Grade:
        chave = str(quadro.path)
        if chave not in self._grades:
            img = Image.open(io.BytesIO(self.http.obter_bytes(chave))).convert("RGBA")
            self._grades[chave] = self._decodificar(np.asarray(img))
        return self._grades[chave]

    # ---------- geometria ----------

    def _pixel(self, quadro: QuadroRedemet, c: Coordenada) -> tuple[float, float]:
        """(x, y) contínuos na imagem: pixel inteiro i cobre [i, i+1)."""
        alt, larg = self._grade(quadro).shape
        x = (c.lon - quadro.lon_min) / (quadro.lon_max - quadro.lon_min) * larg
        topo, base = _mercator(quadro.lat_max), _mercator(quadro.lat_min)
        y = (topo - _mercator(c.lat)) / (topo - base) * alt
        return x, y

    def _coordenada(self, quadro: QuadroRedemet, x: float, y: float) -> Coordenada:
        alt, larg = self._grade(quadro).shape
        lon = quadro.lon_min + x / larg * (quadro.lon_max - quadro.lon_min)
        topo, base = _mercator(quadro.lat_max), _mercator(quadro.lat_min)
        return Coordenada(_lat_mercator(topo - y / alt * (topo - base)), lon)

    def _km_por_px(self, quadro: QuadroRedemet) -> float:
        alt, larg = self._grade(quadro).shape
        lat_c = (quadro.lat_min + quadro.lat_max) / 2
        kx = (quadro.lon_max - quadro.lon_min) / int(larg) * 111.32 * math.cos(math.radians(lat_c))
        ky = (quadro.lat_max - quadro.lat_min) / int(alt) * 111.32
        return float((kx + ky) / 2)

    # ---------- movimento ----------

    def _quadro_anterior(self) -> QuadroRedemet | None:
        """O quadro de 10 a 30 min antes do atual (a REDEMET solta um a cada ~20 min)."""
        if self.quadro is None:
            return None
        atual = self.quadro.horario
        candidatos = [q for q in self.quadros if 600 <= (atual - q.horario).total_seconds() <= 1800]
        return max(candidatos, key=lambda q: q.horario, default=None)

    def _janela(self, quadro: QuadroRedemet, x: float, y: float) -> tuple[Grade, int, int]:
        grade = self._grade(quadro)
        lado = 2 * JANELA_MOVIMENTO_PX + 1
        x0, y0 = int(x) - JANELA_MOVIMENTO_PX, int(y) - JANELA_MOVIMENTO_PX
        janela = np.zeros((lado, lado))
        alt, larg = grade.shape
        ya, yb, xa, xb = max(0, y0), min(alt, y0 + lado), max(0, x0), min(larg, x0 + lado)
        if ya < yb and xa < xb:
            janela[ya - y0 : yb - y0, xa - x0 : xb - x0] = grade[ya:yb, xa:xb]
        return janela, x0, y0

    def _velocidade(self, x: float, y: float) -> tuple[float, float] | None:
        """Movimento da chuva (px/min) na região do pixel."""
        assert self.quadro is not None
        chave = (int(x) // 15, int(y) // 15)
        if chave not in self._movimento:
            anterior = self._quadro_anterior()
            vel = None
            if anterior is not None:
                atual, _, _ = self._janela(self.quadro, x, y)
                antes, _, _ = self._janela(anterior, x, y)
                desloc = estimar_movimento(antes, atual, DESLOC_MAX_PX)
                if desloc is not None:
                    minutos = (self.quadro.horario - anterior.horario).total_seconds() / 60
                    vel = (desloc[0] / minutos, desloc[1] / minutos)
            self._movimento[chave] = vel
        return self._movimento[chave]

    def atraso_min(self) -> float:
        if self.quadro is None:
            return 0.0
        return max(0.0, min(ATRASO_MAX_MIN, (self.relogio() - self.quadro.horario).total_seconds() / 60))

    def _pixel_agora(self, centro: Coordenada) -> tuple[float, float]:
        assert self.quadro is not None
        x, y = self._pixel(self.quadro, centro)
        vel = self._velocidade(x, y)
        if vel is None:
            return x, y
        atraso = self.atraso_min()
        return x - vel[0] * atraso, y - vel[1] * atraso

    # ---------- FonteRadar ----------

    def amostrar(self, centro: Coordenada, raio_km: float, dbz_forte: int) -> AmostraRadar:
        if self.quadro is None:
            return AmostraRadar(None, None)
        q = self.quadro
        grade = self._grade(q)
        try:
            x, y = self._pixel_agora(centro)
        except Exception:  # sem movimento legível: mede no quadro como está
            x, y = self._pixel(q, centro)
        centro = self._coordenada(q, x, y)
        r = int(raio_km / self._km_por_px(q)) + 1
        alt, larg = grade.shape
        maior: int | None = None
        km_forte: float | None = None
        for py in range(int(y) - r, int(y) + r + 1):
            for px in range(int(x) - r, int(x) + r + 1):
                if not (0 <= py < alt and 0 <= px < larg):
                    continue
                d = centro.distancia_km(self._coordenada(q, px + 0.5, py + 0.5))
                if d > raio_km:
                    continue
                dbz = int(grade[py, px])
                if dbz <= 0:
                    continue
                maior = dbz if maior is None else max(maior, dbz)
                if dbz >= dbz_forte and (km_forte is None or d < km_forte):
                    km_forte = round(d, 1)
        return AmostraRadar(maior, km_forte)

    def previsao(self, centro: Coordenada, dbz_moderada: int = 35, alcance_km: float = 10) -> PrevisaoRadar | None:
        if self.quadro is None:
            return None
        x0p, y0p = self._pixel(self.quadro, centro)
        vel = self._velocidade(x0p, y0p)
        x, y = self._pixel_agora(centro)
        atual, x0, y0 = self._janela(self.quadro, x0p, y0p)
        km_px = self._km_por_px(self.quadro)
        # raio 1 px aqui (~2 km) equivale ao raio 2 px da RainViewer (~1,1 km/px)
        p = extrapolar(atual, y - y0, x - x0, vel, raio_px=1, dbz_moderada=dbz_moderada, alcance_px=alcance_km / km_px)
        anterior = self._quadro_anterior()
        if p is not None and vel is not None and p.min_ate_moderada is not None and anterior is not None:
            antes, _, _ = self._janela(anterior, x0p, y0p)
            minutos = (self.quadro.horario - anterior.horario).total_seconds() / 60
            if esta_crescendo(atual, antes, y - y0, x - x0, vel, minutos, p.min_ate_moderada):
                p = replace(p, crescendo=True)
        return p
