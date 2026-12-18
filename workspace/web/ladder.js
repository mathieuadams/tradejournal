// Active Trader: a price ladder like thinkorswim's. One row per tick around the last price: today's volume at each
// price, your working buy / sell orders, the bid size on the bid's row and the ask size on the ask's row.
// Click the Buy column: a buy limit under the ask (a buy stop above it); the Sell column: a sell limit over the bid (a sell
// stop under it). Click one of your orders to cancel it. Orders go to Charles Schwab (real money): each one asks first,
// unless "auto send" is ticked.
import { W } from './ctx.js';
import { esc, api, toast, money } from './util.js';
import { fmtVol } from './chart.js';
import { acct, placeStockLive, placeLive, cancelLive } from './live.js';

const WORKING = /WORKING|PENDING|QUEUED|ACCEPTED|AWAITING/;
const L = { sym: null, l1: null, vol: new Map(), center: null, rows: 41, tick: null, auto: false, timer: null, volAt: 0, el: null };
const undOf = s => { const m = /^([A-Z.]{1,6})\d{6}[CP]\d{8}$/.exec(s || ''); return m ? m[1] : s; };
const st = () => W.state.ladder || (W.state.ladder = { qty: 1, tick: 0, auto: false });
const f2 = (x, d = 2) => x == null ? '—' : (+x).toFixed(d);
const autoTick = p => p >= 1 ? 0.01 : 0.0001;
const tick = () => +st().tick || autoTick((L.l1 && L.l1.last) || 100);
const dec = t => (String(t).split('.')[1] || '').length;
const snap = (p, t) => Math.round(p / t) * t;
const key = (p, t) => snap(p, t).toFixed(dec(t));

export function mountLadder(el) {
  L.el = el;
  el.innerHTML = '<div class="ph"><h3>Active Trader</h3><span class="grow"></span><button class="icon-btn x" data-a="close" title="Close">✕</button></div><div id="atBody" class="at"></div>';
  el.querySelector('[data-a=close]').onclick = () => W.openSide('ladder');
  L.sym = null; render(); poll();
  clearInterval(L.timer);
  L.timer = setInterval(() => { if (!el.isConnected) return clearInterval(L.timer); if (!document.hidden) poll(); }, 1000);
}

async function poll() {
  const sym = undOf(W.tab().symbol);
  if (sym !== L.sym) { L.sym = sym; L.l1 = null; L.vol = new Map(); L.center = null; L.volAt = 0; render(); }
  try { L.l1 = await api(`l1?symbol=${encodeURIComponent(sym)}`); } catch { /* next second */ }
  if (Date.now() - L.volAt > 30000) { L.volAt = Date.now(); volume(sym); }
  if (L.l1 && L.l1.last != null) {
    const t = tick(), c = L.center, half = (L.rows - 1) / 2;
    if (c == null || Math.abs(L.l1.last - c) / t > half - 4) L.center = snap(L.l1.last, t);   // keep the price on screen
  }
  render();
}
// today's volume at each price: the 1-minute bars since midnight New York (each bar's volume at its close)
async function volume(sym) {
  try {
    const j = await api(`bars?symbol=${encodeURIComponent(sym)}&tf=1m&limit=1000`);
    const d0 = new Date().toLocaleDateString('en-CA', { timeZone: 'America/New_York' });
    const m = new Map(), t = tick();
    for (const b of j.bars) if (new Date(b[0] * 1000).toLocaleDateString('en-CA', { timeZone: 'America/New_York' }) === d0) { const k = key(b[4], t); m.set(k, (m.get(k) || 0) + (b[5] || 0)); }
    if (sym === L.sym) { L.vol = m; render(); }
  } catch { /* later */ }
}

function myOrders() {
  const k = s => String(s || '').replace(/\s+/g, '');
  return ((W.live || {}).orders || []).filter(o => WORKING.test(o.status || '') && k(o.symbol) === L.sym && o.asset !== 'option');
}
function position() {
  const a = acct(), p = a && a.positions.find(x => x.symbol === L.sym && x.asset === 'stock');
  return p || null;
}

