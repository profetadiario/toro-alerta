from datetime import UTC, datetime, timedelta

import pytest

from toro.aplicacao.radar_reserva import RadarComReserva
from toro.dominio.modelos import AmostraRadar

AGORA = datetime(2026, 12, 21, 18, 0, tzinfo=UTC)


class Radar:
    def __init__(self, nome: str, horario: datetime | None) -> None:
        self.nome = nome
        self.horario = horario

    def amostrar(self, centro, raio_km, dbz_forte):  # type: ignore[no-untyped-def]
        return AmostraRadar(None, None)

    def previsao(self, centro, dbz_moderada=35, alcance_km=10):  # type: ignore[no-untyped-def]
        return None


def quebrado():  # type: ignore[no-untyped-def]
    raise ConnectionError("fora do ar")


def fabrica(radar):  # type: ignore[no-untyped-def]
    return lambda: radar


def par(principal, reserva) -> RadarComReserva:  # type: ignore[no-untyped-def]
    return RadarComReserva([("RainViewer", principal), ("REDEMET", reserva)], lambda: AGORA)


def test_principal_boa_e_a_escolhida_e_a_reserva_confere():
    rv, rd = Radar("rv", AGORA - timedelta(minutes=15)), Radar("rd", AGORA - timedelta(minutes=10))
    r = par(fabrica(rv), fabrica(rd))
    assert r() is rv
    assert r.conferencia() == (("RainViewer", "REDEMET"), rd)
    assert r.situacao == {"RainViewer": None, "REDEMET": None}


def test_reserva_so_e_construida_uma_vez():
    feitas = []

    def rd():  # type: ignore[no-untyped-def]
        feitas.append(1)
        return Radar("rd", AGORA)

    r = par(quebrado, rd)
    assert r().nome == "rd"
    assert r.conferencia() is None  # a reserva virou principal: não há com quem conferir
    assert feitas == [1]


def test_principal_fora_usa_reserva():
    rd = Radar("rd", AGORA - timedelta(minutes=5))
    r = par(quebrado, fabrica(rd))
    assert r() is rd
    assert r.nome == "REDEMET"
    assert "fora do ar" in (r.situacao["RainViewer"] or "")


def test_principal_velha_usa_reserva_e_nao_confere_com_a_velha():
    rd = Radar("rd", AGORA - timedelta(minutes=5))
    r = par(fabrica(Radar("rv", AGORA - timedelta(hours=2))), fabrica(rd))
    assert r() is rd
    assert r.conferencia() is None


def test_principal_sem_quadros_usa_reserva():
    rd = Radar("rd", AGORA)
    assert par(fabrica(Radar("rv", None)), fabrica(rd))() is rd


def test_reserva_fora_nao_atrapalha_e_fica_anotada():
    rv = Radar("rv", AGORA)
    r = par(fabrica(rv), quebrado)
    assert r() is rv
    assert r.conferencia() is None
    assert r.situacao["REDEMET"] == "fora do ar"


def test_todas_velhas_fica_com_a_primeira_que_respondeu():
    velha = Radar("rv", AGORA - timedelta(hours=1))
    assert par(fabrica(velha), quebrado)() is velha


def test_todas_fora_levanta_erro():
    with pytest.raises(RuntimeError, match="fora do ar"):
        par(quebrado, quebrado)()


def test_sem_reserva_configurada():
    rv = Radar("rv", AGORA)
    r = RadarComReserva([("RainViewer", fabrica(rv))], lambda: AGORA)
    assert r() is rv and r.conferencia() is None
