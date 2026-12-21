"""Painel do admin: fotografia de uma rodada, SEM dados pessoais.

Vai para o worker (POST /painel) depois de cada rodada; o worker guarda e
mostra no Mini App do Telegram só para o admin. Mesmo assim, nada aqui
identifica alguém:

- nada de chat_id, nome, CEP, endereço, coordenada ou nome que a pessoa deu
  ao lugar;
- cada local aparece por um apelido curto (ex.: "#3fa2"), um HMAC da chave
  interna com um segredo derivado do token do bot: estável entre rodadas
  (dá para acompanhar o mesmo local) mas impossível de reverter sem o token;
- para dar uma ideia de onde fica, vai o nome do pluviômetro do Cemaden mais
  próximo, que é público.
"""

from __future__ import annotations

import hashlib
import hmac
import html
import re
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from ..apresentacao import mensagens as txt
from ..dominio.limiares import Limiares
from ..dominio.modelos import Avaliacao, Coordenada, ModoAviso
from ..dominio.politica import TipoAviso
from ..portas import Instantaneo
from . import fontes
from .coleta import Panorama
from .monitorar import Relatorio

MAX_LOCAIS = 80
MAX_PLUVIOMETROS = 8
MAX_FALHAS = 5
MAX_MAPA = 200
MAX_DIVERGENCIAS = 8
_TAG = re.compile(r"<[^>]+>")


def apelidador(segredo: str) -> Callable[[str], str]:
    """chave interna (inscrito|local) -> "#a1b2" (irreversível sem o segredo)."""
    chave = segredo.encode()

    def apelido(interna: str) -> str:
        return "#" + hmac.new(chave, interna.encode(), hashlib.sha256).hexdigest()[:4]

    return apelido


def _texto(m: Any) -> str:
    return html.unescape(_TAG.sub("", txt.texto_motivo(m)))


def _num(v: float | None, casas: int = 1) -> float | None:
    return None if v is None else round(float(v), casas)


def _local(apelido: str, av: Avaliacao) -> dict[str, Any]:
    c = av.condicoes
    chuva = c.chuva
    radar = c.radar_local
    conf = c.conferencia_local
    return {
        "apelido": apelido,
        "nivel": int(av.nivel),
        "perto_do_rio": av.local.perto_do_rio,
        "referencia": c.estacoes_usadas[0] if c.estacoes_usadas else None,
        "mm_1h": _num(chuva.mm_1h) if chuva else None,
        "mm_72h": _num(chuva.mm_72h) if chuva else None,
        "dbz": radar.dbz_max if radar else None,
        "dbz_conferencia": conf.dbz_max if conf else None,
        # aviso de radar conferido pelo segundo radar: True (viu), False (não viu), None (sem conferência)
        "radar_confirmado": txt.radar_confirmado(av),
        "rio_m": _num(c.rio.nivel_m, 2) if c.rio else None,
        "motivos": [{"codigo": m.codigo.value, "nivel": int(m.nivel), "texto": _texto(m)} for m in av.motivos],
    }


def _replica(apelido: str, av: Avaliacao, tipo: TipoAviso, modo: ModoAviso) -> str:
    """O aviso exatamente como saiu no Telegram, só trocando o nome do lugar pelo apelido."""
    return txt.aviso(replace(av, local=replace(av.local, rotulo=apelido)), tipo, modo)


