"""Portas (interfaces) da arquitetura hexagonal.

A aplicação depende só destes contratos. Cada adaptador concreto (Cemaden,
RainViewer, Telegram, arquivo criptografado...) os implementa e pode ser
trocado sem mexer nas regras. Nos testes, usamos implementações falsas.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, time
from typing import Any, Protocol

from .dominio.modelos import AmostraRadar, Coordenada, Estacao, EstacaoNivelRio, Inscrito, PrevisaoRadar
from .dominio.politica import EstadoAviso
from .dominio.trajetos import HoraPrevista, RotaEncontrada


class Relogio(Protocol):
    def agora(self) -> datetime: ...


class ClienteHttp(Protocol):
    def obter_bytes(self, url: str, params: dict[str, Any] | None = None) -> bytes: ...
    def obter_json(self, url: str, params: dict[str, Any] | None = None, cabecalhos: dict[str, str] | None = None) -> Any: ...
    def enviar_json(self, url: str, corpo: dict[str, Any], cabecalhos: dict[str, str] | None = None) -> Any: ...


class FontePluviometros(Protocol):
    def listar(self) -> list[Estacao]: ...
    def serie_horaria(self, id_estacao: int) -> list[tuple[datetime, float]]: ...


class FonteNivelRio(Protocol):
    def listar(self) -> list[EstacaoNivelRio]: ...


class FonteRadar(Protocol):
    @property
    def horario(self) -> datetime | None: ...
    def amostrar(self, centro: Coordenada, raio_km: float, dbz_forte: int) -> AmostraRadar: ...
    def previsao(self, centro: Coordenada, dbz_moderada: int = 35, alcance_km: float = 10) -> PrevisaoRadar | None: ...


# ---------- Mensageria (entrada e saída) ----------


@dataclass(frozen=True, slots=True)
class MensagemRecebida:
    id_atualizacao: int
    chat_id: str
    nome: str
    texto: str | None = None
    localizacao: Coordenada | None = None


@dataclass(frozen=True, slots=True)
class Botao:
    texto: str
    pede_localizacao: bool = False


@dataclass(frozen=True, slots=True)
class MensagemSaida:
    destino: str
    texto: str  # HTML simples (<b>, <i>) — o adaptador decide como enviar
    botoes: tuple[Botao, ...] = ()
    remover_teclado: bool = False
    mapa: Coordenada | None = None  # se houver, o canal mostra o ponto no mapa antes do texto


class CanalMensagens(Protocol):
    nome: str

    def receber(self, a_partir_de: int | None) -> list[MensagemRecebida]: ...
    def enviar(self, mensagem: MensagemSaida) -> bool: ...


# ---------- Persistência ----------


@dataclass
class Conversa:
    """Estado de diálogo do bot com uma pessoa (máquina de estados)."""

    etapa: str = "ociosa"
    posicao_pendente: Coordenada | None = None
    descricao_pendente: str | None = None  # endereço achado aguardando confirmação
    # rascunho do trajeto em cadastro
    origem: Coordenada | None = None
    destino: Coordenada | None = None
    texto_destino: str | None = None  # "/trajeto A até B": B fica guardado enquanto A é confirmado
    ida_e_volta: bool = False
    hora_ida: time | None = None
    hora_volta: time | None = None

    def limpar(self) -> None:
        self.etapa, self.posicao_pendente, self.descricao_pendente = "ociosa", None, None
        self.origem = self.destino = None
        self.texto_destino = None
        self.ida_e_volta = False
        self.hora_ida = self.hora_volta = None


@dataclass(frozen=True)
class LugarEncontrado:
    """Resultado de geocodificação: um ponto e como descrevê-lo para a pessoa."""

    posicao: Coordenada
    descricao: str


class Roteador(Protocol):
    """Caminho entre dois pontos pelas ruas (de carro)."""

    def rota(self, origem: Coordenada, destino: Coordenada) -> RotaEncontrada: ...


class FontePrevisao(Protocol):
    """Previsão de chuva por hora; devolve uma série para cada ponto pedido, na mesma ordem."""

    def chuva_por_hora(self, pontos: Sequence[Coordenada]) -> list[list[HoraPrevista]]: ...


class Geocodificador(Protocol):
    """Transforma CEP ou endereço escrito em pontos no mapa (melhor primeiro)."""

    def buscar(self, consulta: str) -> list[LugarEncontrado]: ...


@dataclass
class Instantaneo:
    """Tudo o que o sistema guarda entre execuções."""

    inscritos: dict[str, Inscrito] = field(default_factory=dict)
    conversas: dict[str, Conversa] = field(default_factory=dict)
    avisos: dict[str, EstadoAviso] = field(default_factory=dict)  # chave: inscrito_id|local_id
    cursores: dict[str, int] = field(default_factory=dict)  # ex.: último update do Telegram


class Repositorio(Protocol):
    def carregar(self) -> Instantaneo: ...
    def salvar(self, dados: Instantaneo) -> None: ...


class PublicadorStatus(Protocol):
    def publicar(self, status: dict[str, Any]) -> None: ...


def chave_aviso(inscrito_id: str, local_id: str) -> str:
    return f"{inscrito_id}|{local_id}"


__all__: Sequence[str] = [
    "Botao",
    "CanalMensagens",
    "ClienteHttp",
    "Conversa",
    "FonteNivelRio",
    "FontePluviometros",
    "FontePrevisao",
    "FonteRadar",
    "Instantaneo",
    "MensagemRecebida",
    "MensagemSaida",
    "PublicadorStatus",
    "Relogio",
    "Repositorio",
    "Roteador",
    "chave_aviso",
]
