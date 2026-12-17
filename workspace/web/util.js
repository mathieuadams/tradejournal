// Small DOM / network helpers shared by the workspace modules.
export const $ = (s, r = document) => r.querySelector(s);
export const $$ = (s, r = document) => [...r.querySelectorAll(s)];
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
export function h(html) { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; }
export const sleep = ms => new Promise(r => setTimeout(r, ms));
export function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
export function throttle(fn, ms) { let last = 0, t = null; return (...a) => { const now = Date.now(); if (now - last >= ms) { last = now; fn(...a); } else if (!t) t = setTimeout(() => { t = null; last = Date.now(); fn(...a); }, ms - (now - last)); }; }

// Served at /ws/ behind the journal (same site, same sign-in) or at / on its own.
export const BASE = location.pathname.startsWith('/ws') ? '/ws' : '';
export const LOCAL = !window.TJ_CONFIG || !!window.TJ_CONFIG.local;
export async function authToken() { if (LOCAL || !window.Auth) return null; return window.Auth.token(); }
export async function authHeaders() { const t = await authToken(); return t ? { Authorization: 'Bearer ' + t } : {}; }
export function toSignIn() { location.assign('/'); }
// The journal's own API (same sign-in): Unusual Whales data uses the token saved on the journal's Data page.
// ---- idle: 25 minutes without touching the page -> "Still there?" warning with a 5-minute countdown (any click/key
// dismisses it); no answer -> disconnected: no more server calls (background jobs stop 30 minutes later); click reconnects ----
(() => {
  if (window.__tjIdleInit) return;
  window.__tjIdleInit = true;
  const WARN = 25, GRACE = 5;                              // warning after 25 min idle, disconnect 5 min later
  let last = Date.now(), box = null;
  const css = 'position:fixed;inset:0;z-index:99999;background:rgba(10,12,16,.82);display:flex;align-items:center;justify-content:center;font:500 15px Inter,system-ui,sans-serif;color:#d1d4dc;text-align:center;backdrop-filter:blur(2px)';
  const show = html => { if (!box) { box = document.createElement('div'); box.style.cssText = css; document.body.appendChild(box); } box.innerHTML = html; };
  const touch = () => { if (window.__tjIdle) return; last = Date.now(); if (box) { box.remove(); box = null; } };
  for (const ev of ['pointerdown', 'keydown', 'wheel', 'touchstart']) addEventListener(ev, touch, { passive: true, capture: true });
  setInterval(() => {
    if (window.__tjIdle) return;
    const idle = (Date.now() - last) / 1000, left = Math.ceil(WARN * 60 + GRACE * 60 - idle);
    if (left <= 0) {
      window.__tjIdle = true;
      show(`<div><div style="font-size:20px;font-weight:700;margin-bottom:8px">Disconnected</div><div>No activity for ${WARN + GRACE} minutes.</div><div style="margin-top:14px;color:#5b8cff">Click anywhere to reconnect</div></div>`);
      box.style.cursor = 'pointer'; box.onclick = () => location.reload();
      dispatchEvent(new Event('tj-idle'));                 // live streams close
    } else if (idle >= WARN * 60) {
      show(`<div style="background:#1e222d;border:1px solid #2a2e39;border-radius:10px;padding:22px 30px"><div style="font-size:18px;font-weight:700;margin-bottom:8px">Still there?</div><div>Disconnecting in <b>${Math.floor(left / 60)}:${String(left % 60).padStart(2, '0')}</b> to save costs.</div><button style="margin-top:14px;background:#2962ff;color:#fff;border:0;border-radius:6px;padding:8px 18px;font:600 14px Inter,system-ui,sans-serif;cursor:pointer">Stay connected</button></div>`);
    }
  }, 1000);
})();

