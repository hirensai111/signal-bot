"use strict";
// Signal Bot phone app. Money is always rupees with dollars beneath it; the bots
// count in dollars and Delta India converts at a fixed rate (usd_inr, from the server).

const S = {
  data: null, error: null, fetchedAt: 0,
  range: "1M", posBot: null, histBot: null, tf: "4h",
  candles: {}, ctl: { picked: new Set(), reason: "", out: [], busy: false },
  token: localStorage.getItem("sb_token") || "", remember: !!localStorage.getItem("sb_token"),
};
const app = document.getElementById("app");
const REFRESH_MS = 15000;

// ------------------------------------------------------------------ helpers
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const rate = () => (S.data && S.data.usd_inr) || 85;
const isNum = (v) => typeof v === "number" && isFinite(v);

function groupIN(intStr) {
  if (intStr.length <= 3) return intStr;
  const head = intStr.slice(0, -3).replace(/\B(?=(\d{2})+(?!\d))/g, ",");
  return head + "," + intStr.slice(-3);
}
function signOf(v, sign, fixed, zero) {
  return v < 0 && fixed !== zero ? "−" : sign && v > 0 && fixed !== zero ? "+" : "";
}
function inr(usdValue, sign) {
  if (!isNum(usdValue)) return "—";
  const v = usdValue * rate();
  const a = Math.abs(v);
  const dec = a > 0 && a < 100 ? 2 : 0;
  const fixed = a.toFixed(dec);
  const [i, d] = fixed.split(".");
  return signOf(v, sign, fixed, (0).toFixed(dec)) + "₹" + groupIN(i) + (d ? "." + d : "");
}
function usd(v, sign, price) {
  if (!isNum(v)) return "—";
  const a = Math.abs(v);
  const dec = price && a > 0 && a < 1 ? 4 : 2;
  const body = a.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
  return signOf(v, sign, a.toFixed(dec), (0).toFixed(dec)) + "$" + body;
}
// rupees big, dollars beneath: the one way money is shown
function M(v, o = {}) {
  const t = o.tone === false || !isNum(v) ? "" : o.tone ? o.tone : o.sign ? (v >= 0 ? "up" : "dn") : "";
  return `<span class="m ${o.end ? "end" : ""}"><span class="r ${t}" style="font-size:${o.size || 14}px;font-weight:${o.w || 600}">${inr(v, o.sign)}</span><span class="d" style="font-size:${o.ds || 12}px">${usd(v, o.sign, o.price)}</span></span>`;
}
// inline, for sentences: ₹16,337 ($192.20)
const MI = (v, sign, price) => `<span class="mi">${inr(v, sign)} <i>(${usd(v, sign, price)})</i></span>`;
const pct = (v, sign = true) => (isNum(v) ? (v < 0 ? "−" : sign && v > 0 ? "+" : "") + Math.abs(v).toFixed(2) + "%" : "—");
const rr = (v) => (isNum(v) ? (v < 0 ? "−" : "+") + Math.abs(v).toFixed(2) + "R" : "—");
const tone = (v) => (isNum(v) ? (v >= 0 ? "up" : "dn") : "");

const TZ = { timeZone: "Asia/Kolkata" };
function when(iso, withTime = true) {
  if (!iso) return "—";
  const d = new Date(iso);
  if (isNaN(d)) return "—";
  const day = d.toLocaleDateString("en-GB", { ...TZ, day: "numeric", month: "short" });
  if (!withTime) return day;
  return `${day}, ${d.toLocaleTimeString("en-GB", { ...TZ, hour: "2-digit", minute: "2-digit", hour12: false })}`;
}
const clock = (iso) => (iso ? new Date(iso).toLocaleTimeString("en-GB", { ...TZ, hour: "2-digit", minute: "2-digit", hour12: false }) : "—");

const I = {
  home: '<path d="M4 11l8-7 8 7v9h-5v-6H9v6H4z"/>',
  pos: '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
  hist: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  health: '<path d="M3 12h4l2-6 4 12 2-6h6"/>',
  ctl: '<path d="M12 3v8"/><path d="M6.5 6.5a8 8 0 1 0 11 0"/>',
  back: '<path d="M15 5l-7 7 7 7"/>', go: '<path d="M9 5l7 7-7 7"/>',
  ok: '<circle cx="12" cy="12" r="9"/><path d="M8 12.5l2.8 2.8L16 9.5"/>',
  warn: '<path d="M12 3l10 18H2z"/><path d="M12 10v5"/><path d="M12 18v.5"/>',
  off: '<circle cx="12" cy="12" r="9"/><path d="M9 9l6 6M15 9l-6 6"/>',
  up: '<path d="M6 15l6-6 6 6"/>', down: '<path d="M6 9l6 6 6-6"/>',
  play: '<path d="M8 5.5v13l10.5-6.5z"/>',
};
const icon = (k, cls = "") => `<svg class="i ${cls}" viewBox="0 0 24 24" aria-hidden="true">${I[k]}</svg>`;
const chg = (text, good) => `<span class="chg ${good ? "up" : "dn"}">${icon(good ? "up" : "down")}${text}</span>`;
const status = (text, kind = "ok") => `<span class="st ${kind}">${icon(kind === "ok" ? "ok" : kind === "off" ? "off" : "warn")}${esc(text)}</span>`;

const bots = () => (S.data ? S.data.bots : []);
const bot = (n) => bots().find((b) => b.n === Number(n));
const liveBot = () => bots().find((b) => b.kind === "live");
const liveNo = () => (liveBot() || {}).n;
const num = (n, sm) => `<span class="n ${sm ? "sm" : ""} ${n === liveNo() ? "live" : ""}" aria-label="Bot ${n}">${n}</span>`;
const nums = (ns) => `<span class="ns">${ns.map((n) => num(n, true)).join("")}</span>`;
const kindTag = (k) => (k === "live" ? '<span class="tag live">LIVE</span>' : k === "demo" ? '<span class="tag">DEMO</span>' : '<span class="tag">PAPER</span>');
const sideTag = (s) => `<span class="tag ${s === "Long" ? "long" : "short"}">${esc(s)}</span>`;
function stateKind(b) {
  const st = b.state ? b.state.state : "offline";
  return st === "running" || st === "waiting" ? "ok" : st === "offline" || st === "failed" ? "off" : "bad";
}
const kv = (label, value, extra) => `<div class="kv"><span class="l">${label}</span>${value}${extra ? `<span class="x">${extra}</span>` : ""}</div>`;
const kvText = (label, text, extra) => kv(label, `<span class="v">${text}</span>`, extra);
const sec = (title, inner, right = "") => `<section class="sec"><div class="sec-h"><h2>${title}</h2>${right}</div>${inner}</section>`;
const more = (text, href, attrs = "") => `<a class="more" href="${href}" ${attrs}>${text}${icon("go")}</a>`;

