"""Fornecedor de dados fora do ar: último dado bom, saúde das fontes, sem "normalizou" falso."""

from dataclasses import replace
from datetime import timedelta

from tests.conftest import AGORA
from toro.aplicacao import fontes
from toro.aplicacao.coleta import Panorama
from toro.aplicacao.vigia import montar_relato
from toro.apresentacao import mensagens as txt
from toro.dominio.modelos import Acumulados, Coordenada, Estacao, EstacaoNivelRio, LeituraPluviometro

CENTRO = Coordenada(-21.7612, -43.3496)
EST = Estacao(3577, "Centro", CENTRO)
RIO = EstacaoNivelRio(1, "Rio Paraibuna", Coordenada(-21.7444, -43.3632), 2.0, 1.66, 2.22, 2.77)


def panorama(leituras=(), rios=(), radar=None):  # type: ignore[no-untyped-def]
    return Panorama(AGORA, tuple(leituras), tuple(rios), radar, (), ())


def status(idade_min=20, rio_idade_min=20):  # type: ignore[no-untyped-def]
    return {
        "pluviometros": [
            {
                "id": 3577,
                "nome": "Centro",
                "lat": CENTRO.lat,
                "lon": CENTRO.lon,
                "ultimo_dado": (AGORA - timedelta(minutes=idade_min)).isoformat(),
                "mm_1h": 12.0,
                "mm_3h": 20.0,
                "mm_24h": 30.0,
                "mm_72h": 40.0,
                "mm_7d": 50.0,
            }
        ],
        "rio_medido_em": (AGORA - timedelta(minutes=rio_idade_min)).isoformat(),
        "rios": [{"id": 1, "nome": "Rio Paraibuna", "lat": -21.7444, "lon": -43.3632, "nivel_m": 2.0}],
    }


def test_estacao_que_falhou_usa_o_ultimo_dado_bom():
    p, usados = fontes.reaproveitar(panorama([LeituraPluviometro(EST, None)], [RIO]), status())
    assert p.leituras[0].acumulados is not None and p.leituras[0].acumulados.mm_1h == 12.0
    assert usados == ("pluviômetro 3577",)


def test_sem_lista_de_estacoes_refaz_do_status_e_rio_tambem():
    p, usados = fontes.reaproveitar(panorama(), status())
    assert [lt.estacao.id for lt in p.leituras] == [3577]
    assert p.rios and p.rios[0].nivel_m == 2.0
    assert "rio" in usados


def test_rio_velho_demais_nao_e_reaproveitado():
    p, _ = fontes.reaproveitar(panorama(), status(rio_idade_min=200))
    assert p.rios == ()


def test_dado_vivo_nao_e_trocado_e_sem_status_nada_muda():
    ac = Acumulados(1, 1, 1, 1, 1, AGORA)
    cru = panorama([LeituraPluviometro(EST, ac)], [RIO])
    assert fontes.reaproveitar(cru, status()) == (cru, ())
    assert fontes.reaproveitar(cru, None) == (cru, ())


def test_status_estragado_nao_derruba():
    ruim = {"pluviometros": [{"id": 3577, "ultimo_dado": "ontem", "mm_1h": "x"}], "rio_medido_em": "?", "rios": [{}]}
    p, usados = fontes.reaproveitar(panorama([LeituraPluviometro(EST, None)]), ruim)
    assert p.leituras[0].acumulados is None and usados == ()


