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
    return Acumulados(
        mm_1h=somas["mm_1h"],
        mm_3h=somas["mm_3h"],
        mm_12h=somas["mm_12h"],
        mm_24h=somas["mm_24h"],
        mm_72h=somas["mm_72h"],
        mm_7d=somas["mm_7d"],
        ultimo_dado=fim,
    )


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
        serie_incompleta=any(a.serie_incompleta for a in lista),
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


# ---------- Chuva ao vivo ----------
#
# A série horária do Cemaden só traz a hora FECHADA: a chuva das 15h às 16h aparece
# depois das 16h (em 19/12/2026, 41 mm/h apareceram 1 h depois de começar). O mapa
# do Cemaden traz também o total das últimas 24 h, atualizado a cada 10 min. Duas
# estimativas da última hora saem dele, e vale a maior entre elas e a hora fechada:
#
# A) total ao vivo menos as horas fechadas da série = chuva da hora ainda aberta;
#    só com a série completa (sem buraco), senão a chuva do buraco viraria "agora";
# B) total ao vivo agora menos o de ~1 h atrás (guardado no status.json), mais o que
#    saiu da janela de 24 h nesse tempo; funciona mesmo com buraco na série.

PARCIAL_MAX_MM_POR_MIN = 2.0  # 120 mm/h: acima disso o total ao vivo está errado


def _soma_horas(valores: dict[datetime, float], ini: datetime, fim: datetime) -> tuple[float, bool]:
    """Chuva em (ini, fim] pelas horas fechadas, proporcional à parte de cada hora; e se não faltou hora."""
    soma, completo = 0.0, True
    hora = fim.replace(minute=0, second=0, microsecond=0)
    if hora < fim:
        hora += timedelta(hours=1)
    while hora - timedelta(hours=1) < fim and hora > ini:
        de, ate = max(ini, hora - timedelta(hours=1)), min(fim, hora)
        if ate > de:
            if hora in valores:
                soma += valores[hora] * (ate - de) / timedelta(hours=1)
            else:
                completo = False
        hora -= timedelta(hours=1)
    return soma, completo


def _diferenca(
    valores: dict[datetime, float], historico: Sequence[tuple[datetime, float]], agora: datetime, total: float, alvo: timedelta
) -> float | None:
    """Estimativa B: quanto o total de 24 h subiu desde ~`alvo` atrás (corrigindo o que saiu da janela)."""
    perto = [(t, v) for t, v in historico if alvo * 0.75 <= agora - t <= alvo * 1.25]
    if not perto:
        return None
    t, antes = min(perto, key=lambda x: abs((agora - x[0]) - alvo))
    saiu, _ = _soma_horas(valores, t - timedelta(hours=24), agora - timedelta(hours=24))
    return max(0.0, total - antes + saiu)


def acumular_ao_vivo(
    serie: Sequence[tuple[datetime, float]],
    ao_vivo: tuple[datetime, float] | None,
    historico: Sequence[tuple[datetime, float]] = (),
) -> Acumulados | None:
    """Acumulados da série horária completados com o total de 24 h ao vivo (ver acima)."""
    base = acumular(serie)
    if base is None or ao_vivo is None:
        return base
    agora, total = ao_vivo
    fim = base.ultimo_dado
    if agora <= fim or agora - fim > timedelta(hours=2):
        return base  # total ao vivo mais velho que a série, ou série parada: não mistura
    valores = dict(serie)
    fechado, completo = _soma_horas(valores, agora - timedelta(hours=24), fim)
    falta = total - fechado  # chuva de 24 h que a série não mostra
    minutos = (agora - fim) / timedelta(minutes=1)
    buracos = sum(1 for h in range(24) if fim - timedelta(hours=h) not in valores)
    if falta > PARCIAL_MAX_MM_POR_MIN * (minutos + 15 + 60 * buracos):
        return base  # mais chuva do que cabe no tempo sem dado: total ao vivo com defeito

    hora_a = tres_a = None
    if completo and falta <= PARCIAL_MAX_MM_POR_MIN * (minutos + 15):
        parcial = max(0.0, falta)
        hora_a = parcial + _soma_horas(valores, agora - timedelta(hours=1), fim)[0]
        tres_a = parcial + _soma_horas(valores, agora - timedelta(hours=3), fim)[0]
    hora_b = _diferenca(valores, historico, agora, total, timedelta(hours=1))
    tres_b = _diferenca(valores, historico, agora, total, timedelta(hours=3))

    mm_1h = max(v for v in (base.mm_1h, hora_a, hora_b) if v is not None)
    mm_3h = max(v for v in (base.mm_3h, tres_a, tres_b, mm_1h) if v is not None)
    mm_24h = max(base.mm_24h, total, mm_3h)
    mm_72h = max(base.mm_72h, mm_24h)
    return Acumulados(
        mm_1h=round(mm_1h, 1),
        mm_3h=round(mm_3h, 1),
        mm_12h=round(max(base.mm_12h or 0.0, mm_3h), 1),
        mm_24h=round(mm_24h, 1),
        mm_72h=round(mm_72h, 1),
        mm_7d=round(max(base.mm_7d, mm_72h), 1),
        ultimo_dado=agora,
        serie_incompleta=not completo and falta > 0.5,
    )


def guardar_historico(
    historico: Sequence[tuple[datetime, float]], ao_vivo: tuple[datetime, float] | None, horas: float = 3.5
) -> tuple[tuple[datetime, float], ...]:
    """Últimas leituras do total ao vivo (para a estimativa B da próxima rodada)."""
    if ao_vivo is None:
        return tuple(historico)
    agora = ao_vivo[0]
    velhas = [(t, v) for t, v in historico if timedelta(0) < agora - t <= timedelta(hours=horas)]
    return (*sorted(velhas), ao_vivo)
