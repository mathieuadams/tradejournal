// Options panel: the option chain of the chart's symbol (Alpaca, or Black-Scholes on simulated data), an order ticket
// for the Alpaca paper account, and its option positions.
import { W } from './ctx.js';
import * as LINK from './link.js';
import { h, esc, api, toast, money } from './util.js';
import { isLive, placeOptionLive, placeLive, cancelLive, acct as liveAcct } from './live.js';
import { renderCampaign, setCampaignUnderlying } from './campaign.js';

const O = { own: null, sym: null, exps: [], exp: null, chain: null, n: 12, cols: 'basic', sel: null, err: null, source: '', busy: false };
let root = null, timer = null;

const f2 = v => v == null || !Number.isFinite(+v) ? '—' : (+v).toFixed(2);
const KIND = { M: 'Monthly', W: 'Weekly', Q: 'Quarterly', EOM: 'End of month' }, KTAG = { M: 'M', W: 'W', Q: 'Q', EOM: 'EOM' };
const pct = v => v == null || !Number.isFinite(+v) ? '—' : (v * 100).toFixed(1) + '%';
const dl = v => v == null || !Number.isFinite(+v) ? '—' : (+v).toFixed(2);
const int = v => v == null ? '—' : (+v >= 1000 ? (v / 1000).toFixed(1) + 'k' : String(v));
const dte = e => { const d = Math.round((Date.parse(e + 'T16:00:00-05:00') - Date.now()) / 86400000); return d <= 0 ? '0d' : d + 'd'; };
const expLabel = e => { const d = new Date(e + 'T12:00:00Z'); return d.toLocaleDateString('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' }); };

let hooked = false, pendingSel = null;
export function mountOptions(el) {
  root = el; el.innerHTML = '';
  if (pendingSel) { const x = pendingSel; pendingSel = null; setTimeout(() => selectPos(x), 50); }
  if (!hooked) { hooked = true; W.on('live', () => { renderPositions(); if (O.sel) render(true); }); W.on('broker', () => render(true)); W.on('privacy', () => render(true)); }
  el.appendChild(h(`<div class="ph"><h3>Option chain</h3><span class="dim" id="opSrc" style="font-size:11.5px"></span><span class="grow"></span><button class="icon-btn" id="opRef" title="Refresh">⟳</button><button class="icon-btn x" title="Close">✕</button></div>`));
  el.appendChild(h(`<div class="pbody op" id="opBody"></div>`));
  el.querySelector('.ph .x').onclick = () => W.openSide('options');
  el.querySelector('#opRef').onclick = () => load(true);
  const body = el.querySelector('#opBody');
  body.onclick = e => {
    const k = e.target.closest('[data-cancel]'); if (k) { e.stopPropagation(); cancelLive(k.dataset.cancel); return; }
    const x = e.target.closest('[data-exp]'); if (x) { O.exp = x.dataset.exp; O.sel = null; loadChain(); return; }
    const c = e.target.closest('[data-pick]'); if (c) { pick(c.dataset.pick, c.dataset.side); return; }
    const a = e.target.closest('[data-a]');
    if (!a) { const p = e.target.closest('[data-pos]'); if (p) selectPos(p.dataset.pos); return; }
    if (a.dataset.a === 'fold') { W.state.opFold = !W.state.opFold; W.save(); render(true); return; }
    if (a.dataset.a === 'place') place();
    if (a.dataset.a === 'unsel') { O.sel = null; render(); }
    if (a.dataset.a === 'close') { if (a.dataset.asset === 'stock') closeStock(a.dataset.sym, +a.dataset.qty); else closePos(a.dataset.sym, +a.dataset.qty, a.dataset.live === '1'); }
    if (a.dataset.a === 'side') { O.sel.side = a.dataset.v; O.sel.limit = defLimit(); render(); }
    if (a.dataset.a === 'otype') { O.sel.type = a.dataset.v; if (O.sel.stop == null && a.dataset.v.startsWith('STOP')) O.sel.stop = +(O.sel.side === 'sell' ? O.sel.leg.bid * 0.8 : O.sel.leg.ask * 1.2).toFixed(2); render(true); }
    if (a.dataset.a === 'dur') { O.sel.dur = a.dataset.v; render(true); }
    if (a.dataset.a === 'px') { const l = O.sel.leg, v = a.dataset.v; O.sel.limit = +(v === 'bid' ? l.bid : v === 'ask' ? l.ask : (l.bid + l.ask) / 2).toFixed(2); render(true); }
    if (a.dataset.a === 'flatten') flatten();
    if (a.dataset.a === 'dest') { O.sel.dest = a.dataset.v; W.state.opDest = a.dataset.v; W.save(); render(true); }
  };
  body.onchange = e => {
    const t = e.target;
    if (t.id === 'opN') { O.n = +t.value; render(); }
    if (t.id === 'opCols') { O.cols = t.value; render(); }
  };
  body.oninput = e => { const t = e.target; if (O.sel && t.id === 'opQty') { O.sel.qty = Math.max(1, Math.floor(+t.value || 1)); ticketMath(); } if (O.sel && t.id === 'opLim') { O.sel.limit = +t.value; ticketMath(); } if (O.sel && t.id === 'opStop') { O.sel.stop = +t.value; ticketMath(); } };
  load();
  clearInterval(timer);
  timer = setInterval(() => { if (!root || !root.isConnected) return clearInterval(timer); if (optSym() !== O.sym) load(); else if (!O.busy) loadChain(true); }, 10000);
}

