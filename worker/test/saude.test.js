import { test } from "node:test";
import assert from "node:assert/strict";
import { amostraDaRodada, avaliarSaude, disparosPerdidos, disponibilidade, faixas, juntarNaJanela, JANELA_H } from "../src/saude.js";

const AGORA = Date.parse("2026-12-21T12:00:00Z");
const iso = (minAtras) => new Date(AGORA - minAtras * 60_000).toISOString();

function painel(extra = {}) {
  return {
    gerado_em: iso(3),
    ciclo: { falhas_envio: 0 },
    cidade: { pluviometros_respondendo: 20, pluviometros_total: 22 },
    fontes: {
      pluviometros: { fora_desde: null, ultimo_ok: iso(3), dado_em: iso(10), respondendo: 20, total: 22 },
      rio: { fora_desde: null, ultimo_ok: iso(3), igual_desde: iso(60), parado_h: null },
      radar: { fora_desde: null, ultimo_ok: iso(3), dado_em: iso(8) },
    },
    rodada: { duracao_s: 38.4, bot_com_erro: false },
    ...extra,
  };
}

function dados(extra = {}) {
  return { painel: painel(), vigia: { ultima: { em: iso(2), minutos: 15 } }, saude_monitor: { falhas: 0 }, fila: 0, amostras: [], disparos: [], ...extra };
}

const estados = (s) => Object.fromEntries(s.itens.map((i) => [i.id, i.estado]));

test("tudo em dia: verde", () => {
  const s = avaliarSaude(dados(), AGORA);
  assert.equal(s.geral, "ok");
  assert.deepEqual(new Set(Object.values(estados(s))), new Set(["ok"]));
});

test("fonte fora do ar: vermelho na fonte, geral diz que é a fonte", () => {
  const p = painel();
  p.fontes.radar = { fora_desde: iso(40), ultimo_ok: iso(45), dado_em: null };
  const s = avaliarSaude(dados({ painel: p }), AGORA);
  assert.equal(estados(s).radar, "falha");
  assert.equal(s.geral, "falha");
  assert.match(s.frase, /Serviço externo/);
});

test("rio com leitura igual há horas e poucos pluviômetros: amarelo", () => {
  const p = painel();
  p.fontes.rio.parado_h = 7.5;
  p.fontes.pluviometros.respondendo = 5;
  const s = avaliarSaude(dados({ painel: p }), AGORA);
  assert.equal(estados(s).rio, "atencao");
  assert.match(s.itens.find((i) => i.id === "rio").detalhe, /igual há 7 h/);
  assert.equal(estados(s).pluviometros, "atencao");
  assert.equal(s.geral, "atencao");
});

test("monitor sem rodar ou vigia parado: bot parado", () => {
  let s = avaliarSaude(dados({ saude_monitor: { falhas: 2 } }), AGORA);
  assert.equal(estados(s).monitor, "falha");
  assert.match(s.frase, /parado/);
  s = avaliarSaude(dados({ painel: painel({ gerado_em: iso(60) }) }), AGORA); // ritmo 15 min: 60 > 2*15+20
  assert.equal(estados(s).monitor, "falha");
  s = avaliarSaude(dados({ painel: painel({ gerado_em: iso(40) }) }), AGORA);
  assert.equal(estados(s).monitor, "atencao");
  s = avaliarSaude(dados({ vigia: { ultima: { em: iso(45), minutos: 15 } } }), AGORA);
  assert.equal(estados(s).vigia, "falha");
  assert.equal(s.geral, "falha");
});

test("Telegram: erro de envio ou fila parada é amarelo", () => {
  assert.equal(estados(avaliarSaude(dados({ painel: painel({ ciclo: { falhas_envio: 2 } }) }), AGORA)).telegram, "atencao");
  assert.equal(estados(avaliarSaude(dados({ fila: 3, painel: painel({ gerado_em: iso(20) }) }), AGORA)).telegram, "atencao");
  assert.equal(estados(avaliarSaude(dados({ fila: 3 }), AGORA)).telegram, "ok");
});

test("painel antigo (sem fontes) e D1 vazio não quebram", () => {
  const s = avaliarSaude({ painel: null, vigia: {}, amostras: [], disparos: [] }, AGORA);
  assert.equal(s.geral, "falha");
  const { fontes: _, ...semFontes } = painel();
  assert.equal(estados(avaliarSaude(dados({ painel: semFontes }), AGORA)).radar, "atencao");
});

