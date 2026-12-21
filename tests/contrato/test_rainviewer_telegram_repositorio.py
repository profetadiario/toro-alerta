import json
from dataclasses import replace
from datetime import UTC, timedelta

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from tests.conftest import AGORA, BEIRA_RIO, CONFIG, FIXTURES, PRACA_SAO_MATEUS, HttpFalso
from toro.adaptadores.rainviewer import (
    MetaDTO,
    RadarRainViewer,
    carregar_paleta,
    coordenada_do_pixel,
    pixel_global,
)
from toro.adaptadores.repositorio import (
    ErroRepositorio,
    RepositorioCriptografado,
    RepositorioMemoria,
    desserializar,
)
from toro.adaptadores.telegram import CanalTelegram, escapar
from toro.dominio.modelos import Coordenada, Inscrito, Local, NivelRisco
from toro.dominio.politica import EstadoAviso
from toro.dominio.radar import dbz_para_mm_h
from toro.portas import Botao, Conversa, Instantaneo, MensagemSaida

# ---------------- RainViewer ----------------


def radar(relogio=None) -> RadarRainViewer:  # type: ignore[no-untyped-def]
    meta = json.loads((FIXTURES / "rainviewer_meta.json").read_text())
    tile = (FIXTURES / "rainviewer_tile_48_71.png").read_bytes()
    return RadarRainViewer(HttpFalso({"weather-maps.json": meta, ".png": tile}), CONFIG / "rainviewer_cores.csv", relogio)


