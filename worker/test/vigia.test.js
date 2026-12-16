import { test } from "node:test";
import assert from "node:assert/strict";
import worker, { derivarSegredo } from "../src/index.js";
import { ROTULO_VIGIA, chuvaRecente, decidirCadencia, validarRelato, vigiar } from "../src/vigia.js";
import { D1Falso } from "./d1-falso.js";

const TOKEN = "123456789:AAH-token-de-teste-123";
// Mesmo vetor de tests/unit/test_webhook.py
const SEGREDO_VIGIA = "e456a6786eaf17ab984785ea83f92ae1bbbc2193c3f758a13cfb03fd2cfa80c3";
const AGORA = Date.parse("2026-12-06T15:20:00Z");
const MIN = 60_000;

function relato(extra = {}) {
  return { sinal: "seco", nivel: 0, estacoes: [1, 2], em: new Date(AGORA - 10 * MIN).toISOString(), ...extra };
}

function serie(valores, data = "06/12/2026", horas = ["12h", "13h", "14h", "15h"]) {
  return { horarios: horas, datas: [data], acumulados: [valores] };
}

// ---------------- funções puras ----------------

test("segredo do vigia derivado igual ao Python", async () => {
  assert.equal(await derivarSegredo(TOKEN, ROTULO_VIGIA), SEGREDO_VIGIA);
});

test("validação do relato", () => {
  assert.deepEqual(validarRelato({ sinal: "chuva", nivel: 1, estacoes: [3, 4], extra: 1 }), { sinal: "chuva", nivel: 1, estacoes: [3, 4] });
  for (const ruim of [null, [], { sinal: "x", nivel: 0, estacoes: [] }, { sinal: "seco", nivel: 4, estacoes: [] }, { sinal: "seco", nivel: 0, estacoes: ["1"] }, { sinal: "seco", nivel: 0 }]) {
    assert.equal(validarRelato(ruim), null);
  }
  assert.equal(validarRelato({ sinal: "seco", nivel: 0, estacoes: Array.from({ length: 60 }, (_, i) => i + 1) }).estacoes.length, 40);
});

test("chuva recente pega a maior hora das últimas ~3h, em UTC", () => {
  assert.equal(chuvaRecente(serie([9, 0.4, 1.2, 3.1]), AGORA), 3.1);
  assert.equal(chuvaRecente(serie([20, 0, 0, 0]), AGORA), 0); // 12h UTC já saiu da janela
  assert.equal(chuvaRecente(serie([null, null, null, null]), AGORA), null);
  assert.equal(chuvaRecente(serie([5, 5, 5, 5], "01/12/2026"), AGORA), null); // velho
  assert.equal(chuvaRecente({ lixo: true }, AGORA), null);
  // virada do dia: 23h de ontem + 0h de hoje
  const virada = { horarios: ["23h", "0h"], datas: ["05/12/2026", "06/12/2026"], acumulados: [[7, null], [null, 2]] };
  assert.equal(chuvaRecente(virada, Date.parse("2026-12-06T00:30:00Z")), 7);
});

test("cadência conforme a situação", () => {
  const base = { relato: relato(), chuvaMm: 0, consultadas: 2, agora: AGORA, disparosNoMes: 0 };
  assert.equal(decidirCadencia(base).minutos, 180);
  assert.equal(decidirCadencia({ ...base, chuvaMm: 0.2 }).minutos, 15);
  assert.equal(decidirCadencia({ ...base, chuvaMm: 6 }).minutos, 5);
  assert.equal(decidirCadencia({ ...base, relato: relato({ nivel: 1 }) }).minutos, 15);
  assert.equal(decidirCadencia({ ...base, relato: relato({ nivel: 2 }) }).minutos, 5);
  assert.equal(decidirCadencia({ ...base, relato: relato({ sinal: "forte" }) }).minutos, 5);
  assert.equal(decidirCadencia({ ...base, relato: relato({ sinal: "chuva" }) }).minutos, 15);
  // sem informação: nenhum pluviômetro respondeu, ou relato velho/ausente
  assert.equal(decidirCadencia({ ...base, chuvaMm: null }).minutos, 30);
  assert.equal(decidirCadencia({ ...base, relato: null, consultadas: 0, chuvaMm: null }).minutos, 30);
  assert.equal(decidirCadencia({ ...base, relato: relato({ nivel: 3, em: "2026-12-05T00:00:00Z" }) }).minutos, 30);
});

