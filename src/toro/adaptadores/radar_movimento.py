"""Para onde a chuva está indo: estimativa de movimento entre dois quadros do radar.

A RainViewer não oferece mais previsão (nowcast) no plano gratuito, então a
gente faz a versão simples: acha o deslocamento que melhor encaixa o quadro de
20 min atrás no quadro atual e empurra a chuva de agora nessa direção. Vale para
a próxima hora, no máximo; tempestade que nasce ou morre no caminho escapa.

As grades são matrizes de dBZ (0 onde não há eco), em pixels do mapa.
"""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
from numpy.typing import NDArray

from ..dominio.modelos import PrevisaoRadar
from ..dominio.radar import dbz_para_mm_h

Grade = NDArray[np.float64]

LIMIAR_CHUVA_DBZ = 20  # ~0,6 mm/h: abaixo disso é garoa que o pluviômetro mal vê
MIN_PIXELS_COM_ECO = 25  # menos que isso não dá para dizer para onde a chuva vai
PASSO_MIN = 5
HORIZONTE_MIN = 60
SECO_POR_MIN = 15  # "parou" = 15 min seguidos sem chuva chegando
CRESCEU_DBZ = 5  # +5 dBZ em ~20 min: a célula está ganhando força
RAIO_CELULA_PX = 3

_DIRECOES = ("norte", "nordeste", "leste", "sudeste", "sul", "sudoeste", "oeste", "noroeste")


def estimar_movimento(antes: Grade, depois: Grade, max_desloc_px: int) -> tuple[float, float] | None:
    """Deslocamento (dx, dy) em pixels que leva `antes` a `depois`, ou None se não há eco suficiente."""
    if antes.shape != depois.shape:
        raise ValueError("quadros com tamanhos diferentes")
    if (antes >= LIMIAR_CHUVA_DBZ).sum() < MIN_PIXELS_COM_ECO or (depois >= LIMIAR_CHUVA_DBZ).sum() < MIN_PIXELS_COM_ECO:
        return None
    alt, larg = antes.shape
    melhor: tuple[float, float, int, int] | None = None  # (custo, desloc², dx, dy)
    for dy in range(-max_desloc_px, max_desloc_px + 1):
        for dx in range(-max_desloc_px, max_desloc_px + 1):
            # depois[y, x] ≈ antes[y - dy, x - dx]
            a = antes[max(0, -dy) : alt - max(0, dy), max(0, -dx) : larg - max(0, dx)]
            d = depois[max(0, dy) : alt - max(0, -dy), max(0, dx) : larg - max(0, -dx)]
            mascara = (a >= LIMIAR_CHUVA_DBZ) | (d >= LIMIAR_CHUVA_DBZ)
            if mascara.sum() < MIN_PIXELS_COM_ECO:
                continue
            custo = float(np.abs(a - d)[mascara].mean())
            chave = (round(custo, 6), dx * dx + dy * dy, dx, dy)
            if melhor is None or chave < melhor:
                melhor = chave
    if melhor is None:
        return None
    return float(melhor[2]), float(melhor[3])


def _max_em_volta(grade: Grade, y: float, x: float, raio_px: int) -> float | None:
    yi, xi = round(y), round(x)
    alt, larg = grade.shape
    if not (raio_px <= yi < alt - raio_px and raio_px <= xi < larg - raio_px):
        return None  # saiu da área conhecida
    return float(grade[yi - raio_px : yi + raio_px + 1, xi - raio_px : xi + raio_px + 1].max())


def direcao_de_origem(velocidade_px_min: tuple[float, float]) -> str | None:
    """De onde a chuva vem ("noroeste"...), dado para onde ela anda (pixels: x para leste, y para o sul)."""
    vx, vy = velocidade_px_min
    if math.hypot(vx, vy) < 0.05:  # ~3 km/h: praticamente parada
        return None
    rumo = math.degrees(math.atan2(-vx, vy)) % 360  # azimute da origem (-v), 0 = norte
    return _DIRECOES[round(rumo / 45) % 8]


