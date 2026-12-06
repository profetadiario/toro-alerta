"""Áreas de risco: regra de ponto-no-polígono e carga da base."""

import json

import pytest

from toro.config import Configuracao, carregar_areas_risco
from toro.dominio.areas_risco import AreaRisco, Frente, GrauRisco, areas_no_ponto
from toro.dominio.modelos import Coordenada, ErroDominio

QUADRADO = ((-43.35, -21.76), (-43.34, -21.76), (-43.34, -21.75), (-43.35, -21.75), (-43.35, -21.76))
BURACO = ((-43.346, -21.756), (-43.344, -21.756), (-43.344, -21.754), (-43.346, -21.754), (-43.346, -21.756))
DENTRO = Coordenada(-21.758, -43.348)
NO_BURACO = Coordenada(-21.755, -43.345)
FORA = Coordenada(-21.70, -43.30)


def area(id: str = "a", frente: Frente = Frente.GEOLOGICA, grau: GrauRisco = GrauRisco.R3, aneis=(QUADRADO,)) -> AreaRisco:  # type: ignore[no-untyped-def]
    return AreaRisco(id, frente, grau, "Escorregamento", "Morro do Cristo", "S1", (tuple(aneis),))


def test_ponto_dentro_fora_e_no_buraco():
    a = area(aneis=(QUADRADO, BURACO))
    assert a.contem(DENTRO)
    assert not a.contem(FORA)
    assert not a.contem(NO_BURACO)
    assert a.caixa == (-43.35, -21.76, -43.34, -21.75)


def test_areas_no_ponto_filtra_frente_e_grau_e_ordena_pela_mais_grave():
    areas = (
        area("r2", grau=GrauRisco.R2),
        area("r4", grau=GrauRisco.R4),
        area("hid", frente=Frente.HIDROLOGICA, grau=GrauRisco.R1),
    )
    assert [a.id for a in areas_no_ponto(DENTRO, areas)] == ["r4", "r2", "hid"]
    assert [a.id for a in areas_no_ponto(DENTRO, areas, Frente.GEOLOGICA, GrauRisco.R3)] == ["r4"]
    assert [a.id for a in areas_no_ponto(DENTRO, areas, Frente.HIDROLOGICA)] == ["hid"]
    assert areas_no_ponto(FORA, areas) == ()


@pytest.mark.parametrize(("texto", "grau"), [("R1", GrauRisco.R1), ("r4", GrauRisco.R4), ("Risco R3", GrauRisco.R3), ("2", GrauRisco.R2)])
def test_grau_de_texto(texto, grau):
    assert GrauRisco.de_texto(texto) == grau


@pytest.mark.parametrize("texto", ["", "-", "R5", "R0", "R12"])
def test_grau_invalido(texto):
    with pytest.raises(ErroDominio):
        GrauRisco.de_texto(texto)


def test_area_invalida_nao_nasce():
    with pytest.raises(ErroDominio):
        area(aneis=(((0.0, 0.0), (1.0, 0.0), (0.0, 0.0)),))
    with pytest.raises(ErroDominio):
        area(id="")
    with pytest.raises(ErroDominio):
        area(aneis=(((-200.0, 0.0), (1.0, 0.0), (1.0, 1.0), (-200.0, 0.0)),))


def colecao(*feicoes):  # type: ignore[no-untyped-def]
    return json.dumps({"type": "FeatureCollection", "features": list(feicoes)})


def feicao(id: str, frente: str, grau: str = "R3"):  # type: ignore[no-untyped-def]
    return {
        "type": "Feature",
        "properties": {"id": id, "frente": frente, "grau": grau, "processo": "x", "bairro": "b", "setor": "s", "populacao": 3},
        "geometry": {"type": "MultiPolygon", "coordinates": [[[list(p) for p in QUADRADO]]]},
    }


def test_carrega_as_duas_frentes(tmp_path):
    (tmp_path / "geologico.geojson").write_text(colecao(feicao("g1", "geologica", "R4")))
    (tmp_path / "hidrologico.geojson").write_text(colecao(feicao("h1", "hidrologica", "R1")))
    areas = carregar_areas_risco(tmp_path)
    assert {(a.id, a.frente, a.grau) for a in areas} == {("g1", Frente.GEOLOGICA, GrauRisco.R4), ("h1", Frente.HIDROLOGICA, GrauRisco.R1)}
    assert all(a.contem(DENTRO) for a in areas)


def test_pasta_vazia_e_frente_sem_carga(tmp_path):
    assert carregar_areas_risco(tmp_path / "nao_existe") == ()


def test_frente_trocada_ou_id_repetido_erra(tmp_path):
    (tmp_path / "geologico.geojson").write_text(colecao(feicao("h1", "hidrologica")))
    with pytest.raises(ValueError, match="frente"):
        carregar_areas_risco(tmp_path)
    (tmp_path / "geologico.geojson").write_text(colecao(feicao("x", "geologica")))
    (tmp_path / "hidrologico.geojson").write_text(colecao(feicao("x", "hidrologica")))
    with pytest.raises(ValueError, match="repetidos"):
        carregar_areas_risco(tmp_path)


def test_base_versionada_carrega(tmp_path):
    """A base em config/areas_risco precisa sempre carregar (vazia ou não)."""
    from tests.conftest import CONFIG

    areas = Configuracao(CONFIG).areas_risco
    assert all(isinstance(a, AreaRisco) for a in areas)
