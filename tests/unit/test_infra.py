import io
import json
import shutil
import urllib.error
from datetime import UTC, datetime, timedelta

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from tests.conftest import CONFIG
from toro import cli
from toro.adaptadores import http as http_mod
from toro.adaptadores.diversos import CanalConsole, PublicadorArquivo, RelogioSistema
from toro.adaptadores.http import ClienteHttpUrllib, ErroHttp, ocultar_segredos
from toro.adaptadores.repositorio import RepositorioCriptografado
from toro.config import Configuracao
from toro.dominio.modelos import ErroDominio
from toro.portas import MensagemSaida


def test_configuracao_real_do_repositorio_e_valida():
    cfg = Configuracao(CONFIG)
    assert cfg.cidade.ibge == 3136702
    assert len(cfg.pontos) >= 20
    assert len(cfg.rio) > 50
    assert cfg.cidade.centro.distancia_km(cfg.rio[0]) < 40


def test_configuracao_rejeita_cidade_e_limiares_invalidos(tmp_path):
    shutil.copytree(CONFIG, tmp_path / "c")
    (tmp_path / "c" / "cidade.json").write_text(
        json.dumps({"nome": "X", "ibge": 1, "centro_lat": 0, "centro_lon": 0, "raio_atendido_km": 10})
    )
    with pytest.raises(ValidationError):
        Configuracao(tmp_path / "c")
    shutil.copy(CONFIG / "cidade.json", tmp_path / "c" / "cidade.json")
    (tmp_path / "c" / "limiares.json").write_text(json.dumps({"chuva_1h_perigo_mm": -5}))
    with pytest.raises(ErroDominio):
        Configuracao(tmp_path / "c")


class _Resp(io.BytesIO):
    def __enter__(self):  # type: ignore[no-untyped-def]
        return self

    def __exit__(self, *a):  # type: ignore[no-untyped-def]
        return False


def test_http_tenta_de_novo_em_falha_temporaria(monkeypatch):
    respostas = [urllib.error.URLError("caiu"), _Resp(b'{"ok": 1}')]

    def abrir(req, timeout):  # type: ignore[no-untyped-def]
        r = respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(http_mod.urllib.request, "urlopen", abrir)
    monkeypatch.setattr(http_mod.time, "sleep", lambda s: None)
    assert ClienteHttpUrllib().obter_json("https://x", {"a": 1}) == {"ok": 1}


def test_http_nao_repete_erro_4xx_e_desiste_apos_tentativas(monkeypatch):
    monkeypatch.setattr(http_mod.time, "sleep", lambda s: None)

    def erro_404(req, timeout):  # type: ignore[no-untyped-def]
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(http_mod.urllib.request, "urlopen", erro_404)
    with pytest.raises(ErroHttp, match="404"):
        ClienteHttpUrllib().obter_bytes("https://x")

    def sempre_timeout(req, timeout):  # type: ignore[no-untyped-def]
        raise TimeoutError()

    monkeypatch.setattr(http_mod.urllib.request, "urlopen", sempre_timeout)
    with pytest.raises(ErroHttp, match="3 tentativas"):
        ClienteHttpUrllib().obter_bytes("https://x")


def test_http_post_envia_json(monkeypatch):
    visto = {}

    def abrir(req, timeout):  # type: ignore[no-untyped-def]
        visto["metodo"], visto["corpo"] = req.get_method(), json.loads(req.data)
        return _Resp(b'{"ok": true}')

    monkeypatch.setattr(http_mod.urllib.request, "urlopen", abrir)
    assert ClienteHttpUrllib().enviar_json("https://x", {"a": "ç"}) == {"ok": True}
    assert visto == {"metodo": "POST", "corpo": {"a": "ç"}}


def test_adaptadores_diversos(tmp_path, capsys):
    assert RelogioSistema().agora().tzinfo is not None
    c = CanalConsole()
    assert c.receber(None) == [] and c.enviar(MensagemSaida("1", "olá"))
    assert "olá" in capsys.readouterr().out
    PublicadorArquivo(tmp_path / "a" / "s.json").publicar({"x": "ã"})
    assert json.loads((tmp_path / "a" / "s.json").read_text()) == {"x": "ã"}


def test_cli_gerar_chave(capsys):
    assert cli.main(["gerar-chave"]) == 0
    Fernet(capsys.readouterr().out.strip().encode())  # é uma chave válida


