// ThinkBack: trade stock and options at a past moment of the chart (the replay bar, else the last bar) and walk them forward
// with the replay. Option prices: Unusual Whales' real daily bid / ask for the contract on that day when it has it
// (server /api/thinkback/contract), else Black-Scholes at that day's IV (Unusual Whales IV via "IVR:<sym>", else the 30-day
// realized vol x 1.1). Positions are kept in the workspace state.
import { W } from './ctx.js';
import { h, esc, api, toast, money } from './util.js';
import { nyParts } from './chart.js';

const MON = { Jan: 1, Feb: 2, Mar: 3, Apr: 4, May: 5, Jun: 6, Jul: 7, Aug: 8, Sep: 9, Oct: 10, Nov: 11, Dec: 12 };
const T = { exp: null, n: 8, legs: [], sel: null, real: new Map(), busy: false, ivOv: null };
let root = null, timer = null;

// ---------------------------------------------------------------- the moment, the price, the IV
function moment() {
  const tab = W.tab(), S = W.getSeries(tab.symbol, tab.tf), bars = S.bars;
  if (!bars.length) return null;
  const i = W.replay != null ? W.replay : bars.length - 1, b = bars[i];
  const t = Math.min(b.t + S.tfSec, Date.now() / 1000), p = nyParts(b.t);
  return { sym: tab.symbol, i, b, t, S: b.c, date: `${p.y}-${String(MON[p.mon]).padStart(2, '0')}-${String(p.d).padStart(2, '0')}`, live: W.replay == null };
}
const dayBars = sym => { const S = W.getSeries(sym, '1D'); if (!S.bars.length && !S.promise && !S.err) W.loadSeries(sym, '1D').then(render).catch(() => {}); return S.bars; };
const ivBars = sym => { const S = W.getSeries('IVR:' + sym, '1D'); if (!S.bars.length && !S.promise && !S.err) W.loadSeries('IVR:' + sym, '1D').then(render).catch(() => {}); return S.bars; };
const dstr = t => { const p = nyParts(t); return `${p.y}-${String(MON[p.mon]).padStart(2, '0')}-${String(p.d).padStart(2, '0')}`; };

function ivAt(sym, date) {
  if (T.ivOv) return { iv: T.ivOv / 100, src: 'yours' };
  const ib = ivBars(sym);
  for (let k = ib.length - 1; k >= 0; k--) { const d = dstr(ib[k].t); if (d <= date) { if (d >= addDays(date, -5)) return { iv: ib[k].o / 100, src: 'Unusual Whales' }; break; } }
  const db = dayBars(sym).filter(x => dstr(x.t) <= date).slice(-31);
  if (db.length > 15) {
    const r = db.slice(1).map((x, k) => Math.log(x.c / db[k].c)), m = r.reduce((a, x) => a + x, 0) / r.length;
    return { iv: Math.max(0.08, Math.sqrt(r.reduce((a, x) => a + (x - m) ** 2, 0) / (r.length - 1) * 252) * 1.1), src: 'realized ×1.1' };
  }
  return { iv: 0.3, src: 'default 30%' };
}
function addDays(d, n) { const x = new Date(d + 'T12:00:00Z'); x.setUTCDate(x.getUTCDate() + n); return x.toISOString().slice(0, 10); }

