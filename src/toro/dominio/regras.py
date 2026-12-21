"""Regras de risco de alagamento e deslizamento — funções puras.

`avaliar` recebe as condições já coletadas e devolve o nível e os motivos
estruturados. O texto para humanos fica na camada de apresentação.
"""

from __future__ import annotations

from .areas_risco import Frente
from .limiares import Limiares
from .modelos import (
    Avaliacao,
    CondicoesLocais,
    Local,
    Motivo,
)
from .modelos import (
    CodigoMotivo as C,
)
from .modelos import (
    NivelRisco as N,
)


def _regras_chuva(local: Local, cond: CondicoesLocais, lim: Limiares) -> list[Motivo]:
    c = cond.chuva
    if c is None:
        return []
    m: list[Motivo] = []
    encharcado = c.mm_72h >= lim.solo_encharcado_72h_mm

    if c.mm_1h >= lim.chuva_1h_perigo_mm:
        m.append(Motivo(C.CHUVA_1H_PERIGO, N.PERIGO, {"mm": c.mm_1h}))
    elif c.mm_3h >= lim.chuva_3h_perigo_mm:
        m.append(Motivo(C.CHUVA_3H_PERIGO, N.PERIGO, {"mm": c.mm_3h}))
    elif encharcado and c.mm_1h >= lim.chuva_1h_perigo_solo_encharcado_mm:
        m.append(Motivo(C.CHUVA_1H_SOLO_ENCHARCADO, N.PERIGO, {"mm": c.mm_1h, "mm_72h": c.mm_72h}))
    elif c.mm_1h >= lim.chuva_1h_alerta_mm:
        m.append(Motivo(C.CHUVA_1H_ALERTA, N.ALERTA, {"mm": c.mm_1h}))

    if encharcado:
        m.append(Motivo(C.SOLO_ENCHARCADO, N.ATENCAO, {"mm_72h": c.mm_72h}))

    if local.perto_do_rio:
        if c.mm_7d >= lim.rio_7d_perigo_mm:
            m.append(Motivo(C.RIO_7D_PERIGO, N.PERIGO, {"mm_7d": c.mm_7d}))
        elif c.mm_7d >= lim.rio_7d_alerta_mm:
            m.append(Motivo(C.RIO_7D_ALERTA, N.ALERTA, {"mm_7d": c.mm_7d}))
        elif c.mm_7d >= lim.rio_7d_atencao_mm:
            m.append(Motivo(C.RIO_7D_ATENCAO, N.ATENCAO, {"mm_7d": c.mm_7d}))
    return m


def _confere(m: Motivo, cond: CondicoesLocais, lim: Limiares) -> Motivo:
    """Marca no motivo de radar se o segundo radar viu o mesmo ("confirmado": "sim"/"nao").

    Só marca; nunca muda o nível nem segura o aviso. Sem segundo radar, nada muda.
    """
    if len(cond.radares) < 2:
        return m
    folga = lim.radar_conferencia_folga_dbz
    if m.codigo in (C.RADAR_FORTE_NO_LOCAL, C.RADAR_FORTE_SEM_CHUVA_NO_CHAO):
        amostra, limite = cond.conferencia_local, lim.radar_dbz_forte
    elif m.codigo is C.RADAR_NUCLEO_PROXIMO:
        amostra, limite = cond.conferencia_aproximacao, lim.radar_dbz_forte
    elif m.codigo is C.RADAR_MODERADO_PROXIMO:
        amostra, limite = cond.conferencia_local, lim.radar_dbz_moderada
    elif m.codigo is C.RADAR_MODERADO_CHEGANDO:
        amostra, limite = cond.conferencia_aproximacao, lim.radar_dbz_moderada
    else:
        return m
    if amostra is None:
        return m  # o segundo radar não conseguiu medir aqui: nem confirma nem nega
    viu = amostra.dbz_max is not None and amostra.dbz_max >= limite - folga
    extra: dict[str, float | str] = {"confirmado": "sim" if viu else "nao", "dbz_conferencia": amostra.dbz_max or 0}
    return Motivo(m.codigo, m.nivel, {**m.valores, **extra})


