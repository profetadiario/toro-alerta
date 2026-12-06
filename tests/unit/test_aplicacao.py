from datetime import timedelta

import pytest

from tests.conftest import AGORA, BEIRA_RIO, PRACA_SAO_MATEUS, CanalFalso, acumulados, condicoes, rio
from toro.aplicacao import monitorar
from toro.aplicacao.bot import AGUARDANDO_LOCAL, AGUARDANDO_NOME, AreaAtendida, ProcessadorBot
from toro.aplicacao.coleta import Panorama, coletar, condicoes_no_ponto
from toro.apresentacao import mensagens as txt
from toro.dominio.modelos import (
    AmostraRadar,
    Avaliacao,
    CodigoMotivo,
    Coordenada,
    Estacao,
    Inscrito,
    Local,
    Motivo,
)
from toro.dominio.modelos import (
    NivelRisco as N,
)
from toro.dominio.politica import EstadoAviso, TipoAviso
from toro.portas import Instantaneo, MensagemRecebida

CENTRO = Coordenada(-21.7612, -43.3496)
RIO_LINHA = [Coordenada(-21.7440, -43.3700), Coordenada(-21.7450, -43.3500)]  # passa ao lado da Av. Brasil


# ---------------- Bot ----------------


def msg(uid, texto=None, loc=None, chat="42"):  # type: ignore[no-untyped-def]
    return MensagemRecebida(uid, chat, "Ana <script>", texto, loc)


def bot(entrada, avaliar=None):  # type: ignore[no-untyped-def]
    c = CanalFalso(entrada)
    b = ProcessadorBot(c, AreaAtendida(CENTRO, 30), RIO_LINHA, 0.5, avaliar or (lambda locais: []))
    return b, c


def test_cadastro_completo_pelo_fluxo_feliz():
    dados = Instantaneo()
    b, c = bot([msg(1, "/start"), msg(2, loc=BEIRA_RIO), msg(3, "  Trabalho   da  Ana ")])
    assert b.processar(dados) == 3
    insc = dados.inscritos["telegram:42"]
    assert insc.locais[0].rotulo == "Trabalho da Ana"
    assert insc.locais[0].id == "trabalho-da-ana"
    assert insc.locais[0].perto_do_rio is True
    assert dados.conversas[insc.id].etapa == "ociosa"
    assert dados.cursores["telegram"] == 3
    assert "Ana &lt;script&gt;" in c.textos()[0]  # nome do usuário escapado
    assert c.enviadas[0].botoes[0].pede_localizacao
    assert "Paraibuna" in c.textos()[-1]


def test_local_longe_do_rio_nao_liga_alerta_de_cheia():
    dados = Instantaneo()
    b, _ = bot([msg(1, loc=PRACA_SAO_MATEUS), msg(2, "Casa")])
    b.processar(dados)
    assert dados.inscritos["telegram:42"].locais[0].perto_do_rio is False


def test_localizacao_fora_da_area_e_recusada():
    dados = Instantaneo()
    b, c = bot([msg(1, loc=Coordenada(-23.55, -46.63))])  # São Paulo
    b.processar(dados)
    assert "fora da área" in c.textos()[-1]
    assert dados.conversas["telegram:42"].etapa == AGUARDANDO_LOCAL
    assert dados.inscritos["telegram:42"].locais == ()


def test_cursor_retoma_de_onde_parou_e_ignora_mensagens_sem_chat():
    dados = Instantaneo(cursores={"telegram": 10})
    b, c = bot([msg(11, "/ajuda"), MensagemRecebida(12, "", "")])
    assert b.processar(dados) == 1
    assert c.pedidos_offset == [11]
    assert dados.cursores["telegram"] == 12


def test_texto_solto_sem_contexto_e_comando_desconhecido():
    dados = Instantaneo()
    b, c = bot([msg(1, "bom dia"), msg(2, "/xyz")])
    b.processar(dados)
    assert c.textos() == [txt.NAO_ENTENDI, txt.NAO_ENTENDI]


def test_texto_quando_espera_localizacao_repete_pedido():
    dados = Instantaneo()
    b, c = bot([msg(1, "/novo"), msg(2, "rua tal 123")])
    b.processar(dados)
    assert c.textos()[-1] == txt.PEDIR_LOCAL


def test_comando_no_meio_do_cadastro_cancela_a_etapa():
    dados = Instantaneo()
    b, _ = bot([msg(1, loc=PRACA_SAO_MATEUS), msg(2, "/locais")])
    b.processar(dados)
    assert dados.conversas["telegram:42"].etapa == "ociosa"
    assert dados.conversas["telegram:42"].posicao_pendente is None


