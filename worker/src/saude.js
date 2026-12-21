/**
 * Saúde do bot para o painel do admin: um semáforo e o histórico de 48 h.
 *
 * De onde vem cada peça:
 *   - monitor (GitHub Actions): a cada rodada o Python manda o painel (POST
 *     /painel); o vigia anota cada vez que acorda o GitHub. Disparo sem painel
 *     em ESPERA_RELATO_MIN = rodada perdida.
 *   - vigia (cron deste worker): grava `ultima_vigia` a cada 5 min.
 *   - fontes (Cemaden, rio, radar): o Python manda, por fonte, desde quando
 *     está fora e quando respondeu pela última vez (src/toro/aplicacao/fontes.py).
 *   - Telegram: envios com erro na rodada e mensagens paradas na fila.
 *
 * Estados: "ok", "atencao" (degradado, os avisos ainda saem) e "falha"
 * (alguma peça parada; pode haver aviso que não sai).
 */

import { ESPERA_RELATO_MIN } from "./vigia.js";

const MIN = 60_000;
const HORA = 60 * MIN;
export const JANELA_H = 48;
export const FONTES = ["pluviometros", "rio", "radar", "radar_reserva"];
export const NOMES_FONTES = {
  pluviometros: "Pluviômetros (Cemaden)",
  rio: "Rio Paraibuna (Cemaden)",
  radar: "Radar (RainViewer)",
  radar_reserva: "Radar reserva (Aeronáutica/REDEMET)",
};
// fontes que, fora do ar, deixam o bot degradado mas não sem aviso (o principal segue)
const SO_ATENCAO = new Set(["radar_reserva"]);

const ORDEM = { ok: 0, atencao: 1, falha: 2 };
const pior = (estados) => estados.reduce((a, b) => (ORDEM[b] > ORDEM[a] ? b : a), "ok");
const ms = (iso) => (typeof iso === "string" ? Date.parse(iso) : NaN);
const idadeMin = (iso, agora) => {
  const t = ms(iso);
  return Number.isFinite(t) ? (agora - t) / MIN : Infinity;
};

// ---------------- histórico (guardado no D1) ----------------

/** Resumo de uma rodada, pequeno o bastante para guardar 48 h no D1. */
export function amostraDaRodada(painel) {
  const f = painel.fontes || {};
  const fora = FONTES.filter((k) => f[k] && f[k].fora_desde);
  const c = painel.cidade || {};
  const r = painel.rodada || {};
  return {
    em: painel.gerado_em,
    fora,
    pluvio: [Number(c.pluviometros_respondendo) || 0, Number(c.pluviometros_total) || 0],
    erros_envio: Number((painel.ciclo || {}).falhas_envio) || 0,
    bot_erro: r.bot_com_erro === true,
    duracao_s: Number.isFinite(r.duracao_s) ? r.duracao_s : null,
  };
}

/** Junta um item à lista (ordem de tempo), sem repetir e só com as últimas JANELA_H horas. */
export function juntarNaJanela(lista, item, agora, chave = (x) => x.em) {
  const corte = agora - JANELA_H * HORA;
  const saida = (Array.isArray(lista) ? lista : []).filter((x) => x && ms(chave(x)) >= corte && chave(x) !== chave(item));
  if (ms(chave(item)) >= corte) saida.push(item);
  saida.sort((a, b) => ms(chave(a)) - ms(chave(b)));
  return saida;
}

// ---------------- semáforo ----------------

/**
 * Disparos que não viraram rodada: nenhuma amostra chegou entre o disparo e
 * ESPERA_RELATO_MIN depois (o disparo mais recente só conta depois do prazo).
 */
export function disparosPerdidos(disparos, amostras, agora) {
  const tempos = (amostras || []).map((a) => ms(a.em)).filter(Number.isFinite);
  return (disparos || []).filter((d) => {
    const t = ms(d);
    if (!Number.isFinite(t) || agora - t < ESPERA_RELATO_MIN * MIN) return false;
    return !tempos.some((x) => x >= t - MIN && x <= t + ESPERA_RELATO_MIN * MIN);
  });
}

