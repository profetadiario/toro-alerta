"""Adaptador do Cemaden: pluviômetros e nível de rio.

Os endpoints são os do Mapa Interativo do Cemaden (não documentados). Por isso
TODO payload passa por um esquema Pydantic: se o formato mudar, falhamos de
forma explícita, em vez de calcular alerta com dado errado.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from ..dominio.modelos import Coordenada, Estacao, EstacaoNivelRio
from ..portas import ClienteHttp

URL_PLUVIOMETROS = "https://resources.cemaden.gov.br/dados/311_24.json"
URL_HIDROLOGICAS = "https://resources.cemaden.gov.br/dados/327mi_24.json"
URL_HORARIO = "https://mapservices.cemaden.gov.br/MapaInterativoWS/resources/horario/{id}/{n}"


class ErroFormatoCemaden(ValueError):
    pass


def desembrulhar_jsonp(texto: str) -> Any:
    try:
        ini, fim = texto.index("(") + 1, texto.rindex(")")
    except ValueError as e:
        raise ErroFormatoCemaden("resposta não está em JSONP") from e
    return json.loads(texto[ini:fim])


# ---------- Esquemas de validação ----------


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class PluviometroDTO(_Base):
    idestacao: int = Field(gt=0)
    nomeestacao: str = Field(min_length=1)
    codibge: int
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    # chuva das últimas 24 h, atualizada a cada ~10 min (a série horária só tem hora fechada)
    acumulado: float | None = Field(default=None, ge=0, le=1000)


class HidrologicaDTO(_Base):
    idestacao: int = Field(gt=0)
    nomeestacao: str = Field(min_length=1)
    codibge: int | None = None
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    nivel: float | None = None
    offset: float | None = None
    cotaatencao: float | None = None
    cotaalerta: float | None = None
    cotatransbordamento: float | None = None


class EnvelopeDTO(_Base):
    atualizado: str | None = None
    estacao: list[dict[str, Any]]


class HorarioDTO(_Base):
    horarios: list[str] = Field(default_factory=list)
    datas: list[str] = Field(default_factory=list)
    acumulados: list[list[float | None]] = Field(default_factory=list)

    @field_validator("horarios")
    @classmethod
    def _horas_validas(cls, v: list[str]) -> list[str]:
        for h in v:
            if not (h.endswith("h") and h[:-1].isdigit() and 0 <= int(h[:-1]) <= 23):
                raise ValueError(f"rótulo de hora inválido: {h!r}")
        return v

    @field_validator("datas")
    @classmethod
    def _datas_validas(cls, v: list[str]) -> list[str]:
        for d in v:
            datetime.strptime(d, "%d/%m/%Y")
        return v

    @model_validator(mode="after")
    def _formas_compativeis(self) -> HorarioDTO:
        if len(self.acumulados) != len(self.datas):
            raise ValueError("número de linhas de acumulados difere do número de datas")
        for linha in self.acumulados:
            if len(linha) != len(self.horarios):
                raise ValueError("linha de acumulados com tamanho diferente de horarios")
            for v in linha:
                if v is not None and not (0 <= v <= 300):
                    raise ValueError(f"chuva horária fora do plausível: {v}")
        return self


# ---------- Adaptadores ----------


def _estacoes_do_envelope(bruto: Any) -> tuple[EnvelopeDTO, list[dict[str, Any]]]:
    if not isinstance(bruto, list) or not bruto:
        raise ErroFormatoCemaden("envelope de estações vazio ou inesperado")
    env = EnvelopeDTO.model_validate(bruto[0])
    return env, env.estacao


def data_atualizado(texto: str | None) -> datetime | None:
    """ "2026-12-20 13:42:43 UTC" -> datetime UTC (None se vier noutro formato)."""
    try:
        return datetime.strptime(str(texto), "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=UTC)
    except ValueError:
        return None


class PluviometrosCemaden:
    def __init__(self, http: ClienteHttp, cidade_ibge: int, horas: int = 168) -> None:
        self.http = http
        self.cidade_ibge = cidade_ibge
        self.horas = horas
        self._ao_vivo: dict[int, tuple[datetime, float]] = {}

    def listar(self) -> list[Estacao]:
        bruto = desembrulhar_jsonp(self.http.obter_bytes(URL_PLUVIOMETROS).decode("utf-8"))
        env, itens = _estacoes_do_envelope(bruto)
        quando = data_atualizado(env.atualizado)
        saida = []
        self._ao_vivo = {}
        for item in itens:
            if item.get("codibge") != self.cidade_ibge:
                continue
            dto = PluviometroDTO.model_validate(item)
            saida.append(Estacao(dto.idestacao, dto.nomeestacao.strip(), Coordenada(dto.latitude, dto.longitude)))
            if quando is not None and dto.acumulado is not None:
                self._ao_vivo[dto.idestacao] = (quando, dto.acumulado)
        return saida

    def ao_vivo(self) -> dict[int, tuple[datetime, float]]:
        """Total das últimas 24 h por estação, da última chamada a `listar`: {id: (atualizado, mm)}."""
        return dict(self._ao_vivo)

    def serie_horaria(self, id_estacao: int) -> list[tuple[datetime, float]]:
        bruto = self.http.obter_json(URL_HORARIO.format(id=id_estacao, n=self.horas - 1))
        return converter_horario(HorarioDTO.model_validate(bruto))


def converter_horario(dto: HorarioDTO) -> list[tuple[datetime, float]]:
    """Os rótulos de hora do Cemaden estão em UTC; cada valor é a chuva daquela hora."""
    serie = []
    for data_txt, linha in zip(dto.datas, dto.acumulados, strict=True):
        dia = datetime.strptime(data_txt, "%d/%m/%Y").replace(tzinfo=UTC)
        for rotulo, valor in zip(dto.horarios, linha, strict=True):
            if valor is not None:
                serie.append((dia.replace(hour=int(rotulo[:-1])), float(valor)))
    serie.sort(key=lambda x: x[0])
    return serie


class NivelRioCemaden:
    """Nível (m) = offset − leitura do sensor; leitura 0 = sem dado.

    Convenção inferida dos dados públicos do Cemaden (os valores calculados
    ficam coerentes com as cotas em todo o país). Confirme antes de confiar.
    """

    def __init__(self, http: ClienteHttp, cidade_ibge: int) -> None:
        self.http = http
        self.cidade_ibge = cidade_ibge

    def listar(self) -> list[EstacaoNivelRio]:
        bruto = desembrulhar_jsonp(self.http.obter_bytes(URL_HIDROLOGICAS).decode("utf-8"))
        _, itens = _estacoes_do_envelope(bruto)
        saida = []
        for item in itens:
            if item.get("codibge") != self.cidade_ibge:
                continue
            dto = HidrologicaDTO.model_validate(item)
            nivel = None
            if dto.nivel not in (None, 0) and dto.offset:
                nivel = round(dto.offset - dto.nivel, 2)
                if not -1 <= nivel <= 30:
                    nivel = None  # leitura absurda: descarta em vez de alarmar
            saida.append(
                EstacaoNivelRio(
                    id=dto.idestacao,
                    nome=dto.nomeestacao.strip(),
                    posicao=Coordenada(dto.latitude, dto.longitude),
                    nivel_m=nivel,
                    cota_atencao_m=dto.cotaatencao or None,
                    cota_alerta_m=dto.cotaalerta or None,
                    cota_transbordamento_m=dto.cotatransbordamento or None,
                )
            )
        return saida
