// Live trading with Charles Schwab (real money) — the workspace server's /api/live (the journal's Schwab login).
//  - top-left: the selected account's equity and today's P&L; the eye switches privacy mode (every amount and
//    quantity blurred / masked, for screen sharing — also Alt+P)
//  - Trade menu: "Paper" or "Schwab (live)": in live mode the chart's quick buy / sell, the order panel and the options
//    ticket send real orders, each after a confirmation that says REAL MONEY
//  - the chart: your Schwab fills on the symbol (stock fills at their price; option fills on the underlying's candle,
//    e.g. "BTO 2 350C"), the stock position's average price and your working orders (cancel with ×)
import { W } from './ctx.js';
import { $, h, esc, api, toast, money, priceDigits, popover, closePopover, confirmDialog, modal, closeModal } from './util.js';
import { fmtPrice } from './chart.js';

const L = W.live = { accounts: [], fills: [], orders: [], err: '', configured: null, fake: false };
const S = () => { W.state.liveAcct ??= null; W.state.broker ??= 'paper'; return W.state; };
export const isLive = () => S().broker === 'schwab';
export const acct = () => L.accounts.find(a => a.id === S().liveAcct) || L.accounts[0] || null;

export function privacy(on) {
  if (on != null) { W.state.privacy = !!on; W.save(); }
  document.body.classList.toggle('privacy', !!W.state.privacy);
  const b = $('#privBtn'); if (b) { b.classList.toggle('on', !!W.state.privacy); b.title = W.state.privacy ? 'Privacy mode ON: amounts hidden (Alt+P)' : 'Privacy mode: hide amounts for screen sharing (Alt+P)'; }
  W.chart && W.chart.req(); W.emit('privacy', !!W.state.privacy);
  renderPill();
}

async function loadAccounts(fresh) {
  try {
    const j = await api('live' + (fresh ? '?fresh=1' : ''));
    L.configured = j.configured; L.err = j.error || ''; L.fake = !!j.fake;
    L.accounts = j.accounts || []; if (L.accounts.length && !L.err) L.okAt = Date.now();
    if (L.accounts.length && !L.accounts.some(a => a.id === S().liveAcct)) { W.state.liveAcct = L.accounts[0].id; W.save(); }
  } catch (e) { L.err = e.message; }
  renderPill(); W.emit('live');
}
async function loadFills() {
  const a = acct(); if (!a) return;
  try { const j = await api(`live/fills?account=${a.id}&days=180`); L.fills = j.fills; L.fillErr = (j.errors || []).join(' · '); } catch (e) { L.fillErr = e.message; }
  execs(); W.emit('live');
}
async function loadOrders() {
  const a = acct(); if (!a) return;
  try { L.orders = (await api(`live/orders?account=${a.id}`)).orders; L.orderErr = ''; } catch (e) { L.orderErr = e.message; }
  W.orderLines && W.orderLines(); W.emit('live');
}
export const refreshLive = async () => { await loadAccounts(true); await Promise.all([loadFills(), loadOrders()]); };

function renderPill() {
  const el = $('#eqPill'); if (!el) return;
  const a = acct();
  if (!L.configured) { el.innerHTML = `<span class="dim">Schwab</span> <span class="dim">${L.configured === false ? 'not connected' : '…'}</span>`; el.title = L.err || ''; return; }
  if (!L.accounts.length && L.err) { el.innerHTML = '<span class="dim">Schwab</span> <span class="dn">error — click</span>'; el.title = L.err; return; }
  const pc = a && a.start ? (a.equity - a.start) / a.start * 100 : null;
  el.innerHTML = a ? `<span class="dim">${esc(a.label)}${L.fake ? ' (demo)' : ''}</span> <b class="pv">${money(a.equity, 0)}</b> <span class="pv ${a.day >= 0 ? 'up' : 'dn'}">${a.day >= 0 ? '+' : ''}${money(a.day, 0)}${pc != null ? ` (${pc >= 0 ? '+' : ''}${pc.toFixed(2)}%)` : ''}</span>` : '<span class="dim">no account</span>';
  el.title = 'Charles Schwab · equity (liquidation value) and today\'s P&L · click for accounts';
}

