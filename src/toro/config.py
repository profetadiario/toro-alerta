"""Configuração: arquivos em config/ + variáveis de ambiente (segredos).

Tudo validado na partida: se faltar algo, o programa para com uma mensagem
clara, antes de tocar em qualquer API.
"""

from __future__ import annotations

import json
from functools import cached_property
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from .dominio.areas_risco import AreaRisco, Frente, GrauRisco
from .dominio.limiares import Limiares
from .dominio.modelos import Coordenada, PontoAlagamento


class Segredos(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    telegram_token: SecretStr = Field(default=SecretStr(""), alias="TELEGRAM_TOKEN")
    dados_chave: SecretStr = Field(default=SecretStr(""), alias="DADOS_CHAVE")
    # radar reserva (REDEMET); sem ela o bot segue só com a RainViewer
    redemet_api_key: SecretStr = Field(default=SecretStr(""), alias="REDEMET_API_KEY")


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
    causa: str = ""


class PropriedadesAreaDTO(BaseModel):
    model_config = ConfigDict(extra="ignore")
    id: str = Field(min_length=1)
    frente: Frente
    grau: str = Field(pattern=r"^R[1-4]$")
    processo: str = ""
    bairro: str = ""
    setor: str = ""
    populacao: int | None = Field(default=None, ge=0)


class GeometriaAreaDTO(BaseModel):
    model_config = ConfigDict(extra="ignore")
    type: str = Field(pattern=r"^MultiPolygon$")
    coordinates: list[list[list[tuple[float, float]]]] = Field(min_length=1)


class FeicaoAreaDTO(BaseModel):
    model_config = ConfigDict(extra="ignore")
    properties: PropriedadesAreaDTO
    geometry: GeometriaAreaDTO


ARQUIVOS_AREAS = {Frente.GEOLOGICA: "geologico.geojson", Frente.HIDROLOGICA: "hidrologico.geojson"}


def carregar_areas_risco(pasta: Path) -> tuple[AreaRisco, ...]:
    """Lê config/areas_risco/*.geojson. Arquivo ausente = frente ainda sem carga."""
    areas: list[AreaRisco] = []
    for frente, nome in ARQUIVOS_AREAS.items():
        arquivo = pasta / nome
        if not arquivo.exists():
            continue
        for bruto in json.loads(arquivo.read_text(encoding="utf-8")).get("features", []):
            f = FeicaoAreaDTO.model_validate(bruto)
            if f.properties.frente is not frente:
                raise ValueError(f"{nome}: área {f.properties.id} é da frente {f.properties.frente}")
            areas.append(
                AreaRisco(
                    id=f.properties.id,
                    frente=frente,
                    grau=GrauRisco.de_texto(f.properties.grau),
                    processo=f.properties.processo,
                    bairro=f.properties.bairro,
                    setor=f.properties.setor,
                    poligonos=tuple(tuple(tuple(anel) for anel in poligono) for poligono in f.geometry.coordinates),
                    populacao=f.properties.populacao,
                )
            )
    ids = [a.id for a in areas]
    if len(ids) != len(set(ids)):
        raise ValueError("areas_risco: ids repetidos")
    return tuple(areas)


def limite_do_ponto(datas: list[str], picos: dict[str, float]) -> float | None:
    """Menor pico de 1 h entre os temporais em que o ponto alagou (arredondado para baixo)."""
    conhecidos = [picos[d] for d in datas if d in picos]
    return float(int(min(conhecidos))) if conhecidos else None


class Configuracao:
    def __init__(self, pasta: Path) -> None:
        self.pasta = pasta
        self.cidade = CidadeConfig.model_validate(self._json("cidade.json"))
        self.limiares = Limiares.de_dict(self._json("limiares.json"))
        picos: dict[str, float] = {k: float(v) for k, v in self._json("temporais.json")["pico_1h_mm"].items()}
        self.pontos = tuple(
            PontoAlagamento(
                d.id,
                d.nome,
                d.bairro,
                Coordenada(d.lat, d.lon),
                tuple(d.datas),
                limite_1h_mm=limite_do_ponto(d.datas, picos),
                pelo_rio="paraibuna" in d.causa.lower(),
            )
            for d in (PontoDTO.model_validate(x) for x in self._json("pontos_alagamento.json"))
        )
        rio = self._json("rio_paraibuna.json")
        self.rio = tuple(Coordenada(lat, lon) for trecho in rio["trechos"] for lat, lon in trecho)
        self.paleta_radar = pasta / "rainviewer_cores.csv"
        self.paleta_redemet = pasta / "redemet_cores.csv"

    @cached_property
    def areas_risco(self) -> tuple[AreaRisco, ...]:
        # Sob demanda: a base é grande e ainda não entra no ciclo de alertas,
        # então um arquivo com problema não pode derrubar o monitor.
        return carregar_areas_risco(self.pasta / "areas_risco")

    def _json(self, nome: str):  # type: ignore[no-untyped-def]
        return json.loads((self.pasta / nome).read_text(encoding="utf-8"))
