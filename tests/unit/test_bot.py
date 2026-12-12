"""Conversa do bot: cadastro por localização, CEP e endereço; orientação; remoção."""

import pytest

from tests.conftest import AGORA, BEIRA_RIO, PRACA_SAO_MATEUS, CanalFalso, GeocodificadorFalso, acumulados, condicoes
from toro.aplicacao.bot import (
    AGUARDANDO_LOCAL,
    AGUARDANDO_NOME,
    CONFIRMANDO_LOCAL,
    ESCOLHENDO_REMOCAO,
    OCIOSA,
    AreaAtendida,
    ProcessadorBot,
    parece_endereco,
)
from toro.apresentacao import mensagens as txt
from toro.dominio.areas_risco import AreaRisco, Frente, GrauRisco
from toro.dominio.modelos import Avaliacao, CodigoMotivo, Coordenada, ModoAviso, Motivo
from toro.dominio.modelos import NivelRisco as N
from toro.dominio.politica import EstadoAviso
from toro.portas import Instantaneo, LugarEncontrado, MensagemRecebida

CENTRO = Coordenada(-21.7612, -43.3496)
RIO_LINHA = [Coordenada(-21.7440, -43.3700), Coordenada(-21.7450, -43.3500)]
SAO_PAULO = Coordenada(-23.55, -46.63)
HALFELD = LugarEncontrado(Coordenada(-21.7609, -43.3478), "Rua Halfeld, Santos Anjos, Centro")
CEP_CENTRO = LugarEncontrado(Coordenada(-21.7561, -43.3525), "Rua Santo Antônio, Centro (CEP 36015-000)")
GEO_PADRAO = {
    "Rua Halfeld, Centro": [HALFELD],
    "36015-000": [CEP_CENTRO],
    "Avenida Paulista, 1000": [LugarEncontrado(SAO_PAULO, "Avenida Paulista")],
}


def msg(uid, texto=None, loc=None, chat="42"):  # type: ignore[no-untyped-def]
    return MensagemRecebida(uid, chat, "Ana <script>", texto, loc)


def bot(entrada, avaliar=None, geo=None, sem_geo=False, areas=()):  # type: ignore[no-untyped-def]
    c = CanalFalso(entrada)
    g = None if sem_geo else (geo or GeocodificadorFalso(GEO_PADRAO))
    b = ProcessadorBot(c, AreaAtendida(CENTRO, 30), RIO_LINHA, 0.5, avaliar or (lambda locais: []), g, areas_deslizamento=areas)
    return b, c


def rodar(*mensagens, **kw):  # type: ignore[no-untyped-def]
    dados = kw.pop("dados", None) or Instantaneo()
    b, c = bot([msg(i + 1, **m) if isinstance(m, dict) else msg(i + 1, m) for i, m in enumerate(mensagens)], **kw)
    b.processar(dados)
    return dados, c


def etapa(dados):  # type: ignore[no-untyped-def]
    return dados.conversas["telegram:42"].etapa


def locais(dados):  # type: ignore[no-untyped-def]
    return dados.inscritos["telegram:42"].locais


# ---------------- Cadastro por localização ----------------


def test_cadastro_completo_por_localizacao():
    dados, c = rodar("/start", {"loc": BEIRA_RIO}, "  Trabalho   da  Ana ")
    loc = locais(dados)[0]
    assert (loc.rotulo, loc.id, loc.perto_do_rio) == ("Trabalho da Ana", "trabalho-da-ana", True)
    assert etapa(dados) == OCIOSA
    assert dados.cursores["telegram"] == 3
    assert "Ana &lt;script&gt;" in c.textos()[0]  # nome escapado
    assert "CEP" in c.textos()[0] and "Endereço" in c.textos()[0]  # boas-vindas explica os 3 jeitos
    assert c.enviadas[0].botoes[0].pede_localizacao
    assert [b.texto for b in c.enviadas[1].botoes] == list(txt.SUGESTOES_NOME)  # sugestões de nome
    assert "Paraibuna" in c.textos()[-1] and c.enviadas[-1].remover_teclado


