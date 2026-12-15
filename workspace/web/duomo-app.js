// Duomo, on its own page (out of the Workspace): one forex chart with the journal engine's overlay, the multi-timeframe
// view and the Lab — the same modules the Workspace used (duomoov.js, mtf.js, lab.js), on a small W of their own.
// State (pair, timeframe, mode, the overlay's toggles) is kept in this browser under "duomo-state".
import { W } from './ctx.js';
import { Chart } from './chart.js';
import { $, h, api, toast, priceDigits, LOCAL, authToken, toSignIn, BASE } from './util.js';
import { FX, mountDuomo, renderChips } from './duomoov.js';
import { mountDrawbar } from './drawbar.js';
import { editDrawing } from './drawedit.js';

const TFS = [['15m', 900], ['1h', 3600], ['4h', 14400], ['1D', 86400], ['1W', 604800]];
const SEC = Object.fromEntries(TFS);
let S = null;                                       // {bars, more, loading}

function loadState() {
  let st = {};
  try { st = JSON.parse(localStorage.getItem('duomo-state') || '{}'); } catch { /* fresh */ }
  st.symbol = FX.includes(st.symbol) ? st.symbol : 'EURUSD'; st.tf = SEC[st.tf] ? st.tf : '1h'; st.mode ||= 'chart';
  st.duomo ||= { on: true }; st.duomo.on = true; st.scripts ||= []; st.sees ??= true; st.drawings ||= {};
  return st;
}
W.state = loadState();
W.save = () => { try { localStorage.setItem('duomo-state', JSON.stringify(W.state)); } catch { /* full */ } };
W.tab = () => ({ id: 'duomo', symbol: W.state.symbol, tf: W.state.tf, indicators: [] });
W.setSymbol = async sym => { if (!FX.includes(sym)) { toast('Duomo runs on the forex majors.', 'err'); return; } W.state.symbol = sym; W.save(); syncHeader(); await loadBars(); W.emit('tab', W.tab()); };
W.setTf = async tf => { W.state.tf = tf; W.save(); syncHeader(); await loadBars(); W.emit('tab', W.tab()); };
W.openSide = () => {};
// drawings, per pair (kept with the page's state)
W.drawings = (sym = W.state.symbol) => ((W.state.drawings ||= {})[sym] ||= []);
const undo = [];
W.pushUndo = () => { undo.push({ s: W.state.symbol, d: JSON.stringify(W.drawings()) }); if (undo.length > 60) undo.shift(); };
W.setDrawings = (list, sym = W.state.symbol) => { (W.state.drawings ||= {})[sym] = list; if (sym === W.state.symbol) W.chart.setDrawings(list); W.save(); W.emit('drawings'); };
W.addDrawings = (list, sym = W.state.symbol) => { W.pushUndo(); W.setDrawings([...W.drawings(sym), ...list], sym); };
// what Quant (chat.js) reads / calls, on this page
W.account = null; W.indOut = []; W.replay = null;
W.activeBars = () => (S && S.bars) || [];
W.normTfStrict = s => { const k = String(s || '').toLowerCase().replace(/\s/g, ''); return { '15m': '15m', '15': '15m', '1h': '1h', '60': '1h', '60m': '1h', '4h': '4h', '240': '4h', '1d': '1D', 'd': '1D', 'daily': '1D', '1w': '1W', 'w': '1W', 'weekly': '1W' }[k] || null; };
W.newTab = (sym, tf) => { if (tf) W.state.tf = tf; W.setSymbol(sym); };
W.setType = () => {}; W.orderLines = () => {}; W.currentSide = () => null;
const noInd = () => { toast('Indicators live in the Workspace; this page draws the Duomo engine.', 'err'); return null; };
W.addIndicator = noInd; W.updateIndicator = noInd; W.removeIndicator = noInd;
W.toggleChat = force => { W.state.chatOpen = force ?? !W.state.chatOpen; $('#chatpane').classList.toggle('hide', !W.state.chatOpen); W.save(); W.chart && W.chart.req(); if (W.state.chatOpen) startChat(); };
let chat = null;
async function startChat() { if (chat) return chat; chat = await import('./chat.js'); chat.initChat(); return chat; }