def test_cli_rodar_simulado_ponta_a_ponta(tmp_path, monkeypatch):
    """Liga todas as peças reais, trocando só a rede por dados gravados."""
    from tests.conftest import FIXTURES
    from tests.contrato.test_cemaden import http_cemaden

    shutil.copytree(CONFIG, tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "RAIZ", tmp_path)
    chave = Fernet.generate_key().decode()
    monkeypatch.setenv("DADOS_CHAVE", chave)
    falso = http_cemaden(
        **{
            "weather-maps.json": json.loads((FIXTURES / "rainviewer_meta.json").read_text()),
            ".png": (FIXTURES / "rainviewer_tile_48_71.png").read_bytes(),
        }
    )
    monkeypatch.setattr(cli, "ClienteHttpUrllib", lambda: falso)
    assert cli.main(["rodar", "--simular", "--dados", "dados/estado.enc", "--status", "docs/data/status.json"]) == 0
    status = json.loads((tmp_path / "docs" / "data" / "status.json").read_text())
    assert len(status["pluviometros"]) == 6 and status["rios"][0]["nome"] == "Rio Paraibuna"
    assert status["pecas"]["cemaden_rio"]["situacao"] == "ok"  # cada serviço chamado fica anotado
    assert RepositorioCriptografado(tmp_path / "dados" / "estado.enc", chave).carregar().inscritos == {}


