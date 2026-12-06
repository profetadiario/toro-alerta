"""Dublês de teste compartilhados (fakes) e fábricas de objetos."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from toro.dominio.limiares import Limiares
from toro.dominio.modelos import (
    Acumulados,
    AmostraRadar,
    CondicoesLocais,
    Coordenada,
    EstacaoNivelRio,
    Local,
)
from toro.portas import LugarEncontrado, MensagemRecebida, MensagemSaida

FIXTURES = Path(__file__).parent / "fixtures"
CONFIG = Path(__file__).parent.parent / "config"
AGORA = datetime(2026, 12, 6, 15, 0, tzinfo=UTC)
BEIRA_RIO = Coordenada(-21.7449, -43.3560)  # Av. Brasil, junto ao Paraibuna
PRACA_SAO_MATEUS = Coordenada(-21.7714, -43.3516)  # longe do rio


class HttpFalso:
    """Responde por prefixo de URL; registra as chamadas."""

    def __init__(self, rotas: dict[str, Any] | None = None) -> None:
        self.rotas = rotas or {}
        self.chamadas: list[tuple[str, str, Any]] = []
        self.cabecalhos: list[dict[str, str] | None] = []

    def _achar(self, url: str) -> Any:
        for prefixo, resposta in self.rotas.items():
            if prefixo in url:
                if isinstance(resposta, Exception):
                    raise resposta
                return resposta(url) if callable(resposta) else resposta
        raise AssertionError(f"rota não mapeada: {url}")

    def obter_bytes(self, url: str, params: dict[str, Any] | None = None, cabecalhos: dict[str, str] | None = None) -> bytes:
        self.chamadas.append(("GET", url, params))
        self.cabecalhos.append(cabecalhos)
        r = self._achar(url)
        return r if isinstance(r, bytes) else str(r).encode()

    def obter_json(self, url: str, params: dict[str, Any] | None = None, cabecalhos: dict[str, str] | None = None) -> Any:
        self.chamadas.append(("GET", url, params))
        self.cabecalhos.append(cabecalhos)
        return self._achar(url)

    def enviar_json(self, url: str, corpo: dict[str, Any], cabecalhos: dict[str, str] | None = None) -> Any:
        self.chamadas.append(("POST", url, corpo))
        self.cabecalhos.append(cabecalhos)
        return self._achar(url)


class CanalFalso:
    nome = "telegram"

    def __init__(self, entrada: list[MensagemRecebida] | None = None, falhar_envio: bool = False) -> None:
        self.entrada = entrada or []
        self.enviadas: list[MensagemSaida] = []
        self.falhar_envio = falhar_envio
        self.pedidos_offset: list[int | None] = []

    def receber(self, a_partir_de: int | None) -> list[MensagemRecebida]:
        self.pedidos_offset.append(a_partir_de)
        novas = [m for m in self.entrada if a_partir_de is None or m.id_atualizacao >= a_partir_de]
        return novas

    def enviar(self, mensagem: MensagemSaida) -> bool:
        if self.falhar_envio:
            return False
        self.enviadas.append(mensagem)
        return True

    def textos(self) -> list[str]:
        return [m.texto for m in self.enviadas]


class GeocodificadorFalso:
    """Responde consultas a partir de um dicionário; registra o que foi pedido."""

    def __init__(self, respostas: dict[str, list[LugarEncontrado]] | None = None, erro: Exception | None = None) -> None:
        self.respostas = respostas or {}
        self.erro = erro
        self.consultas: list[str] = []

    def buscar(self, consulta: str) -> list[LugarEncontrado]:
        self.consultas.append(consulta)
        if self.erro:
            raise self.erro
        return self.respostas.get(consulta, [])


def acumulados(
    mm_1h: float = 0, mm_3h: float = 0, mm_24h: float = 0, mm_72h: float = 0, mm_7d: float = 0, ultimo: datetime = AGORA
) -> Acumulados:
    mm_3h = max(mm_3h, mm_1h)
    mm_24h = max(mm_24h, mm_3h)
    mm_72h = max(mm_72h, mm_24h)
    mm_7d = max(mm_7d, mm_72h)
    return Acumulados(mm_1h, mm_3h, mm_24h, mm_72h, mm_7d, ultimo)


def condicoes(
    chuva: Acumulados | None = None,
    radar_local: AmostraRadar | None = None,
    radar_aprox: AmostraRadar | None = None,
    rio: EstacaoNivelRio | None = None,
    pontos: tuple = (),
    areas: tuple = (),
) -> CondicoesLocais:  # type: ignore[type-arg]
    return CondicoesLocais(chuva, ("Centro",), radar_local, radar_aprox, rio, pontos, areas)


def local(perto_do_rio: bool = False, rotulo: str = "Casa") -> Local:
    return Local("casa", rotulo, BEIRA_RIO if perto_do_rio else PRACA_SAO_MATEUS, perto_do_rio)


def rio(nivel: float | None) -> EstacaoNivelRio:
    return EstacaoNivelRio(6625, "Rio Paraibuna", Coordenada(-21.7444, -43.3632), nivel, 1.66, 2.22, 2.77)


@pytest.fixture
def lim() -> Limiares:
    return Limiares()


@pytest.fixture
def agora() -> datetime:
    return AGORA


def horas_atras(h: float) -> datetime:
    return AGORA - timedelta(hours=h)
