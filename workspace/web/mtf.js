// Multi-timeframe view: four charts of one symbol (default weekly, daily, hourly, 15 minutes), synced in time — hover
// one and the others mark the same moment; double-click one and the others go there; replay steps all four together
// on the lowest timeframe (each chart shows only its candles closed by then). With Duomo on, each chart draws its own
// timeframe's analysis from the journal engine (spec 0.8: higher timeframes dominate, each analysed on its own candles),
// and the strip on top shows the hierarchy at the replay / hovered moment: each timeframe's structure and its pending closes.
import { W } from './ctx.js';
import { Chart } from './chart.js';
import { h, esc, toast, api, popover, priceDigits } from './util.js';
import { FX, O, engTf, viewFor, inspect, rangeOf, optionsHtml, bindOptions } from './duomoov.js';

const TFS = ['1W', '1D', '4h', '1h', '15m', '5m'];
const SEC = { '1W': 604800, '1D': 86400, '4h': 14400, '1h': 3600, '15m': 900, '5m': 300 };
const ORDER = ['W1', 'D1', 'H4', 'H1', 'M15'];
let M = null;                                        // {el, sym, panes: [{tf, chart, host, bars, more}], replayT, d, busy, timer}

const st = () => { const s = (W.state.mtf ||= { tfs: ['1W', '1D', '1h', '15m'], duomo: true }); return s; };

