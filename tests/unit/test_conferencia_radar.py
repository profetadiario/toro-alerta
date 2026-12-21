"""Conferência dos avisos de radar por um segundo radar (RainViewer x REDEMET)."""

from dataclasses import replace
from datetime import timedelta

import pytest

from tests.conftest import AGORA, PRACA_SAO_MATEUS, acumulados, condicoes, local
from tests.unit.test_aplicacao import CENTRO, Pluvio, RadarFixo, Rios
from toro.aplicacao import fontes
from toro.aplicacao.coleta import coletar, condicoes_no_ponto
from toro.aplicacao.painel import comparar_radares
from toro.aplicacao.radar_reserva import RadarComReserva
from toro.apresentacao import mensagens as txt
from toro.dominio.modelos import AmostraRadar, ModoAviso, PontoAlagamento
from toro.dominio.modelos import CodigoMotivo as C
from toro.dominio.modelos import NivelRisco as N
from toro.dominio.politica import TipoAviso
from toro.dominio.regras import avaliar

CONFIRMA = "📡 Confirmado por: radar RainViewer e radar da Aeronáutica (REDEMET)"


def conferido(cond, local_=None, aprox=None):  # type: ignore[no-untyped-def]
    return replace(cond, radares=("RainViewer", "REDEMET"), conferencia_local=local_, conferencia_aproximacao=aprox)


def radar_motivo(av):  # type: ignore[no-untyped-def]
    return next(m for m in av.motivos if m.codigo.value.startswith("radar"))


# ---------------- regra ----------------


@pytest.mark.parametrize(
    ("radar_local", "radar_aprox", "conf_local", "conf_aprox", "codigo", "confirmado"),
    [
        # forte no local: o segundo vê 42 (folga de 5 abaixo de 45) -> confirma
        (AmostraRadar(50, 2.0), None, AmostraRadar(42, 3.0), None, C.RADAR_FORTE_NO_LOCAL, "sim"),
        (AmostraRadar(50, 2.0), None, AmostraRadar(30, None), None, C.RADAR_FORTE_NO_LOCAL, "nao"),
        # núcleo forte a 8 km: olha o raio de aproximação do segundo
        (AmostraRadar(30, None), AmostraRadar(48, 8.0), AmostraRadar(20, None), AmostraRadar(44, None), C.RADAR_NUCLEO_PROXIMO, "sim"),
        (AmostraRadar(30, None), AmostraRadar(48, 8.0), AmostraRadar(20, None), AmostraRadar(None, None), C.RADAR_NUCLEO_PROXIMO, "nao"),
        # moderada perto
        (AmostraRadar(38, None), AmostraRadar(38, None), AmostraRadar(31, None), AmostraRadar(31, None), C.RADAR_MODERADO_PROXIMO, "sim"),
    ],
)
def test_segundo_radar_marca_confirmado_sem_mudar_nivel(lim, radar_local, radar_aprox, conf_local, conf_aprox, codigo, confirmado):
    cond = condicoes(acumulados(mm_1h=5), radar_local, radar_aprox)
    sozinho = avaliar(local(), cond, lim)
    junto = avaliar(local(), conferido(cond, conf_local, conf_aprox), lim)
    assert junto.nivel is sozinho.nivel  # nunca segura nem sobe o aviso
    m = radar_motivo(junto)
    assert m.codigo is codigo and m.valores["confirmado"] == confirmado


def test_sem_segundo_radar_nada_muda(lim):
    av = avaliar(local(), condicoes(acumulados(mm_1h=5), AmostraRadar(50, 2.0)), lim)
    assert "confirmado" not in radar_motivo(av).valores
    assert txt.radar_confirmado(av) is None


def test_segundo_radar_sem_medida_nao_confirma_nem_nega(lim):
    av = avaliar(local(), conferido(condicoes(acumulados(mm_1h=5), AmostraRadar(50, 2.0))), lim)
    assert txt.radar_confirmado(av) is None


# ---------------- texto ----------------


