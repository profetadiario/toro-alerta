from datetime import timedelta

import pytest

from tests.conftest import AGORA, BEIRA_RIO, PRACA_SAO_MATEUS, CanalFalso, condicoes, rio
from toro.aplicacao import monitorar
from toro.aplicacao.coleta import Panorama, coletar, condicoes_no_ponto
from toro.apresentacao import mensagens as txt
from toro.dominio.modelos import (
    AmostraRadar,
    Avaliacao,
    CodigoMotivo,
    Coordenada,
    Estacao,
    Inscrito,
    Local,
    ModoAviso,
    Motivo,
)
from toro.dominio.modelos import (
    NivelRisco as N,
)
from toro.dominio.politica import TipoAviso
from toro.portas import Instantaneo

CENTRO = Coordenada(-21.7612, -43.3496)
RIO_LINHA = [Coordenada(-21.7440, -43.3700), Coordenada(-21.7450, -43.3500)]  # passa ao lado da Av. Brasil


# ---------------- Coleta ----------------


class Pluvio:
    def __init__(self, falha_lista=False):  # type: ignore[no-untyped-def]
        self.falha_lista = falha_lista

    def listar(self):  # type: ignore[no-untyped-def]
        if self.falha_lista:
            raise RuntimeError("fora do ar")
        return [Estacao(1, "Centro", CENTRO), Estacao(2, "Quebrada", PRACA_SAO_MATEUS)]

    def serie_horaria(self, id_):  # type: ignore[no-untyped-def]
        if id_ == 2:
            raise RuntimeError("timeout")
        return [(AGORA - timedelta(hours=h), 2.0) for h in range(10)]


class Rios:
    def listar(self):  # type: ignore[no-untyped-def]
        return [rio(2.9)]  # acima da cota de transbordamento (2,77)


class RadarFixo:
    horario = AGORA

    def __init__(self, dbz=None, km=None):  # type: ignore[no-untyped-def]
        self.dbz, self.km = dbz, km

    def amostrar(self, centro, raio_km, dbz_forte):  # type: ignore[no-untyped-def]
        return AmostraRadar(self.dbz, self.km if raio_km > 5 else None)

    def previsao(self, centro, dbz_moderada=35, alcance_km=10):  # type: ignore[no-untyped-def]
        return None


def panorama(radar=None, falha_lista=False):  # type: ignore[no-untyped-def]
    return coletar(AGORA, Pluvio(falha_lista), Rios(), lambda: radar or RadarFixo(), [], paralelismo=2)


def test_coleta_tolera_falhas_parciais():
    p = panorama()
    assert len(p.leituras) == 2
    assert p.leituras[1].acumulados is None
    assert any("estacao 2" in f for f in p.falhas)


def test_coleta_sem_lista_de_estacoes_e_sem_radar():
    def sem_radar():  # type: ignore[no-untyped-def]
        raise RuntimeError("radar off")

    p = coletar(AGORA, Pluvio(falha_lista=True), Rios(), sem_radar, [])
    assert p.leituras == () and p.radar is None and len(p.falhas) == 2


def test_condicoes_no_ponto_usa_estacao_valida_mais_proxima_e_rio_so_quando_perto(lim):
    p = panorama(RadarFixo(dbz=40, km=8.0))
    c = condicoes_no_ponto(p, BEIRA_RIO, True, lim)
    assert c.chuva is not None and c.chuva.mm_3h == 6
    assert c.estacoes_usadas == ("Centro",)
    assert c.rio is not None and c.radar_aproximacao == AmostraRadar(40, 8.0)
    assert condicoes_no_ponto(p, BEIRA_RIO, False, lim).rio is None


# ---------------- Monitoramento ----------------


def dados_com(*locais: Local, ativo: bool = True) -> Instantaneo:
    i = Inscrito("telegram:42", "telegram", "42", "Ana", tuple(locais), ativo)
    return Instantaneo(inscritos={i.id: i})


TRABALHO = Local("trabalho", "Trabalho", BEIRA_RIO, True)


