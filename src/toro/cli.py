"""Ponto de entrada e raiz de composição (onde as peças concretas são ligadas).

toro rodar                 # bot + monitoramento (uso no GitHub Actions)
toro rodar --simular       # não envia nada, imprime no terminal
toro situacao --lat .. --lon .. [--rio]   # avalia um ponto, sem bot
toro gerar-chave           # cria a chave de criptografia dos dados
toro radar-reavaliar [--gravar PASTA | --de PASTA]   # testa os avisos de radar nas últimas 2 h
"""

from __future__ import annotations

import argparse
import functools
import logging
import os
import sys
import time
from collections.abc import Callable, Sequence
from collections.abc import Set as AbstractSet
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet

from .adaptadores.cemaden import NivelRioCemaden, PluviometrosCemaden
from .adaptadores.diversos import CanalConsole, PublicadorArquivo, RelogioSistema
from .adaptadores.geocodificacao import GeocodificadorBrasil, caixa_em_volta
from .adaptadores.http import ClienteHttpUrllib, ClienteHttpVigiado
from .adaptadores.openmeteo import PrevisaoOpenMeteo
from .adaptadores.osrm import RoteadorOsrm, rota_em_linha_reta
from .adaptadores.radar_reavaliacao import ClienteHttpGravador, ClienteHttpPasta, grade_de_pontos, reavaliar, relatorio
from .adaptadores.rainviewer import RadarRainViewer, pixel_global
from .adaptadores.redemet import RadarRedemet
from .adaptadores.repositorio import RepositorioCriptografado, derivar_chave
from .adaptadores.telegram import (
    ROTULO_APELIDO,
    CanalTelegram,
    base_da_fila,
    derivar_segredo,
    publicar_painel,
    publicar_relato_vigia,
)
from .aplicacao import fontes, monitorar, pecas, vigia_do_vigia
from .aplicacao.bot import AreaAtendida, ProcessadorBot
from .aplicacao.coleta import Panorama, coletar
from .aplicacao.painel import apelidador, montar_painel
from .aplicacao.radar_reserva import RadarComReserva
from .aplicacao.trajetos import ConsultorTrajetos
from .aplicacao.vigia import montar_relato
from .apresentacao import mensagens as txt
from .config import Configuracao, Segredos
from .dominio.areas_risco import AreaRisco, Frente
from .dominio.modelos import Avaliacao, Coordenada, Local
from .portas import CanalMensagens, ClienteHttp, FonteRadar, MensagemSaida
from .privacidade import instalar_filtro

log = logging.getLogger("toro")
RAIZ = Path.cwd()
FUSO = ZoneInfo("America/Sao_Paulo")


def _panorama(cfg: Configuracao, http: ClienteHttp, status_anterior: dict[str, Any] | None = None) -> Panorama:
    radar = _radar(cfg, http)
    return coletar(
        agora=RelogioSistema().agora(),
        pluviometros=PluviometrosCemaden(http, cfg.cidade.ibge),
        nivel_rio=NivelRioCemaden(http, cfg.cidade.ibge),
        radar_fabrica=radar,
        radar_conferencia=radar.conferencia,
        situacao_radares=lambda: radar.situacao,
        pontos=cfg.pontos,
        areas_risco=_areas_risco(cfg),
        historico=fontes.historico_ao_vivo(status_anterior),
    )


def _radar(cfg: Configuracao, http: ClienteHttp) -> RadarComReserva:
    """RainViewer; se cair ou ficar velha, o radar da Aeronáutica (REDEMET), se houver chave.

    Com as duas no ar, a REDEMET confere os avisos de radar da RainViewer."""
    fontes_radar: list[tuple[str, Callable[[], FonteRadar]]] = [("RainViewer", lambda: RadarRainViewer(http, cfg.paleta_radar))]
    chave = Segredos().redemet_api_key.get_secret_value()
    if chave:
        fontes_radar.append(("REDEMET", lambda: RadarRedemet(http, chave, cfg.paleta_redemet)))
    return RadarComReserva(fontes_radar, lambda: datetime.now(UTC))


def _areas_risco(cfg: Configuracao) -> tuple[AreaRisco, ...]:
    """Base de áreas de risco; se estiver com problema, o resto dos alertas segue."""
    try:
        return cfg.areas_risco
    except Exception:
        log.exception("base de áreas de risco inválida; seguindo sem avisos de deslizamento")
        return ()