// the panel's symbol: the one its link colour last brought (the chart's when both share a colour; kept when not linked)
const optSym = () => O.own || W.tab().symbol;
LINK.onLink('options', s => { O.own = s; if (s !== O.sym && root && root.isConnected) load(); });
W.on('link', who => { if (who === 'options' && LINK.color('options') && LINK.color('options') === LINK.color('chart')) { O.own = W.tab().symbol; load(); } });
let loadId = 0;
async function load(force) {
  if (!O.own) O.own = W.tab().symbol;
  const sym = optSym();
  if (sym !== O.sym || force || !O.exps.length) {
    const id = ++loadId;                                   // only the newest load goes on (a symbol change can start two)
    O.sym = sym; O.exps = []; O.exp = null; O.chain = null; O.sel = null; O.err = null; render();
    try {
      const r = await api(`options/expirations?symbol=${encodeURIComponent(sym)}`);
      if (id !== loadId) return;
      O.exps = r.expirations || []; O.kinds = r.kinds || {}; O.source = r.source;
      if (!O.exps.length) { O.err = `No listed options for ${sym}.`; render(); return; }
      O.exp = O.want && O.exps.includes(O.want.exp) ? O.want.exp : O.exps[0];
    } catch (e) { O.err = e.message; render(); return; }
  }
  loadChain();
}

async function loadChain(quiet) {
  if (!O.exp) return;
  O.busy = true; if (!quiet) { O.chain = O.chain && O.chain.exp === O.exp ? O.chain : null; render(); }
  try { O.chain = await api(`options/chain?symbol=${encodeURIComponent(O.sym)}&exp=${O.exp}`); O.err = null; }
  catch (e) { O.err = e.message; }
  const em = O.chain && O.chain.em;                       // the expected range of this expiration, drawn on the chart
  W.emBand = em && em.em ? { sym: O.sym, exp: O.exp, lo: em.lo, hi: em.hi, em: em.em } : null; W.orderLines && W.orderLines();
  O.busy = false;
  if (O.sel) { const leg = findLeg(O.sel.symbol); if (leg) O.sel.leg = leg; }
  if (O.want && O.want.symbol && findLeg(O.want.symbol)) { const w = O.want; O.want = null; pick(w.symbol, w.qty > 0 ? 'bid' : 'ask', Math.abs(w.qty)); }
  render(quiet);
  loadPositions();
}

function findLeg(sym) {
  for (const r of (O.chain && O.chain.rows) || []) for (const k of ['call', 'put']) if (r[k] && r[k].symbol === sym) return { ...r[k], strike: r.strike, call: k === 'call' };
  return null;
}
const defLimit = () => { const l = O.sel.leg, mid = l.bid > 0 && l.ask > 0 ? (l.bid + l.ask) / 2 : l.last || 0; return Math.max(0.01, +mid.toFixed(2)); };
function pick(sym, side, qty) {
  const leg = findLeg(sym); if (!leg) return;
  O.sel = { symbol: sym, leg, side: side === 'bid' ? 'sell' : 'buy', qty: qty || (O.sel && O.sel.qty) || 1 };
  O.sel.limit = defLimit(); render();
  const t = root.querySelector('.op-ticket'); if (t) t.scrollIntoView({ block: 'nearest' });
}