def _regras_radar(cond: CondicoesLocais, lim: Limiares) -> list[Motivo]:
    return [_confere(m, cond, lim) for m in _regras_radar_sem_conferencia(cond, lim)]


def _regras_radar_sem_conferencia(cond: CondicoesLocais, lim: Limiares) -> list[Motivo]:
    local, aprox = cond.radar_local, cond.radar_aproximacao
    if local and local.dbz_max is not None and local.dbz_max >= lim.radar_dbz_forte:
        # O radar vê a chuva a 1-3 km de altura e 10-20 min atrasado; célula nascendo
        # aparece forte lá em cima antes (ou sem) chover no chão. Por isso o radar
        # sozinho nunca dá PERIGO: o pluviômetro perto confirma ou segura o nível.
        c = cond.chuva
        v: dict[str, float | str] = {"dbz": local.dbz_max, "km": local.km_ate_nucleo_forte or 0.0}
        # PERIGO só quando o pluviômetro já mostra chuva de alagar (como na regra da chuva);
        # entre o alerta e isso, radar forte fica em ALERTA
        encharcado = c is not None and c.mm_72h >= lim.solo_encharcado_72h_mm
        perigo_1h = lim.chuva_1h_perigo_solo_encharcado_mm if encharcado else lim.chuva_1h_perigo_mm
        if c is not None and c.mm_1h >= perigo_1h:
            return [Motivo(C.RADAR_FORTE_NO_LOCAL, N.PERIGO, v)]
        if c is not None and c.mm_1h < lim.radar_chuva_confirma_mm:
            return [Motivo(C.RADAR_FORTE_SEM_CHUVA_NO_CHAO, N.ATENCAO, {**v, "mm": c.mm_1h})]
        return [Motivo(C.RADAR_FORTE_NO_LOCAL, N.ALERTA, v)]
    p = cond.previsao
    if aprox and aprox.km_ate_nucleo_forte is not None:
        # núcleo forte entre 5 e 10 km que, pelo movimento, já passou e está indo embora não é alerta
        indo_embora = (
            p is not None
            and p.movimento_conhecido
            and not p.chovendo
            and p.min_ate_moderada is None
            and aprox.km_ate_nucleo_forte > lim.radar_raio_local_km
        )
        if not indo_embora:
            return [Motivo(C.RADAR_NUCLEO_PROXIMO, N.ALERTA, {"km": aprox.km_ate_nucleo_forte})]
    if local and local.dbz_max is not None and local.dbz_max >= lim.radar_dbz_moderada:
        return [Motivo(C.RADAR_MODERADO_PROXIMO, N.ATENCAO, {"dbz": local.dbz_max, "raio_km": lim.radar_raio_local_km})]
    if p is not None and p.min_ate_moderada is not None:
        v = {"min": p.min_ate_moderada, "vindo_de": p.vindo_de or "", "crescendo": "sim" if p.crescendo else ""}
        return [Motivo(C.RADAR_MODERADO_CHEGANDO, N.ATENCAO, v)]
    return []


def _regras_nivel_rio(local: Local, cond: CondicoesLocais, lim: Limiares) -> list[Motivo]:
    """Nível do Paraibuna: cota e tendência.

    O rio fica dias acima da cota de alerta do Cemaden sem alagar nada; o perigo
    vem quando ele está alto E subindo rápido, ou já na cota de transbordamento.
    - transbordamento: PERIGO
    - acima da cota de alerta e subindo >= rio_subida_alerta_m_h, ou já na
      metade de cima entre a cota de alerta e a de transbordamento: ALERTA
    - acima da cota de alerta (parado ou descendo, longe de transbordar): ATENÇÃO
    - acima da cota de atenção e subindo rápido: ATENÇÃO
    """
    rio = cond.rio
    if not local.perto_do_rio or rio is None or rio.nivel_m is None:
        return []
    n = rio.nivel_m
    subindo = rio.subida_m_h is not None and rio.subida_m_h >= lim.rio_subida_alerta_m_h
    v: dict[str, float | str] = {"nivel_m": n}
    if rio.subida_m_h is not None:
        v["subida_m_h"] = round(rio.subida_m_h, 2)
    if rio.cota_transbordamento_m is not None and n >= rio.cota_transbordamento_m:
        return [Motivo(C.RIO_TRANSBORDAMENTO, N.PERIGO, {**v, "cota_m": rio.cota_transbordamento_m})]
    if rio.cota_alerta_m is not None and n >= rio.cota_alerta_m:
        perto_de_transbordar = rio.cota_transbordamento_m is not None and n >= (rio.cota_alerta_m + rio.cota_transbordamento_m) / 2
        nivel = N.ALERTA if subindo or perto_de_transbordar else N.ATENCAO
        return [Motivo(C.RIO_ALERTA, nivel, {**v, "cota_m": rio.cota_alerta_m})]
    if subindo and rio.cota_atencao_m is not None and n >= rio.cota_atencao_m:
        return [Motivo(C.RIO_ATENCAO, N.ATENCAO, {**v, "cota_m": rio.cota_atencao_m})]
    return []


