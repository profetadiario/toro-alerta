"""Webhook (Cloudflare) do lado Python: segredos, leitura da fila, registro e escolha automática do modo."""

import logging

import pytest

from tests.conftest import HttpFalso
from toro import cli
from toro.adaptadores.telegram import (
    ROTULO_FILA,
    ROTULO_WEBHOOK,
    CanalTelegram,
    ErroTelegram,
    base_da_fila,
    derivar_segredo,
)

TOKEN = "123456789:AAH-token-de-teste-123"
WORKER = "https://toro-alerta.exemplo.workers.dev"
# Mesmos vetores de worker/test/webhook.test.js: os dois lados precisam bater.
SEGREDO_WEBHOOK = "4d5d5491d17640bd908303dfb7e70e706182861a19dc95338eb82119162e7989"
SEGREDO_FILA = "638474bd1deff46795a20260e6d357a2a91b23c398f99eac37349916325e8df0"


def update(uid, texto="/ajuda"):  # type: ignore[no-untyped-def]
    return {
        "update_id": uid,
        "message": {
            "message_id": uid,
            "date": 1765000000,
            "chat": {"id": 42, "type": "private"},
            "from": {"id": 42, "is_bot": False, "first_name": "Ana"},
            "text": texto,
        },
    }


# ---------------- segredos e URL ----------------


def test_segredos_derivados_batem_com_o_worker():
    assert derivar_segredo(TOKEN, ROTULO_WEBHOOK) == SEGREDO_WEBHOOK
    assert derivar_segredo(TOKEN, ROTULO_FILA) == SEGREDO_FILA
    assert derivar_segredo(TOKEN + "x", ROTULO_FILA) != SEGREDO_FILA


@pytest.mark.parametrize(
    "url, base",
    [
        (f"{WORKER}/telegram/webhook", WORKER),
        ("http://inseguro.dev/telegram/webhook", None),
        ("https://outro-bot.com/hook", None),
        ("", None),
    ],
)
def test_base_da_fila(url, base):
    assert base_da_fila(url) == base


# ---------------- leitura pela fila ----------------


def test_receber_pela_fila_usa_o_worker_com_token_derivado():
    http = HttpFalso({"workers.dev/getUpdates": {"ok": True, "result": [update(7), update(8, "oi")]}})
    msgs = CanalTelegram(http, TOKEN, WORKER + "/").receber(7)
    _, url, params = http.chamadas[0]
    assert url == f"{WORKER}/getUpdates"
    assert params["offset"] == 7
    assert http.cabecalhos[0] == {"Authorization": f"Bearer {SEGREDO_FILA}"}
    assert [(m.id_atualizacao, m.texto) for m in msgs] == [(7, "/ajuda"), (8, "oi")]
    assert "api.telegram.org" not in url


def test_fila_recusada_vira_erro_claro():
    http = HttpFalso({"getUpdates": {"ok": False, "description": "não autorizado"}})
    with pytest.raises(ErroTelegram, match="não autorizado"):
        CanalTelegram(http, TOKEN, WORKER).receber(None)


def test_fila_sem_https_e_recusada():
    with pytest.raises(ValueError, match="https"):
        CanalTelegram(HttpFalso(), TOKEN, "http://inseguro.dev")


def test_sem_fila_continua_no_polling_do_telegram():
    http = HttpFalso({"getUpdates": {"ok": True, "result": []}})
    CanalTelegram(http, TOKEN).receber(None)
    assert http.chamadas[0][1].endswith("/getUpdates") and "api.telegram.org" in http.chamadas[0][1]
    assert http.cabecalhos[0] is None


# ---------------- registro no Telegram ----------------


def test_url_webhook():
    http = HttpFalso({"getWebhookInfo": {"ok": True, "result": {"url": f"{WORKER}/telegram/webhook"}}})
    assert CanalTelegram(http, TOKEN).url_webhook() == f"{WORKER}/telegram/webhook"
    vazio = HttpFalso({"getWebhookInfo": {"ok": True, "result": {"url": ""}}})
    assert CanalTelegram(vazio, TOKEN).url_webhook() == ""
    with pytest.raises(ErroTelegram):
        CanalTelegram(HttpFalso({"getWebhookInfo": {"ok": False}}), TOKEN).url_webhook()


def test_registrar_webhook_envia_segredo_e_so_mensagens():
    http = HttpFalso({"setWebhook": {"ok": True, "result": True}})
    url = CanalTelegram(http, TOKEN).registrar_webhook(WORKER + "/")
    corpo = http.chamadas[0][2]
    assert url == corpo["url"] == f"{WORKER}/telegram/webhook"
    assert corpo["secret_token"] == SEGREDO_WEBHOOK
    assert corpo["allowed_updates"] == ["message"]


@pytest.mark.parametrize("ruim", ["http://x.dev", "https://x.dev?a=1", "https://x.dev#y", "x.dev"])
def test_registrar_webhook_recusa_url_ruim_sem_chamar_a_rede(ruim):
    http = HttpFalso()
    with pytest.raises(ValueError):
        CanalTelegram(http, TOKEN).registrar_webhook(ruim)
    assert http.chamadas == []


def test_registrar_e_remover_falham_alto_se_o_telegram_recusar():
    http = HttpFalso({"Webhook": {"ok": False, "description": "bad"}})
    with pytest.raises(ErroTelegram, match="setWebhook"):
        CanalTelegram(http, TOKEN).registrar_webhook(WORKER)
    with pytest.raises(ErroTelegram, match="deleteWebhook"):
        CanalTelegram(http, TOKEN).remover_webhook()


def test_remover_webhook_mantem_mensagens_pendentes():
    http = HttpFalso({"deleteWebhook": {"ok": True, "result": True}})
    CanalTelegram(http, TOKEN).remover_webhook()
    assert http.chamadas[0][2] == {"drop_pending_updates": False}


# ---------------- CLI: escolha automática do modo ----------------


@pytest.mark.parametrize(
    "info, fila_esperada",
    [
        ({"ok": True, "result": {"url": f"{WORKER}/telegram/webhook"}}, WORKER),
        ({"ok": True, "result": {"url": ""}}, None),
        ({"ok": True, "result": {"url": "https://outro.com/hook"}}, None),
        (RuntimeError("telegram fora do ar"), None),
    ],
)
def test_cli_escolhe_fila_ou_polling(info, fila_esperada, caplog):
    http = HttpFalso({"getWebhookInfo": info})
    with caplog.at_level(logging.INFO):
        canal = cli._canal_telegram(http, TOKEN)  # type: ignore[arg-type]
    assert canal.fila_url == fila_esperada
    if isinstance(info, dict) and info["result"]["url"].startswith("https://outro"):
        assert "webhook desconhecido" in caplog.text


def test_cli_registrar_e_remover_webhook(monkeypatch):
    http = HttpFalso({"setWebhook": {"ok": True, "result": True}, "deleteWebhook": {"ok": True, "result": True}})
    monkeypatch.setattr(cli, "ClienteHttpUrllib", lambda: http)
    monkeypatch.setenv("TELEGRAM_TOKEN", TOKEN)
    assert cli.main(["registrar-webhook", "--url", WORKER]) == 0
    assert cli.main(["remover-webhook"]) == 0
    assert [c[1].rsplit("/", 1)[1] for c in http.chamadas] == ["setWebhook", "deleteWebhook"]


@pytest.mark.parametrize("comando", [["registrar-webhook", "--url", WORKER], ["remover-webhook"]])
def test_cli_webhook_sem_token_falha(comando, monkeypatch):
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    assert cli.main(comando) == 1
