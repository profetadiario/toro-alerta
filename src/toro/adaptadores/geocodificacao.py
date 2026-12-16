"""Geocodificação de CEP e endereço escrito (ViaCEP + Nominatim/OpenStreetMap).

- CEP: o ViaCEP devolve rua e bairro (sem coordenadas); o Nominatim acha o ponto.
- Endereço: vai direto ao Nominatim, limitado a uma caixa em volta da cidade.

Os dois serviços são gratuitos e sem chave. A política do Nominatim pede no
máximo 1 requisição por segundo e um User-Agent identificável; o adaptador
respeita o intervalo sozinho (a pausa é injetável para os testes).

Endereço escrito vira um ponto *aproximado* (em geral o meio da rua): por isso
o bot sempre mostra o ponto no mapa e pede confirmação.
"""

from __future__ import annotations

import logging
import math
import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from ..dominio.modelos import Coordenada
from ..portas import ClienteHttp, LugarEncontrado

log = logging.getLogger(__name__)

URL_VIACEP = "https://viacep.com.br/ws/{cep}/json/"
URL_NOMINATIM = "https://nominatim.openstreetmap.org/search"
CEP = re.compile(r"^\s*(\d{5})-?(\d{3})\s*$")
MAX_CONSULTA = 200


class ErroGeocodificacao(RuntimeError):
    pass


# ---------------- DTOs (validam o que chega de fora) ----------------


class ViaCepDTO(BaseModel):
    model_config = ConfigDict(extra="ignore")
    cep: str = Field(pattern=r"^\d{5}-\d{3}$")
    logradouro: str = ""
    bairro: str = ""
    localidade: str = Field(min_length=1)
    uf: str = Field(pattern=r"^[A-Z]{2}$")


class NominatimItemDTO(BaseModel):
    model_config = ConfigDict(extra="ignore")
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    display_name: str = Field(min_length=1)


_LISTA_NOMINATIM = TypeAdapter(list[NominatimItemDTO])


# ---------------- Funções puras ----------------


def extrair_cep(texto: str) -> str | None:
    """'36015-000' ou '36015000' -> '36015000'; qualquer outra coisa -> None."""
    m = CEP.match(texto)
    return m.group(1) + m.group(2) if m else None


def _sem_acento(texto: str) -> str:
    return unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode().lower()


def descricao_curta(display_name: str, cidade: str) -> str:
    """'Rua Halfeld, Santos Anjos, Centro, Juiz de Fora, Minas Gerais, ...' -> 'Rua Halfeld, Santos Anjos, Centro'."""
    partes = [p.strip() for p in display_name.split(",") if p.strip()]
    alvo = _sem_acento(cidade)
    if alvo in (_sem_acento(p) for p in partes):
        partes = partes[: [_sem_acento(p) for p in partes].index(alvo)]
    return ", ".join(partes[:3]) or display_name[:80]


def caixa_em_volta(centro: Coordenada, raio_km: float) -> tuple[float, float, float, float]:
    """(oeste, norte, leste, sul) de um quadrado de lado 2·raio em volta do centro."""
    dlat = raio_km / 111.32
    dlon = raio_km / (111.32 * math.cos(math.radians(centro.lat)))
    return (centro.lon - dlon, centro.lat + dlat, centro.lon + dlon, centro.lat - dlat)


# ---------------- Adaptador ----------------


@dataclass
class GeocodificadorBrasil:
    http: ClienteHttp
    cidade: str
    uf: str
    caixa: tuple[float, float, float, float]  # oeste, norte, leste, sul
    intervalo_s: float = 1.1
    dormir: Callable[[float], None] = time.sleep
    relogio: Callable[[], float] = time.monotonic
    limite: int = 3

    def __post_init__(self) -> None:
        self._ultima: float | None = None

    def buscar(self, consulta: str) -> list[LugarEncontrado]:
        consulta = " ".join(consulta.split())[:MAX_CONSULTA]
        if not consulta:
            return []
        cep = extrair_cep(consulta)
        if cep:
            return self._por_cep(cep)
        return self._nominatim(self._com_cidade(consulta))

    # --- CEP ---
    def _por_cep(self, cep: str) -> list[LugarEncontrado]:
        try:
            bruto = self.http.obter_json(URL_VIACEP.format(cep=cep))
        except Exception as e:
            # ViaCEP fora do ar: tenta o CEP direto no OpenStreetMap antes de desistir
            log.warning("ViaCEP indisponível (%s); tentando o CEP no Nominatim", e)
            return self._nominatim(self._com_cidade(f"{cep[:5]}-{cep[5:]}"))
        if isinstance(bruto, dict) and bruto.get("erro") in (True, "true"):
            return []
        try:
            via = ViaCepDTO.model_validate(bruto)
        except ValidationError as e:
            raise ErroGeocodificacao(f"resposta inesperada do ViaCEP: {e.errors()[:1]}") from None
        if _sem_acento(via.localidade) != _sem_acento(self.cidade):
            log.info("CEP de %s/%s, fora da cidade atendida", via.localidade, via.uf)
            return []
        tentativas = [
            ", ".join(p for p in (via.logradouro, via.bairro, via.localidade, via.uf) if p),
            ", ".join(p for p in (via.logradouro, via.localidade, via.uf) if p),
        ]
        for consulta in dict.fromkeys(tentativas):  # sem repetir
            achados = self._nominatim(consulta)
            if achados:
                rotulo = ", ".join(p for p in (via.logradouro, via.bairro) if p) or via.localidade
                return [LugarEncontrado(a.posicao, f"{rotulo} (CEP {via.cep})") for a in achados]
        return []

    # --- Nominatim ---
    def _com_cidade(self, consulta: str) -> str:
        return consulta if _sem_acento(self.cidade) in _sem_acento(consulta) else f"{consulta}, {self.cidade}, {self.uf}"

    def _esperar_vez(self) -> None:
        if self._ultima is not None:
            falta = self.intervalo_s - (self.relogio() - self._ultima)
            if falta > 0:
                self.dormir(falta)
        self._ultima = self.relogio()

    def _nominatim(self, consulta: str) -> list[LugarEncontrado]:
        oeste, norte, leste, sul = self.caixa
        params: dict[str, Any] = {
            "q": consulta,
            "format": "jsonv2",
            "limit": self.limite,
            "countrycodes": "br",
            "viewbox": f"{oeste:.4f},{norte:.4f},{leste:.4f},{sul:.4f}",
            "bounded": 1,
        }
        self._esperar_vez()
        bruto = self.http.obter_json(URL_NOMINATIM, params)
        try:
            itens = _LISTA_NOMINATIM.validate_python(bruto)
        except ValidationError as e:
            raise ErroGeocodificacao(f"resposta inesperada do Nominatim: {e.errors()[:1]}") from None
        return [LugarEncontrado(Coordenada(i.lat, i.lon), descricao_curta(i.display_name, self.cidade)) for i in itens]
