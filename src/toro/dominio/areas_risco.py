"""Áreas de risco mapeadas pela Defesa Civil: geológicas (deslizamento) e hidrológicas (inundação).

São polígonos com grau de risco R1 (baixo) a R4 (muito alto). A base fica em
`config/areas_risco/` e é carregada por `config.py`; aqui só há a regra pura:
"este ponto cai em qual área?".
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from itertools import pairwise

from .modelos import Coordenada, ErroDominio

# Um anel é uma lista fechada de (lon, lat), como no GeoJSON.
Anel = tuple[tuple[float, float], ...]
# Um polígono é o anel externo seguido dos buracos.
Poligono = tuple[Anel, ...]


class Frente(StrEnum):
    GEOLOGICA = "geologica"  # deslizamento, escorregamento, queda de blocos
    HIDROLOGICA = "hidrologica"  # inundação, alagamento, enxurrada


class GrauRisco(IntEnum):
    R1 = 1  # baixo
    R2 = 2  # médio
    R3 = 3  # alto
    R4 = 4  # muito alto

    @classmethod
    def de_texto(cls, texto: str) -> GrauRisco:
        """Aceita "R3", "r3", "3", "Risco R3"; erra em qualquer outra coisa."""
        digitos = [c for c in texto if c.isdigit()]
        if len(digitos) != 1 or not 1 <= int(digitos[0]) <= 4:
            raise ErroDominio(f"grau de risco inválido: {texto!r}")
        return cls(int(digitos[0]))


def _dentro_do_anel(lon: float, lat: float, anel: Anel) -> bool:
    """Ray casting (par-ímpar). Plano lon/lat basta na escala de um bairro."""
    dentro = False
    j = len(anel) - 1
    for i in range(len(anel)):
        xi, yi = anel[i]
        xj, yj = anel[j]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            dentro = not dentro
        j = i
    return dentro


@dataclass(frozen=True, slots=True)
class AreaRisco:
    id: str
    frente: Frente
    grau: GrauRisco
    processo: str
    bairro: str
    setor: str
    poligonos: tuple[Poligono, ...]
    populacao: int | None = None
    caixa: tuple[float, float, float, float] = field(init=False)  # oeste, sul, leste, norte

    def __post_init__(self) -> None:
        if not self.id:
            raise ErroDominio("área de risco sem id")
        if not self.poligonos or any(not p or len(p[0]) < 4 for p in self.poligonos):
            raise ErroDominio(f"área {self.id}: polígono precisa de ao menos 3 vértices")
        pontos = [v for p in self.poligonos for v in p[0]]
        if not all(math.isfinite(x) and math.isfinite(y) and -180 <= x <= 180 and -90 <= y <= 90 for x, y in pontos):
            raise ErroDominio(f"área {self.id}: coordenada fora do intervalo")
        xs = [x for x, _ in pontos]
        ys = [y for _, y in pontos]
        object.__setattr__(self, "caixa", (min(xs), min(ys), max(xs), max(ys)))

    def contem(self, ponto: Coordenada) -> bool:
        oeste, sul, leste, norte = self.caixa
        if not (oeste <= ponto.lon <= leste and sul <= ponto.lat <= norte):
            return False
        for poligono in self.poligonos:
            externo, *buracos = poligono
            if _dentro_do_anel(ponto.lon, ponto.lat, externo) and not any(_dentro_do_anel(ponto.lon, ponto.lat, b) for b in buracos):
                return True
        return False

    @property
    def queda_de_blocos(self) -> bool:
        """Queda, rolamento ou tombamento de blocos de rocha (não escorregamento de solo)."""
        return self.frente is Frente.GEOLOGICA and "bloco" in self.processo.lower()

    def distancia_km(self, ponto: Coordenada) -> float:
        """0 dentro da área; fora, distância aproximada até a borda externa mais próxima."""
        if self.contem(ponto):
            return 0.0
        kx = 111.32 * math.cos(math.radians(ponto.lat))
        ky = 110.57
        melhor = math.inf
        for poligono in self.poligonos:
            externo = poligono[0]
            for (x1, y1), (x2, y2) in pairwise(externo):
                ax, ay = (x1 - ponto.lon) * kx, (y1 - ponto.lat) * ky
                bx, by = (x2 - ponto.lon) * kx, (y2 - ponto.lat) * ky
                dx, dy = bx - ax, by - ay
                comp2 = dx * dx + dy * dy
                t = 0.0 if comp2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / comp2))
                melhor = min(melhor, math.hypot(ax + t * dx, ay + t * dy))
        return melhor


def areas_no_ponto(
    ponto: Coordenada,
    areas: tuple[AreaRisco, ...],
    frente: Frente | None = None,
    grau_minimo: GrauRisco = GrauRisco.R1,
    margem_blocos_km: float = 0.0,
) -> tuple[AreaRisco, ...]:
    """Áreas que contêm o ponto, da mais grave para a menos grave.

    Áreas de queda de blocos também valem para quem está a até `margem_blocos_km`
    da borda: o polígono marca a encosta, e a pedra rola até o pé dela.
    """

    def alcanca(a: AreaRisco) -> bool:
        if a.contem(ponto):
            return True
        return margem_blocos_km > 0 and a.queda_de_blocos and a.distancia_km(ponto) <= margem_blocos_km

    achadas = [a for a in areas if (frente is None or a.frente is frente) and a.grau >= grau_minimo and alcanca(a)]
    return tuple(sorted(achadas, key=lambda a: (-a.grau, a.id)))
