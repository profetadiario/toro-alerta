"""Os dois jeitos de contar um aviso: simples (padrão) e detalhado."""

import json
from datetime import timedelta

from tests.conftest import AGORA, acumulados, condicoes, local
from toro.adaptadores.repositorio import desserializar, serializar
from toro.apresentacao import mensagens as txt
from toro.dominio.agregacao import acumular, combinar_pior
from toro.dominio.areas_risco import AreaRisco, Frente, GrauRisco
from toro.dominio.modelos import (
    AmostraRadar,
    Avaliacao,
    CondicoesLocais,
    Inscrito,
    ModoAviso,
    PrevisaoRadar,
)
from toro.dominio.modelos import NivelRisco as N
from toro.dominio.politica import TipoAviso
from toro.dominio.regras import avaliar
from toro.portas import Instantaneo

SIMPLES, DETALHADO = ModoAviso.SIMPLES, ModoAviso.DETALHADO


def com_previsao(cond: CondicoesLocais, prev: PrevisaoRadar | None) -> CondicoesLocais:
    return CondicoesLocais(
        cond.chuva, cond.estacoes_usadas, cond.radar_local, cond.radar_aproximacao, cond.rio, cond.pontos_proximos, cond.areas_risco, prev
    )


def exemplo_do_enrique(lim, perto_do_rio=False, prev=None):  # type: ignore[no-untyped-def]
    """Situação da conversa: 3,9 mm/1h, 8,3 mm/3h, 44 mm/3 dias, chuva moderada a até 5 km."""
    chuva = acumulados(mm_1h=3.9, mm_3h=8.3, mm_24h=31, mm_72h=44, mm_7d=102)
    chuva = type(chuva)(chuva.mm_1h, chuva.mm_3h, chuva.mm_24h, chuva.mm_72h, chuva.mm_7d, chuva.ultimo_dado, mm_12h=20)
    cond = condicoes(chuva, radar_local=AmostraRadar(38, None), radar_aprox=AmostraRadar(38, None))
    prev = prev if prev is not None else PrevisaoRadar(4.2, True, min_ate_parar=40, movimento_conhecido=True)
    return avaliar(local(perto_do_rio), com_previsao(cond, prev), lim)


def test_detalhado_tem_agora_ultima_hora_fim_margem_e_historico(lim):
    t = txt.aviso(exemplo_do_enrique(lim), TipoAviso.SUBIU, DETALHADO)
    assert t.splitlines()[0] == "🟡 <b>Casa: ATENÇÃO</b>"
    assert "🌧️ Agora: chuva moderada (~4,2 mm/h pelo radar)" in t
    assert "⏱️ Última hora: 3,9 mm" in t
    assert "⏳ Deve parar em ~40 min (estimativa pelo radar)" in t
    assert "🌊 Costuma alagar com mais de 23 mm em 1 h e 30 mm em 3 h (as duas marcas)" in t
    # as duas marcas precisam passar: vale a mais distante (3,9 de 23 mm em 1 h)
    assert "Nível de risco: ▓░░░░░░░ 17% do limite" in t
    assert "📊 Já choveu: 3h 8,3 mm · 12h 20 mm · 1 dia 31 mm · 3 dias 44 mm" in t
    assert "7 dias" not in t  # só para lugar perto do rio
    assert "⚠️ chuva moderada a até 5 km" in t


def test_detalhado_perto_do_rio_mostra_7_dias(lim):
    t = txt.aviso(exemplo_do_enrique(lim, perto_do_rio=True), TipoAviso.SUBIU, DETALHADO)
    assert "3 dias 44 mm · 7 dias 102 mm" in t


def test_simples_e_curto_e_sem_numeros(lim):
    t = txt.aviso(exemplo_do_enrique(lim), TipoAviso.SUBIU, SIMPLES)
    assert t == (
        "🟡 <b>Casa: chovendo, fique de olho</b>\n"
        "Chuva moderada agora, deve passar em ~40 min. Por enquanto não deve alagar.\n"
        "Se piorar, eu aviso."
    )
    assert txt.aviso(exemplo_do_enrique(lim), TipoAviso.SUBIU) == t  # simples é o padrão


def test_simples_chuva_chegando(lim):
    av = exemplo_do_enrique(lim, prev=PrevisaoRadar(0, False, min_ate_chegar=20, movimento_conhecido=True))
    t = txt.aviso(av, TipoAviso.SUBIU)
    assert t.startswith("🟡 <b>Casa: chuva chegando</b>\nChuva chegando, em ~20 min.")
    assert "🌧️ Agora: sem chuva aqui; deve chegar em ~20 min" in txt.aviso(av, TipoAviso.SUBIU, DETALHADO)


def test_simples_chuva_moderada_vindo_de_perto(lim):
    prev = PrevisaoRadar(0, False, min_ate_chegar=10, movimento_conhecido=True, min_ate_moderada=15, vindo_de="noroeste", crescendo=True)
    av = avaliar(local(), com_previsao(condicoes(radar_aprox=AmostraRadar(40, None)), prev), lim)
    t = txt.aviso(av, TipoAviso.SUBIU)
    assert t.startswith("🟡 <b>Casa: chuva chegando</b>\nChuva moderada chegando do noroeste em ~15 min, ganhando força.")
    assert "⚠️ chuva moderada chegando do noroeste em ~15 min, ganhando força" in txt.aviso(av, TipoAviso.SUBIU, DETALHADO)


