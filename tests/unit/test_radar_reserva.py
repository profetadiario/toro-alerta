from datetime import UTC, datetime, timedelta

import pytest

from toro.aplicacao.radar_reserva import radar_com_reserva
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


def test_principal_boa_nem_chama_a_reserva():
    chamou = []
    principal = Radar("rv", AGORA - timedelta(minutes=15))
    f = radar_com_reserva([("rv", fabrica(principal)), ("redemet", lambda: chamou.append(1))], lambda: AGORA)
    assert f() is principal
    assert chamou == []


def test_principal_fora_usa_reserva():
    reserva = Radar("redemet", AGORA - timedelta(minutes=5))
    f = radar_com_reserva([("rv", quebrado), ("redemet", fabrica(reserva))], lambda: AGORA)
    assert f() is reserva


def test_principal_velha_usa_reserva():
    reserva = Radar("redemet", AGORA - timedelta(minutes=5))
    f = radar_com_reserva([("rv", fabrica(Radar("rv", AGORA - timedelta(hours=2)))), ("redemet", fabrica(reserva))], lambda: AGORA)
    assert f() is reserva


def test_principal_sem_quadros_usa_reserva():
    reserva = Radar("redemet", AGORA)
    f = radar_com_reserva([("rv", fabrica(Radar("rv", None))), ("redemet", fabrica(reserva))], lambda: AGORA)
    assert f() is reserva


def test_todas_velhas_fica_com_a_primeira_que_respondeu():
    velha = Radar("rv", AGORA - timedelta(hours=1))
    f = radar_com_reserva([("rv", fabrica(velha)), ("redemet", quebrado)], lambda: AGORA)
    assert f() is velha


def test_todas_fora_levanta_o_erro_da_principal():
    def outro():  # type: ignore[no-untyped-def]
        raise TimeoutError("reserva também")

    f = radar_com_reserva([("rv", quebrado), ("redemet", outro)], lambda: AGORA)
    with pytest.raises(ConnectionError):
        f()
