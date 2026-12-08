"""Gera as camadas fixas do mapa do painel (dados públicos) para o worker.

    python ferramentas/camadas_mapa.py worker/public

Saída em worker/public/camadas/ (servida pelo worker como arquivo estático):
- geologico.json / hidrologico.json: áreas de risco da Defesa Civil de JF,
  só com grau, processo e bairro, coordenadas arredondadas (~10 m);
- pontos.json: pontos que já alagaram (config/pontos_alagamento.json);
- rio.json: traçado do Paraibuna (config/rio_paraibuna.json).

Roda no deploy (workflow webhook); a pasta não vai para o git.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[1]
CONFIG = RAIZ / "config"
CASAS = 4


def _arredondar(c: Any) -> Any:
    if isinstance(c[0], (int, float)):
        return [round(c[0], CASAS), round(c[1], CASAS)]
    saida = [_arredondar(x) for x in c]
    if saida and isinstance(saida[0][0], float):  # anel: tira pontos repetidos seguidos
        anel = [saida[0]]
        for p in saida[1:]:
            if p != anel[-1]:
                anel.append(p)
        saida = anel
    return saida


def areas(nome: str) -> dict[str, Any]:
    bruto = json.loads((CONFIG / "areas_risco" / f"{nome}.geojson").read_text(encoding="utf-8"))
    feicoes = []
    for f in bruto["features"]:
        pr = f.get("properties") or {}
        geo = f.get("geometry") or {}
        if not geo.get("coordinates"):
            continue
        feicoes.append(
            {
                "type": "Feature",
                "properties": {"grau": pr.get("grau"), "processo": pr.get("processo"), "bairro": pr.get("bairro")},
                "geometry": {"type": geo["type"], "coordinates": _arredondar(geo["coordinates"])},
            }
        )
    return {"type": "FeatureCollection", "features": feicoes}


def pontos() -> list[dict[str, Any]]:
    bruto = json.loads((CONFIG / "pontos_alagamento.json").read_text(encoding="utf-8"))
    return [{k: p.get(k) for k in ("nome", "bairro", "lat", "lon", "datas", "causa")} for p in bruto]


def rio() -> dict[str, Any]:
    bruto = json.loads((CONFIG / "rio_paraibuna.json").read_text(encoding="utf-8"))
    return {"nome": bruto.get("nome"), "trechos": bruto["trechos"]}


def main(destino: str) -> int:
    pasta = Path(destino) / "camadas"
    pasta.mkdir(parents=True, exist_ok=True)
    saidas = {
        "geologico.json": areas("geologico"),
        "hidrologico.json": areas("hidrologico"),
        "pontos.json": pontos(),
        "rio.json": rio(),
    }
    for nome, dado in saidas.items():
        (pasta / nome).write_text(json.dumps(dado, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        print(f"{nome}: {(pasta / nome).stat().st_size / 1024:.0f} KB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "worker/public"))
