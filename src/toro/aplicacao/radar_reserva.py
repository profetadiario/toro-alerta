"""Dois radares: o principal, uma reserva e a conferência entre eles.

A RainViewer é a principal; a REDEMET (radar da Aeronáutica em Pico do Couto) é
a reserva. Se a principal falha ou fica velha, a reserva assume. Quando as duas
respondem, a segunda serve de conferência: os avisos de radar dizem se ela viu
a mesma chuva (dominio/regras.py), sem nunca segurar um aviso por isso.

Em JF as duas fontes provavelmente vêm do mesmo radar físico; a conferência
protege contra erro de processamento ou de serviço, não contra pane do radar.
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


class RadarComReserva:
    """Fábrica de radar: chamar devolve a fonte a usar; depois, `conferencia()` dá a segunda.

    `situacao`: por fonte tentada, None se respondeu com quadro recente, ou o problema.
    """

    def __init__(
        self,
        fontes: Sequence[tuple[str, Callable[[], FonteRadar]]],
        agora: Callable[[], datetime],
        atraso_max: timedelta = ATRASO_MAX,
    ) -> None:
        if not fontes:
            raise ValueError("RadarComReserva sem fontes")
        self.fontes = list(fontes)
        self.agora = agora
        self.atraso_max = atraso_max
        self.situacao: dict[str, str | None] = {}
        self.nome: str | None = None
        self._prontos: dict[str, FonteRadar] = {}

    def _tentar(self, nome: str, fabrica: Callable[[], FonteRadar]) -> FonteRadar | None:
        """Constrói a fonte e anota a situação; devolve-a se respondeu (mesmo velha)."""
        try:
            radar = fabrica()
        except Exception as e:
            self.situacao[nome] = str(e)
            return None
        self.situacao[nome] = _problema(radar, self.agora(), self.atraso_max)
        if self.situacao[nome] is None:
            self._prontos[nome] = radar
        return radar

    def __call__(self) -> FonteRadar:
        """A primeira fonte com quadro recente; se nenhuma, a primeira que respondeu.

        Se nenhuma respondeu, levanta erro, para a coleta anotar o radar como fora.
        """
        primeira_que_respondeu: tuple[str, FonteRadar] | None = None
        for nome, fabrica in self.fontes:
            radar = self._tentar(nome, fabrica)
            if radar is None:
                continue
            if self.situacao[nome] is None:
                if nome != self.fontes[0][0]:
                    log.warning("radar: usando %s (reserva); %s", nome, self._resumo())
                self.nome = nome
                return radar
            primeira_que_respondeu = primeira_que_respondeu or (nome, radar)
        if primeira_que_respondeu is not None:
            log.warning("radar: nenhuma fonte com quadro recente; usando o que há (%s)", self._resumo())
            self.nome = primeira_que_respondeu[0]
            return primeira_que_respondeu[1]
        log.warning("radar: todas as fontes falharam (%s)", self._resumo())
        raise RuntimeError(f"radar: todas as fontes falharam ({self._resumo()})")

    def conferencia(self) -> tuple[tuple[str, str], FonteRadar] | None:
        """((principal, conferência), radar) quando há uma segunda fonte com quadro recente.

        Chamar depois de usar a fábrica. Também deixa anotada a situação das fontes
        que a escolha da principal não precisou tentar (a reserva fica vigiada sempre).
        """
        if self.nome is None:
            return None
        for nome, fabrica in self.fontes:
            if nome == self.nome:
                continue
            if nome not in self.situacao:
                self._tentar(nome, fabrica)
            radar = self._prontos.get(nome)
            if radar is not None:
                return (self.nome, nome), radar
        return None

    def _resumo(self) -> str:
        return "; ".join(f"{n}: {p}" for n, p in self.situacao.items() if p)