def test_local_em_area_de_deslizamento_avisa_no_cadastro():
    lado = 0.002
    p = PRACA_SAO_MATEUS
    anel = ((p.lon - lado, p.lat - lado), (p.lon + lado, p.lat - lado), (p.lon + lado, p.lat + lado), (p.lon - lado, p.lat - lado))
    area = AreaRisco("g1", Frente.GEOLOGICA, GrauRisco.R4, "Escorregamento planar", "São Mateus", "S1", ((anel,),))
    _, c = rodar({"loc": PRACA_SAO_MATEUS}, "Casa", areas=(area,))
    assert "área de risco R4 de deslizamento" in c.textos()[-1]
    _, c = rodar({"loc": BEIRA_RIO}, "Trabalho", areas=(area,))
    assert "deslizamento" not in c.textos()[-1]


def test_sugestao_de_nome_tocada_vira_rotulo():
    dados, _ = rodar({"loc": PRACA_SAO_MATEUS}, "🏠 Casa")
    assert locais(dados)[0].rotulo == "🏠 Casa"
    assert locais(dados)[0].id == "casa"
    assert locais(dados)[0].perto_do_rio is False


def test_localizacao_fora_da_area_orienta_e_continua_esperando():
    dados, c = rodar({"loc": SAO_PAULO})
    assert "fora da área" in c.textos()[-1]
    assert etapa(dados) == AGUARDANDO_LOCAL
    assert locais(dados) == ()


def test_nome_vazio_pede_de_novo_com_sugestoes():
    dados, c = rodar({"loc": PRACA_SAO_MATEUS}, "   ")
    assert c.textos()[-1] == txt.NOME_INVALIDO
    assert c.enviadas[-1].botoes
    assert etapa(dados) == AGUARDANDO_NOME


def test_nomes_repetidos_ganham_id_unico_e_limite_de_locais():
    entrada = []
    for _ in range(6):
        entrada += [{"loc": PRACA_SAO_MATEUS}, "Casa"]
    dados, c = rodar(*entrada)
    assert [loc.id for loc in locais(dados)] == ["casa", "casa-2", "casa-3", "casa-4", "casa-5"]
    assert txt.LIMITE in c.textos()


# ---------------- Comando sem parâmetro orienta ----------------


def test_novo_sem_parametro_explica_os_tres_jeitos():
    dados, c = rodar("/novo")
    assert c.textos() == [txt.PEDIR_LOCAL]
    assert "📍" in txt.PEDIR_LOCAL and "CEP" in txt.PEDIR_LOCAL and "Endereço" in txt.PEDIR_LOCAL
    assert c.enviadas[0].botoes[0].pede_localizacao
    assert etapa(dados) == AGUARDANDO_LOCAL


def test_novo_com_limite_atingido_avisa():
    entrada = []
    for _ in range(5):
        entrada += [{"loc": PRACA_SAO_MATEUS}, "Casa"]
    _, c = rodar(*entrada, "/novo", "/novo Rua Halfeld, Centro")
    assert c.textos()[-2:] == [txt.LIMITE, txt.LIMITE]


# ---------------- Cadastro por endereço / CEP ----------------


def test_novo_com_endereco_mostra_mapa_e_pede_confirmacao():
    geo = GeocodificadorFalso(GEO_PADRAO)
    dados, c = rodar("/novo Rua Halfeld, Centro", geo=geo)
    assert geo.consultas == ["Rua Halfeld, Centro"]
    ultima = c.enviadas[-1]
    assert ultima.mapa == HALFELD.posicao  # o pino aparece no mapa
    assert "Rua Halfeld, Santos Anjos, Centro" in ultima.texto
    assert [b.texto for b in ultima.botoes] == [txt.BOTAO_SIM, txt.BOTAO_NAO]
    assert etapa(dados) == CONFIRMANDO_LOCAL


