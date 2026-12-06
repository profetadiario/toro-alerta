"""Baixa os mapas de risco da Prefeitura/Defesa Civil de JF e grava a base do bot.

Uso: python ferramentas/baixar_areas_risco.py [pasta_saida]   (padrão: config/areas_risco)

Grava uma base por frente:
- geologico.geojson   (deslizamento): camadas geológicas do My Maps; se vierem
  vazias, usa o SISURB da PJF.
- hidrologico.geojson (inundação/alagamento): camadas hidrológicas do My Maps.

Roda no GitHub Actions (workflow areas-risco), porque precisa de internet aberta.
Imprime um resumo por frente e grau. Não apaga uma base existente se a fonte
vier vazia.
"""

from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from toro.adaptadores.areas_risco import Descartes, areas_do_kml, areas_do_sisurb

UA = "toro-alerta/1.0 (+https://github.com/profetadiario/toro-alerta)"
SISURB = "https://sisurb.pjf.mg.gov.br/server/rest/services/SISURB_dcivil/Risco_Geol%C3%B3gico_2025_08/MapServer/0/query"
MYMAPS_MID = "1WONsDYluWx8kJKU5kl5G3fLEdS6u6z0"
MYMAPS_KML = f"https://www.google.com/maps/d/kml?mid={MYMAPS_MID}&forcekml=1"
MYMAPS_VER = f"https://www.google.com/maps/d/viewer?mid={MYMAPS_MID}"
PAGINA = 1000


def pedir(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        dados: bytes = r.read()
        return dados


def baixar_sisurb() -> dict[str, Any]:
    feicoes: list[Any] = []
    while True:
        q = {
            "where": "1=1",
            "outFields": "*",
            "outSR": "4326",
            "returnZ": "false",
            "orderByFields": "OBJECTID",
            "resultOffset": str(len(feicoes)),
            "resultRecordCount": str(PAGINA),
            "f": "geojson",
        }
        pagina = json.loads(pedir(f"{SISURB}?{urllib.parse.urlencode(q)}"))
        novas = pagina.get("features") or []
        feicoes += novas
        if len(novas) < PAGINA and not pagina.get("exceededTransferLimit"):
            return {"type": "FeatureCollection", "features": feicoes}


def gravar(arquivo: Path, feicoes: list[dict[str, Any]], fontes: list[str]) -> None:
    if not feicoes:
        print(f"!! {arquivo.name}: nenhuma área; arquivo existente mantido")
        return
    feicoes = sorted(feicoes, key=lambda f: f["properties"]["id"])
    colecao = {
        "type": "FeatureCollection",
        "metadados": {
            "fontes": fontes,
            "baixado_em": datetime.now(UTC).strftime("%Y-%m-%d"),
            "total": len(feicoes),
            "aviso": "Mapeamento oficial da Defesa Civil de Juiz de Fora. Use como referência; não substitui alerta oficial.",
        },
        "features": feicoes,
    }
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    # uma feição por linha: diffs legíveis quando a Defesa Civil atualizar o mapa
    linhas = ",\n".join(json.dumps(f, ensure_ascii=False, separators=(",", ":")) for f in feicoes)
    cabecalho = json.dumps({k: v for k, v in colecao.items() if k != "features"}, ensure_ascii=False)[:-1]
    arquivo.write_text(f'{cabecalho}, "features": [\n{linhas}\n]}}\n', encoding="utf-8")
    json.loads(arquivo.read_text(encoding="utf-8"))  # garante JSON válido
    graus = Counter(f["properties"]["grau"] for f in feicoes)
    print(f"{arquivo.name}: {len(feicoes)} áreas · " + " ".join(f"{g}={graus[g]}" for g in sorted(graus)))


def main() -> int:
    saida = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("config/areas_risco")

    desc_kml = Descartes()
    try:
        kml = areas_do_kml(pedir(MYMAPS_KML), desc_kml)
        camadas = Counter((f["properties"]["frente"], f["properties"]["fonte"]) for f in kml)
        for (frente, fonte), n in sorted(camadas.items()):
            print(f"My Maps · {frente} · {fonte}: {n}")
    except Exception as e:
        print(f"!! My Maps falhou: {e!r}")
        kml = []
    if desc_kml:
        print(f"My Maps descartadas: {dict(desc_kml)}")

    # Geológico: o My Maps é o mais novo e completo (jan/2026). O SISURB
    # (ago/2025) fica de reserva; ele nem sempre resolve fora do Brasil.
    geo = [f for f in kml if f["properties"]["frente"] == "geologica"]
    fontes_geo = [MYMAPS_VER]
    if not geo:
        desc_sis = Descartes()
        try:
            geo = areas_do_sisurb(baixar_sisurb(), desc_sis)
            fontes_geo = [SISURB.rsplit("/query", 1)[0]]
            print(f"SISURB: {len(geo)} áreas")
        except Exception as e:
            print(f"!! SISURB falhou: {e!r}")
        if desc_sis:
            print(f"SISURB descartadas: {dict(desc_sis)}")

    gravar(saida / "geologico.geojson", geo, fontes_geo)
    gravar(saida / "hidrologico.geojson", [f for f in kml if f["properties"]["frente"] == "hidrologica"], [MYMAPS_VER])
    return 1 if not kml and not geo else 0  # falha só se nenhuma fonte respondeu


if __name__ == "__main__":
    raise SystemExit(main())
