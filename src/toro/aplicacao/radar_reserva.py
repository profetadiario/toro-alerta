"""Radar com reserva: se a fonte principal falhar ou estiver velha, usa a próxima.

A RainViewer é a principal; a REDEMET (radar da Aeronáutica em Pico do Couto) é
a reserva. As duas mostram, em JF, o mesmo radar físico: a reserva protege
contra queda ou mudança do serviço, não contra pane do radar.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta

from ..portas import FonteRadar

log = logging.getLogger(__name__)

# Quadro mais velho que isso não serve: a chuva já andou 30 km ou mais.
ATRASO_MAX = timedelta(minutes=45)


def _problema(radar: FonteRadar, agora: datetime, atraso_max: timedelta) -> str | None:
    horario = radar.horario
    if horario is None:
        return "sem quadros"
    if agora - horario > atraso_max:
        return f"quadro de {horario:%H:%M} UTC, velho demais"
    return None


def radar_com_reserva(
    fontes: Sequence[tuple[str, Callable[[], FonteRadar]]],
    agora: Callable[[], datetime],
    atraso_max: timedelta = ATRASO_MAX,
) -> Callable[[], FonteRadar]:
    """Fábrica que devolve a primeira fonte que responde com quadro recente.

    Se nenhuma serve, devolve a menos ruim que ao menos respondeu (um quadro velho
    ainda é melhor que nada; o radar já "adianta" a chuva pelo atraso). Se nenhuma
    respondeu, levanta o erro da principal, para a coleta anotar o radar como fora.
    """

    def fabricar() -> FonteRadar:
        erros: list[str] = []
        primeira_que_respondeu: FonteRadar | None = None
        primeiro_erro: Exception | None = None
        for nome, fabrica in fontes:
            try:
                radar = fabrica()
            except Exception as e:
                erros.append(f"{nome}: {e}")
                primeiro_erro = primeiro_erro or e
                continue
            problema = _problema(radar, agora(), atraso_max)
            if problema is None:
                if erros:
                    log.warning("radar: usando %s (reserva); %s", nome, "; ".join(erros))
                return radar
            erros.append(f"{nome}: {problema}")
            primeira_que_respondeu = primeira_que_respondeu or radar
        if primeira_que_respondeu is not None:
            log.warning("radar: nenhuma fonte com quadro recente; usando o que há (%s)", "; ".join(erros))
            return primeira_que_respondeu
        assert primeiro_erro is not None, "radar_com_reserva sem fontes"
        log.warning("radar: todas as fontes falharam (%s)", "; ".join(erros))
        raise primeiro_erro

    return fabricar