def chegada_de_moderada(
    atual: Grade,
    y: float,
    x: float,
    velocidade_px_min: tuple[float, float],
    dbz_moderada: float,
    alcance_px: float,
    raio_px: int = 2,
) -> int | None:
    """Minutos até chegar ao ponto chuva >= `dbz_moderada` que hoje está a até `alcance_px`."""
    vx, vy = velocidade_px_min
    for k in range(PASSO_MIN, HORIZONTE_MIN + 1, PASSO_MIN):
        if math.hypot(vx * k, vy * k) > alcance_px:
            return None
        v = _max_em_volta(atual, y - vy * k, x - vx * k, raio_px)
        if v is None:
            return None
        if v >= dbz_moderada:
            return k
    return None


def esta_crescendo(
    atual: Grade,
    anterior: Grade,
    y: float,
    x: float,
    velocidade_px_min: tuple[float, float],
    minutos_entre_quadros: float,
    min_ate_chegar: int,
) -> bool:
    """A célula que vai chegar em `min_ate_chegar` ficou mais forte desde o quadro anterior?"""
    vx, vy = velocidade_px_min
    ya, xa = y - vy * min_ate_chegar, x - vx * min_ate_chegar  # onde ela está agora
    agora = _max_em_volta(atual, ya, xa, RAIO_CELULA_PX)
    antes = _max_em_volta(anterior, ya - vy * minutos_entre_quadros, xa - vx * minutos_entre_quadros, RAIO_CELULA_PX)
    return agora is not None and antes is not None and agora - antes >= CRESCEU_DBZ


def extrapolar(
    atual: Grade,
    y: float,
    x: float,
    velocidade_px_min: tuple[float, float] | None,
    raio_px: int = 2,
    dbz_moderada: float | None = None,
    alcance_px: float | None = None,
) -> PrevisaoRadar | None:
    """Chuva agora no pixel (y, x) e, se houver movimento, quando ela para ou chega.

    Com `dbz_moderada` e `alcance_px`, diz também se chuva moderada (ou mais forte)
    que está a até `alcance_px` vem na direção do ponto, e de onde.
    """
    p = _extrapolar(atual, y, x, velocidade_px_min, raio_px)
    if p is None or velocidade_px_min is None or dbz_moderada is None or alcance_px is None:
        return p
    agora = _max_em_volta(atual, y, x, raio_px)
    if agora is not None and agora >= dbz_moderada:
        return p  # já está chovendo moderado aqui: não há o que "chegar"
    k = chegada_de_moderada(atual, y, x, velocidade_px_min, dbz_moderada, alcance_px, raio_px)
    if k is None:
        return p
    return replace(p, min_ate_moderada=k, vindo_de=direcao_de_origem(velocidade_px_min))


def _extrapolar(
    atual: Grade,
    y: float,
    x: float,
    velocidade_px_min: tuple[float, float] | None,
    raio_px: int,
) -> PrevisaoRadar | None:
    agora = _max_em_volta(atual, y, x, raio_px)
    if agora is None:
        return None
    chovendo = agora >= LIMIAR_CHUVA_DBZ
    mm_h = dbz_para_mm_h(agora) if chovendo else 0.0
    if velocidade_px_min is None:
        return PrevisaoRadar(mm_h, chovendo)
    vx, vy = velocidade_px_min

    def chuva_em(k: int) -> bool | None:
        # o que estiver hoje "contra o vento" chega aqui daqui a k minutos
        v = _max_em_volta(atual, y - vy * k, x - vx * k, raio_px)
        return None if v is None else v >= LIMIAR_CHUVA_DBZ

    passos = range(PASSO_MIN, HORIZONTE_MIN + SECO_POR_MIN + 1, PASSO_MIN)
    serie = {k: chuva_em(k) for k in passos}
    if chovendo:
        for k in range(PASSO_MIN, HORIZONTE_MIN + 1, PASSO_MIN):
            janela = [serie[j] for j in range(k, k + SECO_POR_MIN + 1, PASSO_MIN)]
            if any(v is None for v in janela):
                return PrevisaoRadar(mm_h, True)  # a chuva vem de fora da área que a gente enxerga
            if not any(janela):
                return PrevisaoRadar(mm_h, True, min_ate_parar=k, movimento_conhecido=True)
        return PrevisaoRadar(mm_h, True, movimento_conhecido=True)
    for k in range(PASSO_MIN, HORIZONTE_MIN + 1, PASSO_MIN):
        v = serie[k]
        if v is None:
            return PrevisaoRadar(mm_h, False)
        if v:
            return PrevisaoRadar(mm_h, False, min_ate_chegar=k, movimento_conhecido=True)
    return PrevisaoRadar(mm_h, False, movimento_conhecido=True)
