"""Avisos de deslizamento para locais dentro de área de risco geológico."""

from dataclasses import replace

import pytest

from tests.conftest import AGORA, PRACA_SAO_MATEUS, acumulados, condicoes, local
from toro.aplicacao.coleta import Panorama, condicoes_no_ponto
from toro.apresentacao import mensagens as txt
from toro.dominio.areas_risco import AreaRisco, Frente, GrauRisco
from toro.dominio.limiares import Limiares
from toro.dominio.modelos import CodigoMotivo as C
from toro.dominio.modelos import ErroDominio, ModoAviso
from toro.dominio.modelos import NivelRisco as N
from toro.dominio.politica import TipoAviso
from toro.dominio.regras import avaliar

LIM = Limiares()
P = PRACA_SAO_MATEUS
LADO = 0.002
ANEL = ((P.lon - LADO, P.lat - LADO), (P.lon + LADO, P.lat - LADO), (P.lon + LADO, P.lat + LADO), (P.lon - LADO, P.lat - LADO))


def area(grau=GrauRisco.R4, frente=Frente.GEOLOGICA, id="a"):  # type: ignore[no-untyped-def]
    return AreaRisco(id, frente, grau, "Escorregamento planar", "São Mateus", "S1", ((ANEL,),))


def nivel_e_codigos(chuva, *areas):  # type: ignore[no-untyped-def]
    av = avaliar(local(), condicoes(chuva, areas=areas), LIM)
    return av.nivel, {m.codigo for m in av.motivos}


@pytest.mark.parametrize(
    ("chuva", "nivel", "codigo"),
    [
        (acumulados(mm_72h=55), N.ATENCAO, C.DESLIZAMENTO_ATENCAO),
        (acumulados(mm_72h=85), N.ALERTA, C.DESLIZAMENTO_ALERTA),
        (acumulados(mm_24h=62), N.ALERTA, C.DESLIZAMENTO_ALERTA),
        # acumulado alto sozinho (já parou de chover) fica em ALERTA
        (acumulados(mm_72h=125), N.ALERTA, C.DESLIZAMENTO_ALERTA),
        (acumulados(mm_24h=95), N.ALERTA, C.DESLIZAMENTO_ALERTA),
        # acumulado de perigo e ainda chovendo (5 mm em 1 h, 10 mm em 3 h)
        (acumulados(mm_1h=5, mm_3h=10, mm_72h=125), N.PERIGO, C.DESLIZAMENTO_PERIGO),
        (acumulados(mm_1h=5, mm_3h=10, mm_24h=95), N.PERIGO, C.DESLIZAMENTO_PERIGO),
        # encosta encharcada (alerta) e chuva forte agora: 15 mm em 1 h e 25 mm em 3 h
        (acumulados(mm_1h=15, mm_3h=25, mm_72h=85), N.PERIGO, C.DESLIZAMENTO_PERIGO),
        (acumulados(mm_1h=15, mm_3h=24, mm_72h=85), N.ALERTA, C.DESLIZAMENTO_ALERTA),
    ],
)
def test_chuva_acumulada_em_area_r4(chuva, nivel, codigo):
    n, codigos = nivel_e_codigos(chuva, area())
    assert n == nivel and codigo in codigos


def test_pouca_chuva_nao_avisa():
    assert nivel_e_codigos(acumulados(mm_72h=30), area()) == (N.NORMAL, set())


def test_fora_de_area_ou_area_de_grau_baixo_nao_gera_aviso_de_deslizamento():
    chuva = acumulados(mm_72h=125)  # também deixa o solo encharcado (regra de alagamento)
    for areas in [(), (area(GrauRisco.R2),), (area(frente=Frente.HIDROLOGICA),)]:
        _, codigos = nivel_e_codigos(chuva, *areas)
        assert not codigos & {C.DESLIZAMENTO_ATENCAO, C.DESLIZAMENTO_ALERTA, C.DESLIZAMENTO_PERIGO}


def test_sem_pluviometro_nao_avisa():
    assert nivel_e_codigos(None, area()) == (N.NORMAL, set())