def _regras_queda_blocos(cond: CondicoesLocais, lim: Limiares) -> list[Motivo]:
    """Encosta de rocha com queda de blocos: limites baixos, de 72 h e de 1 h."""
    c = cond.chuva
    areas = [a for a in cond.areas_risco if a.queda_de_blocos and a.grau >= lim.deslizamento_grau_minimo]
    if c is None or not areas:
        return []
    area = max(areas, key=lambda a: a.grau)
    v: dict[str, float | str] = {
        "grau": f"R{int(area.grau)}",
        "processo": area.processo,
        "queda_blocos": "sim",
        "mm_1h": c.mm_1h,
        "mm_24h": c.mm_24h,
        "mm_72h": c.mm_72h,
    }
    if c.mm_72h >= lim.queda_blocos_72h_vistoria_mm:
        return [Motivo(C.DESLIZAMENTO_PERIGO, N.PERIGO, v)]
    if (
        c.mm_72h >= lim.queda_blocos_72h_dormir_fora_mm
        or c.mm_24h >= lim.queda_blocos_24h_dormir_fora_mm
        or c.mm_1h >= lim.queda_blocos_1h_dormir_fora_mm
    ):
        return [Motivo(C.DESLIZAMENTO_ALERTA, N.ALERTA, v)]
    if c.mm_72h >= lim.queda_blocos_72h_atencao_mm or c.mm_1h >= lim.queda_blocos_1h_atencao_mm:
        return [Motivo(C.DESLIZAMENTO_ATENCAO, N.ATENCAO, v)]
    return []


def _regras_deslizamento(local: Local, cond: CondicoesLocais, lim: Limiares) -> list[Motivo]:
    """Chuva acumulada sobre um local dentro de área de risco geológico mapeada.

    Os avisos de queda de blocos são opcionais (a pessoa aceita no cadastro ou em
    /encosta); quem aceitou recebe o pior entre a regra de blocos e a geral.
    """
    blocos = _regras_queda_blocos(cond, lim) if local.aviso_encosta else []
    geral = _regras_deslizamento_geral(cond, lim)
    if blocos and (not geral or blocos[0].nivel >= geral[0].nivel):
        return blocos
    return geral


def _regras_deslizamento_geral(cond: CondicoesLocais, lim: Limiares) -> list[Motivo]:
    c = cond.chuva
    areas = [a for a in cond.areas_risco if a.frente is Frente.GEOLOGICA and a.grau >= lim.deslizamento_grau_minimo]
    if c is None or not areas:
        return []
    area = max(areas, key=lambda a: a.grau)
    v: dict[str, float | str] = {"grau": f"R{int(area.grau)}", "processo": area.processo, "mm_24h": c.mm_24h, "mm_72h": c.mm_72h}
    if c.mm_72h >= lim.deslizamento_72h_perigo_mm or c.mm_24h >= lim.deslizamento_24h_perigo_mm:
        return [Motivo(C.DESLIZAMENTO_PERIGO, N.PERIGO, v)]
    if c.mm_72h >= lim.deslizamento_72h_alerta_mm or c.mm_24h >= lim.deslizamento_24h_alerta_mm:
        return [Motivo(C.DESLIZAMENTO_ALERTA, N.ALERTA, v)]
    if c.mm_72h >= lim.deslizamento_72h_atencao_mm:
        return [Motivo(C.DESLIZAMENTO_ATENCAO, N.ATENCAO, v)]
    return []