def test_ciclo_avisa_ao_subir_e_nao_repete_no_ciclo_seguinte(lim):
    p = panorama()  # rio a 2,9 m (acima da cota de transbordamento) -> perigo
    dados = dados_com(TRABALHO)
    c = CanalFalso()
    r1 = monitorar.ciclo(p, dados, {"telegram": c}, lim)
    r2 = monitorar.ciclo(p, dados, {"telegram": c}, lim)
    assert (r1.avisos_enviados, r2.avisos_enviados) == (1, 0)
    assert "🔴 <b>Trabalho: RISCO DE ALAGAMENTO: rio Paraibuna cheio</b>" in c.textos()[0]
    assert "Bombeiros 193" in c.textos()[0]
    assert dados.avisos["telegram:42|trabalho"].nivel is N.PERIGO


def test_ciclo_ignora_inativos_e_canal_inexistente(lim):
    p = panorama()
    assert monitorar.ciclo(p, dados_com(TRABALHO, ativo=False), {"telegram": CanalFalso()}, lim).locais_avaliados == 0
    rel = monitorar.ciclo(p, dados_com(TRABALHO), {}, lim)
    assert rel.avisos_enviados == 0


def test_falha_de_envio_nao_grava_estado_para_tentar_de_novo(lim):
    dados = dados_com(TRABALHO)
    rel = monitorar.ciclo(panorama(), dados, {"telegram": CanalFalso(falhar_envio=True)}, lim)
    assert rel.falhas_envio == 1
    assert "telegram:42|trabalho" not in dados.avisos


def test_resumo_publico_nao_vaza_inscritos():
    resumo = monitorar.resumo_publico(panorama())
    texto = str(resumo)
    assert "Ana" not in texto and "telegram" not in texto
    assert resumo["pluviometros"][0]["mm_3h"] == 6
    assert "mm_1h" not in resumo["pluviometros"][1]  # estação sem dado
    assert resumo["rios"][0]["nivel_m"] == 2.9


def test_panorama_sem_radar_no_resumo():
    p = Panorama(AGORA, (), (), None, (), ())
    assert monitorar.resumo_publico(p)["radar_em"] is None


# ---------------- Mensagens ----------------


@pytest.mark.parametrize("codigo", list(CodigoMotivo))
def test_todo_motivo_tem_texto_proprio(codigo):
    valores = {
        "mm": 30,
        "mm_72h": 80,
        "mm_7d": 200,
        "dbz": 50,
        "km": 7,
        "raio_km": 25,
        "min": 15,
        "vindo_de": "noroeste",
        "nivel_m": 2.5,
        "cota_m": 2.2,
        "limite_1h": 15,
        "falta_3h": 10,
        "nomes": "Mergulhão",
        "grau": "R4",
        "processo": "Escorregamento planar",
        "mm_24h": 40,
    }
    texto = txt.texto_motivo(Motivo(codigo, N.ALERTA, valores))
    assert texto != codigo.value and len(texto) > 10


def test_aviso_de_normalizacao_e_de_continuidade():
    av = Avaliacao(Local("c", "Casa <1>", PRACA_SAO_MATEUS, False), N.ALERTA, (), condicoes())
    assert "a chuva passou" in txt.aviso(av, TipoAviso.NORMALIZOU)
    assert "Casa &lt;1&gt;" in txt.aviso(av, TipoAviso.NORMALIZOU)
    assert "Casa &lt;1&gt; (continua)" in txt.aviso(av, TipoAviso.CONTINUA)
    assert "continua em ALERTA" in txt.aviso(av, TipoAviso.CONTINUA, ModoAviso.DETALHADO)


def test_status_sem_locais_e_sem_pluviometro():
    assert txt.status([]) == txt.SEM_LOCAIS
    av = Avaliacao(Local("c", "Casa", PRACA_SAO_MATEUS, False), N.NORMAL, (), condicoes())
    assert "Sem pluviômetro" in txt.status([av])
    assert "sem pluviômetro" in txt.status([av], ModoAviso.DETALHADO)


def test_cemaden_fora_do_ar_nao_manda_normalizou(lim):
    """16/12/2026: o Cemaden caiu no meio da chuva e saiu "normalizou" para quem estava em alerta."""
    from dataclasses import replace

    from toro.dominio.politica import EstadoAviso

    dados = dados_com(TRABALHO)
    dados.avisos["telegram:42|trabalho"] = EstadoAviso(N.ALERTA, AGORA - timedelta(minutes=10))
    cego = replace(panorama(), leituras=(), rios=())
    c = CanalFalso()
    rel = monitorar.ciclo(cego, dados, {"telegram": c}, lim)
    assert rel.avisos_enviados == 0 and not c.textos()
    assert dados.avisos["telegram:42|trabalho"].nivel is N.ALERTA
