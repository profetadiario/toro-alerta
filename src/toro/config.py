"""Configuração: arquivos em config/ + variáveis de ambiente (segredos).

Tudo validado na partida: se faltar algo, o programa para com uma mensagem
clara, antes de tocar em qualquer API.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from .dominio.limiares import Limiares
from .dominio.modelos import Coordenada, PontoAlagamento


class Segredos(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    telegram_token: SecretStr = Field(default=SecretStr(""), alias="TELEGRAM_TOKEN")
    dados_chave: SecretStr = Field(default=SecretStr(""), alias="DADOS_CHAVE")


class CidadeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nome: str
    uf: str = Field(pattern=r"^[A-Z]{2}$")
    ibge: int = Field(gt=1_000_000, lt=9_999_999)
    centro_lat: float = Field(ge=-90, le=90)
    centro_lon: float = Field(ge=-180, le=180)
    raio_atendido_km: float = Field(gt=0, le=100)

    @property
    def centro(self) -> Coordenada:
        return Coordenada(self.centro_lat, self.centro_lon)


class PontoDTO(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str
    nome: str
    bairro: str
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    datas: list[str]


class Configuracao:
    def __init__(self, pasta: Path) -> None:
        self.pasta = pasta
        self.cidade = CidadeConfig.model_validate(self._json("cidade.json"))
        self.limiares = Limiares.de_dict(self._json("limiares.json"))
        self.pontos = tuple(
            PontoAlagamento(d.id, d.nome, d.bairro, Coordenada(d.lat, d.lon), tuple(d.datas))
            for d in (PontoDTO.model_validate(x) for x in self._json("pontos_alagamento.json"))
        )
        rio = self._json("rio_paraibuna.json")
        self.rio = tuple(Coordenada(lat, lon) for trecho in rio["trechos"] for lat, lon in trecho)
        self.paleta_radar = pasta / "rainviewer_cores.csv"

    def _json(self, nome: str):  # type: ignore[no-untyped-def]
        return json.loads((self.pasta / nome).read_text(encoding="utf-8"))
