import { ROTULO_VIGIA, anotarDisparo, gravarEstado, garantirTabela, validarRelato, vigiar } from "./vigia.js";
import { dadosCompletos, dadosPublicos, entregarDados, pedePainel, receberPainel, responderPedidoPainel } from "./painel.js";
import { paginaPainel, scriptPainel } from "./pagina.js";
import { PEDIR_LINK, avisoHtml, cookieSessao, sessaoValida, usarLink } from "./acesso-web.js";
import { pedeQueda, receberEncostas, tratarQueda } from "./queda.js";

/**
 * Toró Alerta — webhook do Telegram no Cloudflare Workers.
 *
 * Papel: ser a "porta de entrada" instantânea. O cérebro continua no Python
 * (GitHub Actions); aqui só:
 *   1. POST /telegram/webhook  recebe a mensagem, guarda na fila (D1), mostra
 *      "digitando…" para a pessoa e acorda o workflow `monitor`.
 *   2. GET  /getUpdates        entrega a fila ao Python no MESMO formato da
 *      Bot API (`offset` confirma e apaga o que já foi tratado).
 *   3. POST /vigia             recebe do Python o resumo da situação depois
 *      de cada rodada.
 *   4. cron (a cada 5 min)     decide se acorda o `monitor` (ver vigia.js).
 *   5. /painel                 painel do admin como Mini App do Telegram
 *                              (ver painel.js e pagina.js).
 *   6. /sala                   sala de situação pública (só dados abertos).
 *   7. /web                    painel completo no navegador, com link de
 *                              entrada mandado pelo bot (ver acesso-web.js).
 *   8. /queda                  queda de pedra relatada: avisa os vizinhos da
 *                              encosta na hora (ver queda.js); POST /encostas
 *                              recebe do Python quem mora perto de cada encosta.
 *
 * Segredos (wrangler secret): TELEGRAM_TOKEN, GH_DISPATCH_TOKEN e, opcional,
 * TELEGRAM_ADMIN_ID (quem pode abrir o painel).
 * Os tokens do webhook e da fila são DERIVADOS do TELEGRAM_TOKEN por HMAC,
 * do mesmo jeito que o Python faz (toro.adaptadores.webhook), para não haver
 * mais segredos para cadastrar.
 */

export const ROTULO_WEBHOOK = "toro-alerta/webhook";
export const ROTULO_FILA = "toro-alerta/fila";
export { ROTULO_VIGIA };
const LIMITE_LOTE = 100;
const TAMANHO_MAXIMO = 64 * 1024;

export async function derivarSegredo(token, rotulo) {
  const enc = new TextEncoder();
  const chave = await crypto.subtle.importKey("raw", enc.encode(token), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const assinatura = await crypto.subtle.sign("HMAC", chave, enc.encode(rotulo));
  return [...new Uint8Array(assinatura)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

/** Comparação em tempo constante (evita descobrir o segredo pelo tempo de resposta). */
export function iguais(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diferenca = 0;
  for (let i = 0; i < a.length; i++) diferenca |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diferenca === 0;
}

/** Aceita só o essencial de um update do Telegram; devolve null se não servir. */
export function validarUpdate(dado) {
  if (!dado || typeof dado !== "object" || Array.isArray(dado)) return null;
  const id = dado.update_id;
  if (!Number.isSafeInteger(id) || id < 0) return null;
  return dado;
}

/** Chat privado de humano: só nesses mostramos "digitando…". */
export function chatPrivado(update) {
  const m = update.message;
  if (!m || !m.chat || m.chat.type !== "private" || (m.from && m.from.is_bot)) return null;
  return Number.isSafeInteger(m.chat.id) ? m.chat.id : null;
}

function json(corpo, status = 200) {
  return new Response(JSON.stringify(corpo), { status, headers: { "content-type": "application/json; charset=utf-8" } });
}

async function receberWebhook(request, env, ctx) {
  const esperado = await derivarSegredo(env.TELEGRAM_TOKEN, ROTULO_WEBHOOK);
  if (!iguais(request.headers.get("X-Telegram-Bot-Api-Secret-Token") || "", esperado)) {
    return json({ ok: false }, 401);
  }
  const bruto = await request.text();
  if (bruto.length > TAMANHO_MAXIMO) return json({ ok: true, ignorado: "grande demais" });
  let update;
  try {
    update = validarUpdate(JSON.parse(bruto));
  } catch {
    update = null;
  }
  // Responder 200 mesmo para lixo: senão o Telegram reenvia para sempre.
  if (!update) return json({ ok: true, ignorado: "inválido" });

  // /painel do admin é respondido aqui mesmo, sem acordar o Python
  if (pedePainel(update) && (await responderPedidoPainel(update, env, new URL(request.url).origin))) {
    return json({ ok: true });
  }

  // /queda é emergência: avisa os vizinhos aqui mesmo, em segundos
  const chatQueda = pedeQueda(update) ? chatPrivado(update) : null;
  if (chatQueda !== null && (await tratarQueda(update, env, chatQueda))) {
    return json({ ok: true });
  }

  await env.DB.prepare("INSERT OR IGNORE INTO atualizacoes (update_id, payload, recebido_em) VALUES (?1, ?2, ?3)")
    .bind(update.update_id, JSON.stringify(update), new Date().toISOString())
    .run();

  const chat = chatPrivado(update);
  if (chat !== null) ctx.waitUntil(digitando(env, chat));
  ctx.waitUntil(dispararEAnotar(env, Date.now()));
  return json({ ok: true });
}

async function digitando(env, chatId) {
  try {
    await fetch(`https://api.telegram.org/bot${env.TELEGRAM_TOKEN}/sendChatAction`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ chat_id: chatId, action: "typing" }),
    });
  } catch (e) {
    console.warn("sendChatAction falhou", String(e));
  }
}

