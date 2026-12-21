"""Chuva ao vivo: total de 24 h do Cemaden (atualizado a cada ~10 min) somado à série horária.

Séries reais capturadas em 20/12/2026 13:44 UTC (cobrem o temporal de 19/12):
- Santa Efigênia: série completa; 41,0 mm na hora 18-19 UTC de 19/12;
- Chácaras Passos Del Rey: a hora do temporal (19/12 18-19 UTC) NÃO está na série;
  o total de 24 h ao vivo dizia 27,52 mm e a série somava 0.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest

from tests.conftest import FIXTURES, HttpFalso, condicoes, local
from toro.adaptadores.cemaden import HorarioDTO, PluviometrosCemaden, converter_horario, data_atualizado
from toro.aplicacao import fontes, monitorar
from toro.aplicacao.coleta import coletar
from toro.dominio.agregacao import _soma_horas, acumular, acumular_ao_vivo, guardar_historico
from toro.dominio.modelos import Coordenada, Estacao
from toro.dominio.modelos import NivelRisco as N
from toro.dominio.regras import avaliar

JF = 3136702
CAPTURA = datetime(2026, 12, 20, 13, 42, 43, tzinfo=UTC)  # "atualizado" do 311_24.json


def serie(nome: str, ate: datetime | None = None) -> list[tuple[datetime, float]]:
    bruto = json.loads((FIXTURES / f"cemaden_horario_{nome}_2026_12_20.json").read_text())
    s = converter_horario(HorarioDTO.model_validate(bruto))
    return [(t, v) for t, v in s if ate is None or t <= ate]


def nivel(acum, lim):  # type: ignore[no-untyped-def]
    return avaliar(local(), condicoes(acum), lim).nivel


# ---------------- Adaptador ----------------


def test_adaptador_le_o_total_ao_vivo_e_a_hora_da_atualizacao():
    http = HttpFalso({"311_24.json": (FIXTURES / "cemaden_pluviometros.jsonp").read_bytes()})
    fonte = PluviometrosCemaden(http, JF)
    assert fonte.ao_vivo() == {}
    fonte.listar()
    vivos = fonte.ao_vivo()
    assert vivos[3577] == (datetime(2026, 12, 6, 12, 32, 42, tzinfo=UTC), 24.4)
    assert data_atualizado("ontem") is None


# ---------------- Dia seco: nada muda ----------------


def test_dia_seco_com_serie_completa_da_o_mesmo_que_a_serie(lim):
    s = serie("santa_efigenia")
    base, vivo = acumular(s), acumular_ao_vivo(s, (CAPTURA, 43.01))
    assert base is not None and vivo is not None
    assert (vivo.mm_1h, vivo.mm_3h, vivo.mm_24h) == (base.mm_1h, base.mm_3h, base.mm_24h) == (0.0, 0.0, 43.0)
    assert vivo.ultimo_dado == CAPTURA and not vivo.serie_incompleta


def test_centro_em_06_12_so_acrescenta_o_que_choveu_na_hora_aberta():
    bruto = json.loads((FIXTURES / "cemaden_horario_centro.json").read_text())
    s = converter_horario(HorarioDTO.model_validate(bruto))
    base = acumular(s)
    vivo = acumular_ao_vivo(s, (datetime(2026, 12, 6, 12, 32, 42, tzinfo=UTC), 24.4))
    assert base is not None and vivo is not None
    assert vivo.mm_24h == 24.4
    assert vivo.mm_1h == base.mm_1h  # 0,6 mm na hora aberta não passam a hora fechada (1,6 mm)
    assert vivo.mm_3h == base.mm_3h  # idem para 3 h: a janela que anda perde o começo da hora 9-10


# ---------------- Chácaras: hora do temporal faltando na série ----------------


def test_chacaras_hoje_nao_inventa_chuva_agora(lim):
    """Buraco na série com 27,5 mm de ontem: vale para as 24 h, não para a última hora."""
    vivo = acumular_ao_vivo(serie("chacaras"), (CAPTURA, 27.52), [(CAPTURA - timedelta(hours=1), 27.52)])
    assert vivo is not None
    assert vivo.serie_incompleta
    assert (vivo.mm_1h, vivo.mm_3h, vivo.mm_24h) == (0.0, 0.0, 27.5)
    assert nivel(vivo, lim) is N.NORMAL


def test_chacaras_ontem_o_total_ao_vivo_mostraria_o_temporal(lim):
    """Reconstrução de 19/12 16:05 (local): a série só tinha zeros e o bot via 0 mm.

    Pelo total ao vivo, que subiu 27,5 mm em 1 h (de ~0 às 18:05 UTC para 27,5 às 19:05),
    o bot veria PERIGO mesmo sem a hora na série.
    """
    agora = datetime(2026, 12, 19, 19, 5, tzinfo=UTC)
    s = serie("chacaras", ate=agora)
    so_serie = acumular(s)
    assert so_serie is not None and so_serie.mm_1h == 0.0  # o que o bot viu
    vivo = acumular_ao_vivo(s, (agora, 27.5), [(agora - timedelta(hours=1), 0.0)])
    assert vivo is not None and vivo.mm_1h >= 27
    assert nivel(vivo, lim) is N.PERIGO


# ---------------- Santa Efigênia: hora aberta ----------------


def _total_ao_vivo(s: list[tuple[datetime, float]], agora: datetime, mm_hora_aberta: float) -> float:
    fechado, _ = _soma_horas(dict(s), agora - timedelta(hours=24), agora.replace(minute=0, second=0))
    return fechado + mm_hora_aberta


def test_santa_efigenia_ontem_perigo_antes_da_hora_fechar(lim):
    """Simulação de 19/12: os 41 mm de 18-19 UTC caindo por igual na hora.

    Só com a série: PERIGO às 19:01 UTC (16:01 local). Com o total ao vivo: às 18:40.
    """
    completa = dict(serie("santa_efigenia"))
    mm_hora = completa[datetime(2026, 12, 19, 19, tzinfo=UTC)]
    primeiro_perigo = None
    for minuto in range(5, 60, 5):
        agora = datetime(2026, 12, 19, 18, minuto, tzinfo=UTC)
        s = serie("santa_efigenia", ate=agora)
        vivo = acumular_ao_vivo(s, (agora, _total_ao_vivo(s, agora, mm_hora * minuto / 60)))
        assert vivo is not None and not vivo.serie_incompleta
        if primeiro_perigo is None and nivel(vivo, lim) is N.PERIGO:
            primeiro_perigo = agora
    assert primeiro_perigo == datetime(2026, 12, 19, 18, 40, tzinfo=UTC)


def test_quando_a_hora_fecha_nao_conta_duas_vezes():
    agora = datetime(2026, 12, 19, 19, 5, tzinfo=UTC)
    s = serie("santa_efigenia", ate=agora)  # já com a hora 18-19 publicada
    vivo = acumular_ao_vivo(s, (agora, _total_ao_vivo(s, agora, 0.0)))
    assert vivo is not None and vivo.mm_1h == pytest.approx(41.0, abs=0.1)
    assert vivo.mm_3h == pytest.approx(43.0, abs=0.1)


# ---------------- Proteções ----------------


def test_total_ao_vivo_absurdo_e_ignorado(lim):
    s = serie("santa_efigenia")
    vivo = acumular_ao_vivo(s, (CAPTURA, 43.01 + 500))
    assert vivo is not None and vivo.mm_1h == 0.0 and nivel(vivo, lim) is N.NORMAL


def test_total_ao_vivo_mais_velho_que_a_serie_ou_serie_parada_e_ignorado():
    s = serie("santa_efigenia")
    fim = s[-1][0]
    assert acumular_ao_vivo(s, (fim - timedelta(minutes=10), 99.0)) == acumular(s)
    assert acumular_ao_vivo(s, (fim + timedelta(hours=3), 99.0)) == acumular(s)


def test_sem_leitura_de_1_h_atras_nao_usa_a_diferenca():
    """Rodada anterior de 3 h atrás (bot em ritmo lento): a subida não vira chuva de 1 h."""
    vivo = acumular_ao_vivo(serie("chacaras"), (CAPTURA, 27.52), [(CAPTURA - timedelta(hours=2), 0.0)])
    assert vivo is not None and vivo.mm_1h == 0.0 and vivo.mm_24h == 27.5


def test_historico_guarda_so_as_ultimas_3_h_e_volta_pelo_status():
    agora = CAPTURA
    velho = [(agora - timedelta(hours=4), 1.0), (agora - timedelta(hours=1), 2.0)]
    novo = guardar_historico(velho, (agora, 3.0))
    assert novo == ((agora - timedelta(hours=1), 2.0), (agora, 3.0))
    assert guardar_historico(velho, None) == tuple(velho)


def test_coleta_usa_o_total_ao_vivo_e_o_status_guarda_o_historico(lim):
    est = Estacao(3573, "Chácaras", Coordenada(-21.797, -43.415))
    agora = datetime(2026, 12, 19, 19, 5, tzinfo=UTC)

    class Fonte:
        def listar(self):  # type: ignore[no-untyped-def]
            return [est]

        def serie_horaria(self, id_):  # type: ignore[no-untyped-def]
            return serie("chacaras", ate=agora)

        def ao_vivo(self):  # type: ignore[no-untyped-def]
            return {3573: (agora, 27.5)}

    class SemRio:
        def listar(self):  # type: ignore[no-untyped-def]
            return []

    p = coletar(agora, Fonte(), SemRio(), lambda: None, [], historico={3573: [(agora - timedelta(hours=1), 0.0)]})  # type: ignore[arg-type,return-value]
    lt = p.leituras[0]
    assert lt.acumulados is not None and lt.acumulados.mm_1h == 27.5
    status = monitorar.resumo_publico(p)
    assert status["pluviometros"][0]["total_24h_ao_vivo"][-1] == [agora.isoformat(), 27.5]
    assert fontes.historico_ao_vivo(status)[3573][-1] == (agora, 27.5)


def test_coleta_segue_sem_o_total_ao_vivo():
    est = Estacao(3597, "Santa Efigênia", Coordenada(-21.8, -43.357))

    class Fonte:
        def listar(self):  # type: ignore[no-untyped-def]
            return [est]

        def serie_horaria(self, id_):  # type: ignore[no-untyped-def]
            return serie("santa_efigenia")

        def ao_vivo(self):  # type: ignore[no-untyped-def]
            raise RuntimeError("formato mudou")

    class SemRio:
        def listar(self):  # type: ignore[no-untyped-def]
            return []

    p = coletar(CAPTURA, Fonte(), SemRio(), lambda: None, [])  # type: ignore[arg-type,return-value]
    assert p.leituras[0].acumulados == acumular(serie("santa_efigenia"))
    assert fontes.historico_ao_vivo({"pluviometros": [{"id": 1, "total_24h_ao_vivo": [["x", 1], [None]]}]}) == {}
