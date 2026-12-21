import { test } from "node:test";
import assert from "node:assert/strict";
import worker, { derivarSegredo } from "../src/index.js";
import { ROTULO_VIGIA, chuvaRecente, decidirCadencia, julgarSaude, marcarPendente, textoAvisoSaude, validarRelato, vigiar } from "../src/vigia.js";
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

// ---------------- saúde do monitor ----------------

const iso = (t) => new Date(t).toISOString();

test("saúde: relato depois do disparo pendente zera as falhas", () => {
  const r = julgarSaude({ saude: { falhas: 1, pendente: iso(AGORA - 10 * MIN), avisado: false }, relatoEm: iso(AGORA - 9 * MIN), agora: AGORA });
  assert.equal(r.saude.falhas, 0);
  assert.equal(r.saude.pendente, null);
  assert.equal(r.aviso, null);
});

test("saúde: espera 20 min pelo relato e conta cada espera uma vez só", () => {
  const base = { saude: { falhas: 0, pendente: iso(AGORA - 10 * MIN), avisado: false }, relatoEm: iso(AGORA - 60 * MIN) };
  assert.equal(julgarSaude({ ...base, agora: AGORA }).saude.falhas, 0); // ainda dentro dos 20 min
  const perdida = julgarSaude({ ...base, agora: AGORA + 15 * MIN });
  assert.equal(perdida.saude.falhas, 1);
  assert.equal(perdida.saude.pendente, null);
  assert.equal(perdida.aviso, null); // uma só é soluço
  const deNovo = julgarSaude({ ...base, saude: perdida.saude, agora: AGORA + 20 * MIN });
  assert.equal(deNovo.saude.falhas, 1);
  assert.equal(deNovo.mudou, false);
});

test("saúde: duas esperas perdidas avisam o admin uma vez, e a volta também", () => {
  const parou = julgarSaude({ saude: { falhas: 1, pendente: iso(AGORA - 30 * MIN), avisado: false }, relatoEm: iso(AGORA - 70 * MIN), agora: AGORA });
  assert.equal(parou.aviso, "parou");
  assert.equal(parou.saude.falhas, 2);
  const segue = julgarSaude({ saude: marcarPendente(parou.saude, AGORA), relatoEm: iso(AGORA - 70 * MIN), agora: AGORA + 25 * MIN });
  assert.equal(segue.aviso, null);
  assert.equal(segue.saude.falhas, 3);
  const voltou = julgarSaude({ saude: marcarPendente(segue.saude, AGORA + 30 * MIN), relatoEm: iso(AGORA + 31 * MIN), agora: AGORA + 35 * MIN });
  assert.equal(voltou.aviso, "voltou");
  assert.equal(voltou.saude.avisado, false);
});

test("saúde: GitHub recusando o disparo também conta", () => {
  const r = julgarSaude({ saude: { falhas: 1, pendente: null, avisado: false }, relatoEm: iso(AGORA - 90 * MIN), agora: AGORA, disparoRecusado: true });
  assert.equal(r.saude.falhas, 2);
  assert.equal(r.aviso, "parou");
});

test("saúde: marcarPendente não move uma espera já aberta", () => {
  const s = marcarPendente({ falhas: 0, pendente: iso(AGORA - 10 * MIN), avisado: false }, AGORA);
  assert.equal(s.pendente, iso(AGORA - 10 * MIN));
  assert.equal(marcarPendente(null, AGORA).pendente, iso(AGORA));
});

test("texto do aviso ao admin", () => {
  const t = textoAvisoSaude("parou", { falhas: 2, relatoEm: "2026-12-06T15:20:00Z", repo: "dono/repo" });
  assert.match(t, /parou de rodar/);
  assert.match(t, /06\/12.*12:20/); // horário de Brasília
  assert.match(t, /github\.com\/dono\/repo\/actions/);
  assert.match(textoAvisoSaude("voltou", {}), /voltou a rodar/);
});

