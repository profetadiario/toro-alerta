from dataclasses import replace

import pytest

from tests.conftest import BEIRA_RIO, acumulados, condicoes, local, rio
from toro.dominio.modelos import AmostraRadar, PontoAlagamento, PrevisaoRadar
from toro.dominio.modelos import CodigoMotivo as C
from toro.dominio.modelos import NivelRisco as N
from toro.dominio.regras import avaliar


def codigos(av):  # type: ignore[no-untyped-def]
    return [m.codigo for m in av.motivos]


def test_sem_dado_nenhum_e_normal(lim):
    av = avaliar(local(), condicoes(), lim)
    assert av.nivel is N.NORMAL
    assert av.motivos == ()


@pytest.mark.parametrize(
    ("chuva", "esperado", "codigo"),
    [
        (acumulados(mm_1h=25), N.PERIGO, C.CHUVA_1H_PERIGO),
        (acumulados(mm_1h=10, mm_3h=35), N.PERIGO, C.CHUVA_3H_PERIGO),
        (acumulados(mm_1h=15, mm_72h=70), N.PERIGO, C.CHUVA_1H_SOLO_ENCHARCADO),
        (acumulados(mm_1h=15), N.ALERTA, C.CHUVA_1H_ALERTA),
        (acumulados(mm_72h=70), N.ATENCAO, C.SOLO_ENCHARCADO),
        (acumulados(mm_1h=14.9, mm_3h=34.9, mm_72h=69.9), N.NORMAL, None),
    ],
)
def test_limiares_de_chuva(lim, chuva, esperado, codigo):
    av = avaliar(local(), condicoes(chuva), lim)
    assert av.nivel is esperado
    if codigo:
        assert codigo in codigos(av)


@pytest.mark.parametrize(
    ("data", "mm_1h", "mm_3h", "mm_72h_antes"),
    [
        # Os temporais com alagamento noticiado (pico na estação A518 do INMET).
        ("2022-12-17", 39.6, 44.2, 3.4),
        ("2025-01-05", 28.0, 38.2, 70.0),
        ("2025-12-15", 55.2, 56.8, 22.2),
        ("2026-01-13", 23.4, 35.0, 18.4),
        ("2026-02-03", 45.4, 50.6, 24.2),
        ("2026-02-09", 35.8, 36.8, 130.6),
        ("2026-02-22", 37.4, 84.6, 64.0),
        ("2026-02-23", 31.6, 62.6, 129.4),
        ("2026-02-25", 65.8, 107.0, 203.6),
        # Novembro/2026: números da imprensa (pluviômetro do bairro ou Defesa
        # Civil), não da A518. Sem dado de 3 h, usa o de 1 h; sem dado dos dias
        # anteriores, 0 (pior caso). 22/11 fica de fora: só há 57,9 mm em 6 h.
        ("2026-11-05", 76.0, 76.0, 0.0),
        ("2026-11-16", 27.8, 37.1, 0.0),
        ("2026-11-20", 31.0, 31.0, 0.0),
        ("2026-11-23", 58.0, 58.0, 0.0),
        ("2026-11-29", 70.0, 117.0, 0.0),
        # Dezembro/2026: pluviômetro Santa Efigênia, registrado pelo próprio bot
        # (tests/unit/test_temporal_2026_12_19.py); Santa Luzia alagou.
        ("2026-12-19", 41.0, 43.0, 19.6),
    ],
)
def test_backtest_todos_os_alagamentos_historicos_dariam_perigo(lim, data, mm_1h, mm_3h, mm_72h_antes):
    chuva = acumulados(mm_1h=mm_1h, mm_3h=mm_3h, mm_72h=mm_72h_antes + mm_3h)
    assert avaliar(local(), condicoes(chuva), lim).nivel is N.PERIGO, data


