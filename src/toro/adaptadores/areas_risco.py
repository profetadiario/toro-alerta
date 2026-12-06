"""Converte os mapas de risco da Prefeitura/Defesa Civil de JF para a base do bot.

Fontes (ambas públicas):
- SISURB (ArcGIS da PJF), camada `SISURB_dcivil/Risco_Geológico_2025_08`: GeoJSON
  com BAIRRO, REGIAO, RISCO (R1..R4), PROCESSO, TIPOLOGIA, POPULACAO, NOME_SETOR.
- Google My Maps "Mapeamento de Áreas de Risco Geológico e Hidrológico - Juiz de
  Fora/MG" (mid 1WONsDYluWx8kJKU5kl5G3fLEdS6u6z0), exportado em KML: polígonos com
  ExtendedData Bairro, Regiao, Risco, Processo, Setor, Populacao, Tipo_Risco.

A saída é sempre a mesma feição GeoJSON normalizada (ver `feicao`), que o
`config.py` valida e transforma em `AreaRisco`. Linhas sem grau R1..R4 ou sem
polígono válido são descartadas e contadas em `Descartes`.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter
from typing import Any

from ..dominio.areas_risco import Frente, GrauRisco
from ..dominio.modelos import ErroDominio

KML_NS = "{http://www.opengis.net/kml/2.2}"
CASAS = 6  # ~10 cm: mais que suficiente para dizer se a casa está no setor


class Descartes(Counter[str]):
    """Quantas linhas foram descartadas e por quê."""


def _sem_acento(texto: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", texto) if not unicodedata.combining(c)).casefold()


def _texto(valor: Any) -> str:
    if valor is None:
        return ""
    s = str(valor).strip()
    return "" if s in {"-", "None", "null", "<Null>"} else " ".join(s.split())


def _frase(texto: str) -> str:
    """'ESCORREGAMENTO PLANAR' e 'Escorregamento Planar' viram 'Escorregamento planar'."""
    return texto[:1].upper() + texto[1:].lower() if texto else ""


def _impressao(poligonos: list[list[list[list[float]]]]) -> str:
    """Id estável para quem não tem id na fonte: muda só se o desenho mudar."""
    return hashlib.sha1(json.dumps(poligonos).encode(), usedforsecurity=False).hexdigest()[:10]


def _inteiro(valor: Any) -> int | None:
    try:
        n = round(float(str(valor).replace(",", ".")))
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


def frente_do_texto(*pistas: str) -> Frente | None:
    """Decide a frente pelo tipo de risco, nome da camada ou processo."""
    for pista in pistas:
        p = _sem_acento(pista)
        if not p:
            continue
        if "hidro" in p or (p.startswith("h") and len(p) <= 8) or any(k in p for k in ("inunda", "alaga", "enxurr")):
            return Frente.HIDROLOGICA
        if "geol" in p or any(k in p for k in ("escorreg", "desliza", "queda", "rolamento", "tombamento", "solapamento")):
            return Frente.GEOLOGICA
    return None


def _anel(coords: Any) -> list[list[float]]:
    anel = [[round(float(c[0]), CASAS), round(float(c[1]), CASAS)] for c in coords]
    if anel and anel[0] != anel[-1]:
        anel.append(anel[0])
    return anel


def _multipoligono(geometria: dict[str, Any] | None) -> list[list[list[list[float]]]]:
    if not geometria:
        return []
    tipo, coords = geometria.get("type"), geometria.get("coordinates") or []
    poligonos = [coords] if tipo == "Polygon" else coords if tipo == "MultiPolygon" else []
    saida = [[_anel(a) for a in p] for p in poligonos]
    return [p for p in saida if p and len(p[0]) >= 4]


def feicao(
    *,
    id: str,
    frente: Frente,
    grau: GrauRisco,
    processo: str,
    bairro: str,
    regiao: str,
    setor: str,
    populacao: int | None,
    fonte: str,
    poligonos: list[list[list[list[float]]]],
) -> dict[str, Any]:
    return {
        "type": "Feature",
        "properties": {
            "id": id,
            "frente": frente.value,
            "grau": f"R{int(grau)}",
            "processo": processo,
            "bairro": bairro,
            "regiao": regiao,
            "setor": setor,
            "populacao": populacao,
            "fonte": fonte,
        },
        "geometry": {"type": "MultiPolygon", "coordinates": poligonos},
    }


def areas_do_sisurb(geojson: dict[str, Any], descartes: Descartes | None = None) -> list[dict[str, Any]]:
    """Camada geológica do SISURB (pedida com f=geojson&outSR=4326)."""
    descartes = descartes if descartes is not None else Descartes()
    saida: list[dict[str, Any]] = []
    for f in geojson.get("features") or []:
        p = {k.upper(): v for k, v in (f.get("properties") or {}).items()}
        try:
            grau = GrauRisco.de_texto(_texto(p.get("RISCO")))
        except ErroDominio:
            descartes["sem grau de risco"] += 1
            continue
        poligonos = _multipoligono(f.get("geometry"))
        if not poligonos:
            descartes["sem polígono"] += 1
            continue
        processo = _frase(_texto(p.get("PROCESSO")) or _texto(p.get("TIPOLOGIA")))
        oid = _texto(p.get("OBJECTID")) or str(len(saida) + 1)
        saida.append(
            feicao(
                id=f"sisurb-geo-{oid}",
                frente=frente_do_texto(processo) or Frente.GEOLOGICA,
                grau=grau,
                processo=processo,
                bairro=_texto(p.get("BAIRRO")),
                regiao=_texto(p.get("REGIAO")),
                setor=_texto(p.get("NOME_SETOR")),
                populacao=_inteiro(p.get("POPULACAO")),
                fonte="SISURB/PJF - Risco_Geologico_2025_08",
                poligonos=poligonos,
            )
        )
    return saida


def _dados_kml(placemark: ET.Element) -> dict[str, str]:
    dados: dict[str, str] = {}
    for d in placemark.iter(f"{KML_NS}Data"):
        v = d.find(f"{KML_NS}value")
        dados[_sem_acento(d.get("name", ""))] = _texto(v.text if v is not None else "")
    for d in placemark.iter(f"{KML_NS}SimpleData"):
        dados[_sem_acento(d.get("name", ""))] = _texto(d.text)
    return dados


def _poligonos_kml(placemark: ET.Element) -> list[list[list[list[float]]]]:
    def anel(no: ET.Element | None) -> list[list[float]]:
        txt = no.findtext(f".//{KML_NS}coordinates") if no is not None else None
        pares = [t.split(",") for t in (txt or "").split()]
        return _anel([(float(c[0]), float(c[1])) for c in pares if len(c) >= 2])

    saida = []
    for pol in placemark.iter(f"{KML_NS}Polygon"):
        externo = anel(pol.find(f"{KML_NS}outerBoundaryIs"))
        if len(externo) >= 4:
            saida.append([externo, *(anel(b) for b in pol.findall(f"{KML_NS}innerBoundaryIs"))])
    return saida


def _primeiro(dados: dict[str, str], *chaves: str) -> str:
    return next((dados[c] for c in chaves if dados.get(c)), "")


def areas_do_kml(kml: bytes, descartes: Descartes | None = None) -> list[dict[str, Any]]:
    """Todas as camadas do My Maps, cada polígono com sua frente."""
    descartes = descartes if descartes is not None else Descartes()
    raiz = ET.fromstring(kml)
    saida: list[dict[str, Any]] = []
    vistos: Counter[str] = Counter()

    def visitar(no: ET.Element, camada: str) -> None:
        for filho in no:
            if filho.tag == f"{KML_NS}Folder":
                visitar(filho, _texto(filho.findtext(f"{KML_NS}name")) or camada)
            elif filho.tag == f"{KML_NS}Document":
                visitar(filho, camada)
            elif filho.tag == f"{KML_NS}Placemark":
                ler(filho, camada)

    def ler(pm: ET.Element, camada: str) -> None:
        d = _dados_kml(pm)
        processo = _frase(_primeiro(d, "processo", "tipologia"))
        frente = frente_do_texto(_primeiro(d, "tipo_risco", "tipo"), camada, processo)
        if frente is None:
            descartes["frente desconhecida"] += 1
            return
        try:
            grau = GrauRisco.de_texto(_primeiro(d, "risco", "grau_risco", "grau"))
        except ErroDominio:
            descartes["sem grau de risco"] += 1
            return
        poligonos = _poligonos_kml(pm)
        if not poligonos:
            descartes["sem polígono"] += 1
            return
        prefixo = "mymaps-hid" if frente is Frente.HIDROLOGICA else "mymaps-geo"
        base = f"{prefixo}-{_primeiro(d, 'fid', 'objectid', 'id') or _impressao(poligonos)}"
        vistos[base] += 1
        ident = base if vistos[base] == 1 else f"{base}-{vistos[base]}"  # camadas diferentes repetem o fid
        saida.append(
            feicao(
                id=ident,
                frente=frente,
                grau=grau,
                processo=processo,
                bairro=_primeiro(d, "bairro"),
                regiao=_primeiro(d, "regiao"),
                setor=_primeiro(d, "setor", "nome_setor"),
                populacao=_inteiro(_primeiro(d, "populacao")),
                fonte=f"My Maps Defesa Civil JF - {camada}" if camada else "My Maps Defesa Civil JF",
                poligonos=poligonos,
            )
        )

    visitar(raiz, "")
    return saida
