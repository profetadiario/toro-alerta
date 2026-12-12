"""Quem mora perto de cada encosta de queda de blocos, para o worker avisar /queda na hora.

O Python é quem conhece os cadastros (estado cifrado); o worker do Cloudflare
recebe a mensagem /queda antes de todo mundo. Para o aviso sair em segundos, e não
no próximo ciclo do GitHub Actions, mandamos ao worker, a cada rodada, a lista de
destinos por encosta. Vai TODO mundo com lugar no raio (não só quem aceitou os
avisos de chuva da encosta): queda relatada é PERIGO para todos.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any

from ..dominio.areas_risco import AreaRisco, areas_no_ponto
from ..portas import Instantaneo


def encostas_do_ponto(pos: Any, areas: Sequence[AreaRisco], margem_km: float) -> set[str]:
    return {a.id for a in areas_no_ponto(pos, tuple(areas), margem_blocos_km=margem_km) if a.queda_de_blocos}


def destinos_encostas(dados: Instantaneo, areas: Sequence[AreaRisco], margem_km: float, canal: str, agora: datetime) -> dict[str, Any]:
    """{"gerado_em", "destinos": [{"chat_id", "rotulo", "encostas": [...]}, ...]} (um item por pessoa)."""
    blocos = [a for a in areas if a.queda_de_blocos]
    destinos = []
    for insc in dados.inscritos.values():
        if not insc.ativo or insc.canal != canal or not blocos:
            continue
        encostas: set[str] = set()
        rotulo = ""
        for loc in insc.locais:
            achadas = encostas_do_ponto(loc.posicao, blocos, margem_km)
            if achadas and not encostas:
                rotulo = loc.rotulo
            encostas |= achadas
        if not encostas:
            continue
        try:
            chat_id: int | str = int(insc.destino)
        except ValueError:
            chat_id = insc.destino
        destinos.append({"chat_id": chat_id, "rotulo": rotulo, "encostas": sorted(encostas)})
    return {"gerado_em": agora.isoformat(), "destinos": destinos}
