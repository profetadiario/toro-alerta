"""Coleta as condições do momento uma vez por ciclo e responde por ponto."""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime

from ..dominio.agregacao import acumular_ao_vivo, combinar_pior, estacoes_proximas, guardar_historico
from ..dominio.areas_risco import AreaRisco, areas_no_ponto
from ..dominio.limiares import Limiares
from ..dominio.modelos import (
    CondicoesLocais,
    Coordenada,
    Estacao,
    EstacaoNivelRio,
    LeituraPluviometro,
    PontoAlagamento,
)
from ..portas import FonteNivelRio, FontePluviometros, FonteRadar

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Panorama:
    """Fotografia das fontes num instante."""

    agora: datetime
    leituras: tuple[LeituraPluviometro, ...]
    rios: tuple[EstacaoNivelRio, ...]
    radar: FonteRadar | None
    pontos: tuple[PontoAlagamento, ...]
    falhas: tuple[str, ...]
    areas_risco: tuple[AreaRisco, ...] = ()


def coletar(
    agora: datetime,
    pluviometros: FontePluviometros,
    nivel_rio: FonteNivelRio,
    radar_fabrica: Callable[[], FonteRadar],
    pontos: Sequence[PontoAlagamento],
    paralelismo: int = 6,
    areas_risco: Sequence[AreaRisco] = (),
    historico: Mapping[int, Sequence[tuple[datetime, float]]] | None = None,
) -> Panorama:
    """`historico`: leituras anteriores do total de 24 h ao vivo, por estação (do status.json)."""
    falhas: list[str] = []
    historico = historico or {}

    try:
        estacoes = pluviometros.listar()
    except Exception as e:
        log.exception("lista de pluviômetros indisponível")
        falhas.append(f"pluviometros: {e}")
        estacoes = []

    vivos: dict[int, tuple[datetime, float]] = {}
    ler_vivos = getattr(pluviometros, "ao_vivo", None)
    if callable(ler_vivos):
        try:
            vivos = ler_vivos()
        except Exception as e:  # enfeite: sem ele fica só a hora fechada, como antes
            log.warning("total ao vivo indisponível: %s", e)

    def ler(est: Estacao) -> LeituraPluviometro:
        antes = historico.get(est.id, ())
        vivo = vivos.get(est.id)
        try:
            acum = acumular_ao_vivo(pluviometros.serie_horaria(est.id), vivo, antes)
            if acum is not None and acum.serie_incompleta:
                log.warning("estação %s: série horária com buraco; usando o total de 24 h ao vivo", est.nome)
            return LeituraPluviometro(est, acum, guardar_historico(antes, vivo))
        except Exception as e:
            log.warning("estação %s sem dado: %s", est.nome, e)
            falhas.append(f"estacao {est.id}: {e}")
            return LeituraPluviometro(est, None, guardar_historico(antes, vivo))

    with ThreadPoolExecutor(max_workers=paralelismo) as pool:
        leituras = tuple(pool.map(ler, estacoes))

    try:
        rios = tuple(nivel_rio.listar())
    except Exception as e:
        log.warning("nível do rio indisponível: %s", e)
        falhas.append(f"rio: {e}")
        rios = ()

    try:
        radar = radar_fabrica()
    except Exception as e:
        log.warning("radar indisponível: %s", e)
        falhas.append(f"radar: {e}")
        radar = None

    return Panorama(agora, leituras, rios, radar, tuple(pontos), tuple(falhas), tuple(areas_risco))


def condicoes_no_ponto(p: Panorama, ponto: Coordenada, perto_do_rio: bool, lim: Limiares) -> CondicoesLocais:
    vizinhas = estacoes_proximas(ponto, p.leituras, p.agora, lim.pluviometro_raio_km, lim.dados_velhos_min)
    chuva = combinar_pior(lt.acumulados for lt in vizinhas if lt.acumulados)

    radar_local = radar_aprox = previsao = None
    if p.radar is not None:
        try:
            radar_local = p.radar.amostrar(ponto, lim.radar_raio_local_km, lim.radar_dbz_forte)
            radar_aprox = p.radar.amostrar(ponto, lim.radar_raio_aproximacao_km, lim.radar_dbz_forte)
        except Exception as e:
            log.warning("falha ao amostrar radar: %s", e)
        try:
            previsao = p.radar.previsao(ponto, lim.radar_dbz_moderada, lim.radar_raio_aproximacao_km)
        except Exception as e:  # estimativa é enfeite: se falhar, o aviso sai sem ela
            log.warning("falha ao estimar movimento da chuva: %s", e)

    rio = None
    if perto_do_rio and p.rios:
        rio = min(p.rios, key=lambda r: ponto.distancia_km(r.posicao))

    pontos = tuple(
        sorted(
            (pt for pt in p.pontos if ponto.distancia_km(pt.posicao) <= lim.pontos_alagamento_raio_km),
            key=lambda pt: -len(pt.datas),
        )
    )
    return CondicoesLocais(
        chuva=chuva,
        estacoes_usadas=tuple(lt.estacao.nome for lt in vizinhas),
        radar_local=radar_local,
        radar_aproximacao=radar_aprox,
        rio=rio,
        pontos_proximos=pontos,
        areas_risco=areas_no_ponto(ponto, p.areas_risco, margem_blocos_km=lim.queda_blocos_margem_m / 1000),
        previsao=previsao,
    )
