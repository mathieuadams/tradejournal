// ThinkBack (like thinkorswim's): pick a symbol, a date and a time, see the option chain at that moment, build a position
// (stock / options legs), then watch it evolve day by day to the expiration: each day's close, every leg's price, the P/L.
// Option prices: the contract's real end-of-day bid / ask from Unusual Whales (server /api/thinkback/contract) when it has
// them; else Black-Scholes at that contract's implied vol (from its real price that day when known), else the stock's IV
// that day (Unusual Whales, "IVR:<sym>" series), else the 30-day realized vol x 1.1. Saved trades stay in the workspace.
import { W } from './ctx.js';
import { h, esc, api, toast, money } from './util.js';
import { nyParts } from './chart.js';

const MON = { Jan: 1, Feb: 2, Mar: 3, Apr: 4, May: 5, Jun: 6, Jul: 7, Aug: 8, Sep: 9, Oct: 10, Nov: 11, Dec: 12 };
const T = { sym: null, date: null, time: '10:00', exp: null, n: 8, legs: [], pos: null, day: null, real: new Map(), cache: new Map(), m: null, err: '', busy: false, ivOv: null };
let root = null;

// ---------------------------------------------------------------- time helpers
const dstr = t => { const p = nyParts(t); return `${p.y}-${String(MON[p.mon]).padStart(2, '0')}-${String(p.d).padStart(2, '0')}`; };
function nyEpoch(date, hhmm) {                                   // New York wall time -> epoch seconds
  const [y, mo, d] = date.split('-').map(Number), [hh, mm] = hhmm.split(':').map(Number);
  for (const off of [5, 4]) { const t = Date.UTC(y, mo - 1, d, hh + off, mm) / 1000, p = nyParts(t); if (p.h === hh && p.mi === mm) return t; }
  return Date.UTC(y, mo - 1, d, hh + 5, mm) / 1000;
}
const addDays = (d, n) => { const x = new Date(d + 'T12:00:00Z'); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); };
const yrs = (t, exp) => Math.max(0, (nyEpoch(exp, '16:00') - t) / (365 * 86400));
const todayNy = () => dstr(Date.now() / 1000);

// ---------------------------------------------------------------- Black-Scholes (no rates)
function erf(x) { const s = Math.sign(x); x = Math.abs(x); const t = 1 / (1 + 0.3275911 * x); return s * (1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x)); }
const N = x => 0.5 * (1 + erf(x / Math.SQRT2));
function bs(S, K, Ty, v, call) {
  if (Ty <= 0 || v <= 0) return { p: Math.max(0, call ? S - K : K - S), d: call ? (S > K ? 1 : 0) : (S < K ? -1 : 0) };
  const sq = v * Math.sqrt(Ty), d1 = (Math.log(S / K) + v * v / 2 * Ty) / sq, d2 = d1 - sq;
  return call ? { p: S * N(d1) - K * N(d2), d: N(d1) } : { p: K * N(-d2) - S * N(-d1), d: N(d1) - 1 };
}
function impl(price, S, K, Ty, call) {
  const intr = Math.max(0, call ? S - K : K - S); if (!(price > intr + 1e-4) || Ty <= 0) return null;
  let lo = 0.01, hi = 5; if (bs(S, K, Ty, hi, call).p < price) return null;
  for (let k = 0; k < 50; k++) { const mid = (lo + hi) / 2; if (bs(S, K, Ty, mid, call).p > price) hi = mid; else lo = mid; }
  return (lo + hi) / 2;
}

function expirations(date) {
  const out = new Set(), d0 = new Date(date + 'T12:00:00Z');
  for (let k = 0; k <= 63; k++) { const x = new Date(d0); x.setUTCDate(d0.getUTCDate() + k); if (x.getUTCDay() === 5) out.add(x.toISOString().slice(0, 10)); }
  for (let m = 0; m <= 13; m++) {                                 // monthlies (3rd Friday) out to a year
    const x = new Date(Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth() + m, 1, 12));
    while (x.getUTCDay() !== 5) x.setUTCDate(x.getUTCDate() + 1);
    x.setUTCDate(x.getUTCDate() + 14); out.add(x.toISOString().slice(0, 10));
  }
  return [...out].filter(e => e >= date).sort();
}
const step = S => S < 25 ? 0.5 : S < 200 ? 1 : S < 500 ? 2.5 : 5;
const occ = (sym, exp, call, k) => `${sym}${exp.slice(2, 4)}${exp.slice(5, 7)}${exp.slice(8, 10)}${call ? 'C' : 'P'}${String(Math.round(k * 1000)).padStart(8, '0')}`;
const mult = L => L.type === 'S' ? 1 : 100;
const legName = L => L.type === 'S' ? 'shares' : `${L.exp.slice(5)} ${L.k} ${L.type === 'C' ? 'call' : 'put'}`;

