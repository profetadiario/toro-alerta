"""Contrato com ViaCEP e Nominatim usando respostas reais capturadas em 06/12/2026."""

import json

import pytest

from tests.conftest import FIXTURES, HttpFalso
from toro.adaptadores.geocodificacao import (
    URL_NOMINATIM,
    ErroGeocodificacao,
    GeocodificadorBrasil,
    caixa_em_volta,
    descricao_curta,
    extrair_cep,
)
from toro.dominio.modelos import Coordenada

CENTRO = Coordenada(-21.7612, -43.3496)
CAIXA = caixa_em_volta(CENTRO, 30)


def fixture(nome):  # type: ignore[no-untyped-def]
    return json.loads((FIXTURES / nome).read_text(encoding="utf-8"))


class Tempo:
    """Relógio e pausa falsos para verificar o intervalo do Nominatim sem esperar de verdade."""

    def __init__(self) -> None:
        self.t = 100.0
        self.pausas: list[float] = []

    def relogio(self) -> float:
        return self.t

    def dormir(self, s: float) -> None:
        self.pausas.append(s)
        self.t += s


def geo(http, tempo=None):  # type: ignore[no-untyped-def]
    tempo = tempo or Tempo()
    return GeocodificadorBrasil(http, "Juiz de Fora", "MG", CAIXA, dormir=tempo.dormir, relogio=tempo.relogio)


# ---------------- funções puras ----------------


@pytest.mark.parametrize(
    "texto, cep",
    [("36015-000", "36015000"), (" 36015000 ", "36015000"), ("3601-5000", None), ("rua 36015-000", None), ("", None)],
)
def test_extrair_cep(texto, cep):
    assert extrair_cep(texto) == cep


def test_descricao_curta_corta_na_cidade():
    nome = "Rua Halfeld, Santos Anjos, Centro, Juiz de Fora, Minas Gerais, Região Sudeste, 36010-902, Brasil"
    assert descricao_curta(nome, "Juiz de Fora") == "Rua Halfeld, Santos Anjos, Centro"
    assert descricao_curta("A, B, C, D, E", "Outra") == "A, B, C"


def test_caixa_em_volta_contem_o_centro_e_tem_o_tamanho_certo():
    oeste, norte, leste, sul = CAIXA
    assert oeste < CENTRO.lon < leste and sul < CENTRO.lat < norte
    assert Coordenada(norte, CENTRO.lon).distancia_km(CENTRO) == pytest.approx(30, rel=0.01)
    assert Coordenada(CENTRO.lat, leste).distancia_km(CENTRO) == pytest.approx(30, rel=0.01)


# ---------------- endereço ----------------


def test_endereco_vai_ao_nominatim_com_cidade_e_caixa():
    http = HttpFalso({"nominatim": fixture("nominatim_halfeld_centro.json")})
    achados = geo(http).buscar("  Rua   Halfeld,  Centro ")
    _, url, params = http.chamadas[0]
    assert url == URL_NOMINATIM
    assert params["q"] == "Rua Halfeld, Centro, Juiz de Fora, MG"
    assert params["bounded"] == 1 and params["countrycodes"] == "br"
    assert params["viewbox"].count(",") == 3
    assert len(achados) == 3
    assert achados[0].descricao == "Rua Halfeld, Santos Anjos, Centro"
    assert achados[0].posicao == Coordenada(-21.7609208, -43.3478122)


def test_endereco_que_ja_cita_a_cidade_nao_repete():
    http = HttpFalso({"nominatim": []})
    geo(http).buscar("Rua Halfeld, juiz de fora")
    assert http.chamadas[0][2]["q"] == "Rua Halfeld, juiz de fora"


def test_endereco_inexistente_devolve_vazio():
    assert geo(HttpFalso({"nominatim": fixture("nominatim_vazio.json")})).buscar("xyzzy") == []


def test_consulta_vazia_nao_chama_a_rede():
    http = HttpFalso()
    assert geo(http).buscar("   ") == []
    assert http.chamadas == []


def test_consulta_gigante_e_cortada():
    http = HttpFalso({"nominatim": []})
    geo(http).buscar("a" * 1000)
    assert len(http.chamadas[0][2]["q"]) <= 200 + len(", Juiz de Fora, MG")