def test_nomes_repetidos_ganham_id_unico_e_limite_de_locais():
    entrada = []
    for n in range(6):
        entrada += [msg(2 * n + 1, loc=PRACA_SAO_MATEUS), msg(2 * n + 2, "Casa")]
    dados = Instantaneo()
    b, c = bot(entrada)
    b.processar(dados)
    ids = [loc.id for loc in dados.inscritos["telegram:42"].locais]
    assert ids == ["casa", "casa-2", "casa-3", "casa-4", "casa-5"]
    assert txt.LIMITE in c.textos()


def test_nome_vazio_pede_de_novo():
    dados = Instantaneo()
    b, c = bot([msg(1, loc=PRACA_SAO_MATEUS), msg(2, "   ")])
    b.processar(dados)
    assert c.textos()[-1] == txt.NOME_INVALIDO
    assert dados.conversas["telegram:42"].etapa == AGUARDANDO_NOME


def test_listar_remover_parar_voltar():
    dados = Instantaneo()
    b, c = bot(
        [
            msg(1, loc=PRACA_SAO_MATEUS),
            msg(2, "Casa"),
            msg(3, loc=BEIRA_RIO),
            msg(4, "Trabalho"),
            msg(5, "/locais"),
            msg(6, "/remover"),
            msg(7, "/remover 9"),
            msg(8, "/remover 1"),
            msg(9, "/parar"),
            msg(10, "/voltar"),
        ]
    )
    dados.avisos["telegram:42|casa"] = EstadoAviso(N.ALERTA, AGORA)
    b.processar(dados)
    t = c.textos()
    assert "1. Casa\n2. Trabalho 🌊" in t[4]
    assert t[5].startswith("Use /remover") and t[6].startswith("Use /remover")
    assert "Casa removido" in t[7]
    assert [loc.rotulo for loc in dados.inscritos["telegram:42"].locais] == ["Trabalho"]
    assert "telegram:42|casa" not in dados.avisos
    assert t[8] == txt.PAROU and t[9] == txt.VOLTOU
    assert dados.inscritos["telegram:42"].ativo


def test_status_usa_avaliador_injetado():
    chamadas = []

    def avaliar(locais):  # type: ignore[no-untyped-def]
        chamadas.append(list(locais))
        return [
            Avaliacao(loc, N.ALERTA, (Motivo(CodigoMotivo.CHUVA_1H_ALERTA, N.ALERTA, {"mm": 16}),), condicoes(acumulados(mm_1h=16)))
            for loc in locais
        ]

    dados = Instantaneo()
    b, c = bot([msg(1, loc=PRACA_SAO_MATEUS), msg(2, "Casa"), msg(3, "/status")], avaliar)
    b.processar(dados)
    assert len(chamadas) == 1
    assert "🟠 <b>Casa</b>: alerta" in c.textos()[-1]
    assert "16 mm na última hora" in c.textos()[-1]


def test_erro_inesperado_responde_e_continua():
    def explode(_):  # type: ignore[no-untyped-def]
        raise RuntimeError("bug")

    dados = Instantaneo()
    b, c = bot([msg(1, "/status"), msg(2, "/ajuda")], explode)
    assert b.processar(dados) == 1
    assert "problema" in c.textos()[0] and c.textos()[1] == txt.AJUDA


# ---------------- Coleta ----------------


class Pluvio:
    def __init__(self, falha_lista=False):  # type: ignore[no-untyped-def]
        self.falha_lista = falha_lista

    def listar(self):  # type: ignore[no-untyped-def]
        if self.falha_lista:
            raise RuntimeError("fora do ar")
        return [Estacao(1, "Centro", CENTRO), Estacao(2, "Quebrada", PRACA_SAO_MATEUS)]

    def serie_horaria(self, id_):  # type: ignore[no-untyped-def]
        if id_ == 2:
            raise RuntimeError("timeout")
        return [(AGORA - timedelta(hours=h), 2.0) for h in range(10)]


class Rios:
    def listar(self):  # type: ignore[no-untyped-def]
        return [rio(2.3)]


class RadarFixo:
    horario = AGORA

    def __init__(self, dbz=None, km=None):  # type: ignore[no-untyped-def]
        self.dbz, self.km = dbz, km

    def amostrar(self, centro, raio_km, dbz_forte):  # type: ignore[no-untyped-def]
        return AmostraRadar(self.dbz, self.km if raio_km > 5 else None)


def panorama(radar=None, falha_lista=False):  # type: ignore[no-untyped-def]
    return coletar(AGORA, Pluvio(falha_lista), Rios(), lambda: radar or RadarFixo(), [], paralelismo=2)


def test_coleta_tolera_falhas_parciais():
    p = panorama()
    assert len(p.leituras) == 2
    assert p.leituras[1].acumulados is None
    assert any("estacao 2" in f for f in p.falhas)


def test_coleta_sem_lista_de_estacoes_e_sem_radar():
    def sem_radar():  # type: ignore[no-untyped-def]
        raise RuntimeError("radar off")

    p = coletar(AGORA, Pluvio(falha_lista=True), Rios(), sem_radar, [])
    assert p.leituras == () and p.radar is None and len(p.falhas) == 2