function itemMonitor(d, agora) {
  const p = d.painel;
  const ritmo = (d.vigia && d.vigia.ultima && d.vigia.ultima.minutos) || 180;
  const idade = idadeMin(p && p.gerado_em, agora);
  const falhas = (d.saude_monitor && d.saude_monitor.falhas) || 0;
  let estado = "ok";
  let detalhe = `ritmo atual: a cada ${ritmo} min`;
  if (falhas >= 2 || idade > 2 * ritmo + ESPERA_RELATO_MIN) {
    estado = "falha";
    detalhe = falhas ? `${falhas} rodadas seguidas sem resposta` : "rodada atrasada";
  } else if (falhas === 1 || idade > ritmo + ESPERA_RELATO_MIN) {
    estado = "atencao";
    detalhe = falhas ? "a última rodada não respondeu" : "rodada um pouco atrasada";
  }
  const r = (p && p.rodada) || {};
  if (estado === "ok" && r.bot_com_erro) {
    estado = "atencao";
    detalhe = "o bot deu erro ao ler as mensagens (os avisos seguiram)";
  }
  return { id: "monitor", nome: "Rodadas (GitHub Actions)", estado, desde: p && p.gerado_em, rotulo: "última rodada", detalhe, extra: Number.isFinite(r.duracao_s) ? `levou ${Math.round(r.duracao_s)} s` : null };
}

function itemVigia(d, agora) {
  const u = d.vigia && d.vigia.ultima;
  const idade = idadeMin(u && u.em, agora);
  const estado = idade <= 12 ? "ok" : idade <= 30 ? "atencao" : "falha";
  return {
    id: "vigia",
    nome: "Vigia (cron do Cloudflare)",
    estado,
    desde: u && u.em,
    rotulo: "última checagem",
    detalhe: estado === "ok" ? "checa a chuva a cada 5 min" : "o cron parou: ninguém acorda o monitor",
  };
}

function itemFonte(id, f, agora) {
  const base = { id, nome: NOMES_FONTES[id], rotulo: "último dado bom", desde: f && f.ultimo_ok };
  if (!f) return { ...base, estado: "atencao", detalhe: "sem informação (rodada anterior a esta versão)" };
  if (id === "radar_reserva") {
    if (f.fora_desde) return { ...base, estado: "atencao", detalhe: "fora do ar: avisos saem sem conferência e não há reserva se a RainViewer cair", fora_desde: f.fora_desde, extra: f.problema || null };
    return { ...base, estado: "ok", desde: f.dado_em || f.ultimo_ok, rotulo: "último quadro", detalhe: "respondendo; confere os avisos de radar" };
  }
  if (f.fora_desde) return { ...base, estado: "falha", detalhe: "fora do ar; o bot usa o último dado bom por um tempo", fora_desde: f.fora_desde };
  if (id === "pluviometros") {
    const n = Number(f.respondendo) || 0;
    const t = Number(f.total) || 0;
    const estado = t && n / t < 0.5 ? "atencao" : "ok";
    return { ...base, estado, desde: f.dado_em || f.ultimo_ok, detalhe: `${n} de ${t} estações com dado recente` };
  }
  if (id === "rio") {
    if (f.parado_h) return { ...base, rotulo: "última resposta do Cemaden", estado: "atencao", detalhe: `leitura igual há ${Math.floor(f.parado_h)} h: o sensor pode estar travado` };
    return { ...base, estado: "ok", detalhe: "leitura mudando normalmente" };
  }
  const idade = idadeMin(f.dado_em, agora);
  if (f.usando === "REDEMET") return { ...base, estado: "atencao", desde: f.dado_em || f.ultimo_ok, detalhe: "RainViewer fora: usando o radar da Aeronáutica (reserva)" };
  if (idade > 30) return { ...base, estado: "atencao", desde: f.dado_em || f.ultimo_ok, detalhe: "o quadro do radar está velho" };
  return { ...base, estado: "ok", desde: f.dado_em || f.ultimo_ok, detalhe: "quadro recente" };
}

function itemTelegram(d, agora) {
  const p = d.painel || {};
  const erros = (p.ciclo && p.ciclo.falhas_envio) || 0;
  const fila = d.fila || 0;
  const velho = idadeMin(p.gerado_em, agora) > 15;
  if (erros) return { id: "telegram", nome: "Envio pelo Telegram", estado: "atencao", detalhe: `${erros} avisos não saíram na última rodada (tenta de novo na próxima)` };
  if (fila && velho) return { id: "telegram", nome: "Envio pelo Telegram", estado: "atencao", detalhe: `${fila} mensagens esperando o bot` };
  return { id: "telegram", nome: "Envio pelo Telegram", estado: "ok", detalhe: fila ? `${fila} mensagens a caminho` : "sem erros" };
}

