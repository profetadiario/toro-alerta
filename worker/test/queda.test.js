import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import worker, { derivarSegredo } from "../src/index.js";
import { ROTULO_ENCOSTAS, VALIDADE_ENCOSTAS_H, pedeQueda, textoQuedaConfirmada, textoQuedaRelatada, validarEncostas } from "../src/queda.js";
import { D1Falso } from "./d1-falso.js";

const TOKEN = "123456789:AAH-token-de-teste-123";
const SEGREDO_WEBHOOK = "4d5d5491d17640bd908303dfb7e70e706182861a19dc95338eb82119162e7989";
// mesmos textos do Python (gerados por toro.apresentacao.mensagens)
const TEXTOS = JSON.parse(readFileSync(new URL("../../tests/fixtures/queda_textos.json", import.meta.url), "utf8"));

let env, ctx, chamadas;
const fetchOriginal = globalThis.fetch;
process.on("exit", () => (globalThis.fetch = fetchOriginal));

beforeEach(() => {
  env = { DB: new D1Falso(), TELEGRAM_TOKEN: TOKEN, GH_DISPATCH_TOKEN: "ghp", GH_REPO: "d/r", GH_WORKFLOW: "monitor.yml" };
  ctx = { waitUntil: () => {} };
  chamadas = [];
  globalThis.fetch = async (url, init) => {
    chamadas.push({ url: String(url), corpo: init && init.body ? JSON.parse(init.body) : null });
    return new Response(null, { status: String(url).includes("api.github.com") ? 204 : 200 });
  };
});

const ENCOSTAS = (gerado = new Date().toISOString()) => ({
  gerado_em: gerado,
  destinos: [
    { chat_id: 42, rotulo: "Casa", encostas: ["blocos1"] },
    { chat_id: 7, rotulo: "Apê <3>", encostas: ["blocos1"] },
    { chat_id: 8, rotulo: "Sítio", encostas: ["outra"] },
  ],
});

async function postarEncostas(corpo, token = null) {
  const segredo = token ?? (await derivarSegredo(TOKEN, ROTULO_ENCOSTAS));
  return worker.fetch(
    new Request("https://w.dev/encostas", { method: "POST", headers: { Authorization: `Bearer ${segredo}` }, body: JSON.stringify(corpo) }),
    env,
    ctx,
  );
}

function queda(chat = 42, texto = "/queda") {
  const u = { update_id: 900, message: { message_id: 1, date: 1, chat: { id: chat, type: "private" }, from: { id: chat, is_bot: false }, text: texto } };
  return worker.fetch(
    new Request("https://w.dev/telegram/webhook", {
      method: "POST",
      headers: { "X-Telegram-Bot-Api-Secret-Token": SEGREDO_WEBHOOK },
      body: JSON.stringify(u),
    }),
    env,
    ctx,
  );
}

const enviadas = () => chamadas.filter((c) => c.url.endsWith("/sendMessage")).map((c) => c.corpo);

test("textos iguais aos do Python", () => {
  assert.equal(textoQuedaRelatada(TEXTOS.rotulo), TEXTOS.relatada);
  assert.equal(textoQuedaConfirmada("Casa", 0), TEXTOS.confirmada_0);
  assert.equal(textoQuedaConfirmada("Casa", 1), TEXTOS.confirmada_1);
  assert.equal(textoQuedaConfirmada("Casa", 3), TEXTOS.confirmada_3);
});

test("reconhece /queda e /pedra", () => {
  const u = (t) => ({ message: { text: t } });
  assert.ok(pedeQueda(u("/queda")) && pedeQueda(u("/pedra@AlertaToro_bot")) && pedeQueda(u(" /QUEDA agora")));
  assert.ok(!pedeQueda(u("/quedas")) && !pedeQueda(u("queda")));
});

test("POST /encostas exige o segredo e valida", async () => {
  assert.equal((await postarEncostas(ENCOSTAS(), "errado")).status, 401);
  assert.equal((await postarEncostas({ gerado_em: "x", destinos: [] })).status, 400);
  assert.equal((await postarEncostas(ENCOSTAS())).status, 200);
  assert.equal(validarEncostas({ gerado_em: new Date().toISOString(), destinos: [{ chat_id: 1, rotulo: "x".repeat(31), encostas: [] }] }), null);
});

test("/queda avisa na hora os vizinhos da mesma encosta, como PERIGO, e não vai para a fila", async () => {
  await postarEncostas(ENCOSTAS());
  chamadas = [];
  const r = await queda(42);
  assert.equal(r.status, 200);
  const msgs = enviadas();
  assert.deepEqual(msgs.map((m) => m.chat_id), [7, 42]); // vizinho + confirmação; outra encosta fica de fora
  assert.ok(msgs[0].text.startsWith("🔴 <b>PERIGO — Apê &lt;3&gt;: QUEDA DE PEDRA RELATADA</b>"));
  assert.ok(!msgs[0].text.includes("Casa")); // não expõe quem relatou
  assert.ok(msgs[1].text.includes("avisei 1 pessoa"));
  assert.equal(env.DB.linhas.size, 0); // não entrou na fila do Python
  assert.ok(!chamadas.some((c) => c.url.includes("api.github.com"))); // nem acordou o Actions
  const quedas = JSON.parse(env.DB.vigia.get("quedas"));
  assert.deepEqual([quedas[0].encostas, quedas[0].avisados], [["blocos1"], 1]);
});

test("sem lista, com lista velha ou fora de encosta: segue para o Python", async () => {
  await queda(42);
  assert.equal(env.DB.linhas.size, 1);
  env.DB = new D1Falso();
  await postarEncostas(ENCOSTAS(new Date(Date.now() - (VALIDADE_ENCOSTAS_H + 1) * 3600e3).toISOString()));
  await queda(42);
  assert.equal(env.DB.linhas.size, 1);
  env.DB = new D1Falso();
  await postarEncostas(ENCOSTAS());
  await queda(99);
  assert.equal(env.DB.linhas.size, 1);
  assert.equal(enviadas().length, 0);
});
