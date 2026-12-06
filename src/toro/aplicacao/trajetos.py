"""Caso de uso: "vai chover no meu trajeto?".

Junta três coisas para um trajeto cadastrado:
1. previsão por hora (Open-Meteo) nos pontos da rota, nas janelas da viagem
   (horários de ida/volta cadastrados, ou "saindo agora");
2. a situação de agora ao longo do caminho (as mesmas regras dos alertas:
   pluviômetros, radar, rio), para não dizer "sem chuva prevista" no meio de um temporal;
3. pontos que já alagaram perto da rota.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import tzinfo

from ..dominio.agregacao import distancia_ate_linha_km
from ..dominio.modelos import Avaliacao, Coordenada, Local, NivelRisco, PontoAlagamento, Trajeto
from ..dominio.trajetos import ChuvaNaJanela, RespostaTrajeto, chuva_na_janela, janelas_da_viagem, pontos_no_caminho
from ..portas import FontePrevisao, Relogio

log = logging.getLogger(__name__)


class ConsultorTrajetos:
    def __init__(
        self,
        previsao: FontePrevisao,
        relogio: Relogio,
        fuso: tzinfo,
        avaliar_locais: Callable[[Sequence[Local]], list[Avaliacao]] | None = None,
        pontos_alagamento: Sequence[PontoAlagamento] = (),
        rio: Sequence[Coordenada] = (),
        distancia_rio_km: float = 0.5,
    ) -> None:
        self.previsao = previsao
        self.relogio = relogio
        self.fuso = fuso
        self.avaliar_locais = avaliar_locais
        self.pontos_alagamento = list(pontos_alagamento)
        self.rio = list(rio)
        self.distancia_rio_km = distancia_rio_km

    def consultar(self, trajeto: Trajeto) -> RespostaTrajeto:
        agora = self.relogio.agora().astimezone(self.fuso)
        janelas = janelas_da_viagem(trajeto, agora)
        chuvas: tuple[ChuvaNaJanela, ...] = ()
        falhou = False
        try:
            series = self.previsao.chuva_por_hora(trajeto.rota)
            chuvas = tuple(self._no_fuso(chuva_na_janela(series, j)) for j in janelas)
        except Exception as e:
            log.warning("previsão indisponível: %s", e)
            falhou = True
        return RespostaTrajeto(
            trajeto,
            agora,
            chuvas,
            falhou,
            self._situacao_atual(trajeto),
            tuple(pontos_no_caminho(trajeto.rota, self.pontos_alagamento)),
        )

    def _no_fuso(self, c: ChuvaNaJanela) -> ChuvaNaJanela:
        return replace(c, pico=c.pico.astimezone(self.fuso)) if c.pico else c

    def _perto_do_rio(self, p: Coordenada) -> bool:
        return bool(self.rio) and distancia_ate_linha_km(p, self.rio) <= self.distancia_rio_km

    def _situacao_atual(self, trajeto: Trajeto) -> Avaliacao | None:
        if self.avaliar_locais is None:
            return None
        locais = [Local(f"p{i}", f"{trajeto.rotulo[:26]} #{i}", p, self._perto_do_rio(p)) for i, p in enumerate(trajeto.rota)]
        try:
            avaliacoes = self.avaliar_locais(locais)
        except Exception as e:
            log.warning("não consegui avaliar o caminho agora: %s", e)
            return None
        pior = max(avaliacoes, key=lambda a: a.nivel, default=None)
        return pior if pior is not None and pior.nivel > NivelRisco.NORMAL else None