@pytest.mark.parametrize("resposta", [txt.BOTAO_SIM, "sim", "Isso!", "é aí"])
def test_confirmar_endereco_e_dar_nome_cadastra(resposta):
    dados, c = rodar("/novo", "36015-000", resposta, "Escola")
    loc = locais(dados)[0]
    assert loc.rotulo == "Escola" and loc.posicao == CEP_CENTRO.posicao
    assert etapa(dados) == OCIOSA
    assert dados.conversas["telegram:42"].descricao_pendente is None
    assert "Escola" in c.textos()[-1]


@pytest.mark.parametrize("resposta", [txt.BOTAO_NAO, "não", "nao"])
def test_recusar_endereco_volta_a_pedir_lugar(resposta):
    dados, c = rodar("/novo Rua Halfeld, Centro", resposta)
    assert c.textos()[-1] == txt.NAO_ERA
    assert etapa(dados) == AGUARDANDO_LOCAL
    assert dados.conversas["telegram:42"].posicao_pendente is None


def test_na_confirmacao_mandar_outro_endereco_busca_de_novo():
    geo = GeocodificadorFalso(GEO_PADRAO)
    dados, c = rodar("/novo Rua Halfeld, Centro", "36015-000", geo=geo)
    assert geo.consultas == ["Rua Halfeld, Centro", "36015-000"]
    assert c.enviadas[-1].mapa == CEP_CENTRO.posicao
    assert etapa(dados) == CONFIRMANDO_LOCAL


def test_resposta_ambigua_na_confirmacao_pergunta_de_novo():
    dados, c = rodar("/novo Rua Halfeld, Centro", "hum")
    assert c.textos()[-1] == txt.CONFIRMAR_DE_NOVO
    assert etapa(dados) == CONFIRMANDO_LOCAL


def test_pino_na_confirmacao_tem_prioridade():
    dados, _ = rodar("/novo Rua Halfeld, Centro", {"loc": BEIRA_RIO}, "Trabalho")
    assert locais(dados)[0].posicao == BEIRA_RIO


def test_endereco_nao_encontrado_da_dicas_e_continua_esperando():
    dados, c = rodar("/novo", "Rua que não existe <b>")
    assert "não achei" in c.textos()[-1]
    assert "&lt;b&gt;" in c.textos()[-1]  # consulta escapada
    assert c.enviadas[-1].botoes[0].pede_localizacao
    assert etapa(dados) == AGUARDANDO_LOCAL


def test_endereco_fora_da_area_e_recusado():
    dados, c = rodar("/novo Avenida Paulista, 1000")
    assert "fora da área" in c.textos()[-1]
    assert etapa(dados) == AGUARDANDO_LOCAL


def test_servico_de_endereco_fora_do_ar_orienta_a_usar_o_pino():
    dados, c = rodar("/novo Rua Halfeld, Centro", geo=GeocodificadorFalso(erro=RuntimeError("timeout")))
    assert c.textos()[-1] == txt.ERRO_BUSCA
    assert etapa(dados) == AGUARDANDO_LOCAL


def test_sem_geocodificador_pede_localizacao():
    _, c = rodar("/novo Rua Halfeld, Centro", sem_geo=True)
    assert c.textos()[-1] == txt.SEM_GEOCODIFICADOR


def test_novo_com_so_espacos_e_o_mesmo_que_sem_parametro():
    _, c = rodar("/novo    ")
    assert c.textos() == [txt.PEDIR_LOCAL]


# ---------------- Texto solto: conversa humana ----------------


@pytest.mark.parametrize("texto", ["oi", "Olá!", "bom dia", "Opa", "boa noite pessoal"])
def test_saudacao_responde_com_nome_e_atalhos(texto):
    _, c = rodar(texto)
    assert c.textos()[0].startswith("Opa, Ana &lt;script&gt;!")
    assert "/status" in c.textos()[0]


