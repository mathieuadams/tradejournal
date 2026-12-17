// Duomo Method overlay: the journal's engine (Swing → Duomo) run over the chart's dates, drawn candle by candle for the
// chart's own timeframe — levels, 13 EMA, pivots, structure, Type 1 / 2 / 3 closes, setups taken or skipped (and why),
// trades. Forex majors only. The multi-timeframe view (mtf.js) uses the same engine answer for its four charts.
import { W } from './ctx.js';
import { h, esc, toast, journalApi, api, popover } from './util.js';

export const FX = ['EURUSD', 'GBPUSD', 'USDJPY', 'AUDUSD', 'USDCAD', 'USDCHF', 'NZDUSD'];
export const FAMS = [['swing', 'Swings', '#2962ff'], ['darvas', 'Darvas boxes', '#9c27b0'], ['sd', 'Supply / demand', '#ff9800'], ['rz', 'Reversal zones', '#f23645'], ['ema', '13 EMA', '#26a69a'], ['fib', 'Fib ABCD (127.2 / 161.8)', '#e040fb'], ['trend', 'Trend lines', '#00bcd4']];
const ENG = { '15m': 'M15', '1h': 'H1', '4h': 'H4', '1D': 'D1', '1W': 'W1' };
export const engTf = tf => ENG[tf] || null;
const ORDER = ['W1', 'D1', 'H4', 'H1', 'M15'];
let cur = null, busy = false, lastErr = '';

export const O = () => {
  const o = (W.state.duomo ||= { on: false });
  const first = !o.fam;
  const def = { conf: false, skipped: false, pivots: false, struct: true, trades: true, labels: false, higher: false, mode: 'context', tfs: 'W1,D1,H4,H1', work: 'H1', fam: {}, near: 3 };
  for (const [k, x] of Object.entries(def)) o[k] ??= x;
  for (const [k] of FAMS) o.fam[k] ??= first ? k === 'swing' : true;
  if (!o.v2) { o.v2 = true; for (const [k] of FAMS) o.fam[k] = k === 'swing'; o.pivots = false; o.near = 3; }   // once: the lighter default
  if (!o.v4) { o.v4 = true; o.fam.trend = true; }
  if (!o.v3) { o.v3 = true; o.fam.fib = true; }
  return o;
};
const day = t => new Date(t * 1000).toISOString().slice(0, 10);

// One timeframe's slice of the engine's answer, for Chart.setDuomo.
export function viewFor(d, tf) {
  const x = d.tfs[tf]; if (!x) return null;
  const hi = ORDER.slice(0, ORDER.indexOf(tf));
  const gap = ORDER.indexOf(d.work) - ORDER.indexOf(tf);                 // trades on the entry chart and the one above only
  return { tf, work: d.work, levels: x.levels, pivots: x.pivots, struct: x.struct, ema: x.ema, events: d.events.filter(e => e.tf === tf), trades: gap <= 1 ? d.trades : [],
    extra: hi.flatMap(k => (d.tfs[k] || {}).levels || []), tl: x.tl || [], tlExtra: hi.flatMap(k => (d.tfs[k] || {}).tl || []),
    tlBy: Object.fromEntries(ORDER.filter(k => d.tfs[k]).map(k => [k, d.tfs[k].tl || []])) };
}

// The engine over [from, to] (dates), for the ladder `tfs` with entries on `work`.
// (the first time for a pair, the journal downloads its history in the background: we wait, showing the progress)
let noWorker = false;
export async function inspect(sym, from, to, tfs, work, mode, onWait = () => {}) {
  const t0 = Date.now();
  for (;;) {
    const qs = `duomo/inspect?pair=${sym}&from=${from}&to=${to}&mode=${mode}&tfs=${encodeURIComponent(tfs)}&work=${work}`;
    let r;                                                               // on this server's worker; the journal's Lambda if it's down
    try { r = noWorker ? null : await api('jx/' + qs); } catch (e) { if (!/worker unavailable|HTTP 404/.test(e.message)) throw e; noWorker = true; }
    if (!r) r = await journalApi('/' + qs);
    if (!r.pending) return r;
    if (Date.now() - t0 > 15 * 60000) throw new Error('The history download is taking too long: try again in a few minutes.');
    onWait(r.msg);
    await new Promise(res => setTimeout(res, 5000));
  }
}