test("janela de 48 h: descarta o velho, não repete, ordena", () => {
  let l = juntarNaJanela([], { em: iso(10) }, AGORA);
  l = juntarNaJanela(l, { em: iso(30) }, AGORA);
  l = juntarNaJanela(l, { em: iso(10) }, AGORA);
  l = juntarNaJanela(l, { em: iso(JANELA_H * 60 + 5) }, AGORA);
  assert.deepEqual(l.map((x) => x.em), [iso(30), iso(10)]);
  assert.deepEqual(juntarNaJanela(["x", iso(5)], iso(1), AGORA, (x) => x), [iso(5), iso(1)]);
});

test("disparo sem rodada em 20 min conta como perdido; o recente ainda não", () => {
  const amostras = [{ em: iso(100) }];
  const disparos = [iso(105), iso(60), iso(5)];
  assert.deepEqual(disparosPerdidos(disparos, amostras, AGORA), [iso(60)]);
  const d = disponibilidade([{ em: iso(100), fora: ["rio"] }, { em: iso(30), fora: [] }], disparos, AGORA);
  assert.equal(d.rodadas, 2);
  assert.equal(d.perdidas, 1);
  assert.equal(d.fontes.rio, 50);
  assert.equal(d.fontes.radar, 100);
  assert.equal(d.monitor, 66.7);
});

test("faixa por hora: rodada ok, fonte fora e rodada perdida", () => {
  const f = faixas([{ em: iso(30), fora: ["radar"] }], [iso(200)], AGORA); // casa de 11h; a das 12h ainda vazia
  assert.equal(f.linhas.monitor.length, JANELA_H);
  assert.equal(f.linhas.monitor.at(-2), "ok");
  assert.equal(f.linhas.radar.at(-2), "falha");
  assert.equal(f.linhas.rio.at(-2), "ok");
  assert.ok(f.linhas.monitor.includes("falha"));
  assert.equal(f.linhas.monitor[0], null);
});

test("amostra da rodada guarda só o resumo", () => {
  const p = painel();
  p.fontes.rio.fora_desde = iso(10);
  assert.deepEqual(amostraDaRodada(p), { em: p.gerado_em, fora: ["rio"], pluvio: [20, 22], erros_envio: 0, bot_erro: false, duracao_s: 38.4 });
});

test("serviços externos entram no semáforo: crítico fora é vermelho, apoio fora é amarelo", () => {
  const sv = (id, tipo, situacao) => ({ id, nome: id, tipo, situacao, chamadas: 3, falhas: situacao === "ok" ? 0 : 3, erro: "HTTP 503", efeito: "x" });
  let s = avaliarSaude(dados({ painel: painel({ servicos: [sv("viacep", "apoio", "fora")] }) }), AGORA);
  assert.equal(s.geral, "atencao");
  assert.equal(s.servicos[0].estado, "atencao");
  s = avaliarSaude(dados({ painel: painel({ servicos: [sv("cemaden_serie", "critica", "fora")] }) }), AGORA);
  assert.equal(s.geral, "falha");
  s = avaliarSaude(dados({ painel: painel({ servicos: [sv("cemaden_serie", "critica", "parcial")] }) }), AGORA);
  assert.equal(s.geral, "atencao");
});

test("radar reserva: só aparece com a linha do Python; fora do ar é amarelo, não vermelho", () => {
  assert.equal(estados(avaliarSaude(dados(), AGORA)).radar_reserva, undefined);
  const p = painel();
  p.fontes.radar_reserva = { fora_desde: null, ultimo_ok: iso(3), dado_em: iso(15) };
  assert.equal(estados(avaliarSaude(dados({ painel: p }), AGORA)).radar_reserva, "ok");
  p.fontes.radar_reserva = { fora_desde: iso(40), ultimo_ok: iso(45), dado_em: null, problema: "HTTP 401" };
  const s = avaliarSaude(dados({ painel: p }), AGORA);
  assert.equal(estados(s).radar_reserva, "atencao");
  assert.equal(s.geral, "atencao");
});

test("RainViewer fora e reserva assumindo: radar amarelo", () => {
  const p = painel();
  p.fontes.radar = { fora_desde: null, ultimo_ok: iso(3), dado_em: iso(15), usando: "REDEMET" };
  p.fontes.radar_reserva = { fora_desde: null, ultimo_ok: iso(3), dado_em: iso(15) };
  const s = avaliarSaude(dados({ painel: p }), AGORA);
  assert.equal(estados(s).radar, "atencao");
  assert.match(s.itens.find((i) => i.id === "radar").detalhe, /reserva/);
});
