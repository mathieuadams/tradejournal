// Options analyzer (own tab, like thinkorswim's Analyze → Risk Profile): the chain on the left, the risk graph on the right.
// - your open legs on the underlying (Charles Schwab, the same trade campaign as the Workspace: cash in / out of every
//   fill counted, so the graph is the WHOLE trade's P&L) + what-if legs added from the chain (click a bid to sell, an
//   ask to buy);
// - the graph: P&L against the underlying's price, at the first expiration (bold), today (T+0) and the date on the
//   slider; every leg valued with Black-Scholes at its own IV (shifted by the IV slider), so a calendar's long leg keeps
//   its time value at the short leg's expiry;
// - max profit / max loss in the range, break-evens, the probability of profit (lognormal, the at-the-money IV), the
//   position's delta / gamma / theta / vega; a crosshair readout.
import { esc, api, money, toast, h, modal, closeModal } from './util.js';
import * as LINK from './link.js';

const qs = new URLSearchParams(location.search);
const ST = (() => { try { return JSON.parse(localStorage.getItem('an-state') || '{}'); } catch { return {}; } })();
const save = () => { try { localStorage.setItem('an-state', JSON.stringify(ST)); } catch { /* private mode */ } };
const A = {
  sym: (qs.get('sym') || ST.sym || 'SPY').toUpperCase(), acct: ST.acct || null, accounts: [], exps: [], kinds: {}, exp: null,
  chains: {}, camp: null, whatIf: ST.whatIf || {}, off: new Set(ST.off || []), dayFrac: ST.dayFrac ?? 0.5, ivShift: 0, range: ST.range || 1,
  strikes: ST.strikes || 14, campWhole: ST.campWhole ?? true, hover: null,
};
const $ = id => document.getElementById(id);
const f2 = v => v == null || !isFinite(v) ? '—' : (+v).toFixed(2);
const sgnMoney = v => (v >= 0 ? '+' : '-') + money(Math.abs(v), 0).replace('-', '');

// ---- math -----------------------------------------------------------------------------------------------------------
const N = x => { const t = 1 / (1 + 0.2316419 * Math.abs(x)), d = 0.3989423 * Math.exp(-x * x / 2), p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274)))); return x > 0 ? 1 - p : p; };
const npdf = x => Math.exp(-x * x / 2) / Math.sqrt(2 * Math.PI);
const R = 0.04;
function bs(S, K, T, iv, call) {
  if (T <= 1e-6 || !iv) { const v = call ? Math.max(0, S - K) : Math.max(0, K - S); return { v, d: call ? (S > K ? 1 : 0) : (S < K ? -1 : 0), g: 0, t: 0, vg: 0 }; }
  const st = iv * Math.sqrt(T), d1 = (Math.log(S / K) + (R + iv * iv / 2) * T) / st, d2 = d1 - st, df = Math.exp(-R * T);
  const v = call ? S * N(d1) - K * df * N(d2) : K * df * N(-d2) - S * N(-d1);
  const t = (-S * npdf(d1) * iv / (2 * Math.sqrt(T)) - (call ? 1 : -1) * R * K * df * N(call ? d2 : -d2)) / 365;
  return { v, d: call ? N(d1) : N(d1) - 1, g: npdf(d1) / (S * st), t, vg: S * npdf(d1) * Math.sqrt(T) / 100 };
}
function impliedVol(price, S, K, T, call) {
  if (!(price > 0) || T <= 0) return null;
  let lo = 0.01, hi = 5;
  for (let k = 0; k < 60; k++) { const m = (lo + hi) / 2; if (bs(S, K, T, m, call).v > price) hi = m; else lo = m; }
  return (lo + hi) / 2;
}
const expT = (exp, at) => Math.max(0, (Date.parse(exp + 'T16:00:00-05:00') - at) / (365 * 86400e3));   // years to 16:00 NY