def test_condicoes_no_ponto_usa_estacao_valida_mais_proxima_e_rio_so_quando_perto(lim):
    p = panorama(RadarFixo(dbz=40, km=8.0))
    c = condicoes_no_ponto(p, BEIRA_RIO, True, lim)
    assert c.chuva is not None and c.chuva.mm_3h == 6
    assert c.estacoes_usadas == ("Centro",)
    assert c.rio is not None and c.radar_aproximacao == AmostraRadar(40, 8.0)
    assert condicoes_no_ponto(p, BEIRA_RIO, False, lim).rio is None


# ---------------- Monitoramento ----------------


def dados_com(*locais: Local, ativo: bool = True) -> Instantaneo:
    i = Inscrito("telegram:42", "telegram", "42", "Ana", tuple(locais), ativo)
    return Instantaneo(inscritos={i.id: i})


TRABALHO = Local("trabalho", "Trabalho", BEIRA_RIO, True)


def test_ciclo_avisa_ao_subir_e_nao_repete_no_ciclo_seguinte(lim):
    p = panorama()  # rio a 2,3 m (acima da cota de alerta) -> perigo
    dados = dados_com(TRABALHO)
    c = CanalFalso()
    r1 = monitorar.ciclo(p, dados, {"telegram": c}, lim)
    r2 = monitorar.ciclo(p, dados, {"telegram": c}, lim)
    assert (r1.avisos_enviados, r2.avisos_enviados) == (1, 0)
    assert "🔴 <b>Trabalho: PERIGO</b>" in c.textos()[0]
    assert "Bombeiros 193" in c.textos()[0]
    assert dados.avisos["telegram:42|trabalho"].nivel is N.PERIGO


def test_ciclo_ignora_inativos_e_canal_inexistente(lim):
    p = panorama()
    assert monitorar.ciclo(p, dados_com(TRABALHO, ativo=False), {"telegram": CanalFalso()}, lim).locais_avaliados == 0
    rel = monitorar.ciclo(p, dados_com(TRABALHO), {}, lim)
    assert rel.avisos_enviados == 0


def test_falha_de_envio_nao_grava_estado_para_tentar_de_novo(lim):
    dados = dados_com(TRABALHO)
    rel = monitorar.ciclo(panorama(), dados, {"telegram": CanalFalso(falhar_envio=True)}, lim)
    assert rel.falhas_envio == 1
    assert "telegram:42|trabalho" not in dados.avisos


def test_resumo_publico_nao_vaza_inscritos():
    resumo = monitorar.resumo_publico(panorama())
    texto = str(resumo)
    assert "Ana" not in texto and "telegram" not in texto
    assert resumo["pluviometros"][0]["mm_3h"] == 6
    assert "mm_1h" not in resumo["pluviometros"][1]  # estação sem dado
    assert resumo["rios"][0]["nivel_m"] == 2.3


def test_panorama_sem_radar_no_resumo():
    p = Panorama(AGORA, (), (), None, (), ())
    assert monitorar.resumo_publico(p)["radar_em"] is None


# ---------------- Mensagens ----------------


@pytest.mark.parametrize("codigo", list(CodigoMotivo))
def test_todo_motivo_tem_texto_proprio(codigo):
    valores = {
        "mm": 30,
        "mm_72h": 80,
        "mm_7d": 200,
        "dbz": 50,
        "km": 7,
        "raio_km": 25,
        "nivel_m": 2.5,
        "cota_m": 2.2,
        "limite_1h": 15,
        "falta_3h": 10,
        "nomes": "Mergulhão",
    }
    texto = txt.texto_motivo(Motivo(codigo, N.ALERTA, valores))
    assert texto != codigo.value and len(texto) > 10


def test_aviso_de_normalizacao_e_de_continuidade():
    av = Avaliacao(Local("c", "Casa <1>", PRACA_SAO_MATEUS, False), N.ALERTA, (), condicoes())
    assert "voltou ao normal" in txt.aviso(av, TipoAviso.NORMALIZOU)
    assert "Casa &lt;1&gt;" in txt.aviso(av, TipoAviso.NORMALIZOU)
    assert "continua em ALERTA" in txt.aviso(av, TipoAviso.CONTINUA)


def test_status_sem_locais_e_sem_pluviometro():
    assert "ainda não tem locais" in txt.status([])
    av = Avaliacao(Local("c", "Casa", PRACA_SAO_MATEUS, False), N.NORMAL, (), condicoes())
    assert "sem pluviômetro" in txt.status([av])


@pytest.mark.parametrize("comando", [nome for nome, _ in txt.COMANDOS])
def test_todo_comando_do_menu_e_entendido_pelo_bot(comando):
    b, c = bot([msg(1, f"/{comando}")])
    b.processar(Instantaneo())
    assert c.textos() and c.textos()[0] != txt.NAO_ENTENDI