// ------------------------------------------------------------------ chrome
const topbar = (left, right = "") => `<header class="top">${left}<span class="grow"></span>${right}</header>`;
const brand = () => `<span class="brand"><img src="/icon.svg" alt="" width="32" height="32">Signal Bot</span>`;
const back = (title, href, sub) => `<a class="back" href="${href}" aria-label="Back">${icon("back")}</a><h1>${esc(title)}${sub ? `<small>${esc(sub)}</small>` : ""}</h1>`;
const updated = () => `<span class="clock">${S.data ? "Updated " + clock(S.data.generated_at) + " IST" : ""}</span>`;
function nav(active) {
  const items = [["Home", "#/", "home"], ["Positions", "#/positions", "pos"], ["History", "#/history", "hist"], ["Health", "#/health", "health"], ["Control", "#/control", "ctl"]];
  return `<nav class="nav" aria-label="Main"><div>${items
    .map(([n, h, i]) => `<a href="${h}" class="${n === active ? "on" : ""}" ${n === active ? 'aria-current="page"' : ""}>${icon(i)}${n}</a>`)
    .join("")}</div></nav>`;
}
function offlineNote() {
  if (!S.error) return "";
  const age = S.fetchedAt ? ` Showing what it said at ${clock(new Date(S.fetchedAt).toISOString())}.` : "";
  return `<div class="offline" role="status">Can't reach the server right now.${age}</div>`;
}

// ------------------------------------------------------------------ charts
function inrShort(v) {
  const r = v * rate();
  if (Math.abs(r) >= 1e7) return "₹" + (r / 1e7).toFixed(2) + "Cr";
  if (Math.abs(r) >= 1e5) return "₹" + (r / 1e5).toFixed(2) + "L";
  if (Math.abs(r) >= 1e3) return "₹" + (r / 1e3).toFixed(1) + "k";
  return "₹" + r.toFixed(0);
}
const usdShort = (v) => (Math.abs(v) >= 1e4 ? "$" + (v / 1e3).toFixed(1) + "k" : "$" + Math.round(v).toLocaleString("en-US"));

function lineChart(curve, w, h, opts = {}) {
  if (!curve || curve.length < 2) return opts.spark ? "" : `<div class="cmsg">No balance history yet</div>`;
  const xs = curve.map((p) => p[0]), ys = curve.map((p) => p[1]);
  let lo = Math.min(...ys), hi = Math.max(...ys);
  if (hi - lo < 1e-9) { lo -= 1; hi += 1; }
  const padY = (hi - lo) * 0.08; lo -= padY; hi += padY;
  const x0 = xs[0], x1 = xs[xs.length - 1];
  const X = (t) => ((t - x0) / (x1 - x0 || 1)) * w;
  const Y = (v) => 4 + ((hi - v) / (hi - lo)) * (h - 8);
  const pts = curve.map((p) => `${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join(" ");
  const col = ys[ys.length - 1] >= ys[0] ? "#22C58B" : "#FF5A6A";
  if (opts.spark) {
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke="${col}" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round"/></svg>`;
  }
  const ticks = [hi - padY, (hi + lo) / 2, lo + padY];
  const grid = ticks.map((v) => `<path d="M0 ${Y(v).toFixed(1)}H${w}" stroke="#262D38" stroke-dasharray="2 4"/>`).join("");
  const labels = ticks.map((v) => `<text x="${w + 6}" y="${(Y(v) - 1).toFixed(1)}" fill="#EAECEF" font-size="11">${inrShort(v)}</text><text x="${w + 6}" y="${(Y(v) + 12).toFixed(1)}" fill="#9AA4B2" font-size="11">${usdShort(v)}</text>`).join("");
  const short = x1 - x0 < 2 * 864e5;
  const days = [0, 1 / 3, 2 / 3, 1].map((f) => {
    const t = new Date(x0 + (x1 - x0) * f).toISOString();
    const anchor = f === 0 ? "start" : f === 1 ? "end" : "middle";
    return `<text x="${(f * w).toFixed(1)}" y="${h + 16}" text-anchor="${anchor}" fill="#9AA4B2" font-size="11">${esc(short ? clock(t) : when(t, false))}</text>`;
  }).join("");
  const last = curve[curve.length - 1];
  return `<svg viewBox="0 0 ${w + 64} ${h + 22}" role="img" aria-label="Balance from ${esc(inr(ys[0]))} to ${esc(inr(last[1]))}">${grid}<path d="M0,${h} L${pts.replace(/ /g, " L")} L${w},${h}Z" fill="${col}" fill-opacity="0.1"/><polyline points="${pts}" fill="none" stroke="${col}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/><circle cx="${X(last[0]).toFixed(1)}" cy="${Y(last[1]).toFixed(1)}" r="3.5" fill="${col}"/>${labels}${days}</svg>`;
}
function rangeCurve(curve) {
  if (!curve || !curve.length) return curve;
  const span = { "1D": 864e5, "1W": 7 * 864e5, "1M": 30 * 864e5 }[S.range];
  if (!span) return curve;
  const from = curve[curve.length - 1][0] - span;
  const inside = curve.filter((p) => p[0] >= from);
  const before = curve.filter((p) => p[0] < from).pop();
  return before ? [[from, before[1]], ...inside] : inside;
}
function equityBlock(b) {
  const btn = (r) => `<button type="button" data-range="${r}" aria-pressed="${S.range === r}"><span>${r}</span></button>`;
  return `<div class="chart">${lineChart(rangeCurve(b.curve), 300, 150)}<div class="ranges">${["1D", "1W", "1M", "All"].map(btn).join("")}</div></div>`;
}