function render() {
  const el = L.el && L.el.querySelector('#atBody'); if (!el) return;
  const s = st(), q = L.l1 || {}, t = tick(), d = dec(t), pos = position(), a = acct();
  const keepScroll = el.querySelector('.at-grid')?.scrollTop;
  if (!el.dataset.built || el.dataset.sym !== L.sym) {
    el.dataset.built = '1'; el.dataset.sym = L.sym || '';
    el.innerHTML = `<div class="at-top"><b class="at-sym">${esc(L.sym || '')}</b><span class="dim at-acct">${a ? 'Schwab ' + esc(a.label) : 'Schwab not connected'}</span></div>
      <div class="at-btns"><button class="at-b buy" data-at="bmkt">Buy MKT</button><button class="at-b sell" data-at="smkt">Sell MKT</button>
        <button class="at-b" data-at="cancel">Cancel all</button><button class="at-b" data-at="flat">Flatten</button></div>
      <div class="at-qty"><span class="dim">Qty</span><input id="atQty" type="number" min="1" step="1" value="${s.qty || 1}">
        ${[1, 5, 10, 25, 100].map(n => `<button class="at-q" data-q="${n}">${n}</button>`).join('')}
        <label class="at-auto" title="Send ladder orders without the confirmation"><input type="checkbox" id="atAuto" ${s.auto ? 'checked' : ''}> auto send</label></div>
      <div class="at-qty"><span class="dim">Tick</span><select id="atTick">${[[0, 'Auto'], [0.01, '0.01'], [0.05, '0.05'], [0.1, '0.10'], [0.25, '0.25'], [0.5, '0.50'], [1, '1.00']].map(([v, n]) => `<option value="${v}" ${+s.tick === v ? 'selected' : ''}>${n}</option>`).join('')}</select>
        <button class="at-q" data-at="center" title="Center on the last price">Center</button><span class="grow"></span><span class="dim" id="atSpread"></span></div>
      <div class="at-stats" id="atStats"></div>
      <div class="at-head"><span>Volume</span><span>Buy orders</span><span>Bid size</span><span>Price</span><span>Ask size</span><span>Sell orders</span></div>
      <div class="at-grid" id="atGrid"></div>`;
    wire(el);
  }
  const auto = el.querySelector('#atAuto'); if (auto) auto.checked = !!s.auto;
  const pl = pos ? pos.pnl : 0;
  el.querySelector('#atStats').innerHTML = `<div><span class="dim">Position</span><b class="${pos && pos.qty > 0 ? 'up' : pos && pos.qty < 0 ? 'dn' : ''}">${pos ? (pos.qty > 0 ? '+' : '') + pos.qty : 0}</b></div>
    <div><span class="dim">Avg price</span><b>${pos ? f2(pos.avg) : 'N/A'}</b></div><div><span class="dim">P/L open</span><b class="${pl > 0 ? 'up' : pl < 0 ? 'dn' : ''}">${pos ? money(pl) : '0'}</b></div>
    <div><span class="dim">Last</span><b>${f2(q.last, Math.max(2, d))}</b></div>`;
  el.querySelector('#atSpread').textContent = q.bid != null && q.ask != null ? `${f2(q.bid, Math.max(2, d))} × ${f2(q.ask, Math.max(2, d))}` : '';
  const grid = el.querySelector('#atGrid');
  if (L.center == null) { grid._html = ''; grid.innerHTML = `<div class="dim" style="padding:14px">${L.sym ? 'Waiting for a quote…' : ''}</div>`; return; }
  const half = (L.rows - 1) / 2, ords = myOrders(), maxV = Math.max(1, ...L.vol.values());
  const at = new Map(); for (const o of ords) { const px = o.price ?? o.stop; if (px == null) continue; const k = key(px, t); (at.get(k) || at.set(k, []).get(k)).push(o); }
  const bidK = q.bid != null ? key(q.bid, t) : null, askK = q.ask != null ? key(q.ask, t) : null, lastK = q.last != null ? key(q.last, t) : null, avgK = pos ? key(pos.avg, t) : null;
  let html = '';
  for (let i = half; i >= -half; i--) {
    const p = L.center + i * t, k = key(p, t), v = L.vol.get(k) || 0;
    const os = at.get(k) || [], buys = os.filter(o => /^BUY/.test(o.instruction || '')), sells = os.filter(o => /^SELL/.test(o.instruction || ''));
    const cell = (list, side) => list.length ? list.map(o => `<span class="at-ord ${side}" data-cancel="${esc(o.id)}" title="${esc((o.instruction || '').replace(/_/g, ' ').toLowerCase())} ${o.qty} ${(o.type || '').toLowerCase()} · click to cancel">${o.qty - (o.filled || 0)}${o.type && o.type.startsWith('STOP') ? ' STP' : ''} ✕</span>`).join('') : '';
    html += `<div class="at-row${k === lastK ? ' last' : ''}${k === avgK ? ' avg' : ''}" data-p="${k}">
      <span class="at-vol"><i style="width:${(v / maxV * 100).toFixed(1)}%"></i><em>${v && v / maxV > 0.3 ? fmtVol(v) : ''}</em></span>
      <span class="at-buy" data-side="buy">${cell(buys, 'buy')}</span>
      <span class="at-bid">${k === bidK && q.bidSize != null ? q.bidSize : ''}</span>
      <span class="at-px">${(+k).toFixed(Math.max(2, d))}</span>
      <span class="at-ask">${k === askK && q.askSize != null ? q.askSize : ''}</span>
      <span class="at-sell" data-side="sell">${cell(sells, 'sell')}</span></div>`;
  }
  if (grid._html !== html) { grid._html = html; grid.innerHTML = html; }   // unchanged: no rebuild (a click is never lost)
  if (keepScroll != null) grid.scrollTop = keepScroll;
}