/** Porcentagem de rodadas em que cada fonte respondeu, e quantas rodadas se perderam. */
export function disponibilidade(amostras, disparos, agora) {
  const n = (amostras || []).length;
  const fontes = {};
  for (const f of FONTES) fontes[f] = n ? Math.round((1000 * amostras.filter((a) => !(a.fora || []).includes(f)).length) / n) / 10 : null;
  const perdidas = disparosPerdidos(disparos, amostras, agora).length;
  const esperadas = n + perdidas;
  return { rodadas: n, perdidas, monitor: esperadas ? Math.round((1000 * n) / esperadas) / 10 : null, fontes };
}

/**
 * Faixa de JANELA_H horas, uma casa por hora (a mais antiga primeiro), para
 * cada linha: "monitor" e cada fonte. Casa: "ok" | "atencao" | "falha" | null (sem rodada).
 */
export function faixas(amostras, disparos, agora) {
  const inicio = Math.floor(agora / HORA) * HORA - (JANELA_H - 1) * HORA;
  const casa = (iso) => Math.floor((ms(iso) - inicio) / HORA);
  const linhas = { monitor: Array(JANELA_H).fill(null) };
  for (const f of FONTES) linhas[f] = Array(JANELA_H).fill(null);
  const marcar = (linha, i, estado) => {
    if (i < 0 || i >= JANELA_H) return;
    linha[i] = linha[i] === null ? estado : pior([linha[i], estado]);
  };
  for (const a of amostras || []) {
    const i = casa(a.em);
    marcar(linhas.monitor, i, a.bot_erro || a.erros_envio ? "atencao" : "ok");
    for (const f of FONTES) marcar(linhas[f], i, (a.fora || []).includes(f) ? "falha" : "ok");
  }
  for (const d of disparosPerdidos(disparos, amostras, agora)) marcar(linhas.monitor, casa(d), "falha");
  return { inicio: new Date(inicio).toISOString(), horas: JANELA_H, linhas };
}

/** Tudo o que a seção de saúde do painel mostra. `d`: o que dadosCompletos leu do D1. */
export function avaliarSaude(d, agora) {
  const p = d.painel || {};
  const f = p.fontes || null;
  const itens = [
    itemMonitor(d, agora),
    itemVigia(d, agora),
    // reserva só aparece quando o bot tem a chave (o Python só manda a linha nesse caso)
    ...FONTES.filter((id) => !SO_ATENCAO.has(id) || (f && f[id])).map((id) => itemFonte(id, f && f[id], agora)),
    itemTelegram(d, agora),
  ];
  const servicos = (Array.isArray(p.servicos) ? p.servicos : []).map((sv) => ({
    ...sv,
    estado: sv.situacao === "fora" ? (sv.tipo === "critica" ? "falha" : "atencao") : sv.situacao === "parcial" ? "atencao" : "ok",
  }));
  const parado = itens.some((i) => (i.id === "monitor" || i.id === "vigia") && i.estado === "falha");
  const geral = parado ? "falha" : pior([...itens, ...servicos].map((i) => i.estado));
  const frases = { ok: "Tudo funcionando", atencao: "Funcionando com problemas", falha: parado ? "Bot parado: avisos podem não sair" : "Serviço externo fora do ar" };
  return {
    geral,
    frase: frases[geral],
    itens,
    servicos,
    disponibilidade: disponibilidade(d.amostras, d.disparos, agora),
    faixas: faixas(d.amostras, d.disparos, agora),
  };
}

/**
 * GET /saude: só horários, sem dado de ninguém. Quem lê: o workflow
 * `vigia-do-vigia` do GitHub (e qualquer monitor de uptime externo).
 */
export function saudePublica(d, agora) {
  const s = avaliarSaude(d, agora);
  const estado = (id) => (s.itens.find((i) => i.id === id) || {}).estado || null;
  return {
    ok: true,
    agora: new Date(agora).toISOString(),
    geral: s.geral,
    vigia_em: (d.vigia && d.vigia.ultima && d.vigia.ultima.em) || null,
    rodada_em: (d.painel && d.painel.gerado_em) || null,
    monitor: estado("monitor"),
    vigia: estado("vigia"),
  };
}
