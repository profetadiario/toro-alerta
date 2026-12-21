"""Persistência do estado (inscritos, conversas, avisos, cursores).

- `RepositorioCriptografado`: arquivo JSON cifrado com Fernet (AES-128 + HMAC).
  Permite guardar dados pessoais (localização, chat_id) num repositório público
  sem expô-los. A chave fica só no secret do GitHub.
- `RepositorioMemoria`: para testes.

O formato em disco é validado por esquema Pydantic e versionado.
"""

from __future__ import annotations

import base64
from datetime import datetime, time
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from pydantic import BaseModel, ConfigDict, Field

from ..dominio.modelos import Coordenada, Inscrito, Local, ModoAviso, NivelRisco, Trajeto
from ..dominio.politica import EstadoAviso
from ..portas import Conversa, Instantaneo

VERSAO = 1


class _Base(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CoordDTO(_Base):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)


class LocalDTO(_Base):
    id: str = Field(min_length=1, max_length=40)
    rotulo: str = Field(min_length=1, max_length=30)
    posicao: CoordDTO
    perto_do_rio: bool
    aviso_encosta: bool = False


class TrajetoDTO(_Base):
    id: str = Field(min_length=1, max_length=40)
    rotulo: str = Field(min_length=1, max_length=30)
    rota: list[CoordDTO] = Field(min_length=2, max_length=Trajeto.LIMITE_PONTOS)
    distancia_km: float = Field(ge=0, le=200)
    duracao_min: int = Field(ge=0, le=600)
    ida_e_volta: bool = False
    hora_ida: time | None = None
    hora_volta: time | None = None


class InscritoDTO(_Base):
    id: str
    canal: str
    destino: str
    nome: str = Field(max_length=256)
    locais: list[LocalDTO] = Field(default_factory=list, max_length=Inscrito.LIMITE_LOCAIS)
    ativo: bool = True
    trajetos: list[TrajetoDTO] = Field(default_factory=list, max_length=Inscrito.LIMITE_TRAJETOS)
    modo: ModoAviso = ModoAviso.SIMPLES  # estados antigos (sem o campo) entram no simples


class ConversaDTO(_Base):
    etapa: str
    posicao_pendente: CoordDTO | None = None
    descricao_pendente: str | None = Field(default=None, max_length=200)
    origem: CoordDTO | None = None
    destino: CoordDTO | None = None
    texto_destino: str | None = Field(default=None, max_length=200)
    ida_e_volta: bool = False
    hora_ida: time | None = None
    hora_volta: time | None = None


def _c(c: Coordenada | None) -> CoordDTO | None:
    return CoordDTO(lat=c.lat, lon=c.lon) if c else None


def _coord(c: CoordDTO | None) -> Coordenada | None:
    return Coordenada(c.lat, c.lon) if c else None


class AvisoDTO(_Base):
    nivel: int = Field(ge=0, le=3)
    enviado_em: datetime | None = None
    normal_desde: datetime | None = None


class InstantaneoDTO(_Base):
    versao: int = VERSAO
    inscritos: list[InscritoDTO] = Field(default_factory=list)
    conversas: dict[str, ConversaDTO] = Field(default_factory=dict)
    avisos: dict[str, AvisoDTO] = Field(default_factory=dict)
    cursores: dict[str, int] = Field(default_factory=dict)


def _para_dto(d: Instantaneo) -> InstantaneoDTO:
    return InstantaneoDTO(
        inscritos=[
            InscritoDTO(
                id=i.id,
                canal=i.canal,
                destino=i.destino,
                nome="",  # minimização (LGPD): o nome vem de cada mensagem, não é guardado
                ativo=i.ativo,
                modo=i.modo,
                locais=[
                    LocalDTO(
                        id=loc.id,
                        rotulo=loc.rotulo,
                        perto_do_rio=loc.perto_do_rio,
                        aviso_encosta=loc.aviso_encosta,
                        posicao=CoordDTO(lat=loc.posicao.lat, lon=loc.posicao.lon),
                    )
                    for loc in i.locais
                ],
                trajetos=[
                    TrajetoDTO(
                        id=t.id,
                        rotulo=t.rotulo,
                        rota=[CoordDTO(lat=p.lat, lon=p.lon) for p in t.rota],
                        distancia_km=t.distancia_km,
                        duracao_min=t.duracao_min,
                        ida_e_volta=t.ida_e_volta,
                        hora_ida=t.hora_ida,
                        hora_volta=t.hora_volta,
                    )
                    for t in i.trajetos
                ],
            )
            for i in d.inscritos.values()
        ],
        conversas={
            k: ConversaDTO(
                etapa=c.etapa,
                posicao_pendente=_c(c.posicao_pendente),
                descricao_pendente=c.descricao_pendente,
                origem=_c(c.origem),
                destino=_c(c.destino),
                texto_destino=c.texto_destino,
                ida_e_volta=c.ida_e_volta,
                hora_ida=c.hora_ida,
                hora_volta=c.hora_volta,
            )
            for k, c in d.conversas.items()
        },
        avisos={k: AvisoDTO(nivel=int(a.nivel), enviado_em=a.enviado_em, normal_desde=a.normal_desde) for k, a in d.avisos.items()},
        cursores=dict(d.cursores),
    )