def test_saude_avisa_admin_so_depois_de_30_min_e_quando_volta():
    fora = {fontes.PLUVIOMETROS}
    s1, m1 = fontes.atualizar_saude(AGORA, fora, None)
    assert m1 == [] and s1["pluviometros"]["fora_desde"] == AGORA.isoformat()
    s2, m2 = fontes.atualizar_saude(AGORA + timedelta(minutes=35), fora, {"fontes": s1})
    assert [(m.fonte, m.caiu) for m in m2] == [("pluviometros", True)]
    s3, m3 = fontes.atualizar_saude(AGORA + timedelta(minutes=40), fora, {"fontes": s2})
    assert m3 == []  # não repete
    s4, m4 = fontes.atualizar_saude(AGORA + timedelta(minutes=45), set(), {"fontes": s3})
    assert [(m.fonte, m.caiu) for m in m4] == [("pluviometros", False)] and s4["pluviometros"]["fora_desde"] is None
    _, m5 = fontes.atualizar_saude(AGORA, set(), {"fontes": s1})  # caiu e voltou rápido: sem mensagem
    assert m5 == []


def test_segurar_queda_so_por_um_tempo_e_rio_so_perto_dele():
    agora = AGORA
    assert fontes.segurar_queda({"radar": agora - timedelta(hours=1)}, agora, perto_do_rio=False)
    assert not fontes.segurar_queda({"radar": agora - timedelta(hours=4)}, agora, perto_do_rio=False)
    assert not fontes.segurar_queda({"rio": agora}, agora, perto_do_rio=False)
    assert fontes.segurar_queda({"rio": agora}, agora, perto_do_rio=True)


def test_fontes_fora_agora():
    ac = Acumulados(0, 0, 0, 0, 0, AGORA)
    assert fontes.fontes_fora_agora(panorama()) == {"pluviometros", "rio", "radar"}
    assert fontes.fontes_fora_agora(panorama([LeituraPluviometro(EST, ac)], [RIO])) == {"radar"}


def test_nota_para_o_usuario():
    assert txt.nota_fontes(set()) == ""
    assert "pluviômetros do Cemaden está fora do ar" in txt.nota_fontes({"pluviometros"}, True)
    assert "último dado" in txt.nota_fontes({"pluviometros"}, True)
    assert "e o radar de chuva estão" in txt.nota_fontes({"pluviometros", "radar"})
    assert "Fonte fora do ar" in txt.admin_fonte("radar de chuva", True, "16/12 09:15")
    assert "de volta" in txt.admin_fonte("radar de chuva", False, "16/12 09:15")


def test_vigia_nao_relaxa_com_fonte_caida(lim):
    ac = Acumulados(0, 0, 0, 0, 0, AGORA)
    p = panorama([LeituraPluviometro(EST, ac)])
    assert montar_relato(p, 0, CENTRO, 10, lim)["sinal"] == "seco"
    assert montar_relato(p, 0, CENTRO, 10, lim, frozenset({"pluviometros"}))["sinal"] == "chuva"
    assert montar_relato(replace(p, leituras=()), 0, CENTRO, 10, lim)["sinal"] == "chuva"


def test_saude_guarda_ultima_resposta_boa_de_cada_fonte():
    s1, _ = fontes.atualizar_saude(AGORA, set(), None)
    assert all(s1[f]["ultimo_ok"] == AGORA.isoformat() for f in fontes.NOMES)
    depois = AGORA + timedelta(minutes=10)
    s2, _ = fontes.atualizar_saude(depois, {fontes.RADAR}, {"fontes": s1})
    assert s2["radar"]["ultimo_ok"] == AGORA.isoformat()  # fora: mantém a última boa
    assert s2["pluviometros"]["ultimo_ok"] == depois.isoformat()
    s3, _ = fontes.atualizar_saude(AGORA, {fontes.RADAR}, None)
    assert s3["radar"]["ultimo_ok"] is None  # nunca respondeu