function pillMenu(anchor) {
  const st = S();
  const m = h(`<div class="menu" style="width:300px">
    <div class="pop-sec">Charles Schwab accounts</div>
    ${L.accounts.map(a => `<button data-acct="${esc(a.id)}" class="${a.id === (acct() || {}).id ? 'on' : ''}">${esc(a.label)}<span class="grow"></span><span class="pv">${money(a.equity, 0)}</span></button>`).join('') || `<div class="dim" style="padding:6px 10px;font-size:12px">${esc(L.err || 'No account.')}</div>`}
    ${L.err && !L.accounts.length ? `<div class="dn" style="padding:4px 10px;font-size:11.5px;max-width:300px;white-space:normal">${esc(L.err)}</div>` : ''}
    ${[acct() && acct().warn, L.fillErr && 'Fills: ' + L.fillErr, L.orderErr && 'Orders: ' + L.orderErr].filter(Boolean).map(x => `<div class="dim" style="padding:2px 10px;font-size:11px;white-space:normal;color:#f5a623">${esc(x)}</div>`).join('')}
    ${acct() ? `<div class="dim" style="padding:2px 10px 6px;font-size:11.5px">Cash <span class="pv">${money(acct().cash, 0)}</span> · buying power <span class="pv">${money(acct().buyingPower, 0)}</span></div>` : ''}
    <div class="msep"></div>
    <button data-a="broker">${st.broker === 'schwab' ? '✓ ' : ''}Trade on Schwab (live, real money)</button>
    <button data-a="paper">${st.broker !== 'schwab' ? '✓ ' : ''}Trade on the paper account</button>
    <button data-a="priv">${W.state.privacy ? '✓ ' : ''}Privacy mode (Alt+P)</button>
    <button data-a="ref">Refresh</button>
    <button data-a="check">Check Schwab connection…</button>
  </div>`);
  m.onclick = async e => {
    const b = e.target.closest('[data-acct],[data-a]'); if (!b) return; closePopover();
    if (b.dataset.acct) { W.state.liveAcct = b.dataset.acct; W.save(); renderPill(); loadFills(); loadOrders(); return; }
    if (b.dataset.a === 'broker') setBroker('schwab');
    if (b.dataset.a === 'paper') setBroker('paper');
    if (b.dataset.a === 'priv') privacy(!W.state.privacy);
    if (b.dataset.a === 'ref') refreshLive();
    if (b.dataset.a === 'check') checkSchwab();
  };
  popover(anchor, m);
}

async function checkSchwab() {
  const el = h(`<div class="dialog" style="width:640px"><div class="ph"><h3>Schwab connection check</h3></div><div class="pbody" id="chkBody"><div class="dim">Calling Schwab, one request at a time…</div></div>
    <div class="pfoot"><button class="btn" data-a="close">Close</button></div></div>`);
  el.onclick = e => { if (e.target.closest('[data-a=close]')) closeModal(); };
  modal(el);
  try {
    const j = await api('live/check');
    el.querySelector('#chkBody').innerHTML = `<table class="tbl" style="width:100%">${j.steps.map(s => `<tr><td style="width:22px">${s.ok ? '<span class="up">✓</span>' : '<span class="dn">✗</span>'}</td><td style="white-space:nowrap">${esc(s.name)}</td><td class="dim" style="white-space:nowrap">${s.ms} ms</td><td style="font-size:11.5px;white-space:normal;word-break:break-word">${esc(s.info)}</td></tr>`).join('')}</table>
      <p class="note">A ✗ on "account numbers" / "accounts" usually means the Schwab app lacks the "Accounts and Trading Production" product, or the login was made before it was added: log in again in the journal (Data → Charles Schwab). A ✗ only on some calls is Schwab's side; the workspace works around it (other ways to load the account, fills rebuilt from filled orders).</p>`;
  } catch (e) { el.querySelector('#chkBody').innerHTML = `<div class="dn">${esc(e.message)}</div>`; }
}

