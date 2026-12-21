"""Temporal de 19/12/2026 (tarde de sábado, Santa Luzia alagou).

Reproduz as rodadas reais do bot com os pluviômetros daquela tarde
(tests/fixtures/temporal_2026_12_19.json, tirado do status.json do branch dados).

O que aconteceu de verdade (horários UTC; local = UTC-3):
- 18:05 o radar viu o núcleo forte chegando e o bot mandou ALERTA;
- 18:50 o radar "perdeu" o núcleo e o bot mandou "a chuva passou" para 11 locais;
- 19:01 o Cemaden publicou a hora fechada: 41 mm em Santa Efigênia, 34 mm no
  Ipiranga. PERIGO para 16 locais, 10 min depois do "a chuva passou".

O Cemaden só publica a hora fechada, então o pluviômetro mostra a chuva com até
~1 h de atraso. Por isso "a chuva passou" agora espera o nível ficar normal por
`normalizou_apos_min` (60 min).
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from tests.conftest import FIXTURES, CanalFalso
from toro.aplicacao import monitorar
from toro.aplicacao.coleta import Panorama
from toro.aplicacao.fontes import _acumulados
from toro.dominio.modelos import AmostraRadar, Coordenada, Estacao, EstacaoNivelRio, Inscrito, LeituraPluviometro, Local
from toro.dominio.modelos import NivelRisco as N
from toro.dominio.politica import TipoAviso
from toro.portas import Instantaneo

# R. Ibitiguaia × R. Santa Luzia (config/pontos_alagamento.json), longe do rio
SANTA_LUZIA = Local("sl", "Santa Luzia", Coordenada(-21.78556, -43.34715), False)


class RadarDaTarde:
    """O radar daquela tarde, como o bot viu: núcleo forte a 8 km até 18:45, depois nada."""

    def __init__(self, agora: datetime) -> None:
        self.horario = agora
        self.viu = agora.hour == 18 and agora.minute < 45

    def amostrar(self, centro, raio_km, dbz_forte):  # type: ignore[no-untyped-def]
        if not self.viu:
            return AmostraRadar(None, None)
        return AmostraRadar(40, 8.0 if raio_km > 5 else None)

    def previsao(self, centro, dbz_moderada=35, alcance_km=10):  # type: ignore[no-untyped-def]
        return None


def _rodadas() -> list[Panorama]:
    dados = json.loads((FIXTURES / "temporal_2026_12_19.json").read_text(encoding="utf-8"))
    saida = []
    for r in dados["rodadas"]:
        agora = datetime.fromisoformat(r["gerado_em"])
        leituras = tuple(
            LeituraPluviometro(Estacao(e["id"], e["nome"], Coordenada(e["lat"], e["lon"])), _acumulados(e)) for e in r["pluviometros"]
        )
        rio = EstacaoNivelRio(6625, "Rio Paraibuna", Coordenada(-21.7444, -43.3632), r["rio_nivel_m"], 1.66, 2.22, 2.77)
        saida.append(Panorama(agora, leituras, (rio,), RadarDaTarde(agora), (), ()))  # type: ignore[arg-type]
    return saida


def _simular(lim) -> list[tuple[str, TipoAviso, N]]:  # type: ignore[no-untyped-def]
    insc = Inscrito("telegram:1", "telegram", "1", "", (SANTA_LUZIA,), True)
    dados = Instantaneo(inscritos={insc.id: insc})
    canal = CanalFalso()
    avisos = []
    for p in _rodadas():
        rel = monitorar.ciclo(p, dados, {"telegram": canal}, lim)
        avisos += [(p.agora.strftime("%H:%M"), tipo, av.nivel) for _, av, tipo, _ in rel.enviados]
    return avisos


def test_pluviometro_confirma_perigo_em_santa_luzia(lim):
    p = next(p for p in _rodadas() if p.agora.strftime("%H:%M") == "19:01")
    assert monitorar.avaliar_local(p, SANTA_LUZIA, lim).nivel is N.PERIGO


def test_nao_manda_a_chuva_passou_no_meio_do_temporal(lim):
    assert _simular(lim) == [
        ("18:20", TipoAviso.SUBIU, N.ALERTA),  # radar
        ("19:01", TipoAviso.SUBIU, N.PERIGO),  # 41 mm/h no pluviômetro (nada às 18:50)
        ("23:01", TipoAviso.NORMALIZOU, N.NORMAL),  # 3 h abaixo do limite às 22:01, +60 min
    ]


def test_sem_espera_repetiria_o_erro_de_19_12(lim):
    from dataclasses import replace

    avisos = _simular(replace(lim, normalizou_apos_min=0))
    assert ("18:50", TipoAviso.NORMALIZOU, N.NORMAL) in avisos


@pytest.mark.parametrize("minutos", [0, 30, 59])
def test_volta_a_subir_durante_a_espera_nao_repete_alerta(minutos):
    from toro.dominio.politica import EstadoAviso, decidir

    t0 = datetime(2026, 12, 19, 18, 50).astimezone()
    espera = timedelta(minutes=60)
    d = decidir(EstadoAviso(N.ALERTA, t0 - timedelta(minutes=45)), N.NORMAL, t0, 3, espera)
    assert not d.avisar and d.novo_estado.nivel is N.ALERTA and d.novo_estado.normal_desde == t0
    t = t0 + timedelta(minutes=minutos)
    assert not decidir(d.novo_estado, N.ALERTA, t, 3, espera).avisar
    assert decidir(d.novo_estado, N.ALERTA, t, 3, espera).novo_estado.normal_desde is None
    assert decidir(d.novo_estado, N.PERIGO, t, 3, espera).tipo is TipoAviso.SUBIU
    assert decidir(d.novo_estado, N.NORMAL, t0 + espera, 3, espera).tipo is TipoAviso.NORMALIZOU