@pytest.mark.parametrize("texto", ["obrigado", "Valeu!", "vlw"])
def test_agradecimento(texto):
    _, c = rodar(texto)
    assert c.textos() == [txt.DE_NADA]


def test_texto_solto_que_parece_endereco_ja_vira_busca():
    dados, c = rodar("Rua Halfeld, Centro")
    assert c.enviadas[-1].mapa == HALFELD.posicao
    assert etapa(dados) == CONFIRMANDO_LOCAL


def test_cep_solto_ja_vira_busca():
    dados, _ = rodar("36015-000")
    assert etapa(dados) == CONFIRMANDO_LOCAL


def test_texto_sem_sentido_orienta_com_opcoes():
    _, c = rodar("batata")
    assert c.textos() == [txt.NAO_ENTENDI]
    assert "/novo" in txt.NAO_ENTENDI and "CEP" in txt.NAO_ENTENDI


def test_comando_desconhecido_diz_qual_e_sugere():
    _, c = rodar("/xyz<b>")
    assert "/xyz&lt;b&gt;" in c.textos()[0]
    assert "/novo" in c.textos()[0]


@pytest.mark.parametrize(
    "texto, esperado",
    [
        ("36015-000", True),
        ("36015000", True),
        ("Rua Halfeld 500", True),
        ("av. rio branco", True),
        ("Praça da Estação", True),
        ("oi tudo bem", False),
        ("1234", False),
        ("casa", False),
    ],
)
def test_parece_endereco(texto, esperado):
    assert parece_endereco(texto) is esperado


# ---------------- Comandos que interrompem ----------------


def test_comando_no_meio_do_cadastro_cancela_a_etapa():
    dados, _ = rodar("/novo Rua Halfeld, Centro", "/locais")
    conversa = dados.conversas["telegram:42"]
    assert (conversa.etapa, conversa.posicao_pendente, conversa.descricao_pendente) == (OCIOSA, None, None)


def test_cursor_retoma_de_onde_parou_e_ignora_mensagens_sem_chat():
    dados = Instantaneo(cursores={"telegram": 10})
    b, c = bot([msg(11, "/ajuda"), MensagemRecebida(12, "", "")])
    assert b.processar(dados) == 1
    assert c.pedidos_offset == [11]
    assert dados.cursores["telegram"] == 12


def test_comando_com_mencao_ao_bot_funciona():
    _, c = rodar("/ajuda@AlertaToro_bot")
    assert c.textos() == [txt.AJUDA]


@pytest.mark.parametrize("comando", [nome for nome, _ in txt.COMANDOS])
def test_todo_comando_do_menu_e_entendido_pelo_bot(comando):
    _, c = rodar(f"/{comando}")
    assert c.textos() and "Não conheço" not in c.textos()[0]


# ---------------- Remoção, pausa ----------------

DOIS_LOCAIS = ({"loc": PRACA_SAO_MATEUS}, "Casa", {"loc": BEIRA_RIO}, "Trabalho")


def test_remover_sem_parametro_mostra_botoes_e_aceita_o_toque():
    dados = Instantaneo(avisos={"telegram:42|casa": EstadoAviso(N.ALERTA, AGORA)})
    dados, c = rodar(*DOIS_LOCAIS, "/remover", "🗑️ 1. Casa", dados=dados)
    pergunta = c.enviadas[-2]
    assert [b.texto for b in pergunta.botoes] == ["🗑️ 1. Casa", "🗑️ 2. Trabalho", txt.BOTAO_CANCELAR]
    assert "Casa" in c.textos()[-1] and "removido" in c.textos()[-1]
    assert [loc.rotulo for loc in locais(dados)] == ["Trabalho"]
    assert "telegram:42|casa" not in dados.avisos
    assert etapa(dados) == OCIOSA