export async function setBroker(b) {
  if (b === 'schwab') {
    if (!L.configured || !acct()) { toast(L.err || 'No Schwab account loaded.', 'err'); return; }
    if (!(await confirmDialog('Trade live on Schwab?', `<p style="margin:0 0 6px">Orders from the chart, the order panel and the options ticket will go to <b>${esc(acct().label)}</b> — <b>real money</b>.</p><p class="note">Every order still asks for confirmation. Switch back to Paper from the Trade menu.</p>`, 'Trade live', 'sell'))) return;
  }
  W.state.broker = b; W.save(); syncTradeBtn(); W.orderLines && W.orderLines(); W.emit('broker', b);
  toast(b === 'schwab' ? `Live: orders go to Schwab ${acct().label}` : 'Paper trading');
}
export function syncTradeBtn() {
  const t = $('#tradeBtn .tag'); if (t) { t.textContent = isLive() ? 'LIVE' : 'Paper'; t.classList.toggle('live', isLive()); }
  const q = $('#quicktrade .qt-head');
  if (q) q.innerHTML = isLive() ? `<span>Schwab ${esc((acct() || {}).label || '')}</span><span class="tag live">LIVE · real money</span>` : '<span>Paper account</span><span class="dim">● Simulated</span>';
  if (W.state.side === 'order' && W.openSide) W.openSide('order', true);
}

// ---------------------------------------------------------------- orders (real money)
const occLabel = s => { const m = /^([A-Z.]+)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/.exec(s || ''); return m ? `${m[1]} ${m[3]}/${m[4]}/${m[2]} ${+m[6] / 1000}${m[5]}` : s; };

// order = {symbol, asset: 'stock'|'option', instruction, qty, type: MARKET|LIMIT|STOP|STOP_LIMIT, price, stop, duration}
export async function placeLive(order, est, opts = {}) {
  const a = acct(); if (!a) { toast('No Schwab account.', 'err'); return null; }
  const what = `${order.instruction.replace(/_/g, ' ')} ${order.qty} ${order.asset === 'option' ? occLabel(order.symbol) : order.symbol} ${order.type === 'MARKET' ? 'at market' : order.type === 'LIMIT' ? `limit ${order.price}` : order.type === 'STOP' ? `stop ${order.stop}` : `stop ${order.stop} limit ${order.price}`} · ${order.duration || 'DAY'}`;
  const ok = opts.confirm === false ? true : await confirmDialog('REAL MONEY — send to Schwab?', `<p style="margin:0 0 6px;font-size:15px"><b>${esc(what)}</b></p>
    <p style="margin:0 0 6px">Account <b>${esc(a.label)}</b>${est ? ` · about <b>${money(est, 0)}</b>` : ''}</p>
    <p class="note" style="color:#f23645">This is a live order in your Charles Schwab account.</p>`, 'Send live order', /^(BUY)/.test(order.instruction) ? 'buy' : 'sell');
  if (!ok) return null;
  try {
    const r = await api('live/order', { ...order, account: a.id, confirm: 'LIVE' });
    toast(`Sent to Schwab: ${what}${r.order.id ? ' · #' + r.order.id : ''}`, 'ok');
    if (r.order.id) watchOrder(a.id, r.order.id, what); else setTimeout(() => refreshLive(), 1000);
    return r.order;
  } catch (e) { toast('Schwab: ' + e.message, 'err'); return null; }
}
// The order watcher: right after an order is sent, its status every second (every 3 s after 30 s, up to 10 min) until it
// fills, is canceled, rejected or expires — then the fill price, and positions / fills / orders / campaign reloaded at once.
const watching = new Map();
export function watchOrder(acctId, id, what) {
  if (watching.has(id)) return;
  const t0 = Date.now(); let last = '';
  watching.set(id, true); W.emit('live');
  const step = async () => {
    let o = null;
    try { o = (await api(`live/order?account=${acctId}&id=${encodeURIComponent(id)}`)).order; } catch (e) { /* try again */ }
    const st = o && o.status || '';
    if (st && st !== last) {
      last = st;
      if (o.filled > 0 && st !== 'FILLED') toast(`Schwab #${id}: ${o.filled} of ${o.qty} filled${o.fillPrice ? ' @ ' + o.fillPrice : ''}`);
      loadOrders();
    }
    if (/FILLED|CANCELED|REJECTED|EXPIRED|REPLACED/.test(st)) {
      watching.delete(id);
      if (st === 'FILLED') toast(`Filled: ${what}${o.fillPrice ? ' @ ' + o.fillPrice : ''} (${((Date.now() - t0) / 1000).toFixed(1)} s)`, 'ok');
      else toast(`Schwab #${id} ${st.toLowerCase()}${o.why ? ': ' + o.why : ''}`, st === 'CANCELED' ? '' : 'err');
      await refreshLive();
      return;
    }
    const age = Date.now() - t0;
    if (age > 600000) { watching.delete(id); return; }
    setTimeout(step, age < 30000 ? 1000 : 3000);
  };
  setTimeout(step, 700);
}
export const watchingOrders = () => watching.size;