// ---------------------------------------------------------------- data
async function bars(sym, tf, before, limit) {
  const k = `${sym}|${tf}|${before}|${limit}`;
  if (!T.cache.has(k)) T.cache.set(k, api(`bars?symbol=${encodeURIComponent(sym)}&tf=${tf}&limit=${limit}&before=${before}`).then(j => j.bars.map(b => ({ t: b[0], o: b[1], h: b[2], l: b[3], c: b[4] }))).catch(e => { T.cache.delete(k); throw e; }));
  return T.cache.get(k);
}
async function ivSeries(sym) {
  const k = 'iv|' + sym;
  if (!T.cache.has(k)) T.cache.set(k, api(`bars?symbol=IVR:${encodeURIComponent(sym)}&tf=1D&limit=5000`).then(j => { const m = {}; for (const b of j.bars) m[dstr(b[0])] = b[1] / 100; return m; }).catch(() => ({})));
  return T.cache.get(k);
}
async function realRows(o) {
  if (!T.real.has(o)) T.real.set(o, api(`thinkback/contract?occ=${o}`).then(r => r.rows || {}).catch(() => ({})));
  return T.real.get(o);
}
const realMid = r => r && r.bid > 0 && r.ask > 0 ? (r.bid + r.ask) / 2 : r && r.last > 0 ? r.last : null;

// the stock IV on `date`: Unusual Whales, else realized x 1.1 from the daily closes before it
function stockIv(date, ivs, daily) {
  if (T.ivOv) return { iv: T.ivOv / 100, src: 'yours' };
  for (let k = 0; k <= 5; k++) { const v = ivs[addDays(date, -k)]; if (v) return { iv: v, src: 'Unusual Whales' }; }
  const db = daily.filter(x => dstr(x.t) <= date).slice(-31);
  if (db.length > 15) {
    const r = db.slice(1).map((x, k) => Math.log(x.c / db[k].c)), m = r.reduce((a, x) => a + x, 0) / r.length;
    return { iv: Math.max(0.08, Math.sqrt(r.reduce((a, x) => a + (x - m) ** 2, 0) / (r.length - 1) * 252) * 1.1), src: 'realized ×1.1' };
  }
  return { iv: 0.3, src: 'default 30%' };
}

// load the moment: the stock at date + time, the daily closes, the IV
async function loadMoment() {
  const sym = (T.sym || '').toUpperCase().trim(); if (!sym || !T.date) return;
  const seq = T.seq = (T.seq || 0) + 1;                        // only the latest load counts
  T.busy = true; T.err = ''; render();
  try {
    if (T.time < '09:35') T.time = '09:35';                         // inside the session (a midnight / pre-market time: the open)
    if (T.time > '16:00') T.time = '16:00';
    const t = nyEpoch(T.date, T.time);
    const [intra, daily, ivs] = await Promise.all([bars(sym, '5m', t + 300, 200).catch(() => []), bars(sym, '1D', nyEpoch(T.date, '23:59') + 400 * 86400, 900), ivSeries(sym)]);
    if (seq !== T.seq) return;
    let b = intra.filter(x => x.t <= t).at(-1), px = 'intraday';
    if (!b || dstr(b.t) !== T.date) {                                // no 5-minute bars that far back: the day's bar (open / close)
      const d = daily.find(x => dstr(x.t) === T.date);
      if (!d) {
        const dow = new Date(T.date + 'T12:00:00Z').getUTCDay();
        throw new Error(dow === 0 || dow === 6 ? `${T.date} is a weekend.` : !daily.length ? `No ${sym} prices.` : dstr(daily[0].t) > T.date ? `${sym}'s data starts ${dstr(daily[0].t)}.` : `No ${sym} trading on ${T.date} (holiday?).`);
      }
      b = { t, c: T.time <= '12:00' ? d.o : d.c }; px = T.time <= '12:00' ? 'day open' : 'day close';
    }
    const iv = stockIv(T.date, ivs, daily);
    T.m = { sym, t, date: T.date, S: b.c, px, daily, ivs, iv: iv.iv, ivSrc: iv.src };
    const exps = expirations(T.date);
    if (!T.exp || !exps.includes(T.exp)) T.exp = exps.find(e => (Date.parse(e) - Date.parse(T.date)) / 864e5 >= 25) || exps[0];
  } catch (e) { if (seq !== T.seq) return; T.err = e.message; T.m = null; }
  T.busy = false; render();
}

