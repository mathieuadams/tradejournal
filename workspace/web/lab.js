// Duomo Lab: validate one tool at a time on the 15-minute chart. The journal engine (backend/duomo_lab.py) builds the
// tool's objects (support / resistance, trend lines, reversal zones, supply / demand zones, Darvas edges) and follows each
// one's life — born, every interaction (Type 1 / 1* / 2 / 3, break, false break) and whether price reacted, death and why
// (exhausted / expired / diverged). The chart draws them; the list shows them one by one; you mark each one right or
// wrong (saved in the journal) so the rules can be corrected. The random baseline says whether the tool beats chance.
import { W } from './ctx.js';
import { Chart } from './chart.js';
import { h, esc, toast, api, journalApi, priceDigits, popover } from './util.js';
import { FX } from './duomoov.js';

const LAB_SEC = 900;
const NAMES = { swing: 'Support / resistance', trend: 'Trend lines', rz: 'Reversal zones', sd: 'Supply / demand (liquidity)', darvas: 'Darvas box edges' };
const PARAMS = [['zz', 'Swing size (ATR)', 0.5], ['zzMacro', 'Baseline swing size (ATR)', 0.5], ['tol', 'Touch tolerance (ATR)', 0.05], ['react', 'Respected = moves away (ATR)', 0.5],
  ['look', 'Within (candles)', 1], ['maxFails', 'Exhausted after (fails in a row)', 1], ['life', 'Expires after (candles, no reaction)', 50], ['far', 'Trend line: diverged at (ATR)', 1],
  ['sdMove', 'S/D burst (ATR)', 0.1], ['sdMax', 'S/D max height (ATR)', 0.1], ['rzMax', 'Reversal zone max width (ATR)', 0.1], ['rzErr', 'RZ erratic ratio', 0.05]];
const WHAT = [['', '— what is wrong —'], ['placement', 'Wrong price / anchors'], ['born', 'Born too early / late'], ['missed', 'Should not exist (not significant)'],
  ['diedEarly', 'Died too early (still respected)'], ['diedLate', 'Should have died earlier (exhausted)'], ['interaction', 'An interaction is misread'], ['other', 'Other']];
let L = null;

const st = () => {
  const s = (W.state.lab ||= {});
  const today = new Date(), d = x => x.toISOString().slice(0, 10);
  s.pair ??= FX.includes(W.tab().symbol) ? W.tab().symbol : 'EURUSD'; s.tool ??= 'swing';
  s.to ??= d(new Date(today - 86400e3)); s.from ??= d(new Date(today - 31 * 86400e3)); s.p ??= {}; s.all ??= false; s.filter ??= 'all';
  return s;
};

