"""Regras dos trajetos: amostrar a rota, achar as janelas da viagem e ler a previsão.

Tudo puro (sem rede nem relógio): quem chama passa o "agora" já no fuso local
e a previsão por hora já coletada para cada ponto da rota.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from enum import IntEnum, StrEnum
from itertools import pairwise

from .agregacao import distancia_ate_linha_km
from .modelos import Avaliacao, Coordenada, ErroDominio, PontoAlagamento, Trajeto

FOLGA = timedelta(minutes=15)  # começa a olhar um pouco antes da saída e termina um pouco depois da chegada
HORA = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class RotaEncontrada:
    pontos: tuple[Coordenada, ...]
    distancia_km: float
    duracao_min: int

    def __post_init__(self) -> None:
        if len(self.pontos) < 2:
            raise ErroDominio("rota sem pontos suficientes")


@dataclass(frozen=True, slots=True)
class HoraPrevista:
    """Previsão para a hora que começa em `inicio` (com fuso)."""

    inicio: datetime
    mm: float
    probabilidade: int | None

    def __post_init__(self) -> None:
        if self.inicio.tzinfo is None:
            raise ErroDominio("hora prevista sem fuso")
        if not (math.isfinite(self.mm) and 0 <= self.mm <= 300):
            raise ErroDominio(f"chuva prevista inválida: {self.mm}")
        if self.probabilidade is not None and not 0 <= self.probabilidade <= 100:
            raise ErroDominio(f"probabilidade inválida: {self.probabilidade}")


class TipoJanela(StrEnum):
    AGORA = "agora"
    IDA = "ida"
    VOLTA = "volta"


@dataclass(frozen=True, slots=True)
class Janela:
    tipo: TipoJanela
    inicio: datetime
    fim: datetime
    partida: datetime  # horário de saída (sem a folga)


class Intensidade(IntEnum):
    SECO = 0
    FRACA = 1
    MODERADA = 2
    FORTE = 3


@dataclass(frozen=True, slots=True)
class ChuvaNaJanela:
    janela: Janela
    mm_max: float  # maior chuva prevista numa hora, em qualquer ponto do caminho
    probabilidade_max: int | None
    pico: datetime | None  # hora em que a chuva prevista é maior
    fracao_do_caminho: float | None  # 0 = saída, 1 = chegada (no sentido da viagem)
    sem_dado: bool = False

    @property
    def intensidade(self) -> Intensidade:
        if self.sem_dado:
            return Intensidade.SECO
        prob = self.probabilidade_max or 0
        if self.mm_max >= 8:
            return Intensidade.FORTE
        if self.mm_max >= 2.5:
            return Intensidade.MODERADA
        if self.mm_max >= 0.3 or prob >= 40:
            return Intensidade.FRACA
        return Intensidade.SECO


@dataclass(frozen=True, slots=True)
class RespostaTrajeto:
    trajeto: Trajeto
    agora: datetime  # no fuso local
    chuvas: tuple[ChuvaNaJanela, ...]  # vazio se a previsão falhou
    previsao_falhou: bool
    situacao_atual: Avaliacao | None  # pior ponto do caminho agora (None se tudo normal ou sem dado)
    pontos_alagamento: tuple[PontoAlagamento, ...]


# ---------------- Rota ----------------


def _comprimentos(pontos: Sequence[Coordenada]) -> list[float]:
    acumulado = [0.0]
    for a, b in pairwise(pontos):
        acumulado.append(acumulado[-1] + a.distancia_km(b))
    return acumulado


def amostrar_rota(pontos: Sequence[Coordenada], max_pontos: int = Trajeto.LIMITE_PONTOS, passo_km: float = 0.8) -> tuple[Coordenada, ...]:
    """Escolhe pontos igualmente espaçados ao longo da linha (saída e chegada sempre inclusas).

    A previsão tem resolução de alguns km, então não adianta amostrar mais fino
    que ~1 km; e o limite de pontos mantém o estado pequeno.
    """
    if len(pontos) < 2:
        raise ErroDominio("a rota precisa de ao menos 2 pontos")
    acumulado = _comprimentos(pontos)
    total = acumulado[-1]
    n = max(2, min(max_pontos, math.ceil(total / passo_km) + 1))
    if total == 0:
        return (pontos[0], pontos[-1])
    saida: list[Coordenada] = []
    j = 0
    for k in range(n):
        alvo = total * k / (n - 1)
        while j < len(pontos) - 2 and acumulado[j + 1] < alvo:
            j += 1
        trecho = acumulado[j + 1] - acumulado[j]
        t = 0.0 if trecho == 0 else min(1.0, max(0.0, (alvo - acumulado[j]) / trecho))
        a, b = pontos[j], pontos[j + 1]
        saida.append(Coordenada(round(a.lat + (b.lat - a.lat) * t, 5), round(a.lon + (b.lon - a.lon) * t, 5)))
    return tuple(saida)


def pontos_no_caminho(rota: Sequence[Coordenada], pontos: Sequence[PontoAlagamento], raio_km: float = 0.3) -> list[PontoAlagamento]:
    """Pontos que já alagaram a até `raio_km` da rota."""
    if len(rota) < 2:
        return []
    return [p for p in pontos if distancia_ate_linha_km(p.posicao, rota) <= raio_km]


# ---------------- Janelas da viagem ----------------


def _proxima(agora: datetime, hora: time, duracao: timedelta) -> datetime:
    """Próxima vez que a viagem que sai em `hora` ainda não terminou (hoje ou amanhã)."""
    hoje = agora.replace(hour=hora.hour, minute=hora.minute, second=0, microsecond=0)
    return hoje if hoje + duracao + FOLGA > agora else hoje + timedelta(days=1)


def janelas_da_viagem(trajeto: Trajeto, agora: datetime) -> list[Janela]:
    """Quando olhar a previsão: nos horários cadastrados, ou "saindo agora" se não houver."""
    if agora.tzinfo is None:
        raise ErroDominio("agora precisa de fuso")
    duracao = timedelta(minutes=max(trajeto.duracao_min, 10))
    janelas: list[Janela] = []
    if trajeto.hora_ida is not None:
        saida = _proxima(agora, trajeto.hora_ida, duracao)
        janelas.append(Janela(TipoJanela.IDA, max(agora, saida - FOLGA), saida + duracao + FOLGA, saida))
    if trajeto.hora_volta is not None:
        saida = _proxima(agora, trajeto.hora_volta, duracao)
        janelas.append(Janela(TipoJanela.VOLTA, max(agora, saida - FOLGA), saida + duracao + FOLGA, saida))
    if not janelas:
        janelas.append(Janela(TipoJanela.AGORA, agora, agora + max(duracao + FOLGA, HORA), agora))
    return sorted(janelas, key=lambda j: j.partida)


# ---------------- Leitura da previsão ----------------


def chuva_na_janela(previsoes: Sequence[Sequence[HoraPrevista]], janela: Janela) -> ChuvaNaJanela:
    """Pior caso entre todos os pontos do caminho e todas as horas que tocam a janela.

    `previsoes[i]` é a série do i-ésimo ponto da rota (no sentido saída → chegada).
    Na volta o caminho é o mesmo, só que percorrido ao contrário.
    """
    n = len(previsoes)
    melhor: tuple[float, int, datetime, float] | None = None  # (mm, prob, hora, fração)
    prob_max: int | None = None
    for i, serie in enumerate(previsoes):
        fracao = 0.0 if n == 1 else i / (n - 1)
        if janela.tipo is TipoJanela.VOLTA:
            fracao = 1 - fracao
        for h in serie:
            if not (h.inicio < janela.fim and h.inicio + HORA > janela.inicio):
                continue
            prob = h.probabilidade if h.probabilidade is not None else -1
            if h.probabilidade is not None:
                prob_max = max(prob_max or 0, h.probabilidade)
            chave = (h.mm, prob, h.inicio, fracao)
            if melhor is None or (chave[0], chave[1]) > (melhor[0], melhor[1]):
                melhor = chave
    if melhor is None:
        return ChuvaNaJanela(janela, 0.0, None, None, None, sem_dado=True)
    mm, _, pico, fracao = melhor
    return ChuvaNaJanela(janela, mm, prob_max, pico, fracao)
