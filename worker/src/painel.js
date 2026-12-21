/**
 * Painel do admin: um Mini App do Telegram servido por este worker.
 *
 *   POST /painel         o Python manda a fotografia da rodada (sem dados
 *                        pessoais; ver src/toro/aplicacao/painel.py)
 *   GET  /painel         a página do Mini App (HTML estático, sem dado nenhum)
 *   POST /painel/dados   a página pede os dados mandando o initData que o
 *                        Telegram assinou; só responde se for o admin
 *   /painel no chat      o admin recebe o botão que abre o Mini App
 *
 * Quem é admin: segredo TELEGRAM_ADMIN_ID do worker (id numérico do Telegram,
 * vários separados por vírgula). Sem ele, o /painel responde à pessoa com o
 * id dela e como cadastrar.
 */

import { gravarEstado, garantirTabela, lerEstado } from "./vigia.js";
import { VALIDADE_LINK_S, criarLink } from "./acesso-web.js";
import { amostraDaRodada, avaliarSaude, juntarNaJanela, saudePublica } from "./saude.js";

export const ROTULO_PAINEL = "toro-alerta/painel";
export const MAX_HISTORICO = 100;
export const VALIDADE_INITDATA_S = 24 * 3600;
const TAMANHO_MAXIMO = 256 * 1024;

// ---------------- quem é admin ----------------

export function idsAdmin(env) {
  return String(env.TELEGRAM_ADMIN_ID || "")
    .split(/[\s,;]+/)
    .filter((s) => /^\d{1,20}$/.test(s));
}

/** Manda um recado a cada admin (ex.: monitor parado). Sem admin, não faz nada. */
export async function avisarAdmins(env, texto) {
  for (const id of idsAdmin(env)) {
    await chamarTelegram(env, "sendMessage", { chat_id: Number(id), text: texto, parse_mode: "HTML", link_preview_options: { is_disabled: true } });
  }
}

export function ehAdmin(env, id) {
  return id !== undefined && id !== null && idsAdmin(env).includes(String(id));
}

// ---------------- initData do Telegram ----------------