// ------------------------------------------------------------------ pieces
function balanceHead(b, size, tagline, extra = "") {
  const row = (p, v, word) => (isNum(v) ? `<div>${chg(pct(p), v >= 0)}<span class="${tone(v)}" style="font-weight:600">${inr(v, true)}</span><span class="muted">${usd(v, true)}</span><span class="muted">${word}</span></div>` : "");
  return `<div class="hero"><div class="bal"><h1 style="font-size:${size}px">${inr(b.balance)}</h1>${kindTag(b.kind)}</div>
    <div class="usd">${usd(b.balance)} <span>· ${esc(tagline)}</span></div>
    <div class="chgs">${row(b.today_pct, b.today, "today")}${row(b.total_pct, b.total, "since the start")}${extra}</div></div>`;
}
function stateBanner(b) {
  const st = b.state || {};
  if (st.state === "waiting") return `<div class="banner info">${icon("hist")}<div><b>Waiting to start</b><span>Signed in and checking the account. It takes no trade before ${esc(when(st.since))} IST, then starts on its own.</span></div></div>`;
  if (st.state === "stopped") return `<div class="banner">${icon("warn")}<div><b>Stopped${st.since ? " since " + esc(when(st.since)) : ""}</b><span>${st.reason ? esc(st.reason) + ". " : ""}No new trades until it is restarted. Open trades keep their stops on the exchange.</span></div></div>`;
  if (st.state === "offline") return `<div class="banner">${icon("warn")}<div><b>${esc(b.name)} is not reachable</b><span>The server gets no answer from this bot (${esc(b.error || "no answer")}). Any open trade keeps its stop on the exchange.</span></div></div>`;
  if (["halted", "failed", "degraded"].includes(st.state)) return `<div class="banner">${icon("warn")}<div><b>${esc(st.text)}</b><span>${esc(st.reason || "See Health for details.")}</span></div></div>`;
  return "";
}
const venueName = (v) => ({ delta: "Delta India", binance: "Binance" }[v] || "exchange");
const riskNow = (b) => (b.open || []).reduce((a, p) => a + (isNum(p.risk) ? p.risk : 0), 0);
function posRow(p, who, detail, href) {
  return `<a class="row" href="${href}"><span class="grow"><span class="t">${esc(p.symbol)}${sideTag(p.side)}${who}</span><span class="s">${detail}</span></span><span class="${tone(p.r)}" style="font-size:15px;font-weight:700">${rr(p.r)}</span></a>`;
}
function rangeBar(p) {
  if (!isNum(p.entry) || !isNum(p.stop) || !isNum(p.target)) return "";
  const long = p.side === "Long";
  const lo = Math.min(p.stop, p.target), hi = Math.max(p.stop, p.target);
  const at = (v) => { const f = Math.max(0, Math.min(100, ((v - lo) / (hi - lo || 1)) * 100)); return long ? f : 100 - f; };
  const e = at(p.entry), n = isNum(p.mark) ? at(p.mark) : e;
  const lab = (w, v, cls, al) => `<span class="lab ${al}"><b class="${cls}">${w} ${inr(v)}</b><i>${usd(v, false, true)}</i></span>`;
  return `<div class="rbar"><div class="track"><div class="loss" style="width:${e}%"></div><div class="ent" style="left:${e}%"></div><div class="now" style="left:${n}%"></div></div>
    <div class="labs">${lab("Stop", p.stop, "dn", "")}${lab("Entry", p.entry, "muted", "mid")}${lab("Target", p.target, "up", "end")}</div></div>`;
}
const fmtUnits = (u) => (isNum(u) ? (u >= 100 ? Math.round(u).toLocaleString("en-US") : +u.toPrecision(4)) + " units" : "");
function posCard(b, p) {
  return `<a class="card pcard" href="#/p/${b.n}/${encodeURIComponent(p.id)}">
    <div class="head"><div class="grow"><div class="sym">${esc(p.symbol)}${sideTag(p.side)}</div><div class="who">${num(b.n, true)}${esc(b.name)} · ${fmtUnits(p.units)}</div></div>
      <div style="display:flex;flex-direction:column;align-items:flex-end">${M(p.pnl, { sign: true, size: 18, w: 700, end: true, ds: 13 })}<span class="${tone(p.r)}" style="margin-top:2px;font-size:12px;font-weight:600">${rr(p.r)} · ${pct(p.pct)}</span></div></div>
    <div class="kvs">${kv("Entry price", M(p.entry, { price: true }))}${kv("Price now", M(p.mark, { price: true }))}${kv("Position value", M(p.value))}</div>
    ${rangeBar(p)}
    <div class="prot">${p.protected ? status("Stop and target are on the exchange") : status("Protection: " + (p.protective || "unknown"), "bad")}${icon("go", "muted")}</div></a>`;
}
function meter(label, now, cap, frac, note, hot) {
  const w = Math.max(0, Math.min(100, (isNum(frac) ? frac : 0) * 100));
  return `<div class="meter"><div class="h"><span>${label}</span><b>${now} <span>/ ${cap}</span></b></div><div class="bar"><div class="${hot ? "hot" : ""}" style="width:${w}%"></div></div><p>${note}</p></div>`;
}
const fact = (label, value, cls = "") => `<div class="fact ${cls}"><span>${label}</span><span>${value}</span></div>`;
const factM = (label, v, o = {}) => fact(label, M(v, { end: true, ...o }));