def test_rio_com_leitura_identica_por_horas_parece_travado():
    s, _ = fontes.atualizar_saude(AGORA, set(), None, (RIO,))
    assert s["rio"]["igual_desde"] == AGORA.isoformat() and fontes.rio_parado_ha(s, AGORA) is None
    t = AGORA
    for _ in range(8):  # mesma leitura de hora em hora
        t += timedelta(hours=1)
        s, _ = fontes.atualizar_saude(t, set(), {"fontes": s}, (RIO,))
    assert s["rio"]["igual_desde"] == AGORA.isoformat()
    assert fontes.rio_parado_ha(s, t) == timedelta(hours=8)
    # rio fora do ar: não conta como leitura nova nem zera
    s_fora, _ = fontes.atualizar_saude(t, {fontes.RIO}, {"fontes": s}, ())
    assert s_fora["rio"]["igual_desde"] == AGORA.isoformat()
    # mudou 1 cm: volta a contar
    s, _ = fontes.atualizar_saude(t, set(), {"fontes": s}, (replace(RIO, nivel_m=2.01),))
    assert s["rio"]["igual_desde"] == t.isoformat() and fontes.rio_parado_ha(s, t) is None
    # status velho sem os campos novos não derruba
    s, _ = fontes.atualizar_saude(t, set(), {"fontes": {"rio": "lixo", "radar": {"ultimo_ok": "x"}}}, (RIO,))
    assert s["radar"]["ultimo_ok"] == t.isoformat()


# ---------------- tendência do rio ----------------


def hist(*pares):  # type: ignore[no-untyped-def]
    """(minutos atrás, nível) -> rio_historico do status.json."""
    return {"rio_historico": {"1": [[(AGORA - timedelta(minutes=m)).isoformat(), n] for m, n in pares]}}


def test_tendencia_usa_a_leitura_mais_perto_de_1h_atras():
    p, h = fontes.tendencia_rio(panorama(rios=[replace(RIO, nivel_m=2.6)]), hist((120, 2.0), (65, 2.26), (10, 2.55)), leitura_nova=True)
    assert round(p.rios[0].subida_m_h, 2) == round((2.6 - 2.26) / (65 / 60), 2)
    assert [n for _, n in h["1"]] == [2.0, 2.26, 2.55, 2.6]  # guarda a leitura nova


def test_tendencia_sem_historico_suficiente_fica_desconhecida():
    p, _ = fontes.tendencia_rio(panorama(rios=[RIO]), hist((10, 1.9)), leitura_nova=True)  # só 10 min atrás
    assert p.rios[0].subida_m_h is None
    p, _ = fontes.tendencia_rio(panorama(rios=[RIO]), None, leitura_nova=True)
    assert p.rios[0].subida_m_h is None


def test_historico_descarta_leituras_com_mais_de_3h_e_lixo():
    bruto = hist((200, 1.0), (60, 2.0))
    bruto["rio_historico"]["1"].append(["não é data", 3.0])
    bruto["rio_historico"]["1"].append([AGORA.isoformat()])
    p, h = fontes.tendencia_rio(panorama(rios=[RIO]), bruto, leitura_nova=True)
    assert p.rios[0].subida_m_h == 0.0
    assert [n for _, n in h["1"]] == [2.0, 2.0]


def test_leitura_reaproveitada_nao_entra_no_historico_nem_ganha_tendencia():
    p, h = fontes.tendencia_rio(panorama(rios=[RIO]), hist((60, 1.5)), leitura_nova=False)
    assert p.rios[0].subida_m_h is None
    assert [n for _, n in h["1"]] == [1.5]


def test_texto_do_rio_diz_se_esta_subindo():
    from toro.dominio.modelos import CodigoMotivo as C
    from toro.dominio.modelos import Motivo
    from toro.dominio.modelos import NivelRisco as N

    def texto(subida):  # type: ignore[no-untyped-def]
        v = {"nivel_m": 2.3, "cota_m": 2.22} | ({"subida_m_h": subida} if subida is not None else {})
        return txt.texto_motivo(Motivo(C.RIO_ALERTA, N.ALERTA, v))

    assert texto(0.34) == "Paraibuna em 2,30 m, acima da cota de alerta (2,22 m), subindo 34 cm por hora"
    assert texto(-0.06).endswith(", descendo 6 cm por hora")
    assert texto(0.01).endswith(", parado")
    assert texto(None).endswith("(2,22 m)")
