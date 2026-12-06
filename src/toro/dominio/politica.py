"""Política de notificação: quando avisar, sem spam.

- avisa quando o nível SOBE;
- repete um alerta/perigo que continua ativo depois de N horas;
- avisa quando NORMALIZA depois de um alerta ou perigo;
- descidas intermediárias (perigo -> alerta) só atualizam o estado.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from .modelos import NivelRisco as N


class TipoAviso(StrEnum):
    SUBIU = "subiu"
    CONTINUA = "continua"
    NORMALIZOU = "normalizou"


@dataclass(frozen=True, slots=True)
class EstadoAviso:
    nivel: N = N.NORMAL
    enviado_em: datetime | None = None


@dataclass(frozen=True, slots=True)
class Decisao:
    avisar: bool
    tipo: TipoAviso | None
    novo_estado: EstadoAviso


def decidir(anterior: EstadoAviso, nivel: N, agora: datetime, repetir_apos_h: float) -> Decisao:
    if nivel > anterior.nivel:
        return Decisao(True, TipoAviso.SUBIU, EstadoAviso(nivel, agora))

    if nivel == anterior.nivel and nivel >= N.ALERTA and anterior.enviado_em is not None:
        if agora - anterior.enviado_em >= timedelta(hours=repetir_apos_h):
            return Decisao(True, TipoAviso.CONTINUA, EstadoAviso(nivel, agora))
        return Decisao(False, None, anterior)

    if nivel == N.NORMAL and anterior.nivel >= N.ALERTA:
        return Decisao(True, TipoAviso.NORMALIZOU, EstadoAviso(N.NORMAL, agora))

    if nivel < anterior.nivel:
        return Decisao(False, None, EstadoAviso(nivel, anterior.enviado_em))

    return Decisao(False, None, anterior)