def _canal_telegram(http: ClienteHttp, token: str) -> CanalTelegram:
    """Usa a fila do webhook (resposta rápida) se ele estiver registrado; senão, polling."""
    canal = CanalTelegram(http, token)
    try:
        url = canal.url_webhook()
    except Exception as e:
        log.warning("não consegui consultar o webhook (%s); usando polling", e)
        return canal
    base = base_da_fila(url) if url else None
    if base:
        log.info("lendo mensagens da fila do webhook")
        return CanalTelegram(http, token, base)
    if url:
        log.warning("há um webhook desconhecido registrado no bot; o polling vai falhar até removê-lo")
    return canal


# fonte de dados -> peças (serviços) que a alimentam; aviso de peça já cobre o da fonte
PECAS_DA_FONTE = {
    fontes.PLUVIOMETROS: {"cemaden_estacoes", "cemaden_serie"},
    fontes.RIO: {"cemaden_rio"},
    fontes.RADAR: {"radar"},
    fontes.RADAR_RESERVA: {"radar_reserva"},
}


def _admins() -> list[str]:
    bruto = os.environ.get("TELEGRAM_ADMIN_ID", "")
    return [a.strip() for a in bruto.replace(";", ",").split(",") if a.strip()]


def _avisar_pecas(canal: CanalMensagens, avisos: Sequence[pecas.AvisoPeca]) -> None:
    """Peça caiu, segue fora ou voltou: uma mensagem só ao admin, juntando tudo da rodada."""
    if not avisos:
        return
    for a in avisos:
        log.warning("peça %s: %s (%s)", a.peca.id, a.tipo, a.erro)
    texto = txt.admin_pecas(list(avisos), lambda d: d.astimezone(FUSO).strftime("%d/%m %H:%M"))
    for admin in _admins():
        canal.enviar(MensagemSaida(admin, texto))


def _avisar_admin(canal: CanalMensagens, mudancas: Sequence[fontes.Mudanca], ja_avisadas: AbstractSet[str] = frozenset()) -> None:
    """Fonte caiu (há mais de 30 min) ou voltou: uma mensagem ao admin, se houver TELEGRAM_ADMIN_ID.

    Pula a fonte cuja peça já foi avisada (o aviso da peça é mais preciso e veio antes).
    """
    mudancas = [m for m in mudancas if not (PECAS_DA_FONTE.get(m.fonte, set()) & ja_avisadas)]
    for admin in _admins():
        for m in mudancas:
            desde = m.desde.astimezone(FUSO).strftime("%d/%m %H:%M")
            canal.enviar(MensagemSaida(admin, txt.admin_fonte(fontes.NOMES[m.fonte], m.caiu, desde)))


