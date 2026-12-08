"""Reavalia os avisos de radar com as últimas 2 h de quadros da RainViewer.

A RainViewer guarda ~2 h de quadros (um a cada 10 min). Isso basta para testar o
aviso com dados reais sem esperar: para cada quadro antigo, o bot "finge" que é
aquele momento, decide se avisaria cada ponto de uma grade sobre Juiz de Fora e
confere nos quadros seguintes se a chuva moderada chegou mesmo em até 30 min.

Também grava os quadros baixados numa pasta, para repetir a mesma tempestade
depois (replay) com outros raios e limiares.
"""

from __future__ import annotations

import copy
import json
import math
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ..dominio.limiares import Limiares
from ..dominio.modelos import CondicoesLocais, Coordenada, Local, NivelRisco
from ..dominio.regras import avaliar
from ..portas import ClienteHttp
from .radar_movimento import direcao_de_origem
from .rainviewer import RadarRainViewer, pixel_global

JANELA_VERIFICACAO_MIN = 30
ALCANCES_TESTADOS_KM = (15.0, 20.0, 25.0)  # alternativas ao alcance atual do "chegando"
RAIO_PONTO_PX = 2  # o mesmo "em volta do ponto" da extrapolação (~2 km)


# ---------------- gravação e replay ----------------


def _nome_arquivo(url: str) -> str:
    if url.endswith("weather-maps.json"):
        return "meta.json"
    caminho = re.sub(r"^https?://[^/]+/", "", url)
    return re.sub(r"[^A-Za-z0-9_.-]", "_", caminho)


class ClienteHttpGravador:
    """Repassa as chamadas ao cliente de verdade e guarda cada resposta na pasta."""

    def __init__(self, http: ClienteHttp, pasta: Path) -> None:
        self.http, self.pasta = http, pasta
        pasta.mkdir(parents=True, exist_ok=True)

    def obter_bytes(self, url: str, params: dict[str, Any] | None = None, cabecalhos: dict[str, str] | None = None) -> bytes:
        dados = self.http.obter_bytes(url, params)
        (self.pasta / _nome_arquivo(url)).write_bytes(dados)
        return dados

    def obter_json(self, url: str, params: dict[str, Any] | None = None, cabecalhos: dict[str, str] | None = None) -> Any:
        dados = self.http.obter_json(url, params, cabecalhos)
        (self.pasta / _nome_arquivo(url)).write_text(json.dumps(dados))
        return dados

    def enviar_json(self, url: str, corpo: dict[str, Any], cabecalhos: dict[str, str] | None = None) -> Any:
        raise NotImplementedError("só leitura: a reavaliação do radar não envia nada")


class ClienteHttpPasta:
    """Responde com o que foi gravado por ClienteHttpGravador (sem rede)."""

    def __init__(self, pasta: Path) -> None:
        self.pasta = pasta

    def obter_bytes(self, url: str, params: dict[str, Any] | None = None, cabecalhos: dict[str, str] | None = None) -> bytes:
        arquivo = self.pasta / _nome_arquivo(url)
        if not arquivo.exists():
            raise FileNotFoundError(f"quadro não gravado: {arquivo.name}")
        return arquivo.read_bytes()

    def obter_json(self, url: str, params: dict[str, Any] | None = None, cabecalhos: dict[str, str] | None = None) -> Any:
        return json.loads(self.obter_bytes(url, params, cabecalhos))

    def enviar_json(self, url: str, corpo: dict[str, Any], cabecalhos: dict[str, str] | None = None) -> Any:
        raise NotImplementedError("só leitura: a reavaliação do radar não envia nada")


# ---------------- reavaliação ----------------


@dataclass
class Placar:
    """Quantas vezes um jeito de avisar acertou, errou ou deixou passar."""

    acertos: int = 0
    alarmes_falsos: int = 0
    perdidos: int = 0
    silencios_certos: int = 0

    def contar(self, avisou: bool, veio: bool) -> None:
        if avisou and veio:
            self.acertos += 1
        elif avisou:
            self.alarmes_falsos += 1
        elif veio:
            self.perdidos += 1
        else:
            self.silencios_certos += 1

    @property
    def deteccao(self) -> float | None:
        """Da chuva que veio, quanto foi avisado (POD)."""
        n = self.acertos + self.perdidos
        return self.acertos / n if n else None

    @property
    def taxa_alarme_falso(self) -> float | None:
        """Dos avisos dados, quantos não se confirmaram (FAR)."""
        n = self.acertos + self.alarmes_falsos
        return self.alarmes_falsos / n if n else None


