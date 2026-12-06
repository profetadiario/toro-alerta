"""Textos para humanos (pt-BR). Toda a redação mora aqui, longe das regras."""

from __future__ import annotations

from ..dominio.areas_risco import AreaRisco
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
    codigos = {m.codigo for m in av.motivos}
    if C.DESLIZAMENTO_PERIGO in codigos:
        linhas.append(
            "\n<i>Se notar rachaduras novas, portas ou janelas emperrando, estalos, água barrenta brotando do chão "
            "ou árvores e postes inclinando, saia de casa e vá para um lugar seguro. Defesa Civil 199 · Bombeiros 193.</i>"
        )
    elif C.DESLIZAMENTO_ALERTA in codigos:
        linhas.append("\n<i>Fique atento a rachaduras novas, estalos e água barrenta na encosta. Defesa Civil 199.</i>")
    if any(m.nivel >= N.PERIGO and m.codigo is not C.DESLIZAMENTO_PERIGO for m in av.motivos):
        linhas.append("\n<i>Evite ruas alagadas a pé ou de carro. Emergência: Bombeiros 193 · Defesa Civil 199.</i>")
    return "\n".join(linhas)


def status(avaliacoes: list[Avaliacao]) -> str:
    if not avaliacoes:
        return SEM_LOCAIS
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
    "Bora cadastrar o primeiro? Me manda o lugar de um desses jeitos:\n" + JEITOS_DE_MANDAR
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
    "/parar — pausar avisos · /voltar — reativar\n\n"
    "Se um lugar seu fica numa área de risco de deslizamento mapeada pela Defesa Civil, também aviso quando "
    "a chuva acumulada deixa a encosta perigosa ⛰️\n\n"
    "<b>Níveis</b>: 🟡 atenção · 🟠 alerta · 🔴 perigo. "
    "Aviso quando o nível sobe, repito se o alerta durar 3 h e aviso quando normaliza.\n\n"
    "<i>Eu respondo em lotes, então pode levar alguns minutinhos ⏳</i>"
)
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
        "Se a chuva apertar por lá, eu te aviso. Quer ver como está agora? /status · "
        "Cadastrar outro? /novo"
    )


def lista_locais(inscrito: Inscrito) -> str:
    if not inscrito.locais:
        return SEM_LOCAIS
    return "\n".join(f"{i + 1}. {escapar(loc.rotulo)}" + (" 🌊" if loc.perto_do_rio else "") for i, loc in enumerate(inscrito.locais))


def botao_remover(indice: int, rotulo: str) -> str:
    return f"🗑️ {indice + 1}. {rotulo}"


# ---------------- Perfil do bot (menu "/" e tela inicial do Telegram) ----------------

COMANDOS: tuple[tuple[str, str], ...] = (
    ("novo", "Cadastrar um lugar (localização, CEP ou endereço)"),
    ("locais", "Ver seus lugares"),
    ("status", "Situação da chuva agora"),
    ("remover", "Remover um lugar"),
    ("parar", "Pausar os avisos"),
    ("voltar", "Reativar os avisos"),
    ("ajuda", "Como funciona"),
)
DESCRICAO_BOT = (
    "🌧️ Toró Alerta — aviso de chuva forte e risco de alagamento nos lugares que você cadastrar em Juiz de Fora.\n\n"
    "Uso os pluviômetros do Cemaden, o nível do Rio Paraibuna e o radar de chuva. "
    "Toque em Iniciar e mande a localização, o CEP ou o endereço de casa, do trabalho ou da escola."
)
DESCRICAO_CURTA_BOT = "Aviso de chuva forte e alagamento em Juiz de Fora (Cemaden + radar)."