@pytest.mark.parametrize(
    ("mm_7d", "esperado", "codigo"),
    [(190, N.PERIGO, C.RIO_7D_PERIGO), (150, N.ALERTA, C.RIO_7D_ALERTA), (100, N.ATENCAO, C.RIO_7D_ATENCAO)],
)
def test_chuva_da_semana_so_pesa_perto_do_rio(lim, mm_7d, esperado, codigo):
    chuva = acumulados(mm_7d=mm_7d)
    perto = avaliar(local(perto_do_rio=True), condicoes(chuva), lim)
    longe = avaliar(local(perto_do_rio=False), condicoes(chuva), lim)
    assert perto.nivel is esperado and codigo in codigos(perto)
    assert codigo not in codigos(longe)


def test_radar_forte_so_vira_perigo_com_pluviometro_confirmando(lim):
    av = avaliar(local(), condicoes(acumulados(mm_1h=26), radar_local=AmostraRadar(48, 0.5)), lim)
    assert av.nivel is N.PERIGO and C.RADAR_FORTE_NO_LOCAL in codigos(av)
    # 16 mm/h com radar forte: chuva forte, mas ainda laranja
    av = avaliar(local(), condicoes(acumulados(mm_1h=16), radar_local=AmostraRadar(48, 0.5)), lim)
    assert av.nivel is N.ALERTA


def test_radar_forte_sem_pluviometro_e_alerta(lim):
    av = avaliar(local(), condicoes(None, radar_local=AmostraRadar(48, 0.5)), lim)
    assert av.nivel is N.ALERTA and C.RADAR_FORTE_NO_LOCAL in codigos(av)


def test_radar_forte_com_chao_seco_e_so_atencao(lim):
    # 08/12/2026: célula nascendo sobre JF com 45 dBZ e pluviômetros a ~1 mm/h deu PERIGO para todos
    av = avaliar(local(), condicoes(acumulados(mm_1h=1.6, mm_72h=40), radar_local=AmostraRadar(45, 3.2)), lim)
    assert av.nivel is N.ATENCAO
    assert C.RADAR_FORTE_SEM_CHUVA_NO_CHAO in codigos(av)


def test_radar_forte_com_chuva_comecando_e_alerta(lim):
    av = avaliar(local(), condicoes(acumulados(mm_1h=4), radar_local=AmostraRadar(48, 0.5)), lim)
    assert av.nivel is N.ALERTA


def test_nucleo_forte_se_aproximando_e_alerta(lim):
    av = avaliar(local(), condicoes(radar_local=AmostraRadar(20, None), radar_aprox=AmostraRadar(50, 12.0)), lim)
    assert av.nivel is N.ALERTA
    assert av.motivos[0].valores["km"] == 12.0


def test_nucleo_forte_indo_embora_nao_e_alerta(lim):
    prev = PrevisaoRadar(0, False, movimento_conhecido=True)
    cond = replace(condicoes(radar_local=AmostraRadar(None, None), radar_aprox=AmostraRadar(50, 7.0)), previsao=prev)
    assert avaliar(local(), cond, lim).nivel is N.NORMAL
    # sem saber o movimento, continua alerta
    assert avaliar(local(), replace(cond, previsao=PrevisaoRadar(0, False)), lim).nivel is N.ALERTA


def test_chuva_moderada_a_ate_5_km_e_atencao(lim):
    av = avaliar(local(), condicoes(radar_local=AmostraRadar(38, None), radar_aprox=AmostraRadar(38, None)), lim)
    assert av.nivel is N.ATENCAO and C.RADAR_MODERADO_PROXIMO in codigos(av)
    assert av.motivos[0].valores["raio_km"] == 5


def test_chuva_moderada_longe_e_parada_nao_avisa(lim):
    # moderada a até 10 km, mas fora dos 5 km e sem vir na direção do ponto
    av = avaliar(local(), condicoes(radar_local=AmostraRadar(30, None), radar_aprox=AmostraRadar(40, None)), lim)
    assert av.nivel is N.NORMAL


def test_garoa_a_5_km_nao_avisa(lim):
    av = avaliar(local(), condicoes(radar_local=AmostraRadar(25, None), radar_aprox=AmostraRadar(25, None)), lim)
    assert av.nivel is N.NORMAL


