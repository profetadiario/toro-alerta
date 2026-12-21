"""Relato para o vigia (cron do worker): o quanto a cidade precisa ser vigiada.

Depois de cada rodada, o Python resume a situação em algo pequeno e SEM dados
pessoais, para o worker decidir de quanto em quanto tempo acordar o Actions:

    sinal   "forte" | "chuva" | "seco"  (cidade toda: pluviômetros, radar, rio)
    nivel   maior nível de risco entre os locais inscritos (0 a 3)
    estacoes ids dos pluviômetros da cidade, que o worker consulta sozinho
"""

from __future__ import annotations

import logging
from typing import Any

from ..dominio.limiares import Limiares
from ..dominio.modelos import Coordenada
from .coleta import Panorama

log = logging.getLogger(__name__)

CHUVA_FORTE_1H_MM = 5.0  # bem abaixo do alerta (15 mm/h): vigia de perto antes de apertar
# O vigia olha bem além do raio dos avisos: chuva a 25 km da cidade já pede rodadas
# mais frequentes, senão ela chega durante um intervalo de 3 h.
RADAR_ALEM_DA_CIDADE_KM = 25.0


def sinal_da_cidade(p: Panorama, centro: Coordenada, raio_cidade_km: float, lim: Limiares) -> str:
    recentes = [lt.acumulados.mm_1h for lt in p.leituras if lt.acumulados and lt.recente(p.agora, lim.dados_velhos_min)]
    maior_1h = max(recentes, default=0.0)

    dbz = None
    if p.radar is not None:
        try:
            dbz = p.radar.amostrar(centro, raio_cidade_km + RADAR_ALEM_DA_CIDADE_KM, lim.radar_dbz_forte).dbz_max
        except Exception as e:
            log.warning("radar da cidade indisponível para o vigia: %s", e)

    def acima(nivel: float | None, cota: float | None) -> bool:
        return nivel is not None and cota is not None and nivel >= cota

    # rio parado acima da cota passa dias assim: vigia a cada 15 min ("chuva");
    # subindo rápido ou na cota de transbordamento, a cada 5 min ("forte")
    rio_forte = any(
        acima(r.nivel_m, r.cota_transbordamento_m)
        or (acima(r.nivel_m, r.cota_atencao_m) and r.subida_m_h is not None and r.subida_m_h >= lim.rio_subida_alerta_m_h)
        for r in p.rios
    )
    rio_alto = any(acima(r.nivel_m, r.cota_alerta_m) for r in p.rios)

    if maior_1h >= CHUVA_FORTE_1H_MM or (dbz is not None and dbz >= lim.radar_dbz_forte) or rio_forte:
        return "forte"
    if maior_1h > 0 or (dbz is not None and dbz >= lim.radar_dbz_moderada) or rio_alto:
        return "chuva"
    if not recentes:
        # Cemaden fora do ar não é tempo seco: sem pluviômetro, vigia a cada 15 min
        return "chuva"
    return "seco"


def montar_relato(
    p: Panorama,
    nivel_max: int,
    centro: Coordenada,
    raio_cidade_km: float,
    lim: Limiares,
    fontes_fora: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    sinal = sinal_da_cidade(p, centro, raio_cidade_km, lim)
    if sinal == "seco" and fontes_fora & {"pluviometros", "radar"}:
        sinal = "chuva"  # fonte caída (mesmo com o último dado bom em uso): vigia de perto
    return {
        "sinal": sinal,
        "nivel": max(0, min(3, int(nivel_max))),
        "estacoes": sorted({lt.estacao.id for lt in p.leituras})[:40],
    }
