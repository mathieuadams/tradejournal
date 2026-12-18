// Price alerts and "close when the stock hits X" (rules.py on the server: they work with the browser closed).
// From the chart: right-click → "Alert at …" / "Close positions when … reaches …", or the bell in the toolbar.
// Active rules are lines on the chart (orange = alert, red = close); drag one to move it, ✕ to delete it.
import { W } from './ctx.js';
import { esc, api, toast, modal, closeModal, h } from './util.js';
import { fmtPrice } from './chart.js';
import { acct } from './live.js';

const R = { list: [], live: false };
const undOf = s => { const m = /^([A-Z.]{1,6})\d{6}[CP]\d{8}$/.exec(s || ''); return m ? m[1] : s; };
const lastOf = sym => (W.quotes[sym] && W.quotes[sym].last) ?? (undOf(W.tab().symbol) === sym ? W.activeBars().at(-1)?.c : null);

export async function loadRules() {
  try { const j = await api('rules'); R.list = j.rules || []; R.live = j.live; } catch { /* server without rules */ }
  W.orderLines && W.orderLines();
}
// the chart's lines for the rules on this stock (an option chart shows its stock's rules too: same prices)
export function ruleLines(sym) {
  if (W.isOcc && W.isOcc(sym)) return [];
  return R.list.filter(r => r.sym === sym && (r.status === 'on' || r.status === 'off')).map(r => ({
    id: 'rule:' + r.id, kind: 'order', price: r.price, draggable: true, cancelable: true, color: r.kind === 'close' ? '#ff5252' : '#ff9800',
    label: `${r.status === 'off' ? '⏸ ' : ''}${r.kind === 'close' ? `CLOSE ${r.legs.map(l => short(l.symbol)).join(', ')}` : '🔔 ALERT'} ${r.op === '>=' ? '≥' : '≤'}`,
  }));
}
export async function moveRule(id, price) { try { await api('rules/' + id, { price }); } catch (e) { toast(e.message, 'err'); } loadRules(); }
export async function deleteRule(id) { try { await api('rules/' + id, undefined, 'DELETE'); } catch (e) { toast(e.message, 'err'); } loadRules(); }
const short = s => { const m = /^([A-Z.]{1,6})(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/.exec(s); return m ? `${m[3]}/${m[4]} ${+m[6] / 1000}${m[5]}` : `${s} stock`; };

// the dialog: alert or conditional close at a price
export function openRule(price, kind = 'alert') {
  const sym = undOf(W.tab().symbol), last = lastOf(sym), a = acct();
  price = price ?? last;
  const held = a ? a.positions.filter(p => (p.underlying || undOf(String(p.symbol).replace(/\s+/g, ''))) === sym) : [];
  const prec = price >= 1 ? 2 : 4;
  const rows = held.map((p, i) => `<label class="rl-leg"><input type="checkbox" data-leg="${i}" ${kind === 'close' ? 'checked' : ''}>
    <span class="mono">${esc(p.asset === 'option' ? short(String(p.symbol).replace(/\s+/g, '')) : sym + ' stock')}</span>
    <span class="dim">${p.qty > 0 ? '+' : ''}${p.qty}</span><span class="grow"></span><span class="dim">close</span><input type="number" data-q="${i}" value="${Math.abs(p.qty)}" min="1" max="${Math.abs(p.qty)}" style="width:70px"></label>`).join('');
  const mine = R.list.filter(r => r.sym === sym);
  const box = h(`<div class="dialog" style="width:560px"><div class="ph"><h3>${esc(sym)} · alert or close at a price</h3><span class="grow"></span><button class="icon-btn" data-x>✕</button></div><div class="pbody rl">
    <div class="rl-row"><span>When ${esc(sym)} is</span><select id="rlOp"><option value="auto">${last != null ? `${price >= last ? 'at or above' : 'at or below'} (from ${fmtPrice(last, prec)})` : 'auto'}</option><option value=">=">at or above</option><option value="<=">at or below</option></select>
      <input id="rlPx" type="number" step="0.01" value="${price != null ? (+price).toFixed(prec) : ''}" style="width:110px"></div>
    <div class="rl-row"><label><input type="radio" name="rlK" value="alert" ${kind === 'alert' ? 'checked' : ''}> Alert me (sound, notification)</label>
      <label><input type="radio" name="rlK" value="close" ${kind === 'close' ? 'checked' : ''} ${held.length ? '' : 'disabled'}> Close positions${held.length ? '' : ' (none on ' + esc(sym) + ')'}</label></div>
    <div id="rlClose" ${kind === 'close' ? '' : 'hidden'}>
      ${rows || ''}
      <div class="rl-row"><span class="dim">Order</span><select id="rlOt"><option value="MARKET">Market</option><option value="LIMIT">Limit at the bid / ask</option></select>
        <span class="dim">Schwab ${esc(a ? a.label : '')}</span></div>
      <div class="note" style="color:#f23645">Real money: when ${esc(sym)} reaches the price, the server sends the order(s) to your Schwab account (regular session only, 09:30–16:00 ET), even with this page closed.</div>
    </div>
    <div class="rl-row" style="justify-content:flex-end"><button class="btn primary" id="rlGo">Create</button></div>
    ${mine.length ? `<div class="tree-sec">Rules on ${esc(sym)}</div>${mine.map(r => `<div class="rl-item ${r.status}"><span>${r.kind === 'close' ? 'Close ' + esc(r.legs.map(l => short(l.symbol) + ' ×' + l.qty).join(', ')) : 'Alert'} when ${r.op === '>=' ? '≥' : '≤'} <b>${fmtPrice(r.price, prec)}</b></span>
      <span class="dim">${r.status === 'fired' ? 'fired ' + new Date(r.fired * 1000).toLocaleString() + (r.result && r.result !== 'alert' ? ' · ' + esc(r.result) : '') : r.status}</span>
      <span class="grow"></span>${r.status === 'on' || r.status === 'off' ? `<button class="btn sm" data-rp="${r.id}" data-st="${r.status === 'on' ? 'off' : 'on'}">${r.status === 'on' ? 'Pause' : 'Resume'}</button>` : ''}<button class="btn sm" data-rd="${r.id}">✕</button></div>`).join('')}` : ''}
  </div></div>`);
  modal(box);
  box.querySelector('[data-x]').onclick = () => closeModal();
  box.addEventListener('change', e => { if (e.target.name === 'rlK') box.querySelector('#rlClose').hidden = e.target.value !== 'close'; });
  box.addEventListener('click', async e => {
    const d = e.target.closest('[data-rd]'); if (d) { await deleteRule(d.dataset.rd); closeModal(); openRule(price, kind); return; }
    const pz = e.target.closest('[data-rp]'); if (pz) { await api('rules/' + pz.dataset.rp, { status: pz.dataset.st }).catch(x => toast(x.message, 'err')); await loadRules(); closeModal(); openRule(price, kind); return; }
    if (e.target.id !== 'rlGo') return;
    const px = +box.querySelector('#rlPx').value, k = box.querySelector('input[name=rlK]:checked').value;
    let op = box.querySelector('#rlOp').value;
    if (!(px > 0)) return toast('Enter a price', 'err');
    if (op === 'auto') { if (last == null) return toast('Pick at or above / at or below', 'err'); op = px >= last ? '>=' : '<='; }
    const body = { sym, price: px, op, kind: k };
    if (k === 'close') {
      body.legs = held.map((p, i) => ({ p, i })).filter(({ i }) => box.querySelector(`[data-leg="${i}"]`).checked)
        .map(({ p, i }) => ({ symbol: String(p.symbol).replace(/\s+/g, ''), asset: p.asset, qty: Math.min(Math.abs(p.qty), Math.max(1, +box.querySelector(`[data-q="${i}"]`).value || 1)) }));
      if (!body.legs.length) return toast('Tick the position(s) to close', 'err');
      body.account = a.id; body.otype = box.querySelector('#rlOt').value; body.confirm = 'LIVE';
      if (!confirm(`REAL MONEY: close ${body.legs.map(l => short(l.symbol) + ' ×' + l.qty).join(', ')} at ${body.otype.toLowerCase()} when ${sym} is ${op === '>=' ? 'at or above' : 'at or below'} ${px}?`)) return;
    }
    try { await api('rules', body); toast(k === 'close' ? `Close set: ${sym} ${op} ${px}` : `Alert set: ${sym} ${op} ${px}`, 'ok'); closeModal(); askNotify(); loadRules(); }
    catch (x) { toast(x.message, 'err'); }
  });
}

function askNotify() { try { if ('Notification' in window && Notification.permission === 'default') Notification.requestPermission(); } catch { /* no notifications */ } }
function beep() {
  try {
    const ac = new (window.AudioContext || window.webkitAudioContext)();
    [0, 0.25, 0.5].forEach(t => { const o = ac.createOscillator(), g = ac.createGain(); o.frequency.value = 880; o.connect(g); g.connect(ac.destination); g.gain.setValueAtTime(0.2, ac.currentTime + t); g.gain.exponentialRampToValueAtTime(0.001, ac.currentTime + t + 0.2); o.start(ac.currentTime + t); o.stop(ac.currentTime + t + 0.22); });
  } catch { /* no audio */ }
}
// a rule fired (the server's event stream)
export function onRuleFired(r) {
  const what = r.kind === 'close' ? `${r.sym} ${r.op === '>=' ? '≥' : '≤'} ${r.price}: ${r.result || 'close sent'}` : `${r.sym} ${r.op === '>=' ? 'at or above' : 'at or below'} ${r.price} (${r.firedPx})`;
  toast((r.kind === 'close' ? 'Conditional close · ' : '🔔 Alert · ') + what, r.kind === 'close' ? 'err' : 'ok');
  beep();
  try { if ('Notification' in window && Notification.permission === 'granted') new Notification(r.kind === 'close' ? 'Conditional close sent' : `Alert: ${r.sym}`, { body: what }); } catch { /* no notifications */ }
  loadRules();
}
setInterval(() => { if (!document.hidden) loadRules(); }, 60000);