// ---------------------------------------------------------------- Black-Scholes (no rates)
const N = x => 0.5 * (1 + erf(x / Math.SQRT2));
function erf(x) { const s = Math.sign(x); x = Math.abs(x); const t = 1 / (1 + 0.3275911 * x); return s * (1 - (((((1.061405429 * t - 1.453152027) * t) + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t * Math.exp(-x * x)); }
function bs(S, K, Ty, v, call) {
  if (Ty <= 0 || v <= 0) return { p: Math.max(0, call ? S - K : K - S), d: call ? (S > K ? 1 : 0) : (S < K ? -1 : 0) };
  const sq = v * Math.sqrt(Ty), d1 = (Math.log(S / K) + v * v / 2 * Ty) / sq, d2 = d1 - sq;
  return call ? { p: S * N(d1) - K * N(d2), d: N(d1) } : { p: K * N(-d2) - S * N(-d1), d: N(d1) - 1 };
}
const expT = (exp, t) => Math.max(0, (Date.parse(exp + 'T20:30:00Z') - t * 1000) / 1000 / (365 * 86400));   // ~16:00 New York

function expirations(date) {
  const out = new Set(), d0 = new Date(date + 'T12:00:00Z');
  for (let k = 0; k < 70; k++) {
    const x = new Date(d0); x.setUTCDate(d0.getUTCDate() + k);
    if (x.getUTCDay() !== 5) continue;
    const s = x.toISOString().slice(0, 10), third = x.getUTCDate() >= 15 && x.getUTCDate() <= 21;
    if (s > date && (k <= 63 || third)) out.add(s);
  }
  for (let m = 1; m <= 13; m++) {                                  // the monthlies (3rd Friday) out to a year
    const x = new Date(Date.UTC(d0.getUTCFullYear(), d0.getUTCMonth() + m, 1, 12));
    while (x.getUTCDay() !== 5) x.setUTCDate(x.getUTCDate() + 1);
    x.setUTCDate(x.getUTCDate() + 14); out.add(x.toISOString().slice(0, 10));
  }
  return [...out].filter(e => e > date).sort();
}
const step = S => S < 25 ? 0.5 : S < 200 ? 1 : S < 500 ? 2.5 : 5;
const occ = (sym, exp, call, k) => `${sym}${exp.slice(2, 4)}${exp.slice(5, 7)}${exp.slice(8, 10)}${call ? 'C' : 'P'}${String(Math.round(k * 1000)).padStart(8, '0')}`;

// ---------------------------------------------------------------- real prices (daily, Unusual Whales)
async function realRows(o) {
  if (T.real.has(o)) return T.real.get(o);
  const p = api(`thinkback/contract?occ=${o}`).then(r => r.rows || {}).catch(() => ({}));
  T.real.set(o, p); const r = await p; T.real.set(o, r); return r;
}
const realNow = (o, date) => { const r = T.real.get(o); return r && !(r instanceof Promise) ? r[date] : null; };

// a leg's price now: {bid, ask, mid, src}
function legPx(L, m, iv) {
  if (L.type === 'S') return { bid: m.S, ask: m.S, mid: m.S, src: 'stock' };
  const call = L.type === 'C', Ty = expT(L.exp, m.t);
  if (m.date > L.exp || Ty <= 0) {                              // expired: settled at the expiry day's close
    const db = dayBars(m.sym), c = (db.filter(x => dstr(x.t) <= L.exp).at(-1) || {}).c ?? m.S, v = Math.max(0, call ? c - L.k : L.k - c);
    return { bid: v, ask: v, mid: v, src: 'expired' };
  }
  const r = realNow(L.occ, m.date);
  if (r && r.bid != null && r.ask != null && r.ask > 0) return { bid: r.bid, ask: r.ask, mid: (r.bid + r.ask) / 2, src: 'real (day)', iv: r.iv };
  const p = bs(m.S, L.k, Ty, iv, call).p, sp = Math.max(0.01, p * 0.03);
  return { bid: Math.max(0, p - sp / 2), ask: p + sp / 2, mid: p, src: 'model' };
}
const mult = L => L.type === 'S' ? 1 : 100;

// ---------------------------------------------------------------- the panel
export function mountThinkback(el) {
  root = el; el.innerHTML = '';
  el.appendChild(h(`<div class="ph"><h3>ThinkBack</h3><span class="dim" id="tbWhen" style="font-size:11.5px"></span><span class="grow"></span><button class="icon-btn x" title="Close">✕</button></div>`));
  el.appendChild(h(`<div class="pbody op" id="tbBody"></div>`));
  el.querySelector('.ph .x').onclick = () => W.openSide('thinkback');
  const body = el.querySelector('#tbBody');
  body.onclick = e => {
    const a = e.target.closest('[data-a]'); if (!a) return;
    const d = a.dataset;
    if (d.a === 'exp') { T.exp = d.v; render(); }
    if (d.a === 'add') addLeg(d.t, +d.k, d.q === 'sell' ? -1 : 1);
    if (d.a === 'stock') addLeg('S', 0, d.q === 'sell' ? -100 : 100);
    if (d.a === 'rm') { T.legs.splice(+d.i, 1); render(); }
    if (d.a === 'flip') { T.legs[+d.i].qty *= -1; render(); }
    if (d.a === 'clear') { T.legs = []; render(); }
    if (d.a === 'open') openPos();
    if (d.a === 'close') closePos(d.id);
    if (d.a === 'del') { const s = st(); s.closed = s.closed.filter(p => p.id !== d.id); W.save(); render(); }
    if (d.a === 'sel') { T.sel = T.sel === d.id ? null : d.id; render(); }
  };
  body.onchange = e => {
    const t = e.target;
    if (t.id === 'tbN') { T.n = +t.value; render(); }
    if (t.id === 'tbIv') { T.ivOv = +t.value > 0 ? +t.value : null; render(); }
    if (t.dataset.q != null) { const L = T.legs[+t.dataset.q]; if (L) { L.qty = Math.sign(L.qty || 1) * Math.max(1, Math.abs(Math.round(+t.value || 1))) * (L.type === 'S' ? 1 : 1); render(); } }
  };
  render();
  clearInterval(timer);
  timer = setInterval(() => { if (!root || !root.isConnected) return clearInterval(timer); if (!document.hidden) render(); }, 5000);
}
W.on('replay', () => { if (root && root.isConnected) render(); });
W.on('tab', () => { if (root && root.isConnected) { T.exp = null; T.legs = []; render(); } });

function st() { W.state.thinkback = W.state.thinkback || { open: [], closed: [] }; return W.state.thinkback; }

function addLeg(type, k, q) {
  const m = moment(); if (!m) return;
  if (type !== 'S' && !T.exp) return;
  const L = { type, k, exp: type === 'S' ? null : T.exp, qty: q, occ: type === 'S' ? null : occ(m.sym, T.exp, type === 'C', k) };
  T.legs.push(L); if (L.occ) realRows(L.occ).then(render);
  render();
}

async function openPos() {
  const m = moment(); if (!m || !T.legs.length) return;
  await Promise.all(T.legs.filter(L => L.occ).map(L => realRows(L.occ)));
  const iv = ivAt(m.sym, m.date).iv;
  const legs = T.legs.map(L => { const p = legPx(L, m, iv); return { ...L, entry: L.qty > 0 ? p.ask : p.bid, src: p.src }; });
  const pos = { id: 'tb' + Date.now().toString(36), sym: m.sym, opened: m.date, openedT: m.t, S0: m.S, iv0: iv, legs, cost: legs.reduce((a, L) => a + L.qty * L.entry * mult(L), 0) };
  st().open.push(pos); W.save(); T.legs = []; T.sel = pos.id;
  toast(`ThinkBack: opened ${legs.length} leg(s) on ${m.sym} @ ${m.date} (${pos.cost >= 0 ? 'debit' : 'credit'} ${money(Math.abs(pos.cost))})`, 'ok');
  render();
}

function mark(pos, m) {
  const iv = ivAt(pos.sym, m.date).iv;
  let val = 0, srcs = new Set();
  const legs = pos.legs.map(L => { const p = legPx(L, m, iv); srcs.add(p.src); const exit = L.qty > 0 ? p.bid : p.ask; val += L.qty * exit * mult(L); return { ...L, now: p.mid, exit, src: p.src }; });
  return { legs, pnl: val - pos.cost, srcs: [...srcs] };
}

function closePos(id) {
  const m = moment(), s = st(), pos = s.open.find(p => p.id === id); if (!m || !pos) return;
  if (m.sym !== pos.sym) return toast(`Open the ${pos.sym} chart to close it (its price comes from the chart)`, 'err');
  if (m.t < pos.openedT) return toast('The replay is before this position was opened', 'err');
  const k = mark(pos, m);
  s.open = s.open.filter(p => p.id !== id);
  s.closed.unshift({ ...pos, closed: m.date, S1: m.S, pnl: k.pnl, exitLegs: k.legs.map(L => ({ type: L.type, k: L.k, exp: L.exp, qty: L.qty, exit: L.exit, src: L.src })) });
  s.closed = s.closed.slice(0, 200); W.save(); render();
}

// P&L at the first expiration (and now) over a price range: the payoff curve
function payoff(legs, m, iv, cost) {
  const opts = legs.filter(L => L.type !== 'S'); if (!legs.length) return '';
  const e0 = opts.length ? opts.map(L => L.exp).sort()[0] : null;
  const lo = m.S * 0.75, hi = m.S * 1.25, n = 80, W_ = 520, H = 150;
  const xs = Array.from({ length: n + 1 }, (_, k) => lo + (hi - lo) * k / n);
  const tE = e0 ? Date.parse(e0 + 'T20:30:00Z') / 1000 : m.t;
  const at = (S, t) => legs.reduce((a, L) => a + L.qty * mult(L) * (L.type === 'S' ? S : bs(S, L.k, expT(L.exp, t), iv, L.type === 'C').p), 0) - cost;
  const yE = xs.map(S => at(S, tE)), yN = xs.map(S => at(S, m.t)), all = yE.concat(yN), y0 = Math.min(0, ...all), y1 = Math.max(0, ...all);
  const X = S => (S - lo) / (hi - lo) * W_, Y = v => H - 8 - (v - y0) / ((y1 - y0) || 1) * (H - 16);
  const pl = ys => xs.map((S, k) => `${X(S).toFixed(1)},${Y(ys[k]).toFixed(1)}`).join(' ');
  return `<svg viewBox="0 0 ${W_} ${H}" style="width:100%;height:auto;background:var(--panel2, transparent)"><line x1="0" x2="${W_}" y1="${Y(0)}" y2="${Y(0)}" stroke="#666" stroke-dasharray="3 3"/>
    <line x1="${X(m.S)}" x2="${X(m.S)}" y1="0" y2="${H}" stroke="#888" stroke-dasharray="2 3"/>
    <polyline fill="none" stroke="#2962ff" stroke-width="2" points="${pl(yE)}"/><polyline fill="none" stroke="#f0b429" stroke-width="1.4" points="${pl(yN)}"/></svg>
    <div class="dim" style="font-size:11px;display:flex;justify-content:space-between"><span>${lo.toFixed(0)}</span><span><b style="color:#2962ff">—</b> at ${esc(e0 || 'now')} · <b style="color:#f0b429">—</b> now · max ${money(Math.max(...yE), 0)} / min ${money(Math.min(...yE), 0)}</span><span>${hi.toFixed(0)}</span></div>`;
}

function render() {
  if (!root || !root.isConnected) return;
  const body = root.querySelector('#tbBody'), m = moment();
  if (!m) { body.innerHTML = '<div class="empty">No bars yet.</div>'; return; }
  const ivr = ivAt(m.sym, m.date), iv = ivr.iv, exps = expirations(m.date);
  if (!T.exp || !exps.includes(T.exp)) T.exp = exps.find(e => (Date.parse(e) - Date.parse(m.date)) / 864e5 >= 25) || exps[0];
  root.querySelector('#tbWhen').textContent = `${m.sym} · ${m.date}${m.live ? ' (live: start a replay to go back)' : ' (replay)'}`;
  const Ty = expT(T.exp, m.t), stp = step(m.S), atm = Math.round(m.S / stp) * stp;
  const ks = Array.from({ length: 2 * T.n + 1 }, (_, k) => +(atm + (k - T.n) * stp).toFixed(2)).filter(k => k > 0);
  const f2 = v => v == null ? '—' : v.toFixed(2);
  const cell = (type, k) => {
    const L = { type, k, exp: T.exp, occ: occ(m.sym, T.exp, type === 'C', k) }, p = legPx(L, m, iv), d = bs(m.S, k, Ty, iv, type === 'C').d;
    return `<td class="r dim">${d.toFixed(2)}</td><td class="r"><button class="lnk" data-a="add" data-t="${type}" data-k="${k}" data-q="sell" title="Sell at the bid">${f2(p.bid)}</button></td><td class="r"><button class="lnk" data-a="add" data-t="${type}" data-k="${k}" data-q="buy" title="Buy at the ask">${f2(p.ask)}</button></td>`;
  };
  let html = `<div style="display:flex;gap:10px;flex-wrap:wrap;align-items:center;margin-bottom:8px">
      <div><div class="dim" style="font-size:11px">${esc(m.sym)} @ ${esc(m.date)}</div><b style="font-size:18px">${m.S.toFixed(2)}</b></div>
      <div><div class="dim" style="font-size:11px">IV (${esc(ivr.src)})</div><b>${(iv * 100).toFixed(1)}%</b></div>
      <label class="dim" style="font-size:11px">IV override %<br><input id="tbIv" type="number" step="1" value="${T.ivOv ?? ''}" style="width:64px"></label>
      <label class="dim" style="font-size:11px">Strikes ±<br><input id="tbN" type="number" min="3" max="30" value="${T.n}" style="width:54px"></label>
      <span class="grow"></span><button class="btn" data-a="stock" data-q="buy">+100 sh</button><button class="btn" data-a="stock" data-q="sell">−100 sh</button></div>
    <div style="display:flex;gap:4px;flex-wrap:wrap;margin-bottom:6px">${exps.slice(0, 16).map(e => `<button class="btn ${e === T.exp ? 'primary' : ''}" style="padding:3px 7px;font-size:11.5px" data-a="exp" data-v="${e}">${e.slice(5)} <span class="dim">${Math.round((Date.parse(e) - Date.parse(m.date)) / 864e5)}d</span></button>`).join('')}</div>
    <div style="overflow:auto;max-height:340px"><table class="tbl" style="font-size:12px"><thead><tr><th class="r">Δ</th><th class="r">Call bid</th><th class="r">Call ask</th><th class="r">Strike</th><th class="r">Put bid</th><th class="r">Put ask</th><th class="r">Δ</th></tr></thead><tbody>
    ${ks.map(k => { const c = cell('C', k), pp = cell('P', k).split('</td>'); return `<tr${k === atm ? ' style="background:rgba(41,98,255,.12)"' : ''}>${c}<td class="r"><b>${k}</b></td>${pp[1]}</td>${pp[2]}</td>${pp[0]}</td></tr>`; }).join('')}</tbody></table></div>
    <div class="note">Click a bid to sell, an ask to buy. Prices: the contract's real bid / ask that day when Unusual Whales has it (marked real), else Black-Scholes at the IV.</div>`;
  if (T.legs.length) {
    const lp = T.legs.map(L => legPx(L, m, iv)), cost = T.legs.reduce((a, L, k) => a + L.qty * (L.qty > 0 ? lp[k].ask : lp[k].bid) * mult(L), 0);
    html += `<h4 style="margin:12px 0 4px">New position</h4><table class="tbl" style="font-size:12px"><tbody>${T.legs.map((L, k) => `<tr><td><button class="lnk" data-a="flip" data-i="${k}">${L.qty > 0 ? '<span class="gain">BUY</span>' : '<span class="loss">SELL</span>'}</button></td>
      <td><input data-q="${k}" type="number" value="${Math.abs(L.qty)}" style="width:56px"></td><td>${L.type === 'S' ? 'shares' : `${esc(L.exp)} ${L.k} ${L.type === 'C' ? 'call' : 'put'}`}</td>
      <td class="r">${f2(L.qty > 0 ? lp[k].ask : lp[k].bid)}</td><td class="dim">${esc(lp[k].src)}</td><td><button class="lnk" data-a="rm" data-i="${k}">✕</button></td></tr>`).join('')}</tbody></table>
      <div style="display:flex;gap:8px;align-items:center;margin:6px 0"><b>${cost >= 0 ? 'Debit' : 'Credit'} ${money(Math.abs(cost))}</b><span class="grow"></span><button class="btn" data-a="clear">Clear</button><button class="btn primary" data-a="open">Open at ${esc(m.date)}</button></div>
      ${payoff(T.legs, m, iv, cost)}`;
  }
  const s = st();
  if (s.open.length) {
    html += `<h4 style="margin:14px 0 4px">Open positions</h4><table class="tbl" style="font-size:12px"><thead><tr><th>Symbol</th><th>Opened</th><th>Legs</th><th class="r">Cost</th><th class="r">P/L now</th><th>Prices</th><th></th></tr></thead><tbody>
      ${s.open.map(p => { const here = p.sym === m.sym && m.t >= p.openedT, k = here ? mark(p, m) : null;
        return `<tr><td><button class="lnk" data-a="sel" data-id="${p.id}"><b>${esc(p.sym)}</b></button></td><td>${esc(p.opened)} @ ${p.S0.toFixed(2)}</td><td>${p.legs.map(L => `${L.qty > 0 ? '+' : ''}${L.qty} ${L.type === 'S' ? 'sh' : `${L.exp.slice(5)} ${L.k}${L.type}`}`).join(', ')}</td>
          <td class="r">${money(p.cost)}</td><td class="r ${k ? (k.pnl >= 0 ? 'gain' : 'loss') : 'dim'}">${k ? money(k.pnl) : here === false && p.sym !== m.sym ? 'open its chart' : 'before entry'}</td><td class="dim">${k ? esc(k.srcs.join(', ')) : ''}</td>
          <td>${k ? `<button class="btn" data-a="close" data-id="${p.id}">Close @ ${esc(m.date)}</button>` : ''}</td></tr>${T.sel === p.id && k ? `<tr><td colspan="7">${payoff(p.legs, m, ivAt(p.sym, m.date).iv, p.cost)}</td></tr>` : ''}`; }).join('')}</tbody></table>`;
  }
  if (s.closed.length) {
    const tot = s.closed.reduce((a, p) => a + p.pnl, 0), w = s.closed.filter(p => p.pnl > 0).length;
    html += `<h4 style="margin:14px 0 4px">Closed · ${s.closed.length} trades · ${Math.round(w / s.closed.length * 100)}% won · <span class="${tot >= 0 ? 'gain' : 'loss'}">${money(tot)}</span></h4><div style="overflow:auto;max-height:220px"><table class="tbl" style="font-size:12px"><tbody>
      ${s.closed.map(p => `<tr><td><b>${esc(p.sym)}</b></td><td>${esc(p.opened)} → ${esc(p.closed)}</td><td class="dim">${p.S0.toFixed(2)} → ${p.S1.toFixed(2)}</td><td>${p.legs.map(L => `${L.qty > 0 ? '+' : ''}${L.qty} ${L.type === 'S' ? 'sh' : `${L.exp.slice(5)} ${L.k}${L.type}`}`).join(', ')}</td><td class="r">${money(p.cost)}</td><td class="r ${p.pnl >= 0 ? 'gain' : 'loss'}">${money(p.pnl)}</td><td><button class="lnk" data-a="del" data-id="${p.id}">✕</button></td></tr>`).join('')}</tbody></table></div>`;
  }
  body.innerHTML = html;
}