export async function cancelLive(id, opts = {}) {
  const a = acct(); if (!a) return;
  if (opts.confirm !== false && !(await confirmDialog('Cancel the Schwab order?', `Order #${esc(id)} in ${esc(a.label)}.`, 'Cancel order', 'sell'))) return;
  try { await api('live/cancel', { account: a.id, id }); toast('Cancel sent'); watchOrder(a.id, String(id), `order #${id}`); } catch (e) { toast('Schwab: ' + e.message, 'err'); }
}

// the chart's quick buy / sell and the order panel, in live mode (stocks)
export async function placeStockLive(req, opts = {}) {
  if (req.sl || req.tp) { toast('Live orders: stop-loss / take-profit brackets aren\'t sent yet — place the stop as its own order.', 'err'); return null; }
  const a = acct(), pos = a && a.positions.find(p => p.symbol === req.symbol && p.asset === 'stock');
  const q = pos ? pos.qty : 0;
  const instruction = req.side === 'buy' ? (q < 0 ? 'BUY_TO_COVER' : 'BUY') : (q > 0 ? 'SELL' : 'SELL_SHORT');
  const type = !req.type || req.type === 'market' ? 'MARKET' : req.type.toUpperCase();
  const px = req.price || W.quotes[req.symbol]?.last || pos?.mark;
  return placeLive({ symbol: req.symbol, asset: 'stock', instruction, qty: req.qty, type, price: type === 'LIMIT' ? req.price : undefined, stop: type === 'STOP' ? req.price : undefined, duration: req.duration }, px ? px * req.qty : null, opts);
}

// option ticket in live mode: open or close depending on the position held
export async function placeOptionLive(occ, side, qty, limit, { type, stop, duration } = {}) {
  const a = acct(), pos = a && a.positions.find(p => p.symbol === occ);
  const held = pos ? pos.qty : 0;
  const instruction = side === 'buy' ? (held < 0 ? 'BUY_TO_CLOSE' : 'BUY_TO_OPEN') : (held > 0 ? 'SELL_TO_CLOSE' : 'SELL_TO_OPEN');
  const t = type || (limit ? 'LIMIT' : 'MARKET');
  const px = t === 'LIMIT' || t === 'STOP_LIMIT' ? limit : undefined, st = t === 'STOP' || t === 'STOP_LIMIT' ? stop : undefined;
  return placeLive({ symbol: occ, asset: 'option', instruction, qty, type: t, price: px, stop: st, duration: duration || 'DAY' }, (px || st || pos?.mark || 0) * qty * 100 || null);
}

// ---------------------------------------------------------------- the chart
export function liveLines(sym) {
  const out = [], a = acct(); if (!a) return out;
  // the average purchase price: the stock on its chart, an option contract on its option chart
  for (const p of a.positions.filter(p => String(p.symbol).replace(/\s+/g, '') === sym)) {
    const q = W.state.privacy ? '••' : `${p.qty > 0 ? '+' : ''}${+(+p.qty).toFixed(4)}${p.asset === 'option' ? '' : ' sh'}`;
    out.push({ id: 'livepos:' + sym, kind: 'position', price: p.avg, color: p.pnl >= 0 ? '#089981' : '#f23645', label: `AVG ${(+p.avg).toFixed(p.avg >= 1 ? 2 : 4)} · ${q} · ${p.pnl >= 0 ? '+' : ''}${money(p.pnl)}` });
  }
  for (const o of L.orders.filter(o => o.symbol === sym && o.asset === 'stock' && /WORKING|PENDING|QUEUED|ACCEPTED|AWAITING/.test(o.status || ''))) {
    const px = o.type === 'STOP' ? o.stop : o.price; if (px == null) continue;
    out.push({ id: 'live:' + o.id, kind: 'order', price: px, cancelable: !!o.cancelable, color: '#2962ff', label: `SCHWAB ${o.instruction} ${o.type} ${W.state.privacy ? '••' : o.qty}` });
  }
  return out;
}

