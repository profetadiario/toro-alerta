/**
 * Página do Mini App do painel (HTML + JS estáticos, sem dado nenhum dentro).
 * Os dados vêm de POST /painel/dados, que só responde ao admin.
 *
 * Sala de situação: mapa de JF (OpenStreetMap) com radar (RainViewer),
 * pluviômetros (Cemaden, via última rodada do bot), rio Paraibuna, pontos que
 * já alagaram e áreas de risco geológico/hidrológico (Defesa Civil JF, em
 * /camadas/*.json, geradas no deploy), mais a previsão das próximas horas
 * (Open-Meteo). Locais dos inscritos NÃO vão para o mapa.
 */

const LEAFLET_CSS = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.css";
const LEAFLET_CSS_SRI = "sha256-p4NxAoJBhIIN+hmNHrzRCf9tD/miZyoHS5obTRR9BMY=";
const LEAFLET_JS = "https://unpkg.com/leaflet@1.9.4/dist/leaflet.js";
const LEAFLET_JS_SRI = "sha256-20nQCchB9co0qIjJZRGuk2/Z9VM+kNiyxNV1lvTlZBo=";

export const CSP = [
  "default-src 'none'",
  "script-src 'self' https://telegram.org https://unpkg.com",
  "style-src 'self' 'unsafe-inline' https://unpkg.com",
  "img-src 'self' data: https://tile.openstreetmap.org https://tilecache.rainviewer.com https://unpkg.com",
  "connect-src 'self' https://api.rainviewer.com https://api.open-meteo.com",
  "frame-ancestors https://web.telegram.org https://*.telegram.org",
  "base-uri 'none'",
  "form-action 'none'",
].join("; ");

const CABECALHOS = { "cache-control": "no-store", "content-security-policy": CSP, "referrer-policy": "no-referrer", "x-content-type-options": "nosniff" };

/**
 * modo: "telegram" (Mini App, dados com initData), "web" (navegador, sessão
 * por link do bot, ver acesso-web.js) ou "publico" (só a sala de situação).
 */
export function paginaPainel(modo = "telegram") {
  const titulo = modo === "publico" ? "Sala de situação · Toró Alerta" : "Painel do Toró";
  const html = HTML.replace("__MODO__", modo).replace(/__TITULO__/g, titulo);
  const extra = modo === "telegram" ? {} : { "x-robots-tag": "noindex" };
  return new Response(html, { headers: { "content-type": "text/html; charset=utf-8", ...CABECALHOS, ...extra } });
}

export function scriptPainel() {
  return new Response(APP, { headers: { "content-type": "text/javascript; charset=utf-8", ...CABECALHOS } });
}