@dataclass
class Resultado:
    quadros: int = 0  # momentos reavaliados
    amostras: int = 0  # ponto x momento (sem os pontos que já estavam com chuva moderada)
    com_chuva_vindo: int = 0
    regra_nova: Placar = field(default_factory=Placar)
    regra_antiga: Placar = field(default_factory=Placar)
    so_chegada: Placar = field(default_factory=Placar)
    # o mesmo "chegando" com outros alcances, para calibrar (aviso só se chega na janela)
    chegada_por_alcance: dict[float, Placar] = field(default_factory=dict)
    erros_tempo_min: list[float] = field(default_factory=list)  # |previsto - observado| na chegada
    # por que a regra nova deixou passar: "nasceu", "longe", "sem_movimento", "extrapolacao"
    motivos_perdidos: dict[str, int] = field(default_factory=dict)
    momentos: list[datetime] = field(default_factory=list)
    movimentos: list[str] = field(default_factory=list)  # "18:10 21 km/h do oeste" por momento

    @property
    def erro_medio_tempo_min(self) -> float | None:
        return sum(self.erros_tempo_min) / len(self.erros_tempo_min) if self.erros_tempo_min else None


def grade_de_pontos(centro: Coordenada, raio_km: float, passo_km: float) -> list[Coordenada]:
    pontos = []
    n = int(raio_km // passo_km)
    for i in range(-n, n + 1):
        for j in range(-n, n + 1):
            p = Coordenada(centro.lat + i * passo_km / 111.32, centro.lon + j * passo_km / (111.32 * math.cos(math.radians(centro.lat))))
            if centro.distancia_km(p) <= raio_km:
                pontos.append(p)
    return pontos


def _no_quadro(radar: RadarRainViewer, indice: int) -> RadarRainViewer:
    """O mesmo radar, como se o quadro `indice` fosse o mais novo (e sem atraso)."""
    r = copy.copy(radar)  # compartilha os tiles já baixados
    r.quadro = radar.quadros[indice]
    r._movimento = {}
    momento = datetime.fromtimestamp(r.quadro.time, UTC)
    r.relogio = lambda: momento
    return r


def _max_no_ponto(radar: RadarRainViewer, indice: int, ponto: Coordenada) -> float:
    gx, gy = pixel_global(ponto)
    q = radar.quadros[indice]
    lado = 2 * RAIO_PONTO_PX + 1
    return float(radar._grade(q, int(gx) - RAIO_PONTO_PX, int(gy) - RAIO_PONTO_PX, lado).max())


def _descrever_movimento(radar: RadarRainViewer, ponto: Coordenada | None, momento: datetime) -> str:
    if ponto is None:
        return f"{momento:%H:%M} —"
    vel = radar._velocidade(*pixel_global(ponto))
    if vel is None:
        return f"{momento:%H:%M} sem movimento estimado"
    km_por_px = 40075 * math.cos(math.radians(ponto.lat)) / (2**7 * 256)
    kmh = math.hypot(*vel) * km_por_px * 60
    return f"{momento:%H:%M} {kmh:.0f} km/h do {direcao_de_origem(vel) or 'parado'}"


def _por_que_perdeu(radar: RadarRainViewer, ponto: Coordenada, dbz_10km: int | None, dbz_longe: int | None, lim: Limiares) -> str:
    moderada = lim.radar_dbz_moderada
    if dbz_10km is not None and dbz_10km >= moderada:
        return "sem_movimento" if radar._velocidade(*pixel_global(ponto)) is None else "extrapolacao"
    if dbz_longe is not None and dbz_longe >= moderada:
        return "longe"
    return "nasceu"


_MOTIVOS = {
    "nasceu": "chuva que nasceu ou engrossou perto (não havia moderada a até 25 km)",
    "longe": "vinha de mais de 10 km (moderada só entre 10 e 25 km)",
    "sem_movimento": "havia moderada a até 10 km, mas não deu para estimar o movimento",
    "extrapolacao": "havia moderada a até 10 km e movimento, mas a extrapolação não a trouxe até o ponto",
}


def reavaliar(radar: RadarRainViewer, pontos: Iterable[Coordenada], lim: Limiares, raio_antigo_km: float = 25) -> Resultado:
    pontos = list(pontos)
    res = Resultado()
    quadros = radar.quadros
    for i, q in enumerate(quadros):
        futuros = [j for j in range(i + 1, len(quadros)) if 0 < quadros[j].time - q.time <= JANELA_VERIFICACAO_MIN * 60]
        if not futuros or quadros[futuros[-1]].time - q.time < JANELA_VERIFICACAO_MIN * 60 - 60:
            continue  # ainda não dá para conferir os 30 min seguintes
        agora = _no_quadro(radar, i)
        if agora._quadro_anterior() is None:
            continue  # sem quadro anterior não há movimento
        res.quadros += 1
        res.momentos.append(datetime.fromtimestamp(q.time, UTC))
        res.movimentos.append(_descrever_movimento(agora, pontos[0] if pontos else None, res.momentos[-1]))
        for ponto in pontos:
            if _max_no_ponto(radar, i, ponto) >= lim.radar_dbz_moderada:
                continue  # já está chovendo moderado: não é caso de "vai chegar"
            res.amostras += 1
            chegou_em = next(
                ((quadros[j].time - q.time) / 60 for j in futuros if _max_no_ponto(radar, j, ponto) >= lim.radar_dbz_moderada),
                None,
            )
            veio = chegou_em is not None
            res.com_chuva_vindo += veio

            local = agora.amostrar(ponto, lim.radar_raio_local_km, lim.radar_dbz_forte)
            aprox = agora.amostrar(ponto, lim.radar_raio_aproximacao_km, lim.radar_dbz_forte)
            antigo = agora.amostrar(ponto, raio_antigo_km, lim.radar_dbz_forte)
            prev = agora.previsao(ponto, lim.radar_dbz_moderada, lim.radar_raio_aproximacao_km)
            chegando = prev is not None and prev.min_ate_moderada is not None

            cond = CondicoesLocais(None, (), local, aprox, None, (), (), prev)
            nova = avaliar(Local("ponto", "ponto", ponto, False), cond, lim).nivel > NivelRisco.NORMAL
            res.regra_nova.contar(nova, veio)
            if veio and not nova:
                motivo = _por_que_perdeu(agora, ponto, aprox.dbz_max, antigo.dbz_max, lim)
                res.motivos_perdidos[motivo] = res.motivos_perdidos.get(motivo, 0) + 1
            res.regra_antiga.contar(antigo.dbz_max is not None and antigo.dbz_max >= lim.radar_dbz_moderada, veio)
            res.so_chegada.contar(chegando, veio)
            for alcance in ALCANCES_TESTADOS_KM:
                outra = agora.previsao(ponto, lim.radar_dbz_moderada, alcance)
                avisaria = outra is not None and outra.min_ate_moderada is not None and outra.min_ate_moderada <= JANELA_VERIFICACAO_MIN
                res.chegada_por_alcance.setdefault(alcance, Placar()).contar(avisaria, veio)
            if chegando and veio and prev is not None and prev.min_ate_moderada is not None and chegou_em is not None:
                res.erros_tempo_min.append(abs(prev.min_ate_moderada - chegou_em))
    return res


def _pct(v: float | None) -> str:
    return "—" if v is None else f"{v:.0%}"


def relatorio(res: Resultado) -> str:
    if res.quadros == 0:
        return "Sem quadros suficientes para reavaliar (é preciso ~1 h de radar)."
    ini, fim = min(res.momentos), max(res.momentos)
    linhas = [
        "## Reavaliação do radar (últimas ~2 h)",
        "",
        f"{res.quadros} momentos entre {ini:%d/%m %H:%M} e {fim:%H:%M} UTC · {res.amostras} casos ponto x momento · "
        f"chuva moderada chegou em até {JANELA_VERIFICACAO_MIN} min em {res.com_chuva_vindo} deles",
        "",
        "| Regra | Acertos | Alarmes falsos | Deixou passar | Detecção | Alarme falso |",
        "|---|---|---|---|---|---|",
    ]
    for nome, p in (
        ("Nova (5 km moderada, 10 km forte, chegando)", res.regra_nova),
        ('Só "chegando" (10 km, movimento)', res.so_chegada),
        *((f'Só "chegando" a até {a:g} km, em até {JANELA_VERIFICACAO_MIN} min', p) for a, p in sorted(res.chegada_por_alcance.items())),
        ("Antiga (moderada a 25 km)", res.regra_antiga),
    ):
        linhas.append(f"| {nome} | {p.acertos} | {p.alarmes_falsos} | {p.perdidos} | {_pct(p.deteccao)} | {_pct(p.taxa_alarme_falso)} |")
    erro = res.erro_medio_tempo_min
    linhas += ["", f'Erro médio do "chega em ~X min": {"—" if erro is None else f"{erro:.0f} min"}']
    linhas += ["", "Movimento estimado da chuva (UTC): " + " · ".join(res.movimentos)]
    if res.motivos_perdidos:
        linhas += ["", "Por que a regra nova deixou passar:"]
        for chave, n in sorted(res.motivos_perdidos.items(), key=lambda kv: -kv[1]):
            linhas.append(f"- {n}: {_MOTIVOS[chave]}")
    if res.com_chuva_vindo == 0:
        linhas += ["", "Não houve chuva moderada chegando na cidade nesse período: rode de novo num dia de temporal."]
    return "\n".join(linhas)
