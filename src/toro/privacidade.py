"""Proteção de dados pessoais nos logs (LGPD: minimização e segurança).

Os logs do GitHub Actions ficam visíveis para quem acessa o repositório. Por isso
nada que identifique uma pessoa pode ir para lá: chat_id, CEP, endereço digitado,
coordenada de casa, nome. Duas camadas:

1. cada ponto do código que loga algo sobre uma pessoa usa `pseudonimo()`;
2. `FiltroDadosPessoais`, instalado no logging raiz, apaga o que escapar
   (CEP, números longos como chat_id, coordenadas, query string de URL),
   inclusive dentro de tracebacks.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import secrets
import traceback

_CHAVE_DO_PROCESSO = secrets.token_bytes(32)


def _chave() -> bytes:
    segredo = os.environ.get("DADOS_CHAVE") or os.environ.get("TELEGRAM_TOKEN")
    return hashlib.sha256(b"toro-alerta/logs:" + segredo.encode()).digest() if segredo else _CHAVE_DO_PROCESSO


def pseudonimo(valor: object) -> str:
    """Apelido curto e irreversível (sem o segredo) para correlacionar linhas de log."""
    return "#" + hmac.new(_chave(), str(valor).encode(), hashlib.sha256).hexdigest()[:6]


_PADROES: tuple[tuple[re.Pattern[str], str], ...] = (
    # query string de URL (endereços, coordenadas e CEP vão nela)
    (re.compile(r"(https?://[^\s?#]+)\?[^\s'\"]*"), r"\1?…"),
    # caminho de URL com CEP ou coordenada (ViaCEP, OSRM): fica só o servidor
    (re.compile(r"(https?://[^/\s]+)/(?=[^\s'\"]*(?:\d{5}|\d\.\d\d))[^\s'\"]*"), r"\1/…"),
    (re.compile(r"(?<![\d.])\d{5}-?\d{3}(?![\d.])"), "<cep>"),
    (re.compile(r"(?<![\d.])-?\d{1,3}\.\d{3,}"), "<coord>"),
    (re.compile(r"(?<![\d.])-?\d{7,}(?![\d.])"), "<id>"),
)


def limpar(texto: str) -> str:
    for padrao, troca in _PADROES:
        texto = padrao.sub(troca, texto)
    return texto


class FiltroDadosPessoais(logging.Filter):
    """Reescreve cada registro já formatado, sem dados pessoais."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            mensagem = record.getMessage()
        except Exception:  # args que não batem com o formato: não arrisca vazar
            mensagem = str(record.msg)
        if record.exc_info and record.exc_info[1] is not None:
            tipo, erro, tb = record.exc_info
            pilha = "".join(traceback.format_tb(tb))
            nome = tipo.__name__ if tipo else type(erro).__name__
            mensagem = f"{mensagem}\n{pilha}{nome}: {erro}"
            record.exc_info = None
            record.exc_text = None
        record.msg = limpar(mensagem)
        record.args = None
        return True


def instalar_filtro() -> None:
    """Põe o filtro em todos os handlers do logging raiz (chamar depois do basicConfig)."""
    filtro = FiltroDadosPessoais()
    for handler in logging.getLogger().handlers:
        handler.addFilter(filtro)
