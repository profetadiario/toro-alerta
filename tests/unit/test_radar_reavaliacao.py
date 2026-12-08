"""Reavaliação dos avisos de radar com quadros sintéticos (uma célula andando para leste)."""

import csv
import io
import re

import numpy as np
from PIL import Image

from tests.conftest import CONFIG, HttpFalso
from toro.adaptadores.radar_reavaliacao import (
    ClienteHttpGravador,
    ClienteHttpPasta,
    Placar,
    grade_de_pontos,
    reavaliar,
    relatorio,
)
from toro.adaptadores.rainviewer import RadarRainViewer, pixel_global
from toro.dominio.limiares import Limiares
from toro.dominio.modelos import Coordenada

CENTRO = Coordenada(-21.7612, -43.3496)
T0 = 1_780_000_000
N_QUADROS = 13  # 2 h, como a RainViewer


def cor_de(dbz: int) -> tuple[int, int, int, int]:
    with (CONFIG / "rainviewer_cores.csv").open(newline="") as f:
        linhas = list(csv.reader(f))
    col = linhas[0].index("Universal Blue")
    hexa = next(linha[col].lstrip("#") for linha in linhas[1:] if int(linha[0]) == dbz)
    return tuple(int(hexa[i : i + 2], 16) for i in (0, 2, 4, 6))  # type: ignore[return-value]


def http_com_celula(vel_px_min: float = 0.5, dbz: int = 45):  # type: ignore[no-untyped-def]
    """Célula de raio 5 px que sai 30 px a oeste do centro e anda para leste."""
    cor = cor_de(dbz)
    gx, gy = pixel_global(CENTRO)
    meta = {
        "host": "https://tilecache.rainviewer.com",
        "radar": {"past": [{"time": T0 + 600 * i, "path": f"/v2/radar/q{i}"} for i in range(N_QUADROS)]},
    }

    def tile(url: str) -> bytes:
        m = re.search(r"/v2/radar/q(\d+)/256/7/(\d+)/(\d+)/", url)
        assert m
        i, tx, ty = (int(g) for g in m.groups())
        cx, cy = gx - 30 + vel_px_min * 10 * i, gy
        yy, xx = np.mgrid[0:256, 0:256]
        dentro = (xx + tx * 256 - cx) ** 2 + (yy + ty * 256 - cy) ** 2 <= 25
        arr = np.zeros((256, 256, 4), dtype=np.uint8)
        arr[dentro] = cor
        buf = io.BytesIO()
        Image.fromarray(arr, "RGBA").save(buf, "PNG")
        return buf.getvalue()

    return HttpFalso({"weather-maps.json": meta, ".png": tile})


def test_celula_chegando_e_avisada_antes_e_confere():
    radar = RadarRainViewer(http_com_celula(), CONFIG / "rainviewer_cores.csv")
    res = reavaliar(radar, [CENTRO], Limiares())
    assert res.quadros == N_QUADROS - 1 - 3  # precisa de um quadro antes (10-30 min) e de 30 min depois
    assert res.com_chuva_vindo >= 1
    assert res.so_chegada.acertos >= 1
    # a ~33 km/h, 10 km dão ~17 min de antecedência: nos 2 momentos em que a célula
    # ainda estava a mais de 10 km ela chegou em até 30 min sem aviso (o placar mostra isso)
    assert res.so_chegada.perdidos == 2
    assert res.so_chegada.alarmes_falsos == 0
    assert res.regra_nova.alarmes_falsos == 0  # o núcleo que já passou e vai embora não conta
    assert res.erro_medio_tempo_min is not None and res.erro_medio_tempo_min <= 10
    assert res.motivos_perdidos == {"longe": 2}
    assert res.chegada_por_alcance[20.0].perdidos == 0  # com 20 km de alcance, nada escapa
    texto = relatorio(res)
    assert "| Nova" in texto and "Erro médio" in texto and "2: vinha de mais de 10 km" in texto


def test_regra_antiga_avisa_demais_com_chuva_parada_longe():
    # célula parada 30 px (~33 km)... a 20 px (~22 km) do centro: a regra antiga avisaria, a nova não
    radar = RadarRainViewer(http_com_celula(vel_px_min=0.0), CONFIG / "rainviewer_cores.csv")
    res = reavaliar(radar, [CENTRO], Limiares(), raio_antigo_km=40)
    assert res.com_chuva_vindo == 0
    assert res.regra_antiga.alarmes_falsos > 0
    assert res.regra_nova.alarmes_falsos == 0
    assert "rode de novo num dia de temporal" in relatorio(res)


def test_gravar_e_repetir_sem_rede(tmp_path):
    original = RadarRainViewer(ClienteHttpGravador(http_com_celula(), tmp_path), CONFIG / "rainviewer_cores.csv")  # type: ignore[arg-type]
    r1 = reavaliar(original, [CENTRO], Limiares())
    replay = RadarRainViewer(ClienteHttpPasta(tmp_path), CONFIG / "rainviewer_cores.csv")
    r2 = reavaliar(replay, [CENTRO], Limiares())
    assert (tmp_path / "meta.json").exists()
    assert (r1.regra_nova, r1.erros_tempo_min) == (r2.regra_nova, r2.erros_tempo_min)


def test_placar():
    p = Placar()
    for avisou, veio in [(True, True), (True, False), (False, True), (False, False), (True, True)]:
        p.contar(avisou, veio)
    assert (p.acertos, p.alarmes_falsos, p.perdidos, p.silencios_certos) == (2, 1, 1, 1)
    assert p.deteccao == 2 / 3 and p.taxa_alarme_falso == 1 / 3
    assert Placar().deteccao is None


def test_grade_de_pontos_fica_no_raio():
    pontos = grade_de_pontos(CENTRO, 12, 2)
    assert 100 < len(pontos) < 130
    assert all(CENTRO.distancia_km(p) <= 12 for p in pontos)
