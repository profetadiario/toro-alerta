"""Entidades e objetos de valor do domínio.

Regras deste módulo:
- nada de I/O (rede, disco, relógio);
- objetos imutáveis (frozen) e que se validam ao nascer;
- unidades sempre explícitas no nome (mm, km, m, dbz).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, time
from enum import IntEnum, StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # evita import circular: areas_risco usa Coordenada daqui
    from .areas_risco import AreaRisco

RAIO_TERRA_KM = 6371.0


class ErroDominio(ValueError):
    """Valor inválido para uma regra de negócio."""


class NivelRisco(IntEnum):
    NORMAL = 0
    ATENCAO = 1
    ALERTA = 2
    PERIGO = 3


@dataclass(frozen=True, slots=True)
class Coordenada:
    lat: float
    lon: float

    def __post_init__(self) -> None:
        if not (math.isfinite(self.lat) and -90 <= self.lat <= 90):
            raise ErroDominio(f"latitude inválida: {self.lat}")
        if not (math.isfinite(self.lon) and -180 <= self.lon <= 180):
            raise ErroDominio(f"longitude inválida: {self.lon}")

    def distancia_km(self, outra: Coordenada) -> float:
        p1, p2 = math.radians(self.lat), math.radians(outra.lat)
        dp = p2 - p1
        dl = math.radians(outra.lon - self.lon)
        a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
        return 2 * RAIO_TERRA_KM * math.asin(min(1.0, math.sqrt(a)))


@dataclass(frozen=True, slots=True)
class Estacao:
    id: int
    nome: str
    posicao: Coordenada


@dataclass(frozen=True, slots=True)
class Acumulados:
    """Chuva somada em janelas móveis até `ultimo_dado` (UTC)."""

    mm_1h: float
    mm_3h: float
    mm_24h: float
    mm_72h: float
    mm_7d: float
    ultimo_dado: datetime
    mm_12h: float | None = None  # None quando a fonte não informou a janela
    # a série horária tem buraco nas últimas 24 h (o total ao vivo diz que choveu mais)
    serie_incompleta: bool = False

    def __post_init__(self) -> None:
        janelas = (self.mm_1h, self.mm_3h, self.mm_24h, self.mm_72h, self.mm_7d, self.mm_12h or 0.0)
        if any(v < 0 or not math.isfinite(v) for v in janelas):
            raise ErroDominio(f"acumulado inválido: {janelas}")
        if self.ultimo_dado.tzinfo is None:
            raise ErroDominio("ultimo_dado precisa de fuso horário")


@dataclass(frozen=True, slots=True)
class LeituraPluviometro:
    estacao: Estacao
    acumulados: Acumulados | None
    # leituras recentes do total de 24 h ao vivo [(atualizado, mm)], para a próxima rodada
    historico_24h: tuple[tuple[datetime, float], ...] = ()

    def recente(self, agora: datetime, tolerancia_min: int) -> bool:
        if self.acumulados is None:
            return False
        idade = (agora - self.acumulados.ultimo_dado).total_seconds() / 60
        return idade <= tolerancia_min


@dataclass(frozen=True, slots=True)
class EstacaoNivelRio:
    id: int
    nome: str
    posicao: Coordenada
    nivel_m: float | None
    cota_atencao_m: float | None
    cota_alerta_m: float | None
    cota_transbordamento_m: float | None
    # quanto o nível mudou por hora (m/h, positivo = subindo), pela última ~1 h de
    # leituras; None quando não há histórico suficiente
    subida_m_h: float | None = None


@dataclass(frozen=True, slots=True)
class AmostraRadar:
    """Resumo do radar num círculo em volta de um ponto."""

    dbz_max: int | None
    km_ate_nucleo_forte: float | None


@dataclass(frozen=True, slots=True)
class PrevisaoRadar:
    """O que o radar diz sobre a próxima hora num ponto (extrapolando o movimento da chuva).

    `min_ate_parar`/`min_ate_chegar` ficam None quando não dá para estimar
    dentro do horizonte (ou não se aplicam).
    """

    mm_h_agora: float
    chovendo: bool
    min_ate_parar: int | None = None
    min_ate_chegar: int | None = None
    movimento_conhecido: bool = False  # False: não deu para estimar para onde a chuva vai
    # chuva moderada ou mais forte que hoje está a poucos km e vem na direção do ponto
    min_ate_moderada: int | None = None
    vindo_de: str | None = None  # "noroeste", "sul"... de onde a chuva vem
    crescendo: bool = False  # a célula que vem ficou mais forte entre os dois últimos quadros


@dataclass(frozen=True, slots=True)
class PontoAlagamento:
    id: str
    nome: str
    bairro: str
    posicao: Coordenada
    datas: tuple[str, ...]
    # menor chuva em 1 h (mm) entre os temporais em que o ponto alagou; None = sem dado
    limite_1h_mm: float | None = None
    # alaga quando o Paraibuna enche (represamento ou transbordamento)
    pelo_rio: bool = False


@dataclass(frozen=True, slots=True)
class Local:
    """Lugar monitorado de um inscrito."""

    id: str
    rotulo: str
    posicao: Coordenada
    perto_do_rio: bool
    # a pessoa aceitou os avisos especiais da encosta de queda de blocos perto dali
    aviso_encosta: bool = False

    def __post_init__(self) -> None:
        if not 1 <= len(self.rotulo) <= 30:
            raise ErroDominio("o nome do local precisa ter de 1 a 30 caracteres")


class ModoAviso(StrEnum):
    SIMPLES = "simples"  # frases curtas, sem números
    DETALHADO = "detalhado"  # números de chuva, margem para alagar, histórico


@dataclass(frozen=True, slots=True)
class Trajeto:
    """Caminho que a pessoa costuma fazer (ex.: casa → trabalho), com horários opcionais.

    `rota` é uma amostra de pontos ao longo do caminho (saída e chegada inclusas),
    já simplificada: é nela que a previsão de chuva é consultada.
    """

    id: str
    rotulo: str
    rota: tuple[Coordenada, ...]
    distancia_km: float
    duracao_min: int
    ida_e_volta: bool = False
    hora_ida: time | None = None
    hora_volta: time | None = None

    LIMITE_PONTOS = 12

    def __post_init__(self) -> None:
        if not 1 <= len(self.rotulo) <= 30:
            raise ErroDominio("o nome do trajeto precisa ter de 1 a 30 caracteres")
        if not 2 <= len(self.rota) <= self.LIMITE_PONTOS:
            raise ErroDominio(f"a rota precisa ter de 2 a {self.LIMITE_PONTOS} pontos")
        if not (math.isfinite(self.distancia_km) and 0 <= self.distancia_km <= 200):
            raise ErroDominio(f"distância inválida: {self.distancia_km}")
        if not 0 <= self.duracao_min <= 600:
            raise ErroDominio(f"duração inválida: {self.duracao_min}")
        if self.hora_volta is not None and not self.ida_e_volta:
            raise ErroDominio("horário de volta só faz sentido em trajeto de ida e volta")

    @property
    def origem(self) -> Coordenada:
        return self.rota[0]

    @property
    def destino(self) -> Coordenada:
        return self.rota[-1]


@dataclass(frozen=True, slots=True)
class Inscrito:
    id: str  # ex.: "telegram:123456"
    canal: str
    destino: str
    nome: str
    locais: tuple[Local, ...] = ()
    ativo: bool = True
    trajetos: tuple[Trajeto, ...] = ()
    modo: ModoAviso = ModoAviso.SIMPLES

    LIMITE_LOCAIS = 5
    LIMITE_TRAJETOS = 5

    def com_local(self, local: Local) -> Inscrito:
        if len(self.locais) >= self.LIMITE_LOCAIS:
            raise ErroDominio(f"limite de {self.LIMITE_LOCAIS} locais por pessoa")
        return replace(self, locais=(*self.locais, local))

    def sem_local(self, indice: int) -> Inscrito:
        if not 0 <= indice < len(self.locais):
            raise ErroDominio("local inexistente")
        return replace(self, locais=tuple(loc for i, loc in enumerate(self.locais) if i != indice))

    def com_trajeto(self, trajeto: Trajeto) -> Inscrito:
        if len(self.trajetos) >= self.LIMITE_TRAJETOS:
            raise ErroDominio(f"limite de {self.LIMITE_TRAJETOS} trajetos por pessoa")
        return replace(self, trajetos=(*self.trajetos, trajeto))

    def sem_trajeto(self, indice: int) -> Inscrito:
        if not 0 <= indice < len(self.trajetos):
            raise ErroDominio("trajeto inexistente")
        return replace(self, trajetos=tuple(t for i, t in enumerate(self.trajetos) if i != indice))

    def desativado(self) -> Inscrito:
        return replace(self, ativo=False)

    def reativado(self) -> Inscrito:
        return replace(self, ativo=True)

    def com_modo(self, modo: ModoAviso) -> Inscrito:
        return replace(self, modo=modo)


class CodigoMotivo(StrEnum):
    CHUVA_1H_PERIGO = "chuva_1h_perigo"
    CHUVA_3H_PERIGO = "chuva_3h_perigo"
    CHUVA_1H_SOLO_ENCHARCADO = "chuva_1h_solo_encharcado"
    CHUVA_1H_ALERTA = "chuva_1h_alerta"
    SOLO_ENCHARCADO = "solo_encharcado"
    RIO_7D_PERIGO = "rio_7d_perigo"
    RIO_7D_ALERTA = "rio_7d_alerta"
    RIO_7D_ATENCAO = "rio_7d_atencao"
    RADAR_FORTE_NO_LOCAL = "radar_forte_no_local"
    RADAR_FORTE_SEM_CHUVA_NO_CHAO = "radar_forte_sem_chuva_no_chao"
    RADAR_NUCLEO_PROXIMO = "radar_nucleo_proximo"
    RADAR_MODERADO_PROXIMO = "radar_moderado_proximo"
    RADAR_MODERADO_CHEGANDO = "radar_moderado_chegando"
    RIO_TRANSBORDAMENTO = "rio_transbordamento"
    RIO_ALERTA = "rio_alerta"
    RIO_ATENCAO = "rio_atencao"
    MARGEM_PARA_ALAGAR = "margem_para_alagar"
    PONTOS_PROXIMOS = "pontos_proximos"
    DESLIZAMENTO_PERIGO = "deslizamento_perigo"
    DESLIZAMENTO_ALERTA = "deslizamento_alerta"
    DESLIZAMENTO_ATENCAO = "deslizamento_atencao"
    AREA_INUNDACAO = "area_inundacao"


@dataclass(frozen=True, slots=True)
class Motivo:
    codigo: CodigoMotivo
    nivel: NivelRisco
    valores: dict[str, float | str] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CondicoesLocais:
    """Tudo o que as regras precisam saber sobre um ponto, já coletado."""

    chuva: Acumulados | None
    estacoes_usadas: tuple[str, ...]
    radar_local: AmostraRadar | None
    radar_aproximacao: AmostraRadar | None
    rio: EstacaoNivelRio | None
    pontos_proximos: tuple[PontoAlagamento, ...]
    # áreas de risco mapeadas pela Defesa Civil que contêm o ponto (as duas frentes)
    areas_risco: tuple[AreaRisco, ...] = ()
    previsao: PrevisaoRadar | None = None
    # O mesmo ponto visto por um segundo radar, para conferir os avisos de radar.
    # `radares`: (principal, conferência), ex. ("RainViewer", "REDEMET"); vazio sem conferência.
    radares: tuple[str, ...] = ()
    conferencia_local: AmostraRadar | None = None
    conferencia_aproximacao: AmostraRadar | None = None


@dataclass(frozen=True, slots=True)
class Avaliacao:
    local: Local
    nivel: NivelRisco
    motivos: tuple[Motivo, ...]
    condicoes: CondicoesLocais