const HTML = `<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITULO__</title>
<link rel="stylesheet" href="${LEAFLET_CSS}" integrity="${LEAFLET_CSS_SRI}" crossorigin="">
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<script src="${LEAFLET_JS}" integrity="${LEAFLET_JS_SRI}" crossorigin=""></script>
<style>
  :root { color-scheme: light dark; }
  body { margin: 0; padding: 12px 12px 32px; font: 15px/1.4 system-ui, -apple-system, sans-serif;
    background: var(--tg-theme-bg-color, #fff); color: var(--tg-theme-text-color, #111); }
  h1 { font-size: 19px; margin: 4px 0 2px; }
  h2 { font-size: 13px; margin: 22px 0 8px; text-transform: uppercase; letter-spacing: .04em;
    color: var(--tg-theme-section-header-text-color, var(--tg-theme-hint-color, #777)); }
  .dica { color: var(--tg-theme-hint-color, #777); font-size: 13px; }
  .grade { display: grid; grid-template-columns: repeat(auto-fill, minmax(140px, 1fr)); gap: 8px; }
  .cartao { background: var(--tg-theme-secondary-bg-color, #f2f2f5); border-radius: 12px; padding: 10px 12px; }
  .cartao .rot { font-size: 12px; color: var(--tg-theme-hint-color, #777); }
  .cartao .val { font-size: 22px; font-weight: 600; font-variant-numeric: tabular-nums; }
  .cartao .sub { font-size: 12px; color: var(--tg-theme-hint-color, #777); }
  ul { list-style: none; padding: 0; margin: 0; }
  li { background: var(--tg-theme-secondary-bg-color, #f2f2f5); border-radius: 12px; padding: 10px 12px; margin-bottom: 8px; }
  li .topo { display: flex; justify-content: space-between; gap: 8px; font-weight: 600; }
  li .mot { font-size: 13px; margin-top: 4px; }
  li .num { font-size: 12px; color: var(--tg-theme-hint-color, #777); margin-top: 4px; font-variant-numeric: tabular-nums; }
  .n0 { --c: #2e9e5b; } .n1 { --c: #d9a400; } .n2 { --c: #e8710a; } .n3 { --c: #d93025; }
  .selo { display: inline-block; padding: 1px 8px; border-radius: 99px; font-size: 12px; font-weight: 600;
    color: #fff; background: var(--c); white-space: nowrap; }
  li.n1, li.n2, li.n3 { border-left: 4px solid var(--c); }
  table { width: 100%; border-collapse: collapse; font-size: 13px; font-variant-numeric: tabular-nums; }
  td, th { padding: 6px 4px; text-align: right; border-bottom: 1px solid var(--tg-theme-secondary-bg-color, #eee); }
  td:first-child, th:first-child { text-align: left; }
  th { font-weight: 500; color: var(--tg-theme-hint-color, #777); }
  .erro { padding: 16px; border-radius: 12px; background: var(--tg-theme-secondary-bg-color, #f2f2f5); }
  button { font: inherit; border: 0; border-radius: 10px; padding: 10px;
    background: var(--tg-theme-button-color, #2481cc); color: var(--tg-theme-button-text-color, #fff); }
  #atualizar { margin-top: 16px; width: 100%; }
  #mapa { height: 62vh; min-height: 320px; border-radius: 12px; overflow: hidden; }
  .barra-radar { display: flex; align-items: center; gap: 8px; margin: 8px 0 4px; font-size: 13px; }
  .barra-radar button { padding: 6px 12px; }
  .legenda { display: flex; flex-wrap: wrap; gap: 4px 12px; font-size: 12px; color: var(--tg-theme-hint-color, #777); margin-top: 6px; }
  .legenda i { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 4px; vertical-align: -1px; }
  .leaflet-popup-content { font-size: 13px; margin: 10px 12px; }
  .bolha { background: var(--tg-theme-secondary-bg-color, #f2f2f5); border-radius: 14px 14px 14px 4px; padding: 10px 12px;
    white-space: pre-wrap; overflow-wrap: anywhere; font-size: 14px; }
  .bolha code { font-family: ui-monospace, monospace; font-size: 13px; }
  .idade { display: flex; justify-content: space-between; align-items: baseline; gap: 8px; margin-bottom: 6px; }
  .idade b { font-size: 20px; font-variant-numeric: tabular-nums; white-space: nowrap; }
  .prev { display: flex; gap: 4px; align-items: flex-end; height: 90px; margin-top: 4px; }
  .prev div { flex: 1; display: flex; flex-direction: column; justify-content: flex-end; align-items: center; height: 100%;
    font-size: 10px; color: var(--tg-theme-hint-color, #777); }
  .s-ok { --c: #2e9e5b; } .s-atencao { --c: #d9a400; } .s-falha { --c: #d93025; } .s-null { --c: transparent; }
  .semaforo { display: block; margin-top: 10px; padding: 10px 12px; border-radius: 12px; color: inherit; text-decoration: none;
    background: var(--tg-theme-secondary-bg-color, #f2f2f5); border-left: 6px solid var(--c); }
  .semaforo b { font-size: 16px; }
  .chips { display: flex; flex-wrap: wrap; gap: 4px 12px; margin-top: 6px; font-size: 12px; }
  .bola { display: inline-block; width: 10px; height: 10px; border-radius: 50%; background: var(--c); margin-right: 4px; vertical-align: -1px; }
  li.s-atencao, li.s-falha { border-left: 4px solid var(--c); }
  .faixa { display: grid; grid-template-columns: 84px repeat(48, 1fr); gap: 1px; align-items: center; font-size: 11px; margin-bottom: 3px; }
  .faixa i { height: 14px; border-radius: 2px; background: var(--c); }
  .faixa i.s-null { background: var(--tg-theme-secondary-bg-color, #eee); }
  details.anteriores { margin-top: 22px; }
  details.anteriores summary { cursor: pointer; padding: 10px 12px; border-radius: 12px; font-weight: 600;
    background: var(--tg-theme-secondary-bg-color, #f2f2f5); margin-bottom: 8px; }
  .prev b { display: block; width: 100%; background: #2481cc; border-radius: 3px 3px 0 0; min-height: 1px; }
</style>
</head>
<body data-modo="__MODO__">
<h1>🌧️ __TITULO__</h1>
<div id="quando" class="dica">Carregando…</div>
<main id="conteudo"></main>
<button id="atualizar" hidden>Atualizar</button>
<script src="/painel/app.js"></script>
</body>
</html>`;

