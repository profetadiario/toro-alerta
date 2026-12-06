"""Formatação HTML segura para mensageiros (subconjunto aceito pelo Telegram)."""

import html


def escapar(texto: str) -> str:
    """Escapa texto vindo de usuários antes de interpolar em HTML."""
    return html.escape(texto, quote=False)
