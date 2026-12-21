/**
 * Vigia: decide QUANDO acordar o workflow `monitor` no GitHub Actions.
 *
 * Por quê: cada rodada do Actions leva ~1 min de máquina. Rodar a cada 5 min
 * sempre seria desperdício no tempo seco (e, com repositório privado, estoura
 * os 2 mil min/mês grátis). Então o cron daqui (grátis) roda a cada 5 min, faz uma checagem
 * leve e só dispara o Actions no ritmo que a situação pede:
 *
 *   5 min   chuva forte agora, ou algum inscrito em ALERTA/PERIGO, ou o Python
 *           viu sinal forte (radar forte perto, rio em cota de atenção)
 *   15 min  chuva fraca, algum inscrito em ATENÇÃO, ou radar moderado perto
 *   30 min  sem informação confiável (fontes fora do ar): por segurança
 *   180 min tempo seco: só uma checagem de rotina
 *
 * A checagem leve usa os pluviômetros do Cemaden da cidade, cuja lista (ids)
 * vem do próprio Python a cada rodada, junto com o resumo da situação
 * (POST /vigia). Mensagens de gente falando com o bot continuam disparando na
 * hora, e contam no mesmo orçamento do mês (que só freia em repositório privado).
 *
 * O vigia também é o "dead-man switch": se o GitHub é acordado e o Python não
 * manda relato em 20 min, duas vezes seguidas, o admin (TELEGRAM_ADMIN_ID)
 * recebe um Telegram dizendo que o monitor parou, e outro quando ele volta.
 */

import { juntarNaJanela } from "./saude.js";

export const ROTULO_VIGIA = "toro-alerta/vigia";
export const MAX_ESTACOES = 40;
export const URL_HORARIO = "https://mapservices.cemaden.gov.br/MapaInterativoWS/resources/horario";
const SINAIS = new Set(["forte", "chuva", "seco"]);
const MIN = 60_000;
const HORA = 60 * MIN;

/**
 * Orçamento: quantos disparos no mês fazem o ritmo mínimo subir. Só vale com o
 * repositório PRIVADO (var REPO_PRIVADO = "sim" no wrangler.toml); em repositório
 * público o Actions não tem limite de minutos e o vigia não freia.
 */
export const ORCAMENTO = [
  { disparos: 1800, minutosMinimos: 30 },
  { disparos: 1500, minutosMinimos: 15 },
];

// ---------------- funções puras ----------------

/** Aceita só o essencial do relato do Python; devolve null se não servir. */
export function validarRelato(dado) {
  if (!dado || typeof dado !== "object" || Array.isArray(dado)) return null;
  const { sinal, nivel, estacoes } = dado;
  if (!SINAIS.has(sinal)) return null;
  if (!Number.isInteger(nivel) || nivel < 0 || nivel > 3) return null;
  if (!Array.isArray(estacoes) || estacoes.length > 200 || !estacoes.every((e) => Number.isSafeInteger(e) && e > 0)) return null;
  return { sinal, nivel, estacoes: estacoes.slice(0, MAX_ESTACOES) };
}

/**
 * Série horária do Cemaden -> maior chuva (mm) numa hora recente, ou null se
 * não houver dado fresco. Rótulos de hora em UTC (igual ao lado Python).
 */
export function chuvaRecente(serie, agora, janelaH = 2) {
  if (!serie || !Array.isArray(serie.horarios) || !Array.isArray(serie.datas) || !Array.isArray(serie.acumulados)) return null;
  let maior = null;
  serie.datas.forEach((data, i) => {
    const m = /^(\d{2})\/(\d{2})\/(\d{4})$/.exec(String(data));
    const linha = serie.acumulados[i];
    if (!m || !Array.isArray(linha)) return;
    serie.horarios.forEach((rotulo, j) => {
      const v = linha[j];
      const h = parseInt(String(rotulo), 10);
      if (typeof v !== "number" || !Number.isFinite(v) || v < 0 || !(h >= 0 && h <= 23)) return;
      const quando = Date.UTC(+m[3], +m[2] - 1, +m[1], h);
      // a hora em curso também conta (valor parcial)
      if (quando <= agora && agora - quando < (janelaH + 1) * HORA) maior = maior === null ? v : Math.max(maior, v);
    });
  });
  return maior;
}

/**
 * Quantos minutos entre disparos, e por quê.
 * relato: {sinal, nivel, em} do Python (ou null); chuvaMm: maior chuva recente
 * nos pluviômetros (null = nenhum respondeu); consultadas: quantos tentamos.
 */
