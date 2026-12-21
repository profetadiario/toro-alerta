import { test, beforeEach } from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.js";
import { assinaturaInitData, ehAdmin, juntarHistorico, pedePainel, validarInitData, validarPainel } from "../src/painel.js";
import { CSP } from "../src/pagina.js";
import { COOKIE, criarLink } from "../src/acesso-web.js";
import { D1Falso } from "./d1-falso.js";

const TOKEN = "123456789:AAH-token-de-teste-123";
// Mesmo vetor de tests/unit/test_painel.py
const SEGREDO_PAINEL = "a546984def18845209214fe6b7923d5e3ea6a66810258a277fea7b770d519c82";
// initData assinado em Python seguindo a documentação do Telegram (vetor independente)
const INIT_DATA =
  "auth_date=1765200000&query_id=AAA&user=%7B%22id%22%3A777%2C%22first_name%22%3A%22Enrique%22%7D&hash=e631b26922d0527a4a1bf14a8e26f31443679d77e9d3789ce484e40831949be0";
const QUANDO_MS = 1765200000 * 1000 + 60_000;

let env, ctx, chamadas, pendentes;

beforeEach(() => {
  env = { DB: new D1Falso(), TELEGRAM_TOKEN: TOKEN, GH_DISPATCH_TOKEN: "ghp", GH_REPO: "d/r", GH_WORKFLOW: "monitor.yml", TELEGRAM_ADMIN_ID: "777" };
  pendentes = [];
  ctx = { waitUntil: (p) => pendentes.push(p) };
  chamadas = [];
  globalThis.fetch = async (url, init) => {
    chamadas.push({ url: String(url), corpo: init && init.body ? JSON.parse(init.body) : null });
    return new Response(null, { status: String(url).includes("api.github.com") ? 204 : 200 });
  };
});

async function chamar(req) {
  const r = await worker.fetch(req, env, ctx);
  await Promise.all(pendentes);
  return r;
}

async function initDataAgora(id) {
  const campos = new URLSearchParams({ auth_date: String(Math.floor(Date.now() / 1000)), user: JSON.stringify({ id, first_name: "X" }) });
  campos.set("hash", await assinaturaInitData(TOKEN, campos));
  return campos.toString();
}

function painel(extra = {}) {
  return {
    gerado_em: "2026-12-08T20:00:00+00:00",
    ciclo: { locais_avaliados: 1, avisos_enviados: 1, falhas_envio: 0, por_nivel: { alerta: 1 }, nivel_max: 2 },
    usuarios: { inscritos: 1, ativos: 1, com_local: 1, locais: 1, trajetos: 0, modo_detalhado: 0, em_conversa: 0 },
    cidade: { sinal: "chuva", mapa_pluviometros: [] },
    locais: [{ apelido: "#ab12", nivel: 2, motivos: [] }],
    avisos: [{ em: "2026-12-08T20:00:00+00:00", tipo: "subiu", apelido: "#ab12", nivel: 2, motivos: [] }],
    ...extra,
  };
}

function enviarPainel(corpo, segredo = SEGREDO_PAINEL) {
  return new Request("https://w.dev/painel", { method: "POST", headers: { Authorization: `Bearer ${segredo}` }, body: JSON.stringify(corpo) });
}

function pedirDados(initData) {
  return new Request("https://w.dev/painel/dados", { method: "POST", body: JSON.stringify({ initData }) });
}

function webhookPainel(id) {
  const update = { update_id: 5, message: { message_id: 1, date: 1, chat: { id, type: "private" }, from: { id, is_bot: false }, text: "/painel" } };
  return new Request("https://w.dev/telegram/webhook", {
    method: "POST",
    headers: { "X-Telegram-Bot-Api-Secret-Token": "4d5d5491d17640bd908303dfb7e70e706182861a19dc95338eb82119162e7989" },
    body: JSON.stringify(update),
  });
}

// ---------------- initData ----------------

test("initData assinado pelo Telegram é aceito", async () => {
  const u = await validarInitData(INIT_DATA, TOKEN, QUANDO_MS);
  assert.equal(u.id, 777);
});

