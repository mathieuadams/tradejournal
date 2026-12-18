// Symbol linking, as in thinkorswim: the chart, the options panel and the options analyzer (any browser tab) each get a
// link colour; changing the symbol in one changes it in every other one with the same colour. Off = not linked.
export const COLORS = [null, '#f23645', '#26a69a', '#2962ff'];
export const NAMES = ['Not linked', 'Red', 'Green', 'Blue'];
const KEY = 'tj-link';
const ch = 'BroadcastChannel' in window ? new BroadcastChannel('tj-link') : null;
const subs = [];
const read = () => { try { return JSON.parse(localStorage.getItem(KEY) || '{}'); } catch { return {}; } };
export function color(who) { const v = read()[who]; return v == null ? 1 : v; }          // red by default: all linked as before
export function setColor(who, c) { const m = read(); m[who] = c; try { localStorage.setItem(KEY, JSON.stringify(m)); } catch { /* private mode */ } }
export function publish(who, sym) {
  const c = color(who); if (!c || !sym) return;
  const msg = { c, sym: String(sym).toUpperCase(), who };
  ch && ch.postMessage(msg);
  for (const f of subs) f(msg);                         // the other panels of this page
}
// f(sym) when a linked panel of the same colour changes its symbol (not the panel itself)
export function onLink(who, f) {
  const h = m => { if (m.who !== who && m.c && m.c === color(who)) f(m.sym); };
  subs.push(h); ch && ch.addEventListener('message', e => h(e.data));
}
export function chip(who) {
  const c = color(who);
  return `<button class="lk-chip" data-link="${who}" title="Link: ${NAMES[c]} (click to change). Panels with the same colour show the same symbol.">
    <i style="${c ? `background:${COLORS[c]}` : ''}" class="${c ? '' : 'off'}"></i></button>`;
}
// clicks on any chip: cycle Off → Red → Green → Blue; cb(who, colour) to re-render
export function wireChips(cb) {
  document.addEventListener('click', e => {
    const b = e.target.closest('[data-link]'); if (!b) return;
    e.preventDefault(); e.stopPropagation();
    const who = b.dataset.link, c = (color(who) + 1) % COLORS.length;
    setColor(who, c);
    for (const x of document.querySelectorAll(`[data-link="${who}"] i`)) { x.style.background = c ? COLORS[c] : ''; x.classList.toggle('off', !c); x.parentElement.title = `Link: ${NAMES[c]} (click to change). Panels with the same colour show the same symbol.`; }
    cb && cb(who, c);
  }, true);
}