function execs() {
  if (!W.chart) return;
  const sym = W.tab().symbol, out = [];
  for (const f of L.fills) {
    if (f.symbol !== sym && f.underlying !== sym) continue;
    const t = Math.floor(Date.parse(f.t) / 1000); if (!Number.isFinite(t)) continue;
    const buy = f.qty > 0, opt = f.asset === 'option';
    const act = opt ? (buy ? (f.effect === 'closing' ? 'BTC' : 'BTO') : (f.effect === 'closing' ? 'STC' : 'STO')) : (buy ? 'B' : 'S');
    out.push({ t, price: opt ? null : f.price, buy, label: opt ? `${act} ${Math.abs(f.qty)} ${f.strike}${f.cp}` : `${act} ${Math.abs(f.qty)} @ ${f.price}`, short: opt ? `${act} ${f.strike}${f.cp}` : act });
  }
  W.chart.setExecs(out);
}

// ---------------------------------------------------------------- the positions dock (left, under the equity)
// an option's stock: last price and the day's change (live from the quotes)
function undPx(u) {
  const q = W.quotes[u]; if (!q || q.last == null) return '';
  const ch = q.prev ? (q.last - q.prev) / q.prev * 100 : null;
  return `${esc(u)} ${fmtPrice(q.last, priceDigits(q.last))}${ch == null ? '' : ` <i class="${ch >= 0 ? 'up' : 'dn'}">${ch >= 0 ? '+' : ''}${ch.toFixed(1)}%</i>`}`;
}
W.on('quotes', () => { for (const e of document.querySelectorAll('#posdock .pd-u')) e.innerHTML = undPx(e.dataset.u); });
const undSym = s => { const m = /^([A-Z.]{1,6})\d{6}[CP]\d{8}$/.exec(s || ''); return m ? m[1] : s; };
// positions by stock: the stock (if held) and the options on it
function groups(ps) {
  const m = new Map();
  for (const p of ps) { const u = p.underlying || undSym(p.symbol); const g = m.get(u) || m.set(u, { und: u, stock: null, opts: [], items: [] }).get(u); g.items.push(p); if (p.asset === 'option') g.opts.push(p); else g.stock = p; }
  for (const g of m.values()) g.opts.sort((a, b) => (a.exp || '').localeCompare(b.exp || '') || a.strike - b.strike);
  return [...m.values()].sort((a, b) => a.und.localeCompare(b.und));
}
function renderDock() {
  const el = $('#posdock'); if (!el) return;
  const a = acct(), on = W.state.posDock !== false && !!a;
  el.hidden = !on; const b = $('#posBtn'); if (b) b.classList.toggle('on', on);
  if (!on) return;
  const ps = a.positions.slice().sort((x, y) => (x.underlying || '').localeCompare(y.underlying || '') || (x.symbol < y.symbol ? -1 : 1));
  const tot = ps.reduce((s, p) => s + p.pnl, 0), sym = W.tab().symbol;
  el.innerHTML = `<div class="pd-head"><b>Positions</b><span class="dim">${esc(a.label)}</span><span class="tag live">LIVE</span><span class="grow"></span><button class="icon-btn" data-pd="ref" title="Refresh">⟳</button><button class="icon-btn" data-pd="hide" title="Hide (the list button next to the equity shows it again)">✕</button></div>
    <div class="pd-list">${groups(ps).map(g => {
      const st = g.stock, opts = g.opts, gp = g.items.reduce((x, p) => x + p.pnl, 0);
      // the stock (held or not) as the group's row, the options you hold on it underneath
      return `<div class="pd-row pd-grp${g.und === undSym(sym) ? ' cur' : ''}" data-pd-pos="${esc(st ? st.symbol : g.und)}" data-und="${esc(g.und)}" title="Open ${esc(g.und)} on the chart">
        <div class="pd-l"><b>${esc(g.und)}</b> ${st ? '' : '<span class="dim">options</span>'}</div><div class="pd-q ${st ? (st.qty > 0 ? 'up' : 'dn') : ''} pv">${st ? (st.qty > 0 ? '+' : '') + (+st.qty.toFixed(4)) + ' sh' : ''}</div>
        <div class="pd-v"><span class="pd-u" data-u="${esc(g.und)}">${undPx(g.und)}</span> ${st ? `<span class="dim">${money(st.value, 0)}</span> ` : ''}<b class="${gp > 0 ? 'up' : gp < 0 ? 'dn' : ''}">${gp > 0 ? '+' : ''}${money(gp, 0)}</b></div></div>`
        + opts.map(p => `<div class="pd-row pd-sub${p.symbol === sym ? ' cur' : ''}" data-pd-pos="${esc(p.symbol)}" data-und="${esc(g.und)}" title="Open on the chart with the option chain on this contract">
        <div class="pd-l"><span class="pd-tree">└</span>${esc((p.exp || '').slice(5).replace('-', '/'))}/${esc((p.exp || '').slice(2, 4))} <b>${p.strike}${p.cp}</b></div><div class="pd-q ${p.qty > 0 ? 'up' : 'dn'} pv">${p.qty > 0 ? '+' : ''}${+p.qty.toFixed(4)}</div>
        <div class="pd-v"><span class="dim">${money(p.value, 0)}</span> <b class="${p.pnl > 0 ? 'up' : p.pnl < 0 ? 'dn' : ''}">${p.pnl > 0 ? '+' : ''}${money(p.pnl, 0)}</b></div></div>`).join('');
    }).join('') || '<div class="dim" style="padding:10px">No positions.</div>'}</div>
    <div class="pd-foot"><span class="dim">${ps.length} position${ps.length === 1 ? '' : 's'} · open P&L</span><b class="${tot >= 0 ? 'up' : 'dn'}">${tot >= 0 ? '+' : ''}${money(tot, 0)}</b></div>
    <div class="pd-news" id="pdNews"></div>`;
  renderNews();
}

