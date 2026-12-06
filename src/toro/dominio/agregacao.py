"""Cálculos sobre séries e conjuntos de estações (puros)."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import datetime, timedelta
from itertools import pairwise

from .modelos import Acumulados, Coordenada, ErroDominio, LeituraPluviometro

JANELAS_H = {"mm_1h": 1, "mm_3h": 3, "mm_12h": 12, "mm_24h": 24, "mm_72h": 72, "mm_7d": 168}


def acumular(serie: Sequence[tuple[datetime, float]]) -> Acumulados | None:
    """Soma janelas móveis terminando no último dado da série.

    `serie` = [(fim_da_hora_utc, mm)], uma entrada por hora com dado.
    """
    if not serie:
        return None
    ordenada = sorted(serie, key=lambda x: x[0])
    for t, v in ordenada:
        if t.tzinfo is None:
            raise ErroDominio("horário sem fuso na série")
        if v < 0:
            raise ErroDominio(f"chuva negativa em {t}: {v}")
    fim = ordenada[-1][0]
    somas = {}
    for campo, h in JANELAS_H.items():
        inicio = fim - timedelta(hours=h)
        somas[campo] = round(sum(v for t, v in ordenada if inicio < t <= fim), 1)
    return Acumulados(ultimo_dado=fim, **somas)


def combinar_pior(acumulados: Iterable[Acumulados]) -> Acumulados | None:
    """Junta estações vizinhas pegando o maior valor de cada janela (conservador)."""
    lista = list(acumulados)
    if not lista:
        return None
    return Acumulados(
        mm_1h=max(a.mm_1h for a in lista),
        mm_3h=max(a.mm_3h for a in lista),
        mm_12h=max((a.mm_12h for a in lista if a.mm_12h is not None), default=None),
        mm_24h=max(a.mm_24h for a in lista),
        mm_72h=max(a.mm_72h for a in lista),
        mm_7d=max(a.mm_7d for a in lista),
        ultimo_dado=max(a.ultimo_dado for a in lista),
    )


def estacoes_proximas(
    ponto: Coordenada,
    leituras: Iterable[LeituraPluviometro],
    agora: datetime,
    raio_km: float,
    tolerancia_min: int,
) -> list[LeituraPluviometro]:
    """Estações com dado recente dentro do raio; se nenhuma, a mais próxima com dado recente."""
    validas = [lt for lt in leituras if lt.recente(agora, tolerancia_min)]
    dentro = [lt for lt in validas if ponto.distancia_km(lt.estacao.posicao) <= raio_km]
    if dentro:
        return dentro
    if validas:
        return [min(validas, key=lambda lt: ponto.distancia_km(lt.estacao.posicao))]
    return []


def distancia_ate_linha_km(ponto: Coordenada, linha: Sequence[Coordenada]) -> float:
    """Distância aproximada de um ponto a uma polilinha (projeção local equiretangular)."""
    if len(linha) < 2:
        raise ErroDominio("a linha precisa de ao menos 2 pontos")
    import math

    kx = 111.32 * math.cos(math.radians(ponto.lat))
    ky = 110.57

    def xy(c: Coordenada) -> tuple[float, float]:
        return ((c.lon - ponto.lon) * kx, (c.lat - ponto.lat) * ky)

    melhor = float("inf")
    for a, b in pairwise(linha):
        (ax, ay), (bx, by) = xy(a), xy(b)
        dx, dy = bx - ax, by - ay
        comp2 = dx * dx + dy * dy
        t = 0.0 if comp2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / comp2))
        px, py = ax + t * dx, ay + t * dy
        melhor = min(melhor, math.hypot(px, py))
    return melhor