export function decidirCadencia({ relato, chuvaMm, consultadas, agora, disparosNoMes, orcamento = ORCAMENTO }) {
  const fresco = relato && agora - Date.parse(relato.em) <= 6 * HORA;
  const nivel = fresco ? relato.nivel : 0;
  const sinal = fresco ? relato.sinal : null;
  let minutos;
  let motivo;
  if (nivel >= 2 || sinal === "forte" || (chuvaMm ?? 0) >= 5) {
    [minutos, motivo] = [5, "chuva forte ou alerta ativo"];
  } else if (nivel === 1 || sinal === "chuva" || (chuvaMm ?? 0) > 0) {
    [minutos, motivo] = [15, "chuva fraca ou atenção"];
  } else if (!fresco || consultadas === 0 || chuvaMm === null) {
    [minutos, motivo] = [30, "sem informação confiável"];
  } else {
    [minutos, motivo] = [180, "tempo seco"];
  }
  for (const faixa of orcamento) {
    if (disparosNoMes >= faixa.disparos && minutos < faixa.minutosMinimos) {
      [minutos, motivo] = [faixa.minutosMinimos, `${motivo}; orçamento do mês apertado`];
      break;
    }
  }
  return { minutos, motivo };
}

// ---------------- saúde do monitor ("dead-man switch") ----------------

/** Depois de um disparo, quanto esperar o relato do Python antes de dar a rodada por perdida. */
export const ESPERA_RELATO_MIN = 20;
/** Quantas rodadas perdidas seguidas até avisar o admin (uma só costuma ser soluço do GitHub). */
export const FALHAS_PARA_AVISAR = 2;

/**
 * Julga se o monitor está vivo. Toda rodada que dá certo manda o relato ao
 * worker (POST /vigia). O primeiro disparo ainda sem resposta fica anotado em
 * `pendente`; se nenhum relato chega depois dele em ESPERA_RELATO_MIN, aquela
 * rodada se perdeu (Actions sem cota, token vencido, GitHub fora do ar, erro
 * no Python...). Disparo que o GitHub recusa também conta.
 *
 * Por que o primeiro e não o último: com chuva o vigia dispara a cada 5 min, e
 * o último disparo nunca chegaria a ter 20 min de idade.
 *
 * saude: {pendente, falhas, avisado} guardado no D1. Devolve a saúde nova e,
 * se for o caso, o aviso para o admin ("parou" ou "voltou").
 */
export function julgarSaude({ saude, relatoEm, agora, disparoRecusado = false }) {
  const s = { pendente: null, falhas: 0, avisado: false, ...(saude || {}) };
  delete s.julgado; // formato antigo
  const antes = JSON.stringify(s);
  if (disparoRecusado) s.falhas += 1;
  const tPendente = s.pendente ? Date.parse(s.pendente) : NaN;
  const tRelato = relatoEm ? Date.parse(relatoEm) : NaN;
  if (Number.isFinite(tPendente)) {
    if (Number.isFinite(tRelato) && tRelato >= tPendente) {
      // o Python respondeu: está vivo
      s.falhas = 0;
      s.pendente = null;
    } else if (agora - tPendente >= ESPERA_RELATO_MIN * MIN) {
      s.falhas += 1;
      s.pendente = null; // o próximo disparo abre outra espera
    }
  } else if (s.falhas > 0 && !disparoRecusado && Number.isFinite(tRelato) && agora - tRelato < ESPERA_RELATO_MIN * MIN) {
    // sem disparo pendente, mas chegou relato novo (ex.: rodada acordada por mensagem)
    s.falhas = 0;
  }
  let aviso = null;
  if (s.falhas >= FALHAS_PARA_AVISAR && !s.avisado) {
    s.avisado = true;
    aviso = "parou";
  } else if (s.falhas === 0 && s.avisado) {
    s.avisado = false;
    aviso = "voltou";
  }
  return { saude: s, aviso, mudou: JSON.stringify(s) !== antes };
}

/** Abre a espera pelo relato, se ainda não houver uma aberta. */
export function marcarPendente(saude, agora) {
  const s = { pendente: null, falhas: 0, avisado: false, ...(saude || {}) };
  if (!s.pendente) s.pendente = new Date(agora).toISOString();
  return s;
}

// ---------------- Cemaden visto pelo vigia ----------------