test("orçamento apertado limita o ritmo", () => {
  const forte = { relato: relato({ nivel: 3 }), chuvaMm: 30, consultadas: 2, agora: AGORA };
  assert.equal(decidirCadencia({ ...forte, disparosNoMes: 1499 }).minutos, 5);
  assert.equal(decidirCadencia({ ...forte, disparosNoMes: 1500 }).minutos, 15);
  assert.equal(decidirCadencia({ ...forte, disparosNoMes: 1800 }).minutos, 30);
  assert.equal(decidirCadencia({ ...forte, chuvaMm: 0, relato: relato(), disparosNoMes: 1900 }).minutos, 180);
});

test("sem pluviômetro para consultar não é tempo seco", () => {
  const seco = { relato: relato(), chuvaMm: null, consultadas: 0, agora: AGORA, disparosNoMes: 0 };
  assert.equal(decidirCadencia(seco).minutos, 30);
});

test("repositório público: sem freio de orçamento", () => {
  const forte = { relato: relato({ nivel: 3 }), chuvaMm: 30, consultadas: 2, agora: AGORA, orcamento: [] };
  assert.equal(decidirCadencia({ ...forte, disparosNoMes: 5000 }).minutos, 5);
});

// ---------------- rodada do cron ----------------

function ambiente(estado = {}) {
  const db = new D1Falso();
  for (const [k, v] of Object.entries(estado)) db.vigia.set(k, JSON.stringify(v));
  return { DB: db, TELEGRAM_TOKEN: TOKEN };
}

function cemaden(porEstacao) {
  const urls = [];
  const fetcher = async (url) => {
    urls.push(url);
    const id = Number(url.split("/").at(-2));
    const v = porEstacao[id];
    if (v instanceof Error) throw v;
    return new Response(JSON.stringify(serie([0, 0, 0, v])), { status: 200 });
  };
  return { fetcher, urls };
}

test("tempo seco: não dispara antes de 3h, dispara depois", async () => {
  const { fetcher, urls } = cemaden({ 1: 0, 2: 0 });
  const env = ambiente({ relato: relato(), ultimo_disparo: new Date(AGORA - 60 * MIN).toISOString() });
  let disparos = 0;
  const r = await vigiar(env, AGORA, async () => (disparos++, true), fetcher);
  assert.equal(r.minutos, 180);
  assert.equal(disparos, 0);
  assert.deepEqual(urls, [
    "https://mapservices.cemaden.gov.br/MapaInterativoWS/resources/horario/1/3",
    "https://mapservices.cemaden.gov.br/MapaInterativoWS/resources/horario/2/3",
  ]);

  env.DB.vigia.set("ultimo_disparo", JSON.stringify(new Date(AGORA - 179 * MIN).toISOString()));
  await vigiar(env, AGORA, async () => (disparos++, true), fetcher);
  assert.equal(disparos, 1);
  assert.equal(JSON.parse(env.DB.vigia.get("ultimo_disparo")), new Date(AGORA).toISOString());
  assert.deepEqual(JSON.parse(env.DB.vigia.get("contagem")), { mes: "2026-12", n: 1 });
});

test("chuva forte num pluviômetro: dispara a cada 5 min", async () => {
  const { fetcher } = cemaden({ 1: 0, 2: 8.4 });
  const env = ambiente({ relato: relato(), ultimo_disparo: new Date(AGORA - 5 * MIN).toISOString(), contagem: { mes: "2026-12", n: 40 } });
  let disparos = 0;
  const r = await vigiar(env, AGORA, async () => (disparos++, true), fetcher);
  assert.equal(r.minutos, 5);
  assert.equal(r.chuvaMm, 8.4);
  assert.equal(disparos, 1);
  assert.deepEqual(JSON.parse(env.DB.vigia.get("contagem")), { mes: "2026-12", n: 41 });
});