// ------------------------------------------------------------------ screens
function screenHome() {
  const live = liveBot();
  const problems = bots().filter((b) => stateKind(b) !== "ok").length + ((S.data && S.data.alerts) || []).filter((a) => !a.heartbeat).length;
  const head = problems
    ? `<a class="issues wn" href="#/health">${icon("warn")}${problems} ${problems === 1 ? "issue" : "issues"}</a>`
    : `<a class="issues up" href="#/health">${icon("ok")}All OK</a>`;
  let top = "";
  if (live && live.online) {
    const r = riskNow(live), lim = live.limits || {};
    const riskNote = isNum(live.balance) && live.balance ? `${(r / live.balance * 100).toFixed(1)}% of balance${isNum(lim.max_open_risk_pct) ? ", limit " + lim.max_open_risk_pct.toFixed(0) + "%" : ""}` : "";
    top = balanceHead(live, 38, "your real money on Delta India") + stateBanner(live) + equityBlock(live) +
      `<div class="card pad mx kvs">${kv("Open P&amp;L", M(live.open_pnl, { sign: true }))}${kv("At risk in trades", M(r), riskNote)}${kvText("Win rate", isNum(live.stats.win_rate) ? live.stats.win_rate.toFixed(0) + "%" : "—", `${live.stats.wins} of ${live.stats.count} trades`)}</div>`;
  } else if (live) {
    top = stateBanner(live);
  }
  const botRows = bots().map((b) => {
    const st = b.state.state;
    const sub = !b.online || ["stopped", "failed", "halted", "degraded"].includes(st) ? status(b.state.text, stateKind(b))
      : st === "waiting" ? status("Waiting to start") : isNum(b.today_pct) ? chg(pct(b.today_pct), b.today >= 0) : "";
    return `<a class="row botrow" href="#/b/${b.n}" style="min-height:66px">${num(b.n)}<span class="grow"><span class="t">${esc(b.name)}</span><span class="s" style="margin-top:5px;display:flex;align-items:center;gap:6px;flex-wrap:wrap">${kindTag(b.kind)}${sub}</span></span>${b.online ? lineChart(b.curve, 52, 26, { spark: true }) : ""}<span class="botbal">${b.online ? M(b.balance, { size: 15, w: 700, end: true }) : ""}</span></a>`;
  }).join("");
  const groups = {};
  bots().forEach((b) => (b.open || []).forEach((p) => {
    const k = p.symbol.replace(/T$/, "") + "|" + p.side;
    (groups[k] = groups[k] || []).push({ b, p });
  }));
  const keys = Object.keys(groups).sort();
  const total = keys.reduce((a, k) => a + groups[k].length, 0);
  const openRows = keys.length ? keys.map((k) => {
    const g = groups[k], first = g.find((x) => x.b.kind === "live") || g[0];
    const detail = `${first.b.kind === "live" ? "On Live" : esc(first.b.name)}: ${MI(first.p.pnl, true)}`;
    return posRow(first.p, nums(g.map((x) => x.b.n)), detail, `#/p/${first.b.n}/${encodeURIComponent(first.p.id)}`);
  }).join("") : `<div class="empty">No open positions on any bot.</div>`;
  const nd = `<div class="card pad mx" style="display:flex;align-items:center;gap:10px">${icon("hist", "muted")}<span class="muted" style="flex:1;font-size:13px">Next decision when the 4-hour candle closes</span><b style="white-space:nowrap;font-variant-numeric:tabular-nums">${clock(S.data.next_decision)} IST</b></div>`;
  return topbar(brand(), head) + offlineNote() + top +
    sec("Bots", `<div class="list">${botRows}</div>`, `<span class="note">Today · balance</span>`) +
    sec(`Open positions · ${total}`, `<div class="list">${openRows}</div>`, total ? more("See all", "#/positions") : "") + nd + nav("Home");
}

function chipsFor(selected, key, counts, allLabel = "All") {
  const btn = (val, label) => `<button type="button" data-chip="${key}" data-val="${val}" aria-pressed="${String(selected) === String(val)}"><span>${esc(label)}</span></button>`;
  return `<div class="chips">${btn("all", allLabel + (counts ? " · " + counts.all : ""))}${bots().map((b) => btn(b.n, b.name.replace(/\s*[·(].*$/, "") + (counts ? " · " + (counts[b.n] || 0) : ""))).join("")}</div>`;
}

function screenPositions() {
  const counts = { all: 0 };
  bots().forEach((b) => { counts[b.n] = (b.open || []).length; counts.all += counts[b.n]; });
  if (S.posBot === null) S.posBot = liveBot() && counts[liveNo()] ? liveNo() : "all";
  const list = [];
  bots().filter((b) => S.posBot === "all" || b.n === Number(S.posBot)).forEach((b) => (b.open || []).forEach((p) => list.push({ b, p })));
  const sum = (f) => list.reduce((a, x) => a + (isNum(x.p[f]) ? x.p[f] : 0), 0);
  const summary = `<div class="card pad mx kvs" style="margin-top:8px">${kv("Open P&amp;L", M(sum("pnl"), { sign: true }))}${kv("Value in trades", M(sum("value")))}${kv("At risk", M(sum("risk")))}</div>`;
  const cards = list.length ? list.map((x) => posCard(x.b, x.p)).join("") : `<div class="card empty">No open positions${S.posBot === "all" ? "" : " on this bot"}. A bot opens a trade when a coin breaks out on a 4-hour close.</div>`;
  return topbar(`<h1>Positions</h1>`, updated()) + offlineNote() + chipsFor(S.posBot, "pos", counts) + summary + `<div class="sec" style="padding-top:12px;gap:12px">${cards}</div>` + nav("Positions");
}

function candleChart(p, data) {
  if (!data) return `<div class="cmsg">Loading the chart…</div>`;
  if (data.error) return `<div class="cmsg">Chart unavailable right now</div>`;
  const cs = data.candles.slice(-40);
  if (cs.length < 2) return `<div class="cmsg">No candles yet</div>`;
  const W = 358, H = 250, PW = 282;
  const levels = [p.entry, p.stop, p.target, p.mark].filter(isNum);
  let lo = Math.min(...cs.map((c) => c[3]), ...levels), hi = Math.max(...cs.map((c) => c[2]), ...levels);
  const pad = (hi - lo) * 0.06; lo -= pad; hi += pad;
  const Y = (v) => 8 + ((hi - v) / (hi - lo)) * (H - 34);
  const step = PW / cs.length;
  let out = "";
  cs.forEach((c, i) => {
    const [, o, h, l, cl] = c, col = cl >= o ? "#22C58B" : "#FF5A6A", cx = step * i + step / 2;
    const top = Y(Math.max(o, cl)), bot = Y(Math.min(o, cl)), bw = Math.max(3, step * 0.62);
    out += `<path d="M${cx.toFixed(1)} ${Y(h).toFixed(1)}V${Y(l).toFixed(1)}" stroke="${col}" stroke-width="1.2"/><rect x="${(cx - bw / 2).toFixed(1)}" y="${top.toFixed(1)}" width="${bw.toFixed(1)}" height="${Math.max(1.5, bot - top).toFixed(1)}" rx="1" fill="${col}"/>`;
  });
  const lvl = (v, col, text, below, dash = "4 3") => {
    if (!isNum(v)) return "";
    const y = Y(v);
    return `<path d="M0 ${y.toFixed(1)}H${PW}" stroke="${col}" stroke-width="1.2" stroke-dasharray="${dash}"/><rect x="${PW + 2}" y="${(y - 9).toFixed(1)}" width="${W - PW - 2}" height="18" rx="3" fill="${col}"/><text x="${W - 4}" y="${(y + 4).toFixed(1)}" text-anchor="end" font-size="11" font-weight="700" fill="#0B0E11">${esc(inr(v))}</text>${text ? `<text x="4" y="${(below ? y + 14 : y - 5).toFixed(1)}" font-size="11" font-weight="600" fill="${col}" stroke="#0B0E11" stroke-width="3" paint-order="stroke">${text} · ${esc(usd(v, false, true))}</text>` : ""}`;
  };
  const long = p.side === "Long";
  out += lvl(p.target, "#22C58B", "Target", !long) + lvl(p.entry, "#9AA4B2", "Entry", false) + lvl(p.stop, "#FF5A6A", "Stop loss", long) + lvl(p.mark, "#EAECEF", "", false, "1 3");
  [0, Math.floor(cs.length / 2), cs.length - 1].forEach((i, k) => {
    out += `<text x="${(step * i + step / 2).toFixed(1)}" y="${H - 4}" text-anchor="${k === 0 ? "start" : k === 2 ? "end" : "middle"}" font-size="11" fill="#9AA4B2">${esc(when(new Date(cs[i][0] * 1000).toISOString(), false))}</text>`;
  });
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(p.symbol)} candles: entry ${esc(inr(p.entry))}, stop ${esc(inr(p.stop))}, target ${esc(inr(p.target))}">${out}</svg>`;
}

