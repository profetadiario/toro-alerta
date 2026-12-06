from datetime import datetime, timedelta

import pytest

from alertachuva.dominio.agregacao import acumular, combinar_pior, distancia_ate_linha_km, estacoes_proximas
from alertachuva.dominio.limiares import Limiares
from alertachuva.dominio.modelos import (
    Coordenada,
    ErroDominio,
    Estacao,
    Inscrito,
    LeituraPluviometro,
    Local,
)
from alertachuva.dominio.modelos import (
    NivelRisco as N,
)
from alertachuva.dominio.politica import EstadoAviso, TipoAviso, decidir
from tests.conftest import AGORA, BEIRA_RIO, PRACA_SAO_MATEUS, acumulados, horas_atras

# ---------------- Coordenada / entidades ----------------


@pytest.mark.parametrize(("lat", "lon"), [(91, 0), (-91, 0), (0, 181), (float("nan"), 0), (0, float("inf"))])
def test_coordenada_invalida(lat, lon):
    with pytest.raises(ErroDominio):
        Coordenada(lat, lon)


def test_distancia_casa_ate_restaurante_e_plausivel():
    assert 2.7 < PRACA_SAO_MATEUS.distancia_km(BEIRA_RIO) < 3.2  # ~3 km em linha reta
    assert PRACA_SAO_MATEUS.distancia_km(PRACA_SAO_MATEUS) == 0


def test_acumulado_negativo_ou_sem_fuso_rejeitado():
    with pytest.raises(ErroDominio):
        acumulados(mm_1h=-1)
    with pytest.raises(ErroDominio):
        acumulados(ultimo=datetime(2026, 1, 1))


@pytest.mark.parametrize("rotulo", ["", "x" * 31])
def test_rotulo_do_local_valida_tamanho(rotulo):
    with pytest.raises(ErroDominio):
        Local("id", rotulo, PRACA_SAO_MATEUS, False)


def test_inscrito_limita_locais_e_remove_por_indice():
    i = Inscrito("telegram:1", "telegram", "1", "Ana")
    for n in range(Inscrito.LIMITE_LOCAIS):
        i = i.com_local(Local(f"l{n}", f"Local {n}", PRACA_SAO_MATEUS, False))
    with pytest.raises(ErroDominio):
        i.com_local(Local("x", "X", PRACA_SAO_MATEUS, False))
    i = i.sem_local(0)
    assert [loc.id for loc in i.locais] == ["l1", "l2", "l3", "l4"]
    with pytest.raises(ErroDominio):
        i.sem_local(9)
    assert not i.desativado().ativo and i.desativado().reativado().ativo


# ---------------- Limiares ----------------


def test_limiares_padrao_sao_validos_e_rejeitam_inconsistencias():
    Limiares()
    with pytest.raises(ErroDominio):
        Limiares(chuva_1h_alerta_mm=30, chuva_1h_perigo_mm=25)
    with pytest.raises(ErroDominio):
        Limiares(rio_7d_alerta_mm=200)
    with pytest.raises(ErroDominio):
        Limiares(radar_dbz_moderada=50)
    with pytest.raises(ErroDominio):
        Limiares(radar_raio_local_km=30)
    with pytest.raises(ErroDominio):
        Limiares(pluviometro_raio_km=-1)


def test_limiares_de_dict_ignora_comentario_e_rejeita_chave_desconhecida():
    assert Limiares.de_dict({"_comentario": "x", "chuva_1h_perigo_mm": 30}).chuva_1h_perigo_mm == 30
    with pytest.raises(ErroDominio):
        Limiares.de_dict({"chuva_1h_perig_mm": 30})


# ---------------- Agregação ----------------


def test_acumular_janelas_moveis():
    serie = [(horas_atras(h), 1.0) for h in range(0, 200)]  # 1 mm por hora
    a = acumular(serie)
    assert a is not None
    assert (a.mm_1h, a.mm_3h, a.mm_24h, a.mm_72h, a.mm_7d) == (1, 3, 24, 72, 168)
    assert a.ultimo_dado == AGORA


def test_acumular_aceita_serie_fora_de_ordem_e_vazia():
    assert acumular([]) is None
    a = acumular([(horas_atras(0), 2.0), (horas_atras(2), 3.0), (horas_atras(1), 1.0)])
    assert a is not None and a.mm_3h == 6