test("Cemaden fora do ar: cai para 30 min; disparo que falha não é anotado", async () => {
  const { fetcher } = cemaden({ 1: new Error("rede"), 2: new Error("rede") });
  const env = ambiente({ relato: relato(), ultimo_disparo: new Date(AGORA - 31 * MIN).toISOString() });
  const r = await vigiar(env, AGORA, async () => false, fetcher);
  assert.equal(r.minutos, 30);
  assert.equal(r.disparou, false);
  assert.equal(env.DB.vigia.has("contagem"), false);
});

test("primeira vez (sem relato nem disparo anterior): dispara já", async () => {
  const env = ambiente();
  let disparos = 0;
  const r = await vigiar(env, AGORA, async () => (disparos++, true), async () => assert.fail("sem estações, não consulta"));
  assert.equal(disparos, 1);
  assert.equal(r.minutos, 30);
});

test("virada do mês zera a contagem", async () => {
  const env = ambiente({ contagem: { mes: "2026-11", n: 1999 } });
  const r = await vigiar(env, AGORA, async () => true, async () => assert.fail());
  assert.equal(r.disparosNoMes, 0);
  assert.deepEqual(JSON.parse(env.DB.vigia.get("contagem")), { mes: "2026-12", n: 1 });
});

// ---------------- POST /vigia ----------------

function postVigia(corpo, auth = `Bearer ${SEGREDO_VIGIA}`) {
  return new Request("https://w.dev/vigia", {
    method: "POST",
    headers: auth ? { Authorization: auth } : {},
    body: typeof corpo === "string" ? corpo : JSON.stringify(corpo),
  });
}

test("relato do Python é guardado com a hora do worker", async () => {
  const env = ambiente();
  const r = await worker.fetch(postVigia({ sinal: "chuva", nivel: 1, estacoes: [10, 11] }), env, {});
  assert.equal(r.status, 200);
  const guardado = JSON.parse(env.DB.vigia.get("relato"));
  assert.equal(guardado.sinal, "chuva");
  assert.deepEqual(guardado.estacoes, [10, 11]);
  assert.ok(Date.now() - Date.parse(guardado.em) < 60_000);
});

test("relato sem token certo ou inválido é recusado", async () => {
  const env = ambiente();
  assert.equal((await worker.fetch(postVigia({ sinal: "seco", nivel: 0, estacoes: [] }, "Bearer errado"), env, {})).status, 401);
  assert.equal((await worker.fetch(postVigia({ sinal: "seco", nivel: 0, estacoes: [] }, null), env, {})).status, 401);
  assert.equal((await worker.fetch(postVigia("{lixo"), env, {})).status, 400);
  assert.equal((await worker.fetch(postVigia({ sinal: "tempestade", nivel: 0, estacoes: [] }), env, {})).status, 400);
  assert.equal(env.DB.vigia.has("relato"), false);
});

test("cron chama o vigia e acorda o GitHub", async () => {
  const env = { ...ambiente(), GH_DISPATCH_TOKEN: "ghp_teste", GH_REPO: "dono/repo", GH_WORKFLOW: "monitor.yml" };
  const original = globalThis.fetch;
  const urls = [];
  globalThis.fetch = async (url) => (urls.push(String(url)), new Response(null, { status: 204 }));
  try {
    const pendentes = [];
    await worker.scheduled({ scheduledTime: AGORA }, env, { waitUntil: (p) => pendentes.push(p) });
    await Promise.all(pendentes);
  } finally {
    globalThis.fetch = original;
  }
  assert.deepEqual(urls, ["https://api.github.com/repos/dono/repo/actions/workflows/monitor.yml/dispatches"]);
  assert.equal(JSON.parse(env.DB.vigia.get("contagem")).n, 1);
});