function screenPosition(n, id) {
  const b = bot(n);
  const p = b && (b.open || []).find((x) => x.id === id);
  if (!p) return topbar(back("Position", "#/positions")) + `<div class="card empty mx">This position has closed. You'll find it under History.</div>` + nav("Positions");
  const key = p.symbol + "|" + S.tf;
  if (!(key in S.candles)) loadCandles(p.symbol, S.tf);
  const sign = p.side === "Long" ? 1 : -1;
  const atTarget = isNum(p.target) && isNum(p.entry) ? (p.target - p.entry) * p.units * sign : null;
  const atStop = isNum(p.stop) && isNum(p.entry) ? (p.stop - p.entry) * p.units * sign : null;
  const tfBtn = (t) => `<button type="button" data-tf="${t}" aria-pressed="${S.tf === t}"><span>${t.toUpperCase()}</span></button>`;
  const head = `<div class="dhead"><div class="who">${num(b.n, true)}${esc(b.name)}${sideTag(p.side)}</div>
    <div class="big"><div>${M(p.mark, { size: 34, w: 700, ds: 15, price: true })}<span class="muted" style="display:block;margin-top:2px;font-size:12px">Price now${p.mark_live ? "" : " · last 4-hour close"}</span></div>
    <div style="display:flex;flex-direction:column;align-items:flex-end;padding-top:4px">${M(p.pnl, { sign: true, size: 22, w: 700, end: true, ds: 13 })}<span class="${tone(p.r)}" style="margin-top:2px;font-size:13px;font-weight:600">${rr(p.r)} · ${pct(p.pct)}</span></div></div></div>`;
  const tile = (label, v, good) => `<div class="tile ${good ? "up" : "dn"}"><span class="l">${label}</span>${M(v, { sign: true, size: 18, w: 700, ds: 13 })}</div>`;
  const working = p.protected ? status("Working") : status("Check", "bad");
  const orders = `<div class="list">
    <div class="row"><span class="grow"><span class="t" style="font-size:14px;font-weight:600">Stop loss at ${MI(p.stop, false, true)}</span><span class="s">${esc(p.stop_mode || "fixed")} · closes the trade as a loss</span></span>${working}</div>
    <div class="row"><span class="grow"><span class="t" style="font-size:14px;font-weight:600">Take profit at ${MI(p.target, false, true)}</span><span class="s">Closes the trade as a win</span></span>${working}</div></div>
    <p class="muted" style="margin:0;font-size:12px">Both orders sit on the exchange, so they work even if the bot or the server is down.${p.stop_updated_at ? " Stop last moved " + esc(when(p.stop_updated_at)) + " IST." : ""}</p>`;
  const facts = `<div class="list">${factM("Position value", p.value)}${factM("Entry price", p.entry, { price: true })}${factM("Risk if stopped now", p.risk)}${fact("Size", esc(fmtUnits(p.units)))}${p.time_stop_at ? fact("Closes by itself on", esc(when(p.time_stop_at)) + ", if neither is hit") : ""}</div>`;
  const log = (b.orders || []).filter((o) => o.symbol === p.symbol).slice(0, 8);
  const logHtml = log.length
    ? `<div class="list">${log.map((o) => `<div class="ev"><time>${esc(when(o.at))}</time><span>${esc(String(o.side || "").toUpperCase())} · ${esc(String(o.state || "").replace(/_/g, " "))}${isNum(o.price) ? " at " + MI(o.price, false, true) : ""}${o.reason ? `<span class="muted"> · ${esc(o.reason)}</span>` : ""}</span></div>`).join("")}</div>`
    : `<div class="card empty">No order records for this coin.</div>`;
  return topbar(back(p.symbol, "#/positions", "Perpetual · " + venueName(b.venue)), updated()) + offlineNote() + head +
    `<div style="padding:6px 16px 0"><div class="tf">${tfBtn("1h")}${tfBtn("4h")}${tfBtn("1d")}</div></div><div class="cwrap">${candleChart(p, S.candles[key])}</div>` +
    `<div class="tiles">${tile("If it reaches the target", atTarget, true)}${tile("If it hits the stop", atStop, false)}</div>` +
    sec("Orders protecting this trade", orders) + sec("Details", facts) + sec("Orders the bot sent", logHtml) + nav("Positions");
}