@pytest.mark.parametrize("escolha", ["2", "trabalho", "Trabalho"])
def test_remover_por_numero_ou_nome(escolha):
    dados, _ = rodar(*DOIS_LOCAIS, "/remover", escolha)
    assert [loc.rotulo for loc in locais(dados)] == ["Casa"]


def test_remover_direto_com_parametro():
    dados, _ = rodar(*DOIS_LOCAIS, "/remover 1")
    assert [loc.rotulo for loc in locais(dados)] == ["Trabalho"]


def test_remover_escolha_invalida_mostra_de_novo():
    dados, c = rodar(*DOIS_LOCAIS, "/remover 9")
    assert "Não achei esse lugar" in c.textos()[-1]
    assert etapa(dados) == ESCOLHENDO_REMOCAO
    assert len(locais(dados)) == 2


def test_remover_cancelar():
    dados, c = rodar(*DOIS_LOCAIS, "/remover", "Cancelar")
    assert c.textos()[-1] == txt.REMOCAO_CANCELADA
    assert len(locais(dados)) == 2 and etapa(dados) == OCIOSA


def test_remover_sem_locais():
    _, c = rodar("/remover", "/remover 1", "/locais")
    assert c.textos() == [txt.SEM_LOCAIS] * 3


def test_listar_parar_voltar():
    dados, c = rodar(*DOIS_LOCAIS, "/locais", "/parar", "/voltar")
    assert "1. Casa\n2. Trabalho 🌊" in c.textos()[-3]
    assert c.textos()[-2:] == [txt.PAROU, txt.VOLTOU]
    assert dados.inscritos["telegram:42"].ativo


# ---------------- Status e erros ----------------


def test_status_usa_avaliador_injetado():
    chamadas = []

    def avaliar(locs):  # type: ignore[no-untyped-def]
        chamadas.append(list(locs))
        return [
            Avaliacao(loc, N.ALERTA, (Motivo(CodigoMotivo.CHUVA_1H_ALERTA, N.ALERTA, {"mm": 16}),), condicoes(acumulados(mm_1h=16)))
            for loc in locs
        ]

    _, c = rodar({"loc": PRACA_SAO_MATEUS}, "Casa", "/status", avaliar=avaliar)
    assert len(chamadas) == 1
    assert "🟠 <b>Casa</b>: chuva forte, pode alagar" in c.textos()[-1]
    assert "/status detalhado" in c.textos()[-1]


def test_status_detalhado_mostra_os_numeros():
    def avaliar(locs):  # type: ignore[no-untyped-def]
        return [
            Avaliacao(loc, N.ALERTA, (Motivo(CodigoMotivo.CHUVA_1H_ALERTA, N.ALERTA, {"mm": 16}),), condicoes(acumulados(mm_1h=16)))
            for loc in locs
        ]

    _, c = rodar({"loc": PRACA_SAO_MATEUS}, "Casa", "/status detalhado", avaliar=avaliar)
    assert "🟠 <b>Casa</b>: alerta" in c.textos()[-1]
    assert "Última hora: 16 mm" in c.textos()[-1]


def test_modo_por_botao_fica_salvo_e_muda_o_status():
    def avaliar(locs):  # type: ignore[no-untyped-def]
        return [Avaliacao(loc, N.NORMAL, (), condicoes(acumulados(mm_1h=3))) for loc in locs]

    dados, c = rodar({"loc": PRACA_SAO_MATEUS}, "Casa", "/modo", "📊 Detalhado", "/status", avaliar=avaliar)
    assert "modo <b>simples</b>" in c.textos()[-3]
    assert dados.inscritos["telegram:42"].modo is ModoAviso.DETALHADO
    assert "Última hora: 3,0 mm" in c.textos()[-1]
    assert etapa(dados) == "ociosa"


@pytest.mark.parametrize("arg", ["simples", "Simples", "resumido"])
def test_modo_com_parametro_ja_troca(arg):
    dados, c = rodar("/modo detalhado", f"/modo {arg}")
    assert dados.inscritos["telegram:42"].modo is ModoAviso.SIMPLES
    assert "avisos curtos" in c.textos()[-1]


