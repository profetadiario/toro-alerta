"""Vigia do vigia: o GitHub confere se o worker do Cloudflare está de pé.

O worker vigia o GitHub (se o monitor para, o admin recebe Telegram). Mas se o
próprio worker parar, ou o cron dele, ninguém acorda o monitor e ninguém
percebe. Então um workflow do GitHub (vigia-do-vigia.yml), de poucas em poucas
horas, lê o GET /saude do worker e o getWebhookInfo do Telegram e julga aqui.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

VIGIA_PARADO_APOS = timedelta(minutes=30)  # o cron roda a cada 5 min
ERRO_ENTREGA_RECENTE = timedelta(hours=1)
PENDENTES_DEMAIS = 20


def _data(texto: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(texto))
    except ValueError:
        return None
    return d if d.tzinfo else None


def _ha(delta: timedelta) -> str:
    minutos = int(delta.total_seconds() // 60)
    return f"{minutos} min" if minutos < 120 else f"{minutos // 60} h"


def problemas(agora: datetime, saude: dict[str, Any] | None, erro_saude: str | None, webhook: dict[str, Any]) -> list[str]:
    """Lista de problemas (texto curto, para o admin). Vazia = tudo certo.

    `saude`: resposta do GET /saude do worker (None se não respondeu);
    `erro_saude`: por que não respondeu (None com saude None = não deu para
    checar, ex.: worker antigo sem a rota); `webhook`: getWebhookInfo do Telegram.
    """
    saida: list[str] = []
    if saude is None:
        if erro_saude is not None:
            saida.append(f"o worker do Cloudflare não respondeu ({erro_saude})")
    else:
        vigia = _data(saude.get("vigia_em"))
        if vigia is None:
            saida.append("o cron do worker (vigia) nunca rodou ou não grava mais a checagem")
        elif agora - vigia > VIGIA_PARADO_APOS:
            saida.append(f"o cron do worker (vigia) parou: última checagem há {_ha(agora - vigia)}")
    erro_em = webhook.get("last_error_date")
    if isinstance(erro_em, int) and agora.timestamp() - erro_em <= ERRO_ENTREGA_RECENTE.total_seconds():
        motivo = str(webhook.get("last_error_message") or "erro")[:120]
        saida.append(f"o Telegram não consegue entregar mensagens ao worker ({motivo})")
    pendentes = webhook.get("pending_update_count")
    if isinstance(pendentes, int) and pendentes >= PENDENTES_DEMAIS:
        saida.append(f"{pendentes} mensagens presas no Telegram esperando o worker")
    return saida
