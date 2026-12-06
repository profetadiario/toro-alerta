"""Previsão de chuva por hora via Open-Meteo. Grátis, sem chave (uso não comercial).

Um único pedido traz a previsão de todos os pontos da rota (a API aceita
várias coordenadas separadas por vírgula e devolve uma lista na mesma ordem).
Horários em unixtime (UTC), para não depender de fuso no parsing.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

from ..dominio.modelos import Coordenada
from ..dominio.trajetos import HoraPrevista
from ..portas import ClienteHttp

URL_OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
MAX_PONTOS = 50


class ErroPrevisao(RuntimeError):
    pass


class _Horaria(BaseModel):
    model_config = ConfigDict(extra="ignore")
    time: list[int] = Field(max_length=24 * 16)
    precipitation: list[float | None]
    precipitation_probability: list[int | None] | None = None

    @model_validator(mode="after")
    def _mesmo_tamanho(self) -> _Horaria:
        if len(self.precipitation) != len(self.time):
            raise ValueError("séries de tamanhos diferentes")
        if self.precipitation_probability is not None and len(self.precipitation_probability) != len(self.time):
            raise ValueError("séries de tamanhos diferentes")
        return self


class _Ponto(BaseModel):
    model_config = ConfigDict(extra="ignore")
    hourly: _Horaria


_LISTA = TypeAdapter(list[_Ponto])


def _serie(h: _Horaria) -> list[HoraPrevista]:
    probs = h.precipitation_probability or [None] * len(h.time)
    saida = []
    for t, mm, prob in zip(h.time, h.precipitation, probs, strict=True):
        if mm is None or not 0 <= mm <= 300:
            continue  # hora sem dado (ou absurda) fica de fora em vez de virar "0 mm"
        p = prob if prob is not None and 0 <= prob <= 100 else None
        saida.append(HoraPrevista(datetime.fromtimestamp(t, UTC), float(mm), p))
    return saida


class PrevisaoOpenMeteo:
    def __init__(self, http: ClienteHttp, url: str = URL_OPEN_METEO, dias: int = 2) -> None:
        self.http = http
        self.url = url
        self.dias = dias

    def chuva_por_hora(self, pontos: Sequence[Coordenada]) -> list[list[HoraPrevista]]:
        if not pontos:
            return []
        if len(pontos) > MAX_PONTOS:
            raise ErroPrevisao(f"pontos demais: {len(pontos)}")
        bruto = self.http.obter_json(
            self.url,
            {
                "latitude": ",".join(f"{p.lat:.4f}" for p in pontos),
                "longitude": ",".join(f"{p.lon:.4f}" for p in pontos),
                "hourly": "precipitation,precipitation_probability",
                "timeformat": "unixtime",
                "forecast_days": self.dias,
            },
        )
        try:
            # com um ponto só, a API devolve um objeto em vez de lista
            itens = _LISTA.validate_python(bruto if isinstance(bruto, list) else [bruto])
        except ValidationError as e:
            raise ErroPrevisao(f"resposta inválida do Open-Meteo: {e.error_count()} erro(s)") from None
        if len(itens) != len(pontos):
            raise ErroPrevisao(f"pedi {len(pontos)} pontos e vieram {len(itens)}")
        return [_serie(i.hourly) for i in itens]