// ---- news for the stock on the chart (Alpaca news API = Benzinga), under the positions; refreshed every 2 minutes -----
const NEWS = { sym: null, d: null, at: 0, open: null, busy: false };
const newsSym = () => { const s = W.tab().symbol || ''; const m = /^([A-Z.]{1,6})\d{6}[CP]\d{8}$/.exec(s); return m ? m[1] : s; };   // an option chart: its stock's news
async function loadNews(force) {
  const sym = newsSym();
  if (!sym || /\/|^(NQ|ES)/.test(sym)) { NEWS.sym = sym; NEWS.d = { items: [], error: 'No news for this market.' }; renderNews(); return; }
  if (!force && NEWS.sym === sym && Date.now() - NEWS.at < 120000) return;
  if (NEWS.busy) return;
  NEWS.busy = true;
  try { NEWS.d = await api(`news?symbol=${encodeURIComponent(sym)}&limit=30`); }
  catch (e) { NEWS.d = { items: [], error: e.message }; }
  NEWS.busy = false; NEWS.sym = sym; NEWS.at = Date.now();
  renderNews();
}
function ago(t) {
  const s = (Date.now() - Date.parse(t)) / 1000;
  return s < 3600 ? Math.max(1, Math.round(s / 60)) + 'm' : s < 86400 ? Math.round(s / 3600) + 'h' : Math.round(s / 86400) + 'd';
}
function renderNews() {
  const el = $('#pdNews'); if (!el) return;
  const sym = newsSym();
  if (NEWS.sym !== sym) { el.innerHTML = `<div class="pd-head"><b>News</b><span class="dim">${esc(sym || '')}</span></div><div class="dim" style="padding:10px">Loading…</div>`; loadNews(); return; }
  const d = NEWS.d || { items: [] }, keep = el.querySelector('.pd-nlist')?.scrollTop || 0;
  el.innerHTML = `<div class="pd-head"><b>News</b><span class="dim">${esc(sym)}${d.source ? ' · ' + esc(d.source) : ''}</span><span class="grow"></span><button class="icon-btn" data-nw="ref" title="Refresh">⟳</button></div>
    <div class="pd-nlist">${d.error ? `<div class="dim" style="padding:10px">${esc(d.error)}</div>` : ''}${(d.items || []).map(n => `<div class="nw-row${NEWS.open === n.id ? ' open' : ''}" data-nw-id="${esc(String(n.id))}">
      <div class="nw-h">${esc(n.headline || '')}</div>
      <div class="nw-m dim"><span>${ago(n.t)}</span> · <span>${esc(n.source || '')}</span>${(n.symbols || []).length > 1 ? ` · <span>${esc(n.symbols.slice(0, 5).join(' '))}</span>` : ''}${n.url ? ` · <a href="${esc(n.url)}" target="_blank" rel="noopener">open ↗</a>` : ''}</div>
      ${NEWS.open === n.id && n.summary ? `<div class="nw-s">${esc(n.summary)}</div>` : ''}</div>`).join('') || (d.error ? '' : '<div class="dim" style="padding:10px">No recent news.</div>')}</div>`;
  const nl = el.querySelector('.pd-nlist'); if (nl) nl.scrollTop = keep;
}