function tradeRow(t) {
  return `<div class="row" style="min-height:58px"><span class="grow"><span class="t">${esc(t.symbol)}${sideTag(t.side)}<span class="${tone(t.r)}" style="font-size:12px;font-weight:600">${rr(t.r)}</span></span><span class="s">${esc(when(t.closed_at))} · ${esc(t.why || "closed")}</span></span>${M(t.pnl, { sign: true, size: 15, w: 700, end: true })}</div>`;
}
function screenHistory() {
  if (S.histBot === null) S.histBot = liveNo() || (bots()[0] || {}).n || "all";
  const trades = [];
  bots().filter((b) => S.histBot === "all" || b.n === Number(S.histBot)).forEach((b) => (b.closed || []).forEach((t) => trades.push(t)));
  trades.sort((a, c) => String(c.closed_at).localeCompare(String(a.closed_at)));
  const wins = trades.filter((t) => t.pnl > 0), losses = trades.filter((t) => t.pnl <= 0);
  const sum = (xs) => xs.reduce((a, t) => a + t.pnl, 0);
  const R = trades.reduce((a, t) => a + (isNum(t.r) ? t.r : 0), 0);
  const fees = trades.reduce((a, t) => a + (t.fees || 0), 0);
  const who = S.histBot === "all" ? "all bots" : esc((bot(S.histBot) || {}).name || "");
  const stats = trades.length ? `<div class="card mx" style="margin-top:8px;padding:14px">
    <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:10px"><div>${M(sum(trades), { sign: true, size: 28, w: 700, ds: 14 })}<span class="muted" style="display:block;margin-top:2px;font-size:12px">Closed trades on ${who}, after fees</span></div>${chg(rr(R), R >= 0)}</div>
    <div style="display:flex;height:8px;margin-top:14px;border-radius:4px;overflow:hidden;gap:2px"><div style="flex:${wins.length} 1 0;background:#22C58B"></div><div style="flex:${losses.length} 1 0;background:#FF5A6A"></div></div>
    <div style="display:flex;justify-content:space-between;margin-top:8px"><span><b class="up" style="display:block;font-size:12px">${wins.length} won</b>${M(sum(wins), { sign: true, size: 13 })}</span><span style="display:flex;flex-direction:column;align-items:flex-end"><b class="dn" style="display:block;font-size:12px">${losses.length} lost</b>${M(sum(losses), { sign: true, size: 13, end: true })}</span></div>
    <div class="kvs" style="margin-top:14px;padding-top:12px;border-top:1px solid #262D38">${kvText("Win rate", (wins.length / trades.length * 100).toFixed(0) + "%", `${wins.length} of ${trades.length}`)}${kv("Average win", M(wins.length ? sum(wins) / wins.length : null, { sign: true }))}${kv("Average loss", M(losses.length ? sum(losses) / losses.length : null, { sign: true }))}${kv("Fees paid", M(fees))}</div></div>` : "";
  const list = trades.length ? `<div class="list">${trades.slice(0, 200).map(tradeRow).join("")}</div>` : `<div class="card empty">No closed trades yet. A trade shows here when it hits its target or its stop.</div>`;
  return topbar(`<h1>History</h1>`, updated()) + offlineNote() + chipsFor(S.histBot, "hist", null, "All bots") + stats + sec(`Closed trades · ${trades.length}`, list) + nav("History");
}

function maxDip(curve) {
  let peak = -Infinity, worst = 0, worstPct = 0;
  (curve || []).forEach(([, v]) => {
    peak = Math.max(peak, v);
    if (peak > 0 && v - peak < worst) { worst = v - peak; worstPct = (v / peak - 1) * 100; }
  });
  return [worst, worstPct];
}
function screenBot(n) {
  const b = bot(n);
  if (!b) return topbar(back("Bot", "#/")) + `<div class="card empty mx">No such bot.</div>` + nav("Home");
  const stopped = b.state && b.state.state === "stopped";
  const action = `<a class="stopbtn ${stopped ? "go" : ""}" href="#/control" data-pick="${b.n}">${stopped ? icon("play") : "<i></i>"}${stopped ? "Restart" : "Stop"}</a>`;
  if (!b.online) return topbar(back(b.name, "#/", "Bot " + b.n), action) + stateBanner(b) + nav("Home");
  const run = `<div>${status(b.state.text, stateKind(b))}<span class="muted">· next decision ${clock(S.data.next_decision)} IST</span></div>`;
  const [dip, dipPct] = maxDip(b.curve);
  const perf = `<div class="card pad mx kvs">${kv("Biggest dip so far", M(dip, { tone: dip < 0 ? "dn" : false }), dip < 0 ? pct(dipPct) + " from the high" : "none yet")}${kv("Started with", M(b.initial))}</div>`;
  const s = b.stats;
  const other = isNum(b.other) && Math.abs(b.other) >= 0.005 ? factM("Funding and other", b.other, { sign: true }) : "";
  const money = `<div class="list">${factM("Started with", b.initial)}${factM("Closed trades, after fees", s.net, { sign: true })}${factM("Open trades right now", b.open_pnl, { sign: true })}${other}${fact("Balance", M(b.balance, { end: true, size: 17, w: 700 }), "total")}</div>
    <p class="muted" style="margin:0;font-size:12px">Fees and GST paid so far: ${MI(s.fees)}. They are already taken out of the closed trades.</p>`;
  const L = b.limits;
  const f0 = (v) => (isNum(v) ? v.toFixed(0) : "—");
  const lim = L ? `<div class="list">
    ${meter("Money at risk in open trades", isNum(L.open_risk_pct) ? L.open_risk_pct.toFixed(1) + "%" : "—", f0(L.max_open_risk_pct) + "%", (L.open_risk_pct || 0) / (L.max_open_risk_pct || 1), `${MI(riskNow(b))} at risk now. No new trade once the limit is reached.`)}
    ${meter("Open positions", L.positions ?? "—", L.max_positions ?? "—", (L.positions || 0) / (L.max_positions || 1), `At most ${L.max_positions ?? "—"} at a time.`)}
    ${L.loss_pause_after ? meter("Losses in a row", L.loss_streak ?? 0, L.loss_pause_after, (L.loss_streak || 0) / L.loss_pause_after, L.loss_pause_until ? `Paused until ${esc(when(L.loss_pause_until))} IST after ${L.loss_pause_after} losses in a row.` : `${L.loss_pause_after} in a row pauses new trades for ${L.loss_pause_hours || 48} hours.`, !!L.loss_pause_until) : ""}
    ${meter("Dip from the highest balance", isNum(L.drawdown_pct) ? L.drawdown_pct.toFixed(1) + "%" : "—", f0(L.drawdown_reduce_pct) + "%", (L.drawdown_pct || 0) / (L.drawdown_reduce_pct || 20), `At ${f0(L.drawdown_reduce_pct)}% the bot halves its risk. At ${f0(L.drawdown_halt_pct)}% it stops opening trades.`)}
    </div>` : `<div class="card empty">This bot doesn't report its account limits.</div>`;
  const opens = (b.open || []).length ? `<div class="list">${b.open.map((p) => posRow(p, "", `P&amp;L ${MI(p.pnl, true)}`, `#/p/${b.n}/${encodeURIComponent(p.id)}`)).join("")}</div>` : `<div class="card empty">No open positions.</div>`;
  const tagline = { live: "real money on Delta India", paper: "paper money, no real trades", demo: "Binance demo account" }[b.kind];
  const lastClosed = (b.closed || []).length ? `<div class="list">${b.closed.slice(0, 3).map(tradeRow).join("")}</div>` : `<div class="card empty">No closed trades yet.</div>`;
  return topbar(back(b.name, "#/", `Bot ${b.n} · ${{ live: "real money", paper: "paper money", demo: "demo account" }[b.kind]}`), action) + offlineNote() + balanceHead(b, 34, tagline, run) + stateBanner(b) + equityBlock(b) + perf +
    sec("Where the balance comes from", money) + sec(`Open positions · ${(b.open || []).length}`, opens) + sec("Safety limits", lim) +
    sec("Last closed trades", lastClosed, (b.closed || []).length > 3 ? more(`See all ${b.closed.length}`, "#/history", `data-hist="${b.n}"`) : "") + nav("Home");
}

