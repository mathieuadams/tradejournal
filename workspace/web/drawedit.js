// The drawing editor (double-click a drawing / right-click → Edit), shared by the Workspace and the Duomo page:
// label, colour, style, price (horizontal lines), and Extend left / Extend right for the 2-point tools.
import { W } from './ctx.js';
import { h, esc, modal, closeModal } from './util.js';

const EXT = ['trend', 'fib', 'rect', 'zone'];
// right-extension defaults: fib and zone extend right unless switched off; trend / rect don't
const rightOn = d => (d.type === 'fib' || d.type === 'zone') ? d.extend !== false : !!d.extend;

export function editDrawing(d) {
  const colors = ['#2962ff', '#f5a623', '#089981', '#f23645', '#e040fb', '#00bcd4', '#d1d4dc'];
  const ext = EXT.includes(d.type);
  const el = h(`<div class="dialog"><div class="ph"><h3>Edit ${esc(d.type)}</h3></div><div class="pbody">
    <label class="field"><span>Label</span><input name="text" value="${esc(d.text || '')}"></label>
    <div class="field"><span>Color</span><div class="row" style="justify-content:flex-start;gap:6px">${colors.map(c => `<button data-c="${c}" style="flex:none;width:24px;height:24px;border-radius:5px;background:${c};${(d.color || '') === c ? 'outline:2px solid #fff' : ''}"></button>`).join('')}</div></div>
    <label class="field"><span>Style</span><select name="style"><option value="solid">Solid</option><option value="dashed">Dashed</option><option value="dotted">Dotted</option></select></label>
    ${ext ? '<label class="toggle">Extend left <span class="sw" data-sw="L"></span></label><label class="toggle">Extend right <span class="sw" data-sw="R"></span></label>' : ''}
    ${d.type === 'hline' || d.type === 'hray' ? `<label class="field"><span>Price</span><input name="price" type="number" step="any" value="${d.points[0].p}"></label>` : ''}
  </div><div class="foot"><button class="btn ghost" data-a="del">Delete</button><span class="grow"></span><button class="btn ghost" data-a="no">Cancel</button><button class="btn primary" data-a="ok">Save</button></div></div>`);
  el.querySelector('[name=style]').value = d.style || 'solid';
  let color = d.color, L = !!d.extendL, R = rightOn(d);
  const paint = () => { el.querySelectorAll('[data-sw]').forEach(s => s.classList.toggle('on', s.dataset.sw === 'L' ? L : R)); };
  paint();
  el.onclick = e => {
    const c = e.target.closest('[data-c]'); if (c) { color = c.dataset.c; el.querySelectorAll('[data-c]').forEach(x => { x.style.outline = x === c ? '2px solid #fff' : ''; }); return; }
    const s = e.target.closest('[data-sw]'); if (s) { if (s.dataset.sw === 'L') L = !L; else R = !R; paint(); return; }
    const a = e.target.closest('[data-a]'); if (!a) return;
    if (a.dataset.a === 'ok') {
      W.pushUndo(); d.text = el.querySelector('[name=text]').value; d.color = color; d.style = el.querySelector('[name=style]').value;
      if (ext) { d.extendL = L; d.extend = R; }
      const pr = el.querySelector('[name=price]'); if (pr && pr.value) d.points[0].p = +pr.value; W.setDrawings(W.drawings());
    }
    if (a.dataset.a === 'del') { W.pushUndo(); W.setDrawings(W.drawings().filter(x => x !== d)); }
    closeModal();
  };
  modal(el);
}
