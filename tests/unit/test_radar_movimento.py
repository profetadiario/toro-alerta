import numpy as np
import pytest

from toro.adaptadores.radar_movimento import direcao_de_origem, esta_crescendo, estimar_movimento, extrapolar


def faixa(x0: int, largura: int = 10, lado: int = 81, dbz: float = 35) -> np.ndarray:
    """Faixa vertical de chuva entre as colunas x0 e x0+largura."""
    g = np.zeros((lado, lado))
    g[:, max(0, x0) : max(0, x0 + largura)] = dbz
    return g


def bolha(cx: int, cy: int, r: int = 6, lado: int = 81, dbz: float = 40) -> np.ndarray:
    yy, xx = np.mgrid[0:lado, 0:lado]
    return np.where((xx - cx) ** 2 + (yy - cy) ** 2 <= r * r, dbz, 0.0)


def test_movimento_de_uma_bolha_e_achado():
    assert estimar_movimento(bolha(30, 40), bolha(36, 37), 10) == (6.0, -3.0)


def test_sem_eco_nao_estima():
    assert estimar_movimento(np.zeros((81, 81)), bolha(40, 40), 10) is None


def test_quadros_de_tamanhos_diferentes_dao_erro():
    with pytest.raises(ValueError):
        estimar_movimento(np.zeros((10, 10)), np.zeros((11, 11)), 2)


def test_chuva_indo_embora_tem_hora_de_parar():
    # faixa nas colunas 35-44, andando 0,5 px/min para a direita; o ponto (x=40) olha 2 px em volta (38-42),
    # então só fica seco quando a borda de trás (35) passar de x=42: 7 px / 0,5 = 14 min -> passo de 15 min
    p = extrapolar(faixa(35), 40, 40, (0.5, 0.0))
    assert p is not None and p.chovendo and p.movimento_conhecido
    assert p.min_ate_parar == 15
    assert p.mm_h_agora > 2.5


def test_chuva_que_nao_acaba_na_proxima_hora():
    p = extrapolar(np.full((81, 81), 35.0), 40, 40, (0.1, 0.0))
    assert p is not None and p.chovendo and p.min_ate_parar is None and p.movimento_conhecido


def test_chuva_chegando():
    # faixa a 15 px a oeste, vindo a 1 px/min
    p = extrapolar(faixa(20, largura=5), 40, 40, (1.0, 0.0))
    assert p is not None and not p.chovendo
    assert p.min_ate_chegar == 15


def test_chuva_vindo_de_fora_da_area_nao_vira_previsao():
    p = extrapolar(np.full((81, 81), 35.0), 40, 40, (3.0, 0.0))
    assert p is not None and p.chovendo and not p.movimento_conhecido and p.min_ate_parar is None


def test_sem_movimento_so_diz_se_chove():
    p = extrapolar(bolha(40, 40), 40, 40, None)
    assert p is not None and p.chovendo and not p.movimento_conhecido


def test_ponto_na_borda_nao_tem_previsao():
    assert extrapolar(np.zeros((81, 81)), 0, 0, None) is None


# ---------------- chuva moderada vindo de perto ----------------


def test_moderada_a_poucos_km_vindo_na_direcao_tem_hora_e_origem():
    # bolha moderada 12 px a oeste, andando 1 px/min para leste: chega ~10 min (olhando 2 px em volta)
    p = extrapolar(bolha(28, 40, r=3), 40, 40, (1.0, 0.0), dbz_moderada=35, alcance_px=15)
    assert p is not None and p.min_ate_moderada == 10 and p.vindo_de == "oeste"


def test_moderada_alem_do_alcance_nao_conta():
    p = extrapolar(bolha(10, 40, r=3), 40, 40, (1.0, 0.0), dbz_moderada=35, alcance_px=15)
    assert p is not None and p.min_ate_moderada is None


def test_chuva_fraca_vindo_nao_e_moderada():
    p = extrapolar(bolha(28, 40, r=3, dbz=25), 40, 40, (1.0, 0.0), dbz_moderada=35, alcance_px=15)
    assert p is not None and p.min_ate_chegar == 10 and p.min_ate_moderada is None


def test_moderada_indo_embora_nao_avisa():
    p = extrapolar(bolha(28, 40, r=3), 40, 40, (-1.0, 0.0), dbz_moderada=35, alcance_px=15)
    assert p is not None and p.min_ate_moderada is None


@pytest.mark.parametrize(
    ("vel", "origem"),
    [
        ((1, 0), "oeste"),
        ((-1, 0), "leste"),
        ((0, 1), "norte"),
        ((0, -1), "sul"),
        ((1, 1), "noroeste"),
        ((-1, -1), "sudeste"),
        ((0, 0), None),
    ],
)
def test_direcao_de_origem(vel, origem):
    assert direcao_de_origem(vel) == origem


def test_celula_que_cresce_entre_quadros():
    # célula 10 px a oeste andando 1 px/min; há 20 min estava 20 px mais a oeste e mais fraca
    antes, agora = bolha(10, 40, r=3, dbz=35), bolha(30, 40, r=3, dbz=45)
    assert esta_crescendo(agora, antes, 40, 40, (1.0, 0.0), 20, 10)
    assert not esta_crescendo(agora, bolha(10, 40, r=3, dbz=45), 40, 40, (1.0, 0.0), 20, 10)
