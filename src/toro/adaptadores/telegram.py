"""Canal Telegram via Bot API (getUpdates por polling — dispensa servidor).

Cada update é validado; um update malformado é ignorado (com log) sem travar
os demais, e o cursor avança mesmo assim para não reprocessar lixo.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..apresentacao.html import escapar as escapar  # reexportado por compatibilidade
from ..dominio.modelos import Coordenada
from ..portas import ClienteHttp, MensagemRecebida, MensagemSaida
from ..privacidade import pseudonimo

log = logging.getLogger(__name__)
API = "https://api.telegram.org/bot{token}/{metodo}"
COMANDO_VALIDO = re.compile(r"^[a-z0-9_]{1,32}$")
CAMINHO_WEBHOOK = "/telegram/webhook"
ROTULO_WEBHOOK = "toro-alerta/webhook"
ROTULO_FILA = "toro-alerta/fila"
ROTULO_VIGIA = "toro-alerta/vigia"
ROTULO_PAINEL = "toro-alerta/painel"
ROTULO_APELIDO = "toro-alerta/painel-apelido"
ROTULO_ENCOSTAS = "toro-alerta/encostas"


def derivar_segredo(token: str, rotulo: str) -> str:
    """Segredo derivado do token do bot (HMAC-SHA256, hex). O worker deriva igual."""
    return hmac.new(token.encode(), rotulo.encode(), hashlib.sha256).hexdigest()


def base_da_fila(url_webhook: str) -> str | None:
    """URL do webhook registrado -> base da fila no worker; None se não for o nosso worker."""
    if url_webhook.startswith("https://") and url_webhook.endswith(CAMINHO_WEBHOOK):
        return url_webhook[: -len(CAMINHO_WEBHOOK)]
    return None


class _Base(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, populate_by_name=True)


class ChatDTO(_Base):
    id: int
    type: str


class UsuarioDTO(_Base):
    id: int
    is_bot: bool = False
    first_name: str = Field(default="", max_length=256)


class LocalizacaoDTO(_Base):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)


class MensagemDTO(_Base):
    message_id: int
    chat: ChatDTO
    remetente: UsuarioDTO | None = Field(default=None, alias="from")
    text: str | None = Field(default=None, max_length=4096)
    location: LocalizacaoDTO | None = None


class UpdateDTO(_Base):
    update_id: int
    message: MensagemDTO | None = None


class RespostaDTO(_Base):
    ok: bool
    result: Any = None
    description: str | None = None


class ErroTelegram(RuntimeError):
    pass


class CanalTelegram:
    nome = "telegram"

    def __init__(self, http: ClienteHttp, token: str, fila_url: str | None = None) -> None:
        """`fila_url`: base do worker do webhook. Sem ela, lê direto do Telegram (getUpdates)."""
        if not token or ":" not in token:
            raise ValueError("token do bot do Telegram ausente ou inválido")
        if fila_url is not None and not fila_url.startswith("https://"):
            raise ValueError("a fila do webhook precisa ser https")
        self.http = http
        self._token = token
        self.fila_url = fila_url.rstrip("/") if fila_url else None

    def _url(self, metodo: str) -> str:
        return API.format(token=self._token, metodo=metodo)

    def receber(self, a_partir_de: int | None) -> list[MensagemRecebida]:
        params: dict[str, Any] = {"timeout": 0, "allowed_updates": '["message"]'}
        if a_partir_de is not None:
            params["offset"] = a_partir_de
        if self.fila_url:
            cab = {"Authorization": f"Bearer {derivar_segredo(self._token, ROTULO_FILA)}"}
            bruto = self.http.obter_json(f"{self.fila_url}/getUpdates", params, cab)
        else:
            bruto = self.http.obter_json(self._url("getUpdates"), params)
        resp = RespostaDTO.model_validate(bruto)
        if not resp.ok or not isinstance(resp.result, list):
            raise ErroTelegram(f"getUpdates falhou: {resp.description}")
        saida: list[MensagemRecebida] = []
        for bruto in resp.result:
            try:
                up = UpdateDTO.model_validate(bruto)
            except ValidationError as e:
                uid = bruto.get("update_id") if isinstance(bruto, dict) else None
                # só onde e por quê: o "input" do erro traria o texto da pessoa
                onde = [(".".join(map(str, er["loc"])), er["type"]) for er in e.errors()[:1]]
                log.warning("update inválido ignorado: %s", onde)
                if isinstance(uid, int):
                    saida.append(MensagemRecebida(uid, chat_id="", nome=""))  # só para avançar o cursor
                continue
            m = up.message
            if m is None or m.chat.type != "private" or (m.remetente and m.remetente.is_bot):
                saida.append(MensagemRecebida(up.update_id, chat_id="", nome=""))
                continue
            saida.append(
                MensagemRecebida(
                    id_atualizacao=up.update_id,
                    chat_id=str(m.chat.id),
                    nome=(m.remetente.first_name if m.remetente else "") or "pessoa",
                    texto=m.text.strip() if m.text else None,
                    localizacao=Coordenada(m.location.latitude, m.location.longitude) if m.location else None,
                )
            )
        return saida

    def enviar(self, mensagem: MensagemSaida) -> bool:
        if mensagem.mapa is not None:
            self._enviar_mapa(mensagem.destino, mensagem.mapa)
        corpo: dict[str, Any] = {
            "chat_id": mensagem.destino,
            "text": mensagem.texto,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if mensagem.botoes:
            corpo["reply_markup"] = {
                "keyboard": [[{"text": b.texto, "request_location": b.pede_localizacao}] for b in mensagem.botoes],
                "input_field_placeholder": "Responda ou toque num botão",
                "resize_keyboard": True,
                "one_time_keyboard": True,
            }
        elif mensagem.remover_teclado:
            corpo["reply_markup"] = {"remove_keyboard": True}
        try:
            resp = RespostaDTO.model_validate(self.http.enviar_json(self._url("sendMessage"), corpo))
        except Exception as e:  # falha de envio não pode derrubar o ciclo
            log.error("falha ao enviar para %s: %s", pseudonimo(mensagem.destino), e)
            return False
        if not resp.ok:
            log.error("Telegram recusou mensagem para %s: %s", pseudonimo(mensagem.destino), resp.description)
        return resp.ok

    def _enviar_mapa(self, destino: str, ponto: Coordenada) -> None:
        """Mostra o pino no mapa. Falhar aqui não impede o texto de seguir."""
        corpo = {"chat_id": destino, "latitude": ponto.lat, "longitude": ponto.lon}
        try:
            resp = RespostaDTO.model_validate(self.http.enviar_json(self._url("sendLocation"), corpo))
            if not resp.ok:
                log.warning("Telegram recusou o mapa para %s: %s", pseudonimo(destino), resp.description)
        except Exception as e:
            log.warning("falha ao enviar mapa para %s: %s", pseudonimo(destino), e)

    # ---------------- Perfil do bot ----------------

    def configurar(self, comandos: Sequence[tuple[str, str]], descricao: str, descricao_curta: str) -> None:
        """Registra o menu de comandos e os textos de apresentação do bot.

        Valida tudo contra os limites da Bot API antes de chamar a rede, para
        que um texto errado falhe no teste e não em produção.
        """
        if not comandos or len(comandos) > 100:
            raise ValueError("informe de 1 a 100 comandos")
        for nome, desc in comandos:
            if not COMANDO_VALIDO.match(nome):
                raise ValueError(f"comando inválido: {nome!r} (use a-z, 0-9 e _, até 32)")
            if not 1 <= len(desc) <= 256:
                raise ValueError(f"descrição do comando /{nome} deve ter 1 a 256 caracteres")
        if len({n for n, _ in comandos}) != len(comandos):
            raise ValueError("comandos repetidos")
        if not 1 <= len(descricao) <= 512:
            raise ValueError("descrição do bot deve ter 1 a 512 caracteres")
        if not 1 <= len(descricao_curta) <= 120:
            raise ValueError("descrição curta deve ter 1 a 120 caracteres")

        chamadas: list[tuple[str, dict[str, Any]]] = [
            ("setMyCommands", {"commands": [{"command": n, "description": d} for n, d in comandos]}),
            ("setMyDescription", {"description": descricao}),
            ("setMyShortDescription", {"short_description": descricao_curta}),
        ]
        for metodo, corpo in chamadas:
            resp = RespostaDTO.model_validate(self.http.enviar_json(self._url(metodo), corpo))
            if not resp.ok:
                raise ErroTelegram(f"{metodo} falhou: {resp.description}")

    # ---------------- Webhook ----------------

    def url_webhook(self) -> str:
        """URL de webhook registrada no Telegram ('' se o bot usa polling)."""
        resp = RespostaDTO.model_validate(self.http.obter_json(self._url("getWebhookInfo")))
        if not resp.ok or not isinstance(resp.result, dict):
            raise ErroTelegram(f"getWebhookInfo falhou: {resp.description}")
        url = resp.result.get("url", "")
        return url if isinstance(url, str) else ""

    def registrar_webhook(self, base_worker: str) -> str:
        base = base_worker.rstrip("/")
        if not base.startswith("https://") or "?" in base or "#" in base:
            raise ValueError("a URL do worker precisa ser https, sem parâmetros")
        url = base + CAMINHO_WEBHOOK
        corpo = {
            "url": url,
            "secret_token": derivar_segredo(self._token, ROTULO_WEBHOOK),
            "allowed_updates": ["message"],
            "max_connections": 5,
        }
        resp = RespostaDTO.model_validate(self.http.enviar_json(self._url("setWebhook"), corpo))
        if not resp.ok:
            raise ErroTelegram(f"setWebhook falhou: {resp.description}")
        return url

    def remover_webhook(self) -> None:
        """Volta ao polling (as mensagens pendentes são mantidas)."""
        resp = RespostaDTO.model_validate(self.http.enviar_json(self._url("deleteWebhook"), {"drop_pending_updates": False}))
        if not resp.ok:
            raise ErroTelegram(f"deleteWebhook falhou: {resp.description}")


def publicar_relato_vigia(http: ClienteHttp, token: str, base_worker: str, relato: dict[str, Any]) -> None:
    """Manda ao worker o resumo da rodada (sem dados pessoais) para o cron decidir o ritmo."""
    cab = {"Authorization": f"Bearer {derivar_segredo(token, ROTULO_VIGIA)}"}
    resp = http.enviar_json(f"{base_worker.rstrip('/')}/vigia", relato, cab)
    if not isinstance(resp, dict) or not resp.get("ok"):
        raise ErroTelegram(f"worker recusou o relato: {resp!r}"[:200])


def publicar_painel(http: ClienteHttp, token: str, base_worker: str, painel: dict[str, Any]) -> None:
    """Manda ao worker a fotografia da rodada para o painel do admin (sem dados pessoais)."""
    cab = {"Authorization": f"Bearer {derivar_segredo(token, ROTULO_PAINEL)}"}
    resp = http.enviar_json(f"{base_worker.rstrip('/')}/painel", painel, cab)
    if not isinstance(resp, dict) or not resp.get("ok"):
        raise ErroTelegram(f"worker recusou o painel: {resp!r}"[:200])


def publicar_encostas(http: ClienteHttp, token: str, base_worker: str, encostas: dict[str, Any]) -> None:
    """Manda ao worker quem mora perto de cada encosta de blocos, para /queda sair na hora."""
    cab = {"Authorization": f"Bearer {derivar_segredo(token, ROTULO_ENCOSTAS)}"}
    resp = http.enviar_json(f"{base_worker.rstrip('/')}/encostas", encostas, cab)
    if not isinstance(resp, dict) or not resp.get("ok"):
        raise ErroTelegram(f"worker recusou as encostas: {resp!r}"[:200])