def _margem(cond: CondicoesLocais, lim: Limiares, nivel: N) -> list[Motivo]:
    """Quanto ainda falta de chuva para o cenário típico de alagamento."""
    c = cond.chuva
    if c is None or nivel >= N.PERIGO:
        return []
    encharcado = c.mm_72h >= lim.solo_encharcado_72h_mm
    if nivel < N.ATENCAO and c.mm_72h < 0.6 * lim.solo_encharcado_72h_mm:
        return []
    limite_1h = lim.chuva_1h_perigo_solo_encharcado_mm if encharcado else lim.chuva_1h_perigo_mm
    falta_3h = max(0.0, lim.chuva_3h_perigo_mm - c.mm_3h)
    valores: dict[str, float | str] = {
        "mm_72h": c.mm_72h,
        "limite_1h": limite_1h,
        "falta_3h": falta_3h,
        "limite_3h": lim.chuva_3h_perigo_mm,
    }
    return [Motivo(C.MARGEM_PARA_ALAGAR, N.NORMAL, valores)]


_RIO_CHEIO = {C.RIO_7D_PERIGO, C.RIO_7D_ALERTA, C.RIO_TRANSBORDAMENTO, C.RIO_ALERTA}


def _pontos_que_costumam_alagar(cond: CondicoesLocais, lim: Limiares, motivos: list[Motivo], nivel: N) -> list[Motivo]:
    """Pontos perto que já alagaram, só quando a situação de agora se parece com a deles.

    Com o rio cheio, entram os que alagam pelo Paraibuna. Pela chuva, entram os
    que têm limite conhecido e a última hora já chegou perto dele (fração
    configurável); os sem dado de chuva só entram em PERIGO.
    """
    rio_cheio = any(m.codigo in _RIO_CHEIO and m.nivel >= N.ALERTA for m in motivos)
    mm_1h = cond.chuva.mm_1h if cond.chuva is not None else 0.0
    pelo_rio = [p for p in cond.pontos_proximos if rio_cheio and p.pelo_rio]
    pela_chuva = [
        p
        for p in cond.pontos_proximos
        if p not in pelo_rio
        and (
            (p.limite_1h_mm is not None and mm_1h >= lim.pontos_alagamento_fracao * p.limite_1h_mm)
            or (p.limite_1h_mm is None and nivel >= N.PERIGO)
        )
    ]
    pela_chuva.sort(key=lambda p: p.limite_1h_mm if p.limite_1h_mm is not None else float("inf"))
    escolhidos = (pelo_rio + pela_chuva)[:3]
    if not escolhidos:
        return []
    v: dict[str, float | str] = {"nomes": ", ".join(p.nome for p in escolhidos)}
    if pelo_rio:
        v["pelo_rio"] = "sim"
    limites = [p.limite_1h_mm for p in escolhidos if p not in pelo_rio and p.limite_1h_mm is not None]
    if limites:
        v["limite_1h"] = min(limites)
    return [Motivo(C.PONTOS_PROXIMOS, N.NORMAL, v)]


def avaliar(local: Local, cond: CondicoesLocais, lim: Limiares) -> Avaliacao:
    motivos = (
        _regras_chuva(local, cond, lim)
        + _regras_radar(cond, lim)
        + _regras_nivel_rio(local, cond, lim)
        + _regras_deslizamento(local, cond, lim)
    )
    nivel = max((m.nivel for m in motivos), default=N.NORMAL)
    motivos += _margem(cond, lim, nivel)
    inundacao = [a for a in cond.areas_risco if a.frente is Frente.HIDROLOGICA]
    if nivel >= N.ALERTA and inundacao:
        pior = max(inundacao, key=lambda a: a.grau)
        motivos.append(Motivo(C.AREA_INUNDACAO, N.NORMAL, {"grau": f"R{int(pior.grau)}"}))
    if nivel >= N.ALERTA:
        motivos += _pontos_que_costumam_alagar(cond, lim, motivos, nivel)
    motivos.sort(key=lambda m: -m.nivel)
    return Avaliacao(local=local, nivel=N(nivel), motivos=tuple(motivos), condicoes=cond)
