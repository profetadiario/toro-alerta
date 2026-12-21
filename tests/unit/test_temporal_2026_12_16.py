"""Temporal de 16/12/2026 em JF, reproduzido com os dados que o bot leu de verdade.

Os arquivos em tests/fixtures/temporal_2026_12_16/ são o status.json público
(sem dado de pessoa) gravado pelo monitor naquele dia:

- 16:10Z: Ponte Preta com 29,6 mm na hora até 13h (16:00Z) e Rio Paraibuna a
  2,64 m, acima da cota de alerta (2,22 m). Era PERIGO.
- 16:15Z: o Cemaden respondeu a lista de estações, mas nenhuma série de chuva.
- 16:22Z: o Cemaden mandou o JSON do rio cortado ("Unterminated string"). Antes
  do PR 20 isso virou "normalizou" para os 4 lugares perto do rio, e o PERIGO
  voltou 3 min depois.
- 12:15Z (outra queda): sem lista de estações nenhuma; o vigia foi para 3 h e
  perdeu a volta da chuva forte (PR 19).
"""

import json
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import BEIRA_RIO, FIXTURES, CanalFalso
from toro.aplicacao import fontes, monitorar
from toro.aplicacao.coleta import Panorama
from toro.aplicacao.vigia import montar_relato
from toro.dominio.modelos import Coordenada, Estacao, Inscrito, LeituraPluviometro, Local
from toro.dominio.modelos import NivelRisco as N
from toro.dominio.politica import EstadoAviso
from toro.portas import Instantaneo

PASTA: Path = FIXTURES / "temporal_2026_12_16"
CENTRO = Coordenada(-21.7612, -43.3496)
PONTE_PRETA = Coordenada(-21.677, -43.436)  # ao lado do pluviômetro que mais choveu na hora


def status(nome: str) -> dict[str, Any]:
    dado: dict[str, Any] = json.loads((PASTA / nome).read_text(encoding="utf-8"))
    return dado


def quando(st: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(st["gerado_em"])


def panorama_de(st: dict[str, Any], com_rio: bool = True) -> Panorama:
    """O que a coleta daquela rodada entregou (estações com ou sem série; rio se veio)."""
    vazio = Panorama(quando(st), (), (), None, (), ())
    cheio, _ = fontes.reaproveitar(vazio, {**st, "rio_medido_em": st["gerado_em"]})
    sem_serie = {e["id"] for e in st["pluviometros"] if "mm_1h" not in e}
    leituras = tuple(
        LeituraPluviometro(Estacao(e["id"], e["nome"], Coordenada(e["lat"], e["lon"])), None)
        for e in st["pluviometros"]
        if e["id"] in sem_serie
    )
    return replace(cheio, leituras=cheio.leituras + leituras, rios=cheio.rios if com_rio and st["rios"] else ())


def lugar(pos: Coordenada, perto_do_rio: bool) -> Local:
    return Local("casa", "Casa", pos, perto_do_rio)


def nivel(p: Panorama, loc: Local, lim) -> N:  # type: ignore[no-untyped-def]
    return monitorar.avaliar_local(p, loc, lim).nivel


def test_1610_o_bot_via_perigo_na_ponte_preta_e_perto_do_rio(lim):
    p = panorama_de(status("status_1610Z.json"))
    assert nivel(p, lugar(PONTE_PRETA, False), lim) is N.PERIGO
    assert nivel(p, lugar(BEIRA_RIO, True), lim) is N.PERIGO  # rio a 2,64 m


def test_1615_cemaden_sem_serie_usa_o_ultimo_dado_bom(lim):
    st = status("status_1615Z_cemaden_sem_dado.json")
    cru = panorama_de(st)
    assert fontes.PLUVIOMETROS in fontes.fontes_fora_agora(cru)
    p, usados = fontes.reaproveitar(cru, status("status_1610Z.json"))
    assert usados
    assert nivel(p, lugar(PONTE_PRETA, False), lim) is N.PERIGO


def test_1622_rio_cortado_nao_manda_normalizou(lim):
    antes = status("status_1610Z.json")
    st = status("status_1622Z_rio_cortado.json")
    assert any("Unterminated string" in f for f in st["falhas"])
    cru = panorama_de(st, com_rio=False)
    assert fontes.RIO in fontes.fontes_fora_agora(cru)

    # com o último nível bom (16:10, 12 min antes), o lugar perto do rio continua em PERIGO
    p, usados = fontes.reaproveitar(cru, {**antes, "rio_medido_em": antes["gerado_em"]})
    assert "rio" in usados
    assert nivel(p, lugar(BEIRA_RIO, True), lim) is N.PERIGO

    # e mesmo sem cache nenhum, a queda de nível fica segurada: nada de "normalizou"
    dados = Instantaneo()
    insc = Inscrito("telegram:42", "telegram", "42", "", (lugar(BEIRA_RIO, True),))
    dados.inscritos[insc.id] = insc
    dados.avisos["telegram:42|casa"] = EstadoAviso(N.PERIGO, quando(antes))
    canal = CanalFalso()
    rel = monitorar.ciclo(cru, dados, {"telegram": canal}, lim, {fontes.RIO: quando(st)})
    assert rel.avisos_enviados == 0 and not canal.textos()
    assert dados.avisos["telegram:42|casa"].nivel is N.PERIGO


@pytest.mark.parametrize("minutos_depois", [0, 60])
def test_1215_cemaden_fora_o_vigia_nao_relaxa(lim, minutos_depois):
    antes = status("status_1610Z.json")
    sem_nada = Panorama(quando(antes) + timedelta(minutes=minutos_depois), (), (), None, (), ())
    relato = montar_relato(sem_nada, 0, CENTRO, 10, lim, frozenset(fontes.fontes_fora_agora(sem_nada)))
    assert relato["sinal"] != "seco"