// a leg's price at the moment (entry)
function entryPx(L, m) {
  if (L.type === 'S') return { bid: m.S, ask: m.S, mid: m.S, src: 'stock' };
  const call = L.type === 'C', Ty = yrs(m.t, L.exp), rows = T.real.get(L.occ), day = rows && !(rows instanceof Promise) ? rows[m.date] : null;
  let iv = m.iv, src = 'model';
  const mid = realMid(day);
  if (mid != null && day.und) { const v = impl(mid, day.und, L.k, yrs(nyEpoch(m.date, '16:00'), L.exp), call); if (v) { iv = v; src = 'real IV'; } }
  const p = bs(m.S, L.k, Ty, iv, call).p, sp = day && day.bid > 0 && day.ask > 0 ? (day.ask - day.bid) : Math.max(0.02, p * 0.04);
  return { bid: Math.max(0, p - sp / 2), ask: p + sp / 2, mid: p, src, iv };
}

// the position, day by day: each trading day's close from the entry to the expiration (or today)
function timeline(pos) {
  const m = pos.m, last = pos.legs.filter(L => L.type !== 'S').map(L => L.exp).sort().at(-1) || addDays(m.date, 30);
  const end = [last, todayNy()].sort()[0], days = m.daily.filter(x => { const d = dstr(x.t); return d >= m.date && d <= end; });
  const rows = [{ label: `${m.date} ${T.time}`, date: m.date, S: m.S, legs: pos.legs.map(L => ({ px: L.entry, src: 'entry' })), entry: true }];
  for (const b of days) {
    const date = dstr(b.t), tc = nyEpoch(date, '16:00'), siv = stockIv(date, m.ivs, m.daily).iv;
    rows.push({ label: date, date, S: b.c, legs: pos.legs.map(L => {
      if (L.type === 'S') return { px: b.c, src: 'stock' };
      const call = L.type === 'C';
      if (date >= L.exp) return { px: Math.max(0, call ? b.c - L.k : L.k - b.c), src: 'expired' };
      const r = T.real.get(L.occ), day = r && !(r instanceof Promise) ? r[date] : null, mid = realMid(day);
      if (mid != null) return { px: mid, src: 'real' };
      return { px: bs(b.c, L.k, yrs(tc, L.exp), siv, call).p, src: 'model' };
    }) });
  }
  for (const r of rows) { r.value = pos.legs.reduce((a, L, k) => a + L.qty * mult(L) * r.legs[k].px, 0); r.pnl = r.value - pos.cost; }
  return rows;
}

