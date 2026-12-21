"""Textos para humanos (pt-BR). Toda a redação mora aqui, longe das regras."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, time
from typing import Any

from ..dominio.areas_risco import AreaRisco
from ..dominio.modelos import Avaliacao, Inscrito, ModoAviso, Motivo, Trajeto
from ..dominio.modelos import CodigoMotivo as C
from ..dominio.modelos import NivelRisco as N
from ..dominio.politica import TipoAviso
from ..dominio.radar import dbz_para_mm_h
from ..dominio.trajetos import ChuvaNaJanela, Intensidade, RespostaTrajeto, TipoJanela
from .html import escapar

EMOJI = {N.NORMAL: "🟢", N.ATENCAO: "🟡", N.ALERTA: "🟠", N.PERIGO: "🔴"}
NOME = {N.NORMAL: "normal", N.ATENCAO: "atenção", N.ALERTA: "alerta", N.PERIGO: "perigo"}


def mm(v: float) -> str:
    return f"{v:.0f}" if v >= 10 else f"{v:.1f}".replace(".", ",")


def metros(v: float) -> str:
    return f"{v:.2f}".replace(".", ",")


def texto_motivo(m: Motivo) -> str:
    v = m.valores
    match m.codigo:
        case C.CHUVA_1H_PERIGO:
            return f"{mm(float(v['mm']))} mm na última hora — nos alagamentos de 2022–2026 bastaram ~25 mm/h"
        case C.CHUVA_3H_PERIGO:
            return f"{mm(float(v['mm']))} mm nas últimas 3 horas"
        case C.CHUVA_1H_SOLO_ENCHARCADO:
            return f"{mm(float(v['mm']))} mm na última hora com o solo encharcado ({mm(float(v['mm_72h']))} mm em 3 dias)"
        case C.CHUVA_1H_ALERTA:
            return f"{mm(float(v['mm']))} mm na última hora"
        case C.SOLO_ENCHARCADO:
            return f"solo encharcado: {mm(float(v['mm_72h']))} mm nos últimos 3 dias"
        case C.RIO_7D_PERIGO:
            return f"{mm(float(v['mm_7d']))} mm em 7 dias — nível de chuva em que o Paraibuna transbordou"
        case C.RIO_7D_ALERTA:
            return f"{mm(float(v['mm_7d']))} mm em 7 dias — o Paraibuna pode encher"
        case C.RIO_7D_ATENCAO:
            return f"{mm(float(v['mm_7d']))} mm em 7 dias"
        case C.RADAR_FORTE_NO_LOCAL:
            return f"chuva forte {_onde(v)} (~{mm(dbz_para_mm_h(float(v['dbz'])))} mm/h pelo radar)"
        case C.RADAR_FORTE_SEM_CHUVA_NO_CHAO:
            return (
                f"o radar vê uma nuvem de chuva forte {_onde(v)}, mas o pluviômetro mais perto marcou só "
                f"{mm(float(v['mm']))} mm na última hora: pode desabar ou passar sem chover"
            )
        case C.RADAR_NUCLEO_PROXIMO:
            return f"núcleo de chuva forte a {mm(float(v['km']))} km"
        case C.RADAR_MODERADO_PROXIMO:
            return f"chuva moderada a até {mm(float(v['raio_km'])).removesuffix(',0')} km"
        case C.RADAR_MODERADO_CHEGANDO:
            return "chuva moderada " + _chegando(v)
        case C.RIO_TRANSBORDAMENTO:
            return (
                f"Paraibuna em {metros(float(v['nivel_m']))} m, acima da cota de transbordamento ({metros(float(v['cota_m']))} m)"
                + _tendencia_rio(v)
            )
        case C.RIO_ALERTA:
            return (
                f"Paraibuna em {metros(float(v['nivel_m']))} m, acima da cota de alerta ({metros(float(v['cota_m']))} m)"
                + _tendencia_rio(v)
            )
        case C.RIO_ATENCAO:
            return (
                f"Paraibuna em {metros(float(v['nivel_m']))} m, acima da cota de atenção ({metros(float(v['cota_m']))} m)"
                + _tendencia_rio(v)
            )
        case C.MARGEM_PARA_ALAGAR:
            return (
                f"já choveram {mm(float(v['mm_72h']))} mm em 3 dias; {mm(float(v['limite_1h']))} mm em 1 hora "
                f"ou mais {mm(float(v['falta_3h']))} mm nas próximas 3 horas já costumam alagar"
            )
        case C.DESLIZAMENTO_PERIGO | C.DESLIZAMENTO_ALERTA | C.DESLIZAMENTO_ATENCAO if "queda_blocos" in v:
            return (
                f"{mm(float(v['mm_72h']))} mm em 3 dias, {mm(float(v['mm_24h']))} mm em 24 h e "
                f"{mm(float(v['mm_1h']))} mm na última hora junto à encosta de queda de blocos ({v['grau']}) da Defesa Civil"
            )
        case C.DESLIZAMENTO_PERIGO:
            return (
                f"risco de deslizamento: o local fica em área de risco {v['grau']} da Defesa Civil e já choveram "
                f"{mm(float(v['mm_24h']))} mm em 24 h e {mm(float(v['mm_72h']))} mm em 3 dias"
            )
        case C.DESLIZAMENTO_ALERTA:
            return (
                f"encosta encharcada: {mm(float(v['mm_72h']))} mm em 3 dias ({mm(float(v['mm_24h']))} mm em 24 h) "
                f"numa área de risco {v['grau']} de deslizamento"
            )
        case C.DESLIZAMENTO_ATENCAO:
            return f"{mm(float(v['mm_72h']))} mm em 3 dias numa área de risco {v['grau']} de deslizamento"
        case C.AREA_INUNDACAO:
            return f"o local fica numa área de risco {v['grau']} de inundação mapeada pela Defesa Civil"
        case C.PONTOS_PROXIMOS:
            return _frase_pontos(None, m)
    return m.codigo.value


# ---------------- Avisos e /status ----------------
#
# Dois jeitos de contar a mesma avaliação, à escolha de cada pessoa (/modo):
# - simples: frase curta, sem números, dizendo o que fazer;
# - detalhado: agora, última hora, quanto falta para alagar, fim da chuva e histórico.

_DESLIZAMENTO = {C.DESLIZAMENTO_PERIGO, C.DESLIZAMENTO_ALERTA, C.DESLIZAMENTO_ATENCAO}
_RIO = {C.RIO_7D_PERIGO, C.RIO_7D_ALERTA, C.RIO_7D_ATENCAO, C.RIO_TRANSBORDAMENTO, C.RIO_ALERTA, C.RIO_ATENCAO}
_RADAR_PERTO = {C.RADAR_NUCLEO_PROXIMO, C.RADAR_MODERADO_PROXIMO, C.RADAR_MODERADO_CHEGANDO, C.RADAR_FORTE_SEM_CHUVA_NO_CHAO}
# só chuva medida no chão ou rio dizem "já chegou no nível que costuma alagar"
_ALAGAMENTO_MEDIDO = {
    C.CHUVA_1H_PERIGO,
    C.CHUVA_3H_PERIGO,
    C.CHUVA_1H_SOLO_ENCHARCADO,
    C.RIO_7D_PERIGO,
    C.RIO_TRANSBORDAMENTO,
    C.RIO_ALERTA,
}


def _tendencia_rio(v: dict[str, float | str]) -> str:
    """', subindo 34 cm por hora' / ', parado' / ''. Menos de 3 cm/h conta como parado."""
    if "subida_m_h" not in v:
        return ""
    cm = round(float(v["subida_m_h"]) * 100)
    if abs(cm) < 3:
        return ", parado"
    return f", {'subindo' if cm > 0 else 'descendo'} {abs(cm)} cm por hora"


def _onde(v: dict[str, float | str]) -> str:
    km = float(v.get("km", 0) or 0)
    return "sobre o local" if km <= 1.5 else f"a {mm(km).removesuffix(',0')} km"


def _chegando(v: dict[str, float | str]) -> str:
    """'chegando do noroeste em ~15 min, ganhando força' (estimativa pelo radar)."""
    de = f" do {v['vindo_de']}" if v.get("vindo_de") else ""
    forca = ", ganhando força" if v.get("crescendo") else ""
    minutos = f" em ~{int(float(v['min']))} min" if "min" in v else ""
    return f"chegando{de}{minutos}{forca}"


EMERGENCIA = "Emergência: Bombeiros 193 · Defesa Civil 199."


def intensidade(mm_h: float) -> str:
    """Classes usuais de intensidade de chuva (mm/h)."""
    if mm_h < 2.5:
        return "fraca"
    if mm_h < 10:
        return "moderada"
    if mm_h < 50:
        return "forte"
    return "muito forte"


def _motivo_principal(av: Avaliacao) -> Motivo | None:
    return av.motivos[0] if av.motivos and av.motivos[0].nivel > N.NORMAL else None


_TITULO_BLOCOS = {
    C.DESLIZAMENTO_ATENCAO: "atenção à encosta",
    C.DESLIZAMENTO_ALERTA: "DORMIR FORA: chuva no limite da encosta",
    C.DESLIZAMENTO_PERIGO: "SAIR ATÉ A VISTORIA: risco de queda de pedras",
}
_FRASE_BLOCOS = {
    C.DESLIZAMENTO_ATENCAO: (
        "Choveu o bastante para aumentar o risco de queda de pedras. Evite os cômodos voltados para a encosta e deixe a mochila pronta."
    ),
    C.DESLIZAMENTO_ALERTA: (
        "A chuva chegou ao limite combinado para essa encosta de pedra. Durma fora e só volte 24 horas depois que a chuva parar."
    ),
    C.DESLIZAMENTO_PERIGO: ("Choveu muito sobre essa encosta de pedra. Saia do imóvel e só volte depois da vistoria da Defesa Civil."),
}


def _queda_blocos(m: Motivo) -> bool:
    return "queda_blocos" in m.valores


def _codigos(av: Avaliacao) -> set[C]:
    return {m.codigo for m in av.motivos}


def _minutos(k: int) -> str:
    return f"~{k} min" if k < 60 else "~1 hora"


def _frase_chuva(av: Avaliacao) -> str | None:
    """'Chuva moderada agora, deve passar em ~40 min' e afins (sem ponto final)."""
    p = av.condicoes.previsao
    if _chao_seco(av):
        return "Nuvem de chuva forte por perto, mas ainda sem chuva forte no chão"
    if p is not None and p.chovendo:
        frase = f"Chuva {intensidade(p.mm_h_agora)} agora"
        if p.min_ate_parar is not None:
            return f"{frase}, deve passar em {_minutos(p.min_ate_parar)}"
        if p.movimento_conhecido:
            return f"{frase}, sem sinal de parar na próxima hora"
        return frase
    chegando = next((m for m in av.motivos if m.codigo is C.RADAR_MODERADO_CHEGANDO), None)
    if chegando is not None:
        return "Chuva moderada " + _chegando(chegando.valores)
    if p is not None and p.min_ate_chegar is not None:
        return f"Chuva chegando, em {_minutos(p.min_ate_chegar)}"
    if _codigos(av) & _RADAR_PERTO:
        return "Tem chuva perto daí"
    c = av.condicoes.chuva
    if c is not None and c.mm_1h >= 1:
        return f"Chuva {intensidade(c.mm_1h)} na última hora"
    return None


def _titulo_simples(av: Avaliacao) -> str:
    principal = _motivo_principal(av)
    codigos = _codigos(av)
    p = av.condicoes.previsao
    chovendo = p is not None and p.chovendo and not _chao_seco(av)
    if principal is None:
        return "chovendo, sem risco de alagar" if chovendo else "tudo tranquilo"
    if principal.codigo in _DESLIZAMENTO and _queda_blocos(principal):
        return _TITULO_BLOCOS[principal.codigo]
    if principal.codigo in _DESLIZAMENTO:
        return "risco de deslizamento" if principal.codigo is C.DESLIZAMENTO_PERIGO else "encosta encharcada"
    if av.nivel >= N.PERIGO:
        return "RISCO DE ALAGAMENTO: rio Paraibuna cheio" if principal.codigo in _RIO else "RISCO DE ALAGAMENTO AGORA"
    if principal.codigo in _RIO:
        if av.nivel >= N.ALERTA:
            parado = principal.codigo is C.RIO_ALERTA and float(principal.valores.get("subida_m_h", 1) or 0) < 0.03
            return "rio Paraibuna perto de transbordar" if parado else "rio Paraibuna enchendo"
        return "rio Paraibuna alto" if principal.codigo is C.RIO_ALERTA else "rio Paraibuna subindo"
    if av.nivel >= N.ALERTA:
        return "chuva forte, pode alagar"
    if chovendo:
        return "chovendo, fique de olho"
    if codigos & _RADAR_PERTO or (p is not None and p.min_ate_chegar is not None):
        return "chuva chegando"
    if C.SOLO_ENCHARCADO in codigos:
        return "chão encharcado"
    return "fique de olho na chuva"


def _frase_pontos(rotulo: str | None, m: Motivo) -> str:
    """Pontos que costumam alagar, com a chuva que já bastou para isso (sem soar como "alagou agora")."""
    v = m.valores
    perto = f"Perto de {escapar(rotulo)}" if rotulo else "Perto daqui"
    nomes = escapar(str(v["nomes"]))
    if "limite_1h" in v and "pelo_rio" not in v:
        quando = f"quando chove mais de {mm(float(v['limite_1h']))} mm em 1 hora"
    elif "pelo_rio" in v and "limite_1h" not in v:
        quando = "quando o Paraibuna enche"
    elif "pelo_rio" in v:
        quando = f"com o Paraibuna cheio ou chuva de mais de {mm(float(v['limite_1h']))} mm em 1 hora"
    else:
        quando = "em chuva muito forte"
    return f"{perto}, {quando}, costuma alagar em: {nomes}"


def _corpo_simples(av: Avaliacao) -> list[str]:
    codigos = _codigos(av)
    principal = _motivo_principal(av)
    frases: list[str] = []
    chuva = _frase_chuva(av)
    if chuva:
        frases.append(chuva + ".")
    if principal is not None and principal.codigo in _DESLIZAMENTO and _queda_blocos(principal):
        frases.append(_FRASE_BLOCOS[principal.codigo])
        frases.append("Com ou sem chuva: ouviu estalo ou viu pedra nova, saia na hora e mande /queda para avisar os vizinhos.")
    elif principal is not None and principal.codigo in _DESLIZAMENTO:
        frases.append("Choveu muito nos últimos dias e a encosta onde fica esse lugar é área de risco da Defesa Civil.")
        if principal.codigo is C.DESLIZAMENTO_PERIGO:
            frases.append(
                "Se notar rachaduras novas, portas emperrando, estalos ou água barrenta brotando do chão, "
                "saia de casa e vá para um lugar seguro."
            )
        else:
            frases.append("Fique atento a rachaduras novas, estalos e água barrenta na encosta.")
    deslizamento_e_o_principal = principal is not None and principal.codigo in _DESLIZAMENTO
    if _perigo_de_alagar(av):
        frases.append("Não atravesse rua alagada, nem a pé nem de carro.")
    elif deslizamento_e_o_principal:
        pass  # o recado da encosta já foi dado acima
    elif av.nivel >= N.ALERTA:
        frases.append("Pode alagar nas próximas horas. Evite ruas que costumam encher.")
    elif av.nivel >= N.ATENCAO:
        encharcado = C.SOLO_ENCHARCADO in codigos
        frases.append("Por enquanto não deve alagar" + (", mas o chão já está encharcado." if encharcado else "."))
    if codigos & _RIO and av.nivel >= N.ALERTA and not deslizamento_e_o_principal:
        frases.append("Fique longe da beira do rio.")
    if av.nivel >= N.ALERTA:
        pontos = next((m for m in av.motivos if m.codigo is C.PONTOS_PROXIMOS), None)
        if pontos is not None:
            frases.append(_frase_pontos(av.local.rotulo, pontos) + ".")
    return frases


def _barra(fracao: float, tamanho: int = 8) -> str:
    cheios = max(0, min(tamanho, round(fracao * tamanho)))
    return "▓" * cheios + "░" * (tamanho - cheios)


def _linhas_detalhadas(av: Avaliacao) -> list[str]:
    linhas: list[str] = []
    c, p = av.condicoes.chuva, av.condicoes.previsao
    if p is not None and p.chovendo and _chao_seco(av):
        linhas.append(f"🌧️ Agora: o radar vê ~{mm(p.mm_h_agora)} mm/h no alto, mas o pluviômetro ainda não confirma")
    elif p is not None and p.chovendo:
        linhas.append(f"🌧️ Agora: chuva {intensidade(p.mm_h_agora)} (~{mm(p.mm_h_agora)} mm/h pelo radar)")
    elif p is not None and p.min_ate_chegar is not None:
        linhas.append(f"🌧️ Agora: sem chuva aqui; deve chegar em {_minutos(p.min_ate_chegar)} (estimativa pelo radar)")
    elif p is not None:
        linhas.append("🌤️ Agora: sem chuva aqui pelo radar")
    if c is not None:
        linhas.append(f"⏱️ Última hora: {mm(c.mm_1h)} mm")
    else:
        linhas.append("⏱️ Última hora: sem pluviômetro com dado recente")
    if p is not None and p.chovendo:
        if p.min_ate_parar is not None:
            linhas.append(f"⏳ Deve parar em {_minutos(p.min_ate_parar)} (estimativa pelo radar)")
        elif p.movimento_conhecido:
            linhas.append("⏳ Sem sinal de parar na próxima hora (pelo radar)")
    margem = next((m for m in av.motivos if m.codigo is C.MARGEM_PARA_ALAGAR), None)
    if margem is not None and c is not None:
        v = margem.valores
        lim_1h, lim_3h = float(v["limite_1h"]), float(v.get("limite_3h", 0) or 0)
        linhas.append(f"🌊 Pra alagar aqui: {mm(lim_1h)} mm numa hora, ou mais {mm(float(v['falta_3h']))} mm nas próximas 3 h")
        fracao = max(c.mm_1h / lim_1h if lim_1h else 0, c.mm_3h / lim_3h if lim_3h else 0)
        linhas.append(f"   Nível de risco: {_barra(fracao)} {min(100, round(fracao * 100))}% do limite")
    elif _alagamento_medido(av):
        pela_chuva = any(m.nivel >= N.PERIGO and m.codigo in _ALAGAMENTO_MEDIDO - _RIO for m in av.motivos)
        linhas.append(f"🌊 {'A chuva' if pela_chuva else 'O rio'} já chegou no nível que costuma alagar")
    if c is not None:
        partes = [f"3h {mm(c.mm_3h)} mm"]
        if c.mm_12h is not None:
            partes.append(f"12h {mm(c.mm_12h)} mm")
        partes += [f"1 dia {mm(c.mm_24h)} mm", f"3 dias {mm(c.mm_72h)} mm"]
        if av.local.perto_do_rio:
            partes.append(f"7 dias {mm(c.mm_7d)} mm")
        linhas.append("📊 Já choveu: " + " · ".join(partes))
    linhas += [f"⚠️ {texto_motivo(m)}" for m in av.motivos if m.codigo is not C.MARGEM_PARA_ALAGAR][:4]
    return linhas


def _perigo_de_alagar(av: Avaliacao) -> bool:
    return any(m.nivel >= N.PERIGO and m.codigo not in _DESLIZAMENTO for m in av.motivos)


def _chao_seco(av: Avaliacao) -> bool:
    return C.RADAR_FORTE_SEM_CHUVA_NO_CHAO in _codigos(av)


def _alagamento_medido(av: Avaliacao) -> bool:
    return any(m.nivel >= N.PERIGO and m.codigo in _ALAGAMENTO_MEDIDO for m in av.motivos)


NOME_RADAR = {"RainViewer": "radar RainViewer", "REDEMET": "radar da Aeronáutica (REDEMET)"}


def radar_confirmado(av: Avaliacao) -> bool | None:
    """True/False quando o aviso tem motivo de radar e um segundo radar conferiu; None se não houve conferência."""
    marcas = [m.valores["confirmado"] for m in av.motivos if "confirmado" in m.valores]
    if not marcas:
        return None
    return "sim" in marcas


def linha_confirmacao(av: Avaliacao) -> str | None:
    """'📡 Confirmado por: radar RainViewer e radar da Aeronáutica (REDEMET)' quando os dois viram."""
    if av.nivel < N.ATENCAO or radar_confirmado(av) is not True:
        return None
    nomes = [NOME_RADAR.get(r, f"radar {r}") for r in av.condicoes.radares]
    return "📡 Confirmado por: " + " e ".join(nomes)


def _rodape(av: Avaliacao, modo: ModoAviso) -> list[str]:
    codigos = _codigos(av)
    linhas: list[str] = []
    confirmacao = linha_confirmacao(av)
    if confirmacao:
        linhas.append(confirmacao)
    blocos = next((m for m in av.motivos if m.codigo in _DESLIZAMENTO and _queda_blocos(m)), None)
    if blocos is not None:
        if modo is ModoAviso.DETALHADO:
            linhas.append(
                f"<i>{_FRASE_BLOCOS[blocos.codigo]} Ouviu estalo ou viu pedra nova, saia na hora e mande /queda. "
                "Defesa Civil 199 · Bombeiros 193.</i>"
            )
        elif blocos.nivel >= N.ALERTA:
            linhas.append("<i>Defesa Civil 199 · Bombeiros 193.</i>")
    elif C.DESLIZAMENTO_PERIGO in codigos:
        if modo is ModoAviso.DETALHADO:
            linhas.append(
                "<i>Se notar rachaduras novas, portas ou janelas emperrando, estalos, água barrenta brotando do chão "
                "ou árvores e postes inclinando, saia de casa e vá para um lugar seguro. Defesa Civil 199 · Bombeiros 193.</i>"
            )
        else:
            linhas.append("<i>Defesa Civil 199 · Bombeiros 193.</i>")
    elif C.DESLIZAMENTO_ALERTA in codigos and modo is ModoAviso.DETALHADO:
        linhas.append("<i>Fique atento a rachaduras novas, estalos e água barrenta na encosta. Defesa Civil 199.</i>")
    if _perigo_de_alagar(av):
        linhas.append(f"<i>{EMERGENCIA}</i>" if modo is ModoAviso.SIMPLES else f"<i>Evite ruas alagadas a pé ou de carro. {EMERGENCIA}</i>")
    if av.nivel == N.ATENCAO:
        linhas.append("Se piorar, eu aviso.")
    return linhas


def aviso(av: Avaliacao, tipo: TipoAviso, modo: ModoAviso = ModoAviso.SIMPLES) -> str:
    rotulo = escapar(av.local.rotulo)
    if tipo is TipoAviso.NORMALIZOU:
        return f"✅ <b>{rotulo}: a chuva passou</b>\nSe alagou, confira se as ruas liberaram antes de sair."
    continua = tipo is TipoAviso.CONTINUA
    if modo is ModoAviso.DETALHADO:
        cab = f"{EMOJI[av.nivel]} <b>{rotulo}: {'continua em ' if continua else ''}{NOME[av.nivel].upper()}</b>"
        rodape = _rodape(av, modo)
        return "\n".join([cab, *_linhas_detalhadas(av), *(["\n" + "\n".join(rodape)] if rodape else [])])
    principal = _motivo_principal(av)
    emoji = "⛰️" if principal is not None and principal.codigo in _DESLIZAMENTO else EMOJI[av.nivel]
    cab = f"{emoji} <b>{rotulo}{' (continua)' if continua else ''}: {_titulo_simples(av)}</b>"
    return "\n".join([cab, " ".join(_corpo_simples(av)), *_rodape(av, modo)])


def status(avaliacoes: list[Avaliacao], modo: ModoAviso = ModoAviso.SIMPLES) -> str:
    if not avaliacoes:
        return SEM_LOCAIS
    blocos = []
    for av in avaliacoes:
        rotulo = escapar(av.local.rotulo)
        if modo is ModoAviso.DETALHADO:
            blocos.append("\n".join([f"{EMOJI[av.nivel]} <b>{rotulo}</b>: {NOME[av.nivel]}", *_linhas_detalhadas(av)]))
        else:
            chuva = _frase_chuva(av)
            if chuva is None and av.condicoes.chuva is None and av.condicoes.previsao is None:
                chuva = "Sem pluviômetro com dado recente por aqui"
            blocos.append(f"{EMOJI[av.nivel]} <b>{rotulo}</b>: {_titulo_simples(av)}" + (f"\n{chuva}." if chuva else ""))
    rodape = "\n\n<i>Quer os números? /status detalhado</i>" if modo is ModoAviso.SIMPLES else ""
    return "\n\n".join(blocos) + rodape


# ---------------- Conversa (cadastro e comandos) ----------------

JEITOS_DE_MANDAR = (
    "• 📍 <b>Localização</b>: toque no botão abaixo (se estiver no lugar) ou no clipe → Localização → escolha no mapa\n"
    "• 📮 <b>CEP</b>: ex. <code>36015-000</code>\n"
    "• 🏠 <b>Endereço</b>: ex. <code>Rua Halfeld, 500, Centro</code>"
)
BOAS_VINDAS = (
    "Opa, {nome}! 👋 Aqui é o <b>Toró Alerta</b> 🌧️\n\n"
    "Eu fico de olho na chuva em Juiz de Fora e te aviso quando tiver risco de alagamento "
    "nos lugares que importam pra você: casa, trabalho, escola…\n\n"
    "Bora cadastrar o primeiro? Me manda o lugar de um desses jeitos:\n" + JEITOS_DE_MANDAR + "\n\n"
    "<i>🔒 Guardo só os lugares que você cadastrar, cifrados, e só para mandar os avisos. "
    "Detalhes em /privacidade.</i>"
)
PEDIR_LOCAL = "Bora! 📍 Qual lugar você quer que eu vigie? Me manda de um desses jeitos:\n" + JEITOS_DE_MANDAR
BUSCANDO_DICA = (
    "Hmm, não achei <b>{consulta}</b> 😕\n\n"
    "Tenta assim:\n"
    "• nome da rua + bairro, ex. <code>Rua Halfeld, Centro</code>\n"
    "• ou o CEP, ex. <code>36015-000</code>\n\n"
    "O jeito mais certeiro é mandar o 📍 alfinete no mapa (clipe → Localização)."
)
SEM_GEOCODIFICADOR = "Por enquanto eu só entendo localização 📍. Toque no botão abaixo ou use clipe → Localização."
ERRO_BUSCA = "O serviço de endereços não respondeu agora 😓. Tenta de novo daqui a pouco ou manda o 📍 alfinete no mapa."
CONFIRMAR_LOCAL = (
    "Achei isto: <b>{descricao}</b> 👆\n\n"
    "É aí? Endereço escrito vira um ponto aproximado da rua; se a rua for comprida e o pino estiver longe, "
    "toque em <b>Não é</b> e me mande o 📍 alfinete no lugar certinho."
)
CONFIRMAR_DE_NOVO = "É esse lugar do mapa? Toque em <b>✅ É aí</b> ou <b>❌ Não é</b> (ou me mande outro endereço)."
NAO_ERA = "Beleza, vamos de novo. Me manda o lugar de um desses jeitos:\n" + JEITOS_DE_MANDAR
PEDIR_NOME = "Show! ✍️ Agora me diz: como quer chamar esse lugar? Toque numa sugestão ou escreva (até 30 letras)."
FORA_DA_AREA = (
    "Esse ponto fica fora da área que eu vigio (até {raio} km do centro de Juiz de Fora) 🗺️\nConfere o endereço ou me manda outro lugar."
)
NOME_INVALIDO = "Preciso de um nome com 1 a 30 letras 🙂 Ex.: casa, trabalho, escola da Ana."
LIMITE = "Você já tem 5 lugares, que é o máximo 📋 Pra cadastrar outro, remova um antes com /remover."
SEM_LOCAIS = "Você ainda não tem nenhum lugar cadastrado. Manda /novo que eu te ajudo 😉"
ESCOLHER_REMOCAO = "Qual lugar você quer remover? Toque nele abaixo (ou mande o número):\n{lista}"
REMOCAO_INVALIDA = "Não achei esse lugar na sua lista 🤔 Toque num dos botões ou mande o número.\n{lista}"
REMOCAO_CANCELADA = "Ok, não removi nada 👍"
REMOVIDO = "🗑️ <b>{rotulo}</b> removido. Não vou mais avisar sobre ele."
PAROU = "Pronto, pausei os avisos 🔕 Seus lugares continuam salvos. Quando quiser, manda /voltar."
VOLTOU = "Avisos ligados de novo 🔔 Volto a te avisar quando a chuva apertar."
SAUDACAO = (
    "Opa, {nome}! 👋 Tô de olho na chuva por aqui.\n\n"
    "• /status — como está agora nos seus lugares\n"
    "• /novo — cadastrar outro lugar\n"
    "• /ajuda — tudo o que eu sei fazer"
)
DE_NADA = "Tamo junto! 🤝 Qualquer coisa é só chamar."
NAO_ENTENDI = (
    "Não entendi muito bem 😅 Posso te ajudar com:\n"
    "• /novo — cadastrar um lugar (localização, CEP ou endereço)\n"
    "• /status — ver a chuva agora\n"
    "• /locais — ver seus lugares\n"
    "• /trajeto — cadastrar um caminho e saber se vai chover nele\n"
    "• /ajuda — explicação completa"
)
COMANDO_DESCONHECIDO = "Não conheço o comando <b>{comando}</b> 🤔\n\n" + NAO_ENTENDI.split("\n", 1)[1]
ERRO_INTERNO = "Ops, tropecei nessa mensagem 😬 Tenta de novo daqui a alguns minutos."
AJUDA = (
    "<b>Como eu funciono</b> 🌧️\n"
    "A cada ~5 minutos eu olho os pluviômetros do Cemaden, o nível do Rio Paraibuna e o radar de chuva, "
    "e comparo com o que aconteceu nas enchentes de Juiz de Fora.\n\n"
    "<b>Comandos</b>\n"
    "/novo — cadastrar um lugar (dá pra mandar junto: <code>/novo 36015-000</code>)\n"
    "/locais — ver seus lugares\n"
    "/status — situação da chuva agora\n"
    "/remover — apagar um lugar\n"
    "/modo — avisos simples ou detalhados (com números)\n"
    "/parar — pausar avisos · /voltar — reativar\n\n"
    "<b>Trajetos</b> 🛣️\n"
    "/trajeto — cadastrar um caminho que você faz (ex.: <code>/trajeto Rio Branco 2000 até Rua Halfeld 500</code>)\n"
    "/chuva — vai chover no trajeto? (ou pergunte: <i>vai chover no trabalho?</i>)\n"
    "/trajetos — ver seus trajetos · /remover_trajeto — apagar um\n\n"
    "Se um lugar seu fica numa área de risco de deslizamento mapeada pela Defesa Civil, também aviso quando "
    "a chuva acumulada deixa a encosta perigosa ⛰️\n"
    "/queda — ouviu estalo ou viu pedra nova caindo de encosta de pedra? Mande isso e eu aviso na hora "
    "quem mora perto da mesma encosta 🪨 · /encosta — ligar ou desligar os avisos da encosta\n\n"
    "<b>Níveis</b>: 🟡 atenção · 🟠 alerta · 🔴 perigo. "
    "Aviso quando o nível sobe, repito se o alerta durar 3 h e aviso quando normaliza.\n\n"
    "<b>Seus dados</b> 🔒\n"
    "/privacidade — o que eu guardo e por quê · /meus_dados — ver tudo que guardo de você · "
    "/apagar_meus_dados — apagar tudo\n\n"
    "<i>Eu respondo em lotes, então pode levar alguns minutinhos ⏳</i>"
)
BOTAO_ENCOSTA_SIM = "✅ Quero"
BOTAO_ENCOSTA_NAO = "❌ Não quero"
PERGUNTA_ENCOSTA = (
    "🪨 Esse lugar fica a menos de 100 m de uma <b>encosta de pedra com risco de queda de blocos</b> "
    "mapeada pela Defesa Civil.\n\n"
    "Quer receber os avisos especiais dessa encosta? Eles usam limites de chuva mais baixos:\n"
    "🟡 <b>Atenção</b> (30 mm em 3 dias ou 10 mm em 1 h): evitar os cômodos do lado da encosta\n"
    "🟠 <b>Dormir fora</b> (60 mm em 3 dias, 40 mm em 24 h ou 20 mm em 1 h)\n"
    "🔴 <b>Sair até a vistoria</b> (120 mm em 3 dias)\n"
    "🔴 <b>Queda relatada</b>: quando um vizinho mandar /queda, você é avisado na hora, com ou sem chuva.\n\n"
    "<i>Não substitui a vistoria da Defesa Civil (199).</i>"
)
PERGUNTA_ENCOSTA_DE_NOVO = "Toque em <b>✅ Quero</b> ou <b>❌ Não quero</b>."
ENCOSTA_ATIVADA = (
    "Pronto 🪨 Vou mandar os avisos da encosta para os seus lugares perto dela.\n"
    "Ouviu estalo ou viu pedra nova? Saia de perto e mande /queda: eu aviso os vizinhos na hora. "
    "Para mudar de ideia: /encosta"
)
ENCOSTA_RECUSADA = "Tudo bem, sem os avisos da encosta. Se mudar de ideia: /encosta"
ENCOSTA_SEM_LOCAL = "Nenhum lugar seu fica perto de uma encosta de queda de blocos mapeada pela Defesa Civil."
QUEDA_SEM_ENCOSTA = (
    "Nenhum lugar seu fica junto a uma encosta de queda de blocos mapeada pela Defesa Civil, "
    "então não tenho vizinhos para avisar.\n\n"
    "Se há risco agora, saia de perto e ligue: Defesa Civil 199 · Bombeiros 193."
)


def queda_relatada(rotulo: str) -> str:
    return (
        f"🔴 <b>{escapar(rotulo)}: QUEDA DE PEDRA RELATADA</b>\n"
        "Um morador perto da mesma encosta acabou de avisar que ouviu estalo ou viu pedra nova caindo.\n\n"
        "Saia do lado da encosta agora, de preferência do imóvel, e não volte antes de uma vistoria.\n"
        "<i>Defesa Civil 199 · Bombeiros 193.</i>"
    )


def queda_confirmada(rotulo: str, avisados: int) -> str:
    quem = (
        "ninguém mais está cadastrado perto dessa encosta"
        if avisados == 0
        else (
            "avisei 1 pessoa cadastrada perto dessa encosta"
            if avisados == 1
            else f"avisei {avisados} pessoas cadastradas perto dessa encosta"
        )
    )
    return (
        f"Recebido ({escapar(rotulo)}): {quem}.\n\n"
        "Saia de perto da encosta agora e ligue para a Defesa Civil (199) pedindo vistoria. "
        "Em caso de ferido ou risco imediato: Bombeiros 193."
    )


BOTAO_SIMPLES = "🙂 Simples"
BOTAO_DETALHADO = "📊 Detalhado"
ESCOLHER_MODO = (
    "Como você quer receber os avisos? Agora está no modo <b>{atual}</b>.\n\n"
    "🙂 <b>Simples</b>: uma frase curta. Ex.: <i>Chuva forte, pode alagar nas próximas horas. "
    "Evite ruas que costumam encher.</i>\n\n"
    "📊 <b>Detalhado</b>: chuva agora, quanto choveu na última hora, quanto falta para alagar, "
    "quando a chuva deve parar e o histórico de 3 h a 3 dias."
)
MODO_INVALIDO = "Toque em <b>🙂 Simples</b> ou <b>📊 Detalhado</b>."
MODO_SIMPLES = "Pronto 🙂 Vou mandar avisos curtos. Os números continuam em /status detalhado."
MODO_DETALHADO = "Pronto 📊 Vou mandar os avisos com todos os números."
SUGESTOES_NOME = ("🏠 Casa", "💼 Trabalho", "🏫 Escola")
BOTAO_SIM = "✅ É aí"
BOTAO_NAO = "❌ Não é"
BOTAO_CANCELAR = "Cancelar"


def confirmar_local(descricao: str) -> str:
    return CONFIRMAR_LOCAL.format(descricao=escapar(descricao))


def nao_achei(consulta: str) -> str:
    return BUSCANDO_DICA.format(consulta=escapar(consulta[:60]))


def local_salvo(rotulo: str, perto_do_rio: bool, area_deslizamento: AreaRisco | None = None) -> str:
    extra = "\n🌊 Fica perto do Rio Paraibuna, então também vou avisar sobre cheia do rio." if perto_do_rio else ""
    if area_deslizamento is not None:
        extra += (
            f"\n⛰️ Fica numa área de risco R{int(area_deslizamento.grau)} de deslizamento mapeada pela Defesa Civil, "
            "então também vou avisar quando a chuva acumulada deixar a encosta perigosa."
        )
    return (
        f"✅ Fechado! <b>{escapar(rotulo)}</b> está na minha lista.{extra}\n\n"
        "Se a chuva apertar por lá, eu te aviso com uma mensagem curta. "
        "Prefere ver os números da chuva? /modo\n\n"
        "Quer ver como está agora? /status · Cadastrar outro? /novo"
    )


def lista_locais(inscrito: Inscrito) -> str:
    if not inscrito.locais:
        return SEM_LOCAIS
    return "\n".join(f"{i + 1}. {escapar(loc.rotulo)}" + (" 🌊" if loc.perto_do_rio else "") for i, loc in enumerate(inscrito.locais))


def botao_remover(indice: int, rotulo: str) -> str:
    return f"🗑️ {indice + 1}. {rotulo}"


# ---------------- Trajetos ----------------

LIMITE_TRAJETOS = "Você já tem 5 trajetos, que é o máximo 📋 Pra cadastrar outro, remova um antes com /remover_trajeto."
JEITOS_DE_MANDAR_PONTO = (
    "• toque num dos seus lugares abaixo\n"
    "• 📍 <b>Localização</b> (clipe → Localização → escolha no mapa)\n"
    "• 🏠 <b>Endereço</b> ou CEP, ex. <code>Av. Barão do Rio Branco, 2000</code>"
)
PEDIR_ORIGEM = (
    "Bora cadastrar um trajeto 🛣️\n\n"
    "<b>De onde você sai?</b>\n" + JEITOS_DE_MANDAR_PONTO + "\n\n"
    "<i>Dica: dá pra mandar tudo de uma vez, ex. <code>/trajeto Rio Branco 2000 até Rua Halfeld 500</code></i>"
)
PEDIR_DESTINO = "Anotado a saída ✅\n\n<b>E pra onde você vai?</b>\n" + JEITOS_DE_MANDAR_PONTO
PERTO_DEMAIS = "A chegada ficou praticamente no mesmo lugar da saída 🤔 Me manda outro ponto de chegada."
PAPEL = {"origem": "a saída", "destino": "a chegada"}
CONFIRMAR_PONTO = "Achei isto: <b>{descricao}</b> 👆\n\nÉ aí {papel}? Se o pino estiver longe, toque em <b>Não é</b> e mande o 📍 alfinete."
PEDIR_SENTIDO = "Beleza! Esse trajeto é <b>só de ida</b> ou <b>ida e volta</b>?"
BOTAO_SO_IDA = "➡️ Só ida"
BOTAO_IDA_E_VOLTA = "🔁 Ida e volta"
SENTIDO_DE_NOVO = "Toque em <b>➡️ Só ida</b> ou <b>🔁 Ida e volta</b> 🙂"
PEDIR_HORA_IDA = (
    "Que horas você costuma sair? Ex.: <code>7:30</code>\n"
    "Se varia, toque em <b>Sem horário fixo</b> que eu olho a partir da hora em que você perguntar."
)
PEDIR_HORAS_IDA_E_VOLTA = (
    "Que horas costumam ser a ida e a volta? Ex.: <code>7:30 e 18:00</code>\n"
    "Se varia, toque em <b>Sem horário fixo</b> que eu olho a partir da hora em que você perguntar."
)
BOTAO_SEM_HORARIO = "Sem horário fixo"
HORARIO_INVALIDO = (
    "Não entendi o horário 🤔 Manda assim: <code>7:30</code> ou <code>7h</code> "
    "(ida e volta: <code>7:30 e 18h</code>), ou toque em <b>Sem horário fixo</b>."
)
PEDIR_NOME_TRAJETO = "Último passo ✍️ Como quer chamar esse trajeto? Ex.: <i>trabalho</i>, <i>escola</i>, <i>casa da vó</i> (até 30 letras)."
SUGESTOES_NOME_TRAJETO = ("💼 Trabalho", "🏫 Escola", "🏠 Casa da família")
NOME_TRAJETO_INVALIDO = "Preciso de um nome com 1 a 30 letras 🙂 Ex.: trabalho, escola, academia."
SEM_TRAJETOS = (
    "Você ainda não tem trajeto cadastrado 🛣️\n"
    "Manda /trajeto que eu te ajudo, ou tudo de uma vez: <code>/trajeto Rio Branco 2000 até Rua Halfeld 500</code>"
)
ESCOLHER_TRAJETO = "Qual trajeto? Toque nele abaixo (ou mande o número):\n{lista}"
TRAJETO_INVALIDO = "Não achei esse trajeto na sua lista 🤔 Toque num dos botões ou mande o número.\n{lista}"
ESCOLHER_REMOCAO_TRAJETO = "Qual trajeto você quer remover? Toque nele abaixo (ou mande o número):\n{lista}"
TRAJETO_REMOVIDO = "🗑️ Trajeto <b>{rotulo}</b> removido."
SEM_ROTEADOR = "Por enquanto não consigo cadastrar trajetos 😓 Tenta de novo mais tarde."
INTENSIDADE_EMOJI = {Intensidade.SECO: "🌤️", Intensidade.FRACA: "🌦️", Intensidade.MODERADA: "🌧️", Intensidade.FORTE: "⛈️"}
INTENSIDADE_NOME = {
    Intensidade.SECO: "sem chuva prevista",
    Intensidade.FRACA: "pode chover fraco",
    Intensidade.MODERADA: "chuva moderada",
    Intensidade.FORTE: "chuva forte",
}
JANELA_NOME = {TipoJanela.AGORA: "Saindo agora", TipoJanela.IDA: "Ida", TipoJanela.VOLTA: "Volta"}


def hora(t: time | datetime) -> str:
    return f"{t.hour:02d}:{t.minute:02d}"


def km(v: float) -> str:
    return f"{v:.1f}".replace(".", ",")


def descricao_trajeto(t: Trajeto) -> str:
    sentido = "ida e volta" if t.ida_e_volta else "só ida"
    horarios = ""
    if t.hora_ida:
        horarios = f" · sai {hora(t.hora_ida)}" + (f", volta {hora(t.hora_volta)}" if t.hora_volta else "")
    return f"{km(t.distancia_km)} km, ~{t.duracao_min} min · {sentido}{horarios}"


def lista_trajetos(inscrito: Inscrito) -> str:
    if not inscrito.trajetos:
        return SEM_TRAJETOS
    return "\n".join(f"{i + 1}. <b>{escapar(t.rotulo)}</b> — {descricao_trajeto(t)}" for i, t in enumerate(inscrito.trajetos))


def botao_trajeto(indice: int, rotulo: str, remover: bool = False) -> str:
    return f"{'🗑️' if remover else '🛣️'} {indice + 1}. {rotulo}"


def confirmar_ponto(descricao: str, papel: str) -> str:
    return CONFIRMAR_PONTO.format(descricao=escapar(descricao), papel=PAPEL[papel])


def trajeto_salvo(t: Trajeto, linha_reta: bool) -> str:
    aviso_rota = "\n<i>Não consegui traçar pelas ruas agora, então considerei a linha reta entre os pontos.</i>" if linha_reta else ""
    return (
        f"✅ Trajeto <b>{escapar(t.rotulo)}</b> salvo! {descricao_trajeto(t)}{aviso_rota}\n\n"
        f"Quando quiser saber se vai chover no caminho, é só perguntar: <i>vai chover no {escapar(t.rotulo.lower())}?</i> "
        "ou mandar /chuva"
    )


def _dia(quando: datetime, agora: datetime) -> str:
    dias = (quando.date() - agora.date()).days
    return "hoje" if dias == 0 else "amanhã" if dias == 1 else quando.strftime("%d/%m")


def _trecho(fracao: float | None) -> str:
    if fracao is None:
        return ""
    if fracao < 0.25:
        return ", perto da saída"
    if fracao > 0.75:
        return ", perto da chegada"
    return ", no meio do caminho"


def _linha_chuva(c: ChuvaNaJanela, agora: datetime) -> str:
    j = c.janela
    titulo = JANELA_NOME[j.tipo] if j.tipo is TipoJanela.AGORA else f"{JANELA_NOME[j.tipo]}, {_dia(j.partida, agora)} {hora(j.partida)}"
    if c.sem_dado:
        return f"❔ <b>{titulo}</b>: sem previsão para esse horário"
    i = c.intensidade
    chance = f" (chance {c.probabilidade_max}%)" if c.probabilidade_max is not None else ""
    if i is Intensidade.SECO:
        return f"{INTENSIDADE_EMOJI[i]} <b>{titulo}</b>: {INTENSIDADE_NOME[i]}{chance}"
    detalhe = f"até {mm(c.mm_max)} mm/h" if c.mm_max >= 0.3 else "pouca água"
    pico = f" por volta das {c.pico.hour}h" if c.pico else ""
    onde = _trecho(c.fracao_do_caminho) if c.mm_max >= 0.3 else ""
    return f"{INTENSIDADE_EMOJI[i]} <b>{titulo}</b>: {INTENSIDADE_NOME[i]} — {detalhe}{pico}{onde}{chance}"


def resposta_trajeto(r: RespostaTrajeto) -> str:
    t = r.trajeto
    linhas = [f"🛣️ <b>{escapar(t.rotulo)}</b> · {descricao_trajeto(t)}", ""]
    if r.previsao_falhou:
        linhas.append("😓 A previsão não respondeu agora. Tenta de novo daqui a pouco.")
    linhas += [_linha_chuva(c, r.agora) for c in r.chuvas]
    preocupa = any(c.intensidade >= Intensidade.MODERADA for c in r.chuvas)
    if r.situacao_atual is not None:
        av = r.situacao_atual
        motivo = f" — {texto_motivo(av.motivos[0])}" if av.motivos else ""
        linhas += ["", f"{EMOJI[av.nivel]} <b>Agora</b>: {NOME[av.nivel]} no caminho{motivo}"]
        preocupa = preocupa or av.nivel >= N.ATENCAO
    if preocupa and r.pontos_alagamento:
        nomes = "; ".join(escapar(p.nome) for p in r.pontos_alagamento[:3])
        linhas += ["", f"⚠️ <b>Costuma alagar no caminho</b> em chuva forte: {nomes}"]
    linhas += ["", "<i>Previsão por hora (Open-Meteo); chuva de verão muda rápido, confira de novo perto de sair.</i>"]
    return "\n".join(linhas)


# ---------------- Perfil do bot (menu "/" e tela inicial do Telegram) ----------------

COMANDOS: tuple[tuple[str, str], ...] = (
    ("novo", "Cadastrar um lugar (localização, CEP ou endereço)"),
    ("locais", "Ver seus lugares"),
    ("status", "Situação da chuva agora"),
    ("remover", "Remover um lugar"),
    ("trajeto", "Cadastrar um trajeto (ex.: casa → trabalho)"),
    ("chuva", "Vai chover no meu trajeto?"),
    ("trajetos", "Ver seus trajetos"),
    ("remover_trajeto", "Remover um trajeto"),
    ("queda", "Ouvi estalo ou vi pedra caindo: avisar os vizinhos"),
    ("encosta", "Avisos da encosta de pedra (ligar ou desligar)"),
    ("modo", "Avisos simples ou detalhados"),
    ("parar", "Pausar os avisos"),
    ("voltar", "Reativar os avisos"),
    ("ajuda", "Como funciona"),
    ("privacidade", "O que eu guardo de você e por quê"),
    ("meus_dados", "Ver tudo que eu guardo de você"),
    ("apagar_meus_dados", "Apagar todos os seus dados"),
)
DESCRICAO_BOT = (
    "🌧️ Toró Alerta — aviso de chuva forte e risco de alagamento nos lugares que você cadastrar em Juiz de Fora.\n\n"
    "Uso os pluviômetros do Cemaden, o nível do Rio Paraibuna e o radar de chuva. "
    "Toque em Iniciar e mande a localização, o CEP ou o endereço de casa, do trabalho ou da escola."
)
DESCRICAO_CURTA_BOT = "Aviso de chuva forte e alagamento em Juiz de Fora (Cemaden + radar)."


# ---------------- Privacidade (LGPD) ----------------

PRIVACIDADE = (
    "🔒 <b>Seus dados no Toró Alerta</b>\n\n"
    "<b>O que eu guardo</b>\n"
    "• o número da conversa do Telegram (sem ele não tenho como te mandar o aviso)\n"
    "• os lugares e trajetos que você cadastrar: o ponto no mapa e o nome que você deu\n"
    "• suas escolhas: modo dos avisos, avisos pausados, avisos da encosta\n"
    "• o último aviso mandado para cada lugar (para não repetir)\n\n"
    "<b>O que eu não guardo</b>: seu nome, telefone, o CEP ou endereço que você digitou "
    "(viram só o ponto no mapa) e o histórico da conversa.\n\n"
    "<b>Para quê</b>: só para avisar de chuva, alagamento e deslizamento nos seus lugares "
    "(LGPD, art. 7º, I e VII: seu consentimento e a proteção da sua vida). Não vendo, não compartilho, "
    "não uso para propaganda.\n\n"
    "<b>Onde</b>: tudo fica cifrado (AES) num arquivo que só o bot abre. Para achar o endereço, "
    "o texto que você manda passa pelo ViaCEP e pelo OpenStreetMap; para a previsão dos trajetos, "
    "os pontos passam pelo Open-Meteo e pelo OSRM, sem nada que te identifique.\n\n"
    "<b>Por quanto tempo</b>: enquanto você usar, até você apagar.\n\n"
    "<b>Quem cuida</b>: o projeto Toró Alerta, voluntário e sem fins lucrativos "
    "(github.com/profetadiario/toro-alerta).\n\n"
    "<b>Seus direitos</b>\n"
    "/meus_dados — ver tudo que eu guardo de você\n"
    "/remover e /remover_trajeto — apagar um lugar ou trajeto\n"
    "/apagar_meus_dados — apagar tudo, na hora"
)
BOTAO_APAGAR_TUDO = "🗑️ Apagar tudo"
CONFIRMAR_APAGAR = (
    "Isso apaga <b>tudo</b> que eu guardo de você: lugares, trajetos e preferências. Você para de receber avisos.\n\nTem certeza?"
)
APAGAR_CANCELADO = "Ok, não apaguei nada 👍"
DADOS_APAGADOS = "Pronto, apaguei tudo 🗑️ Não guardo mais nada seu.\n\nSe quiser voltar um dia, é só mandar /start."


def meus_dados(inscrito: Inscrito) -> str:
    """Direito de acesso (LGPD art. 18, II): tudo que está guardado sobre a pessoa."""
    linhas = [
        "🔒 <b>Tudo que eu guardo de você</b>\n",
        f"Conversa do Telegram: <code>{escapar(inscrito.destino)}</code>",
        f"Avisos: {'ligados' if inscrito.ativo else 'pausados'} · modo {inscrito.modo.value}",
        "",
        "<b>Lugares</b>" if inscrito.locais else "<b>Lugares</b>: nenhum",
    ]
    for loc in inscrito.locais:
        extra = " · avisos da encosta" if loc.aviso_encosta else ""
        linhas.append(f"• {escapar(loc.rotulo)}: {loc.posicao.lat:.5f}, {loc.posicao.lon:.5f}{extra}")
    linhas.append("<b>Trajetos</b>" if inscrito.trajetos else "<b>Trajetos</b>: nenhum")
    for t in inscrito.trajetos:
        a, b = t.rota[0], t.rota[-1]
        linhas.append(f"• {escapar(t.rotulo)}: de {a.lat:.5f}, {a.lon:.5f} até {b.lat:.5f}, {b.lon:.5f} — {descricao_trajeto(t)}")
    linhas += ["", "Para apagar tudo: /apagar_meus_dados"]
    return "\n".join(linhas)


# ---------------- Fontes fora do ar ----------------

_FONTE_NOME = {"pluviometros": "os pluviômetros do Cemaden", "rio": "o nível do rio", "radar": "o radar de chuva"}


def nota_fontes(fora: set[str] | frozenset[str], reaproveitado: bool = False) -> str:
    """Rodapé honesto quando o aviso foi feito com menos fontes que o normal."""
    nomes = [_FONTE_NOME[f] for f in ("pluviometros", "radar", "rio") if f in fora]
    if not nomes:
        return ""
    lista = nomes[0] if len(nomes) == 1 else ", ".join(nomes[:-1]) + " e " + nomes[-1]
    verbo = "está" if len(nomes) == 1 else "estão"
    resto = "uso o último dado que chegou e as outras fontes" if reaproveitado else "uso as outras fontes"
    return f"\n\n<i>⚠️ Agora {lista} {verbo} fora do ar; {resto}. Na dúvida, siga a Defesa Civil (199).</i>"


def admin_fonte(nome: str, caiu: bool, desde_local: str) -> str:
    if caiu:
        return (
            f"⚠️ <b>Fonte fora do ar</b>: {nome}, desde {desde_local}.\n"
            "Os avisos seguem com as outras fontes e com o último dado bom; o nível não baixa enquanto isso."
        )
    return f"✅ <b>Fonte de volta</b>: {nome} (fora desde {desde_local})."


def admin_worker(problemas: list[str]) -> str:
    """Aviso do vigia-do-vigia: o worker do Cloudflare não está bem."""
    itens = "\n".join(f"• {escapar(p)}" for p in problemas)
    return (
        "⚠️ <b>Toró</b>: problema no worker do Cloudflare.\n"
        f"{itens}\n"
        "Enquanto isso, o monitor só roda 1x por dia e mensagens ao bot podem ficar sem resposta."
    )


def admin_pecas(avisos: list[Any], hora: Callable[[datetime], str]) -> str:
    """Um Telegram ao admin por rodada, com cada peça que caiu, segue fora ou voltou.

    `avisos`: aplicacao.pecas.AvisoPeca; `hora`: datetime -> "14:05" no fuso local.
    """
    blocos = []
    for a in avisos:
        p = a.peca
        if a.tipo == "voltou":
            blocos.append(f"✅ <b>Voltou</b>: {escapar(p.nome)}" + (f" (fora desde {hora(a.desde)})" if a.desde else ""))
            continue
        cabeca = "🔴 <b>Falha</b>" if a.tipo == "caiu" else "🔴 <b>Ainda fora</b>"
        quanto = "todas as chamadas" if a.falhas == a.chamadas else f"{a.falhas} de {a.chamadas} chamadas"
        blocos.append(
            f"{cabeca}: {escapar(p.nome)}\n"
            f"Erro: {escapar(a.erro or 'desconhecido')} · {quanto}" + (f" · desde {hora(a.desde)}" if a.desde else "") + "\n"
            f"Enquanto isso: {escapar(p.efeito)}."
        )
    return "\n\n".join(blocos)