export function openLab() {
  if (L) return;
  const S = st(), wrap = document.querySelector('.chartwrap');
  const el = h(`<div class="mtf lab">
    <div class="mtf-bar">
      <b style="margin-right:4px">Duomo Lab</b>
      <select id="labPair">${FX.map(s => `<option ${s === S.pair ? 'selected' : ''}>${s}</option>`).join('')}</select>
      <select id="labTool">${Object.entries(NAMES).map(([k, v]) => `<option value="${k}" ${k === S.tool ? 'selected' : ''}>${v}</option>`).join('')}</select>
      <input type="date" id="labFrom" value="${S.from}"> → <input type="date" id="labTo" value="${S.to}">
      <span class="dim" style="font-size:12px">15m · up to 3 months</span>
      <button class="btn" id="labParams">Rules</button>
      <button class="btn primary" id="labRun">Run</button>
      <span class="mtf-sep"></span>
      <label class="fl-row" style="margin:0"><input type="checkbox" id="labAll" ${S.all ? 'checked' : ''}> every interaction</label>
      <button class="btn" id="labReplay" title="Pick a moment, then step candle by candle (← →): objects appear when they become known">Replay</button>
      <span id="labRp" hidden><button class="btn" id="labPrev">◀</button><button class="btn" id="labNext">▶</button><button class="btn" id="labStop">Exit replay</button></span>
      <span class="dim" id="labMsg" style="margin-left:8px;font-size:12px"></span>
      <button class="btn" id="labClose" style="margin-left:auto">✕</button>
    </div>
    <div class="lab-body"><div class="lab-chart" id="labHost"></div><div class="lab-side" id="labSide"><div class="dim" style="padding:12px">Pick a tool and dates, then Run.</div></div></div>
  </div>`);
  wrap.appendChild(el);
  L = { el, d: null, sel: null, replay: null, bars: [] };
  L.chart = new Chart(el.querySelector('#labHost'), { span: 300, onReplayPick: i => { const b = L.chart.bars[i]; L.chart.setTool('cursor'); if (b) setReplay(b.t + LAB_SEC); }, onToolDone: () => {} });
  const v = id => el.querySelector(id);
  v('#labPair').onchange = e => { S.pair = e.target.value; W.save(); };
  v('#labTool').onchange = e => { S.tool = e.target.value; W.save(); if (L.d) run(); };
  v('#labFrom').onchange = e => { S.from = e.target.value; W.save(); };
  v('#labTo').onchange = e => { S.to = e.target.value; W.save(); };
  v('#labRun').onclick = run;
  v('#labAll').onchange = e => { S.all = e.target.checked; W.save(); push(); };
  v('#labParams').onclick = e => params(e.currentTarget);
  v('#labReplay').onclick = () => { msg('Click a moment on the chart.'); L.chart.setTool('replay-pick'); };
  v('#labPrev').onclick = () => setReplay(L.replay - LAB_SEC);
  v('#labNext').onclick = () => setReplay(L.replay + LAB_SEC);
  v('#labStop').onclick = () => setReplay(null);
  v('#labClose').onclick = closeLab;
  L.key = e => {
    if (!L || /INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
    if (L.replay != null && (e.key === 'ArrowRight' || e.key === 'ArrowLeft')) { setReplay(L.replay + (e.key === 'ArrowRight' ? 1 : -1) * LAB_SEC); e.preventDefault(); }
    if ((e.key === 'j' || e.key === 'k') && L.d) { const xs = shown(), i = xs.findIndex(o => o.id === L.sel); const o = xs[Math.max(0, Math.min(xs.length - 1, i + (e.key === 'j' ? 1 : -1)))]; if (o) select(o.id, true); }
  };
  document.addEventListener('keydown', L.key);
}

export function closeLab() { if (!L) return; document.removeEventListener('keydown', L.key); L.chart.destroy(); L.el.remove(); L = null; }

function msg(t) { const e = L && L.el.querySelector('#labMsg'); if (e) e.textContent = t || ''; }

function params(anchor) {
  const S = st(), d = (L.d && L.d.defaults) || {};
  const m = h(`<div class="menu" style="width:330px;padding:8px 10px"><div class="pop-sec">Rules (blank = default)</div>
    ${PARAMS.map(([k, lab, step]) => `<label class="fl-row">${lab}<input type="number" step="${step}" data-p="${k}" value="${S.p[k] ?? ''}" placeholder="${d[k] ?? ''}" style="width:70px;margin-left:auto"></label>`).join('')}
    <div class="dim" style="font-size:11px;line-height:1.4;margin-top:6px">Change one rule, Run again, and compare the list and the respect rate vs the random baseline.</div>
    <label class="fl-row"><button class="btn" id="labPReset">Defaults</button><button class="btn primary" id="labPRun" style="margin-left:auto">Run</button></label></div>`);
  m.oninput = e => { const k = e.target.dataset.p; if (k) { if (e.target.value === '') delete S.p[k]; else S.p[k] = +e.target.value; W.save(); } };
  m.querySelector('#labPReset').onclick = () => { S.p = {}; W.save(); m.querySelectorAll('[data-p]').forEach(i => i.value = ''); };
  m.querySelector('#labPRun').onclick = run;
  popover(anchor, m);
}

async function run() {
  const S = st();
  if (L.busy) return; L.busy = true; msg('Loading 15-minute candles and running the engine…');
  try {
    const q = new URLSearchParams({ pair: S.pair, tool: S.tool, from: S.from, to: S.to, ...S.p });
    const [d] = await Promise.all([journalApi('/duomo/lab?' + q), loadBars()]);
    L.d = d; if (!d.objects.some(o => o.id === L.sel)) L.sel = null;
    msg(`${d.pair} · ${d.toolName} · ${d.objects.length} objects`);
    push(); side();
  } catch (e) { msg(e.message); toast('Lab: ' + e.message, 'err'); }
  finally { L.busy = false; }
}

async function loadBars() {
  const S = st();
  const t0 = Date.parse(S.from) / 1000 - 21 * 86400, t1 = Date.parse(S.to) / 1000 + 6 * 86400;
  const lim = Math.ceil((t1 - t0) / LAB_SEC * 5 / 7) + 200;
  const j = await api(`bars?symbol=${S.pair}&tf=15m&limit=${lim}&before=${Math.min(t1, Date.now() / 1000 | 0)}`);
  L.bars = j.bars.map(b => ({ t: b[0], o: b[1], h: b[2], l: b[3], c: b[4], v: b[5] })).filter(b => b.t >= t0);
  const c = L.chart; c.setSymbol(S.pair, '15m', LAB_SEC, priceDigits(L.bars.at(-1)?.c, S.pair)); c.bars = L.bars; c._ha = null;
  const i = c.tToIdx(Date.parse(S.from) / 1000); c.view = { a: i - 20, b: i + 280 }; c.req();
}

function shown() {
  const S = st(); if (!L.d) return [];
  return L.d.objects.filter(o => S.filter === 'all' || (S.filter === 'unmarked' ? !o.mark : S.filter === 'alive' ? !o.end : o.mark && o.mark.v === S.filter));
}
function push() { if (!L) return; L.chart.setLab(L.d ? { objs: shown(), sel: L.sel, all: st().all } : null); }

function select(id, go) {
  L.sel = L.sel === id && !go ? null : id; push(); side();
  const o = L.d.objects.find(x => x.id === L.sel); if (!o || !go) return;
  const c = L.chart, a = c.tToIdx(o.t1), z = c.tToIdx(o.end || o.ev.at(-1)?.t || o.born), pad = Math.max(15, (z - a) * 0.15);
  c.view = { a: a - pad, b: Math.max(z + pad, a + 60) }; for (const s of c.paneState.values()) s.auto = true; c.req();
  const row = L.el.querySelector(`[data-o="${CSS.escape(o.id)}"]`); if (row) row.scrollIntoView({ block: 'nearest' });
}

const pc = x => x == null ? '—' : Math.round(x * 100) + '%';
const dt = t => new Date(t * 1000).toISOString().slice(5, 16).replace('T', ' ');

function side() {
  const el = L.el.querySelector('#labSide'), d = L.d, S = st(); if (!d) return;
  const s = d.stats, better = s.respect != null && s.baseRespect != null ? s.respect - s.baseRespect : null;
  const o = d.objects.find(x => x.id === L.sel);
  let html = `<div class="lab-card"><div class="lab-h">${esc(d.toolName)} · ${d.from} → ${d.to}</div>
    <div class="lab-kv"><span>Objects</span><b>${s.objects}</b><span>Interactions</span><b>${s.interactions}</b><span>Median life</span><b>${s.lifeMedian ?? '—'} candles</b></div>
    <div class="lab-kv"><span>Respected (holds)</span><b>${pc(s.respect)}</b><span>Random lines</span><b>${pc(s.baseRespect)}</b><span>Edge</span><b class="${better > 0 ? 'win' : 'loss'}">${better == null ? '—' : (better > 0 ? '+' : '') + Math.round(better * 100) + ' pts'}</b></div>
    <table class="lab-t"><thead><tr><th>Close</th><th>n</th><th>Respected</th><th>Random</th><th>Moved</th></tr></thead><tbody>
    ${s.byType.map(r => `<tr><td>${r.type}</td><td>${r.n}</td><td>${pc(r.rate)}</td><td class="dim">${pc(r.baseRate)}</td><td>${r.react ?? '—'}</td></tr>`).join('')}</tbody></table>
    <div class="dim" style="font-size:11px">Ends: ${Object.entries(s.ends).map(([k, v]) => `${k} ${v}`).join(' · ')} · respected = ${d.P.react} ATR away within ${d.P.look} candles before a setup break · your marks: ✓ ${d.marked.ok} ✗ ${d.marked.wrong} ? ${d.marked.unsure}</div></div>`;
  if (o) {
    const m = o.mark || {};
    html += `<div class="lab-card lab-sel"><div class="lab-h">${esc(o.kind)} · ${esc(o.tag)} <span class="dim">${dt(o.born)} → ${o.end ? dt(o.end) : 'alive'}</span></div>
      <div style="font-size:12px;margin:2px 0 6px">${esc(o.why)}</div>
      <div style="font-size:12px;margin-bottom:6px">${o.reason ? '✝ ' + esc(o.reason) : 'Still alive at the end of the window.'}</div>
      <table class="lab-t"><thead><tr><th>When (UTC)</th><th>Close</th><th>Side</th><th>Result</th></tr></thead><tbody>
      ${o.ev.map(e => `<tr><td>${dt(e.t)}</td><td>${e.type}</td><td>${e.side}</td><td class="${e.ok ? 'win' : e.type === 'B' || e.type === 'false break' ? 'dim' : 'loss'}">${e.react != null ? `${e.react} ATR ${e.ok ? '✓' : '✗'}` : e.thru != null ? `through ${e.thru} ATR` : ''}</td></tr>`).join('') || '<tr><td colspan="4" class="dim">No interaction.</td></tr>'}</tbody></table>
      <div class="lab-verdict">${[['ok', '✓ Right'], ['wrong', '✗ Wrong'], ['unsure', '? Unsure']].map(([v, l]) => `<button class="btn${m.v === v ? ' primary' : ''}" data-v="${v}">${l}</button>`).join('')}${m.v ? '<button class="btn" data-v="clear">Clear</button>' : ''}</div>
      <select id="labWhat" style="width:100%;margin-top:6px">${WHAT.map(([k, l]) => `<option value="${k}" ${m.what === k ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <textarea id="labNote" rows="2" placeholder="Note (what the course would do here)" style="width:100%;margin-top:6px">${esc(m.note || '')}</textarea></div>`;
  }
  const xs = shown();
  html += `<div class="lab-card" style="padding:6px 8px"><div style="display:flex;gap:6px;align-items:center"><b style="font-size:12px">Objects</b><span class="dim" style="font-size:11px">click = show it alone · j / k = next / previous</span>
      <select id="labFilter" style="margin-left:auto">${[['all', 'All'], ['unmarked', 'Not marked'], ['alive', 'Alive'], ['ok', 'Marked ✓'], ['wrong', 'Marked ✗'], ['unsure', 'Marked ?']].map(([k, l]) => `<option value="${k}" ${S.filter === k ? 'selected' : ''}>${l}</option>`).join('')}</select></div></div>
    <div class="lab-list">${xs.map(x => `<div class="lab-row${x.id === L.sel ? ' on' : ''}" data-o="${esc(x.id)}"><span class="lab-m">${x.mark ? { ok: '✓', wrong: '✗', unsure: '?' }[x.mark.v] : ''}</span>
      <span>${dt(x.born)}</span><span>${esc(x.tag)}</span><span>${x.ev.length} int.</span><span>${pc(x.respect)}</span><span class="dim">${x.reason ? esc(x.reason.split(':')[0]) : 'alive'}</span></div>`).join('')}</div>`;
  el.innerHTML = html;
  el.querySelectorAll('[data-o]').forEach(r => r.onclick = () => select(r.dataset.o, true));
  el.querySelector('#labFilter').onchange = e => { S.filter = e.target.value; W.save(); push(); side(); };
  el.querySelectorAll('[data-v]').forEach(b => b.onclick = () => verdict(b.dataset.v));
}

async function verdict(v) {
  const o = L.d.objects.find(x => x.id === L.sel); if (!o) return;
  const what = L.el.querySelector('#labWhat')?.value || '', note = L.el.querySelector('#labNote')?.value || '';
  try {
    const r = await journalApi('/duomo/lab/mark', { pair: L.d.pair, tool: L.d.tool, id: o.id, v, what, note });
    o.mark = r.mark; L.d.marked = r.marked; side(); push();
  } catch (e) { toast('Mark: ' + e.message, 'err'); }
}

function setReplay(t) {
  L.replay = t; L.el.querySelector('#labRp').hidden = t == null;
  const c = L.chart;
  if (t == null) { c.setReplay(null); c.live = true; msg(''); return; }
  const B = c.bars; let lo = 0, hi = B.length - 1, r = 0;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (B[m].t + LAB_SEC <= t) { r = m; lo = m + 1; } else hi = m - 1; }
  c.live = false; c.setReplay(r);
  const span = c.view.b - c.view.a; if (r > c.view.b - 3 || r < c.view.a) { c.view = { a: r - span * 0.8, b: r + span * 0.2 }; c.req(); }
  msg('Replay ' + new Date(t * 1000).toISOString().slice(0, 16).replace('T', ' ') + ' UTC · ← →');
}
