"""Textos para humanos (pt-BR). Toda a redação mora aqui, longe das regras."""

from __future__ import annotations

from ..dominio.modelos import Avaliacao, Inscrito, Motivo
from ..dominio.modelos import CodigoMotivo as C
from ..dominio.modelos import NivelRisco as N
from ..dominio.politica import TipoAviso
from ..dominio.radar import dbz_para_mm_h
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
            return f"chuva forte sobre o local agora (~{mm(dbz_para_mm_h(float(v['dbz'])))} mm/h pelo radar)"
        case C.RADAR_NUCLEO_PROXIMO:
            return f"núcleo de chuva forte a {mm(float(v['km']))} km"
        case C.RADAR_MODERADO_PROXIMO:
            return f"chuva moderada a até {mm(float(v['raio_km']))} km"
        case C.RIO_TRANSBORDAMENTO:
            return f"Paraibuna em {metros(float(v['nivel_m']))} m, acima da cota de transbordamento ({metros(float(v['cota_m']))} m)"
        case C.RIO_ALERTA:
            return f"Paraibuna em {metros(float(v['nivel_m']))} m, acima da cota de alerta ({metros(float(v['cota_m']))} m)"
        case C.RIO_ATENCAO:
            return f"Paraibuna em {metros(float(v['nivel_m']))} m, acima da cota de atenção ({metros(float(v['cota_m']))} m)"
        case C.MARGEM_PARA_ALAGAR:
            return (
                f"já choveram {mm(float(v['mm_72h']))} mm em 3 dias; {mm(float(v['limite_1h']))} mm em 1 hora "
                f"ou mais {mm(float(v['falta_3h']))} mm nas próximas 3 horas já costumam alagar"
            )
        case C.PONTOS_PROXIMOS:
            return f"pontos que já alagaram perto: {escapar(str(v['nomes']))}"
    return m.codigo.value


def aviso(av: Avaliacao, tipo: TipoAviso) -> str:
    rotulo = escapar(av.local.rotulo)
    if tipo is TipoAviso.NORMALIZOU:
        return (
            f"{EMOJI[N.NORMAL]} <b>{rotulo}: voltou ao normal</b>\n"
            "Os sinais de chuva baixaram. Se houve alagamento, confirme se as ruas liberaram antes de sair."
        )
    prefixo = "continua em " if tipo is TipoAviso.CONTINUA else ""
    linhas = [f"{EMOJI[av.nivel]} <b>{rotulo}: {prefixo}{NOME[av.nivel].upper()}</b>"]
    linhas += [f"• {texto_motivo(m)}" for m in av.motivos[:5]]
    if av.nivel >= N.PERIGO:
        linhas.append("\n<i>Evite ruas alagadas a pé ou de carro. Emergência: Bombeiros 193 · Defesa Civil 199.</i>")
    return "\n".join(linhas)


def status(avaliacoes: list[Avaliacao]) -> str:
    if not avaliacoes:
        return "Você ainda não tem locais. Toque em <b>Adicionar local</b> ou mande /novo."
    blocos = []
    for av in avaliacoes:
        cab = f"{EMOJI[av.nivel]} <b>{escapar(av.local.rotulo)}</b>: {NOME[av.nivel]}"
        c = av.condicoes.chuva
        detalhe = (
            f"\n   chuva: {mm(c.mm_1h)} mm/1h · {mm(c.mm_3h)} mm/3h · {mm(c.mm_72h)} mm/3 dias · {mm(c.mm_7d)} mm/7 dias"
            if c
            else "\n   chuva: sem pluviômetro com dado recente"
        )
        motivos = "".join(f"\n   • {texto_motivo(m)}" for m in av.motivos[:3])
        blocos.append(cab + detalhe + motivos)
    return "\n\n".join(blocos)