// Formato atual do Telegram (Bot API 8+): vem `signature`, que entra na conta do hash
const INIT_DATA_COM_SIGNATURE =
  "auth_date=1765200000&chat_instance=-123&chat_type=sender&signature=abcDEF-_123&user=%7B%22id%22%3A777%2C%22first_name%22%3A%22Enrique%22%2C%22photo_url%22%3A%22https%3A%2F%2Ft.me%2Fi%2Fuserpic%2F320%2Fx.svg%22%7D&hash=55208291c1f5a47b18384c7d420b31bc2bea3740a0d79359a2396099d737b677";

test("initData com signature (formato atual) é aceito", async () => {
  const u = await validarInitData(INIT_DATA_COM_SIGNATURE, TOKEN, QUANDO_MS);
  assert.equal(u && u.id, 777);
  assert.equal(await validarInitData(INIT_DATA_COM_SIGNATURE.replace("abcDEF", "abcDEG"), TOKEN, QUANDO_MS), null);
});

test("initData adulterado, velho, de outro bot ou malformado é recusado", async () => {
  assert.equal(await validarInitData(INIT_DATA.replace("777", "778"), TOKEN, QUANDO_MS), null);
  assert.equal(await validarInitData(INIT_DATA, TOKEN, QUANDO_MS + 2 * 86400_000), null);
  assert.equal(await validarInitData(INIT_DATA, "999:outro", QUANDO_MS), null);
  for (const ruim of [undefined, "", "hash=xyz", "a".repeat(20000), 42]) assert.equal(await validarInitData(ruim, TOKEN, QUANDO_MS), null);
});

test("admin vem do segredo, aceita lista", () => {
  assert.ok(ehAdmin({ TELEGRAM_ADMIN_ID: "1, 777" }, 777));
  assert.ok(!ehAdmin({ TELEGRAM_ADMIN_ID: "1" }, 777));
  assert.ok(!ehAdmin({}, 777));
  assert.ok(!ehAdmin({ TELEGRAM_ADMIN_ID: "abc" }, "abc"));
});

// ---------------- puras ----------------

test("validação do painel e do comando", () => {
  assert.ok(validarPainel(painel()));
  for (const ruim of [null, [], {}, painel({ gerado_em: "ontem" }), painel({ locais: null })]) assert.equal(validarPainel(ruim), null);
  assert.ok(pedePainel({ message: { text: "/painel" } }));
  assert.ok(pedePainel({ message: { text: "/painel@AlertaToro_bot" } }));
  assert.ok(!pedePainel({ message: { text: "/painelzinho" } }));
  assert.ok(!pedePainel({ message: {} }));
});

test("histórico: mais novo primeiro, sem repetir, com limite", () => {
  const a = (em, ap) => ({ em, apelido: ap, tipo: "subiu" });
  const h = juntarHistorico([a("1", "x")], [a("2", "x"), a("2", "y"), a("1", "x")], 2);
  assert.deepEqual(h.map((x) => x.em + x.apelido), ["1x", "2y"]);
  assert.equal(juntarHistorico(null, []).length, 0);
});

// ---------------- rotas ----------------

test("Python manda o painel; só com o segredo certo", async () => {
  assert.equal((await chamar(enviarPainel(painel(), "errado"))).status, 401);
  assert.equal((await chamar(enviarPainel({ lixo: 1 }))).status, 400);
  assert.equal((await chamar(enviarPainel(painel()))).status, 200);
  const salvo = JSON.parse(env.DB.vigia.get("painel"));
  assert.equal(salvo.avisos, undefined);
  assert.equal(JSON.parse(env.DB.vigia.get("historico_avisos")).length, 1);
  await chamar(enviarPainel(painel())); // mesma rodada de novo: não duplica
  assert.equal(JSON.parse(env.DB.vigia.get("historico_avisos")).length, 1);
});

test("dados só para o admin com initData válido", async () => {
  await chamar(enviarPainel(painel()));
  assert.equal((await chamar(pedirDados("hash=" + "0".repeat(64)))).status, 401);
  const outro = await chamar(pedirDados(await initDataAgora(555)));
  assert.equal(outro.status, 403);
  const corpoOutro = await outro.json();
  assert.equal(corpoOutro.painel, undefined);
  assert.equal(corpoOutro.seu_id, 555);

  const r = await chamar(pedirDados(await initDataAgora(777)));
  assert.equal(r.status, 200);
  const d = await r.json();
  assert.equal(d.painel.ciclo.nivel_max, 2);
  assert.equal(d.historico.length, 1);
  assert.equal(d.fila, 0);
});