function screenHealth() {
  const bad = bots().filter((b) => stateKind(b) !== "ok");
  const alerts = S.data.alerts;
  const firing = (alerts || []).filter((a) => !a.heartbeat); // the heartbeat is proof alerting works, not a problem
  const banner = bad.length || firing.length
    ? `<div class="banner">${icon("warn")}<div><b>${bad.length ? `${bad.length} ${bad.length === 1 ? "bot needs" : "bots need"} a look` : `${firing.length} alert${firing.length === 1 ? "" : "s"} firing`}</b><span>${bad.map((b) => `${esc(b.name)}: ${esc(b.state.text)}.${b.state.reason ? " " + esc(b.state.reason) : ""}`).join(" ") || "See the alerts below."} Open trades keep their stops on the exchange.</span></div></div>`
    : `<div class="banner info">${icon("ok")}<div><b>Everything is working</b><span>Every bot is answering and every check passes.</span></div></div>`;
  const rows = bots().map((b) => {
    const comps = b.components || [];
    const okCount = comps.filter((c) => c.status === "healthy").length;
    const summary = !b.online ? status("Not reachable", "off") : comps.length && okCount === comps.length && stateKind(b) === "ok" ? status(`All ${comps.length} OK`) : status(b.state.text, stateKind(b));
    const checks = comps.map((c) => `<div class="check"><span class="grow"><b>${esc(c.name)}</b><span class="s">${esc(c.detail)}</span></span>${icon(c.status === "healthy" ? "ok" : "warn", c.status === "healthy" ? "up" : "wn")}</div>`).join("");
    return `<details class="bh" ${b.kind === "live" ? "open" : ""}><summary class="row" style="min-height:52px">${num(b.n)}<span class="grow" style="font-size:15px;font-weight:700">${esc(b.name)}</span>${summary}</summary>${checks ? `<div>${checks}</div>` : ""}</details>`;
  }).join("");
  const alertHtml = firing.length
    ? `<div class="list">${firing.map((a) => `<div class="ev"><time>${esc(when(a.since))}</time><span>${esc(a.summary)}${a.bot ? `<span class="muted"> · ${esc(a.bot)}</span>` : ""}</span></div>`).join("")}</div>`
    : `<div class="card empty">${alerts === null ? "Alerts are not connected to this app." : "No alerts firing. The same alerts go to Telegram."}</div>`;
  const audit = [];
  bots().forEach((b) => (b.audit || []).forEach((a) => audit.push({ ...a, bot: b.name })));
  audit.sort((a, c) => String(c.at).localeCompare(String(a.at)));
  const word = (a) => (a === "halt" ? "stopped" : a === "resume" ? "restarted" : String(a || "").replace(/_/g, " "));
  const auditHtml = audit.length
    ? `<div class="list">${audit.slice(0, 15).map((a) => `<div class="ev"><time>${esc(when(a.at))}</time><span>${esc(a.bot)}: ${esc(word(a.action))}${a.succeeded ? "" : " (refused)"}. ${esc(a.reason || "")}</span></div>`).join("")}</div>`
    : `<div class="card empty">No stops or restarts yet.</div>`;
  return topbar(`<h1>Health</h1>`, updated()) + offlineNote() + banner + sec("Every bot", `<div class="list">${rows}</div>`) +
    sec("Alerts firing now", alertHtml) + sec("Stops and restarts", auditHtml) + nav("Health");
}

function screenControl() {
  const C = S.ctl;
  const picks = bots().map((b) => {
    const open = (b.open || []).length;
    const kindText = { live: "Real money", paper: "Paper", demo: "Demo" }[b.kind];
    return `<label class="pick"><input type="checkbox" data-pickbox="${b.n}" ${C.picked.has(b.n) ? "checked" : ""}>${num(b.n)}<span style="flex:1;min-width:0"><b style="display:block;font-size:15px">${esc(b.name)}</b><span class="muted" style="font-size:12px">${kindText} · ${open} open position${open === 1 ? "" : "s"}</span></span>${status(b.state.text, stateKind(b))}</label>`;
  }).join("");
  const any = C.picked.size > 0;
  const names = bots().filter((b) => C.picked.has(b.n)).map((b) => b.name).join(", ");
  const stoppedNow = bots().filter((b) => b.state && b.state.state === "stopped");
  const stopped = stoppedNow.length
    ? `<div class="list">${stoppedNow.map((b) => `<div class="row">${num(b.n)}<span class="grow"><span class="t">${esc(b.name)}</span><span class="s">Since ${esc(when(b.state.since))} IST${b.state.reason ? " · " + esc(b.state.reason) : ""}</span></span></div>`).join("")}</div>`
    : `<div class="card empty">No bot is stopped.</div>`;
  const out = C.out.length ? `<div class="out" role="status">${C.out.map((o) => `<div class="${o.ok ? "up" : "dn"}">${esc(o.text)}</div>`).join("")}</div>` : "";
  const dis = any && !C.busy ? "" : "disabled";
  return topbar(`<h1>Control</h1>`, updated()) + offlineNote() +
    `<p style="margin:16px 16px 0;font-size:14px">Stopping a bot blocks <strong>new</strong> trades. Open trades stay open, and their stops and targets stay on the exchange.</p>` +
    sec("Which bot?", `<div class="list">${picks}</div>`) +
    `<div class="form"><label class="field" for="why">Why? This goes in the bot's log.</label><input id="why" class="input" type="text" maxlength="200" autocomplete="off" placeholder="For example: travelling for two days" value="${esc(C.reason)}">
    <label class="field" for="tok">Operator token</label><input id="tok" class="input" type="password" autocomplete="off" placeholder="OPERATOR_TOKEN from the server's .env" value="${esc(S.token)}">
    <label class="remember"><input id="rem" type="checkbox" ${S.remember ? "checked" : ""}>Remember the token on this phone</label>
    <div class="btns"><button type="button" class="btn stop" data-act="halt" ${dis}><span class="sq"></span>Stop</button><button type="button" class="btn go" data-act="resume" ${dis}>Restart</button></div>
    <p class="small-note">${any ? "Acts on: " + esc(names) : "Tick the bots above first."}</p>${out}</div>` +
    sec("Stopped right now", stopped) +
    (navigator.userAgent.includes("SignalBotApp") ? sec("This app", `<div class="list"><a class="row" href="signalbot-app://settings"><span class="grow"><span class="t">Server address</span><span class="s">Change where the app connects</span></span>${icon("go", "muted")}</a></div>`) : "") +
    nav("Control");
}

