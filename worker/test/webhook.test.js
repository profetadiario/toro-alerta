import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";
import worker, { acordarBot, chatPrivado, derivarSegredo, iguais, validarUpdate } from "../src/index.js";

// Mesmos vetores do teste Python (tests/unit/test_webhook.py): os dois lados
// precisam derivar exatamente os mesmos segredos.
const TOKEN = "123456789:AAH-token-de-teste-123";
const SEGREDO_WEBHOOK = "4d5d5491d17640bd908303dfb7e70e706182861a19dc95338eb82119162e7989";
const SEGREDO_FILA = "638474bd1deff46795a20260e6d357a2a91b23c398f99eac37349916325e8df0";

/** D1 em memória: entende só as três consultas que o worker usa. */
class D1Falso {
  constructor() {
    this.linhas = new Map();
  }
  prepare(sql) {
    const db = this;
    let args = [];
    const stmt = {
      bind: (...a) => ((args = a), stmt),
      async run() {
        if (sql.startsWith("INSERT OR IGNORE")) {
          if (!db.linhas.has(args[0])) db.linhas.set(args[0], { payload: args[1] });
        } else if (sql.startsWith("DELETE")) {
          for (const id of [...db.linhas.keys()]) if (id < args[0]) db.linhas.delete(id);
        } else throw new Error("SQL inesperado: " + sql);
        return {};
      },
      async all() {
        const ids = [...db.linhas.keys()].sort((a, b) => a - b).slice(0, args[0]);
        return { results: ids.map((id) => db.linhas.get(id)) };
      },
    };
    return stmt;
  }
}

let env, ctx, chamadas, pendentes;
const fetchOriginal = globalThis.fetch;

beforeEach(() => {
  env = { DB: new D1Falso(), TELEGRAM_TOKEN: TOKEN, GH_DISPATCH_TOKEN: "ghp_teste", GH_REPO: "dono/repo", GH_WORKFLOW: "monitor.yml" };
  pendentes = [];
  ctx = { waitUntil: (p) => pendentes.push(p) };
  chamadas = [];
  globalThis.fetch = async (url, init) => {
    chamadas.push({ url: String(url), init });
    return new Response(null, { status: String(url).includes("api.github.com") ? 204 : 200 });
  };
});

process.on("exit", () => (globalThis.fetch = fetchOriginal));

function update(id, extra = {}) {
  return {
    update_id: id,
    message: { message_id: id, date: 1, chat: { id: 42, type: "private" }, from: { id: 42, is_bot: false }, text: "/novo", ...extra },
  };
}

function webhook(corpo, segredo = SEGREDO_WEBHOOK) {
  const headers = { "content-type": "application/json" };
  if (segredo !== null) headers["X-Telegram-Bot-Api-Secret-Token"] = segredo;
  return new Request("https://w.dev/telegram/webhook", { method: "POST", headers, body: typeof corpo === "string" ? corpo : JSON.stringify(corpo) });
}

function fila(offset, auth = `Bearer ${SEGREDO_FILA}`) {
  const q = offset === undefined ? "" : `?offset=${offset}`;
  return new Request(`https://w.dev/getUpdates${q}`, { headers: auth ? { Authorization: auth } : {} });
}

async function chamar(req) {
  const r = await worker.fetch(req, env, ctx);
  await Promise.all(pendentes);
  return r;
}

// ---------------- funções puras ----------------

test("segredos derivados batem com o Python", async () => {
  assert.equal(await derivarSegredo(TOKEN, "toro-alerta/webhook"), SEGREDO_WEBHOOK);
  assert.equal(await derivarSegredo(TOKEN, "toro-alerta/fila"), SEGREDO_FILA);
});

test("comparação de segredos", () => {
  assert.ok(iguais("abc", "abc"));
  assert.ok(!iguais("abc", "abd"));
  assert.ok(!iguais("abc", "abcd"));
  assert.ok(!iguais(undefined, "abc"));
});

test("validação do update", () => {
  assert.ok(validarUpdate(update(1)));
  for (const ruim of [null, [], "x", {}, { update_id: -1 }, { update_id: 1.5 }, { update_id: "1" }]) {
    assert.equal(validarUpdate(ruim), null, JSON.stringify(ruim));
  }
});