def test_chuva_moderada_vindo_na_direcao_e_atencao(lim):
    prev = PrevisaoRadar(0, False, min_ate_chegar=10, movimento_conhecido=True, min_ate_moderada=15, vindo_de="noroeste", crescendo=True)
    cond = replace(condicoes(radar_local=AmostraRadar(None, None), radar_aprox=AmostraRadar(40, None)), previsao=prev)
    av = avaliar(local(), cond, lim)
    assert av.nivel is N.ATENCAO
    assert av.motivos[0].codigo is C.RADAR_MODERADO_CHEGANDO
    assert av.motivos[0].valores == {"min": 15, "vindo_de": "noroeste", "crescendo": "sim"}


@pytest.mark.parametrize(
    ("nivel", "subida", "esperado", "codigo"),
    [
        (2.80, None, N.PERIGO, C.RIO_TRANSBORDAMENTO),
        (2.80, -0.05, N.PERIGO, C.RIO_TRANSBORDAMENTO),
        # acima da cota de alerta: só é ALERTA subindo rápido
        (2.30, 0.34, N.ALERTA, C.RIO_ALERTA),
        (2.30, 0.10, N.ALERTA, C.RIO_ALERTA),
        (2.30, 0.05, N.ATENCAO, C.RIO_ALERTA),
        (2.30, -0.06, N.ATENCAO, C.RIO_ALERTA),
        # perto de transbordar (metade de cima entre 2,22 e 2,77) segue ALERTA mesmo parado
        (2.74, 0.05, N.ALERTA, C.RIO_ALERTA),
        (2.60, -0.07, N.ALERTA, C.RIO_ALERTA),
        (2.49, 0.0, N.ATENCAO, C.RIO_ALERTA),
        (2.22, None, N.ATENCAO, C.RIO_ALERTA),
        # acima da cota de atenção: só conta subindo rápido
        (1.90, 0.20, N.ATENCAO, C.RIO_ATENCAO),
    ],
)
def test_cotas_do_rio_com_tendencia(lim, nivel, subida, esperado, codigo):
    av = avaliar(local(perto_do_rio=True), condicoes(rio=replace(rio(nivel), subida_m_h=subida)), lim)
    assert av.nivel is esperado and codigo in codigos(av)


def test_rio_parado_acima_da_cota_de_atencao_nao_avisa(lim):
    # dez/2026: o Paraibuna passou dias assim, sem chuva e sem alagar nada
    assert avaliar(local(perto_do_rio=True), condicoes(rio=replace(rio(2.0), subida_m_h=0.0)), lim).nivel is N.NORMAL
    assert avaliar(local(perto_do_rio=True), condicoes(rio=rio(1.9)), lim).nivel is N.NORMAL


def test_rio_alto_e_parado_nao_cita_pontos_que_alagam_pelo_rio(lim):
    pelo_rio = PontoAlagamento("r", "Pelo rio", "Centro", BEIRA_RIO, (), limite_1h_mm=31, pelo_rio=True)
    parado = avaliar(local(perto_do_rio=True), condicoes(rio=replace(rio(2.3), subida_m_h=0.0), pontos=(pelo_rio,)), lim)
    assert C.PONTOS_PROXIMOS not in codigos(parado)
    subindo = avaliar(local(perto_do_rio=True), condicoes(rio=replace(rio(2.3), subida_m_h=0.3), pontos=(pelo_rio,)), lim)
    assert C.PONTOS_PROXIMOS in codigos(subindo)


def test_nivel_do_rio_ignorado_longe_do_rio_ou_sem_leitura(lim):
    assert avaliar(local(perto_do_rio=False), condicoes(rio=rio(3.0)), lim).nivel is N.NORMAL
    assert avaliar(local(perto_do_rio=True), condicoes(rio=rio(None)), lim).nivel is N.NORMAL


def test_margem_explica_quanto_falta(lim):
    av = avaliar(local(), condicoes(acumulados(mm_3h=10, mm_72h=50)), lim)
    margem = next(m for m in av.motivos if m.codigo is C.MARGEM_PARA_ALAGAR)
    assert margem.valores == {"mm_72h": 50, "limite_1h": 25, "falta_3h": 25, "limite_3h": 35}