async function focusPos(sym, und) {
  if (W.tab().symbol !== und) await W.setSymbol(und);
  const p = (acct()?.positions || []).find(x => x.symbol === sym);
  if (p && p.asset === 'option') {
    W.openSide && W.openSide('options', true);
    const o = await import('./options.js'); o.selectPos(sym);
  }
  renderDock();
}

export function mountLive() {
  const top = $('.topbar'), brand = top.querySelector('.brand');
  const box = h(`<div class="eqbox"><button class="pill eq" id="eqPill"><span class="dim">Schwab …</span></button><button class="icon-btn" id="posBtn" title="Positions (left panel)"><svg viewBox="0 0 24 24"><path d="M4 6h16M4 12h16M4 18h10"/></svg></button><button class="icon-btn" id="privBtn" title="Privacy mode"><svg viewBox="0 0 24 24"><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/><path class="slash" d="M4 4l16 16"/></svg></button></div>`);
  brand.after(box);
  $('#eqPill').onclick = e => pillMenu(e.currentTarget);
  $('#privBtn').onclick = () => privacy(!W.state.privacy);
  $('#posBtn').onclick = () => { W.state.posDock = W.state.posDock === false; W.save(); renderDock(); W.chart && setTimeout(() => W.chart.resize && W.chart.resize(), 30); };
  $('#posdock') && $('#posdock').addEventListener('click', e => {
    if (e.target.closest('[data-nw=ref]')) { loadNews(true); return; }
    if (e.target.closest('a')) return;
    const r = e.target.closest('[data-nw-id]'); if (r) { const id = r.dataset.nwId; NEWS.open = String(NEWS.open) === id ? null : (NEWS.d.items.find(x => String(x.id) === id) || {}).id; renderNews(); }
  });
  W.on('tab', () => renderNews());
  setInterval(() => { if (!document.hidden && $('#pdNews')) loadNews(); }, 120000);
  $('#posdock') && ($('#posdock').onclick = e => {
    const b = e.target.closest('[data-pd]');
    if (b) { if (b.dataset.pd === 'hide') { W.state.posDock = false; W.save(); renderDock(); setTimeout(() => W.chart && W.chart.resize && W.chart.resize(), 30); } if (b.dataset.pd === 'ref') refreshLive(); return; }
    const r = e.target.closest('[data-pd-pos]'); if (r) focusPos(r.dataset.pdPos, r.dataset.und);
  });
  W.on('live', renderDock); W.on('privacy', renderDock);
  document.addEventListener('keydown', e => { if (e.altKey && (e.key === 'p' || e.key === 'P' || e.code === 'KeyP')) { e.preventDefault(); privacy(!W.state.privacy); } });
  W.on('tab', () => { execs(); });
  let lastSym = null;
  setInterval(() => { const s = W.tab().symbol; if (s !== lastSym) { lastSym = s; execs(); W.orderLines && W.orderLines(); renderDock(); } }, 800);   // a new symbol on the chart
  W.state.broker = 'paper';                              // live trading is switched on per session, never restored
  privacy(); syncTradeBtn();
  loadAccounts().then(() => { syncTradeBtn(); loadFills(); loadOrders(); });
  // background: positions every 20 s, orders every 10 s (every 3 s while one is working), fills every 60 s
  setInterval(() => loadAccounts(), 20000);
  let tick = 0;
  setInterval(() => { tick++; const busy = L.orders.some(o => /WORKING|PENDING|QUEUED|ACCEPTED|AWAITING/.test(o.status || '')); if (busy || tick % 3 === 0) loadOrders(); }, 3300);
  setInterval(() => { loadFills(); }, 60000);
  // orders still working when the page opens get watched too
  setTimeout(() => { const a = acct(); if (a) for (const o of L.orders) if (/WORKING|PENDING|QUEUED|ACCEPTED|AWAITING/.test(o.status || '')) watchOrder(a.id, o.id, `${o.instruction} ${o.qty} ${o.symbol}`); }, 5000);
}