export async function journalApi(path, body) {
  if (window.__tjIdle) return new Promise(() => {});      // paused (idle): no calls until reconnected
  const C = window.TJ_CONFIG || {};
  if (!C.apiUrl) throw new Error('This comes from the journal: open the workspace from the journal (signed in).');
  const r = await fetch(C.apiUrl + path, body === undefined ? { headers: await authHeaders() }
    : { method: 'POST', headers: { ...(await authHeaders()), 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  let j = null; try { j = await r.json(); } catch { /* not json */ }
  if (!r.ok) throw new Error((j && (j.error || j.message)) || `HTTP ${r.status}`);
  return j;
}
// in use: tell the journal every 5 minutes while a Workspace / Duomo / Analyzer tab is open, so its 5-minute background
// jobs run (they stop 30 minutes after the last open page)
if ((window.TJ_CONFIG || {}).apiUrl && !window.__tjBeat) {
  window.__tjBeat = true;
  const beat = () => journalApi('me').catch(() => {});
  setTimeout(beat, 3000); setInterval(beat, 5 * 60 * 1000);
}
export async function api(path, body, method) {
  if (window.__tjIdle) return new Promise(() => {});
  const headers = await authHeaders();
  const opt = body === undefined ? { method: method || 'GET', headers } : { method: method || 'POST', headers: { ...headers, 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch(BASE + '/api/' + path, opt);
  let j = null; try { j = await r.json(); } catch { /* not json */ }
  if (r.status === 401 && j && j.signin) { toSignIn(); throw new Error('Sign in to the journal first'); }
  if (!r.ok) throw new Error((j && j.error) || `HTTP ${r.status}`);
  return j;
}

export function toast(msg, kind = '', ms = 3500) {
  const t = h(`<div class="toast ${kind}">${esc(msg)}</div>`); document.getElementById('toasts').appendChild(t);
  setTimeout(() => t.remove(), ms);
}

export const hidden = () => document.body.classList.contains('privacy');   // privacy mode (screen sharing): amounts masked
export const money = (v, d = 2) => hidden() ? '$•••' : (v < 0 ? '-$' : '$') + Math.abs(v ?? 0).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
export const signed = (v, d = 2) => (v >= 0 ? '+' : '') + (v ?? 0).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
export const pct = v => (v >= 0 ? '+' : '') + (v ?? 0).toFixed(2) + '%';
const FX6 = /^(EUR|GBP|AUD|NZD|USD)(USD|JPY|CAD|CHF)$/;
export function priceDigits(p, sym) { if (sym && FX6.test(sym)) return sym.endsWith('JPY') ? 3 : 5; return !p ? 2 : p < 1 ? 4 : p < 10 ? 3 : 2; }

// popover anchored to an element; closes on outside click / Escape
let popClose = null;
export function popover(anchor, content, { align = 'left', onClose } = {}) {
  closePopover();
  const p = document.getElementById('popover'); p.innerHTML = ''; p.appendChild(content); p.hidden = false;
  const r = anchor.getBoundingClientRect(), pw = p.offsetWidth, ph = p.offsetHeight;
  let x = align === 'right' ? r.right - pw : r.left, y = r.bottom + 4;
  x = Math.max(6, Math.min(innerWidth - pw - 6, x)); if (y + ph > innerHeight - 6) y = Math.max(6, r.top - ph - 4);
  p.style.left = x + 'px'; p.style.top = y + 'px';
  const out = e => { if (!p.contains(e.target) && !anchor.contains(e.target)) closePopover(); };
  const key = e => { if (e.key === 'Escape') closePopover(); };
  setTimeout(() => { document.addEventListener('pointerdown', out, true); document.addEventListener('keydown', key, true); });
  popClose = () => { document.removeEventListener('pointerdown', out, true); document.removeEventListener('keydown', key, true); p.hidden = true; p.innerHTML = ''; onClose && onClose(); };
  return p;
}
export function popAt(x, y, content) {
  const fake = { getBoundingClientRect: () => ({ left: x, right: x, top: y, bottom: y }), contains: () => false };
  return popover(fake, content);
}
export function closePopover() { if (popClose) { const f = popClose; popClose = null; f(); } }

let modalClose = null;
export function modal(content, { onClose, cls = '' } = {}) {
  closeModal();
  const back = document.getElementById('modal'), box = document.getElementById('modalBox');
  box.className = 'modal ' + cls; box.innerHTML = ''; box.appendChild(content); back.hidden = false;
  const key = e => { if (e.key === 'Escape') { e.stopPropagation(); closeModal(); } };
  const click = e => { if (e.target === back) closeModal(); };
  document.addEventListener('keydown', key, true); back.addEventListener('pointerdown', click);
  modalClose = () => { document.removeEventListener('keydown', key, true); back.removeEventListener('pointerdown', click); back.hidden = true; box.innerHTML = ''; onClose && onClose(); };
  return box;
}
export function closeModal() { if (modalClose) { const f = modalClose; modalClose = null; f(); } }

export function confirmDialog(title, bodyHtml, okText = 'Confirm', okCls = 'primary') {
  return new Promise(res => {
    let done = false;
    const el = h(`<div class="dialog"><div class="ph"><h3>${esc(title)}</h3></div><div class="pbody">${bodyHtml}</div>
      <div class="foot"><button class="btn ghost" data-a="no">Cancel</button><button class="btn ${okCls}" data-a="yes">${esc(okText)}</button></div></div>`);
    el.addEventListener('click', e => { const a = e.target.closest('[data-a]'); if (!a) return; done = true; closeModal(); res(a.dataset.a === 'yes'); });
    modal(el, { onClose: () => { if (!done) res(false); } });
    setTimeout(() => el.querySelector('[data-a=yes]').focus());
  });
}

export function nyNow() {
  const o = {}; for (const p of new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', hourCycle: 'h23', weekday: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date())) o[p.type] = p.value;
  return { wd: o.weekday, h: +o.hour, m: +o.minute, s: +o.second, date: `${o.year}-${o.month}-${o.day}` };
}
export function marketStatus() {
  const n = nyNow(), t = n.h * 60 + n.m, wk = !['Sat', 'Sun'].includes(n.wd);
  if (!wk) return { open: false, text: 'US stocks are closed (weekend).' };
  if (t >= 570 && t < 960) return { open: true, text: 'US stocks are open.' };
  if (t >= 240 && t < 570) return { open: false, text: 'US stocks are in pre-market.' };
  if (t >= 960 && t < 1200) return { open: false, text: 'US stocks are in after-hours.' };
  return { open: false, text: 'US stocks are closed.' };
}
export function fmtTime(sec) { const d = new Date(sec * 1000); return d.toLocaleString('en-US', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false }); }