def test_margem_com_solo_encharcado_usa_limite_menor(lim):
    av = avaliar(local(), condicoes(acumulados(mm_72h=80)), lim)
    margem = next(m for m in av.motivos if m.codigo is C.MARGEM_PARA_ALAGAR)
    assert margem.valores["limite_1h"] == lim.chuva_1h_perigo_solo_encharcado_mm


def test_sem_margem_quando_ja_e_perigo_ou_seco(lim):
    assert C.MARGEM_PARA_ALAGAR not in codigos(avaliar(local(), condicoes(acumulados(mm_1h=30)), lim))
    assert C.MARGEM_PARA_ALAGAR not in codigos(avaliar(local(), condicoes(acumulados(mm_72h=5)), lim))


def test_pontos_proximos_so_aparecem_a_partir_de_alerta(lim):
    p = (PontoAlagamento("m", "Mergulhão", "Centro", BEIRA_RIO, ("2026-02-03",), limite_1h_mm=20),)
    alerta = avaliar(local(), condicoes(acumulados(mm_1h=16), pontos=p), lim)
    atencao = avaliar(local(), condicoes(acumulados(mm_72h=70), pontos=p), lim)
    assert C.PONTOS_PROXIMOS in codigos(alerta)
    assert C.PONTOS_PROXIMOS not in codigos(atencao)


def _pontos(av):
    return next((m for m in av.motivos if m.codigo is C.PONTOS_PROXIMOS), None)


def test_ponto_so_e_citado_quando_a_chuva_se_aproxima_do_limite_dele(lim):
    baixo = PontoAlagamento("a", "Baixo", "Centro", BEIRA_RIO, (), limite_1h_mm=23)
    alto = PontoAlagamento("b", "Alto", "Centro", BEIRA_RIO, (), limite_1h_mm=45)
    pontos = (alto, baixo)
    # 15 mm/h: ALERTA, mas longe dos dois limites (70% de 23 = 16,1)
    assert _pontos(avaliar(local(), condicoes(acumulados(mm_1h=15), pontos=pontos), lim)) is None
    m = _pontos(avaliar(local(), condicoes(acumulados(mm_1h=17), pontos=pontos), lim))
    assert m is not None and m.valores["nomes"] == "Baixo" and m.valores["limite_1h"] == 23
    m = _pontos(avaliar(local(), condicoes(acumulados(mm_1h=40), pontos=pontos), lim))
    assert m is not None and m.valores["nomes"] == "Baixo, Alto" and m.valores["limite_1h"] == 23


def test_ponto_sem_dado_de_chuva_so_em_perigo(lim):
    p = (PontoAlagamento("a", "Sem dado", "Centro", BEIRA_RIO, ()),)
    assert _pontos(avaliar(local(), condicoes(acumulados(mm_1h=16), pontos=p), lim)) is None
    assert _pontos(avaliar(local(), condicoes(acumulados(mm_1h=30), pontos=p), lim)) is not None


def test_com_rio_cheio_cita_so_os_pontos_que_alagam_pelo_rio(lim):
    rio = PontoAlagamento("r", "Pelo rio", "Centro", BEIRA_RIO, (), limite_1h_mm=31, pelo_rio=True)
    chuva = PontoAlagamento("c", "Pela chuva", "Centro", BEIRA_RIO, (), limite_1h_mm=31)
    av = avaliar(local(perto_do_rio=True), condicoes(acumulados(mm_1h=0, mm_7d=200), pontos=(chuva, rio)), lim)
    m = _pontos(av)
    assert m is not None and m.valores["nomes"] == "Pelo rio" and "pelo_rio" in m.valores and "limite_1h" not in m.valores


def test_motivos_ordenados_do_mais_grave(lim):
    av = avaliar(local(perto_do_rio=True), condicoes(acumulados(mm_1h=26, mm_72h=80, mm_7d=120)), lim)
    niveis = [m.nivel for m in av.motivos]
    assert niveis == sorted(niveis, reverse=True)
