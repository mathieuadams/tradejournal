// Duomo Method overlay: the journal's engine (Swing → Duomo) run over the chart's visible dates, drawn candle by candle —
// levels, 13 EMA, pivots, H4 structure, Type 1 / 2 / 3 closes, setups taken or skipped (and why), trades. Forex pairs only.
import { W } from './ctx.js';
import { h, esc, toast, journalApi, popover } from './util.js';

const FX = ['EURUSD', 'GBPUSD', 'USDJPY', 'AUDUSD', 'USDCAD', 'USDCHF', 'NZDUSD'];
const FAMS = [['swing', 'Swings', '#2962ff'], ['darvas', 'Darvas boxes', '#9c27b0'], ['sd', 'Supply / demand', '#ff9800'], ['rz', 'Reversal zones', '#f23645'], ['ema', '13 EMA', '#26a69a']];
let cur = null, busy = false, lastErr = '';

const O = () => {
  const o = (W.state.duomo ||= { on: false, h1: true, h4: true, conf: false, skipped: false, pivots: true, struct: true, trades: true, labels: false, mode: 'context', fam: {} });
  for (const [k] of FAMS) o.fam[k] ??= true;
  return o;
};
const day = t => new Date(t * 1000).toISOString().slice(0, 10);

function range() {
  const c = W.chart, B = c.bars; if (!B.length) return null;
  const a = Math.max(0, Math.floor(c.view.a)), b = Math.min(B.length - 1, Math.ceil(c.view.b));
  let t0 = B[a].t, t1 = B[b].t;
  if (t1 - t0 > 62 * 86400) t0 = t1 - 62 * 86400;                  // the engine answers 2 months at most: the right end
  return [day(t0), day(t1)];
}

function push() { const o = O(); W.chart.setDuomo(o.on && cur ? { d: cur, o } : null); }

export async function load() {
  const o = O(), sym = W.tab().symbol;
  if (!o.on) { cur = null; push(); sync(); return; }
  if (!FX.includes(sym)) { cur = null; push(); lastErr = `Duomo runs on the forex majors: ${FX.join(', ')}.`; sync(); return; }
  const r = range(); if (!r || busy) return;
  busy = true; lastErr = ''; sync('Running the engine…');
  try {
    cur = await journalApi(`/duomo/inspect?pair=${sym}&from=${r[0]}&to=${r[1]}&mode=${o.mode}`);
    cur.sym = sym;
    const tk = cur.trades.filter(t => t.te >= Date.parse(r[0]) / 1000);
    o.summary = `${sym} ${r[0]} → ${r[1]} · ${cur.events.length} candles with closes · ${tk.length} trades (${tk.reduce((s, t) => s + t.R, 0).toFixed(1)} R) · ${o.mode} exits`;
  } catch (e) { cur = null; lastErr = e.message; toast('Duomo: ' + e.message, 'err'); }
  finally { busy = false; push(); sync(); }
}

function sync(msg) {
  const b = document.getElementById('duomoBtn'); if (b) b.classList.toggle('on', !!O().on);
  const el = document.getElementById('duomoSum'); if (el) el.textContent = msg || lastErr || O().summary || '';
}

function menu(anchor) {
  const o = O();
  const cb = (k, lab, path = '') => `<label class="fl-row"><input type="checkbox" data-k="${path}${k}" ${(path ? o.fam[k] : o[k]) ? 'checked' : ''}> ${lab}</label>`;
  const m = h(`<div class="menu" style="width:330px;padding:8px 10px">
    <div class="pop-sec">Duomo Method · journal engine</div>
    ${cb('on', '<b>Show on the chart</b>')}
    <div style="display:flex;gap:12px">${cb('h1', 'H1 levels')}${cb('h4', 'H4 levels')}</div>
    <div class="pop-sec" style="margin-top:6px">Levels</div>
    ${FAMS.map(([k, lab, c]) => cb(k, `<span style="color:${c}">■</span> ${lab}`, 'fam.')).join('')}
    ${cb('labels', 'Level names')}
    <div class="pop-sec" style="margin-top:6px">Signals</div>
    ${cb('conf', 'Every Type 1 / 2 / 3 close (off: only the closes that made a setup)')}
    ${cb('skipped', 'Skipped setups (grey ×, reason on hover)')}
    ${cb('pivots', 'Zig zag pivots (only once confirmed in replay)')}
    ${cb('struct', 'H4 structure strip (green bull, red bear)')}
    ${cb('trades', 'Trades: entry, stop, target, exit')}
    <label class="fl-row">Exits <select id="dmMode"><option value="context" ${o.mode === 'context' ? 'selected' : ''}>Context</option><option value="fixed" ${o.mode === 'fixed' ? 'selected' : ''}>Fixed (stop / target)</option></select>
      <button class="btn" id="dmLoad" style="margin-left:auto">Run on this view</button></label>
    <div class="dim" id="duomoSum" style="font-size:11.5px;line-height:1.4;margin-top:6px">${esc(lastErr || o.summary || '')}</div>
    <div class="dim" style="font-size:11px;line-height:1.4;margin-top:4px">Uses the settings saved in the journal (Swing → Duomo). Up to 2 months at a time; levels are built from 9 months before, as in the backtest. Hover a candle for its closes and setups. Use 1h or 4h; replay hides everything after the replay candle.</div>
  </div>`);
  m.onchange = e => {
    const k = e.target.dataset.k;
    if (k) {
      if (k.startsWith('fam.')) o.fam[k.slice(4)] = e.target.checked; else o[k] = e.target.checked;
      W.save(); if (k === 'on') load(); else push(); sync(); return;
    }
    if (e.target.id === 'dmMode') { o.mode = e.target.value; W.save(); load(); }
  };
  m.querySelector('#dmLoad').onclick = () => { o.on = true; W.save(); load(); };
  popover(anchor, m);
}

export function mountDuomo() {
  const btn = document.getElementById('duomoBtn'); if (!btn) return;
  btn.onclick = e => menu(e.currentTarget);
  W.on('tab', () => { if (O().on) setTimeout(load, 800); });
  let lastTf = null;
  setInterval(() => { const t = W.tab(); const k = t.symbol + '|' + t.tf; if (k !== lastTf) { const first = lastTf == null; lastTf = k; if (!first && O().on) setTimeout(load, 800); } }, 1000);   // a new timeframe: run again on its dates
  sync(); if (O().on) setTimeout(load, 1500);
}