def test_modo_resposta_invalida_pergunta_de_novo():
    dados, c = rodar("/modo", "sei lá")
    assert "Toque em" in c.textos()[-1]
    assert etapa(dados) == "escolhendo_modo"
    assert dados.inscritos["telegram:42"].modo is ModoAviso.SIMPLES


def test_status_sem_locais_orienta():
    _, c = rodar("/status")
    assert c.textos() == [txt.SEM_LOCAIS]


def test_erro_inesperado_responde_e_continua():
    def explode(_):  # type: ignore[no-untyped-def]
        raise RuntimeError("bug")

    dados = Instantaneo()
    b, c = bot([msg(1, "/status"), msg(2, "/ajuda")], explode)
    assert b.processar(dados) == 1
    assert c.textos() == [txt.ERRO_INTERNO, txt.AJUDA]


def test_pessoas_diferentes_tem_conversas_independentes():
    dados = Instantaneo()
    b, _ = bot([msg(1, "/novo Rua Halfeld, Centro", chat="1"), msg(2, "Casa", chat="2")])
    b.processar(dados)
    assert dados.conversas["telegram:1"].etapa == CONFIRMANDO_LOCAL
    assert dados.conversas["telegram:2"].etapa == OCIOSA


def test_figurinha_ou_foto_enquanto_espera_o_lugar_pede_de_novo():
    dados, c = rodar("/novo", {"texto": None})
    assert c.textos()[-1] == txt.PEDIR_LOCAL
    assert etapa(dados) == AGUARDANDO_LOCAL


def test_limite_atingido_entre_o_pino_e_o_nome_e_explicado():
    from toro.dominio.modelos import Inscrito, Local
    from toro.portas import Conversa

    cheio = Inscrito("telegram:42", "telegram", "42", "Ana", tuple(Local(f"l{i}", f"L{i}", PRACA_SAO_MATEUS, False) for i in range(5)))
    dados = Instantaneo(inscritos={cheio.id: cheio}, conversas={cheio.id: Conversa(AGUARDANDO_NOME, PRACA_SAO_MATEUS)})
    dados, c = rodar("Sexto", dados=dados)
    assert "5" in c.textos()[-1]
    assert len(locais(dados)) == 5


# ---------------- /queda: morador relata queda de pedra ----------------


def _area_blocos():  # type: ignore[no-untyped-def]
    lado = 0.002
    p = PRACA_SAO_MATEUS
    anel = ((p.lon - lado, p.lat - lado), (p.lon + lado, p.lat - lado), (p.lon + lado, p.lat + lado), (p.lon - lado, p.lat - lado))
    return AreaRisco("blocos1", Frente.GEOLOGICA, GrauRisco.R3, "Queda de blocos", "Paineiras", "C1", ((anel,),))


def _dados_com_vizinhos():  # type: ignore[no-untyped-def]
    from toro.dominio.modelos import Inscrito, Local

    p = PRACA_SAO_MATEUS
    vizinho_80m = Coordenada(p.lat, p.lon + 0.002 + 0.00078)  # fora do polígono, dentro da margem
    dados = Instantaneo()
    dados.inscritos = {
        "telegram:42": Inscrito("telegram:42", "telegram", "42", "Ana", (Local("casa", "Casa", p, False),)),
        "telegram:7": Inscrito("telegram:7", "telegram", "7", "Bia", (Local("ap", "Apê", vizinho_80m, False, True),)),
        "telegram:6": Inscrito("telegram:6", "telegram", "6", "Edu", (Local("ap", "Apê", vizinho_80m, False),)),  # não aceitou
        "telegram:8": Inscrito("telegram:8", "telegram", "8", "Caio", (Local("x", "Trabalho", BEIRA_RIO, False),)),
        "telegram:9": Inscrito("telegram:9", "telegram", "9", "Duda", (Local("y", "Casa", p, False),), ativo=False),
    }
    return dados


