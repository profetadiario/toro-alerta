"""Caso de uso: conversa de cadastro pelo bot (máquina de estados).

Etapas:  ociosa --/novo ou /start--> aguardando_local --📍--> aguardando_nome --texto--> ociosa
Qualquer comando interrompe a etapa atual. Localização recebida em qualquer
etapa inicia o cadastro direto (atalho natural do usuário).
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ..apresentacao import mensagens as txt
from ..apresentacao.html import escapar
from ..dominio.agregacao import distancia_ate_linha_km
from ..dominio.modelos import Avaliacao, Coordenada, ErroDominio, Inscrito, Local
from ..portas import Botao, CanalMensagens, Conversa, Instantaneo, MensagemRecebida, MensagemSaida

log = logging.getLogger(__name__)

BOTAO_LOCAL = Botao("📍 Enviar localização", pede_localizacao=True)
AGUARDANDO_LOCAL = "aguardando_local"
AGUARDANDO_NOME = "aguardando_nome"
OCIOSA = "ociosa"


@dataclass(frozen=True)
class AreaAtendida:
    centro: Coordenada
    raio_km: float

    def contem(self, p: Coordenada) -> bool:
        return self.centro.distancia_km(p) <= self.raio_km


def _slug(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-")[:30] or "local"


def _limpar_rotulo(texto: str) -> str:
    return " ".join(texto.split())[:30]


class ProcessadorBot:
    def __init__(
        self,
        canal: CanalMensagens,
        area: AreaAtendida,
        rio: Sequence[Coordenada],
        distancia_rio_km: float,
        avaliar_locais: Callable[[Sequence[Local]], list[Avaliacao]],
    ) -> None:
        self.canal = canal
        self.area = area
        self.rio = list(rio)
        self.distancia_rio_km = distancia_rio_km
        self.avaliar_locais = avaliar_locais

    # ------------------------------------------------------------------
    def processar(self, dados: Instantaneo) -> int:
        """Lê mensagens novas, responde e atualiza `dados`. Devolve quantas tratou."""
        cursor = dados.cursores.get(self.canal.nome)
        mensagens = self.canal.receber(None if cursor is None else cursor + 1)
        tratadas = 0
        for msg in sorted(mensagens, key=lambda m: m.id_atualizacao):
            dados.cursores[self.canal.nome] = max(dados.cursores.get(self.canal.nome, -1), msg.id_atualizacao)
            if not msg.chat_id:
                continue
            try:
                self._tratar(dados, msg)
                tratadas += 1
            except Exception:
                log.exception("erro tratando mensagem %s", msg.id_atualizacao)
                self._responder(msg.chat_id, "Tive um problema com essa mensagem. Tente de novo em alguns minutos.")
        return tratadas

    # ------------------------------------------------------------------
    def _responder(self, destino: str, texto: str, botoes: tuple[Botao, ...] = (), remover: bool = False) -> None:
        self.canal.enviar(MensagemSaida(destino, texto, botoes, remover))

    def _inscrito(self, dados: Instantaneo, msg: MensagemRecebida) -> Inscrito:
        chave = f"{self.canal.nome}:{msg.chat_id}"
        if chave not in dados.inscritos:
            dados.inscritos[chave] = Inscrito(chave, self.canal.nome, msg.chat_id, msg.nome)
        return dados.inscritos[chave]

    def _tratar(self, dados: Instantaneo, msg: MensagemRecebida) -> None:
        inscrito = self._inscrito(dados, msg)
        conversa = dados.conversas.setdefault(inscrito.id, Conversa())

        if msg.localizacao is not None:
            self._receber_localizacao(dados, inscrito, conversa, msg.localizacao)
            return

        texto = (msg.texto or "").strip()
        comando, _, argumento = texto.partition(" ")
        comando = comando.split("@")[0].lower()

        if comando.startswith("/"):
            conversa.etapa, conversa.posicao_pendente = OCIOSA, None
            self._comando(dados, inscrito, conversa, comando, argumento.strip())
        elif conversa.etapa == AGUARDANDO_NOME:
            self._receber_nome(dados, inscrito, conversa, texto)
        elif conversa.etapa == AGUARDANDO_LOCAL:
            self._responder(inscrito.destino, txt.PEDIR_LOCAL, (BOTAO_LOCAL,))
        else:
            self._responder(inscrito.destino, txt.NAO_ENTENDI)

    def _comando(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, cmd: str, arg: str) -> None:
        match cmd:
            case "/start":
                conversa.etapa = AGUARDANDO_LOCAL
                self._responder(insc.destino, txt.BOAS_VINDAS.format(nome=escapar(insc.nome)), (BOTAO_LOCAL,))
            case "/novo":
                if len(insc.locais) >= Inscrito.LIMITE_LOCAIS:
                    self._responder(insc.destino, txt.LIMITE)
                    return
                conversa.etapa = AGUARDANDO_LOCAL
                self._responder(insc.destino, txt.PEDIR_LOCAL, (BOTAO_LOCAL,))
            case "/locais":
                self._responder(insc.destino, txt.lista_locais(insc))
            case "/status":
                self._responder(insc.destino, txt.status(self.avaliar_locais(insc.locais)))
            case "/remover":
                self._remover(dados, insc, arg)
            case "/parar":
                dados.inscritos[insc.id] = insc.desativado()
                self._responder(insc.destino, txt.PAROU)
            case "/voltar":
                dados.inscritos[insc.id] = insc.reativado()
                self._responder(insc.destino, txt.VOLTOU)
            case "/ajuda" | "/help":
                self._responder(insc.destino, txt.AJUDA)
            case _:
                self._responder(insc.destino, txt.NAO_ENTENDI)

    def _receber_localizacao(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, pos: Coordenada) -> None:
        if not self.area.contem(pos):
            conversa.etapa = AGUARDANDO_LOCAL
            self._responder(insc.destino, txt.FORA_DA_AREA.format(raio=int(self.area.raio_km)), (BOTAO_LOCAL,))
            return
        if len(insc.locais) >= Inscrito.LIMITE_LOCAIS:
            conversa.etapa = OCIOSA
            self._responder(insc.destino, txt.LIMITE, remover=True)
            return
        conversa.etapa, conversa.posicao_pendente = AGUARDANDO_NOME, pos
        self._responder(insc.destino, txt.PEDIR_NOME, remover=True)

    def _receber_nome(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        rotulo = _limpar_rotulo(texto)
        if not rotulo or conversa.posicao_pendente is None:
            self._responder(insc.destino, txt.NOME_INVALIDO)
            return
        pos = conversa.posicao_pendente
        perto = bool(self.rio) and distancia_ate_linha_km(pos, self.rio) <= self.distancia_rio_km
        ids = {loc.id for loc in insc.locais}
        base = _slug(rotulo)
        novo_id, n = base, 2
        while novo_id in ids:
            novo_id, n = f"{base}-{n}", n + 1
        try:
            atualizado = insc.com_local(Local(novo_id, rotulo, pos, perto))
        except ErroDominio as e:
            self._responder(insc.destino, str(e))
            return
        dados.inscritos[insc.id] = atualizado
        conversa.etapa, conversa.posicao_pendente = OCIOSA, None
        self._responder(insc.destino, txt.local_salvo(rotulo, perto))

    def _remover(self, dados: Instantaneo, insc: Inscrito, arg: str) -> None:
        if not insc.locais:
            self._responder(insc.destino, txt.SEM_LOCAIS)
            return
        if not arg.isdigit():
            self._responder(insc.destino, txt.REMOVER_USO.format(lista=txt.lista_locais(insc)))
            return
        indice = int(arg) - 1
        try:
            removido = insc.locais[indice] if 0 <= indice < len(insc.locais) else None
            dados.inscritos[insc.id] = insc.sem_local(indice)
        except ErroDominio:
            self._responder(insc.destino, txt.REMOVER_USO.format(lista=txt.lista_locais(insc)))
            return
        if removido:
            dados.avisos.pop(f"{insc.id}|{removido.id}", None)
            self._responder(insc.destino, f"🗑️ {escapar(removido.rotulo)} removido.")