def _cidade(p: Panorama, centro: Coordenada, raio_km: float, lim: Limiares, sinal: str | None) -> dict[str, Any]:
    frescas = [lt for lt in p.leituras if lt.acumulados and lt.recente(p.agora, lim.dados_velhos_min)]
    ordem = sorted(frescas, key=lambda lt: -lt.acumulados.mm_1h if lt.acumulados else 0)
    dbz = None
    if p.radar is not None:
        try:
            dbz = p.radar.amostrar(centro, raio_km, lim.radar_dbz_forte).dbz_max
        except Exception:
            dbz = None
    return {
        "sinal": sinal,
        "centro": {"lat": centro.lat, "lon": centro.lon},
        "radar_em": p.radar.horario.isoformat() if p.radar is not None and p.radar.horario else None,
        "radar_dbz_max": dbz,
        "radar_raio_km": raio_km,
        "pluviometros_total": len(p.leituras),
        "pluviometros_respondendo": len(frescas),
        "pluviometros": [
            {
                "nome": lt.estacao.nome,
                "mm_1h": _num(lt.acumulados.mm_1h),
                "mm_24h": _num(lt.acumulados.mm_24h),
                "mm_72h": _num(lt.acumulados.mm_72h),
            }
            for lt in ordem[:MAX_PLUVIOMETROS]
            if lt.acumulados
        ],
        # todos os pluviômetros, com posição, para o mapa da sala de situação (dado público do Cemaden)
        "mapa_pluviometros": [
            {
                "nome": lt.estacao.nome,
                "lat": round(lt.estacao.posicao.lat, 5),
                "lon": round(lt.estacao.posicao.lon, 5),
                "mm_1h": _num(lt.acumulados.mm_1h) if lt.acumulados else None,
                "mm_24h": _num(lt.acumulados.mm_24h) if lt.acumulados else None,
                "fresco": lt in frescas,
            }
            for lt in p.leituras[:MAX_MAPA]
        ],
        "rios": [
            {
                "nome": r.nome,
                "lat": round(r.posicao.lat, 5),
                "lon": round(r.posicao.lon, 5),
                "nivel_m": _num(r.nivel_m, 2),
                "atencao_m": r.cota_atencao_m,
                "alerta_m": r.cota_alerta_m,
                "transbordamento_m": r.cota_transbordamento_m,
            }
            for r in p.rios
        ],
        "falhas": len(p.falhas),
        # só o tipo da falha ("radar", "rio", "estacao 123"), sem a mensagem inteira
        "falhas_exemplos": [f.split(":", 1)[0][:40] for f in p.falhas[:MAX_FALHAS]],
    }


def _fontes(p: Panorama, saude: dict[str, dict[str, Any]], lim: Limiares) -> dict[str, Any]:
    """Uma linha por fornecedor de dados, para o semáforo do painel (só horários e contagens)."""
    frescas = [lt for lt in p.leituras if lt.acumulados and lt.recente(p.agora, lim.dados_velhos_min)]
    ultimo_pluvio = max((lt.acumulados.ultimo_dado for lt in frescas if lt.acumulados), default=None)
    parado = fontes.rio_parado_ha(saude, p.agora)

    def base(nome: str) -> dict[str, Any]:
        s = saude.get(nome) or {}
        return {"fora_desde": s.get("fora_desde"), "ultimo_ok": s.get("ultimo_ok")}

    return {
        fontes.PLUVIOMETROS: {
            **base(fontes.PLUVIOMETROS),
            "dado_em": ultimo_pluvio.isoformat() if ultimo_pluvio else None,
            "respondendo": len(frescas),
            "total": len(p.leituras),
        },
        fontes.RIO: {
            **base(fontes.RIO),
            "igual_desde": (saude.get(fontes.RIO) or {}).get("igual_desde"),
            "parado_h": round(parado.total_seconds() / 3600, 1) if parado else None,
        },
        fontes.RADAR: {
            **base(fontes.RADAR),
            "dado_em": p.radar.horario.isoformat() if p.radar is not None and p.radar.horario else None,
            "usando": p.radares[0] if p.radares else None,
        },
        **({fontes.RADAR_RESERVA: _reserva(p, base(fontes.RADAR_RESERVA))} if "REDEMET" in p.situacao_radares else {}),
    }


def _reserva(p: Panorama, base: dict[str, Any]) -> dict[str, Any]:
    """REDEMET: vigiada a cada rodada (é a conferência), para não quebrar sem ninguém ver."""
    quadro = None
    if p.radar_conferencia is not None and p.radares[1:] == ("REDEMET",):
        quadro = p.radar_conferencia.horario
    elif p.radar is not None and p.situacao_radares.get("RainViewer") is not None:
        quadro = p.radar.horario  # a reserva assumiu como principal
    return {**base, "dado_em": quadro.isoformat() if quadro else None, "problema": (p.situacao_radares.get("REDEMET") or "")[:80] or None}


def _cor(dbz: int | None, lim: Limiares) -> int:
    """0 fraca ou nada, 1 moderada, 2 forte."""
    if dbz is None:
        return 0
    return 2 if dbz >= lim.radar_dbz_forte else 1 if dbz >= lim.radar_dbz_moderada else 0