function wire(el) {
  el.onclick = async e => {
    const c = e.target.closest('[data-cancel]');
    if (c) { await cancelLive(c.dataset.cancel, { confirm: !st().auto ? undefined : false }); return; }
    const qb = e.target.closest('[data-q]'); if (qb) { st().qty = +qb.dataset.q; W.save(); el.querySelector('#atQty').value = st().qty; return; }
    const b = e.target.closest('[data-at]');
    if (b) {
      const a = b.dataset.at, qty = Math.max(1, Math.floor(st().qty || 1));
      if (a === 'center') { L.center = L.l1 && L.l1.last != null ? snap(L.l1.last, tick()) : L.center; render(); }
      if (a === 'bmkt' || a === 'smkt') await send(a === 'bmkt' ? 'buy' : 'sell', qty, 'market');
      if (a === 'cancel') { const os = myOrders(); if (!os.length) return toast('No working orders on ' + L.sym); for (const o of os) await cancelLive(o.id, { confirm: os.length > 1 || st().auto ? false : undefined }); }
      if (a === 'flat') {
        const p = position(); if (!p || !p.qty) return toast('No ' + L.sym + ' position');
        await placeLive({ symbol: L.sym, asset: 'stock', instruction: p.qty > 0 ? 'SELL' : 'BUY_TO_COVER', qty: Math.abs(p.qty), type: 'MARKET' }, Math.abs(p.qty) * (L.l1?.last || p.mark || 0), { confirm: st().auto ? false : undefined });
      }
      return;
    }
    const cell = e.target.closest('[data-side]'), row = e.target.closest('[data-p]');
    if (!cell || !row) return;
    const px = +row.dataset.p, side = cell.dataset.side, q = L.l1 || {}, qty = Math.max(1, Math.floor(st().qty || 1));
    // buy: a limit at or under the ask, a stop above it · sell: a limit at or over the bid, a stop under it
    const type = side === 'buy' ? (q.ask != null && px > q.ask ? 'stop' : 'limit') : (q.bid != null && px < q.bid ? 'stop' : 'limit');
    await send(side, qty, type, px);
  };
  el.onchange = e => {
    if (e.target.id === 'atQty') { st().qty = Math.max(1, Math.floor(+e.target.value || 1)); W.save(); }
    if (e.target.id === 'atAuto') {
      if (e.target.checked && !confirm('Auto send: ladder clicks go to Schwab right away, without a confirmation. Real money. Turn it on?')) { e.target.checked = false; return; }
      st().auto = e.target.checked; W.save();
    }
    if (e.target.id === 'atTick') { st().tick = +e.target.value; W.save(); L.center = null; L.volAt = 0; poll(); }
  };
  el.querySelector('#atGrid').onwheel = e => { if (L.center == null) return; e.preventDefault(); L.center += Math.sign(e.deltaY) * -3 * tick(); render(); };
}

async function send(side, qty, type, price) {
  if (!acct()) return toast('Connect Charles Schwab first (the Trade menu).', 'err');
  const o = await placeStockLive({ symbol: L.sym, side, qty, type, price: type === 'market' ? undefined : +price.toFixed(dec(tick()) || 2) }, { confirm: st().auto ? false : undefined });
  if (o) setTimeout(poll, 800);
}
W.on('live', () => { if (L.el && L.el.isConnected) render(); });
W.on('tab', () => { if (L.el && L.el.isConnected) poll(); });