/** Rodadas seguidas (de 5 min) com TODAS as consultas ao Cemaden falhando até avisar. */
export const CEMADEN_FALHAS_PARA_AVISAR = 2;

/**
 * O vigia já consulta o Cemaden a cada 5 min; se todas as consultas falham,
 * ele mesmo avisa o admin, sem esperar a próxima rodada do Python (que no
 * tempo seco pode levar 3 h). Nenhuma requisição a mais.
 * estado: {seguidas, avisado, erro}. Devolve o estado novo e "caiu" | "voltou" | null.
 */
export function julgarCemadenVigia(estado, { consultadas, falharam, erro }) {
  const s = { seguidas: 0, avisado: false, erro: null, ...(estado || {}) };
  if (!consultadas) return { estado: s, aviso: null, mudou: false };
  if (falharam === consultadas) {
    s.seguidas += 1;
    s.erro = erro || s.erro;
    if (!s.avisado && s.seguidas >= CEMADEN_FALHAS_PARA_AVISAR) {
      s.avisado = true;
      return { estado: s, aviso: "caiu", mudou: true };
    }
    return { estado: s, aviso: null, mudou: true };
  }
  const voltou = s.avisado;
  const mudou = s.seguidas > 0 || s.avisado;
  return { estado: { seguidas: 0, avisado: false, erro: null }, aviso: voltou ? "voltou" : null, mudou };
}

export function textoAvisoCemaden(aviso, { consultadas, erro }) {
  if (aviso === "voltou") return "✅ <b>Voltou</b>: Cemaden: chuva hora a hora das estações (visto pelo vigia do Cloudflare).";
  return (
    "🔴 <b>Falha</b>: Cemaden: chuva hora a hora das estações (visto pelo vigia do Cloudflare)\n" +
    `Erro: ${erro || "sem resposta"} · todas as ${consultadas} estações, duas checagens seguidas\n` +
    "Enquanto isso: o vigia acorda o bot a cada 30 min no modo seguro e os avisos usam o último dado bom e o radar."
  );
}

