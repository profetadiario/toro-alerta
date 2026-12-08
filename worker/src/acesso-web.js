/**
 * Painel no navegador sem Cloudflare Access: link de entrada pelo bot.
 *
 *   /painel_web no chat   o admin recebe um link de uso único, válido por
 *                         15 min (sem prévia do Telegram, que gastaria o link)
 *   GET /web/entrar?t=…   confere o link, grava um cookie de sessão assinado
 *                         (7 dias, HttpOnly, Secure) e manda para /web
 *   GET /web              o painel completo, se a sessão vale
 *   GET /web/sair         apaga o cookie
 *
 * Tudo é assinado com HMAC de uma chave derivada do TELEGRAM_TOKEN; trocar o
 * token do bot derruba todas as sessões. A sessão também cai se o id deixar de
 * estar em TELEGRAM_ADMIN_ID.
 */

import { ehAdmin } from "./painel.js";
import { garantirTabela, gravarEstado, lerEstado } from "./vigia.js";

export const ROTULO_LINK = "toro-alerta/web-link";
export const ROTULO_SESSAO = "toro-alerta/web-sessao";
export const VALIDADE_LINK_S = 15 * 60;
export const VALIDADE_SESSAO_S = 7 * 24 * 3600;
export const COOKIE = "__Host-toro_sessao";

const hex = (bytes) => [...new Uint8Array(bytes)].map((b) => b.toString(16).padStart(2, "0")).join("");

async function assinar(token, rotulo, texto) {
  const enc = new TextEncoder();
  const base = await crypto.subtle.importKey("raw", enc.encode(token), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  const chave = await crypto.subtle.sign("HMAC", base, enc.encode(rotulo));
  const k = await crypto.subtle.importKey("raw", chave, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return hex(await crypto.subtle.sign("HMAC", k, enc.encode(texto)));
}

function iguais(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

/** "a.b.c.assinatura" -> [a, b, c] se a assinatura conferir; senão null. */
async function abrir(token, rotulo, valor, partes) {
  if (typeof valor !== "string" || valor.length > 300) return null;
  const pedacos = valor.split(".");
  if (pedacos.length !== partes + 1) return null;
  const assinatura = pedacos.pop();
  return iguais(assinatura, await assinar(token, rotulo, pedacos.join("."))) ? pedacos : null;
}

// ---------------- link de entrada ----------------

export async function criarLink(env, origem, idUsuario, agoraMs = Date.now()) {
  const nonce = hex(crypto.getRandomValues(new Uint8Array(16)));
  const exp = Math.floor(agoraMs / 1000) + VALIDADE_LINK_S;
  const corpo = `${nonce}.${idUsuario}.${exp}`;
  await garantirTabela(env.DB);
  await gravarEstado(env.DB, `link:${nonce}`, { usado: false, exp });
  return `${origem}/web/entrar?t=${corpo}.${await assinar(env.TELEGRAM_TOKEN, ROTULO_LINK, corpo)}`;
}

/** Confere e GASTA o link. Devolve o id do admin ou null. */
export async function usarLink(env, t, agoraMs = Date.now()) {
  const p = await abrir(env.TELEGRAM_TOKEN, ROTULO_LINK, t, 3);
  if (!p) return null;
  const [nonce, id, exp] = p;
  if (!/^[0-9a-f]{32}$/.test(nonce) || Number(exp) < agoraMs / 1000 || !ehAdmin(env, id)) return null;
  await garantirTabela(env.DB);
  const estado = await lerEstado(env.DB, `link:${nonce}`);
  if (!estado || estado.usado) return null;
  await gravarEstado(env.DB, `link:${nonce}`, { usado: true, exp: Number(exp) });
  return id;
}

// ---------------- sessão ----------------

export async function cookieSessao(env, id, agoraMs = Date.now()) {
  const exp = Math.floor(agoraMs / 1000) + VALIDADE_SESSAO_S;
  const corpo = `${id}.${exp}`;
  const valor = `${corpo}.${await assinar(env.TELEGRAM_TOKEN, ROTULO_SESSAO, corpo)}`;
  return `${COOKIE}=${valor}; Path=/; Max-Age=${VALIDADE_SESSAO_S}; HttpOnly; Secure; SameSite=Lax`;
}

export function lerCookie(request, nome = COOKIE) {
  const bruto = request.headers.get("cookie") || "";
  for (const parte of bruto.split(/;\s*/)) {
    const i = parte.indexOf("=");
    if (i > 0 && parte.slice(0, i) === nome) return parte.slice(i + 1);
  }
  return null;
}

/** id do admin da sessão, ou null. */
export async function sessaoValida(request, env, agoraMs = Date.now()) {
  const p = await abrir(env.TELEGRAM_TOKEN, ROTULO_SESSAO, lerCookie(request), 2);
  if (!p) return null;
  const [id, exp] = p;
  return Number(exp) >= agoraMs / 1000 && ehAdmin(env, id) ? id : null;
}

// ---------------- páginas de aviso ----------------

export function avisoHtml(texto, status = 401) {
  const corpo = String(texto).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const html = `<!doctype html><html lang="pt-BR"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Painel do Toró</title><body style="font:16px/1.5 system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 1rem"><h1 style="font-size:20px">🌧️ Painel do Toró</h1><p>${corpo}</p></body></html>`;
  return new Response(html, {
    status,
    headers: { "content-type": "text/html; charset=utf-8", "cache-control": "no-store", "x-robots-tag": "noindex", "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'" },
  });
}

export const PEDIR_LINK = "Sua sessão acabou ou o link já foi usado. Mande /painel_web ao bot no Telegram para receber um link novo.";