def test_token_do_bot_nunca_aparece_em_erro(monkeypatch):
    monkeypatch.setattr(http_mod.time, "sleep", lambda s: None)

    def erro(req, timeout):  # type: ignore[no-untyped-def]
        raise urllib.error.HTTPError(req.full_url, 401, "unauthorized", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(http_mod.urllib.request, "urlopen", erro)
    with pytest.raises(ErroHttp) as exc:
        ClienteHttpUrllib().obter_json("https://api.telegram.org/bot123456:ABC-def_ghi/getUpdates")
    assert "ABC-def_ghi" not in str(exc.value) and "api.telegram.org" in str(exc.value)
    assert exc.value.__cause__ is None  # a exceção original (com a URL) não vai junto


@pytest.mark.parametrize(
    ("entrada", "saida"),
    [("https://x/bot1:aB-c/send", "https://x/bot***/send"), ("https://x?api_key=SEGREDO&a=1", "https://x?api_key=***&a=1")],
)
def test_ocultar_segredos(entrada, saida):
    assert ocultar_segredos(entrada) == saida


def test_falha_no_telegram_nao_impede_alertas(tmp_path, monkeypatch):
    from tests.conftest import BEIRA_RIO, FIXTURES
    from tests.contrato.test_cemaden import http_cemaden
    from toro.adaptadores import repositorio as repo_mod
    from toro.dominio.modelos import Inscrito, Local
    from toro.portas import Instantaneo

    shutil.copytree(CONFIG, tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "RAIZ", tmp_path)
    chave = Fernet.generate_key().decode()
    monkeypatch.setenv("DADOS_CHAVE", chave)
    monkeypatch.setenv("TELEGRAM_TOKEN", "123456789:AAH-token-de-teste-123")
    i = Inscrito("telegram:42", "telegram", "42", "Ana", (Local("t", "Trabalho", BEIRA_RIO, True),))
    repo_mod.RepositorioCriptografado(tmp_path / "dados" / "estado.enc", chave).salvar(Instantaneo(inscritos={i.id: i}))
    # uma hora atrás o rio estava 40 cm mais baixo: agora está subindo rápido
    uma_hora = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    (tmp_path / "dados" / "status.json").write_text(json.dumps({"rio_historico": {"6625": [[uma_hora, 1.8]]}}))
    falso = http_cemaden(
        **{
            "getUpdates": RuntimeError("telegram fora do ar"),
            "sendMessage": {"ok": True, "result": {}},
            "weather-maps.json": json.loads((FIXTURES / "rainviewer_meta.json").read_text()),
            ".png": (FIXTURES / "rainviewer_tile_48_71.png").read_bytes(),
        }
    )
    monkeypatch.setattr(cli, "ClienteHttpUrllib", lambda: falso)
    assert cli.main(["rodar"]) == 0
    enviados = [c for c in falso.chamadas if c[0] == "POST" and "sendMessage" in c[1]]
    assert len(enviados) == 1 and "Trabalho" in enviados[0][2]["text"]  # rio subindo rápido -> aviso enviado


def test_chave_derivada_do_token_e_estavel_e_valida():
    from toro.adaptadores.repositorio import ErroRepositorio, derivar_chave

    token = "123456789:AAH-exemplo-de-token-do-bot"
    assert derivar_chave(token) == derivar_chave(token)
    assert derivar_chave(token) != derivar_chave(token + "x")
    Fernet(derivar_chave(token).encode())
    with pytest.raises(ErroRepositorio):
        derivar_chave("curto")


def test_sem_token_o_ciclo_encerra_sem_erro(tmp_path, monkeypatch):
    shutil.copytree(CONFIG, tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "RAIZ", tmp_path)
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    monkeypatch.delenv("DADOS_CHAVE", raising=False)
    monkeypatch.setattr(cli, "ClienteHttpUrllib", lambda: (_ for _ in ()).throw(AssertionError("não deveria usar rede")))
    assert cli.main(["rodar"]) == 0


def test_configurar_bot_pela_cli(monkeypatch):
    from tests.conftest import HttpFalso

    http = HttpFalso({"/setMy": {"ok": True, "result": True}})
    monkeypatch.setattr(cli, "ClienteHttpUrllib", lambda: http)
    monkeypatch.setenv("TELEGRAM_TOKEN", "123456789:AAH-token-de-teste-123")
    assert cli.main(["configurar-bot"]) == 0
    assert len(http.chamadas) == 3


def test_configurar_bot_sem_token_falha(monkeypatch):
    monkeypatch.delenv("TELEGRAM_TOKEN", raising=False)
    assert cli.main(["configurar-bot"]) == 1


def test_cadastro_por_cep_de_ponta_a_ponta_pela_cli(tmp_path, monkeypatch):
    """Integração: Telegram (falso) -> bot -> ViaCEP/Nominatim (respostas reais) -> estado criptografado."""
    from tests.conftest import FIXTURES
    from tests.contrato.test_cemaden import http_cemaden
    from toro.adaptadores import repositorio as repo_mod

    shutil.copytree(CONFIG, tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "RAIZ", tmp_path)
    chave = Fernet.generate_key().decode()
    monkeypatch.setenv("DADOS_CHAVE", chave)
    monkeypatch.setenv("TELEGRAM_TOKEN", "123456789:AAH-token-de-teste-123")

    def update(uid, texto):  # type: ignore[no-untyped-def]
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

    falso = http_cemaden(
        **{
            "getUpdates": {"ok": True, "result": [update(1, "/novo 36015-000"), update(2, "✅ É aí"), update(3, "Escola")]},
            "sendMessage": {"ok": True, "result": {}},
            "sendLocation": {"ok": True, "result": {}},
            "viacep": json.loads((FIXTURES / "viacep_centro.json").read_text()),
            "nominatim": json.loads((FIXTURES / "nominatim_santo_antonio.json").read_text()),
            "weather-maps.json": json.loads((FIXTURES / "rainviewer_meta.json").read_text()),
            ".png": (FIXTURES / "rainviewer_tile_48_71.png").read_bytes(),
        }
    )
    monkeypatch.setattr(cli, "ClienteHttpUrllib", lambda: falso)
    assert cli.main(["rodar"]) == 0

    metodos = [c[1].rsplit("/", 1)[1] for c in falso.chamadas if c[0] == "POST"]
    assert metodos[:4] == ["sendLocation", "sendMessage", "sendMessage", "sendMessage"]
    dados = repo_mod.RepositorioCriptografado(tmp_path / "dados" / "estado.enc", chave).carregar()
    local = dados.inscritos["telegram:42"].locais[0]
    assert local.rotulo == "Escola"
    assert local.posicao.lat == pytest.approx(-21.7561, abs=1e-3)
    assert dados.cursores["telegram"] == 3


def test_rodar_com_webhook_ativo_le_a_fila_do_worker(tmp_path, monkeypatch):
    """Integração: com webhook registrado, o ciclo lê a fila do worker (não o getUpdates do Telegram)."""
    from tests.conftest import FIXTURES
    from tests.contrato.test_cemaden import http_cemaden

    shutil.copytree(CONFIG, tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "RAIZ", tmp_path)
    monkeypatch.setenv("DADOS_CHAVE", Fernet.generate_key().decode())
    monkeypatch.setenv("TELEGRAM_TOKEN", "123456789:AAH-token-de-teste-123")
    worker = "https://toro-alerta.exemplo.workers.dev"
    remetente = {"id": 42, "is_bot": False}
    mensagem = {"message_id": 5, "date": 1, "chat": {"id": 42, "type": "private"}, "from": remetente, "text": "/ajuda"}
    upd = {"update_id": 5, "message": mensagem}
    falso = http_cemaden(
        **{
            "getWebhookInfo": {"ok": True, "result": {"url": f"{worker}/telegram/webhook"}},
            "workers.dev/getUpdates": {"ok": True, "result": [upd]},
            "api.telegram.org/bot123456789:AAH-token-de-teste-123/getUpdates": AssertionError("não deveria fazer polling"),
            "sendMessage": {"ok": True, "result": {}},
            "weather-maps.json": json.loads((FIXTURES / "rainviewer_meta.json").read_text()),
            ".png": (FIXTURES / "rainviewer_tile_48_71.png").read_bytes(),
        }
    )
    monkeypatch.setattr(cli, "ClienteHttpUrllib", lambda: falso)
    assert cli.main(["rodar"]) == 0
    urls = [c[1] for c in falso.chamadas]
    assert f"{worker}/getUpdates" in urls
    assert any(c[1].endswith("sendMessage") and "Como eu funciono" in c[2]["text"] for c in falso.chamadas)


def test_trajeto_de_ponta_a_ponta_pela_cli(tmp_path, monkeypatch):
    """Integração: cadastro de trajeto (OSRM falso) e pergunta "vai chover?" (Open-Meteo falso) pela CLI."""
    from datetime import UTC, datetime

    from tests.conftest import FIXTURES
    from tests.contrato.test_cemaden import http_cemaden
    from toro.adaptadores import repositorio as repo_mod

    shutil.copytree(CONFIG, tmp_path / "config")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli, "RAIZ", tmp_path)
    chave = Fernet.generate_key().decode()
    monkeypatch.setenv("DADOS_CHAVE", chave)
    monkeypatch.setenv("TELEGRAM_TOKEN", "123456789:AAH-token-de-teste-123")

    def update(uid, texto=None, loc=None):  # type: ignore[no-untyped-def]
        m = {
            "message_id": uid,
            "date": 1765000000,
            "chat": {"id": 42, "type": "private"},
            "from": {"id": 42, "is_bot": False, "first_name": "Ana"},
        }
        m.update({"text": texto} if texto else {"location": {"latitude": loc[0], "longitude": loc[1]}})
        return {"update_id": uid, "message": m}

    agora = int(datetime.now(UTC).replace(minute=0, second=0, microsecond=0).timestamp())
    horas = [agora + 3600 * h for h in range(-2, 30)]
    previsao = {"hourly": {"time": horas, "precipitation": [6.0] * len(horas), "precipitation_probability": [90] * len(horas)}}
    falso = http_cemaden(
        **{
            "getUpdates": {
                "ok": True,
                "result": [
                    update(1, "/trajeto"),
                    update(2, loc=(-21.7540, -43.3420)),
                    update(3, loc=(-21.7609, -43.3478)),
                    update(4, "Só ida"),
                    update(5, "Sem horário fixo"),
                    update(6, "Trabalho"),
                    update(7, "Toró, vai chover no trabalho?"),
                ],
            },
            "sendMessage": {"ok": True, "result": {}},
            "router.project-osrm.org": {
                "code": "Ok",
                "routes": [{"distance": 1500, "duration": 360, "geometry": {"coordinates": [[-43.342, -21.754], [-43.3478, -21.7609]]}}],
            },
            "open-meteo": lambda url: [previsao] * 3,
            "weather-maps.json": json.loads((FIXTURES / "rainviewer_meta.json").read_text()),
            ".png": (FIXTURES / "rainviewer_tile_48_71.png").read_bytes(),
        }
    )
    monkeypatch.setattr(cli, "ClienteHttpUrllib", lambda: falso)
    assert cli.main(["rodar"]) == 0

    textos = [c[2]["text"] for c in falso.chamadas if c[0] == "POST" and c[1].endswith("sendMessage")]
    assert "chuva moderada" in textos[6] and "<b>Trabalho</b>" in textos[6]
    dados = repo_mod.RepositorioCriptografado(tmp_path / "dados" / "estado.enc", chave).carregar()
    [t] = dados.inscritos["telegram:42"].trajetos
    assert (t.rotulo, t.distancia_km, t.duracao_min) == ("Trabalho", 1.5, 6)


def test_pontos_de_alagamento_tem_limite_da_menor_chuva_com_que_alagaram():
    from toro.config import limite_do_ponto

    assert limite_do_ponto(["2026-02-23", "2026-11-29"], {"2026-02-23": 31.6, "2026-11-29": 70.0}) == 31
    assert limite_do_ponto(["2026-11-22"], {"2026-02-23": 31.6}) is None
    pontos = {p.id: p for p in Configuracao(CONFIG).pontos}
    assert pontos["mergulhao"].limite_1h_mm == 31 and not pontos["mergulhao"].pelo_rio
    assert pontos["feliciano"].pelo_rio
