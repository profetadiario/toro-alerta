"""Cliente HTTP mínimo com timeout, novas tentativas e User-Agent identificável."""

from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from ..aplicacao.pecas import Registro

USER_AGENT = "toro-alerta/1.0 (+https://github.com/profetadiario/toro-alerta)"


_SEGREDOS_NA_URL = re.compile(r"(/bot)\d+:[A-Za-z0-9_-]+|((?:token|key|api_key)=)[^&\s]+", re.IGNORECASE)


def ocultar_segredos(texto: str) -> str:
    """Remove tokens de URLs antes de qualquer log (logs do Actions podem ser públicos)."""
    return _SEGREDOS_NA_URL.sub(lambda m: (m.group(1) or m.group(2)) + "***", texto)


def so_o_servidor(url: str) -> str:
    """Para mensagens de erro: só o servidor. Caminho e query levam CEP, endereço e coordenadas."""
    partes = urllib.parse.urlsplit(url)
    return f"{partes.scheme}://{partes.netloc}" if partes.netloc else "(url)"


class ErroHttp(RuntimeError):
    pass


class ClienteHttpUrllib:
    def __init__(self, timeout_s: float = 30, tentativas: int = 3, espera_base_s: float = 1.5) -> None:
        self.timeout_s = timeout_s
        self.tentativas = tentativas
        self.espera_base_s = espera_base_s

    def _abrir(self, req: urllib.request.Request) -> bytes:
        ultimo: Exception | None = None
        for i in range(self.tentativas):
            try:
                with urllib.request.urlopen(req, timeout=self.timeout_s) as r:
                    dados: bytes = r.read()
                    return dados
            except urllib.error.HTTPError as e:
                # 4xx (exceto 429) não melhora tentando de novo
                if 400 <= e.code < 500 and e.code != 429:
                    raise ErroHttp(f"{so_o_servidor(req.full_url)} -> HTTP {e.code}") from None
                ultimo = e
            except (urllib.error.URLError, TimeoutError) as e:
                ultimo = e
            time.sleep(self.espera_base_s * (2**i))
        raise ErroHttp(ocultar_segredos(f"{so_o_servidor(req.full_url)} falhou após {self.tentativas} tentativas: {ultimo}"))

    @staticmethod
    def _url(url: str, params: dict[str, Any] | None) -> str:
        return f"{url}?{urllib.parse.urlencode(params)}" if params else url

    def obter_bytes(self, url: str, params: dict[str, Any] | None = None, cabecalhos: dict[str, str] | None = None) -> bytes:
        req = urllib.request.Request(self._url(url, params), headers={"User-Agent": USER_AGENT, **(cabecalhos or {})})
        return self._abrir(req)

    def obter_json(self, url: str, params: dict[str, Any] | None = None, cabecalhos: dict[str, str] | None = None) -> Any:
        return json.loads(self.obter_bytes(url, params, cabecalhos))

    def enviar_json(self, url: str, corpo: dict[str, Any], cabecalhos: dict[str, str] | None = None) -> Any:
        req = urllib.request.Request(
            url,
            data=json.dumps(corpo).encode(),
            headers={"User-Agent": USER_AGENT, "Content-Type": "application/json", **(cabecalhos or {})},
            method="POST",
        )
        return json.loads(self._abrir(req))


class ClienteHttpVigiado:
    """Mesmo cliente, anotando cada chamada no registro da rodada (aplicacao/pecas.py).

    Não faz requisição a mais: só observa as que o bot já faz.
    """

    def __init__(self, interno: Any, registro: Registro) -> None:
        self.interno = interno
        self.registro = registro

    def _vigiar(self, url: str, chamar: Callable[[], Any]) -> Any:
        try:
            r = chamar()
        except Exception as e:
            self.registro.anotar(url, e)
            raise
        self.registro.anotar(url, None)
        return r

    def obter_bytes(self, url: str, params: dict[str, Any] | None = None, cabecalhos: dict[str, str] | None = None) -> bytes:
        dados: bytes = self._vigiar(url, lambda: self.interno.obter_bytes(url, params, cabecalhos))
        return dados

    def obter_json(self, url: str, params: dict[str, Any] | None = None, cabecalhos: dict[str, str] | None = None) -> Any:
        return self._vigiar(url, lambda: self.interno.obter_json(url, params, cabecalhos))

    def enviar_json(self, url: str, corpo: dict[str, Any], cabecalhos: dict[str, str] | None = None) -> Any:
        return self._vigiar(url, lambda: self.interno.enviar_json(url, corpo, cabecalhos))