export function rangeOf(chart, maxDays) {
  const B = chart.bars; if (!B.length) return null;
  const a = Math.max(0, Math.floor(chart.view.a)), b = Math.min(B.length - 1, Math.ceil(chart.view.b));
  let t0 = B[a].t, t1 = B[b].t;
  if (t1 - t0 > maxDays * 86400) t0 = t1 - maxDays * 86400;
  if (t1 - t0 < 7 * 86400) t0 = t1 - 7 * 86400;                         // at least a week           // the engine answers a limited window: the right end
  return [day(t0), day(t1)];
}

function push() { const o = O(), tf = engTf(W.tab().tf); W.chart.setDuomo(o.on && cur && tf ? { v: viewFor(cur, tf), o } : null); }

export async function load() {
  const o = O(), sym = W.tab().symbol, tf = engTf(W.tab().tf);
  if (!o.on) { cur = null; push(); sync(); return; }
  if (!FX.includes(sym)) { cur = null; push(); lastErr = `Duomo runs on the forex majors: ${FX.join(', ')}.`; sync(); return; }
  if (!tf) { cur = null; push(); lastErr = 'Use 15m, 1h, 4h, 1D or 1W.'; sync(); return; }
  if (ORDER.indexOf(tf) > ORDER.indexOf(o.work)) { cur = null; push(); lastErr = `Entries are on ${o.work}: use ${o.work} or higher (or change the working timeframe).`; sync(); return; }
  const tfs = [...new Set([...o.tfs.split(','), tf, o.work])].join(',');
  const r = rangeOf(W.chart, o.work === 'M15' ? 21 : 62); if (!r || busy) return;
  busy = true; lastErr = ''; sync('Running the engine…');
  try {
    cur = await inspect(sym, r[0], r[1], tfs, o.work, o.mode, m => { sync(m); const d = document.getElementById('dMsg'); if (d) d.textContent = m; });
    const d = document.getElementById('dMsg'); if (d) { d.textContent = `${sym} · engine ready · ${cur.events.length} candles with closes, ${cur.trades.length} trades`; d.style.color = ''; }
    const tk = cur.trades.filter(t => t.te >= Date.parse(r[0]) / 1000);
    o.summary = `${sym} ${r[0]} → ${r[1]} · ladder ${cur.higher.join(' › ')} › ${cur.work} · ${tk.length} trades (${tk.reduce((s, t) => s + t.R, 0).toFixed(1)} R) · ${o.mode} exits`;
  } catch (e) {
    cur = null; lastErr = e.message; toast('Duomo: ' + e.message, 'err'); console.error('Duomo overlay', e);
    const d = document.getElementById('dMsg'); if (d) { d.textContent = 'Overlay: ' + e.message; d.style.color = '#ff6b76'; }
  }
  finally { busy = false; push(); sync(); }
}

// the layer list under the top bar (Duomo page): click a chip to show / hide that layer
const CHIPS = [['fam.swing', 'Support / resistance', '#2962ff'], ['fam.darvas', 'Darvas boxes', '#9c27b0'], ['fam.sd', 'Supply / demand', '#ff9800'], ['fam.rz', 'Reversal zones', '#f23645'], ['fam.fib', 'Fib ABCD', '#e040fb'], ['fam.trend', 'Trend lines', '#00bcd4'], ['tlMicro', 'Micro trend lines', '#00bcd4'], ['tlAll', 'Trend lines over time', '#00bcd4'],
  ['fam.ema', '13 EMA', '#26a69a'], ['higher', 'Higher-TF levels', '#888'], ['pivots', 'Pivots', '#f5a623'], ['struct', 'Structure strip', '#089981'],
  ['trades', 'Trades', '#2962ff'], ['skipped', 'Skipped setups', '#888'], ['conf', 'Every close (1/2/3)', '#089981'], ['labels', 'Level names', '#888']];
