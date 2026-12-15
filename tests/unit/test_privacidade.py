"""LGPD: logs sem dados pessoais, nome não gravado e direitos do titular no bot."""

import logging

from tests.unit.test_bot import etapa, locais, rodar
from toro.adaptadores.http import so_o_servidor
from toro.adaptadores.repositorio import desserializar, serializar
from toro.aplicacao.bot import apagar_inscrito
from toro.apresentacao import mensagens as txt
from toro.dominio.politica import EstadoAviso
from toro.privacidade import FiltroDadosPessoais, limpar, pseudonimo

CADASTRO = ("/start", {"loc": None, "texto": "36015-000"}, "✅ É aí", "Casa")


def test_limpar_apaga_cep_chat_id_coordenada_e_query() -> None:
    texto = limpar(
        "CEP 36015-000 e 36015000; chat 123456789 e -1001234567890; ponto -21.76123,-43.34961; "
        "https://nominatim.openstreetmap.org/search?q=Rua+X+123&format=json "
        "https://viacep.com.br/ws/36015000/json/ "
        "http://router.project-osrm.org/route/v1/driving/-43.35,-21.76;-43.34,-21.75"
    )
    for vazou in ("36015", "123456789", "1001234567890", "21.76123", "43.34961", "Rua+X", "-43.35"):
        assert vazou not in texto, vazou
    assert "nominatim.openstreetmap.org" in texto and "viacep.com.br" in texto


def test_limpar_mantem_o_que_nao_e_pessoal() -> None:
    linha = "ciclo: 12 locais, nivel_max=2, 1h=12.4 24h=80.0 estacoes=3577,3572 em 2026-12-15T16:30"
    assert limpar(linha) == linha


def test_filtro_limpa_mensagem_args_e_traceback() -> None:
    try:
        raise ValueError("CEP 36015-000 não achado para 987654321")
    except ValueError:
        import sys

        reg = logging.LogRecord("x", logging.WARNING, __file__, 1, "falhou para %s", ("987654321",), sys.exc_info())
    assert FiltroDadosPessoais().filter(reg)
    saida = logging.Formatter("%(message)s").format(reg)
    assert "987654321" not in saida and "36015" not in saida
    assert "ValueError" in saida and "test_privacidade.py" in saida  # o traceback continua lá


def test_pseudonimo_estavel_e_curto() -> None:
    assert pseudonimo("42") == pseudonimo("42") != pseudonimo("43")
    assert pseudonimo("42").startswith("#") and len(pseudonimo("42")) == 7


def test_erro_http_so_mostra_o_servidor() -> None:
    assert so_o_servidor("https://viacep.com.br/ws/36015000/json/") == "https://viacep.com.br"


def test_nome_da_pessoa_nao_e_gravado() -> None:
    dados, c = rodar(*CADASTRO)
    assert "Ana" in c.textos()[0]  # cumprimenta pelo nome
    relido = desserializar(serializar(dados))
    assert relido.inscritos["telegram:42"].nome == ""
    assert len(locais(dados)) == 1


def test_privacidade_e_meus_dados() -> None:
    _, c = rodar(*CADASTRO, "/privacidade", "/meus_dados")
    assert "O que eu guardo" in c.textos()[-2]
    assert "Casa" in c.textos()[-1] and "42" in c.textos()[-1]


def test_apagar_meus_dados_pede_confirmacao_e_apaga_tudo() -> None:
    dados, c = rodar(*CADASTRO, "/apagar_meus_dados")
    assert etapa(dados) == "confirmando_apagar" and c.enviadas[-1].botoes
    assert "Tem certeza" in c.textos()[-1]
    dados, c = rodar(*CADASTRO, "/apagar_meus_dados", txt.BOTAO_APAGAR_TUDO)
    assert "telegram:42" not in dados.inscritos and "telegram:42" not in dados.conversas
    assert "apaguei tudo" in c.textos()[-1]


def test_apagar_cancelado_nao_mexe() -> None:
    dados, c = rodar(*CADASTRO, "/apagar_meus_dados", "Cancelar")
    assert len(locais(dados)) == 1 and "não apaguei" in c.textos()[-1]


def test_apagar_inscrito_limpa_conversa_e_avisos() -> None:
    dados, _ = rodar(*CADASTRO)
    dados.avisos["telegram:42|a"] = EstadoAviso()
    dados.avisos["telegram:420|a"] = EstadoAviso()
    apagar_inscrito(dados, "telegram:42")
    assert "telegram:42" not in dados.inscritos and "telegram:42" not in dados.conversas
    assert list(dados.avisos) == ["telegram:420|a"]
