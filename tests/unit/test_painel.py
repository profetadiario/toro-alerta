"""Painel do admin: fotografia da rodada SEM dados pessoais, e envio ao worker."""

import json

import pytest

from tests.conftest import BEIRA_RIO, CanalFalso, HttpFalso
from tests.unit.test_aplicacao import panorama
from toro.adaptadores.telegram import ROTULO_PAINEL, ErroTelegram, derivar_segredo, publicar_painel
from toro.aplicacao import monitorar
from toro.aplicacao.painel import apelidador, montar_painel
from toro.dominio.modelos import Coordenada, Inscrito, Local, ModoAviso
from toro.portas import Conversa, Instantaneo

TOKEN = "123456789:AAH-token-de-teste-123"
# Mesmo vetor de worker/test/painel.test.js
SEGREDO_PAINEL = "a546984def18845209214fe6b7923d5e3ea6a66810258a277fea7b770d519c82"
CENTRO = Coordenada(-21.7612, -43.3496)
CHAT_ID = "987654321"


def dados() -> Instantaneo:
    casa = Local("casa-da-vo", "Casa da Vó Lurdes", BEIRA_RIO, True)
    ativo = Inscrito(f"telegram:{CHAT_ID}", "telegram", CHAT_ID, "Enrique Teste", (casa,), modo=ModoAviso.DETALHADO)
    pausado = Inscrito("telegram:111", "telegram", "111", "Fulano", (), ativo=False)
    return Instantaneo(inscritos={ativo.id: ativo, pausado.id: pausado}, conversas={ativo.id: Conversa(etapa="aguardando_local")})


def painel(lim):  # type: ignore[no-untyped-def]
    p = panorama()  # rio acima da cota de transbordamento -> perigo para quem mora perto
    d = dados()
    rel = monitorar.ciclo(p, d, {"telegram": CanalFalso()}, lim)
    return rel, montar_painel(p, d, rel, lim, CENTRO, 30, apelidador("segredo"), "forte")


def test_painel_resume_rodada_usuarios_e_avisos(lim):
    rel, pn = painel(lim)
    assert rel.avisos_enviados == 1
    assert pn["ciclo"]["nivel_max"] == 3
    assert pn["usuarios"] == {
        "inscritos": 2,
        "ativos": 1,
        "com_local": 1,
        "locais": 1,
        "trajetos": 0,
        "modo_detalhado": 1,
        "em_conversa": 1,
    }
    (aviso,) = pn["avisos"]
    assert aviso["tipo"] == "subiu" and aviso["nivel"] == 3
    assert aviso["motivos"] and all("<" not in m["texto"] for m in aviso["motivos"])
    assert pn["locais"][0]["apelido"] == aviso["apelido"]
    # réplica do aviso como chegou no Telegram, com o apelido no lugar do nome
    assert aviso["modo"] == "detalhado"
    assert aviso["texto"].startswith("🔴 <b>" + aviso["apelido"] + ":")
    assert "Lurdes" not in aviso["texto"]
    assert pn["cidade"]["sinal"] == "forte"
    assert pn["cidade"]["rios"][0]["nivel_m"] is not None
    assert pn["cidade"]["mapa_pluviometros"]
    json.dumps(pn)  # precisa ir como JSON


def test_painel_nao_vaza_dado_pessoal(lim):
    _, pn = painel(lim)
    texto = json.dumps(pn, ensure_ascii=False)
    for proibido in (CHAT_ID, "Enrique", "Fulano", "Lurdes", "casa-da-vo", "telegram:", str(BEIRA_RIO.lat), str(BEIRA_RIO.lon)):
        assert proibido not in texto, proibido


def test_apelido_estavel_curto_e_depende_do_segredo():
    a, b = apelidador("s1"), apelidador("s2")
    assert a("x|y") == a("x|y")
    assert a("x|y") != b("x|y")
    assert a("x|y").startswith("#") and len(a("x|y")) == 5


def test_relatorio_nao_poe_locais_no_log(lim):
    rel, _ = painel(lim)
    assert "Lurdes" not in repr(rel) and CHAT_ID not in repr(rel)


def test_publicar_painel_usa_segredo_derivado():
    assert derivar_segredo(TOKEN, ROTULO_PAINEL) == SEGREDO_PAINEL
    http = HttpFalso({"/painel": {"ok": True}})
    publicar_painel(http, TOKEN, "https://w.dev/", {"gerado_em": "x"})
    assert http.chamadas[0][1] == "https://w.dev/painel"
    assert http.cabecalhos[0] == {"Authorization": f"Bearer {SEGREDO_PAINEL}"}


def test_publicar_painel_recusado_vira_erro():
    with pytest.raises(ErroTelegram):
        publicar_painel(HttpFalso({"/painel": {"ok": False}}), TOKEN, "https://w.dev", {})


def test_painel_traz_saude_das_fontes_e_da_rodada(lim):
    from toro.aplicacao import fontes

    p = panorama()
    d = dados()
    rel = monitorar.ciclo(p, d, {"telegram": CanalFalso()}, lim)
    saude, _ = fontes.atualizar_saude(p.agora, {fontes.RADAR}, None, p.rios)
    pn = montar_painel(p, d, rel, lim, CENTRO, 30, apelidador("s"), None, saude, {"duracao_s": 41.2, "bot_com_erro": False, "lixo": 1})
    assert set(pn["fontes"]) == {"pluviometros", "rio", "radar"}
    assert pn["fontes"]["radar"]["fora_desde"] == p.agora.isoformat() and pn["fontes"]["radar"]["ultimo_ok"] is None
    assert pn["fontes"]["rio"]["parado_h"] is None and pn["fontes"]["rio"]["igual_desde"]
    assert pn["fontes"]["pluviometros"]["total"] == len(p.leituras)
    assert pn["rodada"] == {"duracao_s": 41.2, "bot_com_erro": False}
    json.dumps(pn)
