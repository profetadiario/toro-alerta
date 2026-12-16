"""Adaptadores pequenos: relógio, canal de console e publicador de status."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..portas import MensagemRecebida, MensagemSaida


class RelogioSistema:
    def agora(self) -> datetime:
        return datetime.now(UTC)


class CanalConsole:
    """Canal que só imprime — para rodar localmente sem enviar nada."""

    def __init__(self, nome: str = "telegram") -> None:
        self.nome = nome
        self.enviadas: list[MensagemSaida] = []

    def receber(self, a_partir_de: int | None) -> list[MensagemRecebida]:
        return []

    def enviar(self, mensagem: MensagemSaida) -> bool:
        self.enviadas.append(mensagem)
        print(f"\n--- para {mensagem.destino} ---\n{mensagem.texto}")
        return True


class PublicadorArquivo:
    def __init__(self, caminho: Path) -> None:
        self.caminho = caminho

    def ler(self) -> dict[str, Any] | None:
        """O resumo da rodada anterior (memória do último dado bom); None se não houver."""
        try:
            dado = json.loads(self.caminho.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return dado if isinstance(dado, dict) else None

    def publicar(self, status: dict[str, Any]) -> None:
        self.caminho.parent.mkdir(parents=True, exist_ok=True)
        self.caminho.write_text(json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