// ---------------------------------------------------------------- the panel
export function mountThinkback(el) {
  root = el; el.innerHTML = '';
  el.appendChild(h(`<div class="ph"><h3>ThinkBack</h3><span class="dim" style="font-size:11.5px">trade a past moment, watch it to expiration</span><span class="grow"></span><button class="icon-btn x" title="Close">✕</button></div>`));
  el.appendChild(h(`<div class="pbody op" id="tbBody"></div>`));
  el.querySelector('.ph .x').onclick = () => W.openSide('thinkback');
  if (!T.sym) T.sym = W.tab().symbol;
  if (!T.date) { let d = addDays(todayNy(), -30); while ([0, 6].includes(new Date(d + 'T12:00:00Z').getUTCDay())) d = addDays(d, -1); T.date = d; }
  const body = el.querySelector('#tbBody');
  body.onclick = e => {
    const a = e.target.closest('[data-a]'); if (!a) return;
    const d = a.dataset;
    if (d.a === 'load') { readInputs(); T.pos = null; loadMoment(); }
    if (d.a === 'chart') { const tab = W.tab(), S = W.getSeries(tab.symbol, tab.tf), b = S.bars[W.replay != null ? W.replay : S.bars.length - 1]; if (b) { const p = nyParts(b.t); T.sym = tab.symbol; T.date = dstr(b.t); T.time = `${String(p.h).padStart(2, '0')}:${String(p.mi).padStart(2, '0')}`; T.pos = null; loadMoment(); } }
    if (d.a === 'exp') { T.exp = d.v; render(); }
    if (d.a === 'add') addLeg(d.t, +d.k, d.q === 'sell' ? -1 : 1);
    if (d.a === 'stock') addLeg('S', 0, d.q === 'sell' ? -100 : 100);
    if (d.a === 'rm') { T.legs.splice(+d.i, 1); render(); }
    if (d.a === 'flip') { T.legs[+d.i].qty *= -1; render(); }
    if (d.a === 'clear') { T.legs = []; T.pos = null; render(); }
    if (d.a === 'go') analyze();
    if (d.a === 'save') saveTrade();
    if (d.a === 'del') { const s = st(); s.saved = s.saved.filter(p => p.id !== d.id); W.save(); render(); }
    if (d.a === 'reopen') reopen(d.id);
    if (d.a === 'row') { T.day = +d.i; render(); }
  };
  body.onchange = e => {
    const t = e.target;
    if (t.id === 'tbN') { T.n = +t.value; render(); }
    if (t.id === 'tbIv') { T.ivOv = +t.value > 0 ? +t.value : null; if (T.m) loadMoment(); }
    if (t.id === 'tbDay') { T.day = +t.value; render(); }
    if (t.dataset.q != null) { const L = T.legs[+t.dataset.q]; if (L) { L.qty = Math.sign(L.qty) * Math.max(1, Math.abs(Math.round(+t.value || 1))); T.pos = null; render(); } }
  };
  body.oninput = e => {                                          // keep what's typed (a re-render must not undo it)
    const t = e.target;
    if (t.id === 'tbSym') T.sym = t.value.toUpperCase().trim();
    if (t.id === 'tbDate' && t.value) T.date = t.value;
    if (t.id === 'tbTime' && t.value) T.time = t.value;
  };
  body.onkeydown = e => { if (e.key === 'Enter' && ['tbSym', 'tbDate', 'tbTime'].includes(e.target.id)) { readInputs(); T.pos = null; loadMoment(); } };
  render();
  if (T.sym && T.date && !T.m) loadMoment();
}
function readInputs() {
  const q = id => root.querySelector('#' + id);
  T.sym = (q('tbSym').value || '').toUpperCase().trim(); T.date = q('tbDate').value || T.date; T.time = q('tbTime').value || T.time;
  if (T.m && T.m.sym !== T.sym) T.legs = [];
}
function st() { W.state.thinkback = W.state.thinkback || {}; W.state.thinkback.saved = W.state.thinkback.saved || []; return W.state.thinkback; }

function addLeg(type, k, q) {
  const m = T.m; if (!m) return;
  const L = { type, k, exp: type === 'S' ? null : T.exp, qty: q, occ: type === 'S' ? null : occ(m.sym, T.exp, type === 'C', k) };
  T.legs.push(L); T.pos = null;
  if (L.occ) realRows(L.occ).then(r => { T.real.set(L.occ, r); render(); });
  render();
}

async function analyze() {
  const m = T.m; if (!m || !T.legs.length) return;
  T.busy = true; render();
  for (const L of T.legs.filter(L => L.occ)) T.real.set(L.occ, await realRows(L.occ));
  const legs = T.legs.map(L => { const p = entryPx(L, m); return { ...L, entry: L.qty > 0 ? p.ask : p.bid, src: p.src }; });
  const cost = legs.reduce((a, L) => a + L.qty * L.entry * mult(L), 0);
  T.pos = { m, legs, cost }; T.day = null; T.busy = false; render();
}