async function loadBars() {
  const sym = W.state.symbol, tf = W.state.tf;
  S = { bars: [], more: true, loading: true };
  $('#dMsg').textContent = `Loading ${sym} ${tf}…`;
  try {
    const j = await api(`bars?symbol=${sym}&tf=${encodeURIComponent(tf)}&limit=${tf === '15m' ? 2500 : 1500}`);
    S.bars = j.bars.map(b => ({ t: b[0], o: b[1], h: b[2], l: b[3], c: b[4], v: b[5] })); S.more = j.more;
    const c = W.chart; c.setSymbol(sym, tf, SEC[tf], priceDigits(S.bars.at(-1)?.c, sym)); c.bars = S.bars; c._ha = null; c.fit(200);
    c.setDrawings(W.drawings());
    $('#dMsg').textContent = `${sym} · ${tf} · Dukascopy`;
  } catch (e) { $('#dMsg').textContent = e.message; toast(e.message, 'err'); }
  S.loading = false;
}
async function older() {
  if (!S || !S.more || S.loading || !S.bars.length) return;
  S.loading = true; W.chart.loadingMore = true; W.chart.req();
  try {
    const j = await api(`bars?symbol=${W.state.symbol}&tf=${encodeURIComponent(W.state.tf)}&limit=1500&before=${S.bars[0].t}`);
    const add = j.bars.map(b => ({ t: b[0], o: b[1], h: b[2], l: b[3], c: b[4], v: b[5] })).filter(b => b.t < S.bars[0].t);
    S.more = j.more && add.length > 0;
    if (add.length) { S.bars = add.concat(S.bars); W.chart.bars = S.bars; W.chart._ha = null; W.chart.prepend(add.length); }
  } catch (e) { S.more = false; }
  finally { S.loading = false; W.chart.loadingMore = false; W.chart.req(); }
}

function syncHeader() {
  $('#dPair').value = W.state.symbol;
  $('#dTf').querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.tf === W.state.tf));
  $('#dMode').querySelectorAll('button').forEach(b => b.classList.toggle('on', b.dataset.m === W.state.mode));
}

async function setMode(m) {
  const mtf = await import('./mtf.js'), lab = await import('./lab.js');
  mtf.closeMtf(); lab.closeLab();
  W.state.mode = m; W.save(); syncHeader();
  if (m === 'mtf') { W.state.mtfSym = W.state.symbol; mtf.openMtf(); }
  if (m === 'lab') { (W.state.lab ||= {}).pair = W.state.symbol; lab.openLab(); }
  // their ✕ comes back to the chart
  for (const id of ['#mtfClose', '#labClose']) { const b = document.querySelector(id); if (b) b.addEventListener('click', () => { W.state.mode = 'chart'; W.save(); syncHeader(); }); }
}

async function boot() {
  if (!LOCAL && !(await authToken())) { toSignIn(); return; }
  if (BASE !== '/ws') { $('#wsLink').href = './'; $('#journalLink').hidden = LOCAL; }
  $('#dPair').innerHTML = FX.map(s => `<option>${s}</option>`).join('');
  $('#dPair').onchange = e => W.setSymbol(e.target.value);
  $('#dTf').innerHTML = TFS.map(([tf]) => `<button data-tf="${tf}">${tf}</button>`).join('');
  $('#dTf').onclick = e => { const b = e.target.closest('[data-tf]'); if (b) W.setTf(b.dataset.tf); };
  $('#dMode').onclick = e => { const b = e.target.closest('[data-m]'); if (b) setMode(b.dataset.m); };
  try { W.cfg = await api('config'); } catch { W.cfg = { llm: 'demo' }; }
  W.chart = new Chart($('#chart'), {
    onNeedMore: older, span: 200,
    onDrawingAdd: d => { W.pushUndo(); W.setDrawings([...W.drawings(), d]); },
    onDrawingsChange: () => { W.save(); W.emit('drawings'); },
    onDrawingDelete: d => { W.pushUndo(); W.setDrawings(W.drawings().filter(x => x !== d)); },
    onDrawingEdit: hit => editDrawing(hit.d),
    onToolDone: () => import('./drawbar.js').then(x => x.setDrawTool('cursor')),
  });
  mountDrawbar(async () => { W.toggleChat(true); const c = await startChat(); c.focusChat(); });
  $('#toggleChat').onclick = () => W.toggleChat();
  if (W.state.chatOpen) W.toggleChat(true);
  document.addEventListener('keydown', e => { if ((e.ctrlKey || e.metaKey) && e.key === 'z' && !/INPUT|TEXTAREA/.test(document.activeElement.tagName) && undo.length) { const u = undo.pop(); W.state.drawings[u.s] = JSON.parse(u.d); W.setDrawings(W.drawings()); } });
  syncHeader();
  await loadBars();
  mountDuomo();                                    // the overlay's menu on #duomoBtn, and its reload on symbol / timeframe changes
  if (W.state.mode !== 'chart') setMode(W.state.mode);
}
boot();