def test_radar_e_adiantado_pelo_atraso_do_quadro():
    r = radar()
    assert r.horario is not None
    r.relogio = lambda: r.horario + timedelta(minutes=15)  # type: ignore[operator]
    assert r.atraso_min() == 15
    ponto = Coordenada(-21.76, -43.35)
    gx, gy = pixel_global(ponto)
    r._movimento[(int(gx) // 30, int(gy) // 30)] = (1.0, -0.5)  # chuva indo para leste-nordeste
    x, y = r._pixel_agora(ponto)
    # mede onde a chuva estava 15 min antes: 15 px a oeste e 7,5 px ao sul
    assert (round(x - gx, 1), round(y - gy, 1)) == (-15.0, 7.5)
    r.relogio = lambda: r.horario + timedelta(hours=2)  # type: ignore[operator]
    assert r.atraso_min() == 30  # atraso grande demais não vira extrapolação longa


def test_paleta_oficial_carrega_e_mapeia_dbz():
    paleta = carregar_paleta(CONFIG / "rainviewer_cores.csv")
    assert len(paleta) > 50
    assert min(paleta.values()) >= -32 and max(paleta.values()) <= 95


def test_amostra_radar_com_tile_real():
    r = radar()
    assert r.horario is not None and r.horario.tzinfo is UTC
    a = r.amostrar(Coordenada(-21.76, -43.35), raio_km=10, dbz_forte=45)
    assert a.dbz_max is None or -32 <= a.dbz_max <= 95
    assert a.km_ate_nucleo_forte is None or a.km_ate_nucleo_forte <= 10


def test_previsao_com_tile_real_nao_quebra_e_reaproveita_movimento():
    r = radar()
    p1 = r.previsao(PRACA_SAO_MATEUS)
    p2 = r.previsao(BEIRA_RIO)
    assert p1 is not None and p2 is not None
    assert p1.mm_h_agora >= 0 and (p1.min_ate_parar is None or 5 <= p1.min_ate_parar <= 60)
    assert len(r._movimento) == 1  # pontos da mesma região usam o mesmo cálculo de movimento


def test_projecao_ida_e_volta():
    px, py = pixel_global(PRACA_SAO_MATEUS)
    volta = coordenada_do_pixel(px, py)
    assert volta.distancia_km(PRACA_SAO_MATEUS) < 0.01


def test_meta_com_caminho_suspeito_e_rejeitada():
    with pytest.raises(ValidationError):
        MetaDTO.model_validate({"host": "https://x.com", "radar": {"past": [{"time": 1796559600, "path": "/../etc"}]}})


@pytest.mark.parametrize(("dbz", "mm_h"), [(45, 23.7), (50, 48.6), (35, 5.6)])
def test_conversao_marshall_palmer(dbz, mm_h):
    assert dbz_para_mm_h(dbz) == pytest.approx(mm_h, abs=0.2)


# ---------------- Telegram ----------------


def update(uid, texto=None, loc=None, tipo="private", bot=False):  # type: ignore[no-untyped-def]
    msg = {"message_id": uid, "chat": {"id": 42, "type": tipo}, "from": {"id": 42, "is_bot": bot, "first_name": "Ana"}}
    if texto is not None:
        msg["text"] = texto
    if loc is not None:
        msg["location"] = {"latitude": loc[0], "longitude": loc[1]}
    return {"update_id": uid, "message": msg}


def canal(resultado, ok=True):  # type: ignore[no-untyped-def]
    http = HttpFalso({"getUpdates": {"ok": ok, "result": resultado}, "sendMessage": {"ok": True, "result": {}}})
    return CanalTelegram(http, "123:abc"), http


def test_token_invalido():
    with pytest.raises(ValueError):
        CanalTelegram(HttpFalso(), "")


def test_recebe_texto_e_localizacao():
    c, http = canal([update(1, "/start"), update(2, loc=(-21.77, -43.35))])
    msgs = c.receber(10)
    assert http.chamadas[0][2]["offset"] == 10
    assert msgs[0].texto == "/start" and msgs[0].chat_id == "42" and msgs[0].nome == "Ana"
    assert msgs[1].localizacao == Coordenada(-21.77, -43.35)


def test_ignora_grupo_bot_e_update_invalido_mas_avanca_cursor():
    c, _ = canal([update(5, "oi", tipo="group"), update(6, "oi", bot=True), {"update_id": 7, "message": {"x": 1}}, update(8, loc=(200, 0))])
    msgs = c.receber(None)
    assert [m.id_atualizacao for m in msgs] == [5, 6, 7, 8]
    assert all(m.chat_id == "" for m in msgs)


def test_resposta_de_erro_do_telegram():
    c, _ = canal([], ok=False)
    with pytest.raises(RuntimeError):
        c.receber(None)


def test_envio_monta_teclado_de_localizacao_e_html():
    c, http = canal([])
    assert c.enviar(MensagemSaida("42", "<b>oi</b>", (Botao("📍", True),)))
    corpo = http.chamadas[-1][2]
    assert corpo["parse_mode"] == "HTML"
    assert corpo["reply_markup"]["keyboard"][0][0] == {"text": "📍", "request_location": True}
    c.enviar(MensagemSaida("42", "x", remover_teclado=True))
    assert http.chamadas[-1][2]["reply_markup"] == {"remove_keyboard": True}


def test_falha_de_envio_nao_explode():
    c = CanalTelegram(HttpFalso({"sendMessage": RuntimeError("rede caiu")}), "123:abc")
    assert c.enviar(MensagemSaida("42", "x")) is False


def test_escapar_html():
    assert escapar("<b>Tom & Jerry</b>") == "&lt;b&gt;Tom &amp; Jerry&lt;/b&gt;"


# ---------------- Repositório ----------------


def instantaneo() -> Instantaneo:
    locais = (Local("casa", "Casa", PRACA_SAO_MATEUS, False), Local("trabalho", "Trabalho", BEIRA_RIO, True))
    i = Inscrito("telegram:42", "telegram", "42", "Ana", locais)
    return Instantaneo(
        inscritos={i.id: i},
        conversas={i.id: Conversa("aguardando_nome", PRACA_SAO_MATEUS)},
        avisos={
            "telegram:42|casa": EstadoAviso(NivelRisco.ALERTA, AGORA),
            "telegram:42|trabalho": EstadoAviso(NivelRisco.PERIGO, AGORA, normal_desde=AGORA),
        },
        cursores={"telegram": 99},
    )


def test_ida_e_volta_criptografada(tmp_path):
    chave = Fernet.generate_key().decode()
    repo = RepositorioCriptografado(tmp_path / "d" / "estado.enc", chave)
    assert repo.carregar() == Instantaneo()
    repo.salvar(instantaneo())
    bruto = (tmp_path / "d" / "estado.enc").read_bytes()
    # nada legível em disco. Aspas e ponto não existem no base64 do Fernet: buscar só
    # b"Ana" falhava de vez em quando, porque o texto cifrado aleatório pode conter "Ana".
    assert b'"Ana"' not in bruto and b"-21.77" not in bruto
    # o nome da pessoa não é gravado (minimização, LGPD); o resto volta igual
    esperado = instantaneo()
    esperado.inscritos = {k: replace(i, nome="") for k, i in esperado.inscritos.items()}
    assert repo.carregar() == esperado


def test_chave_errada_ausente_ou_invalida(tmp_path):
    caminho = tmp_path / "estado.enc"
    RepositorioCriptografado(caminho, Fernet.generate_key().decode()).salvar(instantaneo())
    with pytest.raises(ErroRepositorio):
        RepositorioCriptografado(caminho, Fernet.generate_key().decode()).carregar()
    with pytest.raises(ErroRepositorio):
        RepositorioCriptografado(caminho, "")
    with pytest.raises(ErroRepositorio):
        RepositorioCriptografado(caminho, "curta")


def test_esquema_rejeita_campos_extras_e_versao_futura():
    with pytest.raises(ValidationError):
        desserializar(b'{"versao":1,"hacker":true}')
    with pytest.raises(ValueError):
        desserializar(b'{"versao":2}')


def test_repositorio_memoria_isola_copias():
    repo = RepositorioMemoria(instantaneo())
    d = repo.carregar()
    d.cursores["telegram"] = 1
    assert repo.carregar().cursores["telegram"] == 99


# ---------------- Telegram: perfil do bot ----------------

TOKEN_TESTE = "123456789:AAH-token-de-teste-123"


def test_configurar_registra_comandos_e_descricoes():
    from toro.apresentacao import mensagens as txt

    http = HttpFalso({"/setMy": {"ok": True, "result": True}})
    CanalTelegram(http, TOKEN_TESTE).configurar(txt.COMANDOS, txt.DESCRICAO_BOT, txt.DESCRICAO_CURTA_BOT)
    metodos = [url.rsplit("/", 1)[1] for _, url, _ in http.chamadas]
    assert metodos == ["setMyCommands", "setMyDescription", "setMyShortDescription"]
    enviados = http.chamadas[0][2]["commands"]
    assert [c["command"] for c in enviados] == [n for n, _ in txt.COMANDOS]


@pytest.mark.parametrize(
    "comandos, descricao, curta",
    [
        ((), "d", "c"),
        ((("Novo", "x"),), "d", "c"),
        ((("novo", ""),), "d", "c"),
        ((("novo", "x"), ("novo", "y")), "d", "c"),
        ((("novo", "x"),), "", "c"),
        ((("novo", "x"),), "d", "c" * 121),
    ],
)
def test_configurar_valida_antes_de_chamar_a_rede(comandos, descricao, curta):
    http = HttpFalso()
    with pytest.raises(ValueError):
        CanalTelegram(http, TOKEN_TESTE).configurar(comandos, descricao, curta)
    assert http.chamadas == []


def test_configurar_falha_se_telegram_recusar():
    from toro.adaptadores.telegram import ErroTelegram

    http = HttpFalso({"/setMy": {"ok": False, "description": "Unauthorized"}})
    with pytest.raises(ErroTelegram, match="setMyCommands"):
        CanalTelegram(http, TOKEN_TESTE).configurar((("novo", "x"),), "d", "c")


# ---------------- Telegram: mapa ----------------


def test_mensagem_com_mapa_envia_pino_antes_do_texto():
    http = HttpFalso({"sendLocation": {"ok": True, "result": {}}, "sendMessage": {"ok": True, "result": {}}})
    ponto = Coordenada(-21.76, -43.35)
    ok = CanalTelegram(http, TOKEN_TESTE).enviar(MensagemSaida("42", "É aí?", (Botao("✅ É aí"),), mapa=ponto))
    assert ok
    metodos = [url.rsplit("/", 1)[1] for _, url, _ in http.chamadas]
    assert metodos == ["sendLocation", "sendMessage"]
    assert http.chamadas[0][2] == {"chat_id": "42", "latitude": -21.76, "longitude": -43.35}
    assert http.chamadas[1][2]["reply_markup"]["keyboard"] == [[{"text": "✅ É aí", "request_location": False}]]


@pytest.mark.parametrize("falha", [{"ok": False, "description": "Bad Request"}, RuntimeError("rede")])
def test_falha_no_mapa_nao_impede_o_texto(falha):
    http = HttpFalso({"sendLocation": falha, "sendMessage": {"ok": True, "result": {}}})
    assert CanalTelegram(http, TOKEN_TESTE).enviar(MensagemSaida("42", "oi", mapa=Coordenada(-21.76, -43.35)))
    assert http.chamadas[-1][1].endswith("sendMessage")


# ---------------- Repositório: endereço pendente ----------------


def test_conversa_com_endereco_pendente_sobrevive_ao_salvar(tmp_path):
    chave = Fernet.generate_key().decode()
    repo = RepositorioCriptografado(tmp_path / "e.enc", chave)
    conversa = Conversa("confirmando_local", Coordenada(-21.76, -43.35), "Rua Halfeld, Centro")
    repo.salvar(Instantaneo(conversas={"telegram:42": conversa}))
    assert repo.carregar().conversas["telegram:42"] == conversa


def test_estado_antigo_sem_descricao_pendente_continua_legivel():
    antigo = {"versao": 1, "conversas": {"telegram:42": {"etapa": "aguardando_nome", "posicao_pendente": {"lat": -21.7, "lon": -43.3}}}}
    conversa = desserializar(json.dumps(antigo).encode()).conversas["telegram:42"]
    assert conversa.descricao_pendente is None and conversa.etapa == "aguardando_nome"