test("só mostra 'digitando' em chat privado de humano", () => {
  assert.equal(chatPrivado(update(1)), 42);
  assert.equal(chatPrivado(update(1, { chat: { id: 7, type: "group" } })), null);
  assert.equal(chatPrivado(update(1, { from: { id: 9, is_bot: true } })), null);
  assert.equal(chatPrivado({ update_id: 1 }), null);
});

// ---------------- webhook ----------------

test("mensagem entra na fila, mostra 'digitando' e acorda o bot", async () => {
  const r = await chamar(webhook(update(10)));
  assert.equal(r.status, 200);
  assert.equal(env.DB.linhas.size, 1);
  const acao = chamadas.find((c) => c.url.endsWith("/sendChatAction"));
  assert.deepEqual(JSON.parse(acao.init.body), { chat_id: 42, action: "typing" });
  const gh = chamadas.find((c) => c.url.includes("api.github.com"));
  assert.equal(gh.url, "https://api.github.com/repos/dono/repo/actions/workflows/monitor.yml/dispatches");
  assert.equal(gh.init.headers.authorization, "Bearer ghp_teste");
  assert.deepEqual(JSON.parse(gh.init.body), { ref: "main" });
});

test("webhook sem o segredo certo é recusado e nada é gravado", async () => {
  for (const segredo of [null, "errado", SEGREDO_FILA]) {
    const r = await chamar(webhook(update(1), segredo));
    assert.equal(r.status, 401);
  }
  assert.equal(env.DB.linhas.size, 0);
  assert.equal(chamadas.length, 0);
});

test("update repetido (Telegram reenviando) não duplica", async () => {
  await chamar(webhook(update(10)));
  await chamar(webhook(update(10)));
  assert.equal(env.DB.linhas.size, 1);
});

test("lixo recebe 200 (para o Telegram não reenviar) e é ignorado", async () => {
  for (const corpo of ["não é json", JSON.stringify({ sem: "id" }), "x".repeat(70 * 1024)]) {
    const r = await chamar(webhook(corpo));
    assert.equal(r.status, 200);
  }
  assert.equal(env.DB.linhas.size, 0);
});

test("mensagem de grupo entra na fila mas sem 'digitando'", async () => {
  await chamar(webhook(update(3, { chat: { id: -5, type: "group" } })));
  assert.equal(env.DB.linhas.size, 1);
  assert.ok(!chamadas.some((c) => c.url.endsWith("/sendChatAction")));
});

// ---------------- fila (lida pelo Python) ----------------

test("fila devolve no formato da Bot API, em ordem", async () => {
  for (const id of [12, 10, 11]) await chamar(webhook(update(id)));
  const corpo = await (await chamar(fila())).json();
  assert.equal(corpo.ok, true);
  assert.deepEqual(corpo.result.map((u) => u.update_id), [10, 11, 12]);
});

test("offset confirma e apaga o que já foi tratado", async () => {
  for (const id of [10, 11, 12]) await chamar(webhook(update(id)));
  const corpo = await (await chamar(fila(12))).json();
  assert.deepEqual(corpo.result.map((u) => u.update_id), [12]);
  assert.deepEqual([...env.DB.linhas.keys()], [12]);
});

test("fila exige o token derivado", async () => {
  for (const auth of [null, "Bearer errado", `Bearer ${SEGREDO_WEBHOOK}`]) {
    assert.equal((await chamar(fila(undefined, auth))).status, 401);
  }
});

test("offset inválido é recusado sem apagar nada", async () => {
  await chamar(webhook(update(10)));
  assert.equal((await chamar(fila("abc"))).status, 400);
  assert.equal(env.DB.linhas.size, 1);
});

// ---------------- outros ----------------

test("rota desconhecida dá 404 e raiz responde", async () => {
  assert.equal((await chamar(new Request("https://w.dev/nada"))).status, 404);
  assert.equal((await chamar(new Request("https://w.dev/"))).status, 200);
});

test("erro interno vira 500 sem vazar detalhes", async () => {
  env.DB = { prepare: () => { throw new Error("banco caiu"); } };
  const r = await chamar(webhook(update(1)));
  assert.equal(r.status, 500);
  assert.deepEqual(await r.json(), { ok: false });
});

test("falha ao acordar o bot não derruba o webhook", async () => {
  assert.equal(await acordarBot(env, async () => new Response(null, { status: 403 })), false);
  assert.equal(await acordarBot(env, async () => { throw new Error("rede"); }), false);
  assert.equal(await acordarBot(env, async () => new Response(null, { status: 204 })), true);
});