def test_radar_forte_com_chao_seco_nao_diz_que_vai_alagar(lim):
    cond = condicoes(acumulados(mm_1h=1.6, mm_3h=1.6, mm_72h=40), radar_local=AmostraRadar(45, 3.2))
    av = avaliar(local(), com_previsao(cond, PrevisaoRadar(23.7, True, movimento_conhecido=True)), lim)
    t = txt.aviso(av, TipoAviso.SUBIU, DETALHADO)
    assert t.splitlines()[0] == "🟡 <b>Casa: ATENÇÃO</b>"
    assert "costuma alagar" not in t
    assert "nuvem de chuva forte a 3,2 km, mas o pluviômetro mais perto marcou só 1,6 mm" in t


def test_simples_sem_estimativa_nao_inventa_horario(lim):
    av = exemplo_do_enrique(lim, prev=PrevisaoRadar(4.2, True))
    assert "Chuva moderada agora. Por enquanto" in txt.aviso(av, TipoAviso.SUBIU)
    assert "⏳" not in txt.aviso(av, TipoAviso.SUBIU, DETALHADO)


def test_simples_chuva_que_nao_para(lim):
    av = exemplo_do_enrique(lim, prev=PrevisaoRadar(30, True, movimento_conhecido=True))
    assert "Chuva forte agora, sem sinal de parar na próxima hora." in txt.aviso(av, TipoAviso.SUBIU)
    assert "⏳ Sem sinal de parar na próxima hora" in txt.aviso(av, TipoAviso.SUBIU, DETALHADO)


def test_simples_alerta_e_perigo(lim):
    alerta = avaliar(local(), condicoes(acumulados(mm_1h=16)), lim)
    t = txt.aviso(alerta, TipoAviso.SUBIU)
    assert t.startswith("🟠 <b>Casa: chuva forte, pode alagar</b>")
    assert "Evite ruas que costumam encher." in t

    perigo = avaliar(local(), condicoes(acumulados(mm_1h=30)), lim)
    t = txt.aviso(perigo, TipoAviso.SUBIU)
    assert t.startswith("🔴 <b>Casa: RISCO DE ALAGAMENTO AGORA</b>")
    assert "Não atravesse rua alagada" in t and "Bombeiros 193" in t
    assert "🌊 A chuva já chegou no nível que costuma alagar" in txt.aviso(perigo, TipoAviso.SUBIU, DETALHADO)


def test_simples_solo_encharcado(lim):
    t = txt.aviso(avaliar(local(), condicoes(acumulados(mm_72h=80)), lim), TipoAviso.SUBIU)
    assert t.startswith("🟡 <b>Casa: chão encharcado</b>")
    assert "Por enquanto não deve alagar, mas o chão já está encharcado." in t


def test_simples_deslizamento(lim):
    p = local().posicao
    anel = ((p.lon - 0.01, p.lat - 0.01), (p.lon + 0.01, p.lat - 0.01), (p.lon + 0.01, p.lat + 0.01), (p.lon - 0.01, p.lat - 0.01))
    area = AreaRisco("a", Frente.GEOLOGICA, GrauRisco.R4, "Escorregamento planar", "São Mateus", "S1", ((anel,),))
    av = avaliar(local(), condicoes(acumulados(mm_1h=6, mm_3h=12, mm_72h=130), areas=(area,)), lim)
    t = txt.aviso(av, TipoAviso.SUBIU)
    assert t.startswith("⛰️ <b>Casa: risco de deslizamento</b>")
    assert "saia de casa" in t and "Defesa Civil 199" in t


def test_normalizou_e_continua():
    av = Avaliacao(local(), N.ALERTA, (), condicoes())
    assert txt.aviso(av, TipoAviso.NORMALIZOU).startswith("✅ <b>Casa: a chuva passou</b>")
    assert txt.aviso(av, TipoAviso.CONTINUA).startswith("🟠 <b>Casa (continua):")


def test_intensidade():
    assert [txt.intensidade(v) for v in (1, 5, 20, 60)] == ["fraca", "moderada", "forte", "muito forte"]


def test_janela_de_12h_e_somada_e_combinada():
    serie = [(AGORA - timedelta(hours=h), 1.0) for h in range(30)]
    a = acumular(serie)
    assert a is not None and a.mm_12h == 12 and a.mm_24h == 24
    sem = acumulados(mm_1h=1)
    assert combinar_pior([a, sem]).mm_12h == 12  # type: ignore[union-attr]
    assert combinar_pior([sem]).mm_12h is None  # type: ignore[union-attr]


def test_modo_e_salvo_e_estado_antigo_entra_no_simples():
    insc = Inscrito("telegram:1", "telegram", "1", "Ana").com_modo(DETALHADO)
    volta = desserializar(serializar(Instantaneo(inscritos={insc.id: insc})))
    assert volta.inscritos[insc.id].modo is DETALHADO
    antigo = {"versao": 1, "inscritos": [{"id": "telegram:1", "canal": "telegram", "destino": "1", "nome": "Ana"}]}
    assert desserializar(json.dumps(antigo).encode()).inscritos["telegram:1"].modo is SIMPLES


def test_pontos_que_costumam_alagar_nao_soam_como_alagou_agora(lim):
    from toro.dominio.modelos import PontoAlagamento

    p = (PontoAlagamento("m", "Mergulhão", "Centro", local().posicao, (), limite_1h_mm=31),)
    av = avaliar(local(), condicoes(acumulados(mm_1h=26), pontos=p), lim)
    t = txt.aviso(av, TipoAviso.SUBIU, SIMPLES)
    assert "Perto de Casa, quando chove mais de 31 mm em 1 hora, costuma alagar em: Mergulhão." in t
    assert "já alagou" not in t.lower()