def _de_dto(dto: InstantaneoDTO) -> Instantaneo:
    return Instantaneo(
        inscritos={
            i.id: Inscrito(
                id=i.id,
                canal=i.canal,
                destino=i.destino,
                nome=i.nome,
                ativo=i.ativo,
                modo=i.modo,
                locais=tuple(
                    Local(loc.id, loc.rotulo, Coordenada(loc.posicao.lat, loc.posicao.lon), loc.perto_do_rio, loc.aviso_encosta)
                    for loc in i.locais
                ),
                trajetos=tuple(
                    Trajeto(
                        t.id,
                        t.rotulo,
                        tuple(Coordenada(p.lat, p.lon) for p in t.rota),
                        t.distancia_km,
                        t.duracao_min,
                        t.ida_e_volta,
                        t.hora_ida,
                        t.hora_volta,
                    )
                    for t in i.trajetos
                ),
            )
            for i in dto.inscritos
        },
        conversas={
            k: Conversa(
                c.etapa,
                _coord(c.posicao_pendente),
                c.descricao_pendente,
                _coord(c.origem),
                _coord(c.destino),
                c.texto_destino,
                c.ida_e_volta,
                c.hora_ida,
                c.hora_volta,
            )
            for k, c in dto.conversas.items()
        },
        avisos={k: EstadoAviso(NivelRisco(a.nivel), a.enviado_em, a.normal_desde) for k, a in dto.avisos.items()},
        cursores=dict(dto.cursores),
    )


def serializar(d: Instantaneo) -> bytes:
    return _para_dto(d).model_dump_json(indent=None).encode("utf-8")


def desserializar(dados: bytes) -> Instantaneo:
    dto = InstantaneoDTO.model_validate_json(dados)
    if dto.versao != VERSAO:
        raise ValueError(f"versão de dados não suportada: {dto.versao}")
    return _de_dto(dto)


class ErroRepositorio(RuntimeError):
    pass


def derivar_chave(segredo: str) -> str:
    """Deriva uma chave Fernet de outro segredo (ex.: o token do bot), via HKDF-SHA256.

    Permite rodar com um único secret. Atenção: trocar o token do bot muda a
    chave, e os cadastros antigos deixam de ser legíveis. Para evitar isso, defina
    DADOS_CHAVE explicitamente.
    """
    if len(segredo) < 20:
        raise ErroRepositorio("segredo curto demais para derivar uma chave")
    bruto = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"toro-alerta/v1", info=b"dados").derive(segredo.encode())
    return base64.urlsafe_b64encode(bruto).decode()


class RepositorioCriptografado:
    def __init__(self, caminho: Path, chave: str) -> None:
        if not chave:
            raise ErroRepositorio("chave de criptografia ausente (DADOS_CHAVE)")
        try:
            self._fernet = Fernet(chave.encode())
        except ValueError as e:
            raise ErroRepositorio("chave de criptografia inválida; gere com `toro gerar-chave`") from e
        self.caminho = caminho

    def carregar(self) -> Instantaneo:
        if not self.caminho.exists():
            return Instantaneo()
        try:
            return desserializar(self._fernet.decrypt(self.caminho.read_bytes()))
        except InvalidToken as e:
            raise ErroRepositorio("não foi possível decifrar os dados (chave errada?)") from e

    def salvar(self, dados: Instantaneo) -> None:
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        temporario = self.caminho.with_suffix(".tmp")
        temporario.write_bytes(self._fernet.encrypt(serializar(dados)))
        temporario.replace(self.caminho)  # escrita atômica


class RepositorioMemoria:
    def __init__(self, inicial: Instantaneo | None = None) -> None:
        self._bytes = serializar(inicial or Instantaneo())

    def carregar(self) -> Instantaneo:
        return desserializar(self._bytes)

    def salvar(self, dados: Instantaneo) -> None:
        self._bytes = serializar(dados)