test("página do painel não carrega dado e tem CSP", async () => {
  const r = await chamar(new Request("https://w.dev/painel"));
  assert.equal(r.status, 200);
  assert.match(r.headers.get("content-security-policy"), /default-src 'none'/);
  const html = await r.text();
  assert.match(html, /telegram-web-app\.js/);
  assert.match(html, /integrity="sha256-/);
  assert.ok(!/script-src[^;]*unsafe-inline/.test(CSP), "script inline não permitido");
  assert.ok(!html.includes("<script>"), "nenhum script inline na página");
});

test("script do painel é JavaScript válido", async () => {
  const js = await (await chamar(new Request("https://w.dev/painel/app.js"))).text();
  assert.doesNotThrow(() => new Function(js));
  assert.ok(!js.includes("innerHTML"), "nada de innerHTML: textos vêm de fora");
});

test("/painel do admin: botão do Mini App na hora, sem acordar o Python", async () => {
  const r = await chamar(webhookPainel(777));
  assert.equal(r.status, 200);
  const envio = chamadas.find((c) => c.url.endsWith("/sendMessage"));
  assert.equal(envio.corpo.reply_markup.inline_keyboard[0][0].web_app.url, "https://w.dev/painel");
  assert.ok(chamadas.some((c) => c.url.endsWith("/setChatMenuButton")));
  assert.ok(!chamadas.some((c) => c.url.includes("api.github.com")));
  assert.equal(env.DB.linhas.size, 0);
});

test("/painel sem admin cadastrado: responde com o id da pessoa", async () => {
  delete env.TELEGRAM_ADMIN_ID;
  await chamar(webhookPainel(555));
  const envio = chamadas.find((c) => c.url.endsWith("/sendMessage"));
  assert.match(envio.corpo.text, /555/);
  assert.equal(env.DB.linhas.size, 0);
});

test("/painel de quem não é admin segue para o Python como mensagem comum", async () => {
  await chamar(webhookPainel(555));
  assert.ok(!chamadas.some((c) => c.url.endsWith("/sendMessage")));
  assert.equal(env.DB.linhas.size, 1);
});

// ---------------- sala pública e painel web (Access) ----------------


test("sala pública: só dados abertos da cidade, nada de inscritos", async () => {
  const pn = painel();
  pn.cidade = { sinal: "chuva", centro: { lat: 1, lon: 2 }, mapa_pluviometros: [{ nome: "Centro" }], falhas_exemplos: ["estacao 1"], rios: [] };
  await chamar(enviarPainel(pn));
  const pag = await chamar(new Request("https://w.dev/sala"));
  assert.equal(pag.status, 200);
  assert.match(await pag.text(), /data-modo="publico"/);
  const d = await (await chamar(new Request("https://w.dev/sala/dados"))).json();
  assert.equal(d.publico, true);
  assert.deepEqual(Object.keys(d.painel).sort(), ["cidade", "gerado_em"]);
  assert.equal(d.painel.cidade.sinal, "chuva");
  assert.equal(d.painel.cidade.falhas_exemplos, undefined);
  const texto = JSON.stringify(d);
  for (const proibido of ["#ab12", "usuarios", "historico", "locais", "avisos", "vigia"]) assert.ok(!texto.includes(proibido), proibido);
});

test("sala pública antes da primeira rodada", async () => {
  const d = await (await chamar(new Request("https://w.dev/sala/dados"))).json();
  assert.equal(d.painel, null);
});

// ---------------- painel no navegador (link do bot) ----------------

function webhookTexto(id, texto) {
  const update = { update_id: 9, message: { message_id: 1, date: 1, chat: { id, type: "private" }, from: { id, is_bot: false }, text: texto } };
  return new Request("https://w.dev/telegram/webhook", {
    method: "POST",
    headers: { "X-Telegram-Bot-Api-Secret-Token": "4d5d5491d17640bd908303dfb7e70e706182861a19dc95338eb82119162e7989" },
    body: JSON.stringify(update),
  });
}

function linkDaMensagem() {
  const envio = chamadas.find((c) => c.url.endsWith("/sendMessage"));
  return envio && /https:\/\/w\.dev\/web\/entrar\?t=\S+/.exec(envio.corpo.text)[0];
}

test("/painel_web do admin manda link de uso único, sem prévia", async () => {
  await chamar(webhookTexto(777, "/painel_web"));
  const envio = chamadas.find((c) => c.url.endsWith("/sendMessage"));
  assert.equal(envio.corpo.link_preview_options.is_disabled, true);
  assert.ok(linkDaMensagem());
  assert.equal(env.DB.linhas.size, 0);
});

test("/painel_web de quem não é admin segue para o Python", async () => {
  await chamar(webhookTexto(555, "/painel_web"));
  assert.ok(!chamadas.some((c) => c.url.endsWith("/sendMessage")));
  assert.equal(env.DB.linhas.size, 1);
});

test("link vira cookie de sessão, que libera o painel; link não serve duas vezes", async () => {
  await chamar(enviarPainel(painel()));
  await chamar(webhookTexto(777, "/painel_web"));
  const link = linkDaMensagem();
  const r = await chamar(new Request(link));
  assert.equal(r.status, 303);
  assert.equal(r.headers.get("location"), "/web");
  const cookie = r.headers.get("set-cookie");
  assert.match(cookie, new RegExp(`^${COOKIE}=`));
  assert.match(cookie, /HttpOnly/);
  assert.match(cookie, /Secure/);
  const sessao = cookie.split(";")[0];

  const pag = await chamar(new Request("https://w.dev/web", { headers: { cookie: sessao } }));
  assert.match(await pag.text(), /data-modo="web"/);
  const d = await (await chamar(new Request("https://w.dev/painel/dados", { headers: { cookie: sessao } }))).json();
  assert.equal(d.painel.ciclo.nivel_max, 2);

  const denovo = await chamar(new Request(link));
  assert.equal(denovo.status, 401);
  assert.equal(denovo.headers.get("set-cookie"), null);
});

test("sem sessão, sessão adulterada ou admin removido: nada de dados", async () => {
  await chamar(enviarPainel(painel()));
  assert.equal((await chamar(new Request("https://w.dev/painel/dados"))).status, 401);
  assert.match(await (await chamar(new Request("https://w.dev/web"))).text(), /painel_web/);

  await chamar(webhookTexto(777, "/painel_web"));
  const sessao = (await chamar(new Request(linkDaMensagem()))).headers.get("set-cookie").split(";")[0];
  const adulterada = sessao.replace("777.", "778.");
  assert.equal((await chamar(new Request("https://w.dev/painel/dados", { headers: { cookie: adulterada } }))).status, 401);
  env.TELEGRAM_ADMIN_ID = "1";
  assert.equal((await chamar(new Request("https://w.dev/painel/dados", { headers: { cookie: sessao } }))).status, 401);
});

test("link vencido não entra", async () => {
  const link = await criarLink(env, "https://w.dev", 777, Date.now() - 16 * 60_000);
  assert.equal((await chamar(new Request(link))).status, 401);
});

test("sair apaga o cookie", async () => {
  const r = await chamar(new Request("https://w.dev/web/sair"));
  assert.match(r.headers.get("set-cookie"), /Max-Age=0/);
});

test("rodada vira histórico de saúde e o painel traz o semáforo", async () => {
  const agora = new Date().toISOString();
  const r = await chamar(enviarPainel(painel({ gerado_em: agora, fontes: { radar: { fora_desde: agora, ultimo_ok: null } } })));
  assert.equal(r.status, 200);
  const amostras = JSON.parse(env.DB.vigia.get("amostras_48h"));
  assert.deepEqual(amostras[0].fora, ["radar"]);
  const d = await (await chamar(pedirDados(await initDataAgora(777)))).json();
  assert.ok(d.saude && d.saude.itens.length >= 5);
  assert.equal(d.saude.itens.find((i) => i.id === "radar").estado, "falha");
  assert.equal(d.saude.disponibilidade.rodadas, 1);
});

test("/saude é pública e só traz horários e estados", async () => {
  const agora = new Date().toISOString();
  await chamar(enviarPainel(painel({ gerado_em: agora })));
  const r = await chamar(new Request("https://w.dev/saude"));
  assert.equal(r.status, 200);
  const d = await r.json();
  assert.equal(d.rodada_em, agora);
  assert.equal(d.vigia_em, null);
  assert.equal(d.vigia, "falha"); // cron nunca rodou neste D1
  assert.deepEqual(Object.keys(d).sort(), ["agora", "geral", "monitor", "ok", "rodada_em", "vigia", "vigia_em"]);
});
