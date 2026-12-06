"""Contrato com os mapas de risco da PJF/Defesa Civil (SISURB e My Maps em KML).

Os fixtures seguem os campos vistos nas fontes reais em 06/12/2026.
"""

import json
from pathlib import Path

from tests.conftest import FIXTURES
from toro.adaptadores.areas_risco import Descartes, areas_do_kml, areas_do_sisurb, frente_do_texto
from toro.config import carregar_areas_risco
from toro.dominio.areas_risco import Frente, GrauRisco
from toro.dominio.modelos import Coordenada


def test_sisurb_vira_feicoes_geologicas_normalizadas():
    descartes = Descartes()
    feicoes = areas_do_sisurb(json.loads((FIXTURES / "sisurb_risco_geologico.geojson").read_text()), descartes)
    assert len(feicoes) == 1
    p = feicoes[0]["properties"]
    assert p == {
        "id": "sisurb-geo-1",
        "frente": "geologica",
        "grau": "R3",
        "processo": "Encosta",  # PROCESSO nulo: usa TIPOLOGIA
        "bairro": "Morro do Cristo",
        "regiao": "CENTRO",
        "setor": "MG_JUIZDEF_SR_12",
        "populacao": 120,
        "fonte": "SISURB/PJF - Risco_Geologico_2025_08",
    }
    geo = feicoes[0]["geometry"]
    assert geo["type"] == "MultiPolygon"
    assert len(geo["coordinates"][0]) == 2  # anel externo + buraco
    assert all(len(v) == 2 for v in geo["coordinates"][0][0])  # Z descartado
    assert descartes == {"sem grau de risco": 1, "sem polígono": 1}


def test_kml_separa_as_frentes_e_fecha_aneis():
    descartes = Descartes()
    feicoes = areas_do_kml((FIXTURES / "mymaps_areas_risco.kml").read_bytes(), descartes)
    por_id = {f["properties"]["id"]: f for f in feicoes}
    assert set(por_id) == {"mymaps-hid-4", "mymaps-geo-4"}
    hid = por_id["mymaps-hid-4"]["properties"]
    assert (hid["frente"], hid["grau"], hid["bairro"], hid["setor"], hid["populacao"]) == (
        "hidrologica",
        "R2",
        "ARAUJO",
        "N_21_L2_S10",
        292,
    )
    geo = por_id["mymaps-geo-4"]
    assert geo["properties"]["frente"] == "geologica"  # sem Tipo_Risco: decide pela camada
    anel = geo["geometry"]["coordinates"][0][0]
    assert anel[0] == anel[-1] and len(anel) == 5
    assert descartes == {"sem grau de risco": 1}


def test_ids_repetidos_no_kml_ganham_sufixo():
    kml = (FIXTURES / "mymaps_areas_risco.kml").read_bytes().replace("Risco Geológico</name>".encode(), b"Hidrologia 2</name>")
    ids = [f["properties"]["id"] for f in areas_do_kml(kml)]
    assert ids == ["mymaps-hid-4", "mymaps-hid-4-2"]


def test_sem_fid_o_id_vem_do_desenho_e_e_estavel():
    kml = (FIXTURES / "mymaps_areas_risco.kml").read_bytes().replace(b'<Data name="fid"><value>4</value></Data>', b"")
    ids = [f["properties"]["id"] for f in areas_do_kml(kml)]
    assert ids == [f["properties"]["id"] for f in areas_do_kml(kml)]
    assert all(len(i.rsplit("-", 1)[1]) == 10 for i in ids) and ids[0].startswith("mymaps-hid-")


def test_processo_em_caixa_de_frase():
    kml = (FIXTURES / "mymaps_areas_risco.kml").read_bytes()
    assert {f["properties"]["processo"] for f in areas_do_kml(kml)} == {"Alagamento", "Escorregamento planar"}


def test_frente_do_texto():
    assert frente_do_texto("HIDROLOGICO") is Frente.HIDROLOGICA
    assert frente_do_texto("H") is Frente.HIDROLOGICA
    assert frente_do_texto("HIDROLOG") is Frente.HIDROLOGICA
    assert frente_do_texto("", "Mapeamento de Áreas de Risco Hidrológico") is Frente.HIDROLOGICA
    assert frente_do_texto("", "Mapeamento de Áreas de Risco Geológico") is Frente.GEOLOGICA
    assert frente_do_texto("Queda de blocos") is Frente.GEOLOGICA
    assert frente_do_texto("Inundação") is Frente.HIDROLOGICA
    assert frente_do_texto("", "Pontos de apoio") is None


def test_saida_da_ferramenta_carrega_no_bot(tmp_path: Path):
    kml = areas_do_kml((FIXTURES / "mymaps_areas_risco.kml").read_bytes())
    sisurb = areas_do_sisurb(json.loads((FIXTURES / "sisurb_risco_geologico.geojson").read_text()))
    (tmp_path / "geologico.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": sisurb}))
    hid = [f for f in kml if f["properties"]["frente"] == "hidrologica"]
    (tmp_path / "hidrologico.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": hid}))
    areas = carregar_areas_risco(tmp_path)
    assert {a.id for a in areas} == {"sisurb-geo-1", "mymaps-hid-4"}
    cristo = next(a for a in areas if a.id == "sisurb-geo-1")
    assert cristo.grau is GrauRisco.R3 and cristo.contem(Coordenada(-21.758, -43.348))
    assert not cristo.contem(Coordenada(-21.755, -43.345))  # buraco