@pytest.mark.parametrize("modo", list(ModoAviso))
def test_aviso_diz_quem_confirmou(lim, modo):
    cond = conferido(condicoes(acumulados(mm_1h=5), AmostraRadar(50, 2.0)), AmostraRadar(47, 2.5))
    av = avaliar(local(), cond, lim)
    assert av.nivel is N.ALERTA
    assert CONFIRMA in txt.aviso(av, TipoAviso.SUBIU, modo)


def test_discordancia_nao_muda_o_texto(lim):
    cond = condicoes(acumulados(mm_1h=5), AmostraRadar(50, 2.0))
    sozinho = txt.aviso(avaliar(local(), cond, lim), TipoAviso.SUBIU)
    discorda = txt.aviso(avaliar(local(), conferido(cond, AmostraRadar(20, None)), lim), TipoAviso.SUBIU)
    assert discorda == sozinho


def test_aviso_so_de_chuva_no_chao_nao_cita_radar(lim):
    cond = conferido(condicoes(acumulados(mm_1h=30)), AmostraRadar(50, 1.0), AmostraRadar(50, 1.0))
    assert "Confirmado" not in txt.aviso(avaliar(local(), cond, lim), TipoAviso.SUBIU)


# ---------------- coleta e painel ----------------


class Radar(RadarFixo):
    def __init__(self, dbz, horario=AGORA):  # type: ignore[no-untyped-def]
        super().__init__(dbz, 2.0 if dbz and dbz >= 45 else None)
        self.horario = horario


def panorama(principal, reserva, pontos=()):  # type: ignore[no-untyped-def]
    r = RadarComReserva([("RainViewer", principal), ("REDEMET", reserva)], lambda: AGORA)
    return coletar(AGORA, Pluvio(), Rios(), r, pontos, paralelismo=2, radar_conferencia=r.conferencia, situacao_radares=lambda: r.situacao)


def test_coleta_traz_os_dois_radares_ate_o_ponto(lim):
    p = panorama(lambda: Radar(50), lambda: Radar(47))
    assert p.radares == ("RainViewer", "REDEMET")
    c = condicoes_no_ponto(p, PRACA_SAO_MATEUS, False, lim)
    assert c.radares == ("RainViewer", "REDEMET") and c.conferencia_local == AmostraRadar(47, None)


def test_reserva_fora_vira_fonte_fora_so_para_o_admin():
    def quebrado():  # type: ignore[no-untyped-def]
        raise ConnectionError("HTTP 503")

    p = panorama(lambda: Radar(50), quebrado)
    assert p.radares == () and p.radar is not None
    fora = fontes.fontes_fora_agora(p)
    assert fora == {fontes.RADAR_RESERVA}
    assert txt.nota_fontes(fora - fontes.SO_PARA_O_ADMIN) == ""  # usuário não fica sabendo
    assert not fontes.segurar_queda({f: AGORA for f in fora}, AGORA + timedelta(minutes=5), True)


def test_rainviewer_fora_reserva_assume_sem_conferencia():
    def quebrado():  # type: ignore[no-untyped-def]
        raise ConnectionError("HTTP 503")

    p = panorama(quebrado, lambda: Radar(47))
    assert p.radar is not None and p.radar.dbz == 47 and p.radares == ()
    assert fontes.fontes_fora_agora(p) == set()  # radar segue no ar (pela reserva)


def test_painel_lista_onde_os_radares_discordam(lim):
    pontos = [PontoAlagamento("p1", "Av. Brasil", "Centro", PRACA_SAO_MATEUS, ("2026-01-13",))]
    p = panorama(lambda: Radar(50), lambda: Radar(20), pontos)
    r = comparar_radares(p, lim, CENTRO)
    assert r is not None
    assert r["pontos"] == 2 and r["divergem"] == 2
    assert r["divergencias"][1] == {"ponto": "Av. Brasil", "RainViewer": 50, "REDEMET": 20}
    iguais = comparar_radares(panorama(lambda: Radar(50), lambda: Radar(48), pontos), lim, CENTRO)
    assert iguais is not None and iguais["divergem"] == 0 and iguais["com_chuva"] == 2