BOAS_VINDAS = (
    "Olá, {nome}! Aqui é o <b>Toró Alerta</b> 🌧️.\n"
    "Eu aviso quando a chuva pode causar alagamento nos lugares que você cadastrar em Juiz de Fora.\n\n"
    "Uso os pluviômetros do Cemaden, o nível do Rio Paraibuna e o radar de chuva.\n\n"
    "Para começar, toque em <b>📍 Enviar localização</b> estando no lugar, ou mande um alfinete pelo clipe → Localização."
)
PEDIR_LOCAL = "Mande a localização do lugar (📍 botão abaixo, ou clipe → Localização → escolha no mapa)."
PEDIR_NOME = "Recebi! Como quer chamar esse lugar? (ex.: casa, trabalho, escola) — até 30 letras."
FORA_DA_AREA = "Esse ponto fica fora da área que eu monitoro (até {raio} km do centro de Juiz de Fora). Tente outro."
NOME_INVALIDO = "O nome precisa ter de 1 a 30 caracteres. Tente de novo."
LIMITE = "Você já tem 5 locais, o máximo. Remova um com /remover antes de adicionar outro."
SEM_LOCAIS = "Você não tem locais cadastrados. Mande /novo para adicionar."
REMOVER_USO = "Use /remover seguido do número. Seus locais:\n{lista}"
PAROU = "Pronto, parei de enviar avisos. Seus locais continuam salvos; mande /voltar para reativar."
VOLTOU = "Avisos reativados ✅"
NAO_ENTENDI = "Não entendi. Comandos: /novo · /locais · /status · /remover · /parar · /ajuda"
AJUDA = (
    "<b>Comandos</b>\n"
    "/novo — cadastrar um lugar\n"
    "/locais — ver seus lugares\n"
    "/status — situação da chuva agora\n"
    "/remover N — apagar o lugar número N\n"
    "/parar — pausar avisos · /voltar — reativar\n\n"
    "Níveis: 🟡 atenção · 🟠 alerta · 🔴 perigo. "
    "Aviso quando o nível sobe, repito se o alerta continuar por 3 h e aviso quando normaliza.\n"
    "<i>As respostas podem levar alguns minutos: eu verifico as mensagens a cada ciclo.</i>"
)


def local_salvo(rotulo: str, perto_do_rio: bool) -> str:
    extra = "\n🌊 Fica perto do Rio Paraibuna: também vou avisar sobre cheia do rio." if perto_do_rio else ""
    return (
        f"✅ <b>{escapar(rotulo)}</b> cadastrado. Vou avisar quando houver risco de alagamento.{extra}\n\n"
        "Mande /novo para adicionar outro ou /status para ver agora."
    )


def lista_locais(inscrito: Inscrito) -> str:
    if not inscrito.locais:
        return SEM_LOCAIS
    return "\n".join(f"{i + 1}. {escapar(loc.rotulo)}" + (" 🌊" if loc.perto_do_rio else "") for i, loc in enumerate(inscrito.locais))


# ---------------- Perfil do bot (menu "/" e tela inicial do Telegram) ----------------

COMANDOS: tuple[tuple[str, str], ...] = (
    ("novo", "Cadastrar um lugar"),
    ("locais", "Ver seus lugares"),
    ("status", "Situação da chuva agora"),
    ("remover", "Remover um lugar (ex.: /remover 1)"),
    ("parar", "Pausar os avisos"),
    ("voltar", "Reativar os avisos"),
    ("ajuda", "Como funciona"),
)
DESCRICAO_BOT = (
    "🌧️ Toró Alerta — aviso de chuva forte e risco de alagamento nos lugares que você cadastrar em Juiz de Fora.\n\n"
    "Uso os pluviômetros do Cemaden, o nível do Rio Paraibuna e o radar de chuva. "
    "Toque em Iniciar e mande a localização de casa, do trabalho ou da escola."
)
DESCRICAO_CURTA_BOT = "Aviso de chuva forte e alagamento em Juiz de Fora (Cemaden + radar)."