@pytest.mark.parametrize(
    "resposta",
    [
        {"erro": "formato"},
        [{"lat": "abc", "lon": "-43", "display_name": "x"}],
        [{"lat": "-95", "lon": "-43", "display_name": "x"}],
        [{"lat": "-21", "lon": "-43", "display_name": ""}],
    ],
)
def test_resposta_estranha_do_nominatim_vira_erro_claro(resposta):
    with pytest.raises(ErroGeocodificacao, match="Nominatim"):
        geo(HttpFalso({"nominatim": resposta})).buscar("Rua X")


def test_respeita_um_pedido_por_segundo_no_nominatim():
    tempo = Tempo()
    g = geo(HttpFalso({"nominatim": []}), tempo)
    g.buscar("Rua A")
    g.buscar("Rua B")
    tempo.t += 5
    g.buscar("Rua C")
    assert tempo.pausas == [pytest.approx(1.1)]


# ---------------- CEP ----------------


def test_cep_usa_viacep_e_depois_nominatim():
    http = HttpFalso({"viacep": fixture("viacep_centro.json"), "nominatim": fixture("nominatim_santo_antonio.json")})
    achados = geo(http).buscar("36015-000")
    assert "viacep.com.br/ws/36015000/json" in http.chamadas[0][1]
    assert http.chamadas[1][2]["q"] == "Rua Santo Antônio, Centro, Juiz de Fora, MG"
    assert achados[0].descricao == "Rua Santo Antônio, Centro (CEP 36015-000)"
    assert achados[0].posicao == Coordenada(-21.7560924, -43.3525217)


def test_cep_tenta_sem_bairro_quando_nao_acha():
    respostas = iter([[], fixture("nominatim_santo_antonio.json")])
    http = HttpFalso({"viacep": fixture("viacep_centro.json"), "nominatim": lambda _url: next(respostas)})
    achados = geo(http).buscar("36015000")
    consultas = [c[2]["q"] for c in http.chamadas if c[1] == URL_NOMINATIM]
    assert consultas == ["Rua Santo Antônio, Centro, Juiz de Fora, MG", "Rua Santo Antônio, Juiz de Fora, MG"]
    assert achados


def test_cep_sem_ponto_no_mapa_devolve_vazio():
    http = HttpFalso({"viacep": fixture("viacep_centro.json"), "nominatim": []})
    assert geo(http).buscar("36015-000") == []


def test_cep_inexistente_devolve_vazio_sem_chamar_o_mapa():
    http = HttpFalso({"viacep": fixture("viacep_inexistente.json")})
    assert geo(http).buscar("99999-999") == []
    assert len(http.chamadas) == 1


def test_cep_de_outra_cidade_devolve_vazio():
    outra = fixture("viacep_centro.json") | {"localidade": "Belo Horizonte"}
    http = HttpFalso({"viacep": outra})
    assert geo(http).buscar("30130-000") == []


def test_cep_geral_da_cidade_sem_rua_busca_pela_cidade():
    geral = fixture("viacep_centro.json") | {"logradouro": "", "bairro": ""}
    http = HttpFalso({"viacep": geral, "nominatim": fixture("nominatim_halfeld_centro.json")})
    achados = geo(http).buscar("36000-000")
    assert http.chamadas[1][2]["q"] == "Juiz de Fora, MG"
    assert achados[0].descricao.startswith("Juiz de Fora (CEP")


def test_resposta_estranha_do_viacep_vira_erro_claro():
    with pytest.raises(ErroGeocodificacao, match="ViaCEP"):
        geo(HttpFalso({"viacep": {"cep": "x"}})).buscar("36015-000")


def test_viacep_fora_do_ar_tenta_o_cep_no_nominatim():
    from toro.adaptadores.http import ErroHttp

    http = HttpFalso({"viacep": ErroHttp("https://viacep.com.br -> HTTP 503"), "nominatim": fixture("nominatim_santo_antonio.json")})
    achados = geo(http).buscar("36015-000")
    assert achados and "nominatim" in http.chamadas[-1][1] and "36015-000" in str(http.chamadas[-1])
