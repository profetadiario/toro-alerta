import { gravarEstado, garantirTabela, lerEstado } from "./vigia.js";

/**
 * /queda instantâneo: o morador relata estalo ou pedra nova e TODOS cadastrados
 * perto da mesma encosta de queda de blocos recebem o aviso em segundos, como
 * PERIGO, sem esperar o ciclo do Python no GitHub Actions (1 a 3 min).
 *
 * O Python manda a cada rodada (POST /encostas) quem mora perto de cada encosta
 * (toro.aplicacao.encostas). Se essa lista estiver velha ou a pessoa não estiver
 * nela, a mensagem segue para a fila e o Python trata pelo caminho de reserva.
 */

export const ROTULO_ENCOSTAS = "toro-alerta/encostas";
export const VALIDADE_ENCOSTAS_H = 12;
const TAMANHO_MAXIMO = 256 * 1024;
const MAX_DESTINOS = 2000;
const MAX_QUEDAS = 200;

export function escaparHtml(t) {
  return String(t).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

/** Mesmo texto de toro.apresentacao.mensagens.queda_relatada. */
export function textoQuedaRelatada(rotulo) {
  return (
    `🔴 <b>PERIGO — ${escaparHtml(rotulo)}: QUEDA DE PEDRA RELATADA</b>\n` +
    "Um morador perto da mesma encosta acabou de avisar que ouviu estalo ou viu pedra nova caindo.\n\n" +
    "Saia do lado da encosta agora, de preferência do imóvel, e não volte antes de uma vistoria.\n" +
    "<i>Defesa Civil 199 · Bombeiros 193.</i>"
  );
}

/** Mesmo texto de toro.apresentacao.mensagens.queda_confirmada. */
export function textoQuedaConfirmada(rotulo, avisados) {
  const quem =
    avisados === 0
      ? "ninguém mais está cadastrado perto dessa encosta"
      : avisados === 1
        ? "avisei 1 pessoa cadastrada perto dessa encosta"
        : `avisei ${avisados} pessoas cadastradas perto dessa encosta`;
  return (
    `Recebido (${escaparHtml(rotulo)}): ${quem}.\n\n` +
    "Saia de perto da encosta agora e ligue para a Defesa Civil (199) pedindo vistoria. " +
    "Em caso de ferido ou risco imediato: Bombeiros 193."
  );
}

export function validarEncostas(dado) {
  if (!dado || typeof dado !== "object" || Array.isArray(dado)) return null;
  if (typeof dado.gerado_em !== "string" || Number.isNaN(Date.parse(dado.gerado_em))) return null;
  if (!Array.isArray(dado.destinos) || dado.destinos.length > MAX_DESTINOS) return null;
  for (const d of dado.destinos) {
    if (!d || !(Number.isSafeInteger(d.chat_id) || typeof d.chat_id === "string")) return null;
    if (typeof d.rotulo !== "string" || d.rotulo.length > 30) return null;
    if (!Array.isArray(d.encostas) || !d.encostas.every((e) => typeof e === "string" && e.length <= 80)) return null;
  }
  return { gerado_em: dado.gerado_em, destinos: dado.destinos };
}

export async function receberEncostas(request, env, derivarSegredo, iguais, json) {
  const esperado = await derivarSegredo(env.TELEGRAM_TOKEN, ROTULO_ENCOSTAS);
  const enviado = (request.headers.get("Authorization") || "").replace(/^Bearer\s+/i, "");
  if (!iguais(enviado, esperado)) return json({ ok: false, description: "não autorizado" }, 401);
  const bruto = await request.text();
  let enc = null;
  if (bruto.length <= TAMANHO_MAXIMO) {
    try {
      enc = validarEncostas(JSON.parse(bruto));
    } catch {
      enc = null;
    }
  }
  if (!enc) return json({ ok: false, description: "encostas inválidas" }, 400);
  await garantirTabela(env.DB);
  await gravarEstado(env.DB, "encostas", enc);
  return json({ ok: true, destinos: enc.destinos.length });
}

/** É o comando /queda ou /pedra (ou /queda@bot)? */
export function pedeQueda(update) {
  const t = update && update.message && typeof update.message.text === "string" ? update.message.text.trim() : "";
  return /^\/(queda|pedra)(@\w+)?(\s|$)/i.test(t);
}

/**
 * Avisa os vizinhos na hora. Devolve true se tratou (a mensagem NÃO vai para a fila);
 * false para deixar o Python tratar (lista velha, pessoa fora de encosta, erro).
 */
export async function tratarQueda(update, env, chatId, agora = Date.now(), fetcher = fetch) {
  let enc;
  try {
    await garantirTabela(env.DB);
    enc = await lerEstado(env.DB, "encostas");
  } catch (e) {
    console.warn("não li as encostas", String(e));
    return false;
  }
  if (!enc || agora - Date.parse(enc.gerado_em) > VALIDADE_ENCOSTAS_H * 3600 * 1000) return false;
  const quem = enc.destinos.find((d) => String(d.chat_id) === String(chatId));
  if (!quem || !quem.encostas.length) return false;

  const minhas = new Set(quem.encostas);
  const vizinhos = enc.destinos.filter((d) => String(d.chat_id) !== String(chatId) && d.encostas.some((e) => minhas.has(e)));
  const enviar = async (chat, texto) => {
    try {
      const r = await fetcher(`https://api.telegram.org/bot${env.TELEGRAM_TOKEN}/sendMessage`, {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ chat_id: chat, text: texto, parse_mode: "HTML", disable_web_page_preview: true }),
      });
      return r.ok;
    } catch (e) {
      console.warn("sendMessage falhou", String(e));
      return false;
    }
  };
  const resultados = await Promise.all(vizinhos.map((d) => enviar(d.chat_id, textoQuedaRelatada(d.rotulo))));
  const avisados = resultados.filter(Boolean).length;
  await enviar(chatId, textoQuedaConfirmada(quem.rotulo, avisados));

  // registro para calibrar: sem dados pessoais (só as encostas, públicas, e a contagem)
  const registro = { em: new Date(agora).toISOString(), encostas: [...minhas].sort(), avisados, falhas: vizinhos.length - avisados };
  console.warn("QUEDA RELATADA", JSON.stringify(registro));
  try {
    const quedas = (await lerEstado(env.DB, "quedas")) || [];
    await gravarEstado(env.DB, "quedas", [registro, ...quedas].slice(0, MAX_QUEDAS));
  } catch (e) {
    console.warn("não registrei a queda", String(e));
  }
  return true;
}
