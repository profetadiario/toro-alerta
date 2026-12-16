"""Caso de uso: conversa do bot (máquina de estados por pessoa).

    ociosa ──/novo, /start──▶ aguardando_local ──📍──────────────▶ aguardando_nome ──texto──▶ ociosa
                                   │  ▲                                  ▲
                         CEP/endereço  │ "não é"                          │ "é aí"
                                   ▼  │                                  │
                              confirmando_local ─────────────────────────┘

    ociosa ──/remover (sem número)──▶ escolhendo_remocao ──número/botão──▶ ociosa
    ociosa ──/modo (sem parâmetro)──▶ escolhendo_modo ──simples/detalhado──▶ ociosa

    Trajeto (rota entre dois pontos, com horários opcionais):
    ociosa ──/trajeto──▶ trajeto_origem ⇄ trajeto_confirma_origem ──▶ trajeto_destino ⇄ trajeto_confirma_destino
           ──▶ trajeto_sentido ──▶ trajeto_horarios ──▶ trajeto_nome ──▶ ociosa
    ociosa ──/chuva ou "vai chover no X?"──▶ resposta (ou escolhendo_trajeto, se houver vários)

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
from dataclasses import dataclass, replace
from datetime import time

from ..apresentacao import mensagens as txt
from ..apresentacao.html import escapar
from ..dominio.agregacao import distancia_ate_linha_km
from ..dominio.areas_risco import AreaRisco, areas_no_ponto
from ..dominio.modelos import Avaliacao, Coordenada, ErroDominio, Inscrito, Local, ModoAviso, Trajeto
from ..dominio.trajetos import RotaEncontrada
from ..portas import Botao, CanalMensagens, Conversa, Geocodificador, Instantaneo, MensagemRecebida, MensagemSaida, Roteador
from .trajetos import ConsultorTrajetos

log = logging.getLogger(__name__)

BOTAO_LOCAL = Botao("📍 Enviar minha localização", pede_localizacao=True)
OCIOSA = "ociosa"
AGUARDANDO_LOCAL = "aguardando_local"
CONFIRMANDO_LOCAL = "confirmando_local"
AGUARDANDO_NOME = "aguardando_nome"
ESCOLHENDO_REMOCAO = "escolhendo_remocao"
TRAJETO_ORIGEM = "trajeto_origem"
TRAJETO_CONFIRMA_ORIGEM = "trajeto_confirma_origem"
TRAJETO_DESTINO = "trajeto_destino"
TRAJETO_CONFIRMA_DESTINO = "trajeto_confirma_destino"
TRAJETO_SENTIDO = "trajeto_sentido"
TRAJETO_HORARIOS = "trajeto_horarios"
TRAJETO_NOME = "trajeto_nome"
ESCOLHENDO_TRAJETO = "escolhendo_trajeto"
ESCOLHENDO_REMOCAO_TRAJETO = "escolhendo_remocao_trajeto"
_PEDINDO_PONTO = {
    TRAJETO_ORIGEM: "origem",
    TRAJETO_CONFIRMA_ORIGEM: "origem",
    TRAJETO_DESTINO: "destino",
    TRAJETO_CONFIRMA_DESTINO: "destino",
}
DISTANCIA_MINIMA_KM = 0.2
ESCOLHENDO_MODO = "escolhendo_modo"
PERGUNTANDO_ENCOSTA = "perguntando_encosta"
CONFIRMANDO_APAGAR = "confirmando_apagar"

_SIM = {"sim", "s", "isso", "e ai", "e aí", "eh ai", "é aí", "isso mesmo", "certo", "exato", "ok", "👍"}
_NAO = {"nao", "não", "n", "nao e", "não é", "errado", "nope"}
_SAUDACOES = re.compile(r"^(oi+|ol[aá]|opa|e a[ií]|eae|bom dia|boa tarde|boa noite|salve|hello|hi)\b", re.IGNORECASE)
_AGRADECIMENTOS = re.compile(r"^(obrigad[oa]|valeu|vlw|brigad[oa]|thanks|obg)\b", re.IGNORECASE)
_PARECE_ENDERECO = re.compile(
    r"\b(rua|r\.|av\.?|avenida|travessa|tv\.|pra[çc]a|estrada|rodovia|alameda|largo|beco|bairro)\b", re.IGNORECASE
)
_CEP = re.compile(r"^\s*\d{5}-?\d{3}\s*$")
_PERGUNTA_CHUVA = re.compile(r"\b(vai chover|chove|chover|chovendo|chuva n[oa]s?)\b", re.IGNORECASE)
_SEPARADORES_TRAJETO = (
    re.compile(r"\s*(?:→|->|=>|⟶)\s*"),
    re.compile(r"\s+(?:até|ate)\s+", re.IGNORECASE),
    re.compile(r"\s+[-–—]\s+"),
    re.compile(r"\s+(?:para|pra|pro)\s+", re.IGNORECASE),
)
_HORARIO = re.compile(r"\b([01]?\d|2[0-3])\s*(?:[:h.]\s*([0-5]\d))?\s*(?:h(?:s|oras?)?\b)?")
_SEM_HORARIO = re.compile(r"\b(sem|n[aã]o|varia|tanto faz|qualquer|agora)\b", re.IGNORECASE)


_BOTOES_MODO = (Botao(txt.BOTAO_SIMPLES), Botao(txt.BOTAO_DETALHADO))
_BOTOES_APAGAR = (Botao(txt.BOTAO_APAGAR_TUDO), Botao(txt.BOTAO_CANCELAR))


def apagar_inscrito(dados: Instantaneo, inscrito_id: str) -> None:
    """Esquece a pessoa: cadastro, lugares, trajetos, conversa em andamento e estado dos avisos."""
    dados.inscritos.pop(inscrito_id, None)
    dados.conversas.pop(inscrito_id, None)
    for chave in [k for k in dados.avisos if k.startswith(f"{inscrito_id}|")]:
        del dados.avisos[chave]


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


def _chave_busca(texto: str) -> str:
    """Como `_slug`, mas sem cortar: serve para achar um nome dentro de uma frase."""
    sem_acento = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return "-" + re.sub(r"[^a-z0-9]+", "-", sem_acento.lower()).strip("-") + "-"


def _limpar_rotulo(texto: str) -> str:
    return " ".join(texto.split())[:30]


def _normalizar(texto: str) -> str:
    return " ".join(texto.lower().strip(" .!?").split())


def parece_endereco(texto: str) -> bool:
    """CEP, ou palavra de logradouro ('rua', 'av.'...) — usado para texto solto fora de etapa."""
    return bool(_CEP.match(texto) or _PARECE_ENDERECO.search(texto))


def separar_origem_destino(texto: str) -> tuple[str, str | None]:
    """'Rio Branco 2000 até Rua Halfeld' -> ('Rio Branco 2000', 'Rua Halfeld')."""
    for sep in _SEPARADORES_TRAJETO:
        partes = sep.split(texto, maxsplit=1)
        if len(partes) == 2 and partes[0].strip() and partes[1].strip():
            return partes[0].strip(), partes[1].strip()
    return texto.strip(), None


def ler_horarios(texto: str) -> list[time] | None:
    """'7:30 e 18h' -> [07:30, 18:00]; 'sem horário' -> []; nada reconhecível -> None."""
    achados = [time(int(h), int(m or 0)) for h, m in _HORARIO.findall(texto)]
    if achados:
        return achados[:2]
    return [] if _SEM_HORARIO.search(texto) or _normalizar(texto) == _normalizar(txt.BOTAO_SEM_HORARIO) else None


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
        roteador: Roteador | None = None,
        consultor: ConsultorTrajetos | None = None,
        rota_reserva: Callable[[Coordenada, Coordenada], RotaEncontrada] | None = None,
        areas_deslizamento: Sequence[AreaRisco] = (),
        margem_blocos_km: float = 0.1,
        nota_fontes: Callable[[], str] | None = None,
    ) -> None:
        self.canal = canal
        self.area = area
        self.rio = list(rio)
        self.distancia_rio_km = distancia_rio_km
        self.avaliar_locais = avaliar_locais
        self.geocodificador = geocodificador
        self.roteador = roteador
        self.consultor = consultor
        self.rota_reserva = rota_reserva
        self.areas_deslizamento = tuple(areas_deslizamento)  # só as que geram aviso
        self.margem_blocos_km = margem_blocos_km
        self.nota_fontes = nota_fontes  # "⚠️ Cemaden fora do ar…" no /status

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
        else:
            # o nome só serve para cumprimentar: vem de cada mensagem e não é gravado (LGPD)
            dados.inscritos[chave] = replace(dados.inscritos[chave], nome=msg.nome)
        return dados.inscritos[chave]

    def _tratar(self, dados: Instantaneo, msg: MensagemRecebida) -> None:
        insc = self._inscrito(dados, msg)
        conversa = dados.conversas.setdefault(insc.id, Conversa())

        if msg.localizacao is not None:
            if conversa.etapa in _PEDINDO_PONTO:
                self._ponto_do_trajeto(insc, conversa, _PEDINDO_PONTO[conversa.etapa], msg.localizacao)
            else:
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
            case "trajeto_origem" | "trajeto_destino":
                self._resolver_ponto(insc, conversa, _PEDINDO_PONTO[conversa.etapa], texto)
            case "trajeto_confirma_origem" | "trajeto_confirma_destino":
                self._confirmar_ponto(insc, conversa, _PEDINDO_PONTO[conversa.etapa], texto)
            case "trajeto_sentido":
                self._receber_sentido(insc, conversa, texto)
            case "trajeto_horarios":
                self._receber_horarios(insc, conversa, texto)
            case "trajeto_nome":
                self._receber_nome_trajeto(dados, insc, conversa, texto)
            case "escolhendo_trajeto":
                self._escolher_trajeto(insc, conversa, texto)
            case "escolhendo_remocao_trajeto":
                self._escolher_remocao_trajeto(dados, insc, conversa, texto)
            case "escolhendo_modo":
                self._escolher_modo(dados, insc, conversa, texto)
            case "perguntando_encosta":
                self._responder_encosta(dados, insc, conversa, texto)
            case "confirmando_apagar":
                self._confirmar_apagar(dados, insc, conversa, texto)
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
                nota = self.nota_fontes() if self.nota_fontes and insc.locais else ""
                self._responder(insc.destino, txt.status(self.avaliar_locais(insc.locais), modo) + nota)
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
            case "/trajeto" | "/rota" | "/novo_trajeto":
                self._iniciar_trajeto(insc, conversa, arg)
            case "/trajetos":
                self._responder(insc.destino, txt.lista_trajetos(insc))
            case "/chuva" | "/vaichover":
                self._perguntar_chuva(insc, conversa, arg, explicito=True)
            case "/remover_trajeto":
                if arg:
                    self._remover_trajeto(dados, insc, conversa, arg)
                else:
                    self._escolher_trajeto_para(insc, conversa, ESCOLHENDO_REMOCAO_TRAJETO, txt.ESCOLHER_REMOCAO_TRAJETO)
            case "/encosta":
                self._comando_encosta(insc, conversa)
            case "/queda" | "/pedra":
                self._relatar_queda(dados, insc)
            case "/ajuda" | "/help":
                self._responder(insc.destino, txt.AJUDA)
            case "/privacidade":
                self._responder(insc.destino, txt.PRIVACIDADE)
            case "/meus_dados":
                self._responder(insc.destino, txt.meus_dados(insc))
            case "/apagar_meus_dados" | "/apagar":
                conversa.etapa = CONFIRMANDO_APAGAR
                self._responder(insc.destino, txt.CONFIRMAR_APAGAR, _BOTOES_APAGAR)
            case _:
                self._responder(insc.destino, txt.COMANDO_DESCONHECIDO.format(comando=escapar(cmd[:32])))

    def _encostas_de_blocos(self, pos: Coordenada) -> set[str]:
        return {a.id for a in areas_no_ponto(pos, self.areas_deslizamento, margem_blocos_km=self.margem_blocos_km) if a.queda_de_blocos}

    def _relatar_queda(self, dados: Instantaneo, insc: Inscrito) -> None:
        """Morador ouviu estalo ou viu pedra nova: avisa na hora todos perto da mesma encosta.

        Não depende de chuva (as quedas do Paineiras vieram com tempo seco). Não pede
        confirmação, porque cada ida e volta do bot custa minutos.
        """
        encostas: set[str] = set()
        rotulo_reporter = ""
        for loc in insc.locais:
            achadas = self._encostas_de_blocos(loc.posicao)
            if achadas and not encostas:
                rotulo_reporter = loc.rotulo
            encostas |= achadas
        if not encostas:
            self._responder(insc.destino, txt.QUEDA_SEM_ENCOSTA)
            return
        avisados = 0
        for outro in dados.inscritos.values():
            if outro.id == insc.id or not outro.ativo or outro.canal != self.canal.nome:
                continue
            perto = next((loc for loc in outro.locais if loc.aviso_encosta and self._encostas_de_blocos(loc.posicao) & encostas), None)
            if perto is None:
                continue
            if self.canal.enviar(MensagemSaida(outro.destino, txt.queda_relatada(perto.rotulo))):
                avisados += 1
        # registro para calibrar (sem dados pessoais: só a área pública e a contagem)
        log.warning("QUEDA RELATADA areas=%s avisados=%d", ",".join(sorted(encostas)), avisados)
        self._responder(insc.destino, txt.queda_confirmada(rotulo_reporter, avisados))

    def _texto_livre(self, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        if _SAUDACOES.match(texto):
            self._responder(insc.destino, txt.SAUDACAO.format(nome=escapar(insc.nome)))
        elif _AGRADECIMENTOS.match(texto):
            self._responder(insc.destino, txt.DE_NADA)
        elif _PERGUNTA_CHUVA.search(texto):
            self._perguntar_chuva(insc, conversa, texto, explicito=False)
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
        if self._encostas_de_blocos(pos):
            self._perguntar_encosta(insc, conversa)

    # ---------------- avisos especiais de encosta de blocos (opcionais) ----------------
    def _perguntar_encosta(self, insc: Inscrito, conversa: Conversa) -> None:
        conversa.etapa = PERGUNTANDO_ENCOSTA
        self._responder(insc.destino, txt.PERGUNTA_ENCOSTA, (Botao(txt.BOTAO_ENCOSTA_SIM), Botao(txt.BOTAO_ENCOSTA_NAO)))

    def _comando_encosta(self, insc: Inscrito, conversa: Conversa) -> None:
        if not any(self._encostas_de_blocos(loc.posicao) for loc in insc.locais):
            self._responder(insc.destino, txt.ENCOSTA_SEM_LOCAL)
            return
        self._perguntar_encosta(insc, conversa)

    def _responder_encosta(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        resposta = _normalizar(texto.replace(txt.BOTAO_ENCOSTA_SIM, "sim").replace(txt.BOTAO_ENCOSTA_NAO, "não"))
        if resposta not in _SIM and resposta not in _NAO:
            self._responder(insc.destino, txt.PERGUNTA_ENCOSTA_DE_NOVO, (Botao(txt.BOTAO_ENCOSTA_SIM), Botao(txt.BOTAO_ENCOSTA_NAO)))
            return
        aceitou = resposta in _SIM
        locais = tuple(replace(loc, aviso_encosta=aceitou) if self._encostas_de_blocos(loc.posicao) else loc for loc in insc.locais)
        dados.inscritos[insc.id] = replace(insc, locais=locais)
        conversa.limpar()
        self._responder(insc.destino, txt.ENCOSTA_ATIVADA if aceitou else txt.ENCOSTA_RECUSADA, remover=True)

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

    # ---------------- direitos do titular (LGPD) ----------------
    def _confirmar_apagar(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        if texto != txt.BOTAO_APAGAR_TUDO and _normalizar(texto) not in {"apagar", "apagar tudo", "sim"}:
            conversa.limpar()
            self._responder(insc.destino, txt.APAGAR_CANCELADO, remover=True)
            return
        apagar_inscrito(dados, insc.id)
        log.info("cadastro apagado a pedido")
        self._responder(insc.destino, txt.DADOS_APAGADOS, remover=True)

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

    # ---------------- trajetos: cadastro ----------------
    def _botoes_ponto(self, insc: Inscrito) -> tuple[Botao, ...]:
        return (*(Botao(loc.rotulo) for loc in insc.locais), BOTAO_LOCAL)

    def _iniciar_trajeto(self, insc: Inscrito, conversa: Conversa, arg: str) -> None:
        if len(insc.trajetos) >= Inscrito.LIMITE_TRAJETOS:
            self._responder(insc.destino, txt.LIMITE_TRAJETOS)
            return
        if self.roteador is None and self.rota_reserva is None:
            self._responder(insc.destino, txt.SEM_ROTEADOR)
            return
        if not arg:
            conversa.etapa = TRAJETO_ORIGEM
            self._responder(insc.destino, txt.PEDIR_ORIGEM, self._botoes_ponto(insc))
            return
        origem, destino = separar_origem_destino(arg)
        conversa.texto_destino = destino
        self._resolver_ponto(insc, conversa, "origem", origem)

    def _local_salvo(self, insc: Inscrito, texto: str) -> Local | None:
        alvo = _slug(texto)
        return next((loc for loc in insc.locais if _slug(loc.rotulo) == alvo), None)

    def _resolver_ponto(self, insc: Inscrito, conversa: Conversa, papel: str, texto: str) -> None:
        etapa = TRAJETO_ORIGEM if papel == "origem" else TRAJETO_DESTINO
        confirma = TRAJETO_CONFIRMA_ORIGEM if papel == "origem" else TRAJETO_CONFIRMA_DESTINO
        conversa.etapa = etapa
        salvo = self._local_salvo(insc, texto)
        if salvo is not None:
            self._ponto_do_trajeto(insc, conversa, papel, salvo.posicao)
            return
        if self.geocodificador is None:
            self._responder(insc.destino, txt.SEM_GEOCODIFICADOR, self._botoes_ponto(insc))
            return
        try:
            achados = self.geocodificador.buscar(texto)
        except Exception:
            log.warning("geocodificação falhou", exc_info=True)
            self._responder(insc.destino, txt.ERRO_BUSCA, self._botoes_ponto(insc))
            return
        dentro = [a for a in achados if self.area.contem(a.posicao)]
        if not achados:
            self._responder(insc.destino, txt.nao_achei(texto), self._botoes_ponto(insc))
        elif not dentro:
            self._responder(insc.destino, txt.FORA_DA_AREA.format(raio=int(self.area.raio_km)), self._botoes_ponto(insc))
        else:
            melhor = dentro[0]
            conversa.etapa, conversa.posicao_pendente, conversa.descricao_pendente = confirma, melhor.posicao, melhor.descricao
            self._responder(
                insc.destino,
                txt.confirmar_ponto(melhor.descricao, papel),
                (Botao(txt.BOTAO_SIM), Botao(txt.BOTAO_NAO)),
                mapa=melhor.posicao,
            )

    def _confirmar_ponto(self, insc: Inscrito, conversa: Conversa, papel: str, texto: str) -> None:
        resposta = _normalizar(texto.replace(txt.BOTAO_SIM, "sim").replace(txt.BOTAO_NAO, "não"))
        if resposta in _SIM and conversa.posicao_pendente is not None:
            self._ponto_do_trajeto(insc, conversa, papel, conversa.posicao_pendente)
        elif resposta in _NAO:
            conversa.etapa = TRAJETO_ORIGEM if papel == "origem" else TRAJETO_DESTINO
            conversa.posicao_pendente = conversa.descricao_pendente = None
            self._responder(insc.destino, txt.NAO_ERA.split("\n", 1)[0] + "\n" + txt.JEITOS_DE_MANDAR_PONTO, self._botoes_ponto(insc))
        elif len(texto) >= 3:
            self._resolver_ponto(insc, conversa, papel, texto)  # mandou outro endereço direto
        else:
            self._responder(insc.destino, txt.CONFIRMAR_DE_NOVO, (Botao(txt.BOTAO_SIM), Botao(txt.BOTAO_NAO)))

    def _ponto_do_trajeto(self, insc: Inscrito, conversa: Conversa, papel: str, pos: Coordenada) -> None:
        conversa.posicao_pendente = conversa.descricao_pendente = None
        if not self.area.contem(pos):
            conversa.etapa = TRAJETO_ORIGEM if papel == "origem" else TRAJETO_DESTINO
            self._responder(insc.destino, txt.FORA_DA_AREA.format(raio=int(self.area.raio_km)), self._botoes_ponto(insc))
            return
        if papel == "origem":
            conversa.origem = pos
            if conversa.texto_destino:
                pendente, conversa.texto_destino = conversa.texto_destino, None
                self._resolver_ponto(insc, conversa, "destino", pendente)
            else:
                conversa.etapa = TRAJETO_DESTINO
                self._responder(insc.destino, txt.PEDIR_DESTINO, self._botoes_ponto(insc))
            return
        if conversa.origem is None:  # não deveria acontecer; recomeça com segurança
            self._iniciar_trajeto(insc, conversa, "")
            return
        if conversa.origem.distancia_km(pos) < DISTANCIA_MINIMA_KM:
            conversa.etapa = TRAJETO_DESTINO
            self._responder(insc.destino, txt.PERTO_DEMAIS, self._botoes_ponto(insc))
            return
        conversa.destino = pos
        conversa.etapa = TRAJETO_SENTIDO
        self._responder(insc.destino, txt.PEDIR_SENTIDO, (Botao(txt.BOTAO_SO_IDA), Botao(txt.BOTAO_IDA_E_VOLTA)))

    def _receber_sentido(self, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        t = _normalizar(texto)
        if "volta" in t:
            conversa.ida_e_volta = True
        elif "ida" in t or "so" in t.split() or "só" in t.split():
            conversa.ida_e_volta = False
        else:
            self._responder(insc.destino, txt.SENTIDO_DE_NOVO, (Botao(txt.BOTAO_SO_IDA), Botao(txt.BOTAO_IDA_E_VOLTA)))
            return
        conversa.etapa = TRAJETO_HORARIOS
        pedido = txt.PEDIR_HORAS_IDA_E_VOLTA if conversa.ida_e_volta else txt.PEDIR_HORA_IDA
        self._responder(insc.destino, pedido, (Botao(txt.BOTAO_SEM_HORARIO),))

    def _receber_horarios(self, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        horarios = ler_horarios(texto)
        if horarios is None:
            self._responder(insc.destino, txt.HORARIO_INVALIDO, (Botao(txt.BOTAO_SEM_HORARIO),))
            return
        conversa.hora_ida = horarios[0] if horarios else None
        conversa.hora_volta = horarios[1] if conversa.ida_e_volta and len(horarios) > 1 else None
        conversa.etapa = TRAJETO_NOME
        self._responder(insc.destino, txt.PEDIR_NOME_TRAJETO, tuple(Botao(s) for s in txt.SUGESTOES_NOME_TRAJETO))

    def _tracar(self, origem: Coordenada, destino: Coordenada) -> tuple[RotaEncontrada, bool]:
        """Rota pelas ruas; se o roteador falhar, linha reta (e avisa)."""
        if self.roteador is not None:
            try:
                return self.roteador.rota(origem, destino), False
            except Exception as e:
                log.warning("roteador falhou: %s", e)
        if self.rota_reserva is None:
            raise RuntimeError("sem roteador disponível")
        return self.rota_reserva(origem, destino), True

    def _receber_nome_trajeto(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        rotulo = _limpar_rotulo(texto)
        if not rotulo:
            self._responder(insc.destino, txt.NOME_TRAJETO_INVALIDO, tuple(Botao(s) for s in txt.SUGESTOES_NOME_TRAJETO))
            return
        if conversa.origem is None or conversa.destino is None:
            conversa.limpar()
            self._iniciar_trajeto(insc, conversa, "")
            return
        rota, linha_reta = self._tracar(conversa.origem, conversa.destino)
        ids = {t.id for t in insc.trajetos}
        base = _slug(rotulo)
        novo_id, n = base, 2
        while novo_id in ids:
            novo_id, n = f"{base}-{n}", n + 1
        try:
            trajeto = Trajeto(
                novo_id,
                rotulo,
                rota.pontos,
                rota.distancia_km,
                rota.duracao_min,
                conversa.ida_e_volta,
                conversa.hora_ida,
                conversa.hora_volta,
            )
            dados.inscritos[insc.id] = insc.com_trajeto(trajeto)
        except ErroDominio as e:
            self._responder(insc.destino, escapar(str(e)))
            return
        conversa.limpar()
        self._responder(insc.destino, txt.trajeto_salvo(trajeto, linha_reta), remover=True)

    # ---------------- trajetos: consulta e remoção ----------------
    def _indice_trajeto(self, insc: Inscrito, texto: str) -> int | None:
        numero = _numero_no_inicio(texto)
        if numero is not None and 1 <= numero <= len(insc.trajetos):
            return numero - 1
        alvo = _chave_busca(texto)
        nomes = [_chave_busca(t.rotulo) for t in insc.trajetos]
        exato = next((i for i, n in enumerate(nomes) if n == alvo and n != "--"), None)
        if exato is not None:
            return exato
        # "vai chover no trabalho?" contém o nome "trabalho": fica com o nome mais longo que aparece
        contidos = [(len(n), i) for i, n in enumerate(nomes) if n != "--" and n in alvo]
        return max(contidos)[1] if contidos else None

    def _botoes_trajetos(self, insc: Inscrito, remover: bool = False) -> tuple[Botao, ...]:
        return (
            *(Botao(txt.botao_trajeto(i, t.rotulo, remover)) for i, t in enumerate(insc.trajetos)),
            Botao(txt.BOTAO_CANCELAR),
        )

    def _escolher_trajeto_para(self, insc: Inscrito, conversa: Conversa, etapa: str, pergunta: str) -> None:
        if not insc.trajetos:
            conversa.limpar()
            self._responder(insc.destino, txt.SEM_TRAJETOS)
            return
        conversa.etapa = etapa
        remover = etapa == ESCOLHENDO_REMOCAO_TRAJETO
        self._responder(insc.destino, pergunta.format(lista=txt.lista_trajetos(insc)), self._botoes_trajetos(insc, remover))

    def _perguntar_chuva(self, insc: Inscrito, conversa: Conversa, texto: str, explicito: bool) -> None:
        if not insc.trajetos:
            self._responder(insc.destino, txt.SEM_TRAJETOS)
            return
        indice = self._indice_trajeto(insc, texto) if texto else None
        if indice is None and len(insc.trajetos) == 1:
            indice = 0
        if indice is None:
            self._escolher_trajeto_para(insc, conversa, ESCOLHENDO_TRAJETO, txt.ESCOLHER_TRAJETO)
            return
        self._responder_chuva(insc, insc.trajetos[indice])

    def _responder_chuva(self, insc: Inscrito, trajeto: Trajeto) -> None:
        if self.consultor is None:
            self._responder(insc.destino, txt.SEM_ROTEADOR, remover=True)
            return
        self._responder(insc.destino, txt.resposta_trajeto(self.consultor.consultar(trajeto)), remover=True)

    def _escolher_trajeto(self, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        if _normalizar(texto) in {"cancelar", "nenhum", "deixa", "nao", "não"}:
            conversa.limpar()
            self._responder(insc.destino, txt.REMOCAO_CANCELADA.replace("removi", "consultei"), remover=True)
            return
        indice = self._indice_trajeto(insc, texto)
        if indice is None:
            self._responder(insc.destino, txt.TRAJETO_INVALIDO.format(lista=txt.lista_trajetos(insc)), self._botoes_trajetos(insc))
            return
        conversa.limpar()
        self._responder_chuva(insc, insc.trajetos[indice])

    def _escolher_remocao_trajeto(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        if _normalizar(texto) in {"cancelar", "nenhum", "deixa", "nao", "não"}:
            conversa.limpar()
            self._responder(insc.destino, txt.REMOCAO_CANCELADA, remover=True)
            return
        self._remover_trajeto(dados, insc, conversa, texto)

    def _remover_trajeto(self, dados: Instantaneo, insc: Inscrito, conversa: Conversa, texto: str) -> None:
        if not insc.trajetos:
            conversa.limpar()
            self._responder(insc.destino, txt.SEM_TRAJETOS)
            return
        indice = self._indice_trajeto(insc, texto)
        if indice is None:
            conversa.etapa = ESCOLHENDO_REMOCAO_TRAJETO
            self._responder(
                insc.destino, txt.TRAJETO_INVALIDO.format(lista=txt.lista_trajetos(insc)), self._botoes_trajetos(insc, remover=True)
            )
            return
        removido = insc.trajetos[indice]
        dados.inscritos[insc.id] = insc.sem_trajeto(indice)
        conversa.limpar()
        self._responder(insc.destino, txt.TRAJETO_REMOVIDO.format(rotulo=escapar(removido.rotulo)), remover=True)
