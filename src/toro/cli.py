"""Ponto de entrada e raiz de composição (onde as peças concretas são ligadas).

toro rodar                 # bot + monitoramento (uso no GitHub Actions)
toro rodar --simular       # não envia nada, imprime no terminal
toro situacao --lat .. --lon .. [--rio]   # avalia um ponto, sem bot
toro gerar-chave           # cria a chave de criptografia dos dados
"""

from __future__ import annotations

import argparse
import functools
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

from cryptography.fernet import Fernet

from .adaptadores.cemaden import NivelRioCemaden, PluviometrosCemaden
from .adaptadores.diversos import CanalConsole, PublicadorArquivo, RelogioSistema
from .adaptadores.geocodificacao import GeocodificadorBrasil, caixa_em_volta
from .adaptadores.http import ClienteHttpUrllib
from .adaptadores.rainviewer import RadarRainViewer
from .adaptadores.repositorio import RepositorioCriptografado, derivar_chave
from .adaptadores.telegram import CanalTelegram
from .aplicacao import monitorar
from .aplicacao.bot import AreaAtendida, ProcessadorBot
from .aplicacao.coleta import Panorama, coletar
from .apresentacao import mensagens as txt
from .config import Configuracao, Segredos
from .dominio.modelos import Avaliacao, Coordenada, Local
from .portas import CanalMensagens

log = logging.getLogger("toro")
RAIZ = Path.cwd()


def _panorama(cfg: Configuracao, http: ClienteHttpUrllib) -> Panorama:
    return coletar(
        agora=RelogioSistema().agora(),
        pluviometros=PluviometrosCemaden(http, cfg.cidade.ibge),
        nivel_rio=NivelRioCemaden(http, cfg.cidade.ibge),
        radar_fabrica=lambda: RadarRainViewer(http, cfg.paleta_radar),
        pontos=cfg.pontos,
    )


def cmd_rodar(args: argparse.Namespace) -> int:
    cfg = Configuracao(RAIZ / "config")
    seg = Segredos()
    token = seg.telegram_token.get_secret_value()
    if not token and not args.simular:
        log.warning("TELEGRAM_TOKEN não configurado: cadastre o secret no GitHub. Nada a fazer neste ciclo.")
        return 0
    http = ClienteHttpUrllib()
    chave = seg.dados_chave.get_secret_value() or (derivar_chave(token) if token else "")
    repo = RepositorioCriptografado(RAIZ / args.dados, chave)
    canal: CanalMensagens = CanalConsole() if args.simular else CanalTelegram(http, token)

    panorama = functools.cache(lambda: _panorama(cfg, http))

    def avaliar_locais(locais: Sequence[Local]) -> list[Avaliacao]:
        p = panorama()
        return [monitorar.avaliar_local(p, loc, cfg.limiares) for loc in locais]

    dados = repo.carregar()

    if not args.sem_bot and not args.simular:
        bot = ProcessadorBot(
            canal,
            AreaAtendida(cfg.cidade.centro, cfg.cidade.raio_atendido_km),
            cfg.rio,
            cfg.limiares.rio_distancia_max_km,
            avaliar_locais,
            GeocodificadorBrasil(http, cfg.cidade.nome, cfg.cidade.uf, caixa_em_volta(cfg.cidade.centro, cfg.cidade.raio_atendido_km)),
        )
        try:
            n = bot.processar(dados)
            log.info("mensagens tratadas: %d", n)
        except Exception:
            # falha no cadastro não pode impedir os alertas de quem já está inscrito
            log.exception("bot indisponível neste ciclo; seguindo para o monitoramento")
        repo.salvar(dados)  # salva já: cadastro não pode se perder se o monitor falhar

    rel = monitorar.ciclo(panorama(), dados, {canal.nome: canal}, cfg.limiares)
    log.info("ciclo: %s", rel)
    repo.salvar(dados)
    PublicadorArquivo(RAIZ / args.status).publicar(monitorar.resumo_publico(panorama()))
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


def cmd_gerar_chave(_: argparse.Namespace) -> int:
    print(Fernet.generate_key().decode())
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    ap = argparse.ArgumentParser(prog="toro", description="Toró Alerta — aviso de chuva e alagamento por local")
    sub = ap.add_subparsers(dest="comando", required=True)

    r = sub.add_parser("rodar", help="processa o bot e roda um ciclo de monitoramento")
    r.add_argument("--simular", action="store_true", help="não fala com o Telegram; imprime os avisos")
    r.add_argument("--sem-bot", action="store_true", help="pula o processamento de mensagens")
    r.add_argument("--dados", default="dados/estado.enc", help="arquivo de dados criptografado")
    r.add_argument("--status", default="dados/status.json", help="resumo público da cidade (JSON)")
    r.set_defaults(func=cmd_rodar)

    s = sub.add_parser("situacao", help="avalia um ponto agora")
    s.add_argument("--lat", type=float, required=True)
    s.add_argument("--lon", type=float, required=True)
    s.add_argument("--nome", default="Ponto consultado")
    s.add_argument("--rio", action="store_true", help="considerar cheia do rio")
    s.set_defaults(func=cmd_situacao)

    c = sub.add_parser("configurar-bot", help="registra o menu de comandos e a descrição do bot no Telegram")
    c.set_defaults(func=cmd_configurar_bot)

    g = sub.add_parser("gerar-chave", help="gera a chave de criptografia (DADOS_CHAVE)")
    g.set_defaults(func=cmd_gerar_chave)

    args = ap.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