export function openMtf() {
  if (M) return;
  const S = st(), sym = FX.includes(W.tab().symbol) ? W.tab().symbol : (W.state.mtfSym || 'EURUSD');
  const wrap = document.querySelector('.chartwrap');
  const el = h(`<div class="mtf">
    <div class="mtf-bar">
      <select id="mtfSym">${[...new Set([sym, ...FX])].map(s => `<option ${s === sym ? 'selected' : ''}>${s}</option>`).join('')}</select>
      ${S.tfs.map((tf, k) => `<select data-mtf-tf="${k}">${TFS.map(x => `<option ${x === tf ? 'selected' : ''}>${x}</option>`).join('')}</select>`).join('')}
      <span class="mtf-sep"></span>
      <button class="btn${S.duomo ? ' on' : ''}" id="mtfDuomo" title="The journal engine's analysis on every chart">Duomo</button>
      <button class="btn" id="mtfOpts">Options</button>
      <button class="btn" id="mtfRun" title="Run the engine on the lowest chart's dates">Run engine</button>
      <span class="mtf-sep"></span>
      <button class="btn" id="mtfReplay" title="Pick a moment on any chart, then step every chart together">Replay</button>
      <span id="mtfRp" hidden><button class="btn" id="mtfPrev" title="Back one candle (←)">◀</button><button class="btn" id="mtfNext" title="Next candle (→)">▶</button><button class="btn" id="mtfPlay">Play</button><button class="btn" id="mtfStop">Exit replay</button></span>
      <span class="dim" id="mtfMsg" style="margin-left:8px;font-size:12px"></span>
      <button class="btn" id="mtfClose" style="margin-left:auto" title="Back to the single chart">✕</button>
    </div>
    <div class="mtf-hier" id="mtfHier"></div>
    <div class="mtf-grid">${S.tfs.map((_, k) => `<div class="mtf-cell"><div class="mtf-lab" id="mtfLab${k}"></div><div class="mtf-host" id="mtfHost${k}"></div></div>`).join('')}</div>
  </div>`);
  wrap.appendChild(el);
  M = { el, sym, panes: [], replayT: null, d: null, busy: false };
  S.tfs.forEach((tf, k) => M.panes.push(makePane(k, tf)));
  el.querySelector('#mtfSym').onchange = e => { M.sym = e.target.value; W.state.mtfSym = M.sym; W.save(); M.d = null; reloadAll(); };
  el.querySelectorAll('[data-mtf-tf]').forEach(s => s.onchange = e => { const k = +e.target.dataset.mtfTf; S.tfs[k] = e.target.value; W.save(); M.panes[k].tf = e.target.value; loadPane(M.panes[k]).then(() => M.d ? runEngine() : null); });
  el.querySelector('#mtfDuomo').onclick = e => { S.duomo = !S.duomo; W.save(); e.currentTarget.classList.toggle('on', S.duomo); if (S.duomo && !M.d) runEngine(); else pushDuomo(); };
  el.querySelector('#mtfOpts').onclick = e => {
    const o = O(); const m = h(`<div class="menu" style="width:340px;padding:8px 10px"><div class="pop-sec">Duomo on the multi view</div>${optionsHtml(o, false)}
      <div class="dim" style="font-size:11px;line-height:1.4;margin-top:6px">The engine's ladder = the charts' timeframes from the entry timeframe up. A chart below the entry timeframe shows candles only.</div></div>`);
    bindOptions(m, o, () => pushDuomo(), () => runEngine()); popover(e.currentTarget, m);
  };
  el.querySelector('#mtfRun').onclick = () => { S.duomo = true; el.querySelector('#mtfDuomo').classList.add('on'); runEngine(); };
  el.querySelector('#mtfReplay').onclick = () => { msg('Click a moment on any chart to start the replay there.'); for (const p of M.panes) p.chart.setTool('replay-pick'); };
  el.querySelector('#mtfPrev').onclick = () => step(-1);
  el.querySelector('#mtfNext').onclick = () => step(1);
  el.querySelector('#mtfPlay').onclick = e => { if (M.timer) { clearInterval(M.timer); M.timer = null; e.currentTarget.textContent = 'Play'; } else { M.timer = setInterval(() => step(1), 700); e.currentTarget.textContent = 'Pause'; } };
  el.querySelector('#mtfStop').onclick = () => setReplay(null);
  el.querySelector('#mtfClose').onclick = closeMtf;
  M.key = e => { if (!M || M.replayT == null || /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return; if (e.key === 'ArrowRight') { step(1); e.preventDefault(); } if (e.key === 'ArrowLeft') { step(-1); e.preventDefault(); } };
  document.addEventListener('keydown', M.key);
  reloadAll();
}

export function closeMtf() {
  if (!M) return;
  if (M.timer) clearInterval(M.timer);
  document.removeEventListener('keydown', M.key);
  for (const p of M.panes) p.chart.destroy();
  M.el.remove(); M = null;
}

function msg(t) { const e = M && M.el.querySelector('#mtfMsg'); if (e) e.textContent = t || ''; }

function makePane(k, tf) {
  const host = M.el.querySelector('#mtfHost' + k), p = { k, tf, host, bars: [], more: true };
  p.chart = new Chart(host, {
    span: 120,
    onNeedMore: () => older(p),
    onReplayPick: i => { const b = p.chart.bars[i]; if (b) { for (const q of M.panes) q.chart.setTool('cursor'); setReplay(b.t + SEC[p.tf]); } },
    onToolDone: () => {},
  });
  host.addEventListener('mousemove', () => requestAnimationFrame(() => {
    const c = p.chart; if (!c.hover || !c.bars.length) return;
    const t = c.idxToT(c.xToIdx(c.hover.x));
    for (const q of M.panes) if (q !== p) q.chart.setSync(t);
    hier(t);
  }));
  host.addEventListener('mouseleave', () => { for (const q of M.panes) q.chart.setSync(null); hier(M.replayT); });
  host.addEventListener('dblclick', () => { const c = p.chart; if (!c.hover) return; const t = c.idxToT(c.xToIdx(c.hover.x)); for (const q of M.panes) if (q !== p) goTo(q, t); });
  return p;
}

async function loadPane(p) {
  try {
    const j = await api(`bars?symbol=${encodeURIComponent(M.sym)}&tf=${encodeURIComponent(p.tf)}&limit=1500`);
    p.bars = j.bars.map(b => ({ t: b[0], o: b[1], h: b[2], l: b[3], c: b[4], v: b[5] })); p.more = j.more;
    p.chart.setSymbol(M.sym, p.tf, SEC[p.tf], priceDigits(p.bars.at(-1)?.c, M.sym));
    p.chart.bars = p.bars; p.chart._ha = null; p.chart.fit(); applyReplay(p);
  } catch (e) { toast(`${M.sym} ${p.tf}: ${e.message}`, 'err'); }
  label(p);
}

async function older(p, until) {
  if (!p.more || p.loading || !p.bars.length) return;
  p.loading = true; p.chart.loadingMore = true; p.chart.req();
  try {
    const limit = until ? Math.min(20000, Math.ceil((p.bars[0].t - until) / SEC[p.tf] * 1.6) + 200) : 1500;
    const j = await api(`bars?symbol=${encodeURIComponent(M.sym)}&tf=${encodeURIComponent(p.tf)}&limit=${limit}&before=${p.bars[0].t}`);
    const add = j.bars.map(b => ({ t: b[0], o: b[1], h: b[2], l: b[3], c: b[4], v: b[5] })).filter(b => b.t < p.bars[0].t);
    p.more = j.more && add.length > 0;
    if (add.length) { p.bars = add.concat(p.bars); p.chart.bars = p.bars; p.chart._ha = null; p.chart.prepend(add.length); applyReplay(p); }
  } catch (e) { p.more = false; toast(`${p.tf} history: ${e.message}`, 'err'); }
  finally { p.loading = false; p.chart.loadingMore = false; p.chart.req(); }
}

async function goTo(p, t) {
  if (p.bars.length && t < p.bars[0].t) await older(p, t - 50 * SEC[p.tf]);
  const c = p.chart, i = c.tToIdx(t), span = c.view.b - c.view.a;
  c.view = { a: i - span * 0.7, b: i + span * 0.3 }; for (const s of c.paneState.values()) s.auto = true; c.req();
}

async function reloadAll() {
  for (const p of M.panes) p.chart.setDuomo(null);
  await Promise.all(M.panes.map(loadPane));
  if (st().duomo) runEngine();
}

// ---------------------------------------------------------------- replay (one clock for the four charts)
function closedIdx(p, t) {                           // the last candle closed by t
  const B = p.bars; let lo = 0, hi = B.length - 1, r = -1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (B[m].t + SEC[p.tf] <= t) { r = m; lo = m + 1; } else hi = m - 1; }
  return r;
}
function applyReplay(p) {
  const c = p.chart;
  if (M.replayT == null) { c.setReplay(null); c.live = true; return; }
  const i = closedIdx(p, M.replayT); c.live = false; c.setReplay(Math.max(0, i));
  const span = c.view.b - c.view.a; if (i > c.view.b - 3 || i < c.view.a) { c.view = { a: i - span * 0.8, b: i + span * 0.2 }; c.req(); }
}
async function setReplay(t) {
  M.replayT = t;
  M.el.querySelector('#mtfRp').hidden = t == null;
  if (t == null && M.timer) { clearInterval(M.timer); M.timer = null; M.el.querySelector('#mtfPlay').textContent = 'Play'; }
  for (const p of M.panes) { if (t != null && p.bars.length && t < p.bars[0].t) await older(p, t - 200 * SEC[p.tf]); applyReplay(p); label(p); }
  msg(t == null ? '' : 'Replay ' + new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC · ← →');
  hier(t);
  if (t != null && st().duomo && M.d) {                // past the engine's window: run it again around the replay time
    const lo = Date.parse(M.d.from) / 1000, hi = Date.parse(M.d.to) / 1000 + 86400;
    if (t < lo || t > hi) runEngine(t);
  }
}
function lowest() { return M.panes.reduce((a, p) => SEC[p.tf] < SEC[a.tf] ? p : a, M.panes[0]); }
function step(k) { if (M.replayT == null) return; setReplay(M.replayT + k * SEC[lowest().tf]); }

// ---------------------------------------------------------------- the engine
async function runEngine(around) {
  const o = O();
  if (!FX.includes(M.sym)) { msg('Duomo runs on the forex majors.'); return; }
  const eng = M.panes.map(p => engTf(p.tf)).filter(Boolean);
  const work = o.work, tfs = [...new Set([...eng, work])].filter(x => ORDER.indexOf(x) <= ORDER.indexOf(work));
  const maxD = work === 'M15' ? 21 : 62;
  let r;
  if (around != null) { const d = x => new Date(x * 1000).toISOString().slice(0, 10); r = [d(around - (maxD - 3) * 86400), d(around + 2 * 86400)]; }
  else { const lp = M.panes.filter(p => engTf(p.tf) && ORDER.indexOf(engTf(p.tf)) >= ORDER.indexOf(work)).sort((a, b) => SEC[a.tf] - SEC[b.tf])[0] || lowest(); r = rangeOf(lp.chart, maxD); }
  if (!r || M.busy) return;
  M.busy = true; msg(`Running the engine (${tfs.join(' › ')}, entries on ${work})…`);
  try {
    M.d = await inspect(M.sym, r[0], r[1], tfs.join(','), work, o.mode, msg);
    const tk = M.d.trades.filter(t => t.te >= Date.parse(r[0]) / 1000);
    msg(`${M.sym} ${r[0]} → ${r[1]} · ${M.d.higher.join(' › ')} › ${M.d.work} · ${tk.length} trades (${tk.reduce((s, t) => s + t.R, 0).toFixed(1)} R)`);
  } catch (e) { M.d = null; msg(e.message); toast('Duomo: ' + e.message, 'err'); }
  finally { M.busy = false; pushDuomo(); hier(M.replayT); }
}
function pushDuomo() {
  if (!M) return; const on = st().duomo, o = O();
  for (const p of M.panes) { const tf = engTf(p.tf), v = on && M.d && tf ? viewFor(M.d, tf) : null; p.chart.setDuomo(v ? { v, o } : null); label(p); }
}
function label(p) {
  const e = M.el.querySelector('#mtfLab' + p.k); if (!e) return;
  const tf = engTf(p.tf), x = M.d && tf && M.d.tfs[tf];
  const role = !M.d || !tf ? '' : tf === M.d.work ? ' · entries' : x ? ' · higher (dominant over the ones below)' : ' · below the entry timeframe: candles only';
  e.textContent = `${M.sym} · ${p.tf}${role}`;
}

// The hierarchy at moment t (replay time, hovered time or now): each timeframe's structure and its closes still pending.
function hier(t) {
  const el = M && M.el.querySelector('#mtfHier'); if (!el) return;
  if (!M.d || !st().duomo) { el.innerHTML = ''; return; }
  const at = t ?? (Date.parse(M.d.to) / 1000 + 86400);
  const cells = ORDER.filter(k => M.d.tfs[k]).map(k => {
    const x = M.d.tfs[k], sec = x.sec;
    let s = 'mixed'; for (const [tt, v] of x.struct) { if (tt + sec <= at) s = v; else break; }
    // its closes in the last candle-and-a-bit (pending until the next candle ends, unless broken / completed: hover a candle for those)
    const ev = M.d.events.filter(e => e.tf === k && e.t + sec <= at && e.t + 2 * sec > at);
    const sides = [...new Set(ev.flatMap(e => e.conf.map(c => c.side)))];
    const c = s === 'bull' ? '#089981' : s === 'bear' ? '#f23645' : 'var(--dim, #888)';
    return `<span class="mtf-h"><b>${k}</b> <span style="color:${c}">${s}</span>${sides.length ? ` · close${sides.length > 1 ? 's' : ''} ${sides.map(x => `<span style="color:${x === 'long' ? '#089981' : '#f23645'}">${x}</span>`).join(' / ')}` : ''}${k === M.d.work ? ' · <i>entries</i>' : ''}</span>`;
  });
  el.innerHTML = cells.join('<span class="mtf-arrow">›</span>') + `<span class="dim" style="margin-left:auto">${t == null ? 'latest' : new Date(at * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC'} · higher timeframes dominate the ones to their right</span>`;
}