def comparar_radares(p: Panorama, lim: Limiares, centro: Coordenada) -> dict[str, Any] | None:
    """Os dois radares nos pontos públicos que já alagaram (e no centro): onde discordam.

    Discordar = um vê chuva moderada/forte e o outro não, com diferença maior que a folga.
    Só pontos públicos (lista de alagamentos da cidade), nunca o local de alguém.
    """
    if p.radar is None or p.radar_conferencia is None or len(p.radares) < 2:
        return None
    a_nome, b_nome = p.radares[0], p.radares[1]
    lugares = [("Centro", centro), *((pt.nome, pt.posicao) for pt in p.pontos)]
    divergencias: list[dict[str, Any]] = []
    com_chuva = 0
    for nome, pos in lugares:
        try:
            a = p.radar.amostrar(pos, lim.radar_raio_local_km, lim.radar_dbz_forte).dbz_max
            b = p.radar_conferencia.amostrar(pos, lim.radar_raio_local_km, lim.radar_dbz_forte).dbz_max
        except Exception:
            continue
        ca, cb = _cor(a, lim), _cor(b, lim)
        if ca or cb:
            com_chuva += 1
        if ca != cb and abs((a or 0) - (b or 0)) > lim.radar_conferencia_folga_dbz:
            divergencias.append({"ponto": nome, a_nome: a, b_nome: b})
    quadros = {a_nome: p.radar.horario, b_nome: p.radar_conferencia.horario}
    return {
        "principal": a_nome,
        "conferencia": b_nome,
        "quadros": {k: v.isoformat() if v else None for k, v in quadros.items()},
        "pontos": len(lugares),
        "com_chuva": com_chuva,
        "divergem": len(divergencias),
        "divergencias": divergencias[:MAX_DIVERGENCIAS],
    }


def montar_painel(
    p: Panorama,
    dados: Instantaneo,
    rel: Relatorio,
    lim: Limiares,
    centro: Coordenada,
    raio_cidade_km: float,
    apelido: Callable[[str], str],
    sinal: str | None = None,
    saude: dict[str, dict[str, Any]] | None = None,
    rodada: dict[str, Any] | None = None,
    servicos: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """`saude`: saúde das fontes (aplicacao/fontes.py); `rodada`: duração e erros da rodada."""
    inscritos = list(dados.inscritos.values())
    ativos = [i for i in inscritos if i.ativo]
    locais = sorted((_local(apelido(ch), av) for ch, av in rel.avaliacoes), key=lambda d: (-d["nivel"], d["apelido"]))
    return {
        "gerado_em": p.agora.isoformat(),
        "ciclo": {
            "locais_avaliados": rel.locais_avaliados,
            "avisos_enviados": rel.avisos_enviados,
            "falhas_envio": rel.falhas_envio,
            "por_nivel": dict(rel.por_nivel),
            "nivel_max": rel.nivel_max,
        },
        "usuarios": {
            "inscritos": len(inscritos),
            "ativos": len(ativos),
            "com_local": sum(1 for i in ativos if i.locais),
            "locais": sum(len(i.locais) for i in ativos),
            "trajetos": sum(len(i.trajetos) for i in ativos),
            "modo_detalhado": sum(1 for i in ativos if i.modo.value == "detalhado"),
            "em_conversa": sum(1 for c in dados.conversas.values() if c.etapa != "ociosa"),
        },
        "cidade": _cidade(p, centro, raio_cidade_km, lim, sinal),
        "fontes": _fontes(p, saude or {}, lim),
        "radares": comparar_radares(p, lim, centro),
        "rodada": {k: v for k, v in (rodada or {}).items() if k in ("duracao_s", "bot_com_erro")},
        "servicos": servicos or [],
        "locais": locais[:MAX_LOCAIS],
        "avisos": [
            {
                "em": p.agora.isoformat(),
                "tipo": tipo.value,
                "modo": modo.value,
                "texto": _replica(apelido(ch), av, tipo, modo),
                **_local(apelido(ch), av),
            }
            for ch, av, tipo, modo in rel.enviados
        ],
    }