def test_usa_a_area_mais_grave():
    av = avaliar(local(), condicoes(acumulados(mm_72h=90), areas=(area(GrauRisco.R3, id="r3"), area(GrauRisco.R4, id="r4"))), LIM)
    motivo = next(m for m in av.motivos if m.codigo is C.DESLIZAMENTO_ALERTA)
    assert motivo.valores["grau"] == "R4"


def test_area_de_inundacao_aparece_como_contexto_so_em_alerta():
    hid = area(GrauRisco.R3, Frente.HIDROLOGICA, "h")
    _, codigos = nivel_e_codigos(acumulados(mm_1h=16), hid)
    assert C.AREA_INUNDACAO in codigos
    _, codigos = nivel_e_codigos(acumulados(mm_72h=72), hid)  # só atenção
    assert C.AREA_INUNDACAO not in codigos


def test_mensagem_de_perigo_de_deslizamento_orienta_sair_de_casa():
    av = avaliar(local(), condicoes(acumulados(mm_1h=6, mm_3h=12, mm_72h=130), areas=(area(),)), LIM)
    texto = txt.aviso(av, TipoAviso.SUBIU)
    assert "deslizamento" in texto and "saia de casa" in texto and "199" in texto
    assert "ruas alagadas" not in texto  # perigo é só de deslizamento


def test_mensagem_de_alerta_de_deslizamento_pede_atencao_aos_sinais():
    av = avaliar(local(), condicoes(acumulados(mm_72h=85), areas=(area(),)), LIM)
    assert "rachaduras" in txt.aviso(av, TipoAviso.SUBIU)


def test_coleta_marca_as_areas_do_ponto():
    p = Panorama(AGORA, (), (), None, (), (), (area(), area(frente=Frente.HIDROLOGICA, id="h")))
    cond = condicoes_no_ponto(p, P, False, LIM)
    assert {a.id for a in cond.areas_risco} == {"a", "h"}


@pytest.mark.parametrize(
    "valores",
    [
        {"deslizamento_grau_minimo": 5},
        {"deslizamento_72h_atencao_mm": 100, "deslizamento_72h_alerta_mm": 80},
        {"deslizamento_24h_alerta_mm": 100, "deslizamento_24h_perigo_mm": 90},
    ],
)
def test_limiares_de_deslizamento_validados(valores):
    with pytest.raises(ErroDominio):
        Limiares(**valores)


# ---------------- Queda de blocos (encosta de rocha) ----------------


def local_encosta():  # type: ignore[no-untyped-def]
    return replace(local(), aviso_encosta=True)


def test_sem_aceitar_os_avisos_da_encosta_vale_so_a_regra_geral():
    av = avaliar(local(), condicoes(acumulados(mm_72h=62), areas=(area_blocos(),)), LIM)
    assert av.nivel == N.ATENCAO  # regra geral de deslizamento (50 mm), não "dormir fora"
    assert all("queda_blocos" not in m.valores for m in av.motivos)


def area_blocos(grau=GrauRisco.R3, id="b"):  # type: ignore[no-untyped-def]
    return AreaRisco(id, Frente.GEOLOGICA, grau, "Queda de blocos", "Paineiras", "C_21_L2_S8", ((ANEL,),))


@pytest.mark.parametrize(
    ("chuva", "nivel"),
    [
        (acumulados(mm_72h=25), N.NORMAL),
        (acumulados(mm_72h=32), N.ATENCAO),
        (acumulados(mm_1h=11), N.ATENCAO),
        (acumulados(mm_72h=59), N.ATENCAO),
        (acumulados(mm_72h=62), N.ALERTA),
        (acumulados(mm_24h=41), N.ALERTA),
        (acumulados(mm_1h=21), N.ALERTA),
        (acumulados(mm_72h=125), N.PERIGO),
    ],
)
def test_queda_de_blocos_usa_limites_baixos(chuva, nivel):
    av = avaliar(local_encosta(), condicoes(chuva, areas=(area_blocos(),)), LIM)
    desl = [m for m in av.motivos if m.codigo in {C.DESLIZAMENTO_ATENCAO, C.DESLIZAMENTO_ALERTA, C.DESLIZAMENTO_PERIGO}]
    if nivel is N.NORMAL:
        assert not desl
    else:
        assert desl[0].nivel == nivel and desl[0].valores["queda_blocos"] == "sim"