test("vigia: GitHub parado avisa o admin e encurta o ritmo no seco", async () => {
  const { fetcher } = cemaden({ 1: 0, 2: 0 });
  // disparou há 40 min e o Python não respondeu; já havia uma rodada perdida antes
  const env = ambiente({
    relato: relato({ em: iso(AGORA - 120 * MIN) }),
    ultimo_disparo: iso(AGORA - 40 * MIN),
    saude_monitor: { falhas: 1, pendente: iso(AGORA - 40 * MIN), avisado: false },
  });
  const avisos = [];
  const r = await vigiar(env, AGORA, async () => true, fetcher, async (t) => avisos.push(t));
  assert.equal(r.minutos, 30); // seco seria 180, mas a rodada anterior se perdeu
  assert.equal(r.disparou, true);
  assert.equal(r.falhasSeguidas, 2);
  assert.equal(avisos.length, 1);
  assert.match(avisos[0], /parou de rodar/);
  assert.equal(JSON.parse(env.DB.vigia.get("saude_monitor")).pendente, iso(AGORA)); // nova espera aberta

  // próxima rodada do cron: não repete o aviso
  await vigiar(env, AGORA + 5 * MIN, async () => true, fetcher, async (t) => avisos.push(t));
  assert.equal(avisos.length, 1);

  // o Python volta e manda relato: avisa que voltou
  env.DB.vigia.set("relato", JSON.stringify(relato({ em: iso(AGORA + 2 * MIN) })));
  await vigiar(env, AGORA + 10 * MIN, async () => true, fetcher, async (t) => avisos.push(t));
  assert.equal(avisos.length, 2);
  assert.match(avisos[1], /voltou/);
});

test("vigia: com chuva (disparo a cada 5 min) o monitor parado também é percebido", async () => {
  const { fetcher } = cemaden({ 1: 8, 2: 0 }); // chuva forte: ritmo de 5 min
  const env = ambiente({ relato: relato({ em: iso(AGORA - 1 * MIN) }), ultimo_disparo: iso(AGORA - 5 * MIN) });
  const avisos = [];
  let t = AGORA;
  // a partir daqui o Python não responde mais
  for (let i = 0; i < 12; i++, t += 5 * MIN) {
    await vigiar(env, t, async () => true, fetcher, async (x) => avisos.push(x));
  }
  assert.equal(avisos.length, 1);
  assert.match(avisos[0], /parou de rodar/);
});

test("vigia: tudo normal não avisa ninguém", async () => {
  const { fetcher } = cemaden({ 1: 0, 2: 0 });
  const env = ambiente({ relato: relato(), ultimo_disparo: iso(AGORA - 11 * MIN) });
  const avisos = [];
  const r = await vigiar(env, AGORA, async () => true, fetcher, async (t) => avisos.push(t));
  assert.equal(r.falhasSeguidas, 0);
  assert.equal(r.minutos, 180);
  assert.deepEqual(avisos, []);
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

test("Cemaden: vigia avisa o admin na 2ª checagem com tudo falhando, e quando volta", async () => {
  const { julgarCemadenVigia, textoAvisoCemaden } = await import("../src/vigia.js");
  let j = julgarCemadenVigia(null, { consultadas: 5, falharam: 5, erro: "HTTP 503" });
  assert.equal(j.aviso, null);
  j = julgarCemadenVigia(j.estado, { consultadas: 5, falharam: 5, erro: "HTTP 503" });
  assert.equal(j.aviso, "caiu");
  assert.match(textoAvisoCemaden("caiu", { consultadas: 5, erro: "HTTP 503" }), /HTTP 503 · todas as 5 estações/);
  j = julgarCemadenVigia(j.estado, { consultadas: 5, falharam: 5, erro: "HTTP 503" });
  assert.equal(j.aviso, null); // não repete
  j = julgarCemadenVigia(j.estado, { consultadas: 5, falharam: 1 });
  assert.equal(j.aviso, "voltou");
  assert.deepEqual(julgarCemadenVigia(null, { consultadas: 5, falharam: 3 }), { estado: { seguidas: 0, avisado: false, erro: null }, aviso: null, mudou: false });
  assert.equal(julgarCemadenVigia(null, { consultadas: 0, falharam: 0 }).mudou, false);
});

test("vigia: Cemaden fora em todas as estações vira aviso ao admin sem requisição a mais", async () => {
  const env = ambiente({ relato: relato({ em: iso(AGORA - 2 * MIN) }), ultimo_disparo: iso(AGORA - 3 * MIN) });
  let chamadas = 0;
  const fetcher = async () => (chamadas++, new Response("erro", { status: 503 }));
  const avisos = [];
  await vigiar(env, AGORA, async () => true, fetcher, async (t) => avisos.push(t));
  const porRodada = chamadas;
  await vigiar(env, AGORA + 5 * MIN, async () => true, fetcher, async (t) => avisos.push(t));
  assert.equal(chamadas, 2 * porRodada); // as mesmas consultas de sempre
  assert.equal(avisos.filter((a) => /Cemaden/.test(a)).length, 1);
  assert.match(avisos.find((a) => /Cemaden/.test(a)), /HTTP 503/);
});