function saveTrade() {
  if (!T.pos) return;
  const rows = timeline(T.pos), i = T.day ?? rows.length - 1, r = rows[i];
  const s = st();
  s.saved.unshift({ id: 'tb' + Date.now().toString(36), sym: T.pos.m.sym, date: T.pos.m.date, time: T.time, S0: T.pos.m.S, legs: T.pos.legs.map(L => ({ type: L.type, k: L.k, exp: L.exp, qty: L.qty, occ: L.occ, entry: L.entry })),
    cost: T.pos.cost, exitDate: r.date, S1: r.S, pnl: r.pnl });
  s.saved = s.saved.slice(0, 300); W.save(); toast(`Saved: ${T.pos.m.sym} ${T.pos.m.date} → ${r.date} ${money(r.pnl)}`, 'ok'); render();
}
async function reopen(id) {
  const p = st().saved.find(x => x.id === id); if (!p) return;
  T.sym = p.sym; T.date = p.date; T.time = p.time; T.legs = p.legs.map(L => ({ type: L.type, k: L.k, exp: L.exp, qty: L.qty, occ: L.occ }));
  await loadMoment(); if (T.m) { T.exp = T.legs.find(L => L.exp)?.exp || T.exp; await analyze(); }
}

// ---------------------------------------------------------------- drawing
function curve(rows, sel) {
  const W_ = 640, H = 170, ys = rows.map(r => r.pnl), lo = Math.min(0, ...ys), hi = Math.max(0, ...ys);
  const ss = rows.map(r => r.S), sLo = Math.min(...ss), sHi = Math.max(...ss);
  const X = i => 8 + (W_ - 16) * i / Math.max(1, rows.length - 1), Y = v => H - 10 - (v - lo) / ((hi - lo) || 1) * (H - 20), YS = v => H - 10 - (v - sLo) / ((sHi - sLo) || 1) * (H - 20);
  return `<svg viewBox="0 0 ${W_} ${H}" style="width:100%;height:auto"><line x1="0" x2="${W_}" y1="${Y(0)}" y2="${Y(0)}" stroke="#666" stroke-dasharray="3 3"/>
    <polyline fill="none" stroke="#8b95a7" stroke-width="1" stroke-dasharray="4 3" points="${rows.map((r, i) => `${X(i).toFixed(1)},${YS(r.S).toFixed(1)}`).join(' ')}"/>
    <polyline fill="none" stroke="#2962ff" stroke-width="2.2" points="${rows.map((r, i) => `${X(i).toFixed(1)},${Y(r.pnl).toFixed(1)}`).join(' ')}"/>
    ${sel != null ? `<line x1="${X(sel)}" x2="${X(sel)}" y1="0" y2="${H}" stroke="#f0b429"/><circle cx="${X(sel)}" cy="${Y(rows[sel].pnl)}" r="4" fill="#f0b429"/>` : ''}</svg>
    <div class="dim" style="font-size:11px;display:flex;justify-content:space-between"><span>${esc(rows[0].label)}</span><span><b style="color:#2962ff">—</b> P/L · <span style="color:#8b95a7">- -</span> stock (${sLo.toFixed(2)}–${sHi.toFixed(2)})</span><span>${esc(rows.at(-1).label)}</span></div>`;
}