export function renderChips() {
  const el = document.getElementById('dChips'); if (!el) return;
  const o = O(), get = k => k.startsWith('fam.') ? o.fam[k.slice(4)] : o[k];
  el.innerHTML = `<span class="dim">Show</span>${CHIPS.map(([k, lab, c]) => `<button class="dchip${get(k) ? ' on' : ''}" data-chip="${k}"><i style="background:${c}"></i>${lab}</button>`).join('')}
    <span class="dsep"></span><span class="dim">Levels</span>${[[3, '3 each side'], [6, '6 each side'], [0, 'all']].map(([n, lab]) => `<button class="dchip${(o.near ?? 3) === n ? ' on' : ''}" data-near="${n}">${lab}</button>`).join('')}
    ${o.fam.trend ? `<span class="dsep"></span><span class="dim">Trend lines</span>${[[1, '1'], [3, '3'], [5, '5'], [0, 'all']].map(([n, lab]) => `<button class="dchip${(o.tlN ?? 3) === n ? ' on' : ''}" data-tln="${n}" title="The strongest lines of each timeframe, in force at the right edge and on screen">${lab}</button>`).join('')}
      <span class="dim">from</span>${ORDER.slice().map(k => `<button class="dchip${(o.tlSrc || []).includes(k) ? ' on' : ''}" data-tlsrc="${k}" title="Show this timeframe's trend lines on every chart (none picked: each chart shows its own)">${k}</button>`).join('')}
      <span class="dim">expire after</span>${[[50, '50'], [150, '150'], [400, '400'], [0, 'never']].map(([n, lab]) => `<button class="dchip${(o.tlExp ?? 0) === n ? ' on' : ''}" data-tlexp="${n}" title="Candles of the line's own timeframe since its last touch">${lab}${n ? ' candles' : ''}</button>`).join('')}` : ''}`;
  el.onclick = e => {
    const b = e.target.closest('[data-chip],[data-near],[data-tln],[data-tlsrc],[data-tlexp]'); if (!b) return;
    if (b.dataset.tln != null) o.tlN = +b.dataset.tln;
    else if (b.dataset.tlexp != null) o.tlExp = +b.dataset.tlexp;
    else if (b.dataset.tlsrc != null) { const k = b.dataset.tlsrc, a = new Set(o.tlSrc || []); a.has(k) ? a.delete(k) : a.add(k); o.tlSrc = [...a]; }
    else if (b.dataset.near != null) o.near = +b.dataset.near;
    else { const k = b.dataset.chip; if (k.startsWith('fam.')) o.fam[k.slice(4)] = !o.fam[k.slice(4)]; else o[k] = !o[k]; }
    W.save(); renderChips(); push();
  };
}

function sync(msg) {
  const b = document.getElementById('duomoBtn'); if (b) b.classList.toggle('on', !!O().on);
  const el = document.getElementById('duomoSum'); if (el) el.textContent = msg || lastErr || O().summary || '';
}