def test_queda_de_blocos_r2_nao_avisa():
    av = avaliar(local_encosta(), condicoes(acumulados(mm_72h=65), areas=(area_blocos(GrauRisco.R2),)), LIM)
    assert av.nivel == N.NORMAL


def test_margem_vale_so_para_queda_de_blocos():
    from toro.dominio.areas_risco import areas_no_ponto
    from toro.dominio.modelos import Coordenada

    # ~80 m e ~200 m a leste da borda da área
    perto = Coordenada(P.lat, P.lon + LADO + 0.00078)
    longe = Coordenada(P.lat, P.lon + LADO + 0.0019)
    areas = (area_blocos(), area(id="solo"))
    assert {a.id for a in areas_no_ponto(perto, areas, margem_blocos_km=0.1)} == {"b"}
    assert areas_no_ponto(longe, areas, margem_blocos_km=0.1) == ()
    assert areas_no_ponto(perto, areas) == ()


@pytest.mark.parametrize(
    ("chuva", "trechos"),
    [
        (acumulados(mm_72h=32), ("atenção à encosta", "mochila", "/queda")),
        (acumulados(mm_72h=62), ("DORMIR FORA", "24 horas", "199")),
        (acumulados(mm_72h=125), ("SAIR ATÉ A VISTORIA", "vistoria da Defesa Civil", "199")),
    ],
)
def test_mensagens_de_queda_de_blocos(chuva, trechos):
    av = avaliar(local_encosta(), condicoes(chuva, areas=(area_blocos(),)), LIM)
    for modo in ModoAviso:
        texto = txt.aviso(av, TipoAviso.SUBIU, modo)
        if modo is ModoAviso.SIMPLES:
            assert all(t in texto for t in trechos), texto
        assert "ruas alagadas" not in texto


@pytest.mark.parametrize(
    "valores",
    [
        {"queda_blocos_72h_atencao_mm": 70},
        {"queda_blocos_72h_vistoria_mm": 50},
        {"queda_blocos_1h_atencao_mm": 25},
    ],
)
def test_limiares_de_queda_de_blocos_validados(valores):
    with pytest.raises(ErroDominio):
        Limiares(**valores)


@pytest.mark.parametrize(
    ("data", "mm_1h", "mm_3h", "mm_72h_antes"),
    [
        # Temporais de 2025-2026 com chão já molhado (A518): na encosta R4, viram PERIGO
        ("2025-01-05", 28.0, 38.2, 70.0),
        ("2026-02-09", 35.8, 36.8, 130.6),
        ("2026-02-22", 37.4, 84.6, 64.0),
        ("2026-02-23", 31.6, 62.6, 129.4),
        ("2026-02-25", 65.8, 107.0, 203.6),
    ],
)
def test_backtest_temporais_com_chao_molhado_dao_perigo_na_encosta(data, mm_1h, mm_3h, mm_72h_antes):
    chuva = acumulados(mm_1h=mm_1h, mm_3h=mm_3h, mm_72h=mm_72h_antes + mm_3h)
    assert nivel_e_codigos(chuva, area())[0] is N.PERIGO, data


def test_temporal_em_encosta_seca_e_alerta_de_deslizamento():
    # 17/12/2022: 40 mm em 1 h com 3 dias secos; o PERIGO do aviso é o de alagar
    av = avaliar(local(), condicoes(acumulados(mm_1h=39.6, mm_3h=44.2, mm_72h=47.6), areas=(area(),)), LIM)
    deslizamento = next(m for m in av.motivos if m.codigo is C.DESLIZAMENTO_ALERTA)
    assert deslizamento.valores["temporal"] == "sim"
    assert "chuva forte (40 mm em 1 h, 44 mm em 3 h)" in txt.texto_motivo(deslizamento)


def test_perigo_de_alagar_e_de_deslizamento_juntos_cita_a_encosta_sem_repetir_telefones():
    av = avaliar(local(), condicoes(acumulados(mm_1h=18, mm_3h=30, mm_72h=90), areas=(area(),)), LIM)
    texto = txt.aviso(av, TipoAviso.SUBIU)
    assert "rua alagada" in texto and "risco de deslizamento" in texto
    assert texto.count("199") == 1
