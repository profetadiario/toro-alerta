"""Política de notificação: quando avisar, sem spam.

- avisa quando o nível SOBE;
- repete um alerta/perigo que continua ativo depois de N horas;
- avisa quando NORMALIZA depois de um alerta ou perigo, mas só depois de o nível
  ficar normal por um tempo (`confirmar_normal`): o pluviômetro chega com até 1 h
  de atraso e o radar às vezes "perde" o núcleo no meio do temporal;
- descidas intermediárias (perigo -> alerta) só atualizam o estado.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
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
    # desde quando o nível medido está normal enquanto o aviso ainda é alerta/perigo
    normal_desde: datetime | None = None


@dataclass(frozen=True, slots=True)
class Decisao:
    avisar: bool
    tipo: TipoAviso | None
    novo_estado: EstadoAviso


def decidir(
    anterior: EstadoAviso,
    nivel: N,
    agora: datetime,
    repetir_apos_h: float,
    confirmar_normal: timedelta = timedelta(0),
) -> Decisao:
    if nivel > anterior.nivel:
        return Decisao(True, TipoAviso.SUBIU, EstadoAviso(nivel, agora))

    if nivel == N.NORMAL and anterior.nivel >= N.ALERTA:
        desde = anterior.normal_desde or agora
        if agora - desde >= confirmar_normal:
            return Decisao(True, TipoAviso.NORMALIZOU, EstadoAviso(N.NORMAL, agora))
        # ainda confirmando: segura o alerta (se voltar a subir, nada de aviso repetido)
        return Decisao(False, None, replace(anterior, normal_desde=desde))

    anterior = replace(anterior, normal_desde=None)  # voltou a ter risco: zera a confirmação

    if nivel == anterior.nivel and nivel >= N.ALERTA and anterior.enviado_em is not None:
        if agora - anterior.enviado_em >= timedelta(hours=repetir_apos_h):
            return Decisao(True, TipoAviso.CONTINUA, EstadoAviso(nivel, agora))
        return Decisao(False, None, anterior)

    if nivel < anterior.nivel:
        return Decisao(False, None, EstadoAviso(nivel, anterior.enviado_em))

    return Decisao(False, None, anterior)
