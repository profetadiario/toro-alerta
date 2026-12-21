"""Radar da REDEMET com resposta e imagens reais de 21/12/2026 (~18h UTC, chuva perto de JF)."""

import json
from datetime import UTC, datetime, timedelta

import numpy as np
import pytest

from tests.conftest import CONFIG, FIXTURES, HttpFalso
from toro.adaptadores.http import ocultar_segredos
from toro.adaptadores.redemet import RadarRedemet, carregar_paleta
from toro.dominio.modelos import Coordenada

JF = Coordenada(-21.7609, -43.3496)
PICO_DO_COUTO = Coordenada(-22.464278, -43.297476)
QUADRO = datetime(2026, 12, 21, 17, 56, 39, tzinfo=UTC)


def http() -> HttpFalso:
    return HttpFalso(
        {
            "produtos/radar/maxcappi": json.loads((FIXTURES / "redemet_maxcappi_pc.json").read_text()),
            "17:36:43.png": (FIXTURES / "redemet_pc_173643.png").read_bytes(),
            "17:56:39.png": (FIXTURES / "redemet_pc_175639.png").read_bytes(),
        }
    )


def radar(h: HttpFalso | None = None, minutos_depois: float = 10) -> RadarRedemet:
    return RadarRedemet(h or http(), "chave-teste", CONFIG / "redemet_cores.csv", lambda: QUADRO + timedelta(minutes=minutos_depois))


def test_chave_vai_no_cabecalho_e_nao_na_url():
    h = http()
    radar(h)
    assert h.cabecalhos[0] == {"X-Api-Key": "chave-teste"}
    assert "chave-teste" not in h.chamadas[0][1] and "chave-teste" not in str(h.chamadas[0][2])


def test_sem_chave_nem_tenta():
    with pytest.raises(ValueError, match="REDEMET_API_KEY"):
        RadarRedemet(http(), "", CONFIG / "redemet_cores.csv")


def test_quadros_sem_repeticao_e_o_mais_novo_vale():
    r = radar()
    assert r.horario == QUADRO
    assert len(r.quadros) == 3  # a API repete o último nas vagas vazias
    assert r._quadro_anterior().horario == datetime(2026, 12, 21, 17, 36, 43, tzinfo=UTC)  # type: ignore[union-attr]


def test_paleta_cresce_do_ciano_ao_vermelho():
    paleta = carregar_paleta(CONFIG / "redemet_cores.csv")
    valores = list(paleta.values())
    assert len(paleta) > 100
    assert valores == sorted(valores)  # o arquivo segue a ordem da escala
    assert paleta[(114, 255, 255)] < 20 and paleta[(0, 253, 1)] < 35 <= paleta[(254, 252, 0)] < 45 <= paleta[(254, 5, 0)]


def test_cor_fora_da_tabela():
    r = radar()
    assert r._dbz_da_cor((255, 0, 255)) == 60  # magenta: núcleo acima do vermelho
    assert r._dbz_da_cor((0, 252, 1)) == r.paleta[(0, 253, 1)]  # quase igual: a mais parecida


def test_georreferencia_centro_e_jf():
    r = radar()
    q = r.quadro
    assert q is not None
    x, y = r._pixel(q, PICO_DO_COUTO)
    assert abs(x - 200) < 1 and abs(y - 200) < 1.5  # radar ~no meio (limites vêm em Mercator)
    assert 1.9 < r._km_por_px(q) < 2.1
    volta = r._coordenada(q, *r._pixel(q, JF))
    assert JF.distancia_km(volta) < 0.01


def test_imagem_decodifica_so_onde_ha_eco():
    r = radar()
    q = r.quadro
    assert q is not None
    g = r._grade(q)
    assert g.shape == (400, 400)
    assert (g > 0).sum() > 1000 and (g == 0).sum() > 100_000
    assert g.max() <= 60


def test_amostra_em_jf_com_chuva_forte_por_perto():
    r = radar()
    longe = r.amostrar(JF, 30, 45)
    assert longe.dbz_max is not None and longe.dbz_max >= 45
    assert longe.km_ate_nucleo_forte is not None and longe.km_ate_nucleo_forte < 30


def test_ponto_fora_da_imagem_nao_quebra():
    r = radar()
    assert r.amostrar(Coordenada(-15.8, -47.9), 10, 45).dbz_max is None  # Brasília


def test_previsao_devolve_chuva_agora():
    p = radar().previsao(JF, 35, 10)
    assert p is not None and p.chovendo


def test_radar_e_adiantado_pelo_atraso():
    r = radar(minutos_depois=20)
    q = r.quadro
    assert q is not None and r.atraso_min() == 20
    x, y = r._pixel(q, JF)
    r._movimento[(int(x) // 15, int(y) // 15)] = (0.5, 0.0)  # indo para leste
    ax, ay = r._pixel_agora(JF)
    assert (round(x - ax, 1), round(y - ay, 1)) == (10.0, 0.0)


def test_erro_de_url_nao_vaza_a_chave():
    assert "segredo" not in ocultar_segredos("https://api-redemet.decea.mil.br/produtos/radar/maxcappi?api_key=segredo&area=pc")


def test_grade_vazia_quando_png_transparente():
    r = radar()
    assert not r._decodificar(np.zeros((4, 4, 4), dtype=np.uint8)).any()
