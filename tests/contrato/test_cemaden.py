"""Contrato com o Cemaden usando payloads reais capturados em 06/12/2026."""

import json

import pytest
from pydantic import ValidationError

from alertachuva.adaptadores.cemaden import (
    ErroFormatoCemaden,
    HorarioDTO,
    NivelRioCemaden,
    PluviometrosCemaden,
    converter_horario,
    desembrulhar_jsonp,
)
from alertachuva.dominio.agregacao import acumular
from tests.conftest import FIXTURES, HttpFalso

JF = 3136702


def http_cemaden(**extra):  # type: ignore[no-untyped-def]
    rotas = {
        "311_24.json": (FIXTURES / "cemaden_pluviometros.jsonp").read_bytes(),
        "327mi_24.json": (FIXTURES / "cemaden_hidrologicas.jsonp").read_bytes(),
        "/horario/": json.loads((FIXTURES / "cemaden_horario_centro.json").read_text()),
    }
    rotas.update(extra)
    return HttpFalso(rotas)


def test_lista_so_pluviometros_da_cidade_com_coordenadas():
    estacoes = PluviometrosCemaden(http_cemaden(), JF).listar()
    assert len(estacoes) == 6
    assert all(-22 < e.posicao.lat < -21.5 and -43.6 < e.posicao.lon < -43.2 for e in estacoes)


def test_serie_horaria_real_vira_serie_utc_ordenada_e_acumulavel():
    http = http_cemaden()
    serie = PluviometrosCemaden(http, JF).serie_horaria(3577)
    assert "/horario/3577/167" in http.chamadas[-1][1]
    assert 100 <= len(serie) <= 168
    assert [t for t, _ in serie] == sorted(t for t, _ in serie)
    assert all(t.utcoffset().total_seconds() == 0 for t, _ in serie)  # type: ignore[union-attr]
    a = acumular(serie)
    assert a is not None and a.mm_1h <= a.mm_3h <= a.mm_24h <= a.mm_72h <= a.mm_7d


def test_converter_horario_respeita_datas_e_horas():
    dto = HorarioDTO(horarios=["22h", "23h", "0h"], datas=["01/12/2026", "02/12/2026"], acumulados=[[1.0, 2.0, None], [None, None, 3.0]])
    serie = converter_horario(dto)
    assert [(t.day, t.hour, v) for t, v in serie] == [(1, 22, 1.0), (1, 23, 2.0), (2, 0, 3.0)]


@pytest.mark.parametrize(
    "payload",
    [
        {"horarios": ["25h"], "datas": ["01/12/2026"], "acumulados": [[0.0]]},  # hora impossível
        {"horarios": ["1h"], "datas": ["31/02/2026"], "acumulados": [[0.0]]},  # data impossível
        {"horarios": ["1h", "2h"], "datas": ["01/12/2026"], "acumulados": [[0.0]]},  # formas diferentes
        {"horarios": ["1h"], "datas": ["01/12/2026", "02/12/2026"], "acumulados": [[0.0]]},
        {"horarios": ["1h"], "datas": ["01/12/2026"], "acumulados": [[-1.0]]},  # chuva negativa
        {"horarios": ["1h"], "datas": ["01/12/2026"], "acumulados": [[999.0]]},  # implausível
        {"horarios": ["1h"], "datas": ["01/12/2026"], "acumulados": [["muito"]]},  # tipo errado
    ],
)
def test_horario_invalido_e_rejeitado(payload):
    with pytest.raises(ValidationError):
        HorarioDTO.model_validate(payload)


def test_jsonp_quebrado_e_envelope_vazio():
    with pytest.raises(ErroFormatoCemaden):
        desembrulhar_jsonp("sem parenteses")
    with pytest.raises(ErroFormatoCemaden):
        PluviometrosCemaden(http_cemaden(**{"311_24.json": b"estacoes([])"}), JF).listar()


def test_estacao_com_coordenada_invalida_e_rejeitada():
    ruim = b'estacoes([{"estacao":[{"idestacao":1,"nomeestacao":"X","codibge":3136702,"latitude":120,"longitude":0}]}])'
    with pytest.raises(ValidationError):
        PluviometrosCemaden(http_cemaden(**{"311_24.json": ruim}), JF).listar()


def test_nivel_do_paraibuna_calculado_a_partir_do_offset():
    rios = NivelRioCemaden(http_cemaden(), JF).listar()
    assert len(rios) == 1
    r = rios[0]
    assert r.nome == "Rio Paraibuna"
    assert r.nivel_m == pytest.approx(2.20, abs=0.01)  # 8,221 − 6,02
    assert (r.cota_atencao_m, r.cota_alerta_m, r.cota_transbordamento_m) == (1.66, 2.22, 2.77)


@pytest.mark.parametrize(("leitura", "offset", "esperado"), [(0, 8.2, None), (None, 8.2, None), (40, 8.2, None), (6.0, 8.2, 2.2)])
def test_leituras_sem_dado_ou_absurdas_viram_none(leitura, offset, esperado):
    item = {
        "idestacao": 1,
        "nomeestacao": "Rio",
        "codibge": JF,
        "latitude": -21.7,
        "longitude": -43.3,
        "nivel": leitura,
        "offset": offset,
        "cotaatencao": 1,
        "cotaalerta": 2,
        "cotatransbordamento": 3,
    }
    payload = ("estacoes(" + json.dumps([{"estacao": [item]}]) + ")").encode()
    r = NivelRioCemaden(http_cemaden(**{"327mi_24.json": payload}), JF).listar()[0]
    assert r.nivel_m == esperado
