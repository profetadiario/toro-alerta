"""Trajetos: regras puras, adaptadores (OSRM, Open-Meteo), consulta e conversa do bot."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta, timezone

import pytest

from tests.conftest import AGORA, BEIRA_RIO, PRACA_SAO_MATEUS, CanalFalso, GeocodificadorFalso, HttpFalso, condicoes
from toro.adaptadores.openmeteo import ErroPrevisao, PrevisaoOpenMeteo
from toro.adaptadores.osrm import ErroRota, RoteadorOsrm, rota_em_linha_reta
from toro.adaptadores.repositorio import desserializar, serializar
from toro.aplicacao.bot import (
    ESCOLHENDO_TRAJETO,
    OCIOSA,
    TRAJETO_CONFIRMA_ORIGEM,
    TRAJETO_DESTINO,
    TRAJETO_HORARIOS,
    TRAJETO_NOME,
    TRAJETO_SENTIDO,
    AreaAtendida,
    ProcessadorBot,
    ler_horarios,
    separar_origem_destino,
)
from toro.aplicacao.trajetos import ConsultorTrajetos
from toro.apresentacao import mensagens as txt
from toro.dominio.modelos import (
    Avaliacao,
    CodigoMotivo,
    Coordenada,
    ErroDominio,
    Inscrito,
    Local,
    Motivo,
    PontoAlagamento,
    Trajeto,
)
from toro.dominio.modelos import NivelRisco as N
from toro.dominio.trajetos import (
    ChuvaNaJanela,
    HoraPrevista,
    Intensidade,
    Janela,
    RotaEncontrada,
    TipoJanela,
    amostrar_rota,
    chuva_na_janela,
    janelas_da_viagem,
    pontos_no_caminho,
)
from toro.portas import Conversa, Instantaneo, LugarEncontrado, MensagemRecebida

FUSO = timezone(timedelta(hours=-3))
CENTRO = Coordenada(-21.7612, -43.3496)
OLEGARIO = Coordenada(-21.7680, -43.3540)
HALFELD = Coordenada(-21.7609, -43.3478)
ROTA = (OLEGARIO, Coordenada(-21.7650, -43.3510), HALFELD)


def trajeto(ida_e_volta=False, ida=None, volta=None, rotulo="Trabalho"):  # type: ignore[no-untyped-def]
    return Trajeto(_slug(rotulo), rotulo, ROTA, 1.4, 6, ida_e_volta, ida, volta)


def _slug(t: str) -> str:
    return t.lower().replace(" ", "-")


def serie(inicio: datetime, mms: list[float], prob: int | None = 50) -> list[HoraPrevista]:
    return [HoraPrevista(inicio + timedelta(hours=i), mm, prob) for i, mm in enumerate(mms)]


# ---------------- Domínio ----------------


def test_trajeto_valida_campos():
    with pytest.raises(ErroDominio):
        Trajeto("x", "", ROTA, 1, 5)
    with pytest.raises(ErroDominio):
        Trajeto("x", "X", (OLEGARIO,), 1, 5)
    with pytest.raises(ErroDominio):
        Trajeto("x", "X", ROTA, -1, 5)
    with pytest.raises(ErroDominio):
        Trajeto("x", "X", ROTA, 1, 9999)
    with pytest.raises(ErroDominio):
        Trajeto("x", "X", ROTA, 1, 5, ida_e_volta=False, hora_volta=time(18))
    t = trajeto()
    assert (t.origem, t.destino) == (OLEGARIO, HALFELD)


def test_inscrito_limite_e_remocao_de_trajetos():
    i = Inscrito("telegram:1", "telegram", "1", "Ana")
    for n in range(Inscrito.LIMITE_TRAJETOS):
        i = i.com_trajeto(trajeto(rotulo=f"T{n}"))
    with pytest.raises(ErroDominio):
        i.com_trajeto(trajeto())
    i = i.sem_trajeto(0)
    assert [t.rotulo for t in i.trajetos] == ["T1", "T2", "T3", "T4"]
    with pytest.raises(ErroDominio):
        i.sem_trajeto(10)
    # mudar outras coisas não perde os trajetos
    assert len(i.desativado().reativado().com_local(Local("c", "Casa", CENTRO, False)).trajetos) == 4


def test_amostrar_rota_espacamento_e_pontas():
    linha = [Coordenada(-21.70, -43.35), Coordenada(-21.80, -43.35)]  # ~11 km em linha reta
    pts = amostrar_rota(linha)
    assert len(pts) == Trajeto.LIMITE_PONTOS
    assert pts[0] == linha[0] and pts[-1] == linha[-1]
    curta = amostrar_rota([CENTRO, Coordenada(-21.7615, -43.3496)])
    assert len(curta) == 2
    assert amostrar_rota([CENTRO, CENTRO]) == (CENTRO, CENTRO)
    with pytest.raises(ErroDominio):
        amostrar_rota([CENTRO])
    # polilinha com vários segmentos: pontos intermediários caem sobre a linha
    tres = amostrar_rota([Coordenada(-21.70, -43.35), Coordenada(-21.75, -43.35), Coordenada(-21.75, -43.30)], max_pontos=5)
    assert len(tres) == 5 and tres[2].lat == pytest.approx(-21.75, abs=0.01)


def test_pontos_no_caminho():
    perto = PontoAlagamento("a", "Perto", "Centro", Coordenada(-21.7650, -43.3512), ())
    longe = PontoAlagamento("b", "Longe", "Benfica", Coordenada(-21.70, -43.42), ())
    assert [p.id for p in pontos_no_caminho(ROTA, [perto, longe])] == ["a"]
    assert pontos_no_caminho((CENTRO,), [perto]) == []


def test_janelas_sem_horario_e_saindo_agora():
    agora = datetime(2026, 12, 6, 14, 0, tzinfo=FUSO)
    [j] = janelas_da_viagem(trajeto(), agora)
    assert j.tipo is TipoJanela.AGORA and j.inicio == agora and j.fim == agora + timedelta(hours=1)
    with pytest.raises(ErroDominio):
        janelas_da_viagem(trajeto(), datetime(2026, 12, 6, 14, 0))


def test_janelas_com_horarios_hoje_e_amanha():
    agora = datetime(2026, 12, 6, 14, 0, tzinfo=FUSO)
    # ordenadas pela partida: a volta de hoje (18h) vem antes da ida de amanhã (7h30)
    j1, j2 = janelas_da_viagem(trajeto(True, time(7, 30), time(18, 0)), agora)
    assert (j1.tipo, j1.partida.day, j1.partida.hour) == (TipoJanela.VOLTA, 6, 18)
    assert (j2.tipo, j2.partida.day, j2.partida.hour) == (TipoJanela.IDA, 7, 7)
    # viagem em andamento ainda conta como "hoje", e a janela não começa no passado
    [j] = janelas_da_viagem(trajeto(ida=time(13, 55)), agora)
    assert j.partida.day == 6 and j.inicio == agora


def test_chuva_na_janela_pior_caso_e_trecho():
    agora = datetime(2026, 12, 6, 17, 0, tzinfo=UTC)
    janela = Janela(TipoJanela.IDA, agora, agora + timedelta(minutes=40), agora)
    previsoes = [serie(agora, [0, 0]), serie(agora, [1.0, 0]), serie(agora, [6.0, 20.0], prob=80)]
    c = chuva_na_janela(previsoes, janela)
    assert c.mm_max == 6.0 and c.probabilidade_max == 80 and c.fracao_do_caminho == 1.0
    assert c.pico == agora and c.intensidade is Intensidade.MODERADA  # a hora seguinte (20 mm) está fora da janela
    volta = chuva_na_janela(previsoes, Janela(TipoJanela.VOLTA, agora, agora + timedelta(minutes=40), agora))
    assert volta.fracao_do_caminho == 0.0  # na volta, o fim da rota é a saída
    vazio = chuva_na_janela([[]], janela)
    assert vazio.sem_dado and vazio.intensidade is Intensidade.SECO


@pytest.mark.parametrize(
    ("mm", "prob", "esperado"),
    [
        (0, 10, Intensidade.SECO),
        (0, 60, Intensidade.FRACA),
        (1, None, Intensidade.FRACA),
        (3, 50, Intensidade.MODERADA),
        (12, 90, Intensidade.FORTE),
    ],
)
def test_intensidade(mm, prob, esperado):
    j = Janela(TipoJanela.AGORA, AGORA, AGORA, AGORA)
    assert ChuvaNaJanela(j, mm, prob, AGORA, 0.5).intensidade is esperado


def test_hora_prevista_e_rota_validam():
    with pytest.raises(ErroDominio):
        HoraPrevista(datetime(2026, 1, 1), 1, 1)
    with pytest.raises(ErroDominio):
        HoraPrevista(AGORA, -1, 1)
    with pytest.raises(ErroDominio):
        HoraPrevista(AGORA, 1, 101)
    with pytest.raises(ErroDominio):
        RotaEncontrada((CENTRO,), 1, 1)


# ---------------- Adaptadores ----------------


def resposta_osrm(coords):  # type: ignore[no-untyped-def]
    return {"code": "Ok", "routes": [{"distance": 2345.6, "duration": 400, "geometry": {"type": "LineString", "coordinates": coords}}]}


def test_osrm_monta_rota_amostrada():
    coords = [[-43.3541, -21.7679], [-43.3510, -21.7650], [-43.3479, -21.7610]]
    http = HttpFalso({"router.project-osrm.org": resposta_osrm(coords)})
    r = RoteadorOsrm(http).rota(OLEGARIO, HALFELD)
    assert r.distancia_km == 2.3 and r.duracao_min == 7
    assert r.pontos[0] == OLEGARIO and r.pontos[-1] == HALFELD
    assert "-43.35400,-21.76800;-43.34780,-21.76090" in http.chamadas[0][1]


@pytest.mark.parametrize(
    "resposta",
    [
        {"code": "NoRoute", "routes": []},
        {"code": "Ok", "routes": [{"distance": -1, "duration": 1, "geometry": {"coordinates": [[0, 0], [1, 1]]}}]},
        {"code": "Ok", "routes": [{"distance": 1, "duration": 1, "geometry": {"coordinates": [[0, 95], [1, 1]]}}]},
        "lixo",
    ],
)
def test_osrm_rejeita_resposta_ruim(resposta):
    with pytest.raises(ErroRota):
        RoteadorOsrm(HttpFalso({"osrm": resposta})).rota(OLEGARIO, HALFELD)


def test_rota_em_linha_reta():
    r = rota_em_linha_reta(OLEGARIO, HALFELD)
    assert r.pontos[0] == OLEGARIO and r.pontos[-1] == HALFELD and r.duracao_min >= 1


T0 = int(datetime(2026, 12, 6, 18, 0, tzinfo=UTC).timestamp())


def ponto_meteo(mm, prob):  # type: ignore[no-untyped-def]
    return {
        "latitude": -21.75,
        "longitude": -43.35,
        "hourly": {"time": [T0, T0 + 3600], "precipitation": mm, "precipitation_probability": prob},
    }


def test_open_meteo_varios_pontos_num_pedido():
    http = HttpFalso({"open-meteo": [ponto_meteo([0.0, 2.5], [10, 70]), ponto_meteo([None, 1.0], [None, 30])]})
    series = PrevisaoOpenMeteo(http).chuva_por_hora([OLEGARIO, HALFELD])
    assert [h.mm for h in series[0]] == [0.0, 2.5] and series[0][1].probabilidade == 70
    assert len(series[1]) == 1  # hora sem dado é descartada, não vira 0 mm
    params = http.chamadas[0][2]
    assert params["latitude"] == "-21.7680,-21.7609" and params["timeformat"] == "unixtime"
    assert series[0][0].inicio == datetime(2026, 12, 6, 18, 0, tzinfo=UTC)


def test_open_meteo_um_ponto_vem_como_objeto_e_sem_probabilidade():
    item = {"hourly": {"time": [T0], "precipitation": [0.4]}}
    [s] = PrevisaoOpenMeteo(HttpFalso({"open-meteo": item})).chuva_por_hora([CENTRO])
    assert s[0].probabilidade is None
    assert PrevisaoOpenMeteo(HttpFalso()).chuva_por_hora([]) == []


@pytest.mark.parametrize(
    "resposta",
    [
        [ponto_meteo([0.0], [10, 70])],  # séries de tamanhos diferentes
        [ponto_meteo([0.0, 1.0], [1, 2]), ponto_meteo([0.0, 1.0], [1, 2])],  # pedi 1, vieram 2
        {"erro": True},
    ],
)
def test_open_meteo_rejeita_resposta_ruim(resposta):
    with pytest.raises(ErroPrevisao):
        PrevisaoOpenMeteo(HttpFalso({"open-meteo": resposta})).chuva_por_hora([CENTRO])


def test_open_meteo_limita_pontos():
    with pytest.raises(ErroPrevisao):
        PrevisaoOpenMeteo(HttpFalso()).chuva_por_hora([CENTRO] * 51)


def test_repositorio_guarda_trajetos_e_rascunho():
    i = Inscrito("telegram:42", "telegram", "42", "Ana").com_trajeto(trajeto(True, time(7, 30), time(18)))
    conv = Conversa(TRAJETO_HORARIOS, origem=OLEGARIO, destino=HALFELD, texto_destino="x", ida_e_volta=True, hora_ida=time(7))
    d = desserializar(serializar(Instantaneo(inscritos={i.id: i}, conversas={i.id: conv})))
    assert d.inscritos[i.id].trajetos == i.trajetos
    c = d.conversas[i.id]
    assert (c.origem, c.destino, c.ida_e_volta, c.hora_ida, c.texto_destino) == (OLEGARIO, HALFELD, True, time(7), "x")


# ---------------- Consulta ----------------


class Relogio:
    def __init__(self, agora: datetime) -> None:
        self._agora = agora

    def agora(self) -> datetime:
        return self._agora


class PrevisaoFixa:
    def __init__(self, mms: list[float] | None = None, prob: int = 80, erro: bool = False) -> None:
        self.mms, self.prob, self.erro = mms or [0.0] * 30, prob, erro
        self.pedidos: list[int] = []

    def chuva_por_hora(self, pontos):  # type: ignore[no-untyped-def]
        self.pedidos.append(len(pontos))
        if self.erro:
            raise RuntimeError("fora do ar")
        inicio = datetime(2026, 12, 6, 0, 0, tzinfo=UTC)
        return [serie(inicio, self.mms, self.prob) for _ in pontos]


PONTO_HALFELD = PontoAlagamento("h", "Rua Halfeld × Av. Rio Branco", "Centro", Coordenada(-21.7612, -43.3480), ())


def avaliar_com(nivel):  # type: ignore[no-untyped-def]
    def avaliar(locais):  # type: ignore[no-untyped-def]
        motivo = Motivo(CodigoMotivo.CHUVA_1H_ALERTA, nivel, {"mm": 12.0})
        return [Avaliacao(loc, nivel if k == 1 else N.NORMAL, (motivo,), condicoes()) for k, loc in enumerate(locais)]

    return avaliar


def test_consulta_junta_previsao_situacao_atual_e_pontos():
    mms = [0.0] * 24
    mms[15] = 9.0  # 15h UTC = 12h em Juiz de Fora
    previsao = PrevisaoFixa(mms)
    c = ConsultorTrajetos(
        previsao, Relogio(AGORA - timedelta(minutes=10)), FUSO, avaliar_com(N.ALERTA), [PONTO_HALFELD], [BEIRA_RIO, CENTRO]
    )
    r = c.consultar(trajeto())
    assert previsao.pedidos == [3]
    assert (
        r.chuvas[0].intensidade is Intensidade.FORTE
        and r.chuvas[0].pico is not None
        and r.chuvas[0].pico.utcoffset() == timedelta(hours=-3)
    )
    assert r.situacao_atual is not None and r.situacao_atual.nivel is N.ALERTA
    texto = txt.resposta_trajeto(r)
    assert "⛈️" in texto and "chuva forte" in texto and "até 9,0 mm/h" in texto and "por volta das 12h" in texto
    assert "Agora</b>: alerta no caminho" in texto and "Costuma alagar no caminho" in texto and "Halfeld" in texto


def test_consulta_seca_nao_assusta_e_falha_de_previsao_avisa():
    c = ConsultorTrajetos(PrevisaoFixa(prob=5), Relogio(AGORA), FUSO, avaliar_com(N.NORMAL), [PONTO_HALFELD])
    texto = txt.resposta_trajeto(c.consultar(trajeto(True, time(7, 30), time(18))))
    assert "sem chuva prevista" in texto and "Já alagou" not in texto and "Agora" not in texto
    assert "Volta, hoje 18:00" in texto and "Ida, amanhã 07:30" in texto
    falhou = ConsultorTrajetos(PrevisaoFixa(erro=True), Relogio(AGORA), FUSO).consultar(trajeto())
    assert falhou.previsao_falhou and "não respondeu" in txt.resposta_trajeto(falhou)


def test_consulta_tolera_falha_na_avaliacao_atual():
    def quebra(locais):  # type: ignore[no-untyped-def]
        raise RuntimeError("cemaden fora")

    r = ConsultorTrajetos(PrevisaoFixa(), Relogio(AGORA), FUSO, quebra).consultar(trajeto())
    assert r.situacao_atual is None and not r.previsao_falhou


def test_texto_garoa_e_sem_dado():
    j = Janela(TipoJanela.AGORA, AGORA, AGORA, AGORA)
    assert "pode chover fraco — pouca água" in txt._linha_chuva(ChuvaNaJanela(j, 0.0, 60, AGORA, 0.1), AGORA)
    assert "perto da saída" in txt._linha_chuva(ChuvaNaJanela(j, 1.0, 60, AGORA, 0.1), AGORA)
    assert "no meio do caminho" in txt._linha_chuva(ChuvaNaJanela(j, 1.0, 60, AGORA, 0.5), AGORA)
    assert "sem previsão" in txt._linha_chuva(ChuvaNaJanela(j, 0, None, None, None, sem_dado=True), AGORA)
    longe = Janela(TipoJanela.IDA, AGORA, AGORA, AGORA + timedelta(days=3))
    assert "09/12" in txt._linha_chuva(ChuvaNaJanela(longe, 0, None, None, None), AGORA)


# ---------------- Conversa ----------------


def test_separar_origem_destino():
    assert separar_origem_destino("Olegário Maciel 1930 até Chimarron") == ("Olegário Maciel 1930", "Chimarron")
    assert separar_origem_destino("Olegario Maciel 1930 - Chimarron") == ("Olegario Maciel 1930", "Chimarron")
    assert separar_origem_destino("casa → trabalho") == ("casa", "trabalho")
    assert separar_origem_destino("casa pra escola") == ("casa", "escola")
    assert separar_origem_destino("36015-000") == ("36015-000", None)


@pytest.mark.parametrize(
    ("texto", "esperado"),
    [
        ("7:30", [time(7, 30)]),
        ("7h30 e 18h", [time(7, 30), time(18)]),
        ("às 8 horas", [time(8)]),
        ("Sem horário fixo", []),
        ("varia", []),
        ("de manhã cedo", None),
    ],
)
def test_ler_horarios(texto, esperado):
    assert ler_horarios(texto) == esperado


GEO = {
    "Olegário Maciel 1930": [LugarEncontrado(OLEGARIO, "Av. Olegário Maciel, Paineiras")],
    "Rua Halfeld 500": [LugarEncontrado(HALFELD, "Rua Halfeld, Centro")],
    "Avenida Paulista": [LugarEncontrado(Coordenada(-23.55, -46.63), "Avenida Paulista")],
}


class RoteadorFalso:
    def __init__(self, erro: bool = False) -> None:
        self.erro = erro

    def rota(self, origem, destino):  # type: ignore[no-untyped-def]
        if self.erro:
            raise RuntimeError("osrm fora")
        return RotaEncontrada((origem, Coordenada(-21.7650, -43.3510), destino), 1.8, 7)


def conversar(*mensagens, dados=None, roteador=None, consultor=None, reserva=rota_em_linha_reta):  # type: ignore[no-untyped-def]
    dados = dados or Instantaneo()
    entrada = [
        MensagemRecebida(i + 1, "42", "Ana", None, m) if isinstance(m, Coordenada) else MensagemRecebida(i + 1, "42", "Ana", m)
        for i, m in enumerate(mensagens)
    ]
    canal = CanalFalso(entrada)
    consultor = consultor or ConsultorTrajetos(PrevisaoFixa(prob=5), Relogio(AGORA), FUSO)
    b = ProcessadorBot(
        canal,
        AreaAtendida(CENTRO, 30),
        [],
        0.5,
        lambda locais: [],
        GeocodificadorFalso(GEO),
        roteador=roteador if roteador is not None else RoteadorFalso(),
        consultor=consultor,
        rota_reserva=reserva,
    )
    b.processar(dados)
    return dados, canal


def etapa(dados):  # type: ignore[no-untyped-def]
    return dados.conversas["telegram:42"].etapa


def trajetos(dados):  # type: ignore[no-untyped-def]
    return dados.inscritos["telegram:42"].trajetos


def test_cadastro_de_trajeto_tudo_de_uma_vez():
    dados, c = conversar(
        "/trajeto Olegário Maciel 1930 até Rua Halfeld 500", "✅ É aí", "✅ É aí", "🔁 Ida e volta", "7:30 e 18h", "Trabalho"
    )
    [t] = trajetos(dados)
    assert (t.rotulo, t.ida_e_volta, t.hora_ida, t.hora_volta, t.distancia_km) == ("Trabalho", True, time(7, 30), time(18), 1.8)
    assert t.origem == OLEGARIO and t.destino == HALFELD
    assert etapa(dados) == OCIOSA
    assert c.enviadas[0].mapa == OLEGARIO and "a saída" in c.textos()[0]
    assert c.enviadas[1].mapa == HALFELD and "a chegada" in c.textos()[1]
    assert "vai chover no trabalho?" in c.textos()[-1] and c.enviadas[-1].remover_teclado


def test_cadastro_passo_a_passo_com_local_salvo_e_localizacao():
    casa = Inscrito("telegram:42", "telegram", "42", "Ana", (Local("casa", "🏠 Casa", OLEGARIO, False),))
    dados = Instantaneo(inscritos={casa.id: casa})
    dados, c = conversar("/trajeto", "casa", HALFELD, "➡️ Só ida", "Sem horário fixo", "💼 Trabalho", dados=dados)
    [t] = trajetos(dados)
    assert (t.origem, t.destino, t.ida_e_volta, t.hora_ida) == (OLEGARIO, HALFELD, False, None)
    assert [b.texto for b in c.enviadas[0].botoes] == ["🏠 Casa", "📍 Enviar minha localização"]
    assert c.enviadas[1].texto == txt.PEDIR_DESTINO


def test_cadastro_etapas_intermediarias_e_correcoes():
    dados, c = conversar("/trajeto Olegário Maciel 1930")
    assert etapa(dados) == TRAJETO_CONFIRMA_ORIGEM
    dados, c = conversar("/trajeto Olegário Maciel 1930", "?")
    assert etapa(dados) == TRAJETO_CONFIRMA_ORIGEM and c.textos()[-1] == txt.CONFIRMAR_DE_NOVO
    # "não é" volta a pedir a saída; chegada no mesmo lugar da saída é recusada
    dados, c = conversar("/trajeto Olegário Maciel 1930", "❌ Não é", OLEGARIO, "Olegário Maciel 1930", "✅ É aí")
    assert etapa(dados) == TRAJETO_DESTINO and c.textos()[-1] == txt.PERTO_DEMAIS
    dados, c = conversar("/trajeto", OLEGARIO, "Rua Halfeld 500", "Avenida Paulista")
    assert etapa(dados) == TRAJETO_DESTINO and "fora da área" in c.textos()[-1]  # trocou de ideia na confirmação
    dados, c = conversar("/trajeto", "Avenida Paulista", "lugar que não existe")
    assert "fora da área" in c.textos()[1] and "não achei" in c.textos()[2]
    dados, c = conversar("/trajeto", OLEGARIO, Coordenada(-23.55, -46.63))
    assert etapa(dados) == TRAJETO_DESTINO and "fora da área" in c.textos()[-1]
    dados, c = conversar("/trajeto", OLEGARIO, HALFELD, "hein?")
    assert etapa(dados) == TRAJETO_SENTIDO and c.textos()[-1] == txt.SENTIDO_DE_NOVO
    dados, c = conversar("/trajeto", OLEGARIO, HALFELD, "só ida", "de manhã")
    assert etapa(dados) == TRAJETO_HORARIOS and c.textos()[-1] == txt.HORARIO_INVALIDO
    dados, c = conversar("/trajeto", OLEGARIO, HALFELD, "só ida", "7h", "   ")
    assert etapa(dados) == TRAJETO_NOME and c.textos()[-1] == txt.NOME_TRAJETO_INVALIDO


def test_cadastro_com_osrm_fora_usa_linha_reta_e_avisa():
    dados, c = conversar("/trajeto", OLEGARIO, HALFELD, "só ida", "7h", "Escola", roteador=RoteadorFalso(erro=True))
    assert trajetos(dados)[0].hora_ida == time(7)
    assert "linha reta" in c.textos()[-1]


def test_sem_roteador_nem_reserva_nao_cadastra():
    canal = CanalFalso([MensagemRecebida(1, "42", "Ana", "/trajeto")])
    ProcessadorBot(canal, AreaAtendida(CENTRO, 30), [], 0.5, lambda locais: []).processar(Instantaneo())
    assert canal.textos() == [txt.SEM_ROTEADOR]


def test_limite_de_trajetos():
    i = Inscrito("telegram:42", "telegram", "42", "Ana")
    for n in range(Inscrito.LIMITE_TRAJETOS):
        i = i.com_trajeto(trajeto(rotulo=f"T{n}"))
    _, c = conversar("/trajeto", dados=Instantaneo(inscritos={i.id: i}))
    assert c.textos() == [txt.LIMITE_TRAJETOS]


def com_trajetos(*rotulos):  # type: ignore[no-untyped-def]
    i = Inscrito("telegram:42", "telegram", "42", "Ana")
    for r in rotulos:
        i = i.com_trajeto(trajeto(rotulo=r))
    return Instantaneo(inscritos={i.id: i})


def test_pergunta_livre_acha_o_trajeto_pelo_nome():
    _, c = conversar("Toró, vai chover no trajeto do trabalho?", dados=com_trajetos("Academia", "Trabalho"))
    assert "🛣️ <b>Trabalho</b>" in c.textos()[0] and "sem chuva prevista" in c.textos()[0]


def test_pergunta_com_um_so_trajeto_nem_pergunta_qual():
    _, c = conversar("vai chover?", dados=com_trajetos("Escola"))
    assert "<b>Escola</b>" in c.textos()[0]


def test_pergunta_ambigua_mostra_botoes_e_aceita_numero():
    dados, c = conversar("/chuva", "🛣️ 2. Trabalho", dados=com_trajetos("Academia", "Trabalho"))
    assert [b.texto for b in c.enviadas[0].botoes] == ["🛣️ 1. Academia", "🛣️ 2. Trabalho", "Cancelar"]
    assert "<b>Trabalho</b>" in c.textos()[1] and etapa(dados) == OCIOSA
    dados, c = conversar("/chuva", "bicicleta", "cancelar", dados=com_trajetos("Academia", "Trabalho"))
    assert "Não achei esse trajeto" in c.textos()[1] and "não consultei" in c.textos()[2]
    dados, _ = conversar("/chuva", dados=com_trajetos("Academia", "Trabalho"))
    assert etapa(dados) == ESCOLHENDO_TRAJETO


def test_sem_trajetos_explica_como_cadastrar():
    _, c = conversar("vai chover hoje?")
    assert c.textos() == [txt.SEM_TRAJETOS]
    _, c = conversar("/chuva")
    assert c.textos() == [txt.SEM_TRAJETOS]


def test_consulta_sem_consultor():
    canal = CanalFalso([MensagemRecebida(1, "42", "Ana", "/chuva")])
    ProcessadorBot(canal, AreaAtendida(CENTRO, 30), [], 0.5, lambda locais: []).processar(com_trajetos("Escola"))
    assert canal.textos() == [txt.SEM_ROTEADOR]


def test_listar_e_remover_trajetos():
    dados, c = conversar("/trajetos", "/remover_trajeto", "xyz", "🗑️ 1. Academia", dados=com_trajetos("Academia", "Trabalho"))
    assert "1. <b>Academia</b>" in c.textos()[0] and "só ida" in c.textos()[0]
    assert "Não achei esse trajeto" in c.textos()[2]
    assert "Academia</b> removido" in c.textos()[3]
    assert [t.rotulo for t in trajetos(dados)] == ["Trabalho"]
    dados.cursores.clear()
    dados, c = conversar("/remover_trajeto trabalho", "/remover_trajeto", dados=dados)
    assert trajetos(dados) == () and c.textos()[1] == txt.SEM_TRAJETOS
    dados, c = conversar("/remover_trajeto", "cancelar", dados=com_trajetos("A"))
    assert c.textos()[-1] == txt.REMOCAO_CANCELADA and len(trajetos(dados)) == 1
    _, c = conversar("/remover_trajeto 5", dados=Instantaneo(inscritos={"telegram:42": Inscrito("telegram:42", "telegram", "42", "Ana")}))
    assert c.textos() == [txt.SEM_TRAJETOS]


def test_menu_e_ajuda_mencionam_trajetos():
    nomes = [c for c, _ in txt.COMANDOS]
    assert {"trajeto", "chuva", "trajetos", "remover_trajeto"} <= set(nomes)
    assert "/trajeto" in txt.AJUDA and "/chuva" in txt.AJUDA


def test_localizacao_fora_de_cadastro_de_trajeto_continua_cadastrando_local():
    dados, _ = conversar(PRACA_SAO_MATEUS)
    assert etapa(dados) == "aguardando_nome"