// the toggles, shared with the multi-timeframe view (onChange redraws, onRun reruns the engine)
export function optionsHtml(o, withOn = true) {
  const cb = (k, lab, path = '') => `<label class="fl-row"><input type="checkbox" data-k="${path}${k}" ${(path ? o.fam[k] : o[k]) ? 'checked' : ''}> ${lab}</label>`;
  const sel = (id, lab, opts, v) => `<label class="fl-row">${lab} <select id="${id}" style="margin-left:auto">${opts.map(([a, b]) => `<option value="${a}" ${v === a ? 'selected' : ''}>${b}</option>`).join('')}</select></label>`;
  return `${withOn ? cb('on', '<b>Show on the chart</b>') : ''}
    ${sel('dmWork', 'Entries on', [['M15', '15m'], ['H1', '1h'], ['H4', '4h']], o.work)}
    ${sel('dmTfs', 'Higher timeframes', [['W1,D1,H4,H1', 'W · D · 4h · 1h'], ['W1,D1,H1', 'W · D · 1h'], ['D1,H4,H1', 'D · 4h · 1h'], ['D1,H1', 'D · 1h'], ['H4,H1', '4h · 1h']], o.tfs)}
    ${sel('dmMode', 'Exits', [['context', 'Context'], ['fixed', 'Fixed (stop / target)']], o.mode)}
    <div class="pop-sec" style="margin-top:6px">Levels</div>
    ${FAMS.map(([k, lab, c]) => cb(k, `<span style="color:${c}">■</span> ${lab}`, 'fam.')).join('')}
    ${cb('labels', 'Level names')}${cb('higher', 'Higher-timeframe levels too (faint, reference only)')}
    <div class="pop-sec" style="margin-top:6px">Signals</div>
    ${cb('conf', 'Every Type 1 / 2 / 3 close (off: only the closes that made a setup)')}
    ${cb('skipped', 'Skipped setups (grey ×, reason on hover)')}
    ${cb('pivots', 'Zig zag pivots (only once confirmed in replay)')}
    ${cb('struct', 'Structure strip (green bull, red bear)')}
    ${cb('trades', 'Trades: entry, stop, target, exit')}`;
}
export function bindOptions(m, o, onChange, onRun) {
  m.addEventListener('change', e => {
    const k = e.target.dataset.k;
    if (k) { if (k.startsWith('fam.')) o.fam[k.slice(4)] = e.target.checked; else o[k] = e.target.checked; W.save(); onChange(k); return; }
    const map = { dmWork: 'work', dmTfs: 'tfs', dmMode: 'mode' };
    if (map[e.target.id]) { o[map[e.target.id]] = e.target.value; W.save(); onRun(); }
  });
}

function menu(anchor) {
  const o = O();
  const m = h(`<div class="menu" style="width:340px;padding:8px 10px">
    <div class="pop-sec">Duomo Method · journal engine</div>
    ${optionsHtml(o)}
    <label class="fl-row"><button class="btn" id="dmMtf">Multi-timeframe view</button><button class="btn" id="dmLoad" style="margin-left:auto">Run on this view</button></label>
    <div class="dim" id="duomoSum" style="font-size:11.5px;line-height:1.4;margin-top:6px">${esc(lastErr || o.summary || '')}</div>
    <div class="dim" style="font-size:11px;line-height:1.4;margin-top:4px">Each timeframe is analysed on its own candles; this chart shows its own timeframe's levels and closes. Up to 2 months (3 weeks on 15m entries). Hover a candle for its closes and setups; replay hides everything after the replay candle.</div>
  </div>`);
  bindOptions(m, o, k => { if (k === 'on') load(); else push(); sync(); renderChips(); }, () => load());
  m.querySelector('#dmLoad').onclick = () => { o.on = true; W.save(); load(); };
  m.querySelector('#dmMtf').onclick = () => import('./mtf.js').then(x => x.openMtf());
  popover(anchor, m);
}

export function mountDuomo() {
  const mb = document.getElementById('mtfBtn'); if (mb) mb.onclick = () => import('./mtf.js').then(x => x.openMtf());
  const lb = document.getElementById('labBtn'); if (lb) lb.onclick = () => import('./lab.js').then(x => x.openLab());
  const btn = document.getElementById('duomoBtn'); if (!btn) return;
  btn.onclick = e => menu(e.currentTarget);
  W.on('tab', () => { if (O().on) setTimeout(load, 800); });
  let lastTf = null;
  setInterval(() => { const t = W.tab(); const k = t.symbol + '|' + t.tf; if (k !== lastTf) { const first = lastTf == null; lastTf = k; if (!first && O().on) setTimeout(load, 800); } }, 1000);   // a new timeframe: run again on its dates
  sync(); renderChips(); if (O().on) setTimeout(load, 1500);
}
