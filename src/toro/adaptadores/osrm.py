"""Rota pelas ruas via OSRM (OpenStreetMap). Grátis e sem chave.

Usa o servidor de demonstração do projeto OSRM por padrão (perfil de carro,
uso leve: o bot só pede rota no cadastro de um trajeto, nunca a cada ciclo).
A URL é configurável para trocar por um servidor próprio se o uso crescer.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..dominio.modelos import Coordenada
from ..dominio.trajetos import RotaEncontrada, amostrar_rota
from ..portas import ClienteHttp

URL_OSRM = "https://router.project-osrm.org/route/v1/driving/"


class ErroRota(RuntimeError):
    pass


class _Geometria(BaseModel):
    model_config = ConfigDict(extra="ignore")
    coordinates: list[tuple[float, float]] = Field(min_length=2, max_length=50_000)


class _Rota(BaseModel):
    model_config = ConfigDict(extra="ignore")
    distance: float = Field(ge=0, le=500_000)  # metros
    duration: float = Field(ge=0, le=86_400)  # segundos
    geometry: _Geometria


class _Resposta(BaseModel):
    model_config = ConfigDict(extra="ignore")
    code: str
    routes: list[_Rota] = Field(default_factory=list)


class RoteadorOsrm:
    def __init__(self, http: ClienteHttp, url_base: str = URL_OSRM) -> None:
        self.http = http
        self.url_base = url_base

    def rota(self, origem: Coordenada, destino: Coordenada) -> RotaEncontrada:
        url = f"{self.url_base}{origem.lon:.5f},{origem.lat:.5f};{destino.lon:.5f},{destino.lat:.5f}"
        bruto = self.http.obter_json(url, {"overview": "full", "geometries": "geojson", "alternatives": "false", "steps": "false"})
        try:
            r = _Resposta.model_validate(bruto)
        except ValidationError as e:
            raise ErroRota(f"resposta inválida do OSRM: {e.error_count()} erro(s)") from None
        if r.code != "Ok" or not r.routes:
            raise ErroRota(f"OSRM não achou rota ({r.code})")
        melhor = r.routes[0]
        try:
            linha = [Coordenada(lat, lon) for lon, lat in melhor.geometry.coordinates]
        except ValueError as e:
            raise ErroRota(f"coordenada inválida na rota: {e}") from None
        # a rota do OSRM começa na rua mais próxima; usamos os pontos que a pessoa escolheu nas pontas
        return RotaEncontrada(
            amostrar_rota([origem, *linha, destino]),
            round(melhor.distance / 1000, 1),
            max(1, round(melhor.duration / 60)),
        )


def rota_em_linha_reta(origem: Coordenada, destino: Coordenada) -> RotaEncontrada:
    """Plano B quando o OSRM não responde: linha reta, ~25 km/h de média urbana."""
    km = origem.distancia_km(destino) * 1.3  # ruas raramente são retas
    return RotaEncontrada(amostrar_rota([origem, destino], passo_km=0.8), round(km, 1), max(1, round(km / 25 * 60)))