def cmd_rodar(args: argparse.Namespace) -> int:
    inicio = time.monotonic()
    cfg = Configuracao(RAIZ / "config")
    seg = Segredos()
    token = seg.telegram_token.get_secret_value()
    if not token and not args.simular:
        log.warning("TELEGRAM_TOKEN não configurado: cadastre o secret no GitHub. Nada a fazer neste ciclo.")
        return 0
    registro = pecas.Registro()  # o que cada serviço externo fez nesta rodada (sem requisição a mais)
    http = ClienteHttpVigiado(ClienteHttpUrllib(), registro)
    chave = seg.dados_chave.get_secret_value() or (derivar_chave(token) if token else "")
    repo = RepositorioCriptografado(RAIZ / args.dados, chave)
    canal: CanalMensagens = CanalConsole() if args.simular else _canal_telegram(http, token)

    publicador = PublicadorArquivo(RAIZ / args.status)
    status_anterior = publicador.ler()  # também é a memória do último dado bom de cada fonte

    @functools.cache
    def coleta() -> tuple[Panorama, frozenset[str], tuple[str, ...], dict[str, Any]]:
        cru = _panorama(cfg, http, status_anterior)
        fora_agora = frozenset(fontes.fontes_fora_agora(cru))
        p, usados = fontes.reaproveitar(cru, status_anterior)
        p, historico_rio = fontes.tendencia_rio(p, status_anterior, leitura_nova=fontes.RIO not in fora_agora)
        return p, fora_agora, usados, historico_rio

    def panorama() -> Panorama:
        return coleta()[0]

    def nota_fontes() -> str:
        _, fora_agora, usados, _ = coleta()
        return txt.nota_fontes(fora_agora - {fontes.RIO} - fontes.SO_PARA_O_ADMIN, bool(usados))

    def avaliar_locais(locais: Sequence[Local]) -> list[Avaliacao]:
        p = panorama()
        return [monitorar.avaliar_local(p, loc, cfg.limiares) for loc in locais]

    dados = repo.carregar()
    bot_com_erro = False

    if not args.sem_bot and not args.simular:
        bot = ProcessadorBot(
            canal,
            AreaAtendida(cfg.cidade.centro, cfg.cidade.raio_atendido_km),
            cfg.rio,
            cfg.limiares.rio_distancia_max_km,
            avaliar_locais,
            GeocodificadorBrasil(http, cfg.cidade.nome, cfg.cidade.uf, caixa_em_volta(cfg.cidade.centro, cfg.cidade.raio_atendido_km)),
            roteador=RoteadorOsrm(http),
            consultor=ConsultorTrajetos(
                PrevisaoOpenMeteo(http),
                RelogioSistema(),
                FUSO,
                avaliar_locais,
                cfg.pontos,
                cfg.rio,
                cfg.limiares.rio_distancia_max_km,
            ),
            rota_reserva=rota_em_linha_reta,
            areas_deslizamento=tuple(
                a for a in _areas_risco(cfg) if a.frente is Frente.GEOLOGICA and a.grau >= cfg.limiares.deslizamento_grau_minimo
            ),
            margem_blocos_km=cfg.limiares.queda_blocos_margem_m / 1000,
            nota_fontes=nota_fontes,
        )
        try:
            n = bot.processar(dados)
            log.info("mensagens tratadas: %d", n)
        except Exception:
            # falha no cadastro não pode impedir os alertas de quem já está inscrito
            log.exception("bot indisponível neste ciclo; seguindo para o monitoramento")
            bot_com_erro = True
        repo.salvar(dados)  # salva já: cadastro não pode se perder se o monitor falhar

    p, fora_agora, _, historico_rio = coleta()
    saude, mudancas = fontes.atualizar_saude(p.agora, set(fora_agora), status_anterior, p.rios)
    pecas_antes = (status_anterior or {}).get("pecas")
    previa, _ = pecas.julgar(p.agora, registro, pecas_antes)  # sem efeito: só para pular aviso repetido e para o painel
    _avisar_admin(canal, mudancas, pecas.avisadas(previa))
    rel = monitorar.ciclo(p, dados, {canal.nome: canal}, cfg.limiares, fontes.fora_desde(saude), nota_fontes())
    log.info("ciclo: %s", rel)
    repo.salvar(dados)
    if isinstance(canal, CanalTelegram) and canal.fila_url:
        # o cron do worker usa isto para decidir de quanto em quanto tempo nos acordar
        sinal = None
        try:
            relato = montar_relato(p, rel.nivel_max, cfg.cidade.centro, cfg.cidade.raio_atendido_km, cfg.limiares, fora_agora)
            sinal = relato["sinal"]
            publicar_relato_vigia(http, token, canal.fila_url, relato)
            log.info("vigia: sinal=%s nivel=%d estacoes=%d", relato["sinal"], relato["nivel"], len(relato["estacoes"]))
        except Exception as e:
            log.warning("não consegui mandar o relato ao vigia (o worker segue no modo seguro): %s", e)
        # painel do admin no Telegram (Mini App do worker); falhar aqui não afeta os avisos
        try:
            painel = montar_painel(
                panorama(),
                dados,
                rel,
                cfg.limiares,
                cfg.cidade.centro,
                cfg.cidade.raio_atendido_km,
                apelidador(derivar_segredo(token, ROTULO_APELIDO)),
                sinal,
                saude,
                {"duracao_s": round(time.monotonic() - inicio, 1), "bot_com_erro": bot_com_erro},
                pecas.para_o_painel(previa),
            )
            publicar_painel(http, token, canal.fila_url, painel)
        except Exception as e:
            log.warning("não consegui atualizar o painel: %s", e)
    rio_medido = p.agora if fontes.RIO not in fora_agora else fontes.data_iso((status_anterior or {}).get("rio_medido_em"))
    estado_pecas, avisos_pecas = pecas.julgar(p.agora, registro, pecas_antes)
    _avisar_pecas(canal, avisos_pecas)
    status = monitorar.resumo_publico(p, saude, rio_medido, historico_rio)
    status["pecas"] = estado_pecas  # só nomes, contagens e tipo do erro (o status.json é público)
    publicador.publicar(status)
    if (estado_pecas.get("telegram") or {}).get("situacao") == "fora":
        # sem Telegram o admin não fica sabendo: o workflow falha e o GitHub manda e-mail
        log.error("Telegram fora do ar nesta rodada")
        return 3
    return 0 if rel.falhas_envio == 0 else 2


