"""Testes de arquitetura: as dependências só podem apontar para dentro.

dominio  <-  aplicacao / apresentacao  <-  adaptadores  <-  cli / config
"""

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[2] / "src" / "alertachuva"
PERMITIDOS_NO_DOMINIO = {"__future__", "math", "dataclasses", "datetime", "enum", "collections", "itertools", "typing"}


def importacoes(arquivo: Path) -> set[str]:
    arvore = ast.parse(arquivo.read_text(encoding="utf-8"))
    nomes: set[str] = set()
    for no in ast.walk(arvore):
        if isinstance(no, ast.Import):
            nomes.update(a.name for a in no.names)
        elif isinstance(no, ast.ImportFrom):
            base = "." * no.level + (no.module or "")
            nomes.add(base)
    return nomes


def arquivos(camada: str) -> list[Path]:
    return sorted((SRC / camada).glob("*.py"))


@pytest.mark.parametrize("arquivo", arquivos("dominio"), ids=lambda p: p.name)
def test_dominio_nao_depende_de_nada_externo(arquivo):
    for nome in importacoes(arquivo):
        if nome.startswith("."):
            # só importações relativas dentro do próprio pacote dominio (um ponto)
            assert not nome.startswith(".."), f"{arquivo.name} sai do domínio: {nome}"
        else:
            assert nome.split(".")[0] in PERMITIDOS_NO_DOMINIO, f"{arquivo.name} importa {nome}"


@pytest.mark.parametrize("arquivo", arquivos("aplicacao") + arquivos("apresentacao"), ids=lambda p: p.name)
def test_aplicacao_e_apresentacao_nao_conhecem_adaptadores(arquivo):
    for nome in importacoes(arquivo):
        assert "adaptadores" not in nome, f"{arquivo.name} importa {nome}"
        assert nome.split(".")[0] not in {"urllib", "requests", "httpx", "PIL", "cryptography"}, nome


def test_portas_so_dependem_do_dominio():
    for nome in importacoes(SRC / "portas.py"):
        assert "adaptadores" not in nome and "aplicacao" not in nome, nome
