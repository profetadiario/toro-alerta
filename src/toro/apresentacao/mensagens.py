"""Textos para humanos (pt-BR). Toda a redação mora aqui, longe das regras."""

from __future__ import annotations

from datetime import datetime, time

from ..dominio.modelos import Avaliacao, Inscrito, Motivo, Trajeto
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
    "/remover — apagar um lugar\n\n"
    "<b>Trajetos</b> 🛣️\n"
    "/trajeto — cadastrar um caminho que você faz (ex.: <code>/trajeto Olegário Maciel 1930 até Rua Halfeld 500</code>)\n"
    "/chuva — vai chover no trajeto? (ou pergunte: <i>vai chover no trabalho?</i>)\n"
    "/trajetos — ver seus trajetos · /remover_trajeto — apagar um\n\n"
    "/parar — pausar avisos · /voltar — reativar\n\n"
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


def local_salvo(rotulo: str, perto_do_rio: bool) -> str:
    extra = "\n🌊 Fica perto do Rio Paraibuna, então também vou avisar sobre cheia do rio." if perto_do_rio else ""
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


# ---------------- Trajetos ----------------

LIMITE_TRAJETOS = "Você já tem 5 trajetos, que é o máximo 📋 Pra cadastrar outro, remova um antes com /remover_trajeto."
JEITOS_DE_MANDAR_PONTO = (
    "• toque num dos seus lugares abaixo\n"
    "• 📍 <b>Localização</b> (clipe → Localização → escolha no mapa)\n"
    "• 🏠 <b>Endereço</b> ou CEP, ex. <code>Av. Olegário Maciel, 1930</code>"
)
PEDIR_ORIGEM = (
    "Bora cadastrar um trajeto 🛣️\n\n"
    "<b>De onde você sai?</b>\n" + JEITOS_DE_MANDAR_PONTO + "\n\n"
    "<i>Dica: dá pra mandar tudo de uma vez, ex. <code>/trajeto Olegário Maciel 1930 até Rua Halfeld 500</code></i>"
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
    "Manda /trajeto que eu te ajudo, ou tudo de uma vez: <code>/trajeto Olegário Maciel 1930 até Rua Halfeld 500</code>"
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
        linhas += ["", f"⚠️ <b>Já alagou no caminho</b>: {nomes}"]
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