const HORA_BR = new Intl.DateTimeFormat("pt-BR", { timeZone: "America/Sao_Paulo", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

/** Texto do aviso ao admin (HTML do Telegram). */
export function textoAvisoSaude(aviso, { falhas, relatoEm, repo }) {
  if (aviso === "voltou") return "✅ <b>Toró</b>: o monitor voltou a rodar. Os avisos automáticos estão de novo no ar.";
  const ultimo = relatoEm && Number.isFinite(Date.parse(relatoEm)) ? HORA_BR.format(new Date(relatoEm)) : "desconhecida";
  const link = repo ? `\nVeja os erros em https://github.com/${repo}/actions/workflows/monitor.yml` : "";
  return (
    "⚠️ <b>Toró</b>: o monitor parou de rodar. " +
    `${falhas} tentativas seguidas sem resposta; última rodada boa: ${ultimo}.\n` +
    "Enquanto isso, ninguém recebe aviso de chuva." +
    link
  );
}

export function mesDe(agora) {
  return new Date(agora).toISOString().slice(0, 7);
}

// ---------------- estado no D1 ----------------

export async function garantirTabela(db) {
  await db.prepare("CREATE TABLE IF NOT EXISTS vigia (chave TEXT PRIMARY KEY, valor TEXT NOT NULL)").run();
}

export async function lerEstado(db, chave) {
  const linha = await db.prepare("SELECT valor FROM vigia WHERE chave = ?1").bind(chave).first();
  if (!linha) return null;
  try {
    return JSON.parse(linha.valor);
  } catch {
    return null;
  }
}

export async function gravarEstado(db, chave, valor) {
  await db
    .prepare("INSERT INTO vigia (chave, valor) VALUES (?1, ?2) ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor")
    .bind(chave, JSON.stringify(valor))
    .run();
}

/** Anota um disparo feito (para o ritmo e para o orçamento do mês). */
export async function anotarDisparo(db, agora, { marcarEspera = true } = {}) {
  await garantirTabela(db);
  if (marcarEspera) await gravarEstado(db, "saude_monitor", marcarPendente(await lerEstado(db, "saude_monitor"), agora));
  const mes = mesDe(agora);
  const contagem = (await lerEstado(db, "contagem")) || {};
  const n = contagem.mes === mes ? contagem.n + 1 : 1;
  await gravarEstado(db, "contagem", { mes, n });
  await gravarEstado(db, "ultimo_disparo", new Date(agora).toISOString());
  // histórico de 48 h para o painel (disparo sem rodada = rodada perdida)
  const disparos = (await lerEstado(db, "disparos_48h")) || [];
  await gravarEstado(db, "disparos_48h", juntarNaJanela(disparos, new Date(agora).toISOString(), agora, (x) => x));
}

// ---------------- rodada do cron ----------------

/**
 * Uma rodada do cron. `disparar()` acorda o GitHub e devolve true se deu certo.
 * Devolve o que decidiu (útil para log e teste).
 */
export async function vigiar(env, agora, disparar, fetcher = fetch, avisar = null) {
  const db = env.DB;
  await garantirTabela(db);
  const relato = await lerEstado(db, "relato");
  const ids = relato && Array.isArray(relato.estacoes) ? relato.estacoes.slice(0, MAX_ESTACOES) : [];

  const leituras = await Promise.allSettled(
    ids.map(async (id) => {
      const r = await fetcher(`${URL_HORARIO}/${id}/3`, { headers: { "user-agent": "toro-alerta-vigia" } });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return chuvaRecente(await r.json(), agora);
    }),
  );
  const valores = leituras.filter((l) => l.status === "fulfilled" && l.value !== null).map((l) => l.value);
  const recusadas = leituras.filter((l) => l.status === "rejected");
  try {
    const antes = await lerEstado(db, "cemaden_vigia");
    const erro = recusadas.length ? String(recusadas[0].reason && recusadas[0].reason.message || "erro").slice(0, 40) : null;
    const j = julgarCemadenVigia(antes, { consultadas: ids.length, falharam: recusadas.length, erro });
    if (j.mudou) await gravarEstado(db, "cemaden_vigia", j.estado);
    if (j.aviso && avisar) await avisar(textoAvisoCemaden(j.aviso, { consultadas: ids.length, erro: j.estado.erro || erro }));
  } catch (e) {
    console.warn("não julguei o Cemaden no vigia", String(e));
  }
  const chuvaMm = valores.length ? Math.max(...valores) : null;

  const contagem = (await lerEstado(db, "contagem")) || {};
  const disparosNoMes = contagem.mes === mesDe(agora) ? contagem.n : 0;
  const orcamento = env.REPO_PRIVADO === "sim" ? ORCAMENTO : [];
  let { minutos, motivo } = decidirCadencia({ relato, chuvaMm, consultadas: ids.length, agora, disparosNoMes, orcamento });

  const ultimo = await lerEstado(db, "ultimo_disparo");
  const saudeAntes = await lerEstado(db, "saude_monitor");
  const previa = julgarSaude({ saude: saudeAntes, relatoEm: relato && relato.em, agora });
  if (previa.saude.falhas > 0 && minutos > 30) {
    // a última rodada se perdeu: tenta de novo logo, em vez de esperar 3 h
    [minutos, motivo] = [30, `${motivo}; rodada anterior sem resposta`];
  }

  const passou = ultimo ? (agora - Date.parse(ultimo)) / MIN : Infinity;
  // folga de 2 min: o cron não cai exatamente no mesmo segundo
  const tentou = passou >= minutos - 2;
  const disparou = tentou ? await disparar() : false;
  if (disparou) await anotarDisparo(db, agora, { marcarEspera: false });

  const julgado = julgarSaude({ saude: saudeAntes, relatoEm: relato && relato.em, agora, disparoRecusado: tentou && !disparou });
  const { aviso } = julgado;
  const saude = disparou ? marcarPendente(julgado.saude, agora) : julgado.saude;
  if (julgado.mudou || disparou) await gravarEstado(db, "saude_monitor", saude);
  if (aviso && avisar) {
    try {
      await avisar(textoAvisoSaude(aviso, { falhas: saude.falhas, relatoEm: relato && relato.em, repo: env.GH_REPO }));
    } catch (e) {
      console.warn("não consegui avisar o admin", String(e));
    }
  }

  const resumo = { minutos, motivo, chuvaMm, estacoes: ids.length, responderam: valores.length, disparou, disparosNoMes, falhasSeguidas: saude.falhas };
  console.log("vigia", JSON.stringify(resumo));
  try {
    await gravarEstado(db, "ultima_vigia", { ...resumo, em: new Date(agora).toISOString() }); // para o painel
  } catch (e) {
    console.warn("não anotei a rodada do vigia", String(e));
  }
  return resumo;
}