function render(quiet) {
  const el = root && root.querySelector('#opBody'); if (!el) return;
  // a background refresh never interrupts typing in the ticket / campaign, and never moves the panel's scroll
  if (quiet && el.contains(document.activeElement) && /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
  const scrollers = [el, el.parentElement, root].filter(Boolean).map(x => [x, x.scrollTop]);
  try { renderBody(el, quiet); } finally { for (const [x, t] of scrollers) if (x.scrollTop !== t) x.scrollTop = t; }
}

function renderBody(el, quiet) {
  const so = (O.chain && O.chain.source) || O.source;
  const src = root.querySelector('#opSrc'); if (src) { src.textContent = so === 'schwab' ? 'Charles Schwab · live quotes' : so === 'alpaca' ? 'Alpaca · indicative quotes' : so === 'simulated' ? 'SIMULATED prices (Black-Scholes)' : ''; src.style.color = so === 'simulated' ? '#f5a623' : ''; }
  const C = O.chain, keepScroll = quiet && el.querySelector('.op-wrap') ? el.querySelector('.op-wrap').scrollTop : null;
  const hx = heldExps();
  const exps = O.exps.length ? `<div class="op-exps">${O.exps.slice(0, 40).map(e => `<button class="${e === O.exp ? 'on' : ''}${hx[e] ? ' has' : ''} k-${(O.kinds || {})[e] || 'W'}" data-exp="${e}" title="${KIND[(O.kinds || {})[e] || 'W']}${hx[e] ? ' · ' + esc(hx[e]) : ''}"><b>${expLabel(e)}${hx[e] ? ' ●' : ''}</b><span>${dte(e)} <i class="ek">${KTAG[(O.kinds || {})[e] || 'W']}</i></span></button>`).join('')}</div>` : '';
  const fold = !!W.state.opFold;
  const head = `<div class="op-head">${LINK.chip('options')}<button class="btn sm" data-a="fold" title="${fold ? 'Show' : 'Hide'} the option chain">${fold ? '▸ Show chain' : '▾ Hide chain'}</button><div><b class="op-sym">${esc(O.sym || '')}</b> ${C ? `<span class="mono">${f2(C.spot)}</span>` : ''}${O.exp ? ` <span class="dim">· ${expLabel(O.exp)} ${KIND[(C && C.kind) || (O.kinds || {})[O.exp] || 'W'].toLowerCase()}</span>` : ''}${C && C.em && C.em.em ? ` <span class="op-em" title="Expected move to ${expLabel(O.exp)}: 1 standard deviation from the at-the-money IV (${pct(C.em.iv)}), spot × IV × √time, as in thinkorswim — about a 68% chance of closing inside. At-the-money ${C.em.strike} straddle: ${f2(C.em.straddle)}.">EM <b>±${f2(C.em.em)}</b> (${(C.em.em / C.spot * 100).toFixed(1)}%) · <span class="mono">${f2(C.em.lo)} – ${f2(C.em.hi)}</span>${C.em.straddle ? ` · straddle ${f2(C.em.straddle)}` : ''}</span>` : ''}</div><span class="grow"></span><a class="btn sm" href="analyze.html?sym=${encodeURIComponent(O.sym || '')}" target="_blank" title="Options analyzer: chain + risk graph of your position and what-if legs (own tab)">Analyze ↗</a>
    <label class="op-mini">Strikes <select id="opN">${[8, 12, 20, 40, 999].map(n => `<option value="${n}" ${O.n === n ? 'selected' : ''}>${n === 999 ? 'All' : '±' + n}</option>`).join('')}</select></label>
    <label class="op-mini">Columns <select id="opCols"><option value="basic" ${O.cols === 'basic' ? 'selected' : ''}>Price · IV · Δ</option><option value="greeks" ${O.cols === 'greeks' ? 'selected' : ''}>Greeks</option></select></label></div>`;
  const top = '<div id="opPos"></div>', bottom = '<div id="opCamp"></div>';
  if (fold) { el.innerHTML = top + head + (O.err && !C ? `<div class="note warn-box">${esc(O.err)}</div>` : '') + ticket() + bottom; ticketMath(); renderPositions(); return; }
  if (O.err && !C) { el.innerHTML = top + head + exps + `<div class="note warn-box">${esc(O.err)}</div>` + bottom; renderPositions(); return; }
  if (!C) { el.innerHTML = top + head + exps + '<div class="dim" style="padding:20px">Loading the chain…</div>' + bottom; renderPositions(); return; }
  const rows = C.rows, spot = C.spot;
  let atm = 0; rows.forEach((r, i) => { if (Math.abs(r.strike - spot) < Math.abs(rows[atm].strike - spot)) atm = i; });
  const vis = O.n >= 999 ? rows : rows.slice(Math.max(0, atm - O.n), atm + O.n + 1);
  const G = O.cols === 'greeks';
  const cCols = G ? ['Γ', 'Θ', 'V', 'Δ', 'Bid', 'Ask'] : ['OI', 'Vol', 'IV', 'Δ', 'Bid', 'Ask'];
  const pCols = G ? ['Bid', 'Ask', 'Δ', 'V', 'Θ', 'Γ'] : ['Bid', 'Ask', 'Δ', 'IV', 'Vol', 'OI'];
  const held = heldMap();
  const cell = (leg, c, itm) => {
    const k = (itm ? 'itm' : '') + (leg && held[leg.symbol] ? ' held' : '');
    if (!leg) return `<td class="dim ${k}">—</td>`;
    const sel = O.sel && O.sel.symbol === leg.symbol, it = leg.model ? ' it' : '';
    switch (c) {
      case 'Bid': return `<td class="pb ${k} ${sel && O.sel.side === 'sell' ? 'sel' : ''}" data-pick="${leg.symbol}" data-side="bid" title="Sell at the bid">${f2(leg.bid)}</td>`;
      case 'Ask': return `<td class="pa ${k} ${sel && O.sel.side === 'buy' ? 'sel' : ''}" data-pick="${leg.symbol}" data-side="ask" title="Buy at the ask">${f2(leg.ask)}</td>`;
      case 'IV': return `<td class="${k}${it}">${pct(leg.iv)}</td>`;
      case 'Δ': return `<td class="${k}${it}">${dl(leg.delta)}</td>`;
      case 'Γ': return `<td class="${k}">${leg.gamma == null ? '—' : (+leg.gamma).toFixed(3)}</td>`;
      case 'Θ': return `<td class="${k}">${f2(leg.theta)}</td>`;
      case 'V': return `<td class="${k}">${f2(leg.vega)}</td>`;
      case 'OI': return `<td class="${k}">${int(leg.oi)}</td>`;
      case 'Vol': return `<td class="${k}">${int(leg.vol)}</td>`;
    }
    return '<td></td>';
  };
  let tb = '';
  vis.forEach((r, i) => {
    const prev = vis[i - 1];
    if (prev && prev.strike < spot && r.strike >= spot) tb += `<tr class="op-spot"><td colspan="13"><span>${esc(O.sym)} ${f2(spot)}</span></td></tr>`;
    tb += `<tr>${cCols.map(c => cell(r.call, c, r.strike < spot)).join('')}<td class="op-k">${r.strike % 1 ? r.strike.toFixed(2) : r.strike}</td>${pCols.map(c => cell(r.put, c, r.strike > spot)).join('')}</tr>`;
  });
  el.innerHTML = top + head + exps + `${O.err ? `<div class="note warn-box">${esc(O.err)}</div>` : ''}
    <div class="op-sides"><span>Calls</span><span>Puts</span></div><div class="op-wrap"><table class="op-tbl"><thead>
      <tr>${cCols.map(c => `<th>${c}</th>`).join('')}<th class="op-k">Strike</th>${pCols.map(c => `<th>${c}</th>`).join('')}</tr></thead><tbody>${tb}</tbody></table></div>
    <div class="op-foot dim">Click an ask to buy, a bid to sell. <i>Italic</i> IV / Δ: computed with Black-Scholes from the mid quote. ${dte(O.exp)} to ${expLabel(O.exp)} 16:00 ET.</div>
    ${ticket()}
    ${bottom}`;
  if (keepScroll != null) el.querySelector('.op-wrap').scrollTop = keepScroll;
  else { const s = el.querySelector('.op-spot'); const w = el.querySelector('.op-wrap'); if (s && w) w.scrollTop = Math.max(0, s.offsetTop - w.clientHeight / 2); }
  ticketMath(); renderPositions();
}

const OT = [['LIMIT', 'Limit'], ['MARKET', 'Market'], ['STOP', 'Stop'], ['STOP_LIMIT', 'Stop limit']];
function heldQty(sym) {                               // what the ticket's destination holds in this contract
  if (dest() === 'schwab') return (liveAcct()?.positions || []).filter(p => p.symbol === sym).reduce((t, p) => t + p.qty, 0);
  return ((POS && POS.positions) || []).filter(p => p.symbol === sym).reduce((t, p) => t + p.qty, 0);
}
// where the ticket sends: your choice for this ticket, else Schwab whenever your Schwab account is connected
function dest() { return 'schwab'; }                 // tickets always go to Charles Schwab
// Schwab connection: green while the account loads fine (last refresh time), red with the reason otherwise
function connLine() {
  const la = liveAcct(), L = W.live || {}, ok = la && !L.err && L.okAt, ago = ok ? Math.round((Date.now() - L.okAt) / 1000) : 0;
  if (ok) return `<span class="op-conn ok"><i></i>Charles Schwab ${esc(la.label)} · connected · updated ${ago < 60 ? ago + ' s' : Math.round(ago / 60) + ' min'} ago</span>`;
  return `<span class="op-conn bad"><i></i>Charles Schwab ${la ? esc(la.label) + ' · ' : ''}not connected${L.err ? ' · ' + esc(L.err) : ''}</span>`;
}
// working Schwab orders on this contract, inside its ticket
function tixOrders(sym) {
  const k = x => String(x || '').replace(/\s+/g, '');
  const os = ((W.live || {}).orders || []).filter(o => WORKING.test(o.status || '') && k(o.symbol) === k(sym));
  return os.map(o => `<div class="op-work"><span class="tag">WORKING</span> ${esc((o.instruction || '').replace(/_/g, ' ').toLowerCase())} <span class="pv">${o.filled ? o.filled + '/' : ''}${o.qty}</span> @ ${o.type === 'MARKET' ? 'market' : f2(o.price ?? o.stop)} ${esc(o.type === 'LIMIT' ? 'limit' : (o.type || '').toLowerCase())} · ${esc(o.duration || '')} <button class="btn sm" data-cancel="${esc(o.id)}">Cancel</button></div>`).join('');
}
function ticket() {
  if (!O.sel) return '';
  const l = O.sel.leg, buy = O.sel.side === 'buy', t = O.sel.type || 'LIMIT', held = heldQty(l.symbol), sch = dest() === 'schwab', la = liveAcct();
  const lim = t === 'LIMIT' || t === 'STOP_LIMIT', stp = t === 'STOP' || t === 'STOP_LIMIT';
  const mid = l.bid > 0 && l.ask > 0 ? (l.bid + l.ask) / 2 : l.last;
  return `<div class="op-ticket"><div class="op-thd"><b>${esc(O.sym)} ${expLabel(O.exp)} ${l.strike % 1 ? l.strike.toFixed(2) : l.strike} ${l.call ? 'Call' : 'Put'}</b><span class="dim mono">${esc(l.symbol)}</span><span class="grow"></span><button class="icon-btn" data-a="unsel">✕</button></div>
    <div class="op-q dim">Bid <b>${f2(l.bid)}</b> · Mid <b>${f2(mid)}</b> · Ask <b>${f2(l.ask)}</b> · Last ${f2(l.last)} · IV ${pct(l.iv)} · Δ ${dl(l.delta)} · Θ ${f2(l.theta)}/day${held ? ` · <b class="${held > 0 ? 'up' : 'dn'}">you hold <span class="pv">${held > 0 ? '+' : ''}${held}</span></b>` : ''}</div>
    ${tixOrders(l.symbol)}
    <div class="op-dest"><span class="dim">Account</span>${connLine()}</div>
    <div class="seg" style="margin:8px 0"><button class="${buy ? 'on buy' : ''}" data-a="side" data-v="buy">Buy to ${held < 0 ? 'close' : 'open'}</button><button class="${buy ? '' : 'on sell'}" data-a="side" data-v="sell">Sell to ${held > 0 ? 'close' : 'open'}</button></div>
    <div class="seg op-otype" style="margin:0 0 8px">${OT.map(([k, lab]) => `<button class="${t === k ? 'on' : ''}" data-a="otype" data-v="${k}">${lab}</button>`).join('')}</div>
    <div class="row"><label class="field"><span>Contracts</span><input id="opQty" type="number" min="1" step="1" value="${O.sel.qty}"></label>
      ${lim ? `<label class="field"><span>Limit (per share) <a class="op-px" data-a="px" data-v="bid">bid</a> <a class="op-px" data-a="px" data-v="mid">mid</a> <a class="op-px" data-a="px" data-v="ask">ask</a></span><input id="opLim" type="number" min="0.01" step="0.01" value="${O.sel.limit}"></label>` : ''}
      ${stp ? `<label class="field"><span>Stop (option price)</span><input id="opStop" type="number" min="0.01" step="0.01" value="${O.sel.stop ?? ''}"></label>` : ''}
      ${t === 'MARKET' ? '<div class="field dim" style="align-self:end;font-size:11.5px">Fills at the best price available (options can have wide spreads).</div>' : ''}</div>
    <div class="seg op-dur" style="margin:6px 0 0">${[['DAY', 'Day'], ['GOOD_TILL_CANCEL', 'GTC']].map(([k, lab]) => `<button class="${(O.sel.dur || 'DAY') === k ? 'on' : ''}" data-a="dur" data-v="${k}">${lab}</button>`).join('')}</div>
    <div class="op-math" id="opMath"></div>
    <div class="op-btns"><button class="btn ${buy ? 'buy' : 'sell'}" data-a="place" ${la ? '' : 'disabled'}></button>
    ${held ? `<button class="btn" data-a="flatten" ${la ? '' : 'disabled'}>Flatten: ${held > 0 ? 'sell' : 'buy'} <span class="pv">${Math.abs(held)}</span> at market</button>` : ''}</div></div>`;
}

function ticketMath() {
  const el = root && root.querySelector('#opMath'); if (!el || !O.sel) return;
  const l = O.sel.leg, q = O.sel.qty, t = O.sel.type || 'LIMIT', buy = O.sel.side === 'buy';
  const px = t === 'MARKET' ? (buy ? l.ask : l.bid) : t === 'STOP' ? +O.sel.stop || 0 : +O.sel.limit || 0;
  const cost = px * 100 * q, be = l.call ? l.strike + px : l.strike - px;
  el.innerHTML = `<div><span>${buy ? 'Cost' : 'Credit'}${t === 'MARKET' ? ' (est.)' : ''}</span><b>${money(cost)}</b></div><div><span>Break-even at expiry</span><b>${f2(be)}</b></div>
    <div><span>${buy ? 'Max loss' : 'Max gain'}</span><b>${money(cost)}</b></div><div><span>Δ exposure</span><b>${l.delta == null ? '—' : ((buy ? 1 : -1) * l.delta * 100 * q).toFixed(0) + ' sh'}</b></div>`;
  const what = t === 'MARKET' ? 'at market' : t === 'LIMIT' ? `@ ${f2(O.sel.limit)} limit` : t === 'STOP' ? `stop ${f2(O.sel.stop)}` : `stop ${f2(O.sel.stop)} limit ${f2(O.sel.limit)}`;
  const b = root.querySelector('[data-a=place]'); if (b) b.textContent = `${buy ? 'Buy' : 'Sell'} ${q} × ${l.call ? 'call' : 'put'} ${what}${(O.sel.dur || 'DAY') === 'DAY' ? '' : ' · GTC'}`;
}

async function place() {
  const s = O.sel; if (!s) return;
  const t = s.type || 'LIMIT';
  if ((t === 'LIMIT' || t === 'STOP_LIMIT') && !(s.limit > 0)) return toast('Limit price?', 'err');
  if ((t === 'STOP' || t === 'STOP_LIMIT') && !(s.stop > 0)) return toast('Stop price?', 'err');
  if (dest() === 'schwab') { await placeOptionLive(s.symbol, s.side, s.qty, s.limit, { type: t, stop: s.stop, duration: s.dur || 'DAY' }); renderCampaign(true); return; }
  if (t === 'STOP' || t === 'STOP_LIMIT') return toast('Stop orders on options go to Schwab (live) only.', 'err');
  if (!confirm(`${s.side === 'buy' ? 'Buy' : 'Sell'} ${s.qty} ${s.symbol} ${t === 'MARKET' ? 'at market' : `at ${s.limit.toFixed(2)} limit`} on your Alpaca paper account?`)) return;
  try { const r = await api('options/order', { symbol: s.symbol, side: s.side, qty: s.qty, type: t === 'MARKET' ? 'market' : 'limit', limit: s.limit }); toast(`Order ${r.order.status}: ${s.side} ${s.qty} ${s.symbol}`, 'ok'); setTimeout(loadPositions, 1500); }
  catch (e) { toast(e.message, 'err'); }
}

async function flatten() {
  const s = O.sel; if (!s) return;
  const held = heldQty(s.symbol); if (!held) return;
  const side = held > 0 ? 'sell' : 'buy';
  if (dest() === 'schwab') { await placeOptionLive(s.symbol, side, Math.abs(held), null, { type: 'MARKET' }); renderCampaign(true); return; }
  if (!confirm(`Flatten: ${side} ${Math.abs(held)} ${s.symbol} at market on your Alpaca paper account?`)) return;
  try { await api('options/order', { symbol: s.symbol, side, qty: Math.abs(held), type: 'market' }); toast('Flatten order sent', 'ok'); setTimeout(loadPositions, 1500); } catch (e) { toast(e.message, 'err'); }
}

let POS = null;
async function loadPositions() { try { POS = await api('options/positions'); } catch (e) { POS = { error: e.message, positions: [] }; } renderPositions(); }
// every option / stock you hold (Schwab account in any mode, plus the Alpaca paper options), keyed by OCC symbol
function heldMap() {
  const m = {}, a = liveAcct();
  if (a) for (const p of a.positions) if (p.asset === 'option') m[p.symbol] = (m[p.symbol] || 0) + p.qty;
  if (!isLive() && POS && POS.positions) for (const p of POS.positions) m[p.symbol] = (m[p.symbol] || 0) + p.qty;
  return m;
}
function heldExps() {                                    // expiries of this symbol where you hold something: "350C +1, 380C −1"
  const out = {}, a = liveAcct(), sym = O.sym;
  const add = (occ, q) => { const m = /^([A-Z.]+)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/.exec(occ || ''); if (!m || m[1] !== sym) return; const e = `20${m[2]}-${m[3]}-${m[4]}`; out[e] = (out[e] ? out[e] + ', ' : '') + `${+m[6] / 1000}${m[5]} ${q > 0 ? '+' : ''}${q}`; };
  if (a) for (const p of a.positions) if (p.asset === 'option') add(p.symbol, p.qty);
  if (!isLive() && POS && POS.positions) for (const p of POS.positions) add(p.symbol, p.qty);
  return out;
}

// a position clicked: its stock on the chart, its expiry in the chain, the ticket on it, the chain folded, its campaign
export function selectPos(sym) {
  if (!root) { pendingSel = sym; return; }                 // the panel isn't mounted yet: done once it is
  const a = liveAcct(), p = (a && a.positions.find(x => x.symbol === sym)) || (POS && POS.positions || []).find(x => x.symbol === sym); if (!p) return;
  O.posSel = sym; W.state.opFold = true; W.save();
  const und = p.underlying || (/^([A-Z.]+)\d{6}[CP]/.exec(sym) || [])[1] || sym;
  setCampaignUnderlying(und);
  if (p.asset === 'option' || /\d{6}[CP]\d{8}$/.test(sym)) {
    const m = /(\d{2})(\d{2})(\d{2})[CP]\d{8}$/.exec(sym); const exp = m ? `20${m[1]}-${m[2]}-${m[3]}` : null;
    O.want = { symbol: sym, exp, qty: p.qty };
    O.own = und;
    if (O.sym !== und || W.tab().symbol !== und) { W.setSymbol(und); setTimeout(() => load(), 300); return; }
    if (exp && O.exps.includes(exp) && exp !== O.exp) { O.exp = exp; O.sel = null; loadChain(); return; }
    if (findLeg(sym)) { O.want = null; pick(sym, p.qty > 0 ? 'bid' : 'ask', Math.abs(p.qty)); }
    render(true);
  } else {
    if (W.tab().symbol !== und) W.setSymbol(und);
    render(true);
  }
}

function renderPositions() {
  const el = root && root.querySelector('#opPos'); if (!el) return;
  if (el.contains(document.activeElement) && /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
  const a = liveAcct();
  let html = '';
  if (a && false) {                                     // (Schwab positions: the left dock, live.js)
    const ps = a.positions.slice().sort((x, y) => (x.underlying || '').localeCompare(y.underlying || '') || (x.symbol < y.symbol ? -1 : 1));
    const lab = p => p.asset === 'option' ? `${esc(p.underlying)} ${esc((p.exp || '').slice(5).replace('-', '/'))}/${esc((p.exp || '').slice(2, 4))} ${p.strike}${p.cp}` : `${esc(p.symbol)} <span class="dim">stock</span>`;
    html += `<div class="tree-sec">Positions · Charles Schwab ${esc(a.label)} <span class="tag live">LIVE</span> <span class="dim" style="text-transform:none;letter-spacing:0">· click one to focus it</span></div>${ps.length ? `<table class="tbl rs-res op-pos"><tr><th class="t">Position</th><th>Qty</th><th>Avg</th><th>Mark</th><th>Value</th><th>P&L</th><th></th></tr>${ps.map(p => `<tr data-pos="${esc(p.symbol)}" class="${O.posSel === p.symbol ? 'on' : ''}${p.underlying === O.sym ? ' cur' : ''}"><td class="t mono">${lab(p)}</td><td class="${p.qty > 0 ? 'up' : 'dn'} pv">${p.qty}</td><td>${f2(p.avg)}</td><td>${f2(p.mark)}</td><td>${money(p.value, 0)}</td><td class="${p.pnl > 0 ? 'up' : p.pnl < 0 ? 'dn' : ''}">${money(p.pnl)}</td><td><button class="btn sm" data-a="close" data-live="1" data-sym="${esc(p.symbol)}" data-qty="${p.qty}" data-asset="${p.asset}">Close</button></td></tr>`).join('')}</table>` : '<div class="dim" style="font-size:12px">No positions.</div>'}`;
  }
  if (!isLive() && POS) {
    if (POS.error) html += `<div class="note warn-box">Alpaca: ${esc(POS.error)}</div>`;
    else if (POS.configured) html += `<div class="tree-sec">Option positions · Alpaca paper</div>${POS.positions.length ? `<table class="tbl rs-res op-pos"><tr><th class="t">Contract</th><th>Qty</th><th>Avg</th><th>Mark</th><th>Value</th><th>P&L</th><th></th></tr>${POS.positions.map(p => `<tr data-pos="${esc(p.symbol)}" class="${O.posSel === p.symbol ? 'on' : ''}"><td class="t mono">${esc(p.symbol)}</td><td class="${p.qty > 0 ? 'up' : 'dn'}">${p.qty}</td><td>${f2(p.avg)}</td><td>${f2(p.price)}</td><td>${money(p.value, 0)}</td><td class="${p.upl > 0 ? 'up' : p.upl < 0 ? 'dn' : ''}">${money(p.upl)}</td><td><button class="btn sm" data-a="close" data-sym="${esc(p.symbol)}" data-qty="${p.qty}">Close</button></td></tr>`).join('')}</table>` : '<div class="dim" style="font-size:12px">No paper option positions.</div>'}`;
  }
  if (a) html = workingHtml() + html;
  el.innerHTML = html;
  el.querySelectorAll('[data-ord]').forEach(r => r.onclick = e => { if (e.target.closest('[data-cancel]')) return; const o = (W.live.orders || []).find(x => x.id === r.dataset.ord); if (o && o.asset === 'option') selectPos(o.symbol); });
  if (a) renderCampaign();
}
const WORKING = /WORKING|PENDING|QUEUED|ACCEPTED|AWAITING/;
// Schwab working orders: this underlying first; click one to open its contract, × cancels it
function workingHtml() {
  const L = W.live || {};
  const os = (L.orders || []).filter(o => WORKING.test(o.status || '')).sort((x, y) => (y.underlying === O.sym) - (x.underlying === O.sym) || String(y.at).localeCompare(String(x.at)));
  if (!os.length && !L.orderErr) return '';
  const lab = o => { if (o.asset !== 'option') return esc(o.symbol); const q = occParts(o.symbol); return q ? `${esc(q.u)} ${q.exp.slice(5).replace('-', '/')} ${q.k}${q.cp}` : esc(o.symbol); };
  const px = o => o.type === 'MARKET' ? 'MKT' : `${o.type === 'STOP' ? 'stop ' + f2(o.stop) : f2(o.price)}${o.type === 'STOP_LIMIT' ? ' / stop ' + f2(o.stop) : ''}`;
  return `<div class="tree-sec">Working orders · Charles Schwab</div>${L.orderErr ? `<div class="note warn-box">Orders: ${esc(L.orderErr)}</div>` : ''}<table class="tbl rs-res op-pos op-ord"><tr><th class="t">Contract</th><th>Side</th><th>Qty</th><th>Price</th><th>TIF</th><th>Placed</th><th></th></tr>${os.map(o => `<tr data-ord="${esc(o.id)}" class="${o.underlying === O.sym ? 'cur' : ''}"><td class="t mono">${lab(o)}</td><td class="${/BUY/.test(o.instruction) ? 'up' : 'dn'}">${esc((o.instruction || '').replace(/_/g, ' ').toLowerCase())}</td><td class="pv">${o.filled ? o.filled + '/' : ''}${o.qty}</td><td>${px(o)}</td><td>${esc(o.duration || '')}</td><td class="dim">${o.at ? new Date(o.at).toLocaleString([], { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' }) : ''}</td><td>${o.cancelable !== false ? `<button class="btn sm" data-cancel="${esc(o.id)}" title="Cancel this order">×</button>` : ''}</td></tr>`).join('')}</table>`;
}
function occParts(s) { const m = /^(\w+?)\s*(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/.exec(String(s).replace(/\s+/g, ' ').trim().replace(' ', '')); return m ? { u: m[1], exp: `20${m[2]}-${m[3]}-${m[4]}`, cp: m[5], k: +m[6] / 1000 } : null; }
async function closePos(sym, qty, live) {
  live = live || isLive();
  const leg = findLeg(sym), side = qty > 0 ? 'sell' : 'buy';
  const lp = live ? (liveAcct()?.positions.find(p => p.symbol === sym) || {}).mark : 0;
  const px = leg ? (side === 'sell' ? leg.bid : leg.ask) : lp;
  const lim = prompt(`Close ${Math.abs(qty)} ${sym}: limit price`, px ? px.toFixed(2) : ''); if (lim == null) return;
  if (live) { await placeOptionLive(sym, side, Math.abs(qty), +lim > 0 ? +lim : null); return; }
  try { await api('options/order', { symbol: sym, side, qty: Math.abs(qty), type: +lim > 0 ? 'limit' : 'market', limit: +lim }); toast('Close order sent', 'ok'); setTimeout(loadPositions, 1500); } catch (e) { toast(e.message, 'err'); }
}

async function closeStock(sym, qty) {
  const p = (liveAcct()?.positions || []).find(x => x.symbol === sym);
  const lim = prompt(`Close ${Math.abs(qty)} ${sym}: limit price (blank = market)`, p && p.mark ? p.mark.toFixed(2) : ''); if (lim == null) return;
  await placeLive({ symbol: sym, asset: 'stock', instruction: qty > 0 ? 'SELL' : 'BUY_TO_COVER', qty: Math.abs(qty), type: +lim > 0 ? 'LIMIT' : 'MARKET', price: +lim > 0 ? +lim : undefined }, (p?.mark || 0) * Math.abs(qty));
}