def cmd_situacao(args: argparse.Namespace) -> int:
    cfg = Configuracao(RAIZ / "config")
    p = _panorama(cfg, ClienteHttpUrllib())
    local = Local("consulta", args.nome, Coordenada(args.lat, args.lon), args.rio)
    print(txt.status([monitorar.avaliar_local(p, local, cfg.limiares)]))
    if p.falhas:
        print("\nfalhas de coleta:", *p.falhas, sep="\n  ")
    return 0


def cmd_configurar_bot(_: argparse.Namespace) -> int:
    token = Segredos().telegram_token.get_secret_value()
    if not token:
        log.error("TELEGRAM_TOKEN não definido")
        return 1
    canal = CanalTelegram(ClienteHttpUrllib(), token)
    canal.configurar(txt.COMANDOS, txt.DESCRICAO_BOT, txt.DESCRICAO_CURTA_BOT)
    log.info("bot configurado: %d comandos, descrição e descrição curta", len(txt.COMANDOS))
    return 0


def _token_ou_erro() -> str | None:
    token = Segredos().telegram_token.get_secret_value()
    if not token:
        log.error("TELEGRAM_TOKEN não definido")
    return token or None


def cmd_registrar_webhook(args: argparse.Namespace) -> int:
    token = _token_ou_erro()
    if not token:
        return 1
    url = CanalTelegram(ClienteHttpUrllib(), token).registrar_webhook(args.url)
    log.info("webhook registrado em %s", url)
    return 0


def cmd_checar_worker(_: argparse.Namespace) -> int:
    """Vigia do vigia: o worker do Cloudflare e o cron dele estão de pé? Avisa o admin se não."""
    token = _token_ou_erro()
    if not token:
        return 1
    http = ClienteHttpUrllib(tentativas=3)
    canal = CanalTelegram(http, token)
    info = canal.info_webhook()
    base = base_da_fila(str(info.get("url") or ""))
    if not base:
        log.info("bot sem o webhook do worker (lendo por polling): nada a checar")
        return 0
    saude: dict[str, Any] | None = None
    erro: str | None = None
    try:
        bruto = http.obter_json(f"{base}/saude")
        saude = bruto if isinstance(bruto, dict) else None
        erro = None if saude else "resposta estranha"
    except Exception as e:
        if "HTTP 404" in str(e):  # worker ainda sem esta rota (deploy atrasado): não é queda
            log.warning("worker sem /saude ainda; checo só o Telegram")
            erro = None
        else:
            erro = str(e)[:120]
    achados = vigia_do_vigia.problemas(datetime.now(UTC), saude, erro, info)
    if not achados:
        log.info("worker ok: vigia em %s, rodada em %s", (saude or {}).get("vigia_em"), (saude or {}).get("rodada_em"))
        return 0
    for p in achados:
        log.error("worker: %s", p)
    admin = os.environ.get("TELEGRAM_ADMIN_ID", "").strip()
    for destino in [a for a in admin.replace(";", ",").split(",") if a.strip()]:
        canal.enviar(MensagemSaida(destino.strip(), txt.admin_worker(achados)))
    return 1  # o workflow falha: o GitHub também manda e-mail ao dono do repositório


def cmd_remover_webhook(_: argparse.Namespace) -> int:
    token = _token_ou_erro()
    if not token:
        return 1
    CanalTelegram(ClienteHttpUrllib(), token).remover_webhook()
    log.info("webhook removido; o bot volta a ler por polling")
    return 0


