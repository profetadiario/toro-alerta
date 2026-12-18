"""Relato para o vigia (cron do worker): resumo da cidade, sem dados pessoais."""

from dataclasses import replace
from datetime import timedelta

import pytest

from tests.conftest import AGORA, HttpFalso, rio
from toro.adaptadores.http import ErroHttp
from toro.adaptadores.telegram import ROTULO_VIGIA, ErroTelegram, derivar_segredo, publicar_relato_vigia
from toro.aplicacao import monitorar
from toro.aplicacao.coleta import Panorama
from toro.aplicacao.vigia import RADAR_ALEM_DA_CIDADE_KM, montar_relato, sinal_da_cidade
from toro.dominio.modelos import Acumulados, AmostraRadar, Coordenada, Estacao, LeituraPluviometro

CENTRO = Coordenada(-21.7612, -43.3496)
TOKEN = "123456789:AAH-token-de-teste-123"
# Mesmo vetor de worker/test/vigia.test.js
SEGREDO_VIGIA = "e456a6786eaf17ab984785ea83f92ae1bbbc2193c3f758a13cfb03fd2cfa80c3"


class Radar:
    horario = AGORA

    def __init__(self, dbz):  # type: ignore[no-untyped-def]
        self.dbz = dbz
        self.raios: list[float] = []

    def amostrar(self, centro, raio_km, dbz_forte):  # type: ignore[no-untyped-def]
        self.raios.append(raio_km)
        if isinstance(self.dbz, Exception):
            raise self.dbz
        return AmostraRadar(self.dbz, None)


def leitura(id_: int, mm_1h: float | None, idade_min: int = 10) -> LeituraPluviometro:
    est = Estacao(id_, f"E{id_}", CENTRO)
    if mm_1h is None:
        return LeituraPluviometro(est, None)
    return LeituraPluviometro(est, Acumulados(mm_1h, mm_1h, mm_1h, mm_1h, mm_1h, AGORA - timedelta(minutes=idade_min)))


def pan(*leituras, radar=None, rios=()):  # type: ignore[no-untyped-def]
    return Panorama(AGORA, tuple(leituras), tuple(rios), radar, (), ())


@pytest.mark.parametrize(
    "leituras, dbz, rios, esperado",
    [
        ([leitura(1, 0.0), leitura(2, None)], None, (), "seco"),
        ([leitura(1, 0.0)], 20, (), "seco"),
        ([leitura(1, 0.4)], None, (), "chuva"),
        ([leitura(1, 0.0)], 35, (), "chuva"),
        ([leitura(1, 6.0)], None, (), "forte"),
        ([leitura(1, 30.0, idade_min=300)], None, (), "chuva"),  # só dado velho: cego, vigia de perto
        ([], 20, (), "chuva"),  # Cemaden fora do ar não é tempo seco (16/12/2026)
        ([leitura(1, 0.0)], 45, (), "forte"),
        ([leitura(1, 0.0)], None, (rio(1.8),), "seco"),  # acima da cota de atenção, sem subir
        ([leitura(1, 0.0)], None, (replace(rio(1.8), subida_m_h=0.2),), "forte"),  # subindo rápido
        ([leitura(1, 0.0)], None, (rio(2.3),), "chuva"),  # acima da cota de alerta, parado: 15 min
        ([leitura(1, 0.0)], None, (rio(2.8),), "forte"),  # transbordamento
        ([leitura(1, 0.0)], None, (rio(0.5),), "seco"),
    ],
)
def test_sinal_da_cidade(lim, leituras, dbz, rios, esperado):
    radar = Radar(dbz) if dbz is not None else None
    assert sinal_da_cidade(pan(*leituras, radar=radar, rios=rios), CENTRO, 30, lim) == esperado


def test_radar_da_cidade_olha_a_cidade_mais_a_aproximacao(lim):
    r = Radar(10)
    sinal_da_cidade(pan(radar=r), CENTRO, 30, lim)
    assert r.raios == [30 + RADAR_ALEM_DA_CIDADE_KM]


def test_radar_com_erro_nao_derruba_o_relato(lim):
    assert sinal_da_cidade(pan(leitura(1, 0.0), radar=Radar(RuntimeError("tile"))), CENTRO, 30, lim) == "seco"


def test_relato_so_tem_o_essencial(lim):
    r = montar_relato(pan(leitura(7, 0.0), leitura(3, 1.0), leitura(7, 0.0)), 2, CENTRO, 30, lim)
    assert r == {"sinal": "chuva", "nivel": 2, "estacoes": [3, 7]}


def test_ciclo_informa_o_maior_nivel(lim):
    from tests.conftest import CanalFalso
    from tests.unit.test_aplicacao import TRABALHO, dados_com, panorama  # rio em perigo

    rel = monitorar.ciclo(panorama(), dados_com(TRABALHO), {"telegram": CanalFalso()}, lim)
    assert rel.nivel_max == 3


def test_publicar_relato_usa_token_derivado():
    assert derivar_segredo(TOKEN, ROTULO_VIGIA) == SEGREDO_VIGIA
    http = HttpFalso({"/vigia": {"ok": True}})
    publicar_relato_vigia(http, TOKEN, "https://w.workers.dev/", {"sinal": "seco", "nivel": 0, "estacoes": []})
    assert http.chamadas == [("POST", "https://w.workers.dev/vigia", {"sinal": "seco", "nivel": 0, "estacoes": []})]
    assert http.cabecalhos == [{"Authorization": f"Bearer {SEGREDO_VIGIA}"}]


@pytest.mark.parametrize("resposta", [{"ok": False}, "lixo", ErroHttp("HTTP 401")])
def test_publicar_relato_recusado_vira_erro(resposta):
    http = HttpFalso({"/vigia": resposta})
    with pytest.raises((ErroTelegram, ErroHttp)):
        publicar_relato_vigia(http, TOKEN, "https://w.workers.dev", {"sinal": "seco", "nivel": 0, "estacoes": []})
