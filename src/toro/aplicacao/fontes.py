"""Quando um fornecedor de dados falha (Cemaden, rio, radar).

Três defesas, nesta ordem:

1. **Último dado bom**: o resumo público da rodada anterior (status.json) guarda os
   acumulados de cada pluviômetro e o nível do rio. Se a fonte falha agora, a
   rodada usa esse dado enquanto ele for recente (a mesma tolerância de dado velho
   de sempre: passou dela, o dado é descartado como qualquer outro).
2. **Saúde das fontes**: anota desde quando cada fonte está fora. Isso vai para o
   status.json (sem dado pessoal), segura a queda de nível nos avisos (nada de
   "normalizou" porque a fonte caiu) e avisa o admin.
3. **Transparência**: avisos e /status dizem quando estão usando menos fontes.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

from ..dominio.modelos import Acumulados, Coordenada, Estacao, EstacaoNivelRio, LeituraPluviometro
from .coleta import Panorama

log = logging.getLogger(__name__)

PLUVIOMETROS = "pluviometros"
RIO = "rio"
RADAR = "radar"
# radar da Aeronáutica (REDEMET): reserva da RainViewer e conferência dos avisos.
# Fora do ar só vira aviso ao admin e linha no painel: não segura nível, não
# acelera o vigia e não aparece para os usuários (o radar principal segue).
RADAR_RESERVA = "radar_reserva"
NOMES = {
    PLUVIOMETROS: "pluviômetros do Cemaden",
    RIO: "nível do Rio Paraibuna",
    RADAR: "radar de chuva",
    RADAR_RESERVA: "radar da Aeronáutica (reserva e conferência)",
}
SO_PARA_O_ADMIN = frozenset({RADAR_RESERVA})

RIO_VALIDO_POR = timedelta(minutes=90)  # o rio sobe devagar: 1h30 de dado velho ainda serve
AVISAR_ADMIN_APOS = timedelta(minutes=30)  # falha curta (uma rodada) não vale mensagem
SEGURAR_QUEDA_POR = timedelta(hours=3)  # depois disso, a queda de nível passa (senão fica preso no alerta)


def data_iso(texto: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(texto))
    except ValueError:
        return None
    return d if d.tzinfo else None


def _acumulados(d: dict[str, Any]) -> Acumulados | None:
    quando = data_iso(d.get("ultimo_dado"))
    if quando is None:
        return None
    try:
        return Acumulados(float(d["mm_1h"]), float(d["mm_3h"]), float(d["mm_24h"]), float(d["mm_72h"]), float(d["mm_7d"]), quando)
    except Exception:  # campo faltando, tipo errado ou valor inválido: sem cache
        return None


def historico_ao_vivo(anterior: dict[str, Any] | None) -> dict[int, list[tuple[datetime, float]]]:
    """Leituras anteriores do total de 24 h ao vivo, por estação (ver dominio/agregacao.py)."""
    saida: dict[int, list[tuple[datetime, float]]] = {}
    for e in (anterior or {}).get("pluviometros", []):
        if not isinstance(e, dict):
            continue
        lista = []
        for par in e.get("total_24h_ao_vivo") or []:
            try:
                quando, mm = data_iso(par[0]), float(par[1])
            except (TypeError, ValueError, IndexError):
                continue
            if quando is not None and mm >= 0:
                lista.append((quando, mm))
        if lista:
            try:
                saida[int(e["id"])] = lista
            except (KeyError, TypeError, ValueError):
                continue
    return saida


def reaproveitar(p: Panorama, anterior: dict[str, Any] | None) -> tuple[Panorama, tuple[str, ...]]:
    """Completa o que falhou nesta rodada com o último dado bom. Devolve o que foi reaproveitado."""
    if not anterior:
        return p, ()
    usados: list[str] = []

    antigos = {int(e["id"]): e for e in anterior.get("pluviometros", []) if isinstance(e, dict) and "id" in e}
    if p.leituras:
        leituras = []
        for lt in p.leituras:
            velho = antigos.get(lt.estacao.id)
            if lt.acumulados is None and velho and (ac := _acumulados(velho)):
                leituras.append(replace(lt, acumulados=ac))
                usados.append(f"pluviômetro {lt.estacao.id}")
            else:
                leituras.append(lt)
        novas = tuple(leituras)
    else:  # nem a lista de estações veio: refaz a lista inteira do status
        historicos = historico_ao_vivo(anterior)
        novas = tuple(
            LeituraPluviometro(
                Estacao(i, str(e.get("nome", i)), Coordenada(float(e["lat"]), float(e["lon"]))),
                ac,
                tuple(historicos.get(i, ())),
            )
            for i, e in antigos.items()
            if (ac := _acumulados(e))
        )
        if novas:
            usados.append(f"{len(novas)} pluviômetros")

    rios = p.rios
    medido = data_iso(anterior.get("rio_medido_em"))
    if not rios and medido and p.agora - medido <= RIO_VALIDO_POR:
        try:
            rios = tuple(
                EstacaoNivelRio(
                    int(r.get("id", 0)),
                    str(r["nome"]),
                    Coordenada(float(r["lat"]), float(r["lon"])),
                    r.get("nivel_m"),
                    r.get("cota_atencao_m"),
                    r.get("cota_alerta_m"),
                    r.get("cota_transbordamento_m"),
                )
                for r in anterior.get("rios", [])
            )
            if rios:
                usados.append("rio")
        except (KeyError, TypeError, ValueError):
            rios = ()

    if usados:
        log.warning("fonte fora do ar; usando o último dado bom: %s", ", ".join(usados[:5]) + ("…" if len(usados) > 5 else ""))
    return replace(p, leituras=novas, rios=rios), tuple(usados)


def fontes_fora_agora(p: Panorama) -> set[str]:
    """Quais fontes não responderam NESTA rodada (antes de reaproveitar)."""
    fora = set()
    if not any(lt.acumulados for lt in p.leituras):
        fora.add(PLUVIOMETROS)
    if not p.rios:
        fora.add(RIO)
    if p.radar is None:
        fora.add(RADAR)
    # só existe na situação quando há chave da REDEMET; None = respondeu com quadro recente
    if p.situacao_radares.get("REDEMET", None) is not None:
        fora.add(RADAR_RESERVA)
    return fora


@dataclass(frozen=True)
class Mudanca:
    fonte: str
    caiu: bool  # True = avisar que caiu; False = avisar que voltou
    desde: datetime


RIO_PARADO_APOS = timedelta(hours=6)  # leitura idêntica por tanto tempo: sensor pode ter travado


def _leitura_rio(rios: tuple[EstacaoNivelRio, ...]) -> list[float | None]:
    return [r.nivel_m for r in rios]


def atualizar_saude(
    agora: datetime,
    fora: set[str],
    anterior: dict[str, Any] | None,
    rios: tuple[EstacaoNivelRio, ...] = (),
) -> tuple[dict[str, dict[str, Any]], list[Mudanca]]:
    """Novo estado de saúde (vai para o status.json) e o que avisar ao admin.

    Por fonte: `fora_desde` (None se respondeu), `avisado` (admin já sabe) e
    `ultimo_ok` (última rodada em que respondeu). No rio, também `leitura` e
    `igual_desde`: desde quando o nível vem exatamente igual. O Cemaden não diz
    a hora da leitura do rio, então uma leitura que não muda por horas é o único
    sinal de sensor travado (só aparece no painel; não mexe nos avisos).
    `rios`: o que o rio respondeu NESTA rodada (antes de reaproveitar).
    """
    velho = (anterior or {}).get("fontes") or {}
    saude: dict[str, dict[str, Any]] = {}
    mudancas: list[Mudanca] = []
    for fonte in NOMES:
        bruto = velho.get(fonte)
        antes: dict[str, Any] = bruto if isinstance(bruto, dict) else {}
        desde = data_iso(antes.get("fora_desde"))
        avisado = bool(antes.get("avisado"))
        ultimo_ok = data_iso(antes.get("ultimo_ok"))
        if fonte in fora:
            desde = desde or agora
            if not avisado and agora - desde >= AVISAR_ADMIN_APOS:
                mudancas.append(Mudanca(fonte, True, desde))
                avisado = True
            saude[fonte] = {"fora_desde": desde.isoformat(), "avisado": avisado}
        else:
            if avisado and desde:
                mudancas.append(Mudanca(fonte, False, desde))
            saude[fonte] = {"fora_desde": None, "avisado": False}
            ultimo_ok = agora
        saude[fonte]["ultimo_ok"] = ultimo_ok.isoformat() if ultimo_ok else None
    saude[RIO].update(_rio_parado(agora, rios if RIO not in fora else (), velho.get(RIO)))
    return saude, mudancas


def _rio_parado(agora: datetime, rios: tuple[EstacaoNivelRio, ...], antes: Any) -> dict[str, Any]:
    antes = antes if isinstance(antes, dict) else {}
    if not rios:  # sem leitura nova: guarda o que já sabia
        return {"leitura": antes.get("leitura"), "igual_desde": antes.get("igual_desde")}
    leitura = _leitura_rio(rios)
    desde = data_iso(antes.get("igual_desde"))
    if leitura != antes.get("leitura") or desde is None:
        desde = agora
    return {"leitura": leitura, "igual_desde": desde.isoformat()}


def rio_parado_ha(saude: dict[str, dict[str, Any]], agora: datetime) -> timedelta | None:
    """Há quanto tempo o rio repete a mesma leitura, se já passou de RIO_PARADO_APOS."""
    desde = data_iso((saude.get(RIO) or {}).get("igual_desde"))
    if desde is None or agora - desde < RIO_PARADO_APOS:
        return None
    return agora - desde


def fora_desde(saude: dict[str, dict[str, Any]]) -> dict[str, datetime]:
    return {f: d for f, s in saude.items() if (d := data_iso(s.get("fora_desde")))}


def segurar_queda(fora: dict[str, datetime], agora: datetime, perto_do_rio: bool) -> bool:
    """Fonte importante caída há pouco: não baixar o nível (evita "normalizou" falso)."""
    relevantes = (PLUVIOMETROS, RADAR, RIO) if perto_do_rio else (PLUVIOMETROS, RADAR)
    return any(f in fora and agora - fora[f] <= SEGURAR_QUEDA_POR for f in relevantes)


# ---------------- tendência do rio ----------------
#
# O Cemaden manda só o nível de agora. Para saber se o rio está subindo, o
# status.json guarda as leituras das últimas horas ("rio_historico") e a
# subida é medida contra a leitura mais perto de 1 h atrás (entre 40 min e 3 h).

HISTORICO_RIO_POR = timedelta(hours=3)
SUBIDA_JANELA_MIN = timedelta(minutes=40)
SUBIDA_ALVO = timedelta(hours=1)


def _historico_anterior(anterior: dict[str, Any] | None) -> dict[str, list[tuple[datetime, float]]]:
    saida: dict[str, list[tuple[datetime, float]]] = {}
    bruto = (anterior or {}).get("rio_historico")
    if not isinstance(bruto, dict):
        return saida
    for chave, pontos in bruto.items():
        if not isinstance(pontos, list):
            continue
        lista = []
        for ponto in pontos:
            try:
                quando, nivel = data_iso(ponto[0]), float(ponto[1])
            except (TypeError, ValueError, IndexError):
                continue
            if quando is not None:
                lista.append((quando, nivel))
        saida[str(chave)] = lista
    return saida


def tendencia_rio(p: Panorama, anterior: dict[str, Any] | None, leitura_nova: bool) -> tuple[Panorama, dict[str, list[list[Any]]]]:
    """Põe a subida por hora em cada estação do rio e devolve o histórico para o status.json.

    `leitura_nova`: o nível veio do Cemaden nesta rodada (não é último dado bom
    reaproveitado). Leitura reaproveitada não entra no histórico nem ganha tendência.
    """
    historico = _historico_anterior(anterior)
    rios = []
    for r in p.rios:
        chave = str(r.id)
        pontos = [(q, n) for q, n in historico.get(chave, []) if timedelta(0) <= p.agora - q <= HISTORICO_RIO_POR]
        subida = None
        if leitura_nova and r.nivel_m is not None:
            candidatos = [(q, n) for q, n in pontos if SUBIDA_JANELA_MIN <= p.agora - q <= HISTORICO_RIO_POR]
            if candidatos:
                q, n = min(candidatos, key=lambda c: abs((p.agora - c[0]) - SUBIDA_ALVO))
                subida = (r.nivel_m - n) / ((p.agora - q).total_seconds() / 3600)
            pontos.append((p.agora, r.nivel_m))
        historico[chave] = pontos
        rios.append(replace(r, subida_m_h=subida))
    para_status = {k: [[q.isoformat(), n] for q, n in v] for k, v in historico.items() if v}
    return replace(p, rios=tuple(rios)), para_status
