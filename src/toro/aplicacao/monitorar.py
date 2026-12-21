"""Caso de uso: ciclo de monitoramento.

Para cada local de cada inscrito ativo: avalia o risco, consulta a política de
notificação e envia o aviso se for o caso. Também produz um resumo público
(sem dados pessoais) para o painel.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from ..apresentacao import mensagens as txt
from ..dominio import politica, regras
from ..dominio.limiares import Limiares
from ..dominio.modelos import Avaliacao, Local, ModoAviso
from ..dominio.politica import TipoAviso
from ..portas import CanalMensagens, Instantaneo, MensagemSaida, chave_aviso
from . import fontes
from .coleta import Panorama, condicoes_no_ponto

log = logging.getLogger(__name__)


@dataclass
class Relatorio:
    locais_avaliados: int = 0
    avisos_enviados: int = 0
    falhas_envio: int = 0
    por_nivel: dict[str, int] = field(default_factory=dict)
    nivel_max: int = 0
    # para o painel do admin (fora do repr: têm local e coordenada, não podem ir para o log)
    avaliacoes: list[tuple[str, Avaliacao]] = field(default_factory=list, repr=False)
    enviados: list[tuple[str, Avaliacao, TipoAviso, ModoAviso]] = field(default_factory=list, repr=False)


def avaliar_local(p: Panorama, local: Local, lim: Limiares) -> Avaliacao:
    return regras.avaliar(local, condicoes_no_ponto(p, local.posicao, local.perto_do_rio, lim), lim)


def _registrar_queda_blocos(av: Avaliacao, tipo: TipoAviso, p: Panorama) -> None:
    """Uma linha por aviso de encosta de blocos, para calibrar os limites depois.

    Sem dados pessoais: só a área (pública, da Defesa Civil), o nível e a chuva.
    """
    m = next((m for m in av.motivos if "queda_blocos" in m.valores), None)
    if m is None:
        return
    log.warning(
        "DISPARO QUEDA DE BLOCOS em=%s tipo=%s nivel=%s 1h=%.1f 24h=%.1f 72h=%.1f estacoes=%s",
        p.agora.isoformat(timespec="minutes"),
        tipo.value,
        av.nivel.name,
        float(m.valores["mm_1h"]),
        float(m.valores["mm_24h"]),
        float(m.valores["mm_72h"]),
        ",".join(av.condicoes.estacoes_usadas),
    )


def ciclo(
    p: Panorama,
    dados: Instantaneo,
    canais: dict[str, CanalMensagens],
    lim: Limiares,
    fora: dict[str, datetime] | None = None,
    nota: str = "",
) -> Relatorio:
    """Avalia e avisa cada lugar.

    `fora`: fontes fora do ar e desde quando (ver aplicacao/fontes.py); com fonte
    importante caída há pouco, o nível não baixa (nada de "normalizou" falso).
    `nota`: texto curto acrescentado aos avisos (ex.: "usando só o radar").
    """
    rel = Relatorio()
    sem_pluviometros = not any(lt.acumulados for lt in p.leituras)
    for inscrito in list(dados.inscritos.values()):
        if not inscrito.ativo:
            continue
        canal = canais.get(inscrito.canal)
        for local in inscrito.locais:
            av = avaliar_local(p, local, lim)
            rel.locais_avaliados += 1
            nome = av.nivel.name.lower()
            rel.por_nivel[nome] = rel.por_nivel.get(nome, 0) + 1
            rel.nivel_max = max(rel.nivel_max, int(av.nivel))

            chave = chave_aviso(inscrito.id, local.id)
            rel.avaliacoes.append((chave, av))
            anterior = dados.avisos.get(chave, politica.EstadoAviso())
            segurar = fontes.segurar_queda(fora, p.agora, local.perto_do_rio) if fora is not None else sem_pluviometros
            if (segurar or sem_pluviometros) and av.nivel < anterior.nivel:
                continue
            decisao = politica.decidir(anterior, av.nivel, p.agora, lim.repetir_alerta_apos_h, timedelta(minutes=lim.normalizou_apos_min))
            if decisao.avisar and decisao.tipo is not None:
                if canal is None:
                    log.error("canal %s não configurado", inscrito.canal)
                    continue
                ok = canal.enviar(MensagemSaida(inscrito.destino, txt.aviso(av, decisao.tipo, inscrito.modo) + nota))
                if not ok:
                    rel.falhas_envio += 1
                    continue  # não grava o estado: tenta de novo no próximo ciclo
                rel.avisos_enviados += 1
                _registrar_queda_blocos(av, decisao.tipo, p)
                rel.enviados.append((chave, av, decisao.tipo, inscrito.modo))
            dados.avisos[chave] = decisao.novo_estado
    return rel


def resumo_publico(
    p: Panorama,
    saude: dict[str, dict[str, Any]] | None = None,
    rio_medido_em: datetime | None = None,
    rio_historico: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Situação da cidade, sem nenhum dado de inscritos.

    Também serve de memória do último dado bom de cada fonte (aplicacao/fontes.py).
    """
    return {
        "gerado_em": p.agora.isoformat(),
        "fontes": saude or {},
        "rio_medido_em": rio_medido_em.isoformat() if rio_medido_em else None,
        "radar_em": p.radar.horario.isoformat() if p.radar and p.radar.horario else None,
        "falhas": list(p.falhas),
        "pluviometros": [
            {
                "id": lt.estacao.id,
                "nome": lt.estacao.nome,
                "lat": lt.estacao.posicao.lat,
                "lon": lt.estacao.posicao.lon,
                **(
                    {
                        "ultimo_dado": lt.acumulados.ultimo_dado.isoformat(),
                        "mm_1h": lt.acumulados.mm_1h,
                        "mm_3h": lt.acumulados.mm_3h,
                        "mm_24h": lt.acumulados.mm_24h,
                        "mm_72h": lt.acumulados.mm_72h,
                        "mm_7d": lt.acumulados.mm_7d,
                        **({"serie_incompleta": True} if lt.acumulados.serie_incompleta else {}),
                    }
                    if lt.acumulados
                    else {}
                ),
                **({"total_24h_ao_vivo": [[t.isoformat(), mm] for t, mm in lt.historico_24h]} if lt.historico_24h else {}),
            }
            for lt in p.leituras
        ],
        "rios": [
            {
                "id": r.id,
                "nome": r.nome,
                "lat": r.posicao.lat,
                "lon": r.posicao.lon,
                "nivel_m": r.nivel_m,
                "cota_atencao_m": r.cota_atencao_m,
                "cota_alerta_m": r.cota_alerta_m,
                "cota_transbordamento_m": r.cota_transbordamento_m,
                "subida_m_h": round(r.subida_m_h, 3) if r.subida_m_h is not None else None,
            }
            for r in p.rios
        ],
        "rio_historico": rio_historico or {},
    }
