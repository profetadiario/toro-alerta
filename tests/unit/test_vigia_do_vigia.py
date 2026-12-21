"""Vigia do vigia: o GitHub confere o worker do Cloudflare."""

from datetime import timedelta

from tests.conftest import AGORA
from toro.aplicacao.vigia_do_vigia import problemas
from toro.apresentacao import mensagens as txt


def saude(min_atras: float) -> dict[str, str]:
    return {"vigia_em": (AGORA - timedelta(minutes=min_atras)).isoformat()}


def test_tudo_certo():
    assert problemas(AGORA, saude(4), None, {"url": "x", "pending_update_count": 0}) == []


def test_cron_parado_ou_worker_fora():
    (p,) = problemas(AGORA, saude(95), None, {})
    assert "parou" in p and "95 min" in p
    (p,) = problemas(AGORA, saude(60 * 5), None, {})
    assert "5 h" in p
    (p,) = problemas(AGORA, {"vigia_em": None}, None, {})
    assert "nunca rodou" in p
    (p,) = problemas(AGORA, None, "HTTP 522", {})
    assert "não respondeu" in p and "522" in p
    assert problemas(AGORA, None, None, {}) == []  # worker antigo sem /saude: não dá para julgar


def test_telegram_sem_conseguir_entregar():
    recente = int((AGORA - timedelta(minutes=10)).timestamp())
    velho = int((AGORA - timedelta(hours=3)).timestamp())
    (p,) = problemas(AGORA, saude(4), None, {"last_error_date": recente, "last_error_message": "Wrong response from the webhook: 500"})
    assert "500" in p
    assert problemas(AGORA, saude(4), None, {"last_error_date": velho, "last_error_message": "x"}) == []
    (p,) = problemas(AGORA, saude(4), None, {"pending_update_count": 35})
    assert "35 mensagens" in p


def test_texto_ao_admin_escapa_html():
    t = txt.admin_worker(["erro <b>estranho</b>"])
    assert "&lt;b&gt;" in t and t.startswith("⚠️ <b>Toró</b>")


def test_comando_avisa_admin_e_falha_quando_o_worker_cai(monkeypatch):
    from datetime import UTC, datetime

    from tests.conftest import HttpFalso
    from toro import cli
    from toro.adaptadores.http import ErroHttp

    agora = datetime.now(UTC).isoformat()
    webhook = {"ok": True, "result": {"url": "https://w.dev/telegram/webhook", "pending_update_count": 0}}
    monkeypatch.setenv("TELEGRAM_TOKEN", "123456789:AAH-token-de-teste-123")
    monkeypatch.setenv("TELEGRAM_ADMIN_ID", "42")

    def rodar(rota_saude):  # type: ignore[no-untyped-def]
        http = HttpFalso({"getWebhookInfo": webhook, "w.dev/saude": rota_saude, "sendMessage": {"ok": True, "result": {}}})
        monkeypatch.setattr(cli, "ClienteHttpUrllib", lambda **_: http)
        return cli.main(["checar-worker"]), [c for c in http.chamadas if "sendMessage" in c[1]]

    assert rodar({"ok": True, "vigia_em": agora}) == (0, [])
    codigo, envios = rodar(ErroHttp("w.dev -> HTTP 522"))
    assert codigo == 1 and len(envios) == 1 and envios[0][2]["chat_id"] == "42"
    assert rodar(ErroHttp("w.dev -> HTTP 404")) == (0, [])  # worker ainda sem a rota