const APP = `(function () {
  "use strict";
  var tg = window.Telegram && window.Telegram.WebApp;
  if (tg) { tg.ready(); tg.expand(); }
  var MODO = document.body.getAttribute("data-modo") || "telegram";
  var NOMES = ["normal", "atenção", "alerta", "perigo"];
  var TIPOS = { subiu: "subiu", continua: "continua", normalizou: "normalizou" };
  var SINAIS = { seco: "tempo seco", chuva: "chuva", forte: "sinal forte" };
  var CENTRO_PADRAO = [-21.7612, -43.3496];
  var mapa = null, radarTimer = null;
  var $ = function (id) { return document.getElementById(id); };

  function el(tag, cls, texto) {
    var e = document.createElement(tag);
    if (cls) e.className = cls;
    if (texto !== undefined && texto !== null) e.textContent = String(texto);
    return e;
  }
  function vazio(v) { return v === null || v === undefined; }
  function num(v, casas) {
    if (vazio(v)) return "–";
    return Number(v).toLocaleString("pt-BR", { minimumFractionDigits: casas || 0, maximumFractionDigits: casas || 0 });
  }
  function hora(iso, soHora) {
    if (!iso) return "–";
    var o = soHora ? { hour: "2-digit", minute: "2-digit" } : { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" };
    o.timeZone = "America/Sao_Paulo";
    return new Date(iso).toLocaleString("pt-BR", o);
  }
  function ha(iso, agora) {
    if (!iso) return "nunca";
    var min = Math.round((Date.parse(agora) - Date.parse(iso)) / 60000);
    if (min < 1) return "agora";
    if (min < 60) return "há " + min + " min";
    var h = Math.floor(min / 60);
    if (h < 48) return "há " + h + " h" + (min % 60 ? " " + (min % 60) + " min" : "");
    return "há " + Math.round(h / 24) + " dias";
  }
  var ENTIDADES = { "&lt;": "<", "&gt;": ">", "&amp;": "&", "&quot;": '"', "&#x27;": "'", "&#39;": "'" };
  function desescapar(t) { return t.replace(/&(lt|gt|amp|quot|#x27|#39);/g, function (m) { return ENTIDADES[m]; }); }
  /** Monta o HTML simples do Telegram (<b>, <i>, <code>) criando elementos (nunca interpretando HTML). */
  function htmlTelegram(texto, destino) {
    var pilha = [destino];
    String(texto).split(/(<\\/?(?:b|i|code)>)/).forEach(function (parte) {
      var m = /^<(\\/?)(b|i|code)>$/.exec(parte);
      if (m && !m[1]) { var e = document.createElement(m[2]); pilha[pilha.length - 1].appendChild(e); pilha.push(e); }
      else if (m) { if (pilha.length > 1) pilha.pop(); }
      else if (parte) pilha[pilha.length - 1].appendChild(document.createTextNode(desescapar(parte)));
    });
    return destino;
  }
  var relogios = [];
  setInterval(function () { relogios.forEach(function (r) { r.el.textContent = ha(r.iso, new Date().toISOString()); }); }, 30000);
  function selo(n) { return el("span", "selo n" + n, NOMES[n] || "?"); }
  function cartao(rot, val, sub, nivel) {
    var c = el("div", "cartao" + (nivel !== undefined ? " n" + nivel : ""));
    c.appendChild(el("div", "rot", rot));
    var v = el("div", "val", val);
    if (nivel > 0) v.style.color = "var(--c)";
    c.appendChild(v);
    if (sub) c.appendChild(el("div", "sub", sub));
    return c;
  }
  function secao(raiz, titulo) { raiz.appendChild(el("h2", "", titulo)); }
  function popup(linhas) {
    var d = el("div");
    linhas.forEach(function (l, i) { var p = el(i === 0 ? "b" : "div", "", l); d.appendChild(p); });
    return d;
  }

  // ---------- mapa ----------
  function corChuva(mm) {
    if (vazio(mm)) return "#9e9e9e";
    if (mm <= 0) return "#7fb3d5";
    if (mm < 2.5) return "#3c8dd6";
    if (mm < 10) return "#1a5fb4";
    if (mm < 50) return "#e8710a";
    return "#d93025";
  }
  var COR_GRAU = { R1: "#f6d55c", R2: "#f39c12", R3: "#e8590c", R4: "#c0392b" };

  function camadaAreas(arquivo, frente) {
    var grupo = L.layerGroup();
    var carregada = false;
    grupo.on("add", function () {
      if (carregada) return;
      carregada = true;
      fetch("/camadas/" + arquivo).then(function (r) { return r.json(); }).then(function (gj) {
        L.geoJSON(gj, {
          style: function (f) {
            var c = COR_GRAU[f.properties.grau] || "#888";
            return { color: c, weight: 1, fillColor: c, fillOpacity: frente === "hid" ? 0.25 : 0.35, dashArray: frente === "hid" ? "4 3" : null };
          },
          onEachFeature: function (f, camada) {
            var p = f.properties;
            camada.bindPopup(popup([(frente === "hid" ? "Risco hidrológico " : "Risco geológico ") + (p.grau || ""), p.processo || "", p.bairro || ""]));
          },
        }).addTo(grupo);
      }).catch(function () { carregada = false; });
    });
    return grupo;
  }

  function montarMapa(raiz, c) {
    var caixa = el("div");
    caixa.id = "mapa";
    raiz.appendChild(caixa);
    var barra = el("div", "barra-radar");
    var botao = el("button", "", "▶ Radar");
    var rotulo = el("span", "dica", "Radar: carregando…");
    barra.appendChild(botao);
    barra.appendChild(rotulo);
    raiz.appendChild(barra);
    var leg = el("div", "legenda");
    [["#7fb3d5", "0 mm/h"], ["#3c8dd6", "< 2,5"], ["#1a5fb4", "< 10"], ["#e8710a", "< 50"], ["#d93025", "≥ 50"], ["#9e9e9e", "sem dado"], ["#8e44ad", "já alagou"]].forEach(function (x) {
      var s = el("span"); var i = el("i"); i.style.background = x[0]; s.appendChild(i); s.appendChild(document.createTextNode(x[1])); leg.appendChild(s);
    });
    raiz.appendChild(leg);
    raiz.appendChild(el("div", "dica", "Pluviômetros pelo Cemaden (chuva na última hora). Locais dos inscritos não aparecem no mapa."));

    if (!window.L) { rotulo.textContent = "Mapa indisponível (não carregou a biblioteca)."; return; }
    if (mapa) { mapa.remove(); mapa = null; }
    if (radarTimer) { clearInterval(radarTimer); radarTimer = null; }
    var centro = c.centro ? [c.centro.lat, c.centro.lon] : CENTRO_PADRAO;
    mapa = L.map(caixa, { zoomControl: true, attributionControl: true }).setView(centro, 12);
    L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 18, attribution: "© OpenStreetMap",
    }).addTo(mapa);

    var pluv = L.layerGroup().addTo(mapa);
    (c.mapa_pluviometros || []).forEach(function (e) {
      if (vazio(e.lat) || vazio(e.lon)) return;
      var mm = e.fresco ? e.mm_1h : null;
      L.circleMarker([e.lat, e.lon], { radius: mm >= 10 ? 9 : 7, color: "#fff", weight: 1.5, fillColor: corChuva(mm), fillOpacity: 0.95 })
        .bindPopup(popup([e.nome, "1h: " + num(e.mm_1h, 1) + " mm", "24h: " + num(e.mm_24h, 1) + " mm", e.fresco ? "dado recente" : "sem dado recente"]))
        .addTo(pluv);
    });

    var rio = L.layerGroup().addTo(mapa);
    fetch("/camadas/rio.json").then(function (r) { return r.json(); }).then(function (d) {
      (d.trechos || []).forEach(function (t) { L.polyline(t, { color: "#1565c0", weight: 3, opacity: 0.7 }).addTo(rio); });
      (c.rios || []).forEach(function (r) {
        if (vazio(r.lat)) return;
        L.marker([r.lat, r.lon]).bindPopup(popup([r.nome, "nível " + num(r.nivel_m, 2) + " m", "atenção " + num(r.atencao_m, 2) + " · alerta " + num(r.alerta_m, 2) + " · transb. " + num(r.transbordamento_m, 2)])).addTo(rio);
      });
    }).catch(function () {});

    var pontos = L.layerGroup().addTo(mapa);
    fetch("/camadas/pontos.json").then(function (r) { return r.json(); }).then(function (lista) {
      lista.forEach(function (p) {
        if (vazio(p.lat)) return;
        L.circleMarker([p.lat, p.lon], { radius: 5, color: "#8e44ad", weight: 2, fillColor: "#fff", fillOpacity: 1 })
          .bindPopup(popup([p.nome, p.bairro || "", p.causa || "", "alagou em: " + (p.datas || []).join(", ")]))
          .addTo(pontos);
      });
    }).catch(function () {});

    var geo = camadaAreas("geologico.json", "geo");
    var hid = camadaAreas("hidrologico.json", "hid");

    var radar = L.layerGroup().addTo(mapa);
    L.control.layers(null, {
      "Radar": radar, "Pluviômetros": pluv, "Rio Paraibuna": rio, "Já alagou": pontos,
      "Risco geológico": geo, "Risco hidrológico": hid,
    }, { collapsed: true }).addTo(mapa);

    fetch("https://api.rainviewer.com/public/weather-maps.json").then(function (r) { return r.json(); }).then(function (meta) {
      var host = meta.host;
      if (!/^https:\\/\\/tilecache\\.rainviewer\\.com$/.test(host)) throw new Error("host");
      var quadros = ((meta.radar && meta.radar.past) || []).filter(function (q) { return /^\\/v2\\/radar\\/[A-Za-z0-9_-]+$/.test(q.path); }).slice(-8);
      if (!quadros.length) throw new Error("vazio");
      var camadas = quadros.map(function (q) {
        return L.tileLayer(host + q.path + "/256/{z}/{x}/{y}/2/1_1.png", { opacity: 0, maxNativeZoom: 7, maxZoom: 18, attribution: "Radar RainViewer" });
      });
      camadas.forEach(function (l) { l.addTo(radar); });
      var i = quadros.length - 1;
      function mostrar(k) {
        camadas.forEach(function (l, j) { l.setOpacity(j === k ? 0.65 : 0); });
        rotulo.textContent = "Radar " + hora(quadros[k].time * 1000, true) + (k === quadros.length - 1 ? " (mais recente)" : "");
      }
      mostrar(i);
      botao.onclick = function () {
        if (radarTimer) { clearInterval(radarTimer); radarTimer = null; botao.textContent = "▶ Radar"; mostrar(quadros.length - 1); return; }
        botao.textContent = "⏸ Parar";
        i = 0;
        radarTimer = setInterval(function () { mostrar(i); i = (i + 1) % quadros.length; }, 700);
      };
    }).catch(function () { rotulo.textContent = "Radar indisponível agora."; botao.disabled = true; });
  }

  function previsao(raiz, c) {
    var centro = c.centro ? [c.centro.lat, c.centro.lon] : CENTRO_PADRAO;
    var caixa = el("div", "cartao");
    caixa.appendChild(el("div", "rot", "Próximas 12 h no centro (Open-Meteo, mm por hora e chance de chuva)"));
    var barras = el("div", "prev");
    caixa.appendChild(barras);
    raiz.appendChild(caixa);
    var url = "https://api.open-meteo.com/v1/forecast?latitude=" + centro[0] + "&longitude=" + centro[1] +
      "&hourly=precipitation,precipitation_probability&forecast_hours=12&timezone=America%2FSao_Paulo";
    fetch(url).then(function (r) { return r.json(); }).then(function (d) {
      var h = d.hourly || {};
      var mm = h.precipitation || [], pr = h.precipitation_probability || [], t = h.time || [];
      var maior = Math.max.apply(null, mm.concat([2]));
      t.forEach(function (rot, k) {
        var col = el("div");
        col.title = num(mm[k], 1) + " mm · " + (vazio(pr[k]) ? "–" : pr[k] + "%");
        col.appendChild(el("span", "", mm[k] >= 0.1 ? num(mm[k], 1) : ""));
        var b = el("b"); b.style.height = Math.round(70 * (mm[k] || 0) / maior) + "%"; col.appendChild(b);
        col.appendChild(el("span", "", (vazio(pr[k]) ? "" : pr[k] + "%")));
        col.appendChild(el("span", "", String(rot).slice(11, 13) + "h"));
        barras.appendChild(col);
      });
    }).catch(function () { barras.textContent = "Previsão indisponível agora."; });
  }

  // ---------- listas ----------
  function itemLocal(l, extra) {
    var li = el("li", "n" + l.nivel);
    var topo = el("div", "topo");
    topo.appendChild(el("span", "", l.apelido + (l.referencia ? " · perto de " + l.referencia : "")));
    topo.appendChild(selo(l.nivel));
    li.appendChild(topo);
    if (extra) li.appendChild(el("div", "num", extra));
    (l.motivos || []).forEach(function (m) { li.appendChild(el("div", "mot", "• " + m.texto)); });
    var partes = [];
    if (!vazio(l.mm_1h)) partes.push(num(l.mm_1h, 1) + " mm/1h");
    if (!vazio(l.mm_72h)) partes.push(num(l.mm_72h, 1) + " mm/72h");
    if (!vazio(l.dbz)) partes.push("radar " + l.dbz + " dBZ");
    if (l.radar_confirmado === true) partes.push("📡 confirmado pelos 2 radares");
    if (l.radar_confirmado === false) partes.push("📡 2º radar não viu (" + (vazio(l.dbz_conferencia) ? "–" : l.dbz_conferencia + " dBZ") + ")");
    if (!vazio(l.rio_m)) partes.push("rio " + num(l.rio_m, 2) + " m");
    if (l.perto_do_rio) partes.push("perto do rio");
    if (partes.length) li.appendChild(el("div", "num", partes.join(" · ")));
    return li;
  }

  var ESTADOS = { ok: "ok", atencao: "com problema", falha: "fora" };
  var CURTOS = { monitor: "Rodadas", vigia: "Vigia", pluviometros: "Pluviômetros", rio: "Rio", radar: "Radar", radar_reserva: "Reserva", telegram: "Telegram" };

  function semaforo(raiz, s) {
    var a = el("a", "semaforo s-" + s.geral);
    a.href = "#saude";
    a.appendChild(el("b", "", (s.geral === "ok" ? "🟢 " : s.geral === "atencao" ? "🟡 " : "🔴 ") + s.frase));
    var chips = el("div", "chips");
    s.itens.forEach(function (i) {
      var sp = el("span", "s-" + i.estado);
      sp.appendChild(el("span", "bola"));
      sp.appendChild(document.createTextNode(CURTOS[i.id] || i.nome));
      chips.appendChild(sp);
    });
    a.appendChild(chips);
    raiz.appendChild(a);
  }

  function pct(v) { return vazio(v) ? "–" : num(v, v % 1 ? 1 : 0) + "%"; }

  function saudeDetalhada(raiz, d) {
    var h = el("h2", "", "Saúde do bot e das fontes");
    h.id = "saude";
    raiz.appendChild(h);
    var s = d.saude;
    if (!s) { raiz.appendChild(el("div", "dica", "Sem dados de saúde ainda.")); return; }
    var ul = el("ul");
    s.itens.forEach(function (i) {
      var li = el("li", "s-" + i.estado);
      var topo = el("div", "topo");
      topo.appendChild(el("span", "", i.nome));
      var st = el("span", "selo s-" + i.estado, ESTADOS[i.estado] || i.estado);
      topo.appendChild(st);
      li.appendChild(topo);
      li.appendChild(el("div", "mot", i.detalhe));
      var partes = [];
      if (i.fora_desde) partes.push("fora " + ha(i.fora_desde, d.agora) + " (desde " + hora(i.fora_desde) + ")");
      if (i.rotulo) partes.push(i.rotulo + ": " + ha(i.desde, d.agora));
      if (i.extra) partes.push(i.extra);
      if (partes.length) li.appendChild(el("div", "num", partes.join(" · ")));
      ul.appendChild(li);
    });
    raiz.appendChild(ul);

    if ((s.servicos || []).length) {
      raiz.appendChild(el("div", "dica", "Serviços externos na última rodada (cada chamada que o bot fez):"));
      var tb = el("table");
      var cab = el("tr");
      ["Serviço", "Chamadas", "Situação"].forEach(function (h) { cab.appendChild(el("th", "", h)); });
      tb.appendChild(cab);
      s.servicos.forEach(function (sv) {
        var tr = el("tr");
        var nome = el("td");
        nome.appendChild(el("span", "bola s-" + sv.estado));
        nome.appendChild(document.createTextNode(sv.nome));
        if (sv.estado !== "ok") nome.appendChild(el("div", "dica", "Enquanto isso: " + sv.efeito));
        tr.appendChild(nome);
        tr.appendChild(el("td", "", sv.falhas ? sv.falhas + " de " + sv.chamadas + " falharam" : sv.chamadas + " ok"));
        tr.appendChild(el("td", "", sv.situacao === "ok" ? "ok" : (sv.erro || "erro") + (sv.fora_desde ? " · " + ha(sv.fora_desde, d.agora) : "")));
        tb.appendChild(tr);
      });
      raiz.appendChild(tb);
    }

    var disp = s.disponibilidade || {};
    var g = el("div", "grade");
    g.appendChild(cartao("Rodadas em 48 h", disp.rodadas || 0, (disp.perdidas || 0) + " perdidas · " + pct(disp.monitor) + " no ar", disp.perdidas ? 1 : 0));
    ["pluviometros", "rio", "radar", "radar_reserva"].forEach(function (f) {
      var v = (disp.fontes || {})[f];
      if (f === "radar_reserva" && vazio(v)) return;
      g.appendChild(cartao(CURTOS[f], pct(v), "das rodadas com dado", vazio(v) ? undefined : v < 90 ? 3 : v < 99 ? 1 : 0));
    });
    var v = d.vigia || {};
    g.appendChild(cartao("Disparos no mês", v.contagem ? v.contagem.n : "–", "último " + ha(v.ultimo_disparo, d.agora)));
    raiz.appendChild(g);
    radares(raiz, d.painel && d.painel.radares);
    var c = (d.painel && d.painel.cidade) || {};
    if (c.falhas) raiz.appendChild(el("div", "dica", "Falhas na coleta da última rodada: " + (c.falhas_exemplos || []).join(", ")));

    var fx = s.faixas;
    if (fx && fx.linhas) {
      raiz.appendChild(el("div", "dica", "Últimas 48 h, uma casa por hora (mais recente à direita). Cinza: nenhuma rodada naquela hora (normal no tempo seco)."));
      [["monitor", "Rodadas"], ["pluviometros", "Pluviôm."], ["rio", "Rio"], ["radar", "Radar"], ["radar_reserva", "Reserva"]].forEach(function (par) {
        if (!fx.linhas[par[0]]) return;
        var linha = el("div", "faixa");
        linha.appendChild(el("span", "", par[1]));
        var ini = Date.parse(fx.inicio);
        (fx.linhas[par[0]] || []).forEach(function (e, k) {
          var cel = el("i", "s-" + e);
          cel.title = hora(new Date(ini + k * 3600000).toISOString()) + ": " + (e ? ESTADOS[e] : "sem rodada");
          linha.appendChild(cel);
        });
        raiz.appendChild(linha);
      });
    }
  }

  /** Os dois radares nos pontos que já alagaram: onde discordam (última rodada). */
  function radares(raiz, r) {
    if (!r) return;
    var txt = r.divergem
      ? "Radares discordam em " + r.divergem + " de " + r.pontos + " pontos"
      : "Radares concordam nos " + r.pontos + " pontos" + (r.com_chuva ? " (" + r.com_chuva + " com chuva)" : " (sem chuva moderada)");
    var q = r.quadros || {};
    var dica = r.principal + " " + hora(q[r.principal]) + " · " + r.conferencia + " " + hora(q[r.conferencia]);
    raiz.appendChild(el("div", "dica", "📡 " + txt + ". Quadros: " + dica + "."));
    if (!(r.divergencias || []).length) return;
    var ul = el("ul");
    r.divergencias.forEach(function (x) {
      var a = x[r.principal], b = x[r.conferencia];
      ul.appendChild(el("li", "", x.ponto + ": " + r.principal + " " + (vazio(a) ? "nada" : a + " dBZ") + " · " + r.conferencia + " " + (vazio(b) ? "nada" : b + " dBZ")));
    });
    raiz.appendChild(ul);
  }

  function hist_n(d) { return (d.historico || []).length; }

  function desenhar(d) {
    var raiz = $("conteudo");
    raiz.textContent = "";
    var p = d.painel;
    if (!p) { raiz.appendChild(el("div", "erro", "Ainda não chegou nenhuma rodada do bot. Volte depois do próximo ciclo.")); return; }
    $("quando").textContent = (d.publico ? "Dados de " : "Última rodada do bot ") + ha(p.gerado_em, d.agora) + " (" + hora(p.gerado_em) + ")";
    var c = p.cidade || {};

    if (!d.publico && d.saude) semaforo(raiz, d.saude);

    if (!d.publico) {
      secao(raiz, "Último aviso enviado");
      var ultimo = (d.historico || [])[0];
      if (!ultimo) raiz.appendChild(el("div", "dica", "Nenhum aviso desde que o painel foi ligado."));
      else {
        var topo = el("div", "idade");
        var idade = el("b", "", ha(ultimo.em, new Date().toISOString()));
        relogios = [{ el: idade, iso: ultimo.em }];
        topo.appendChild(idade);
        var info = el("span", "dica", hora(ultimo.em) + " · " + ultimo.apelido + " · " + (TIPOS[ultimo.tipo] || ultimo.tipo) + (ultimo.modo ? " · modo " + ultimo.modo : ""));
        topo.appendChild(info);
        raiz.appendChild(topo);
        var bolha = el("div", "bolha n" + ultimo.nivel);
        if (ultimo.texto) htmlTelegram(ultimo.texto, bolha);
        else bolha.textContent = "(texto não guardado: aviso anterior a esta versão do painel)";
        raiz.appendChild(bolha);
        if (hist_n(d) > 1) raiz.appendChild(el("div", "dica", "Os anteriores ficam em \u201cAvisos anteriores\u201d, mais abaixo."));
      }
    }

    secao(raiz, "Sala de situação");
    var g = el("div", "grade");
    if (!d.publico) {
      var por = p.ciclo.por_nivel || {};
      g.appendChild(cartao("Pior nível", NOMES[p.ciclo.nivel_max] || "–", (por.perigo || 0) + " perigo · " + (por.alerta || 0) + " alerta · " + (por.atencao || 0) + " atenção", p.ciclo.nivel_max));
    }
    g.appendChild(cartao("Cidade", SINAIS[c.sinal] || "–", "radar " + (vazio(c.radar_dbz_max) ? "–" : c.radar_dbz_max + " dBZ") + " em " + num(c.radar_raio_km) + " km"));
    var maior = (c.pluviometros || [])[0];
    g.appendChild(cartao("Mais chuva (1h)", maior ? num(maior.mm_1h, 1) + " mm" : "–", maior ? maior.nome : ""));
    (c.rios || []).slice(0, 1).forEach(function (r) {
      var n = vazio(r.nivel_m) ? 0 : !vazio(r.transbordamento_m) && r.nivel_m >= r.transbordamento_m ? 3 : !vazio(r.alerta_m) && r.nivel_m >= r.alerta_m ? 2 : !vazio(r.atencao_m) && r.nivel_m >= r.atencao_m ? 1 : 0;
      g.appendChild(cartao(r.nome, vazio(r.nivel_m) ? "–" : num(r.nivel_m, 2) + " m", "atenção " + num(r.atencao_m, 2) + " · alerta " + num(r.alerta_m, 2), n));
    });
    raiz.appendChild(g);
    raiz.appendChild(el("div", "", "")).style.height = "8px";
    montarMapa(raiz, c);
    raiz.appendChild(el("div", "", "")).style.height = "8px";
    previsao(raiz, c);
    if (d.publico) {
      raiz.appendChild(el("div", "dica", "Fontes: Cemaden (pluviômetros e rio), RainViewer e REDEMET/Aeronáutica (radar), Defesa Civil de Juiz de Fora (áreas de risco), Open-Meteo (previsão). Em emergência: Bombeiros 193 · Defesa Civil 199."));
      return;
    }

    // o último aviso já está no topo; os anteriores ficam numa seção fechada
    var anteriores = (d.historico || []).slice(1, 30);
    if (anteriores.length) {
      var det = el("details", "anteriores");
      det.appendChild(el("summary", "", "Avisos anteriores (" + anteriores.length + ")"));
      var ul = el("ul");
      anteriores.forEach(function (a) { ul.appendChild(itemLocal(a, hora(a.em) + " · " + (TIPOS[a.tipo] || a.tipo))); });
      det.appendChild(ul);
      raiz.appendChild(det);
    }

    saudeDetalhada(raiz, d);

    secao(raiz, "Quem usa");
    g = el("div", "grade");
    var u = p.usuarios || {};
    g.appendChild(cartao("Pessoas ativas", u.ativos, (u.inscritos - u.ativos) + " pausadas · " + u.com_local + " com local"));
    g.appendChild(cartao("Locais vigiados", u.locais, u.trajetos + " trajetos"));
    g.appendChild(cartao("Modo detalhado", u.modo_detalhado, "o resto no simples"));
    raiz.appendChild(g);

    secao(raiz, "Nível por local");
    raiz.appendChild(el("div", "dica", "Cada local aparece por um código, sem nome nem endereço. O nome é o do pluviômetro mais perto."));
    ul = el("ul");
    (p.locais || []).forEach(function (l) { ul.appendChild(itemLocal(l)); });
    raiz.appendChild(ul);

    if ((c.pluviometros || []).length) {
      secao(raiz, "Pluviômetros com mais chuva");
      var t = el("table");
      var cab = el("tr");
      ["Estação", "1h", "24h", "72h"].forEach(function (h) { cab.appendChild(el("th", "", h)); });
      t.appendChild(cab);
      c.pluviometros.forEach(function (e) {
        var tr = el("tr");
        [e.nome, num(e.mm_1h, 1), num(e.mm_24h, 1), num(e.mm_72h, 1)].forEach(function (x) { tr.appendChild(el("td", "", x)); });
        t.appendChild(tr);
      });
      raiz.appendChild(t);
    }
  }

  function erro(texto) {
    var raiz = $("conteudo");
    raiz.textContent = "";
    raiz.appendChild(el("div", "erro", texto));
    $("quando").textContent = "";
  }

  function pedir() {
    if (MODO === "publico") return fetch("/sala/dados");
    if (MODO === "web") return fetch("/painel/dados", { credentials: "same-origin" });
    var initData = tg && tg.initData;
    if (!initData) return null;
    return fetch("/painel/dados", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ initData: initData }) });
  }

  function carregar() {
    var pedido = pedir();
    if (!pedido) { erro("Abra este painel pelo bot no Telegram (mande /painel)."); return; }
    pedido
      .then(function (r) { return r.json().then(function (j) { return { status: r.status, j: j }; }); })
      .then(function (r) {
        if (r.status === 403 && r.j.seu_id) { erro("Este painel é só do admin do bot. Seu id: " + r.j.seu_id); return; }
        if (!r.j.ok) { erro(r.j.description || "Não consegui carregar."); return; }
        desenhar(r.j);
        $("atualizar").hidden = false;
      })
      .catch(function () { erro("Não consegui carregar os dados. Recarregue a página (o login pode ter expirado) ou tente de novo."); });
  }
  $("atualizar").addEventListener("click", carregar);
  carregar();
})();
`;
