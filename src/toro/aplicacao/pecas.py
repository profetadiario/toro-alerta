"""Rede de contenção: cada serviço externo (peça) vigiado, com aviso só ao admin.

Como funciona, sem nenhuma requisição a mais:

1. O cliente HTTP vigiado (adaptadores/http.py, ClienteHttpVigiado) anota, para
   cada chamada que o bot JÁ faz, a peça (pelo endereço), se deu certo e o tipo
   do erro. Isso pega também as reservas internas (ex.: ViaCEP que cai e o
   geocodificador segue pelo OpenStreetMap sem levantar erro).
2. No fim da rodada, `julgar` compara com o estado anterior (status.json, campo
   "pecas") e decide o que avisar ao admin:
   - peça crítica (dados de chuva/rio/radar, Telegram): falha TOTAL avisa na
     hora; falha parcial (ex.: 8 de 22 estações) avisa na 2ª rodada seguida;
   - peça de apoio (CEP, previsão, rotas, painel): avisa na 3ª rodada seguida;
   - um aviso quando cai, um quando volta e um lembrete a cada 3 h fora.
3. O mesmo estado vai para o painel (só nomes, contagens e o tipo do erro:
   nada de URL, token ou dado de alguém).

Rodada em que a peça não foi chamada (ex.: ninguém buscou CEP) não muda nada.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

CRITICA = "critica"
APOIO = "apoio"
PARCIAL_A_PARTIR = 0.3  # 30% das chamadas falhando já é falha parcial
LEMBRAR_A_CADA = timedelta(hours=3)


@dataclass(frozen=True)
class Peca:
    id: str
    nome: str
    trechos: tuple[str, ...]  # pedaços do endereço que identificam a peça
    tipo: str
    efeito: str  # o que acontece com os avisos enquanto ela está fora (o plano B)
    erro_4xx_e_falha: bool = True  # no Telegram, 4xx é problema de um chat só, não queda


PECAS: tuple[Peca, ...] = (
    Peca(
        "cemaden_estacoes",
        "Cemaden: lista e chuva ao vivo dos pluviômetros",
        ("resources.cemaden.gov.br/dados/311",),
        CRITICA,
        "os pluviômetros seguem com o último dado bom (até 90 min) e o radar",
    ),
    Peca(
        "cemaden_serie",
        "Cemaden: chuva hora a hora das estações",
        ("mapservices.cemaden.gov.br",),
        CRITICA,
        "a estação sem série usa o total de 24 h ao vivo ou o último dado bom",
    ),
    Peca(
        "cemaden_rio",
        "Cemaden: nível do Rio Paraibuna",
        ("resources.cemaden.gov.br/dados/327",),
        CRITICA,
        "o rio usa a última leitura boa por 1h30 e o nível dos avisos não baixa",
    ),
    Peca(
        "radar",
        "RainViewer: radar de chuva",
        ("rainviewer.com",),
        CRITICA,
        "os avisos seguem só com os pluviômetros (e o radar reserva, se houver)",
    ),
    Peca(
        "radar_reserva",
        "REDEMET: radar da Aeronáutica (reserva)",
        ("redemet.decea.mil.br",),
        APOIO,
        "sem confirmação do radar reserva; a RainViewer segue sozinha",
    ),
    Peca(
        "telegram",
        "Telegram: API do bot",
        ("api.telegram.org",),
        CRITICA,
        "avisos que não saírem são tentados de novo na próxima rodada",
        erro_4xx_e_falha=False,
    ),
    Peca(
        "worker",
        "Cloudflare: worker (fila, vigia e painel)",
        ("/getUpdates", "/vigia", "/painel"),
        APOIO,
        "o vigia fica no modo seguro (30 min) e o painel para de atualizar",
    ),
    Peca("viacep", "ViaCEP: busca de CEP", ("viacep.com.br",), APOIO, "o CEP é buscado no OpenStreetMap"),
    Peca(
        "nominatim",
        "OpenStreetMap: busca de endereço",
        ("nominatim.openstreetmap.org",),
        APOIO,
        "cadastro por endereço falha; o botão de localização continua",
    ),
    Peca("previsao", "Open-Meteo: previsão dos trajetos", ("api.open-meteo.com",), APOIO, "o trajeto responde sem previsão"),
    Peca("rotas", "OSRM: rotas dos trajetos", ("project-osrm.org",), APOIO, "o trajeto usa linha reta entre os pontos"),
)
POR_ID = {p.id: p for p in PECAS}


def peca_da_url(url: str) -> Peca | None:
    for p in PECAS:
        if any(t in url for t in p.trechos):
            return p
    return None


_HTTP = re.compile(r"HTTP (\d{3})")


def tipo_do_erro(e: BaseException) -> tuple[str, int | None]:
    """Erro -> (texto curto sem endereço nem token, código HTTP)."""
    texto = str(e)
    m = _HTTP.search(texto)
    if m:
        return f"HTTP {m.group(1)}", int(m.group(1))
    baixo = texto.lower()
    if "timed out" in baixo or "timeout" in baixo:
        return "tempo esgotado", None
    if isinstance(e, ValueError):  # JSON cortado ou formato inesperado
        return "resposta inválida", None
    if "falhou após" in baixo or "urlopen" in baixo or "connection" in baixo:
        return "sem conexão", None
    return type(e).__name__, None


@dataclass
class Contagem:
    ok: int = 0
    falhas: int = 0
    erro: str = ""


@dataclass
class Registro:
    """O que cada peça fez nesta rodada (seguro entre threads: a coleta é paralela)."""

    por_peca: dict[str, Contagem] = field(default_factory=dict)
    _trava: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def anotar(self, url: str, erro: BaseException | None) -> None:
        peca = peca_da_url(url)
        if peca is None:
            return
        with self._trava:
            c = self.por_peca.setdefault(peca.id, Contagem())
            if erro is None:
                c.ok += 1
                return
            texto, codigo = tipo_do_erro(erro)
            if codigo is not None and 400 <= codigo < 500 and codigo != 429 and not peca.erro_4xx_e_falha:
                c.ok += 1  # o serviço respondeu; o problema é daquele pedido
                return
            c.falhas += 1
            c.erro = texto


@dataclass(frozen=True)
class AvisoPeca:
    peca: Peca
    tipo: str  # "caiu" | "lembrete" | "voltou"
    erro: str
    falhas: int
    chamadas: int
    desde: datetime | None


def _data(texto: Any) -> datetime | None:
    try:
        d = datetime.fromisoformat(str(texto))
    except ValueError:
        return None
    return d if d.tzinfo else None


def julgar(agora: datetime, rodada: Registro, anterior: dict[str, Any] | None) -> tuple[dict[str, dict[str, Any]], list[AvisoPeca]]:
    """Estado novo por peça (vai para o status.json) e o que avisar ao admin."""
    velho = anterior if isinstance(anterior, dict) else {}
    estado: dict[str, dict[str, Any]] = {}
    avisos: list[AvisoPeca] = []
    for peca in PECAS:
        bruto = velho.get(peca.id)
        antes: dict[str, Any] = bruto if isinstance(bruto, dict) else {}
        c = rodada.por_peca.get(peca.id)
        if c is None:  # não foi chamada nesta rodada: nada muda
            if antes:
                estado[peca.id] = antes
            continue
        chamadas = c.ok + c.falhas
        seguidas = int(antes.get("seguidas") or 0)
        desde = _data(antes.get("fora_desde"))
        avisado = _data(antes.get("avisado_em"))
        ultima_ok = _data(antes.get("ultima_ok"))
        fracao = c.falhas / chamadas if chamadas else 0
        if c.falhas and fracao >= PARCIAL_A_PARTIR:
            total = c.ok == 0
            seguidas += 1
            desde = desde or agora
            precisa = (total or seguidas >= 2) if peca.tipo == CRITICA else seguidas >= 3
            if avisado is None and precisa:
                avisos.append(AvisoPeca(peca, "caiu", c.erro, c.falhas, chamadas, desde))
                avisado = agora
            elif avisado is not None and agora - avisado >= LEMBRAR_A_CADA:
                avisos.append(AvisoPeca(peca, "lembrete", c.erro, c.falhas, chamadas, desde))
                avisado = agora
            situacao = "fora" if total else "parcial"
        else:
            if avisado is not None:
                avisos.append(AvisoPeca(peca, "voltou", "", c.falhas, chamadas, desde))
            seguidas, desde, avisado = 0, None, None
            situacao = "ok"
            if c.ok:
                ultima_ok = agora
        estado[peca.id] = {
            "situacao": situacao,
            "chamadas": chamadas,
            "falhas": c.falhas,
            "erro": c.erro if c.falhas else "",
            "seguidas": seguidas,
            "fora_desde": desde.isoformat() if desde else None,
            "avisado_em": avisado.isoformat() if avisado else None,
            "ultima_ok": ultima_ok.isoformat() if ultima_ok else None,
        }
    return estado, avisos


def avisadas(estado: dict[str, dict[str, Any]]) -> set[str]:
    """Peças com aviso ao admin em aberto (para não repetir o aviso de fonte)."""
    return {k for k, v in estado.items() if isinstance(v, dict) and v.get("avisado_em")}


def para_o_painel(estado: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Linha por peça já vista, na ordem do catálogo (só nomes, contagens e tipo do erro)."""
    saida = []
    for p in PECAS:
        s = estado.get(p.id)
        if not isinstance(s, dict):
            continue
        saida.append(
            {
                "id": p.id,
                "nome": p.nome,
                "tipo": p.tipo,
                "situacao": s.get("situacao"),
                "chamadas": s.get("chamadas"),
                "falhas": s.get("falhas"),
                "erro": s.get("erro") or "",
                "fora_desde": s.get("fora_desde"),
                "ultima_ok": s.get("ultima_ok"),
                "efeito": p.efeito,
            }
        )
    return saida