// ------------------------------------------------------------------ actions
async function control(action) {
  const C = S.ctl;
  const why = C.reason.trim();
  if (why.length < 3) { C.out = [{ ok: false, text: "Write a reason of at least 3 letters." }]; return render(true); }
  if (!S.token.trim()) { C.out = [{ ok: false, text: "Paste the operator token first." }]; return render(true); }
  const picked = bots().filter((b) => C.picked.has(b.n));
  const names = picked.map((b) => b.name).join(", ");
  const live = picked.some((b) => b.kind === "live");
  const q = action === "halt"
    ? `Stop ${names}? No new trades until restarted.${live ? " This includes the real-money bot." : ""}`
    : `Restart ${names}? ${live ? "The real-money bot will take new trades again." : "They will take new trades again."}`;
  if (!window.confirm(q)) return;
  if (S.remember) localStorage.setItem("sb_token", S.token.trim()); else localStorage.removeItem("sb_token");
  C.busy = true; C.out = []; render(true);
  for (const b of picked) {
    try {
      const r = await fetch(`/api/bots/${b.n}/${action}`, {
        method: "POST",
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + S.token.trim() },
        body: JSON.stringify({ reason: why, confirm: action === "resume" ? "RESUME" : undefined }),
      });
      const body = await r.json().catch(() => ({}));
      const text = r.ok ? `${b.name}: ${action === "halt" ? "stopped" : "restarted"}.` : `${b.name}: ${r.status === 401 ? "the bot refused the token" : r.status === 429 ? "too many wrong tokens, try again in 5 minutes" : body.error || "HTTP " + r.status}.`;
      C.out.push({ ok: r.ok, text });
    } catch (e) {
      C.out.push({ ok: false, text: `${b.name}: no answer from the server.` });
    }
  }
  C.busy = false;
  await refresh(true);
}

async function loadCandles(symbol, tf) {
  const key = symbol + "|" + tf;
  S.candles[key] = null;
  try {
    const r = await fetch(`/api/candles?symbol=${encodeURIComponent(symbol)}&resolution=${tf}`);
    S.candles[key] = r.ok ? await r.json() : { error: true };
  } catch (e) {
    S.candles[key] = { error: true };
  }
  if (location.hash.startsWith("#/p/")) render();
}

async function refresh(force) {
  try {
    const r = await fetch("/api/overview", { cache: "no-store" });
    if (!r.ok) throw new Error("HTTP " + r.status);
    S.data = await r.json();
    S.error = null; S.fetchedAt = Date.now();
  } catch (e) {
    S.error = String(e.message || e);
  }
  render(force);
}

// ------------------------------------------------------------------ router
function render(force) {
  const active = document.activeElement;
  if (!force && active && (active.id === "why" || active.id === "tok")) return; // don't wipe typing
  if (!S.data) {
    app.innerHTML = topbar(brand()) + (S.error ? `<div class="offline">Can't reach the server (${esc(S.error)}). Check that Tailscale is on.</div>` : `<div class="skel"></div><div class="skel"></div>`) + nav("Home");
    return;
  }
  const parts = (location.hash || "#/").slice(2).split("/");
  const screens = {
    positions: screenPositions, history: screenHistory, health: screenHealth, control: screenControl,
    p: () => screenPosition(parts[1], decodeURIComponent(parts[2] || "")), b: () => screenBot(parts[1]),
  };
  const y = window.scrollY;
  app.innerHTML = (screens[parts[0]] || screenHome)();
  window.scrollTo(0, y);
}

app.addEventListener("click", (e) => {
  const t = e.target.closest("[data-range],[data-chip],[data-tf],[data-act],[data-pick],[data-hist]");
  if (!t) return;
  const d = t.dataset;
  if (d.range) { S.range = d.range; render(); }
  else if (d.chip) { const v = d.val === "all" ? "all" : Number(d.val); if (d.chip === "pos") S.posBot = v; else S.histBot = v; render(); }
  else if (d.tf) { S.tf = d.tf; render(); }
  else if (d.act) { control(d.act); }
  else if (d.pick) { S.ctl.picked = new Set([Number(d.pick)]); S.ctl.out = []; }
  else if (d.hist) { S.histBot = Number(d.hist); }
});
app.addEventListener("input", (e) => {
  if (e.target.id === "why") S.ctl.reason = e.target.value;
  if (e.target.id === "tok") S.token = e.target.value;
});
app.addEventListener("change", (e) => {
  const n = e.target.dataset && e.target.dataset.pickbox;
  if (n) { if (e.target.checked) S.ctl.picked.add(Number(n)); else S.ctl.picked.delete(Number(n)); S.ctl.out = []; render(true); }
  if (e.target.id === "rem") { S.remember = e.target.checked; if (!S.remember) localStorage.removeItem("sb_token"); }
});
window.addEventListener("hashchange", () => { window.scrollTo(0, 0); render(true); });
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
setInterval(() => { if (!document.hidden) refresh(); }, REFRESH_MS);
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
refresh();