async function hmac(chave, texto) {
  const enc = new TextEncoder();
  const k = await crypto.subtle.importKey("raw", typeof chave === "string" ? enc.encode(chave) : chave, { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return new Uint8Array(await crypto.subtle.sign("HMAC", k, enc.encode(texto)));
}

const hex = (bytes) => [...bytes].map((b) => b.toString(16).padStart(2, "0")).join("");

/**
 * Assina como o Telegram (usado nos testes e na validação). Pela documentação,
 * com o token do bot a string de checagem leva TODOS os campos menos `hash`,
 * inclusive `signature` (que só sai na validação de terceiros, por Ed25519).
 * `semSignature` existe para clientes antigos que não mandam ou não assinam o campo.
 */
export async function assinaturaInitData(token, campos, semSignature = false) {
  const linhas = [...campos.entries()]
    .filter(([k]) => k !== "hash" && !(semSignature && k === "signature"))
    .map(([k, v]) => `${k}=${v}`)
    .sort();
  const segredo = await hmac("WebAppData", token);
  return hex(await hmac(segredo, linhas.join("\n")));
}

/**
 * Confere o initData do Mini App (https://core.telegram.org/bots/webapps#validating-data-received-via-the-mini-app).
 * Devolve o usuário ({id, first_name...}) ou null.
 */
export async function validarInitData(initData, token, agoraMs = Date.now()) {
  if (typeof initData !== "string" || !initData || initData.length > 16384) return null;
  const campos = new URLSearchParams(initData);
  const hash = campos.get("hash");
  if (!hash || !/^[0-9a-f]{64}$/.test(hash)) return null;
  const confere = (esperado) => {
    let diferenca = 0;
    for (let i = 0; i < 64; i++) diferenca |= hash.charCodeAt(i) ^ esperado.charCodeAt(i);
    return diferenca === 0;
  };
  const ok =
    confere(await assinaturaInitData(token, campos)) ||
    (campos.has("signature") && confere(await assinaturaInitData(token, campos, true)));
  if (!ok) {
    console.warn("initData com assinatura que não confere; campos:", [...campos.keys()].sort().join(","));
    return null;
  }
  const quando = Number(campos.get("auth_date"));
  if (!Number.isFinite(quando) || agoraMs / 1000 - quando > VALIDADE_INITDATA_S) {
    console.warn("initData velho demais");
    return null;
  }
  try {
    const usuario = JSON.parse(campos.get("user") || "null");
    return usuario && Number.isSafeInteger(usuario.id) ? usuario : null;
  } catch {
    return null;
  }
}

// ---------------- dados do painel ----------------

/** Aceita só o formato esperado; o resto é descartado. */
export function validarPainel(dado) {
  if (!dado || typeof dado !== "object" || Array.isArray(dado)) return null;
  if (typeof dado.gerado_em !== "string" || Number.isNaN(Date.parse(dado.gerado_em))) return null;
  for (const k of ["ciclo", "usuarios", "cidade"]) if (!dado[k] || typeof dado[k] !== "object") return null;
  if (!Array.isArray(dado.locais) || !Array.isArray(dado.avisos)) return null;
  return dado;
}

/** Junta os avisos novos ao histórico (mais novo primeiro), sem repetir. */
export function juntarHistorico(historico, novos, max = MAX_HISTORICO) {
  const vistos = new Set();
  const saida = [];
  for (const a of [...novos].reverse().concat(historico || [])) {
    const chave = `${a.em}|${a.apelido}|${a.tipo}`;
    if (vistos.has(chave)) continue;
    vistos.add(chave);
    saida.push(a);
  }
  return saida.slice(0, max);
}

export async function receberPainel(request, env, derivarSegredo, iguais, json) {
  const esperado = await derivarSegredo(env.TELEGRAM_TOKEN, ROTULO_PAINEL);
  const enviado = (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
  if (!iguais(enviado, esperado)) return json({ ok: false, description: "não autorizado" }, 401);
  const bruto = await request.text();
  let painel = null;
  if (bruto.length <= TAMANHO_MAXIMO) {
    try {
      painel = validarPainel(JSON.parse(bruto));
    } catch {
      painel = null;
    }
  }
  if (!painel) return json({ ok: false, description: "painel inválido" }, 400);
  await garantirTabela(env.DB);
  const historico = (await lerEstado(env.DB, "historico_avisos")) || [];
  await gravarEstado(env.DB, "historico_avisos", juntarHistorico(historico, painel.avisos));
  const { avisos: _, ...resto } = painel;
  await gravarEstado(env.DB, "painel", resto);
  try {
    const amostras = (await lerEstado(env.DB, "amostras_48h")) || [];
    await gravarEstado(env.DB, "amostras_48h", juntarNaJanela(amostras, amostraDaRodada(painel), Date.now()));
  } catch (e) {
    console.warn("não anotei a rodada no histórico de saúde", String(e));
  }
  return json({ ok: true });
}

export async function entregarDados(request, env, json) {
  let corpo = null;
  try {
    corpo = await request.json();
  } catch {
    corpo = null;
  }
  const usuario = await validarInitData(corpo && corpo.initData, env.TELEGRAM_TOKEN);
  if (!usuario) return json({ ok: false, description: "abra o painel pelo botão do bot" }, 401);
  if (!ehAdmin(env, usuario.id)) return json({ ok: false, description: "painel só para o admin", seu_id: usuario.id }, 403);
  return json(await dadosCompletos(env));
}

/** Tudo o que o painel do admin mostra (já sem dados pessoais). Quem chama confere a autorização. */
export async function dadosCompletos(env) {
  await garantirTabela(env.DB);
  const ler = (k) => lerEstado(env.DB, k);
  const [painel, historico, relato, ultimoDisparo, contagem, ultimaVigia, saudeMonitor, amostras, disparos] = await Promise.all(
    ["painel", "historico_avisos", "relato", "ultimo_disparo", "contagem", "ultima_vigia", "saude_monitor", "amostras_48h", "disparos_48h"].map(ler),
  );
  const fila = await env.DB.prepare("SELECT COUNT(*) AS n FROM atualizacoes").first();
  const agora = Date.now();
  const vigia = { relato: relato && { sinal: relato.sinal, nivel: relato.nivel, em: relato.em }, ultimo_disparo: ultimoDisparo, contagem, ultima: ultimaVigia };
  const n = fila ? fila.n : null;
  return {
    ok: true,
    agora: new Date(agora).toISOString(),
    painel,
    historico: historico || [],
    vigia,
    fila: n,
    saude_monitor: saudeMonitor,
    saude: avaliarSaude({ painel, vigia, saude_monitor: saudeMonitor, fila: n, amostras: amostras || [], disparos: disparos || [] }, agora),
  };
}

/** Saúde pública (GET /saude): só horários e estados, sem inscritos nem locais. */
export async function dadosSaude(env) {
  const d = await dadosCompletos(env);
  return saudePublica({ painel: d.painel, vigia: d.vigia, saude_monitor: d.saude_monitor, fila: d.fila, amostras: [], disparos: [] }, Date.parse(d.agora));
}

/** Campos da cidade que podem ser públicos: só fontes abertas (Cemaden, radar, rio). */
const CIDADE_PUBLICA = ["sinal", "centro", "radar_em", "radar_dbz_max", "radar_raio_km", "pluviometros_total", "pluviometros_respondendo", "pluviometros", "mapa_pluviometros", "rios"];

/** Sala de situação pública: nada de inscritos, locais, avisos ou saúde interna. */
export async function dadosPublicos(env) {
  await garantirTabela(env.DB);
  const painel = await lerEstado(env.DB, "painel");
  const cidade = {};
  if (painel && painel.cidade) for (const k of CIDADE_PUBLICA) if (k in painel.cidade) cidade[k] = painel.cidade[k];
  return { ok: true, publico: true, agora: new Date().toISOString(), painel: painel ? { gerado_em: painel.gerado_em, cidade } : null };
}

// ---------------- /painel no chat ----------------

/** É o comando /painel (ou /painel@bot)? */
export function pedePainel(update) {
  const t = update && update.message && typeof update.message.text === "string" ? update.message.text.trim() : "";
  return /^\/painel(_web)?(@\w+)?(\s|$)/i.test(t);
}

export async function chamarTelegram(env, metodo, corpo) {
  try {
    const r = await fetch(`https://api.telegram.org/bot${env.TELEGRAM_TOKEN}/${metodo}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(corpo),
    });
    if (!r.ok) console.warn(metodo, "respondeu", r.status);
  } catch (e) {
    console.warn(metodo, "falhou", String(e));
  }
}

/**
 * Trata o /painel aqui mesmo (resposta na hora). Devolve true se tratou;
 * false se a mensagem deve seguir para o Python (alguém que não é admin).
 */
export async function responderPedidoPainel(update, env, origem) {
  const chat = update.message.chat;
  const de = update.message.from;
  if (!chat || chat.type !== "private" || !de) return false;
  const url = `${origem}/painel`;
  const web = /^\/painel_web/i.test(update.message.text.trim());
  if (web && ehAdmin(env, de.id)) {
    const link = await criarLink(env, origem, de.id);
    await chamarTelegram(env, "sendMessage", {
      chat_id: chat.id,
      text:
        `🔗 Link para abrir o painel no navegador (vale ${VALIDADE_LINK_S / 60} min e só uma vez):\n\n${link}\n\n` +
        "Dica: segure o link, copie e cole no navegador do computador. Depois de entrar, a sessão dura 7 dias.",
      link_preview_options: { is_disabled: true },
    });
    return true;
  }
  if (ehAdmin(env, de.id)) {
    await chamarTelegram(env, "sendMessage", {
      chat_id: chat.id,
      text: "📊 Painel do Toró. Também fica no botão <b>Painel</b> ao lado do campo de mensagem.",
      parse_mode: "HTML",
      reply_markup: { inline_keyboard: [[{ text: "Abrir painel", web_app: { url } }]] },
    });
    // botão fixo só no chat do admin
    await chamarTelegram(env, "setChatMenuButton", { chat_id: chat.id, menu_button: { type: "web_app", text: "Painel", web_app: { url } } });
    return true;
  }
  if (idsAdmin(env).length === 0) {
    await chamarTelegram(env, "sendMessage", {
      chat_id: chat.id,
      text:
        `Painel ainda sem admin. Seu id do Telegram é <code>${Number(de.id)}</code>.\n\n` +
        "Para liberar: no GitHub, Settings → Secrets → Actions, crie <b>TELEGRAM_ADMIN_ID</b> com esse número " +
        "e rode o workflow <b>webhook</b>. Depois mande /painel de novo.",
      parse_mode: "HTML",
    });
    return true;
  }
  return false;
}

