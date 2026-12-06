"""Geocodifica pontos de alagamento novos (ferramenta de manutenção da base).

Uso: python ferramentas/geocodificar_pontos.py ferramentas/pontos_novos.json

Cada item: {"id", "tipo": "cruzamento"|"rua"|"bairro", "ruas": [...], "bairro"}.
- cruzamento: nó do OpenStreetMap compartilhado pelas duas vias (Overpass).
- rua: Nominatim "rua, bairro, Juiz de Fora" (ponto da via, aproximado).
- bairro: Nominatim "bairro, Juiz de Fora".
Imprime JSON com lat/lon e de onde veio cada coordenada. Roda no GitHub
Actions (workflow geocodificar), porque precisa de acesso à internet aberta.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request

UA = "toro-alerta/1.0 (+https://github.com/profetadiario/toro-alerta)"
CAIXA = (-21.95, -43.55, -21.60, -43.20)  # sul, oeste, norte, leste (JF)
OVERPASSES = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]
NOMINATIM = "https://nominatim.openstreetmap.org/search"


def pedir(url: str, dados: bytes | None = None) -> object:
    req = urllib.request.Request(url, data=dados, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())


def nominatim(q: str) -> dict | None:
    s, o, n, l = CAIXA
    p = {"q": q, "format": "jsonv2", "limit": 1, "countrycodes": "br", "viewbox": f"{o},{n},{l},{s}", "bounded": 1}
    time.sleep(1.2)
    r = pedir(f"{NOMINATIM}?{urllib.parse.urlencode(p)}")
    return r[0] if isinstance(r, list) and r else None


def nome_regex(rua: str) -> str:
    # tira o tipo (Rua, Avenida, Estrada...) e títulos; o resto vira regex sem acento-sensível
    partes = [w for w in rua.split() if w.lower().strip(".") not in {"rua", "r", "avenida", "av", "estrada", "doutor", "dr", "presidente", "sargento", "senador", "padre"}]
    trocas = {"a": "[aáâã]", "e": "[eéê]", "i": "[ií]", "o": "[oóôõ]", "u": "[uú]", "c": "[cç]"}
    alvo = " ".join(partes).lower()
    return "".join(trocas.get(ch, ch) for ch in alvo)


def cruzamento(ruas: list[str]) -> dict | None:
    s, o, n, l = CAIXA
    a, b = (nome_regex(r) for r in ruas[:2])
    q = f"""[out:json][timeout:30];
way["highway"]["name"~"{a}",i]({s},{o},{n},{l})->.a;
way["highway"]["name"~"{b}",i]({s},{o},{n},{l})->.b;
node(w.a)(w.b);
out;"""
    r: object = None
    for tentativa in range(6):  # servidores públicos do Overpass dão 502/429 com frequência
        try:
            r = pedir(OVERPASSES[tentativa % len(OVERPASSES)], urllib.parse.urlencode({"data": q}).encode())
            break
        except Exception:  # noqa: BLE001
            time.sleep(3 * (tentativa + 1))
    else:
        raise RuntimeError("Overpass indisponível")
    nos = r.get("elements", []) if isinstance(r, dict) else []
    if not nos:
        return None
    lat = sum(x["lat"] for x in nos) / len(nos)
    lon = sum(x["lon"] for x in nos) / len(nos)
    return {"lat": round(lat, 5), "lon": round(lon, 5), "fonte": f"overpass ({len(nos)} nó(s) em comum)"}


def main() -> None:
    itens = json.load(open(sys.argv[1], encoding="utf-8"))
    saida = []
    for it in itens:
        res = None
        try:
            if it["tipo"] == "cruzamento":
                res = cruzamento(it["ruas"])
                if res is None:  # sem nó em comum: cai para a primeira rua
                    it = {**it, "tipo": "rua"}
            if res is None and it["tipo"] == "rua":
                achado = None
                for nome in it["ruas"][:1] + it.get("variantes", []):
                    achado = achado or nominatim(f"{nome}, {it.get('bairro', '')}, Juiz de Fora, MG") or nominatim(f"{nome}, Juiz de Fora, MG")
                if achado:
                    res = {"lat": round(float(achado["lat"]), 5), "lon": round(float(achado["lon"]), 5), "fonte": "nominatim: " + achado["display_name"][:120]}
            if res is None and it["tipo"] == "bairro":
                achado = nominatim(f"{it['bairro']}, Juiz de Fora, MG")
                if achado:
                    res = {"lat": round(float(achado["lat"]), 5), "lon": round(float(achado["lon"]), 5), "fonte": "nominatim: " + achado["display_name"][:120]}
        except Exception as e:  # noqa: BLE001 - ferramenta: registra e segue
            res = {"erro": str(e)[:200]}
        saida.append({"id": it["id"], "tipo": it["tipo"], **(res or {"erro": "não encontrado"})})
        print(json.dumps(saida[-1], ensure_ascii=False), flush=True)
    print("RESULTADO=" + json.dumps(saida, ensure_ascii=False))


if __name__ == "__main__":
    main()