function render() {
  if (!root || !root.isConnected) return;
  const body = root.querySelector('#tbBody'), m = T.m, f2 = v => v == null || !isFinite(v) ? '—' : v.toFixed(2);
  let html = `<div style="display:flex;gap:8px;flex-wrap:wrap;align-items:end;margin-bottom:8px">
      <label class="dim" style="font-size:11px">Symbol<br><input id="tbSym" value="${esc(T.sym || '')}" style="width:80px"></label>
      <label class="dim" style="font-size:11px">Date<br><input id="tbDate" type="date" value="${esc(T.date || '')}" max="${todayNy()}"></label>
      <label class="dim" style="font-size:11px">Time (New York)<br><input id="tbTime" type="time" value="${esc(T.time)}" step="300"></label>
      <button class="btn primary" data-a="load">${T.busy ? 'Loading…' : 'Go'}</button>
      <button class="btn" data-a="chart" title="Use the chart's symbol and its replay bar (or last bar)">From the chart</button>
      <label class="dim" style="font-size:11px">IV override %<br><input id="tbIv" type="number" step="1" value="${T.ivOv ?? ''}" style="width:60px"></label></div>`;
  if (T.err) html += `<div class="loss" style="margin:6px 0">${esc(T.err)}</div>`;
  if (m) {
    const exps = expirations(m.date), Ty = yrs(m.t, T.exp), stp = step(m.S), atm = Math.round(m.S / stp) * stp;
    const ks = Array.from({ length: 2 * T.n + 1 }, (_, k) => +(atm + (k - T.n) * stp).toFixed(2)).filter(k => k > 0);
    const cell = (type, k) => {
      const L = { type, k, exp: T.exp, occ: occ(m.sym, T.exp, type === 'C', k) }, p = entryPx(L, m), d = bs(m.S, k, Ty, m.iv, type === 'C').d;
      return [`<td class="r dim">${d.toFixed(2)}</td>`, `<td class="r"><button class="lnk" data-a="add" data-t="${type}" data-k="${k}" data-q="sell" title="Sell at the bid">${f2(p.bid)}</button></td>`, `<td class="r"><button class="lnk" data-a="add" data-t="${type}" data-k="${k}" data-q="buy" title="Buy at the ask">${f2(p.ask)}</button></td>`];
    };
    html += `<div style="display:flex;gap:16px;align-items:end;margin:4px 0 8px"><div><div class="dim" style="font-size:11px">${esc(m.sym)} · ${esc(m.date)} ${esc(T.time)}${m.px !== 'intraday' ? ` (${esc(m.px)}: no intraday bars that far back)` : ''}</div><b style="font-size:20px">${m.S.toFixed(2)}</b></div>
        <div><div class="dim" style="font-size:11px">IV (${esc(m.ivSrc)})</div><b>${(m.iv * 100).toFixed(1)}%</b></div><span class="grow"></span>
        <label class="dim" style="font-size:11px">Strikes ±<br><input id="tbN" type="number" min="3" max="30" value="${T.n}" style="width:50px"></label>
        <button class="btn" data-a="stock" data-q="buy">+100 sh</button><button class="btn" data-a="stock" data-q="sell">−100 sh</button></div>
      <div style="display:flex;gap:4px;flex-wrap:wrap;margin-bottom:6px">${exps.slice(0, 18).map(e => `<button class="btn ${e === T.exp ? 'primary' : ''}" style="padding:3px 7px;font-size:11.5px" data-a="exp" data-v="${e}">${e.slice(2)} <span class="dim">${Math.round((Date.parse(e) - Date.parse(m.date)) / 864e5)}d</span></button>`).join('')}</div>
      <div style="overflow:auto;max-height:300px"><table class="tbl" style="font-size:12px"><thead><tr><th class="r">Δ</th><th class="r">Call bid</th><th class="r">Call ask</th><th class="r">Strike</th><th class="r">Put bid</th><th class="r">Put ask</th><th class="r">Δ</th></tr></thead><tbody>
      ${ks.map(k => { const c = cell('C', k), p = cell('P', k); return `<tr${k === atm ? ' style="background:rgba(41,98,255,.12)"' : ''}>${c.join('')}<td class="r"><b>${k}</b></td>${p[1]}${p[2]}${p[0]}</tr>`; }).join('')}</tbody></table></div>`;
    if (T.legs.length) {
      const lp = T.legs.map(L => entryPx(L, m)), cost = T.legs.reduce((a, L, k) => a + L.qty * (L.qty > 0 ? lp[k].ask : lp[k].bid) * mult(L), 0);
      html += `<h4 style="margin:12px 0 4px">Position</h4><table class="tbl" style="font-size:12px"><tbody>${T.legs.map((L, k) => `<tr><td><button class="lnk" data-a="flip" data-i="${k}">${L.qty > 0 ? '<span class="gain">BUY</span>' : '<span class="loss">SELL</span>'}</button></td>
          <td><input data-q="${k}" type="number" value="${Math.abs(L.qty)}" style="width:56px"></td><td>${esc(legName(L))}</td><td class="r">${f2(L.qty > 0 ? lp[k].ask : lp[k].bid)}</td><td class="dim">${esc(lp[k].src)}</td><td><button class="lnk" data-a="rm" data-i="${k}">✕</button></td></tr>`).join('')}</tbody></table>
        <div style="display:flex;gap:8px;align-items:center;margin:6px 0"><b>${cost >= 0 ? 'Debit' : 'Credit'} ${money(Math.abs(cost))}</b><span class="grow"></span><button class="btn" data-a="clear">Clear</button>
          <button class="btn primary" data-a="go">${T.pos ? 'Re-run' : 'Enter and follow to expiration'}</button></div>`;
    }
  }
  if (T.pos) {
    const rows = timeline(T.pos), sel = T.day == null || T.day >= rows.length ? rows.length - 1 : T.day, r = rows[sel], P = T.pos;
    const best = rows.reduce((a, x) => x.pnl > a.pnl ? x : a, rows[0]), worst = rows.reduce((a, x) => x.pnl < a.pnl ? x : a, rows[0]);
    html += `<h4 style="margin:14px 0 4px">Day by day · entered ${esc(P.m.date)} ${esc(T.time)} @ ${P.m.S.toFixed(2)} · ${P.cost >= 0 ? 'debit' : 'credit'} ${money(Math.abs(P.cost))}</h4>
      ${curve(rows, sel)}
      <input id="tbDay" type="range" min="0" max="${rows.length - 1}" value="${sel}" style="width:100%">
      <div style="display:flex;gap:16px;flex-wrap:wrap;margin:4px 0 8px">
        <div><div class="dim" style="font-size:11px">On ${esc(r.label)}</div><b>${r.S.toFixed(2)}</b> <span class="dim">stock</span></div>
        <div><div class="dim" style="font-size:11px">P/L</div><b class="${r.pnl >= 0 ? 'gain' : 'loss'}" style="font-size:18px">${money(r.pnl)}</b> <span class="dim">${P.cost ? (r.pnl / Math.abs(P.cost) * 100).toFixed(0) + '%' : ''}</span></div>
        <div><div class="dim" style="font-size:11px">Best</div><span class="gain">${money(best.pnl)}</span> <span class="dim">${esc(best.date)}</span></div>
        <div><div class="dim" style="font-size:11px">Worst</div><span class="loss">${money(worst.pnl)}</span> <span class="dim">${esc(worst.date)}</span></div>
        <span class="grow"></span><button class="btn" data-a="save">Save, closed on ${esc(r.date)}</button></div>
      <div style="overflow:auto;max-height:280px"><table class="tbl" style="font-size:12px"><thead><tr><th>Day</th><th class="r">Stock</th>${P.legs.map(L => `<th class="r">${L.qty > 0 ? '+' : ''}${L.qty} ${esc(legName(L))}</th>`).join('')}<th class="r">Value</th><th class="r">P/L</th></tr></thead><tbody>
      ${rows.map((x, i) => `<tr data-a="row" data-i="${i}" style="cursor:pointer${i === sel ? ';background:rgba(240,180,41,.15)' : ''}"><td>${esc(x.label)}</td><td class="r">${x.S.toFixed(2)}</td>${x.legs.map(l => `<td class="r">${f2(l.px)} <span class="dim" style="font-size:10px">${l.src === 'real' ? 'R' : l.src === 'model' ? 'M' : ''}</span></td>`).join('')}<td class="r">${money(x.value)}</td><td class="r ${x.pnl >= 0 ? 'gain' : 'loss'}">${money(x.pnl)}</td></tr>`).join('')}</tbody></table></div>
      <div class="note">Each day = that day's close. R = the contract's real end-of-day mid (Unusual Whales); M = Black-Scholes at the day's IV. The entry uses the contract's real IV that day when known, at your time's stock price. Exits at the mid.</div>`;
  }
  const s = st();
  if (s.saved.length) {
    const tot = s.saved.reduce((a, p) => a + p.pnl, 0), w = s.saved.filter(p => p.pnl > 0).length;
    html += `<h4 style="margin:14px 0 4px">Saved · ${s.saved.length} · ${Math.round(w / s.saved.length * 100)}% won · <span class="${tot >= 0 ? 'gain' : 'loss'}">${money(tot)}</span></h4><div style="overflow:auto;max-height:200px"><table class="tbl" style="font-size:12px"><tbody>
      ${s.saved.map(p => `<tr><td><button class="lnk" data-a="reopen" data-id="${p.id}"><b>${esc(p.sym)}</b></button></td><td>${esc(p.date)} ${esc(p.time)} → ${esc(p.exitDate)}</td><td class="dim">${p.S0.toFixed(2)} → ${p.S1.toFixed(2)}</td><td>${p.legs.map(L => `${L.qty > 0 ? '+' : ''}${L.qty} ${esc(legName(L))}`).join(', ')}</td><td class="r">${money(p.cost)}</td><td class="r ${p.pnl >= 0 ? 'gain' : 'loss'}">${money(p.pnl)}</td><td><button class="lnk" data-a="del" data-id="${p.id}">✕</button></td></tr>`).join('')}</tbody></table></div>`;
  }
  body.innerHTML = html;
}