// ---- data -----------------------------------------------------------------------------------------------------------
function occ(s) {
  const m = /^([A-Z.]+)\s*(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/.exec(String(s || '').replace(/\s+/g, ''));
  return m ? { und: m[1], exp: `20${m[2]}-${m[3]}-${m[4]}`, cp: m[5], k: +m[6] / 1000 } : null;
}
async function loadAccounts() {
  try {
    const j = await api('live'); A.accounts = j.accounts || [];
    if (!A.accounts.some(a => a.id === A.acct)) A.acct = A.accounts[0]?.id || null;
  } catch (e) { A.accounts = []; }
  $('anAcct').innerHTML = A.accounts.length ? A.accounts.map(a => `<option value="${esc(a.id)}" ${a.id === A.acct ? 'selected' : ''}>Schwab ${esc(a.label)}</option>`).join('') : '<option value="">No broker account — what-if only</option>';
}
// the fills counted in the trade: the same selection as the Workspace's Trade campaign panel (shared in its saved state)
const incKey = () => `${A.acct}|${A.sym}`;
function wsState() { try { return JSON.parse(localStorage.getItem('ws-state') || '{}') || {}; } catch { return {}; } }
function savedInc() { return ((wsState().camp) || {})[incKey()] || (ST.inc || {})[incKey()] || null; }
function saveInc(v) {
  ST.inc = ST.inc || {}; if (v) ST.inc[incKey()] = v; else delete ST.inc[incKey()]; save();
  const w = wsState(); w.camp = w.camp || {}; if (v) w.camp[incKey()] = v; else delete w.camp[incKey()];
  try { localStorage.setItem('ws-state', JSON.stringify(w)); } catch { /* full */ }
}
async function loadCampaign() {
  if (!A.acct) { A.camp = null; return; }
  try { A.camp = await api('live/campaign', { account: A.acct, underlying: A.sym, include: savedInc(), days: 365 }); }
  catch (e) { A.camp = { error: e.message }; }
}
async function loadChain(exp, force) {
  const c = A.chains[exp];
  if (c && !force && Date.now() - c.at < 8000) return c;
  const j = await api(`options/chain?symbol=${encodeURIComponent(A.sym)}&exp=${exp}`);
  j.at = Date.now(); j.by = {};
  for (const r of j.rows || []) for (const cp of ['call', 'put']) if (r[cp]) j.by[String(r[cp].symbol).replace(/\s+/g, '')] = { ...r[cp], k: r.strike, cp: cp === 'call' ? 'C' : 'P' };
  A.chains[exp] = j;
  return j;
}
async function loadAll(first) {
  $('anMsg').textContent = 'Loading…';
  try {
    if (first) {
      const r = await api(`options/expirations?symbol=${encodeURIComponent(A.sym)}`);
      A.exps = r.expirations || []; A.kinds = r.kinds || {};
      if (!A.exps.includes(A.exp)) A.exp = A.exps.find(e => A.kinds[e] === 'M') || A.exps[0];
      await loadCampaign();
    }
    const need = new Set([A.exp, ...legs().map(l => l.exp)].filter(Boolean));
    await Promise.all([...need].map(e => loadChain(e, !first).catch(() => null)));
    $('anMsg').textContent = (A.chains[A.exp] || {}).source === 'schwab' ? 'Charles Schwab · live quotes' : 'quotes: ' + ((A.chains[A.exp] || {}).source || '—');
  } catch (e) { $('anMsg').textContent = e.message; }
  render();
}

// every leg in the analysis: the open campaign legs (held) and the what-if legs; qty > 0 long, < 0 short
function legs() {
  const out = [];
  const r = A.camp && A.camp.result;
  if (r) for (const l of r.legs) {
    if (l.status !== 'open' || l.asset !== 'option') continue;
    const o = occ(l.symbol); if (!o) continue;
    out.push({ id: 'h:' + l.symbol, held: true, symbol: l.symbol.replace(/\s+/g, ''), exp: o.exp, cp: o.cp, k: o.k, qty: l.qty, basis: l.openBasis, mark: l.mark });
  }
  for (const [id, w] of Object.entries(A.whatIf)) { if (w.und !== A.sym) continue; out.push({ id, held: false, ...w }); }
  return out;
}
const quote = l => (A.chains[l.exp] || { by: {} }).by[l.symbol];
const spot = () => (A.chains[A.exp] || {}).spot || Object.values(A.chains)[0]?.spot || 0;
function ivOf(l, S) {
  const q = quote(l);
  if (q && q.iv) return q.iv;
  const mid = q ? ((q.bid > 0 && q.ask > 0) ? (q.bid + q.ask) / 2 : q.last) : l.mark;
  return impliedVol(mid, S, l.k, expT(l.exp, Date.now()), l.cp === 'C') || 0.4;
}
const midOf = l => { const q = quote(l); if (!q) return l.mark ?? null; return (q.bid > 0 && q.ask > 0) ? (q.bid + q.ask) / 2 : (q.last || l.mark || 0); };

// the analysis dates: today, the slider's date (between now and the first expiration), the first expiration
function dates() {
  const L = legs().filter(l => !A.off.has(l.id));
  const first = L.map(l => l.exp).sort()[0] || A.exp;
  const now = Date.now(), end = Date.parse(first + 'T16:00:00-05:00');
  return { now, end, mid: now + (end - now) * A.dayFrac, first };
}
// position P&L at price S on date `at` (whole trade: the cash of every counted fill + the open legs' value, or the open
// legs against their cost); greeks summed
function evalAt(S, at, ivMul = 1 + A.ivShift) {
  let pl = 0, d = 0, g = 0, t = 0, vg = 0;
  const S0 = spot();
  for (const l of legs()) {
    if (A.off.has(l.id)) continue;
    const iv = ivOf(l, S0) * ivMul, x = bs(S, l.k, expT(l.exp, at), iv, l.cp === 'C');
    pl += l.qty * x.v * 100; d += l.qty * x.d * 100; g += l.qty * x.g * 100; t += l.qty * x.t * 100; vg += l.qty * x.vg * 100;
    pl += l.held ? (A.campWhole ? 0 : l.basis) : -(l.cost ?? 0) * l.qty * 100;
  }
  if (A.campWhole && A.camp && A.camp.result) pl += legs().some(l => l.held && !A.off.has(l.id)) ? A.camp.result.net : 0;
  return { pl, d, g, t, vg };
}

// ---- rendering -------------------------------------------------------------------------------------------------------
function render() {
  const S = spot(); $('anSpot').innerHTML = S ? `<b>${f2(S)}</b>` : '';
  renderChain(); renderCtl(); draw(); renderLegs();
}

function renderChain() {
  const c = A.chains[A.exp], el = $('anChain');
  const held = new Map(legs().map(l => [l.symbol, l]));
  const exps = A.exps.map(e => `<button class="${e === A.exp ? 'on' : ''} k-${A.kinds[e] || 'W'}" data-exp="${e}"><b>${e.slice(5).replace('-', '/')}</b><span>${Math.max(0, Math.round((Date.parse(e) - Date.now()) / 864e5))}d <i class="ek">${A.kinds[e] === 'M' ? 'M' : A.kinds[e] === 'Q' ? 'Q' : A.kinds[e] === 'EOM' ? 'EOM' : 'W'}</i></span></button>`).join('');
  if (!c) { el.innerHTML = `<div class="op-exps an-exps">${exps}</div><div class="dim" style="padding:12px">Loading the chain…</div>`; return; }
  const S = c.spot, rows = c.rows || [];
  const atm = rows.reduce((b, r, i) => Math.abs(r.strike - S) < Math.abs(rows[b].strike - S) ? i : b, 0);
  const lo = Math.max(0, atm - A.strikes), sub = rows.slice(lo, atm + A.strikes + 1);
  const cell = (q, side, cp) => {
    if (!q) return '<td></td>';
    const v = side === 'bid' ? q.bid : q.ask, h = held.get(String(q.symbol).replace(/\s+/g, ''));
    return `<td class="an-q ${side}${h ? ' held' : ''}" data-sym="${esc(q.symbol)}" data-side="${side}" data-cp="${cp}" title="${side === 'bid' ? 'Sell' : 'Buy'} 1 (what-if)">${f2(v)}</td>`;
  };
  const g = (q, f, d = 2) => q && q[f] != null ? (f === 'iv' ? (q[f] * 100).toFixed(1) + '%' : (+q[f]).toFixed(d)) : '';
  el.innerHTML = `<div class="op-exps an-exps">${exps}</div>
    <div class="an-ch-head"><span>${esc(A.sym)} ${A.exp ? A.exp : ''}</span><span class="dim">Strikes</span><select id="anStrikes">${[6, 10, 14, 20, 30].map(n => `<option ${n === A.strikes ? 'selected' : ''} value="${n}">±${n}</option>`).join('')}</select>
      ${c.em && c.em.em ? `<span class="op-em">EM ±${f2(c.em.em)} (${(c.em.em / S * 100).toFixed(1)}%)</span>` : ''}</div>
    <div class="an-tbl-wrap"><table class="an-tbl"><thead><tr><th colspan="5" class="c">CALLS</th><th></th><th colspan="5" class="c">PUTS</th></tr>
    <tr><th>Δ</th><th>IV</th><th>OI</th><th>Bid</th><th>Ask</th><th class="k">Strike</th><th>Bid</th><th>Ask</th><th>OI</th><th>IV</th><th>Δ</th></tr></thead><tbody>
    ${sub.map(r => {
      const itmC = r.strike < S, itmP = r.strike > S;
      return `<tr class="${r === rows[atm] ? 'atm' : ''}"><td class="${itmC ? 'itm' : ''}">${g(r.call, 'delta')}</td><td class="${itmC ? 'itm' : ''}">${g(r.call, 'iv')}</td><td class="${itmC ? 'itm' : ''} dim">${r.call?.oi ?? ''}</td>${cell(r.call, 'bid', 'C')}${cell(r.call, 'ask', 'C')}
        <td class="k">${r.strike}</td>${cell(r.put, 'bid', 'P')}${cell(r.put, 'ask', 'P')}<td class="${itmP ? 'itm' : ''} dim">${r.put?.oi ?? ''}</td><td class="${itmP ? 'itm' : ''}">${g(r.put, 'iv')}</td><td class="${itmP ? 'itm' : ''}">${g(r.put, 'delta')}</td></tr>`;
    }).join('')}</tbody></table></div>
    <div class="note dim" style="padding:6px 8px">Click a <b>bid</b> to add a short leg, an <b>ask</b> to add a long leg (what-if). Highlighted: contracts in your position.</div>`;
  const tw = el.querySelector('.an-tbl-wrap .atm'); if (tw && !A.scrolled) { tw.scrollIntoView({ block: 'center' }); A.scrolled = true; }
}

function renderCtl() {
  const dt = dates(), md = new Date(dt.mid);
  $('anCtl').innerHTML = `
    <label class="an-c">Date <input type="range" id="anDay" min="0" max="1" step="0.01" value="${A.dayFrac}"><b>${md.toLocaleDateString([], { month: 'short', day: 'numeric' })}</b><span class="dim">(${Math.round((dt.mid - dt.now) / 864e5)}d)</span></label>
    <label class="an-c">IV <input type="range" id="anIv" min="-0.5" max="0.5" step="0.05" value="${A.ivShift}"><b>${A.ivShift >= 0 ? '+' : ''}${Math.round(A.ivShift * 100)}%</b></label>
    <label class="an-c">Range <select id="anRange">${[[0.5, 'Tight'], [1, 'Normal'], [2, 'Wide'], [3.5, 'Very wide']].map(([v, l]) => `<option value="${v}" ${v === A.range ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
    <label class="an-c" title="On: the graph is the whole trade (the cash of every fill counted in the campaign, closed legs included) — off: the open legs against their own cost"><input type="checkbox" id="anWhole" ${A.campWhole ? 'checked' : ''}> Whole trade</label>
    <span class="grow"></span>
    <span class="an-key"><i class="k-exp"></i>At ${dt.first ? dt.first.slice(5).replace('-', '/') : 'expiry'} <i class="k-mid"></i>${md.toLocaleDateString([], { month: 'short', day: 'numeric' })} <i class="k-now"></i>Today</span>`;
}

let geo = null;
function draw() {
  const cv = $('anCv'), box = cv.parentElement.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  cv.width = box.width * dpr; cv.height = box.height * dpr; cv.style.width = box.width + 'px'; cv.style.height = box.height + 'px';
  const g = cv.getContext('2d'); g.setTransform(dpr, 0, 0, dpr, 0, 0);
  const W = box.width, H = box.height, padL = 64, padR = 12, padT = 14, padB = 26;
  g.clearRect(0, 0, W, H);
  const L = legs().filter(l => !A.off.has(l.id)), S0 = spot();
  if (!S0) { g.fillStyle = '#787b86'; g.font = '13px Inter'; g.fillText('No quote yet.', padL, 40); geo = null; renderStats(null); return; }
  if (!L.length) { g.fillStyle = '#787b86'; g.font = '13px Inter'; g.fillText('No legs: your open position on this underlying shows here — or click a bid / ask in the chain to add a what-if leg.', padL, 40); geo = null; renderStats(null); return; }
  // price range: around spot, wide enough for every strike and ~2.5 standard deviations to the first expiry
  const dt = dates(), atmIv = atmIV(), sd = S0 * atmIv * Math.sqrt(Math.max(expT(dt.first, dt.now), 1 / 365));
  const ks = L.map(l => l.k);
  let x0 = Math.min(S0 - 2.5 * sd * A.range, Math.min(...ks) - sd * 0.5 * A.range), x1 = Math.max(S0 + 2.5 * sd * A.range, Math.max(...ks) + sd * 0.5 * A.range);
  x0 = Math.max(0.01, x0);
  const n = 220, xs = Array.from({ length: n }, (_, i) => x0 + (x1 - x0) * i / (n - 1));
  const curves = [['exp', dt.end - 60e3], ['mid', dt.mid], ['now', dt.now]].map(([k, at]) => [k, xs.map(s => evalAt(s, at).pl)]);
  const all = curves.flatMap(c => c[1]);
  let y0 = Math.min(0, ...all), y1 = Math.max(0, ...all); const pad = (y1 - y0) * 0.08 || 50; y0 -= pad; y1 += pad;
  const X = s => padL + (s - x0) / (x1 - x0) * (W - padL - padR), Y = v => padT + (y1 - v) / (y1 - y0) * (H - padT - padB);
  geo = { X, Y, x0, x1, y0, y1, padL, padR, padT, padB, W, H, xs, curves };
  // profit / loss shading under the expiry curve
  const ex = curves[0][1];
  for (let i = 0; i + 1 < n; i++) {
    const v = (ex[i] + ex[i + 1]) / 2; g.fillStyle = v >= 0 ? 'rgba(38,166,154,0.13)' : 'rgba(242,54,69,0.12)';
    g.beginPath(); g.moveTo(X(xs[i]), Y(0)); g.lineTo(X(xs[i]), Y(ex[i])); g.lineTo(X(xs[i + 1]), Y(ex[i + 1])); g.lineTo(X(xs[i + 1]), Y(0)); g.fill();
  }
  // grid + axes
  g.font = '11px JetBrains Mono, monospace'; g.fillStyle = '#787b86'; g.strokeStyle = 'rgba(120,123,134,0.15)'; g.lineWidth = 1;
  const ty = nice(y0, y1, 6); for (const v of ty) { g.beginPath(); g.moveTo(padL, Y(v)); g.lineTo(W - padR, Y(v)); g.stroke(); g.textAlign = 'right'; g.fillText(money(v, 0), padL - 6, Y(v) + 4); }
  const tx = nice(x0, x1, 9); for (const v of tx) { g.beginPath(); g.moveTo(X(v), padT); g.lineTo(X(v), H - padB); g.stroke(); g.textAlign = 'center'; g.fillText(v.toFixed(v < 20 ? 1 : 0), X(v), H - 8); }
  g.strokeStyle = 'rgba(209,212,220,0.5)'; g.beginPath(); g.moveTo(padL, Y(0)); g.lineTo(W - padR, Y(0)); g.stroke();
  // strikes of the legs
  g.setLineDash([2, 4]); g.strokeStyle = 'rgba(120,123,134,0.5)';
  for (const k of new Set(ks)) { g.beginPath(); g.moveTo(X(k), padT); g.lineTo(X(k), H - padB); g.stroke(); }
  // expected move (1 sd to the first expiry) + spot
  g.fillStyle = 'rgba(245,166,35,0.07)'; g.fillRect(X(S0 - sd), padT, X(S0 + sd) - X(S0 - sd), H - padT - padB);
  g.setLineDash([]); g.strokeStyle = '#f5a623'; g.beginPath(); g.moveTo(X(S0), padT); g.lineTo(X(S0), H - padB); g.stroke();
  g.fillStyle = '#f5a623'; g.textAlign = 'left'; g.fillText(`${A.sym} ${f2(S0)}`, X(S0) + 4, padT + 11);
  // the curves
  const style = { exp: ['#2962ff', 2.4, []], mid: ['#e040fb', 1.6, [6, 4]], now: ['#d1d4dc', 1.6, [2, 3]] };
  for (const [k, ys] of curves.slice().reverse()) {
    const [c, w, dash] = style[k]; g.strokeStyle = c; g.lineWidth = w; g.setLineDash(dash); g.beginPath();
    ys.forEach((v, i) => i ? g.lineTo(X(xs[i]), Y(v)) : g.moveTo(X(xs[i]), Y(v))); g.stroke();
  }
  g.setLineDash([]);
  // break-evens at the first expiry
  const be = [];
  for (let i = 0; i + 1 < n; i++) if ((ex[i] < 0) !== (ex[i + 1] < 0)) be.push(xs[i] + (xs[i + 1] - xs[i]) * (-ex[i]) / (ex[i + 1] - ex[i]));
  g.fillStyle = '#2962ff'; for (const b of be) { g.beginPath(); g.arc(X(b), Y(0), 4, 0, 6.3); g.fill(); g.textAlign = 'center'; g.fillText(f2(b), X(b), Y(0) - 8); }
  // crosshair
  if (A.hover != null && A.hover >= x0 && A.hover <= x1) {
    const s = A.hover; g.strokeStyle = 'rgba(209,212,220,0.6)'; g.setLineDash([3, 3]); g.beginPath(); g.moveTo(X(s), padT); g.lineTo(X(s), H - padB); g.stroke(); g.setLineDash([]);
    const vals = [['exp', evalAt(s, dt.end - 60e3).pl], ['mid', evalAt(s, dt.mid).pl], ['now', evalAt(s, dt.now).pl]];
    for (const [k, v] of vals) { g.fillStyle = style[k][0]; g.beginPath(); g.arc(X(s), Y(v), 3.5, 0, 6.3); g.fill(); }
    const tip = $('anTip'); tip.hidden = false;
    tip.innerHTML = `<b>${A.sym} ${f2(s)}</b> <span class="dim">(${((s / S0 - 1) * 100).toFixed(1)}%)</span><br><i class="k-exp"></i>At ${dt.first.slice(5).replace('-', '/')}: <b class="${vals[0][1] >= 0 ? 'up' : 'dn'}">${sgnMoney(vals[0][1])}</b><br><i class="k-mid"></i>${new Date(dt.mid).toLocaleDateString([], { month: 'short', day: 'numeric' })}: <b class="${vals[1][1] >= 0 ? 'up' : 'dn'}">${sgnMoney(vals[1][1])}</b><br><i class="k-now"></i>Today: <b class="${vals[2][1] >= 0 ? 'up' : 'dn'}">${sgnMoney(vals[2][1])}</b>`;
    const tx_ = X(s) + 14; tip.style.left = (tx_ + 190 > W ? X(s) - 200 : tx_) + 'px'; tip.style.top = (padT + 20) + 'px';
  } else $('anTip').hidden = true;
  renderStats({ ex, be, sd, atmIv, xs, dt });
}

function atmIV() {
  const c = A.chains[A.exp] || Object.values(A.chains)[0]; if (!c) return 0.4;
  const S = c.spot, r = (c.rows || []).reduce((b, x) => !b || Math.abs(x.strike - S) < Math.abs(b.strike - S) ? x : b, null);
  const ivs = r ? [r.call?.iv, r.put?.iv].filter(Boolean) : [];
  return (ivs.length ? ivs.reduce((a, b) => a + b, 0) / ivs.length : 0.4) * (1 + A.ivShift);
}
function nice(a, b, k) {
  const span = b - a, step0 = span / k, m = Math.pow(10, Math.floor(Math.log10(step0))), st = [1, 2, 2.5, 5, 10].map(x => x * m).find(x => x >= step0) || step0;
  const out = []; for (let v = Math.ceil(a / st) * st; v <= b; v += st) out.push(+v.toFixed(10)); return out;
}

function renderStats(x) {
  const el = $('anStats'); if (!x) { el.innerHTML = ''; return; }
  const { ex, be, xs, dt } = x, S0 = spot(), now = evalAt(S0, dt.now);
  const mx = Math.max(...ex), mn = Math.min(...ex), m = ex.length;
  // unlimited: the extreme sits at the right edge with the curve still moving that way (a net long / short call); the
  // left edge is bounded at 0 so it never is
  const slopeHi = ex[m - 1] - ex[m - 2];
  const upUnl = ex[m - 1] === mx && slopeHi > 0.5, upUnlLo = false, dnUnl = ex[m - 1] === mn && slopeHi < -0.5;
  // probability of profit at the first expiry: lognormal from spot with the at-the-money IV
  const T = Math.max(expT(dt.first, dt.now), 1e-4), sig = x.atmIv * Math.sqrt(T), mu = Math.log(S0) + (R - x.atmIv * x.atmIv / 2) * T;
  let pop = 0; const cdf = s => N((Math.log(s) - mu) / sig);
  for (let i = 0; i + 1 < xs.length; i++) if ((ex[i] + ex[i + 1]) / 2 > 0) pop += cdf(xs[i + 1]) - cdf(xs[i]);
  if (ex[0] > 0) pop += cdf(xs[0]); if (ex[ex.length - 1] > 0) pop += 1 - cdf(xs[xs.length - 1]);
  const r = A.camp && A.camp.result;
  const t = (k, v, cls = '', tip = '') => `<div class="cp-tile" title="${esc(tip)}"><div class="k">${k}</div><div class="v ${cls}">${v}</div></div>`;
  el.innerHTML = `<div class="cp-tiles an-tiles">
    ${t('P&L now', sgnMoney(now.pl), now.pl >= 0 ? 'up' : 'dn', A.campWhole ? 'The whole trade: every counted fill + the open legs at their model value now' : 'The open legs against their cost')}
    ${t(`Max profit (at ${dt.first.slice(5).replace('-', '/')})`, upUnl || upUnlLo ? 'Unlimited' : sgnMoney(mx), 'up', 'In the price range shown')}
    ${t(`Max loss (at ${dt.first.slice(5).replace('-', '/')})`, dnUnl ? 'Unlimited' : sgnMoney(mn), 'dn', 'In the price range shown')}
    ${t('Break-even', be.length ? be.map(f2).join(' · ') : '—')}
    ${t('Prob. of profit', (pop * 100).toFixed(0) + '%', '', `At ${dt.first}: lognormal from ${f2(S0)} with IV ${(x.atmIv * 100).toFixed(1)}%`)}
    ${t('Δ delta', now.d.toFixed(0) + ' sh', '', 'Position delta in shares')}${t('Γ gamma', now.g.toFixed(1))}${t('Θ theta / day', sgnMoney(now.t), now.t >= 0 ? 'up' : 'dn')}${t('Vega / 1 vol', sgnMoney(now.vg))}
    ${r && A.campWhole ? t('Put in / taken out', `${money(r.paid, 0)} / ${money(r.received, 0)}`, '', 'Cash of every fill counted in the campaign') : ''}
  </div>`;
}

function renderLegs() {
  const L = legs(), S0 = spot(), el = $('anLegs');
  const r = A.camp && A.camp.result;
  const rows = L.map(l => {
    const q = quote(l), mid = midOf(l), iv = ivOf(l, S0), x = bs(S0, l.k, expT(l.exp, Date.now()), iv, l.cp === 'C');
    const cost = l.held ? -l.basis / (l.qty * 100) : l.cost;
    const pl = mid != null ? (l.held ? l.qty * mid * 100 + l.basis : (mid - l.cost) * l.qty * 100) : null;
    return `<tr class="${A.off.has(l.id) ? 'off' : ''}"><td><input type="checkbox" data-on="${esc(l.id)}" ${A.off.has(l.id) ? '' : 'checked'} title="Include in the graph"></td>
      <td>${l.held ? '<span class="tag">HELD</span>' : '<span class="tag wi">WHAT-IF</span>'}</td>
      <td>${l.held ? `<b class="${l.qty > 0 ? 'up' : 'dn'}">${l.qty > 0 ? '+' : ''}${l.qty}</b>` : `<input class="an-qty" data-qty="${esc(l.id)}" type="number" step="1" value="${l.qty}">`}</td>
      <td class="mono">${esc(l.exp.slice(5).replace('-', '/'))} ${l.k}${l.cp}</td>
      <td>${f2(cost)}</td><td>${q ? `${f2(q.bid)} / ${f2(q.ask)}` : f2(mid)}</td><td>${(iv * 100).toFixed(1)}%</td>
      <td>${(x.d * 100 * l.qty).toFixed(0)}</td><td>${(x.t * 100 * l.qty).toFixed(2)}</td><td>${(x.vg * 100 * l.qty).toFixed(2)}</td>
      <td class="${pl >= 0 ? 'up' : 'dn'}">${pl == null ? '—' : sgnMoney(pl)}</td>
      <td class="an-act">${l.held ? `<button class="btn sm" data-trade="${esc(l.symbol)}" data-side="${l.qty > 0 ? 'sell' : 'buy'}" data-qty="${Math.abs(l.qty)}" title="Close this leg (order ticket)">Close</button><button class="btn sm" data-trade="${esc(l.symbol)}" data-side="${l.qty > 0 ? 'buy' : 'sell'}" data-qty="1" title="Add to this leg">Add</button>`
        : `<button class="btn sm primary" data-trade="${esc(l.symbol)}" data-side="${l.qty > 0 ? 'buy' : 'sell'}" data-qty="${Math.abs(l.qty)}" data-wi="${esc(l.id)}" title="Send this leg to Schwab (order ticket)">Send</button><button class="btn sm" data-rm="${esc(l.id)}" title="Remove">×</button>`}</td></tr>`;
  }).join('');
  el.innerHTML = `<div class="tree-sec" style="display:flex;align-items:center;gap:8px">Legs${A.camp && A.camp.error ? ` <span class="dn" style="font-weight:400">· positions: ${esc(A.camp.error)}</span>` : ''}<span class="grow"></span>
      ${Object.values(A.whatIf).some(w => w.und === A.sym) ? '<button class="btn sm" id="anClear">Clear what-if legs</button>' : ''}
      ${r && r.realized ? `<span class="dim" style="font-weight:400">Realized on closed legs: <b class="${r.realized >= 0 ? 'up' : 'dn'}">${sgnMoney(r.realized)}</b></span>` : ''}</div>
    <table class="tbl an-legtbl"><tr><th></th><th></th><th>Qty</th><th>Contract</th><th>Cost</th><th>Bid / Ask</th><th>IV</th><th>Δ</th><th>Θ/day</th><th>Vega</th><th>P&L open</th><th></th></tr>${rows || '<tr><td colspan="12" class="dim">No legs yet.</td></tr>'}</table>
    ${campHtml()}`;
}

// the trade campaign: every leg (closed ones with what they made) and the fills counted, ticked like the Workspace panel
const occLabel = s => { const o = occ(s); return o ? `${o.exp.slice(5, 7)}/${o.exp.slice(8)}/${o.exp.slice(2, 4)} ${o.k}${o.cp}` : s; };
function campHtml() {
  const d = A.camp; if (!d || d.error || !d.result) return '';
  const r = d.result, inc = new Set(d.include || []);
  const sg = v => (v > 0 ? '+' : '') + money(v, 0);
  return `<div class="tree-sec" style="display:flex;align-items:center;gap:8px;margin-top:14px">Trade campaign · ${esc(A.sym)}<span class="grow"></span>
      <span class="dim" style="font-weight:400">Put in ${money(r.paid, 0)} · taken out ${money(r.received, 0)} · ${r.riskFree ? `<b class="up">risk-free, ${money(r.lockedIn, 0)} locked in</b>` : `still at risk <b>${money(r.atRisk, 0)}</b>`} · whole trade now <b class="${r.pnl >= 0 ? 'up' : 'dn'}">${sg(r.pnl)}</b></span>
      <button class="btn sm" id="anDefFills" title="Back to: every fill since the first open leg was bought">Default fills</button></div>
    <table class="tbl an-legtbl"><tr><th class="l">Leg</th><th>Status</th><th>Qty</th><th>Cash in / out</th><th>Realized</th><th>Mark</th><th>Value</th><th></th></tr>
    ${r.legs.map(l => `<tr><td class="l mono">${esc(l.asset === 'option' ? occLabel(l.symbol) : l.symbol)}</td><td>${l.status}</td><td class="${l.qty > 0 ? 'up' : l.qty < 0 ? 'dn' : ''}">${l.qty || '—'}</td>
      <td class="${l.cash >= 0 ? 'up' : 'dn'}">${sg(l.cash)}</td><td class="${l.realized > 0 ? 'up' : l.realized < 0 ? 'dn' : ''}">${l.realized ? sg(l.realized) : '—'}</td><td>${f2(l.mark)}</td><td>${l.qty ? money(l.value, 0) : '—'}</td>
      <td class="an-act">${l.asset === 'option' ? (l.status === 'open' ? `<button class="btn sm" data-trade="${esc(l.symbol)}" data-side="${l.qty > 0 ? 'sell' : 'buy'}" data-qty="${Math.abs(l.qty)}">Close</button>` : `<button class="btn sm" data-trade="${esc(l.symbol)}" data-side="sell" data-qty="1" title="Open this contract again">Trade</button>`) : ''}</td></tr>`).join('')}</table>
    <div class="dim" style="margin:8px 0 3px">Fills — tick the ones that belong to this trade (${inc.size} of ${d.fills.length}) · the same selection as the Workspace</div>
    <table class="tbl an-legtbl"><tr><th class="l">✓</th><th class="l">Date</th><th class="l">Action</th><th class="l">Contract</th><th>Qty</th><th>Price</th><th>Cash</th></tr>
    ${d.fills.slice().reverse().map(f => { const opt = f.asset === 'option', buy = f.qty > 0, act = opt ? (buy ? (f.effect === 'closing' ? 'BTC' : 'BTO') : (f.effect === 'closing' ? 'STC' : 'STO')) : (buy ? 'BUY' : 'SELL');
      return `<tr class="${inc.has(f.id) ? '' : 'off'}"><td class="l"><input type="checkbox" data-f="${esc(f.id)}" ${inc.has(f.id) ? 'checked' : ''}></td><td class="l">${esc((f.t || '').slice(0, 10))}</td><td class="l">${act}</td><td class="l mono">${esc(opt ? occLabel(f.symbol) : f.symbol)}</td><td>${Math.abs(f.qty)}</td><td>${f2(f.price)}</td><td class="${f.cash >= 0 ? 'up' : 'dn'}">${sg(f.cash)}</td></tr>`; }).join('')}</table>`;
}

// ---- the order ticket (Charles Schwab, real money) ----------------------------------------------------------------------
function heldQty(sym) {
  const a = A.accounts.find(x => x.id === A.acct), k = String(sym).replace(/\s+/g, '');
  const p = a && (a.positions || []).find(x => String(x.symbol).replace(/\s+/g, '') === k);
  return p ? p.qty : 0;
}
// the same ticket as the Workspace's option panel (look, order types, bid / mid / ask, Day / GTC, cost, break-even,
// max loss / gain, Δ exposure, order + Flatten side by side)
const OT = [['LIMIT', 'Limit'], ['MARKET', 'Market'], ['STOP', 'Stop'], ['STOP_LIMIT', 'Stop limit']];
function ticket(sym, side, qty, wiId) {
  if (!A.acct) { toast('No Schwab account connected.', 'err'); return; }
  const o = occ(sym); if (!o) return;
  const key = String(sym).replace(/\s+/g, '');
  const q0 = () => (A.chains[o.exp] || { by: {} }).by[key] || {};
  if (!A.chains[o.exp]) loadChain(o.exp).then(() => paint()).catch(() => {});
  const mid = q => (q.bid > 0 && q.ask > 0) ? (q.bid + q.ask) / 2 : (q.last || 0);
  const T = { side, qty, type: 'LIMIT', dur: 'DAY', limit: +((side === 'buy' ? q0().ask : q0().bid) || mid(q0()) || 0).toFixed(2), stop: null };
  const el = h('<div class="op an-ticket"><div class="op-ticket"></div></div>'), box = el.firstElementChild;   // .op: the Workspace panel's styles
  const call = o.cp === 'C', expL = new Date(o.exp + 'T12:00:00').toLocaleDateString([], { month: 'short', day: 'numeric' });
  const paint = () => {
    const l = q0(), held = heldQty(sym), buy = T.side === 'buy', t = T.type, lim = t === 'LIMIT' || t === 'STOP_LIMIT', stp = t === 'STOP' || t === 'STOP_LIMIT';
    const a = A.accounts.find(x => x.id === A.acct);
    T.ins = buy ? (held < 0 ? 'BUY_TO_CLOSE' : 'BUY_TO_OPEN') : (held > 0 ? 'SELL_TO_CLOSE' : 'SELL_TO_OPEN');
    const px = t === 'MARKET' ? (buy ? l.ask : l.bid) : t === 'STOP' ? +T.stop || 0 : +T.limit || 0;
    const cost = (px || 0) * 100 * T.qty, be = call ? o.k + (px || 0) : o.k - (px || 0);
    const what = t === 'MARKET' ? 'at market' : t === 'LIMIT' ? `@ ${f2(T.limit)} limit` : t === 'STOP' ? `stop ${f2(T.stop)}` : `stop ${f2(T.stop)} limit ${f2(T.limit)}`;
    box.innerHTML = `<div class="op-thd"><b>${esc(A.sym)} ${expL} ${o.k} ${call ? 'Call' : 'Put'}</b><span class="dim mono">${esc(key)}</span><span class="grow"></span><button class="icon-btn" data-a="x">✕</button></div>
      <div class="op-q dim">Bid <b>${f2(l.bid)}</b> · Mid <b>${f2(mid(l))}</b> · Ask <b>${f2(l.ask)}</b> · Last ${f2(l.last)} · IV ${l.iv ? (l.iv * 100).toFixed(1) + '%' : '—'} · Δ ${l.delta != null ? (+l.delta).toFixed(2) : '—'} · Θ ${f2(l.theta)}/day${held ? ` · <b class="${held > 0 ? 'up' : 'dn'}">you hold ${held > 0 ? '+' : ''}${held}</b>` : ''}</div>
      <div class="op-dest"><span class="dim">Account</span>${a ? `<span class="op-conn ok"><i></i>Charles Schwab ${esc(a.label)} · connected</span>` : '<span class="op-conn bad"><i></i>Charles Schwab · not connected</span>'}</div>
      <div class="seg" style="margin:8px 0"><button class="${buy ? 'on buy' : ''}" data-a="side" data-v="buy">Buy to ${held < 0 ? 'close' : 'open'}</button><button class="${buy ? '' : 'on sell'}" data-a="side" data-v="sell">Sell to ${held > 0 ? 'close' : 'open'}</button></div>
      <div class="seg op-otype" style="margin:0 0 8px">${OT.map(([k, lab]) => `<button class="${t === k ? 'on' : ''}" data-a="otype" data-v="${k}">${lab}</button>`).join('')}</div>
      <div class="row"><label class="field"><span>Contracts</span><input id="tkQty" type="number" min="1" step="1" value="${T.qty}"></label>
        ${lim ? `<label class="field"><span>Limit (per share) <a class="op-px" data-a="px" data-v="bid">bid</a> <a class="op-px" data-a="px" data-v="mid">mid</a> <a class="op-px" data-a="px" data-v="ask">ask</a></span><input id="tkLim" type="number" min="0.01" step="0.01" value="${T.limit}"></label>` : ''}
        ${stp ? `<label class="field"><span>Stop (option price)</span><input id="tkStop" type="number" min="0.01" step="0.01" value="${T.stop ?? ''}"></label>` : ''}
        ${t === 'MARKET' ? '<div class="field dim" style="align-self:end;font-size:11.5px">Fills at the best price available (options can have wide spreads).</div>' : ''}</div>
      <div class="seg op-dur" style="margin:6px 0 0">${[['DAY', 'Day'], ['GOOD_TILL_CANCEL', 'GTC']].map(([k, lab]) => `<button class="${T.dur === k ? 'on' : ''}" data-a="dur" data-v="${k}">${lab}</button>`).join('')}</div>
      <div class="op-math"><div><span>${buy ? 'Cost' : 'Credit'}${t === 'MARKET' ? ' (est.)' : ''}</span><b>${money(cost)}</b></div><div><span>Break-even at expiry</span><b>${f2(be)}</b></div>
        <div><span>${buy ? 'Max loss' : 'Max gain'}</span><b>${money(cost)}</b></div><div><span>Δ exposure</span><b>${l.delta == null ? '—' : ((buy ? 1 : -1) * l.delta * 100 * T.qty).toFixed(0) + ' sh'}</b></div></div>
      <div class="op-btns"><button class="btn ${buy ? 'buy' : 'sell'}" data-a="place">${buy ? 'Buy' : 'Sell'} ${T.qty} × ${call ? 'call' : 'put'} ${what}${T.dur === 'DAY' ? '' : ' · GTC'}</button>
      ${held ? `<button class="btn" data-a="flatten">Flatten: ${held > 0 ? 'sell' : 'buy'} ${Math.abs(held)} at market</button>` : ''}</div>`;
  };
  el.addEventListener('input', e => {
    const id = e.target.id;
    if (id === 'tkQty') T.qty = Math.max(1, Math.round(+e.target.value || 1));
    else if (id === 'tkLim') T.limit = +e.target.value;
    else if (id === 'tkStop') T.stop = +e.target.value;
    else return;
    const pos = e.target.selectionStart; paint(); const f = el.querySelector('#' + id); if (f) { f.focus(); try { f.setSelectionRange(pos, pos); } catch { /* number input */ } }
  });
  el.addEventListener('click', async e => {
    const b = e.target.closest('[data-a]'); if (!b) return;
    const a = b.dataset.a, v = b.dataset.v, l = q0();
    if (a === 'x') { closeModal(); return; }
    if (a === 'side') { T.side = v; T.limit = +((v === 'buy' ? l.ask : l.bid) || T.limit).toFixed(2); }
    if (a === 'otype') { T.type = v; if ((v === 'STOP' || v === 'STOP_LIMIT') && !T.stop) T.stop = +(mid(l) || 0).toFixed(2); }
    if (a === 'dur') T.dur = v;
    if (a === 'px') T.limit = +(v === 'mid' ? mid(l) : (l[v] || 0)).toFixed(2);
    if (a === 'place') { await send(sym, { ...T }, wiId); return; }
    if (a === 'flatten') { const held = heldQty(sym); if (!held) return; await send(sym, { ...T, side: held > 0 ? 'sell' : 'buy', ins: held > 0 ? 'SELL_TO_CLOSE' : 'BUY_TO_CLOSE', qty: Math.abs(held), type: 'MARKET', dur: 'DAY' }, null); return; }
    paint();
  });
  paint(); modal(el);
}
async function send(sym, T, wiId) {
  if ((T.type === 'LIMIT' || T.type === 'STOP_LIMIT') && !(T.limit > 0)) { toast('Limit price?', 'err'); return; }
  if ((T.type === 'STOP' || T.type === 'STOP_LIMIT') && !(T.stop > 0)) { toast('Stop price?', 'err'); return; }
  const a = A.accounts.find(x => x.id === A.acct);
  const px = T.type === 'MARKET' ? 'at market' : T.type === 'LIMIT' ? 'limit ' + f2(T.limit) : T.type === 'STOP' ? 'stop ' + f2(T.stop) : `stop ${f2(T.stop)} limit ${f2(T.limit)}`;
  const what = `${T.ins.replace(/_/g, ' ')} ${T.qty} ${A.sym} ${occLabel(sym)} ${px} · ${T.dur === 'DAY' ? 'DAY' : 'GTC'}`;
  if (!confirm(`REAL MONEY — send to Charles Schwab (${a ? a.label : ''})?\n\n${what}`)) return;
  try {
    const r = await api('live/order', { account: A.acct, symbol: sym, asset: 'option', instruction: T.ins, qty: T.qty, type: T.type,
      price: T.type === 'LIMIT' || T.type === 'STOP_LIMIT' ? T.limit : undefined, stop: T.type === 'STOP' || T.type === 'STOP_LIMIT' ? T.stop : undefined, duration: T.dur, confirm: 'LIVE' });
    closeModal(); toast(`Sent to Schwab: ${what}${r.order && r.order.id ? ' · #' + r.order.id : ''}`, 'ok', 5000);
    if (wiId) { delete A.whatIf[wiId]; ST.whatIf = A.whatIf; save(); }
    if (r.order && r.order.id) watch(r.order.id, what); else setTimeout(refreshPos, 1500);
  } catch (e) { toast('Schwab: ' + e.message, 'err', 8000); }
}
// order status every second (every 3 s after 30 s, up to 10 min) until it fills, is canceled, rejected or expires
function watch(id, what) {
  const t0 = Date.now(); let last = '';
  const step = async () => {
    let o = null; try { o = (await api(`live/order?account=${A.acct}&id=${encodeURIComponent(id)}`)).order; } catch { /* again */ }
    const st = (o && o.status) || '';
    if (st && st !== last) { last = st; $('anMsg').textContent = `Order #${id}: ${st.toLowerCase()}`; }
    if (/FILLED/.test(st) && !/PARTIAL/.test(st)) { toast(`Filled: ${what}${o.fillPrice ? ' @ ' + f2(o.fillPrice) : ''}`, 'ok', 8000); refreshPos(); return; }
    if (/CANCELED|REJECTED|EXPIRED/.test(st)) { toast(`Order ${st.toLowerCase()}: ${what}${o.why ? ' — ' + o.why : ''}`, 'err', 8000); refreshPos(); return; }
    if (Date.now() - t0 < 600000) setTimeout(step, Date.now() - t0 < 30000 ? 1000 : 3000);
  };
  step();
}
async function refreshPos() { await loadAccounts(); await loadCampaign(); render(); }

// ---- events -----------------------------------------------------------------------------------------------------------
function wire() {
  $('anSym').value = A.sym;
  $('anLink').innerHTML = LINK.chip('analyze');
  LINK.wireChips();
  LINK.onLink('analyze', s => setSym(s, true));
  $('anSym').onkeydown = e => { if (e.key === 'Enter') { setSym(e.target.value); e.target.blur(); } };
  $('anAcct').onchange = async e => { A.acct = e.target.value || null; ST.acct = A.acct; save(); await loadCampaign(); render(); };
  $('anChain').onclick = e => {
    const x = e.target.closest('[data-exp]'); if (x) { A.exp = x.dataset.exp; A.scrolled = false; loadChain(A.exp).then(render, err => toast(err.message, 'err')); render(); return; }
    const q = e.target.closest('[data-sym]'); if (!q) return;
    const sym = q.dataset.sym.replace(/\s+/g, ''), c = A.chains[A.exp], qt = c.by[sym]; if (!qt) return;
    const sell = q.dataset.side === 'bid', price = sell ? qt.bid : qt.ask, id = 'w' + Date.now().toString(36);
    A.whatIf[id] = { und: A.sym, symbol: sym, exp: A.exp, cp: qt.cp, k: qt.k, qty: sell ? -1 : 1, cost: price > 0 ? price : (qt.last || 0) };
    ST.whatIf = A.whatIf; save(); render();
  };
  $('anChain').onchange = e => { if (e.target.id === 'anStrikes') { A.strikes = +e.target.value; ST.strikes = A.strikes; save(); A.scrolled = false; renderChain(); } };
  $('anCtl').oninput = e => {
    if (e.target.id === 'anDay') { A.dayFrac = +e.target.value; ST.dayFrac = A.dayFrac; save(); renderCtl(); draw(); $('anDay').focus(); }
    if (e.target.id === 'anIv') { A.ivShift = +e.target.value; renderCtl(); draw(); renderLegs(); $('anIv').focus(); }
  };
  $('anCtl').onchange = e => {
    if (e.target.id === 'anRange') { A.range = +e.target.value; ST.range = A.range; save(); draw(); }
    if (e.target.id === 'anWhole') { A.campWhole = e.target.checked; ST.campWhole = A.campWhole; save(); draw(); }
  };
  $('anLegs').onclick = e => {
    const tr = e.target.closest('[data-trade]'); if (tr) { ticket(tr.dataset.trade, tr.dataset.side, +tr.dataset.qty || 1, tr.dataset.wi); return; }
    if (e.target.id === 'anDefFills') { saveInc(null); loadCampaign().then(render); return; }
    const rm = e.target.closest('[data-rm]'); if (rm) { delete A.whatIf[rm.dataset.rm]; ST.whatIf = A.whatIf; save(); render(); return; }
    if (e.target.id === 'anClear') { for (const [k, w] of Object.entries(A.whatIf)) if (w.und === A.sym) delete A.whatIf[k]; ST.whatIf = A.whatIf; save(); render(); }
  };
  $('anLegs').onchange = e => {
    const fb = e.target.closest('[data-f]');
    if (fb) { const st_ = new Set(A.camp.include || []); fb.checked ? st_.add(fb.dataset.f) : st_.delete(fb.dataset.f); saveInc([...st_]); loadCampaign().then(render); return; }
    const on = e.target.closest('[data-on]'); if (on) { on.checked ? A.off.delete(on.dataset.on) : A.off.add(on.dataset.on); ST.off = [...A.off]; save(); renderCtl(); draw(); renderLegs(); return; }
    const q = e.target.closest('[data-qty]'); if (q) { const w = A.whatIf[q.dataset.qty]; const v = Math.round(+q.value); if (w && v) { w.qty = v; ST.whatIf = A.whatIf; save(); draw(); renderLegs(); } }
  };
  const cv = $('anCv');
  cv.onmousemove = e => { if (!geo) return; const r = cv.getBoundingClientRect(), x = e.clientX - r.left; A.hover = geo.x0 + (x - geo.padL) / (geo.W - geo.padL - geo.padR) * (geo.x1 - geo.x0); draw(); };
  cv.onmouseleave = () => { A.hover = null; draw(); };
  window.addEventListener('resize', () => draw());
}
async function setSym(s, fromLink) {
  s = String(s || '').trim().toUpperCase(); if (!s || s === A.sym) return;
  if (!fromLink) LINK.publish('analyze', s);
  $('anSym').value = s;
  A.sym = s; ST.sym = s; save(); A.chains = {}; A.exp = null; A.scrolled = false;
  history.replaceState(null, '', '?sym=' + encodeURIComponent(s));
  await loadAll(true);
}

wire();
(async () => {
  await loadAccounts();
  await loadAll(true);
  setInterval(() => { if (!document.hidden) loadAll(false); }, 10000);                 // quotes every 10 s
  setInterval(() => { if (!document.hidden) loadCampaign().then(render); }, 60000);   // fills / positions every minute
})();
