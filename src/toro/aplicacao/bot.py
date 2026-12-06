"""Caso de uso: conversa do bot (máquina de estados por pessoa).

    ociosa ──/novo, /start──▶ aguardando_local ──📍──────────────▶ aguardando_nome ──texto──▶ ociosa
                                   │  ▲                                  ▲
                         CEP/endereço  │ "não é"                          │ "é aí"
                                   ▼  │                                  │
                              confirmando_local ─────────────────────────┘

    ociosa ──/remover (sem número)──▶ escolhendo_remocao ──número/botão──▶ ociosa
    ociosa ──/modo (sem parâmetro)──▶ escolhendo_modo ──simples/detalhado──▶ ociosa

Regras de conversa:
- Comando sempre interrompe a etapa atual; comando com parâmetro já executa
  (`/novo Rua Halfeld, Centro`, `/remover 2`).
- Localização 📍 em qualquer etapa inicia o cadastro direto.
- Em vez de "não entendi", o bot orienta: diz o que falta e como mandar.
- Texto solto que parece CEP ou endereço, fora de qualquer etapa, já vira busca.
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
from ..dominio.areas_risco import AreaRisco, areas_no_ponto
from ..dominio.modelos import Avaliacao, Coordenada, ErroDominio, Inscrito, Local, ModoAviso
from ..portas import Botao, CanalMensagens, Conversa, Geocodificador, Instantaneo, MensagemRecebida, MensagemSaida

log = logging.getLogger(__name__)

BOTAO_LOCAL = Botao("📍 Enviar minha localização", pede_localizacao=True)
OCIOSA = "ociosa"
AGUARDANDO_LOCAL = "aguardando_local"
CONFIRMANDO_LOCAL = "confirmando_local"
AGUARDANDO_NOME = "aguardando_nome"
ESCOLHENDO_REMOCAO = "escolhendo_remocao"
ESCOLHENDO_MODO = "escolhendo_modo"

_SIM = {"sim", "s", "isso", "e ai", "e aí", "eh ai", "é aí", "isso mesmo", "certo", "exato", "ok", "👍"}
_NAO = {"nao", "não", "n", "nao e", "não é", "errado", "nope"}
_SAUDACOES = re.compile(r"^(oi+|ol[aá]|opa|e a[ií]|eae|bom dia|boa tarde|boa noite|salve|hello|hi)\b", re.IGNORECASE)
_AGRADECIMENTOS = re.compile(r"^(obrigad[oa]|valeu|vlw|brigad[oa]|thanks|obg)\b", re.IGNORECASE)
_PARECE_ENDERECO = re.compile(
    r"\b(rua|r\.|av\.?|avenida|travessa|tv\.|pra[çc]a|estrada|rodovia|alameda|largo|beco|bairro)\b", re.IGNORECASE
)
_CEP = re.compile(r"^\s*\d{5}-?\d{3}\s*$")


_BOTOES_MODO = (Botao(txt.BOTAO_SIMPLES), Botao(txt.BOTAO_DETALHADO))


def _modo_por_texto(texto: str) -> ModoAviso | None:
    """'simples', '🙂 Simples', 'detalhado', 'detalhes', 'completo' -> modo."""
    t = _normalizar(unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode())
    if t.startswith(("simples", "simple", "curto", "resumido")):
        return ModoAviso.SIMPLES
    if t.startswith(("detalh", "complet", "numeros")):
        return ModoAviso.DETALHADO
    return None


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


def _normalizar(texto: str) -> str:
    return " ".join(texto.lower().strip(" .!?").split())


def parece_endereco(texto: str) -> bool:
    """CEP, ou palavra de logradouro ('rua', 'av.'...) — usado para texto solto fora de etapa."""
    return bool(_CEP.match(texto) or _PARECE_ENDERECO.search(texto))


def _numero_no_inicio(texto: str) -> int | None:
    """'2', '🗑️ 2. casa', '#2' -> 2."""
    m = re.search(r"\d+", texto)
    return int(m.group()) if m and m.start() <= 4 else None


class ProcessadorBot:
    def __init__(
        self,
        canal: CanalMensagens,
        area: AreaAtendida,
        rio: Sequence[Coordenada],
        distancia_rio_km: float,
        avaliar_locais: Callable[[Sequence[Local]], list[Avaliacao]],
        geocodificador: Geocodificador | None = None,
        areas_deslizamento: Sequence[AreaRisco] = (),
    ) -> None:
        self.canal = canal
        self.area = area
        self.rio = list(rio)
        self.distancia_rio_km = distancia_rio_km
        self.avaliar_locais = avaliar_locais
        self.geocodificador = geocodificador
        self.areas_deslizamento = tuple(areas_deslizamento)  # só as que geram aviso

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
                self._responder(msg.chat_id, txt.ERRO_INTERNO)
        return tratadas

    # ------------------------------------------------------------------
    def _responder(
        self,
        destino: str,
        texto: str,
        botoes: tuple[Botao, ...] = (),
        remover: bool = False,
        mapa: Coordenada | None = None,
    ) -> None:
        self.canal.enviar(MensagemSaida(destino, texto, botoes, remover, mapa))

    def _pedir_local(self, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        conversa.limpar()
        conversa.etapa = AGUARDANDO_LOCAL
        self._responder(insc.destino, texto, (BOTAO_LOCAL,))

    def _inscrito(self, dados: Instantaneo, msg: MensagemRecebida) -> Inscrito:
        chave = f"{self.canal.nome}:{msg.chat_id}"
        if chave not in dados.inscritos:
            dados.inscritos[chave] = Inscrito(chave, self.canal.nome, msg.chat_id, msg.nome)
        return dados.inscritos[chave]

    def _tratar(self, dados: Instantaneo, msg: MensagemRecebida) -> None:
        insc = self._inscrito(dados, msg)
        conversa = dados.conversas.setdefault(insc.id, Conversa())

        if msg.localizacao is not None:
            self._receber_posicao(insc, conversa, msg.localizacao, descricao=None)
            return

        texto = " ".join((msg.texto or "").split())
        if texto.startswith("/"):
            comando, _, argumento = texto.partition(" ")
            conversa.limpar()
            self._comando(dados, insc, conversa, comando.split("@")[0].lower(), argumento.strip())
            return

        match conversa.etapa:
            case "aguardando_nome":
                self._receber_nome(dados, insc, conversa, texto)
            case "confirmando_local":
                self._confirmar(insc, conversa, texto)
            case "aguardando_local":
                self._buscar_endereco(insc, conversa, texto)
            case "escolhendo_remocao":
                self._escolher_remocao(dados, insc, conversa, texto)
            case "escolhendo_modo":
                self._escolher_modo(dados, insc, conversa, texto)
            case _:
                self._texto_livre(insc, conversa, texto)

    # ---------------- comandos ----------------
    def _comando(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, cmd: str, arg: str) -> None:
        match cmd:
            case "/start":
                self._pedir_local(insc, conversa, txt.BOAS_VINDAS.format(nome=escapar(insc.nome)))
            case "/novo":
                if len(insc.locais) >= Inscrito.LIMITE_LOCAIS:
                    self._responder(insc.destino, txt.LIMITE)
                elif arg:
                    conversa.etapa = AGUARDANDO_LOCAL
                    self._buscar_endereco(insc, conversa, arg)
                else:
                    self._pedir_local(insc, conversa, txt.PEDIR_LOCAL)
            case "/locais":
                self._responder(insc.destino, txt.lista_locais(insc))
            case "/status":
                modo = _modo_por_texto(arg) or insc.modo
                self._responder(insc.destino, txt.status(self.avaliar_locais(insc.locais), modo))
            case "/modo":
                if _modo_por_texto(arg):
                    self._escolher_modo(dados, insc, conversa, arg)
                else:
                    conversa.etapa = ESCOLHENDO_MODO
                    self._responder(insc.destino, txt.ESCOLHER_MODO.format(atual=insc.modo.value), _BOTOES_MODO)
            case "/remover":
                if arg:
                    self._remover(dados, insc, conversa, arg)
                else:
                    self._perguntar_remocao(insc, conversa)
            case "/parar":
                dados.inscritos[insc.id] = insc.desativado()
                self._responder(insc.destino, txt.PAROU)
            case "/voltar":
                dados.inscritos[insc.id] = insc.reativado()
                self._responder(insc.destino, txt.VOLTOU)
            case "/ajuda" | "/help":
                self._responder(insc.destino, txt.AJUDA)
            case _:
                self._responder(insc.destino, txt.COMANDO_DESCONHECIDO.format(comando=escapar(cmd[:32])))

    def _texto_livre(self, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        if _SAUDACOES.match(texto):
            self._responder(insc.destino, txt.SAUDACAO.format(nome=escapar(insc.nome)))
        elif _AGRADECIMENTOS.match(texto):
            self._responder(insc.destino, txt.DE_NADA)
        elif parece_endereco(texto) and len(insc.locais) < Inscrito.LIMITE_LOCAIS:
            conversa.etapa = AGUARDANDO_LOCAL
            self._buscar_endereco(insc, conversa, texto)
        else:
            self._responder(insc.destino, txt.NAO_ENTENDI)

    # ---------------- cadastro ----------------
    def _buscar_endereco(self, insc: Inscrito, conversa: Conversa, consulta: str) -> None:
        if not consulta:
            self._pedir_local(insc, conversa, txt.PEDIR_LOCAL)
            return
        if self.geocodificador is None:
            self._responder(insc.destino, txt.SEM_GEOCODIFICADOR, (BOTAO_LOCAL,))
            return
        try:
            achados = self.geocodificador.buscar(consulta)
        except Exception:
            log.warning("geocodificação falhou", exc_info=True)
            self._responder(insc.destino, txt.ERRO_BUSCA, (BOTAO_LOCAL,))
            return
        dentro = [a for a in achados if self.area.contem(a.posicao)]
        if not achados:
            self._responder(insc.destino, txt.nao_achei(consulta), (BOTAO_LOCAL,))
        elif not dentro:
            self._responder(insc.destino, txt.FORA_DA_AREA.format(raio=int(self.area.raio_km)), (BOTAO_LOCAL,))
        else:
            melhor = dentro[0]
            conversa.etapa = CONFIRMANDO_LOCAL
            conversa.posicao_pendente, conversa.descricao_pendente = melhor.posicao, melhor.descricao
            self._responder(
                insc.destino,
                txt.confirmar_local(melhor.descricao),
                (Botao(txt.BOTAO_SIM), Botao(txt.BOTAO_NAO)),
                mapa=melhor.posicao,
            )

    def _confirmar(self, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        resposta = _normalizar(texto.replace(txt.BOTAO_SIM, "sim").replace(txt.BOTAO_NAO, "não"))
        if resposta in _SIM and conversa.posicao_pendente is not None:
            self._receber_posicao(insc, conversa, conversa.posicao_pendente, conversa.descricao_pendente)
        elif resposta in _NAO:
            self._pedir_local(insc, conversa, txt.NAO_ERA)
        elif parece_endereco(texto) or len(texto) >= 6:
            self._buscar_endereco(insc, conversa, texto)  # mandou outro endereço direto
        else:
            self._responder(insc.destino, txt.CONFIRMAR_DE_NOVO, (Botao(txt.BOTAO_SIM), Botao(txt.BOTAO_NAO)))

    def _receber_posicao(self, insc: Inscrito, conversa: Conversa, pos: Coordenada, descricao: str | None) -> None:
        if not self.area.contem(pos):
            self._pedir_local(insc, conversa, txt.FORA_DA_AREA.format(raio=int(self.area.raio_km)))
            return
        if len(insc.locais) >= Inscrito.LIMITE_LOCAIS:
            conversa.limpar()
            self._responder(insc.destino, txt.LIMITE, remover=True)
            return
        conversa.etapa, conversa.posicao_pendente, conversa.descricao_pendente = AGUARDANDO_NOME, pos, descricao
        self._responder(insc.destino, txt.PEDIR_NOME, tuple(Botao(s) for s in txt.SUGESTOES_NOME))

    def _receber_nome(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        rotulo = _limpar_rotulo(texto)
        if not rotulo or conversa.posicao_pendente is None:
            self._responder(insc.destino, txt.NOME_INVALIDO, tuple(Botao(s) for s in txt.SUGESTOES_NOME))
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
            self._responder(insc.destino, escapar(str(e)))
            return
        dados.inscritos[insc.id] = atualizado
        conversa.limpar()
        risco = areas_no_ponto(pos, self.areas_deslizamento)
        self._responder(insc.destino, txt.local_salvo(rotulo, perto, risco[0] if risco else None), remover=True)

    # ---------------- modo dos avisos ----------------
    def _escolher_modo(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        modo = _modo_por_texto(texto)
        if modo is None:
            conversa.etapa = ESCOLHENDO_MODO
            self._responder(insc.destino, txt.MODO_INVALIDO, _BOTOES_MODO)
            return
        dados.inscritos[insc.id] = insc.com_modo(modo)
        conversa.limpar()
        self._responder(insc.destino, txt.MODO_SIMPLES if modo is ModoAviso.SIMPLES else txt.MODO_DETALHADO, remover=True)

    # ---------------- remoção ----------------
    def _botoes_remocao(self, insc: Inscrito) -> tuple[Botao, ...]:
        return (*(Botao(txt.botao_remover(i, loc.rotulo)) for i, loc in enumerate(insc.locais)), Botao(txt.BOTAO_CANCELAR))

    def _perguntar_remocao(self, insc: Inscrito, conversa: Conversa) -> None:
        if not insc.locais:
            self._responder(insc.destino, txt.SEM_LOCAIS)
            return
        conversa.etapa = ESCOLHENDO_REMOCAO
        self._responder(insc.destino, txt.ESCOLHER_REMOCAO.format(lista=txt.lista_locais(insc)), self._botoes_remocao(insc))

    def _escolher_remocao(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        if _normalizar(texto) in {"cancelar", "nenhum", "deixa", "nao", "não"}:
            conversa.limpar()
            self._responder(insc.destino, txt.REMOCAO_CANCELADA, remover=True)
            return
        self._remover(dados, insc, conversa, texto)

    def _indice_por_texto(self, insc: Inscrito, texto: str) -> int | None:
        numero = _numero_no_inicio(texto)
        if numero is not None:
            return numero - 1 if 1 <= numero <= len(insc.locais) else None
        alvo = _slug(texto)
        return next((i for i, loc in enumerate(insc.locais) if _slug(loc.rotulo) == alvo), None)

    def _remover(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        if not insc.locais:
            conversa.limpar()
            self._responder(insc.destino, txt.SEM_LOCAIS)
            return
        indice = self._indice_por_texto(insc, texto)
        if indice is None:
            conversa.etapa = ESCOLHENDO_REMOCAO
            self._responder(insc.destino, txt.REMOCAO_INVALIDA.format(lista=txt.lista_locais(insc)), self._botoes_remocao(insc))
            return
        removido = insc.locais[indice]
        dados.inscritos[insc.id] = insc.sem_local(indice)
        dados.avisos.pop(f"{insc.id}|{removido.id}", None)
        conversa.limpar()
        self._responder(insc.destino, txt.REMOVIDO.format(rotulo=escapar(removido.rotulo)), remover=True)
