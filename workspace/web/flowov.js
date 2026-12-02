// Options flow on the chart: Unusual Whales flow alerts as bubbles (calls under the candles, puts above) and the daily
// gamma walls (call wall, put wall, flip), from the journal's /uwchart. A slider sets the minimum premium shown.
// Futures (NQ / ES …) show their ETF's flow (QQQ / SPY); the walls are converted with each day's futures / ETF ratio.
import { W } from './ctx.js';
import { h, esc, toast, journalApi, popover } from './util.js';

const STEPS = [25e3, 50e3, 75e3, 1e5, 150e3, 250e3, 500e3, 750e3, 1e6, 2e6, 5e6];
const cache = new Map();                    // `${sym}|${days}` -> {at, data}
let busy = false, lastErr = '';

const F = () => { const f = (W.state.flow ||= { on: false, walls: true, calls: true, puts: true, bought: true, days: 5, step: 3 }); f.wdays ||= 120; f.magnet ??= false; return f; };
const money = v => v >= 1e6 ? '$' + (v / 1e6).toFixed(v >= 1e7 ? 0 : 1) + 'M' : '$' + Math.round(v / 1e3) + 'k';

async function data(force) {
  const f = F(), sym = W.tab().symbol, key = `${sym}|${f.days}|${f.wdays}`, hit = cache.get(key);
  if (hit && !force && Date.now() - hit.at < 5 * 60e3 && !hit.data.partial) return hit.data;
  const d = await journalApi(`/uwchart?sym=${encodeURIComponent(sym)}&days=${f.days}&wallDays=${Math.max(f.days, f.wdays)}`);
  d.partial = (d.notes || []).some(n => n.startsWith('still loading'));
  if (d.partial) setTimeout(() => refresh(true), 4000);      // the first load of a long history comes in pieces
  cache.set(key, { at: Date.now(), data: d });
  return d;
}

// The ETF -> chart price ratio of each day: the chart's close at each alert's time ÷ the alert's underlying price (median).
function ratios(d, bars) {
  const out = {};
  if (!bars.length || d.etf === d.sym) return out;
  const by = {};
  for (const a of d.alerts) {
    if (!a[6]) continue;
    const day = new Date(a[0] * 1000).toLocaleDateString('en-CA', { timeZone: 'America/New_York' });
    let lo = 0, hi = bars.length - 1; if (a[0] < bars[0].t || a[0] > bars[hi].t + 86400) continue;
    while (hi - lo > 1) { const m = (lo + hi) >> 1; if (bars[m].t <= a[0]) lo = m; else hi = m; }
    (by[day] ||= []).push(bars[lo].c / a[6]);
  }
  for (const [day, v] of Object.entries(by)) { v.sort((x, y) => x - y); out[day] = v[v.length >> 1]; }
  return out;
}

export async function refresh(force) {
  const f = F();
  if (!f.on) { W.chart.setFlow(null); return; }
  if (busy) return; busy = true;
  try {
    const d = await data(force), bars = W.chart.bars, min = STEPS[f.step], R = ratios(d, bars);
    const all = Object.values(R); const r0 = all.length ? all[all.length - 1] : 1;
    const walls = [];
    for (const w of d.days) {
      const k = d.etf === d.sym ? 1 : (R[w.day] || r0), t0 = Date.parse(w.day + 'T00:00:00-05:00') / 1000 + 4 * 3600;   // 04:00 NY …
      const cv = v => v == null ? null : v * k;
      const seg = (a, b, x) => walls.push({ t0: a, t1: b, call: f.walls ? cv(x[0]) : null, put: f.walls ? cv(x[1]) : null, flip: f.walls ? cv(x[2]) : null, magnet: f.walls && f.magnet ? cv(x[3]) : null });
      const st = (w.steps || []).filter(x => x[0] < t0 + 16 * 3600);
      if (st.length > 1 && W.chart.tfSec < 86400) {      // intraday: the levels as they moved during the day (each change seen)
        st.forEach((x, i) => seg(i ? x[0] : t0, i + 1 < st.length ? st[i + 1][0] : t0 + 16 * 3600, x.slice(1)));
      } else seg(t0, t0 + 16 * 3600, [w.call_wall, w.put_wall, w.flip, w.magnet]);   // 04:00 → 20:00 NY
    }
    const keep = a => a[2] >= min && (a[1] === 'C' ? f.calls : f.puts) && (!f.bought || (a[3] ?? 0) >= 0.5);
    const shown = d.alerts.filter(keep);
    W.chart.setFlow({ walls, bubbles: shown.map(a => ({ t: a[0], call: a[1] === 'C', prem: a[2] })), big: 1e5 });
    const c = shown.filter(a => a[1] === 'C'), p = shown.filter(a => a[1] === 'P'), sum = x => x.reduce((s, a) => s + a[2], 0);
    const nw = d.days.filter(w => w.call_wall || w.put_wall).length;
    f.summary = `${d.partial ? 'Loading more history… · ' : ''}walls: ${nw} days · ${d.etf}${d.etf !== d.sym ? ` (for ${d.sym})` : ''} · calls ${c.length} (${money(sum(c))}) · puts ${p.length} (${money(sum(p))}) · ≥ ${money(min)}`;
    lastErr = '';
  } catch (e) { lastErr = e.message; W.chart.setFlow(null); toast('Options flow: ' + e.message, 'err'); }
  finally { busy = false; const el = document.getElementById('flowSum'); if (el) el.textContent = lastErr || F().summary || ''; syncBtn(); }
}