def _diagnostico_radar(radar: RadarRainViewer, centro: Coordenada) -> str:
    """Quanto eco forte há em volta do centro nos últimos quadros, e com que cores (confere a paleta)."""
    from collections import Counter

    linhas = ["## Eco em volta do centro (raio ~10 km)", "", "| Quadro (UTC) | dBZ máx | px ≥ 35 | px ≥ 45 |", "|---|---|---|---|"]
    gx, gy = pixel_global(centro)
    cores: Counter[tuple[int, ...]] = Counter()
    for q in radar.quadros[-6:]:
        g = radar._grade(q, int(gx) - 9, int(gy) - 9, 19)
        linhas.append(f"| {datetime.fromtimestamp(q.time, UTC):%H:%M} | {g.max():.0f} | {(g >= 35).sum()} | {(g >= 45).sum()} |")
        for dy in range(-9, 10):
            for dx in range(-9, 10):
                px, py = int(gx) + dx, int(gy) + dy
                cor = radar._tile(px // 256, py // 256, q).getpixel((px % 256, py % 256))
                d = radar._dbz(cor)
                if d is not None and d >= 40 and isinstance(cor, tuple):
                    cores[(*cor, d)] += 1
    linhas += ["", "Cores mais comuns com ≥ 40 dBZ (R, G, B, A, dBZ: pixels): " + ", ".join(f"{c}: {n}" for c, n in cores.most_common(8))]
    return "\n".join(linhas)


def cmd_radar_reavaliar(args: argparse.Namespace) -> int:
    cfg = Configuracao(RAIZ / "config")
    http: ClienteHttpUrllib | ClienteHttpGravador | ClienteHttpPasta
    if args.de:
        http = ClienteHttpPasta(Path(args.de))
    elif args.gravar:
        http = ClienteHttpGravador(ClienteHttpUrllib(), Path(args.gravar))
    else:
        http = ClienteHttpUrllib()
    radar = RadarRainViewer(http, cfg.paleta_radar)
    if args.gravar and not args.de:
        for q in radar.quadros:  # grava a janela da cidade em todos os quadros, para replay
            radar._janela(q, *pixel_global(cfg.cidade.centro))
    pontos = grade_de_pontos(cfg.cidade.centro, args.raio_km, args.passo_km)
    texto = relatorio(reavaliar(radar, pontos, cfg.limiares)) + "\n\n" + _diagnostico_radar(radar, cfg.cidade.centro)
    print(texto)
    resumo = os.environ.get("GITHUB_STEP_SUMMARY")
    if resumo:
        with open(resumo, "a", encoding="utf-8") as f:
            f.write(texto + "\n")
    return 0


def cmd_gerar_chave(_: argparse.Namespace) -> int:
    print(Fernet.generate_key().decode())
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    instalar_filtro()  # logs do Actions são públicos: nada de CEP, chat_id ou coordenada
    ap = argparse.ArgumentParser(prog="toro", description="Toró Alerta — aviso de chuva e alagamento por local")
    sub = ap.add_subparsers(dest="comando", required=True)

    r = sub.add_parser("rodar", help="processa o bot e roda um ciclo de monitoramento")
    r.add_argument("--simular", action="store_true", help="não fala com o Telegram; imprime os avisos")
    r.add_argument("--sem-bot", action="store_true", help="pula o processamento de mensagens")
    r.add_argument("--dados", default="dados/estado.enc", help="arquivo de dados criptografado")
    r.add_argument("--status", default="dados/status.json", help="resumo público da cidade (JSON)")
    r.set_defaults(func=cmd_rodar)

    cw = sub.add_parser("checar-worker", help="vigia do vigia: confere o worker do Cloudflare e avisa o admin")
    cw.set_defaults(func=cmd_checar_worker)

    s = sub.add_parser("situacao", help="avalia um ponto agora")
    s.add_argument("--lat", type=float, required=True)
    s.add_argument("--lon", type=float, required=True)
    s.add_argument("--nome", default="Ponto consultado")
    s.add_argument("--rio", action="store_true", help="considerar cheia do rio")
    s.set_defaults(func=cmd_situacao)

    c = sub.add_parser("configurar-bot", help="registra o menu de comandos e a descrição do bot no Telegram")
    c.set_defaults(func=cmd_configurar_bot)

    w = sub.add_parser("registrar-webhook", help="aponta o bot do Telegram para o worker do Cloudflare")
    w.add_argument("--url", required=True, help="URL base do worker (https://...workers.dev)")
    w.set_defaults(func=cmd_registrar_webhook)

    rw = sub.add_parser("remover-webhook", help="volta o bot para polling")
    rw.set_defaults(func=cmd_remover_webhook)

    g = sub.add_parser("gerar-chave", help="gera a chave de criptografia (DADOS_CHAVE)")
    g.set_defaults(func=cmd_gerar_chave)

    rv = sub.add_parser("radar-reavaliar", help="confere os avisos de radar contra o que aconteceu nas últimas ~2 h")
    rv.add_argument("--gravar", help="pasta onde guardar os quadros baixados (para replay)")
    rv.add_argument("--de", help="pasta com quadros gravados (replay, sem rede)")
    rv.add_argument("--raio-km", type=float, default=12, help="raio da grade de pontos em volta do centro")
    rv.add_argument("--passo-km", type=float, default=2, help="distância entre os pontos da grade")
    rv.set_defaults(func=cmd_radar_reavaliar)

    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
