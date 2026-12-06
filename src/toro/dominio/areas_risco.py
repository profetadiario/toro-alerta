"""Áreas de risco mapeadas pela Defesa Civil: geológicas (deslizamento) e hidrológicas (inundação).

São polígonos com grau de risco R1 (baixo) a R4 (muito alto). A base fica em
`config/areas_risco/` e é carregada por `config.py`; aqui só há a regra pura:
"este ponto cai em qual área?".
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum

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


def areas_no_ponto(
    ponto: Coordenada,
    areas: tuple[AreaRisco, ...],
    frente: Frente | None = None,
    grau_minimo: GrauRisco = GrauRisco.R1,
) -> tuple[AreaRisco, ...]:
    """Áreas que contêm o ponto, da mais grave para a menos grave."""
    achadas = [a for a in areas if (frente is None or a.frente is frente) and a.grau >= grau_minimo and a.contem(ponto)]
    return tuple(sorted(achadas, key=lambda a: (-a.grau, a.id)))
