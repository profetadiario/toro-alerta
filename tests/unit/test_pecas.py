"""Rede de contenção: cada serviço externo vigiado, aviso só ao admin."""

from datetime import timedelta

import pytest

from tests.conftest import AGORA, HttpFalso
from toro.adaptadores.http import ClienteHttpVigiado, ErroHttp
from toro.aplicacao import pecas
from toro.apresentacao import mensagens as txt

SERIE = "https://mapservices.cemaden.gov.br/MapaInterativoWS/resources/horario/3577/167"
VIACEP = "https://viacep.com.br/ws/36010000/json/"


def rodada(url: str, ok: int = 0, falhas: int = 0, erro: Exception | None = None) -> pecas.Registro:
    r = pecas.Registro()
    for _ in range(ok):
        r.anotar(url, None)
    for _ in range(falhas):
        r.anotar(url, erro or ErroHttp("mapservices.cemaden.gov.br -> HTTP 503"))
    return r


def test_peca_pelo_endereco_e_erro_sem_url_nem_token():
    assert pecas.peca_da_url(SERIE).id == "cemaden_serie"
    assert pecas.peca_da_url("https://resources.cemaden.gov.br/dados/327mi_24.json").id == "cemaden_rio"
    assert pecas.peca_da_url("https://api.telegram.org/bot1:AA/getUpdates").id == "telegram"
    assert pecas.peca_da_url("https://toro.exemplo.workers.dev/getUpdates").id == "worker"
    assert pecas.peca_da_url("https://exemplo.com/x") is None
    assert pecas.tipo_do_erro(ErroHttp("x -> HTTP 502")) == ("HTTP 502", 502)
    assert pecas.tipo_do_erro(TimeoutError("timed out"))[0] == "tempo esgotado"
    assert pecas.tipo_do_erro(ValueError("Expecting value"))[0] == "resposta inválida"


def test_critica_fora_de_vez_avisa_na_hora_lembra_e_avisa_quando_volta():
    estado, avisos = pecas.julgar(AGORA, rodada(SERIE, falhas=22), None)
    assert [(a.peca.id, a.tipo) for a in avisos] == [("cemaden_serie", "caiu")]
    assert estado["cemaden_serie"]["situacao"] == "fora" and estado["cemaden_serie"]["erro"] == "HTTP 503"
    _, avisos = pecas.julgar(AGORA + timedelta(minutes=5), rodada(SERIE, falhas=22), estado)
    assert avisos == []  # não repete
    e2, avisos = pecas.julgar(AGORA + timedelta(hours=3), rodada(SERIE, falhas=22), estado)
    assert [a.tipo for a in avisos] == ["lembrete"]
    e3, avisos = pecas.julgar(AGORA + timedelta(hours=3, minutes=5), rodada(SERIE, ok=22), e2)
    assert [a.tipo for a in avisos] == ["voltou"] and e3["cemaden_serie"]["situacao"] == "ok"
    assert e3["cemaden_serie"]["avisado_em"] is None


def test_falha_parcial_so_na_segunda_rodada_e_pouca_falha_nao_conta():
    e1, avisos = pecas.julgar(AGORA, rodada(SERIE, ok=14, falhas=8), None)
    assert avisos == [] and e1["cemaden_serie"]["situacao"] == "parcial"
    _, avisos = pecas.julgar(AGORA + timedelta(minutes=5), rodada(SERIE, ok=14, falhas=8), e1)
    assert [(a.tipo, a.falhas, a.chamadas) for a in avisos] == [("caiu", 8, 22)]
    e, avisos = pecas.julgar(AGORA, rodada(SERIE, ok=20, falhas=2), None)
    assert avisos == [] and e["cemaden_serie"]["situacao"] == "ok"


def test_apoio_so_na_terceira_rodada_e_sem_chamada_nada_muda():
    e = None
    for i in range(2):
        e, avisos = pecas.julgar(AGORA + timedelta(minutes=5 * i), rodada(VIACEP, falhas=1), e)
        assert avisos == []
    parado, avisos = pecas.julgar(AGORA + timedelta(minutes=30), pecas.Registro(), e)
    assert avisos == [] and parado == e
    _, avisos = pecas.julgar(AGORA + timedelta(minutes=35), rodada(VIACEP, falhas=1), parado)
    assert [(a.peca.id, a.tipo) for a in avisos] == [("viacep", "caiu")]


def test_telegram_4xx_de_um_chat_nao_e_queda():
    r = rodada("https://api.telegram.org/botX/sendMessage", falhas=3, erro=ErroHttp("api.telegram.org -> HTTP 403"))
    e, avisos = pecas.julgar(AGORA, r, None)
    assert avisos == [] and e["telegram"]["situacao"] == "ok"
    r = rodada("https://api.telegram.org/botX/sendMessage", falhas=1, erro=ErroHttp("api.telegram.org -> HTTP 502"))
    _, avisos = pecas.julgar(AGORA, r, None)
    assert [a.tipo for a in avisos] == ["caiu"]


def test_status_estragado_nao_derruba():
    e, _ = pecas.julgar(AGORA, rodada(SERIE, ok=1), {"cemaden_serie": "lixo", "radar": {"avisado_em": "ontem"}})
    assert e["cemaden_serie"]["situacao"] == "ok"


def test_cliente_vigiado_anota_e_repassa_o_erro():
    reg = pecas.Registro()
    http = ClienteHttpVigiado(HttpFalso({"viacep": {"cep": "1"}, "mapservices": ErroHttp("x -> HTTP 500")}), reg)
    assert http.obter_json(VIACEP) == {"cep": "1"}
    with pytest.raises(ErroHttp):
        http.obter_json(SERIE)
    assert reg.por_peca["viacep"].ok == 1 and reg.por_peca["cemaden_serie"].falhas == 1


def test_texto_ao_admin_diz_o_que_caiu_o_erro_e_o_plano_b():
    _, avisos = pecas.julgar(AGORA, rodada(SERIE, falhas=22), None)
    t = txt.admin_pecas(avisos, lambda d: "14:05")
    assert "🔴 <b>Falha</b>: Cemaden: chuva hora a hora das estações" in t
    assert "HTTP 503 · todas as chamadas · desde 14:05" in t
    assert "Enquanto isso: a estação sem série" in t
    painel = pecas.para_o_painel(pecas.julgar(AGORA, rodada(SERIE, falhas=22), None)[0])
    assert painel[0]["id"] == "cemaden_serie" and painel[0]["situacao"] == "fora"