def test_acumular_rejeita_dado_invalido():
    with pytest.raises(ErroDominio):
        acumular([(datetime(2026, 1, 1), 1.0)])
    with pytest.raises(ErroDominio):
        acumular([(AGORA, -0.1)])


def test_combinar_pior_pega_o_maximo_por_janela():
    a = acumulados(mm_1h=5, mm_72h=10)
    b = acumulados(mm_1h=1, mm_72h=40)
    c = combinar_pior([a, b])
    assert c is not None and (c.mm_1h, c.mm_72h) == (5, 40)
    assert combinar_pior([]) is None


def _leitura(id_: int, pos: Coordenada, idade_h: float | None) -> LeituraPluviometro:
    ac = None if idade_h is None else acumulados(mm_1h=1, ultimo=horas_atras(idade_h))
    return LeituraPluviometro(Estacao(id_, f"E{id_}", pos), ac)


def test_estacoes_proximas_filtra_raio_e_dado_velho():
    perto = _leitura(1, Coordenada(-21.771, -43.358), 0.2)
    perto_velha = _leitura(2, Coordenada(-21.770, -43.357), 5)
    longe = _leitura(3, Coordenada(-21.60, -43.50), 0.1)
    assert estacoes_proximas(PRACA_SAO_MATEUS, [perto, perto_velha, longe], AGORA, 4, 90) == [perto]


def test_estacoes_proximas_usa_a_mais_proxima_se_nenhuma_no_raio():
    longe = _leitura(3, Coordenada(-21.60, -43.50), 0.1)
    mais_longe = _leitura(4, Coordenada(-21.50, -43.60), 0.1)
    sem_dado = _leitura(5, PRACA_SAO_MATEUS, None)
    assert estacoes_proximas(PRACA_SAO_MATEUS, [mais_longe, longe, sem_dado], AGORA, 1, 90) == [longe]
    assert estacoes_proximas(PRACA_SAO_MATEUS, [sem_dado], AGORA, 1, 90) == []


def test_distancia_ate_linha():
    linha = [Coordenada(-21.75, -43.36), Coordenada(-21.75, -43.34)]
    assert distancia_ate_linha_km(Coordenada(-21.75, -43.35), linha) == pytest.approx(0, abs=1e-6)
    assert distancia_ate_linha_km(Coordenada(-21.76, -43.35), linha) == pytest.approx(1.1, abs=0.05)
    with pytest.raises(ErroDominio):
        distancia_ate_linha_km(PRACA_SAO_MATEUS, [PRACA_SAO_MATEUS])


# ---------------- Política de notificação ----------------


def test_avisa_quando_sobe():
    d = decidir(EstadoAviso(N.ATENCAO, None), N.PERIGO, AGORA, 3)
    assert d.avisar and d.tipo is TipoAviso.SUBIU and d.novo_estado == EstadoAviso(N.PERIGO, AGORA)


def test_nao_repete_antes_do_prazo_e_repete_depois():
    antes = decidir(EstadoAviso(N.ALERTA, AGORA - timedelta(hours=2)), N.ALERTA, AGORA, 3)
    depois = decidir(EstadoAviso(N.ALERTA, AGORA - timedelta(hours=3)), N.ALERTA, AGORA, 3)
    assert not antes.avisar
    assert depois.avisar and depois.tipo is TipoAviso.CONTINUA


def test_atencao_parada_nao_repete():
    assert not decidir(EstadoAviso(N.ATENCAO, AGORA - timedelta(hours=10)), N.ATENCAO, AGORA, 3).avisar


def test_avisa_quando_normaliza_depois_de_alerta():
    d = decidir(EstadoAviso(N.ALERTA, AGORA - timedelta(hours=1)), N.NORMAL, AGORA, 3)
    assert d.avisar and d.tipo is TipoAviso.NORMALIZOU


def test_normalizar_depois_de_atencao_nao_avisa():
    assert not decidir(EstadoAviso(N.ATENCAO, AGORA), N.NORMAL, AGORA, 3).avisar


def test_descida_intermediaria_so_atualiza_estado_e_permite_novo_aviso_se_subir():
    enviado = AGORA - timedelta(minutes=30)
    d = decidir(EstadoAviso(N.PERIGO, enviado), N.ALERTA, AGORA, 3)
    assert not d.avisar and d.novo_estado == EstadoAviso(N.ALERTA, enviado)
    assert decidir(d.novo_estado, N.PERIGO, AGORA, 3).avisar
