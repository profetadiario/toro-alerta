/**
 * toro-painel: o painel do admin no navegador, atrás do Cloudflare Access.
 *
 * É um worker separado do bot (mesmo banco D1, mesmas camadas do mapa) porque
 * o Access protege o endereço workers.dev INTEIRO: no worker do bot isso
 * bloquearia o webhook do Telegram.
 *
 * Fecha por padrão: sem o Access ligado (ctx.access ausente), não entrega nada.
 * Para ligar: Cloudflare → Workers & Pages → toro-painel → Settings →
 * Domains & Routes → workers.dev → Enable Cloudflare Access. Quem pode entrar
 * se escolhe em "Manage Cloudflare Access" (e-mails; login por código).
 */

import { dadosCompletos } from "./painel.js";
import { paginaPainel, scriptPainel } from "./pagina.js";

function json(corpo, status = 200) {
  return new Response(JSON.stringify(corpo), { status, headers: { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" } });
}

const SEM_ACCESS =
  "Painel bloqueado: o Cloudflare Access ainda não está ligado neste endereço.\n\n" +
  "Cloudflare → Workers & Pages → toro-painel → Settings → Domains & Routes → workers.dev → Enable Cloudflare Access.";

export default {
  async fetch(request, env, ctx) {
    if (!ctx || !ctx.access) return new Response(SEM_ACCESS, { status: 403, headers: { "content-type": "text/plain; charset=utf-8" } });
    const { pathname } = new URL(request.url);
    try {
      if (request.method !== "GET") return json({ ok: false }, 405);
      if (pathname === "/") return Response.redirect(new URL("/painel", request.url).toString(), 302);
      if (pathname === "/painel") return paginaPainel("web");
      if (pathname === "/painel/app.js") return scriptPainel();
      if (pathname === "/painel/dados") return json(await dadosCompletos(env));
      return json({ ok: false }, 404);
    } catch (e) {
      console.error("erro no painel web", String(e));
      return json({ ok: false }, 500);
    }
  },
};