export async function acordarBot(env, fetcher = fetch) {
  const url = `https://api.github.com/repos/${env.GH_REPO}/actions/workflows/${env.GH_WORKFLOW}/dispatches`;
  try {
    const r = await fetcher(url, {
      method: "POST",
      headers: {
        authorization: `Bearer ${env.GH_DISPATCH_TOKEN}`,
        accept: "application/vnd.github+json",
        "user-agent": "toro-alerta-webhook",
        "x-github-api-version": "2022-11-28",
      },
      body: JSON.stringify({ ref: "main" }),
    });
    if (r.status !== 204) console.warn("dispatch do GitHub respondeu", r.status);
    return r.status === 204;
  } catch (e) {
    console.warn("dispatch do GitHub falhou", String(e));
    return false;
  }
}

async function dispararEAnotar(env, agora) {
  const ok = await acordarBot(env);
  if (ok) {
    try {
      await anotarDisparo(env.DB, agora);
    } catch (e) {
      console.warn("não anotei o disparo", String(e));
    }
  }
  return ok;
}

async function receberRelato(request, env) {
  const esperado = await derivarSegredo(env.TELEGRAM_TOKEN, ROTULO_VIGIA);
  const enviado = (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
  if (!iguais(enviado, esperado)) return json({ ok: false, description: "não autorizado" }, 401);
  const bruto = await request.text();
  let relato = null;
  if (bruto.length <= TAMANHO_MAXIMO) {
    try {
      relato = validarRelato(JSON.parse(bruto));
    } catch {
      relato = null;
    }
  }
  if (!relato) return json({ ok: false, description: "relato inválido" }, 400);
  await garantirTabela(env.DB);
  await gravarEstado(env.DB, "relato", { ...relato, em: new Date().toISOString() });
  return json({ ok: true });
}

async function entregarFila(request, env) {
  const esperado = await derivarSegredo(env.TELEGRAM_TOKEN, ROTULO_FILA);
  const enviado = (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
  if (!iguais(enviado, esperado)) return json({ ok: false, description: "não autorizado" }, 401);

  const offsetTexto = new URL(request.url).searchParams.get("offset");
  if (offsetTexto !== null) {
    const offset = Number(offsetTexto);
    if (!Number.isSafeInteger(offset)) return json({ ok: false, description: "offset inválido" }, 400);
    await env.DB.prepare("DELETE FROM atualizacoes WHERE update_id < ?1").bind(offset).run();
  }
  const { results } = await env.DB.prepare("SELECT payload FROM atualizacoes ORDER BY update_id LIMIT ?1").bind(LIMITE_LOTE).all();
  return json({ ok: true, result: results.map((linha) => JSON.parse(linha.payload)) });
}

async function entrarWeb(request, env) {
  const id = await usarLink(env, new URL(request.url).searchParams.get("t"));
  if (!id) return avisoHtml(PEDIR_LINK);
  return new Response(null, { status: 303, headers: { location: "/web", "set-cookie": await cookieSessao(env, id), "cache-control": "no-store" } });
}

function sairWeb() {
  return new Response(null, {
    status: 303,
    headers: { location: "/sala", "set-cookie": "__Host-toro_sessao=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax" },
  });
}

export default {
  async fetch(request, env, ctx) {
    const { pathname } = new URL(request.url);
    try {
      if (request.method === "POST" && pathname === "/telegram/webhook") return await receberWebhook(request, env, ctx);
      if (request.method === "GET" && pathname === "/getUpdates") return await entregarFila(request, env);
      if (request.method === "POST" && pathname === "/vigia") return await receberRelato(request, env);
      if (request.method === "POST" && pathname === "/encostas") return await receberEncostas(request, env, derivarSegredo, iguais, json);
      if (request.method === "POST" && pathname === "/painel") return await receberPainel(request, env, derivarSegredo, iguais, json);
      if (request.method === "GET" && pathname === "/painel") return paginaPainel();
      if (request.method === "GET" && pathname === "/painel/app.js") return scriptPainel();
      if (request.method === "POST" && pathname === "/painel/dados") return await entregarDados(request, env, json);
      // painel no navegador: link de uso único mandado pelo bot (/painel_web) -> cookie de sessão
      if (request.method === "GET" && pathname === "/web/entrar") return await entrarWeb(request, env);
      if (request.method === "GET" && pathname === "/web") {
        return (await sessaoValida(request, env)) ? paginaPainel("web") : avisoHtml(PEDIR_LINK);
      }
      if (request.method === "GET" && pathname === "/web/sair") return sairWeb(request);
      if (request.method === "GET" && pathname === "/painel/dados") {
        if (!(await sessaoValida(request, env))) return json({ ok: false, description: PEDIR_LINK }, 401);
        return new Response(JSON.stringify(await dadosCompletos(env)), { headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
      }
      // sala de situação pública: só dados abertos (mapa, radar, pluviômetros, rio)
      if (request.method === "GET" && pathname === "/sala") return paginaPainel("publico");
      if (request.method === "GET" && pathname === "/sala/dados") return json(await dadosPublicos(env));
      if (request.method === "GET" && pathname === "/") return new Response("Toró Alerta: webhook no ar 🌧️");
      return json({ ok: false }, 404);
    } catch (e) {
      console.error("erro no webhook", String(e));
      return json({ ok: false }, 500);
    }
  },

  async scheduled(event, env, ctx) {
    ctx.waitUntil(
      vigiar(env, event.scheduledTime || Date.now(), () => acordarBot(env)).catch((e) => {
        console.error("erro no vigia", String(e));
      }),
    );
  },
};