function syncBtn() { const b = document.getElementById('flowBtn'); if (b) b.classList.toggle('on', !!F().on); }

export function flowMenu(anchor) {
  const f = F();
  const m = h(`<div class="menu" style="width:300px;padding:8px 10px">
    <div class="pop-sec">Options flow · Unusual Whales</div>
    <label class="fl-row"><input type="checkbox" data-k="on" ${f.on ? 'checked' : ''}> <b>Show on the chart</b></label>
    <label class="fl-row"><input type="checkbox" data-k="walls" ${f.walls ? 'checked' : ''}> Gamma walls (call, put, flip)</label>
    <label class="fl-row" style="padding-left:20px"><input type="checkbox" data-k="magnet" ${f.magnet ? 'checked' : ''}> Gamma magnet too</label>
    <label class="fl-row" style="padding-left:20px">Walls history <select id="flowWdays">${[[20, '1 month'], [60, '3 months'], [120, '6 months'], [250, '1 year'], [500, '2 years']].map(([n, l]) => `<option value="${n}" ${f.wdays === n ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
    <label class="fl-row"><input type="checkbox" data-k="calls" ${f.calls ? 'checked' : ''}> <span style="color:#089981">●</span> Calls (under the candle)</label>
    <label class="fl-row"><input type="checkbox" data-k="puts" ${f.puts ? 'checked' : ''}> <span style="color:#f23645">●</span> Puts (above the candle)</label>
    <label class="fl-row"><input type="checkbox" data-k="bought" ${f.bought ? 'checked' : ''}> Bought only (ask side ≥ 50%)</label>
    <label class="fl-row" style="display:block;margin-top:6px">Minimum premium: <b id="flowMin">${money(STEPS[f.step])}</b>
      <input type="range" id="flowStep" min="0" max="${STEPS.length - 1}" step="1" value="${f.step}" style="width:100%"></label>
    <label class="fl-row">Flow days <select id="flowDays">${[1, 3, 5, 10, 20, 40, 60].map(n => `<option value="${n}" ${f.days === n ? 'selected' : ''}>${n}</option>`).join('')}</select>
      <button class="btn" id="flowRef" style="margin-left:auto">Refresh</button></label>
    <div class="dim" id="flowSum" style="font-size:11.5px;line-height:1.4;margin-top:6px">${esc(lastErr || f.summary || '')}</div>
    <div class="dim" style="font-size:11px;line-height:1.4;margin-top:4px">Bigger bubble = bigger premium · outlined = over $100k. Futures show their ETF's flow (NQ → QQQ, ES → SPY), the walls converted with each day's price ratio.</div>
  </div>`);
  m.onchange = e => {
    const k = e.target.dataset.k;
    if (k) { f[k] = e.target.checked; W.save(); refresh(); return; }
    if (e.target.id === 'flowDays') { f.days = +e.target.value; W.save(); refresh(); }
    if (e.target.id === 'flowWdays') { f.wdays = +e.target.value; W.save(); refresh(); }
  };
  m.oninput = e => { if (e.target.id === 'flowStep') { f.step = +e.target.value; m.querySelector('#flowMin').textContent = money(STEPS[f.step]); W.save(); refresh(); } };
  m.querySelector('#flowRef').onclick = () => refresh(true);
  popover(anchor, m);
}

export function mountFlow() {
  const btn = document.getElementById('flowBtn'); if (!btn) return;
  btn.onclick = e => flowMenu(e.currentTarget);
  W.on('tab', () => refresh());
  setInterval(() => { if (F().on) refresh(true); }, 5 * 60e3);
  syncBtn(); if (F().on) refresh();
}