def test_queda_relatada_avisa_na_hora_os_vizinhos_da_mesma_encosta():
    _, c = rodar("/queda", dados=_dados_com_vizinhos(), areas=(_area_blocos(),))
    para = {m.destino: m.texto for m in c.enviadas}
    # vizinhos a 80 m (aceitando ou não os avisos de chuva) + confirmação; longe e pausado ficam de fora
    assert set(para) == {"7", "6", "42"}
    assert "PERIGO" in para["6"] and "QUEDA DE PEDRA RELATADA" in para["7"] and "Apê" in para["7"] and "199" in para["7"]
    assert "Ana" not in para["7"]  # não expõe quem relatou
    assert "avisei 2 pessoas" in para["42"] and "199" in para["42"]


def test_queda_relatada_longe_de_encosta_de_blocos_so_orienta():
    dados = _dados_com_vizinhos()
    dados.inscritos["telegram:42"] = dados.inscritos["telegram:8"].__class__(
        "telegram:42", "telegram", "42", "Ana", dados.inscritos["telegram:8"].locais
    )
    _, c = rodar("/queda", dados=dados, areas=(_area_blocos(),))
    assert [m.destino for m in c.enviadas] == ["42"]
    assert c.textos()[0] == txt.QUEDA_SEM_ENCOSTA


def test_cadastro_perto_de_encosta_de_blocos_pergunta_e_ativa_os_avisos():
    dados, c = rodar({"loc": PRACA_SAO_MATEUS}, "Casa", txt.BOTAO_ENCOSTA_SIM, areas=(_area_blocos(),))
    assert any("encosta de pedra" in t for t in c.textos())
    assert locais(dados)[0].aviso_encosta is True
    assert c.textos()[-1] == txt.ENCOSTA_ATIVADA and etapa(dados) == OCIOSA


def test_cadastro_longe_de_encosta_nao_pergunta():
    dados, c = rodar({"loc": BEIRA_RIO}, "Casa", areas=(_area_blocos(),))
    assert not any("encosta de pedra" in t for t in c.textos())
    assert locais(dados)[0].aviso_encosta is False


def test_comando_encosta_liga_e_desliga_para_quem_ja_esta_cadastrado():
    dados = _dados_com_vizinhos()
    dados, c = rodar("/encosta", txt.BOTAO_ENCOSTA_SIM, dados=dados, areas=(_area_blocos(),))
    assert locais(dados)[0].aviso_encosta is True
    dados.cursores.clear()  # as mensagens de teste recomeçam do id 1
    dados, c = rodar("/encosta", "não", dados=dados, areas=(_area_blocos(),))
    assert locais(dados)[0].aviso_encosta is False
    assert c.textos()[-1] == txt.ENCOSTA_RECUSADA


def test_textos_da_queda_iguais_aos_do_worker():
    import json
    from pathlib import Path

    f = json.loads((Path(__file__).parents[1] / "fixtures" / "queda_textos.json").read_text(encoding="utf-8"))
    assert txt.queda_relatada(f["rotulo"]) == f["relatada"]
    for n in (0, 1, 3):
        assert txt.queda_confirmada("Casa", n) == f[f"confirmada_{n}"]


def test_destinos_das_encostas_para_o_worker():
    from toro.aplicacao.encostas import destinos_encostas

    enc = destinos_encostas(_dados_com_vizinhos(), [_area_blocos()], 0.1, "telegram", AGORA)
    por_chat = {d["chat_id"]: d for d in enc["destinos"]}
    assert set(por_chat) == {42, 7, 6}  # todos no raio, com ou sem opt-in; pausado e longe ficam de fora
    assert por_chat[7] == {"chat_id": 7, "rotulo": "Apê", "encostas": ["blocos1"]}
    assert enc["gerado_em"] == AGORA.isoformat()
