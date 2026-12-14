// The drawing toolbar on the left of the chart (Workspace and the Duomo page): Quant, cursor, drawing tools, magnet,
// hide / show and remove the drawings of the symbol. Needs W.chart, W.state, W.drawings / W.setDrawings / W.pushUndo.
import { W } from './ctx.js';
import { $, $$, h, esc, confirmDialog } from './util.js';

const TOOLS = [
  ['cursor', 'Cursor', '<path d="M5 3l14 8-6 2-2 6z"/>'],
  ['trend', 'Trend line', '<path d="M4 19L20 5"/><circle cx="4" cy="19" r="1.5"/><circle cx="20" cy="5" r="1.5"/>'],
  ['hline', 'Horizontal line', '<path d="M3 12h18"/><circle cx="12" cy="12" r="1.5"/>'],
  ['hray', 'Horizontal ray', '<path d="M8 12h13"/><circle cx="7" cy="12" r="1.8"/>'],
  ['vline', 'Vertical line', '<path d="M12 3v18"/>'],
  ['rect', 'Rectangle', '<rect x="4" y="6" width="16" height="12" rx="1"/>'],
  ['fib', 'Fib retracement (click the start of the move, then its end)', '<path d="M3 5h18M3 9h18M3 13h18M3 19h18" stroke-dasharray="0"/><path d="M5 19L19 5" stroke-dasharray="2 2"/>'],
  ['text', 'Text', '<path d="M5 6h14M12 6v13"/>'],
  ['measure', 'Measure (price / % / bars)', '<path d="M4 20L20 4M7 17l2 2M10 14l2 2M13 11l2 2M16 8l2 2"/>'],
];
export function mountDrawbar(onQuant) {
  const el = $('#drawbar'); el.innerHTML = '';
  const q = h(`<button class="quant" title="Ask Quant (AI)"><svg viewBox="0 0 24 24"><path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z"/></svg>Quant</button>`);
  q.onclick = () => onQuant && onQuant(); el.appendChild(q); el.appendChild(h('<div class="dsep"></div>'));
  for (const [id, title, path] of TOOLS) {
    const b = h(`<button data-tool="${id}" title="${title}"><svg viewBox="0 0 24 24">${path}</svg></button>`);
    b.onclick = () => setDrawTool(W.chart.tool === id && id !== 'cursor' ? 'cursor' : id); el.appendChild(b);
  }
  el.appendChild(h('<div class="dsep"></div>'));
  const mag = h(`<button title="Magnet: snap to OHLC" data-x="magnet"><svg viewBox="0 0 24 24"><path d="M6 4v8a6 6 0 0012 0V4h-4v8a2 2 0 01-4 0V4z"/></svg></button>`);
  mag.onclick = () => { W.state.magnet = !W.state.magnet; W.chart.magnet = W.state.magnet; mag.classList.toggle('on', W.state.magnet); W.save(); };
  mag.classList.toggle('on', !!W.state.magnet); W.chart.magnet = !!W.state.magnet; el.appendChild(mag);
  const hide = h(`<button title="Hide / show drawings"><svg viewBox="0 0 24 24"><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/></svg></button>`);
  hide.onclick = () => { const d = W.drawings(); const any = d.some(x => !x.hidden); d.forEach(x => { x.hidden = any; }); W.setDrawings(d); hide.classList.toggle('on', any); };
  el.appendChild(hide);
  const del = h(`<button title="Remove all drawings on this symbol"><svg viewBox="0 0 24 24"><path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/></svg></button>`);
  del.onclick = async () => { if (!W.drawings().length) return; if (await confirmDialog('Remove drawings', `Remove all ${W.drawings().length} drawings on ${esc(W.tab().symbol)}?`, 'Remove', 'sell')) { W.pushUndo(); W.setDrawings([]); } };
  el.appendChild(del);
  syncDrawTools();
}
export function setDrawTool(t) { W.chart.setTool(t); syncDrawTools(); }
export function syncDrawTools() { $$('#drawbar [data-tool]').forEach(b => b.classList.toggle('on', b.dataset.tool === W.chart.tool)); }

