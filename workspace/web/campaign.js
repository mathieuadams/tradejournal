// Trade campaign (Options panel, live mode): everything you did on one underlying — e.g. WDC: a long call, calls sold
// against it and bought back — added up as money in and out, so you see what is still at risk and what the open legs
// must bring back for the whole trade to be risk-free. Tick / untick fills to say which belong to this trade (kept per
// account and underlying). Server: /api/live/campaign (server/campaign.py).
import { W } from './ctx.js';
import { esc, api, toast, money, hidden } from './util.js';
import { acct, placeOptionLive } from './live.js';

const C = { und: null, data: null, at: 0, busy: false };
const key = () => `${(acct() || {}).id}|${C.und}`;
const saved = () => (W.state.camp ||= {})[key()];
const occLabel = s => { const m = /^([A-Z.]+)(\d{2})(\d{2})(\d{2})([CP])(\d{8})$/.exec(s || ''); return m ? `${m[3]}/${m[4]}/${m[2]} ${+m[6] / 1000}${m[5]}` : s; };
const f2 = v => v == null ? '—' : (+v).toFixed(2);
const sgn = v => (v > 0 ? '+' : '') + money(v, 0);
const qty = v => hidden() ? '••' : String(v);

export function setCampaignUnderlying(u) { if (C.und !== u) { C.und = u; C.und_set = true; C.data = null; } }

export async function renderCampaign(force) {
  const el = document.getElementById('opCamp'); if (!el) return;
  const a = acct(); if (!a) { el.innerHTML = ''; return; }
  const want = C.und || (W.tab().symbol || '').toUpperCase();
  if (C.data && !C.data.error && C.data.underlying === want) draw(el);   // the last answer right away: the panel keeps its height
  if (force || !C.data || C.data.underlying !== want || Date.now() - C.at > 60000) {
    if (C.busy) return draw(el);
    C.busy = true; C.und = want;
    try {
      const inc = saved();
      C.data = await api('live/campaign', { account: a.id, underlying: C.und, include: inc || null, days: 365 }); C.at = Date.now();
      if (!C.data.fills.length && !C.und_set) {                 // nothing on the chart's symbol: the first underlying with open legs
        const g = (C.data.groups || []).find(x => x.open > 0) || (C.data.groups || [])[0];
        if (g && g.underlying !== C.und) { C.und = g.underlying; C.busy = false; return renderCampaign(true); }
      }
    } catch (e) { C.data = { error: e.message }; }
    finally { C.busy = false; }
  }
  draw(el);
}

function draw(el) {
  const keep = [el.closest('.pbody'), el.closest('.pbody')?.parentElement].filter(Boolean).map(x => [x, x.scrollTop]);
  drawBody(el);
  for (const [x, t] of keep) if (x.scrollTop !== t) x.scrollTop = t;
}

function drawBody(el) {
  const d = C.data; if (!d) { el.innerHTML = '<div class="dim">Loading…</div>'; return; }
  if (d.error) { el.innerHTML = `<div class="note warn-box">Campaign: ${esc(d.error)}</div>`; return; }
  const r = d.result, inc = new Set(d.include), groups = d.groups || [];
  const open = r.legs.filter(l => l.status === 'open'), one = open.length === 1 && open[0].qty > 0 ? open[0] : null;
  const need = one ? r.atRisk / (one.qty * (one.asset === 'option' ? 100 : 1)) : null;
  let say;
  if (r.riskFree) say = `<div class="cp-say ok"><b>Risk-free.</b> You've taken out <b>${money(r.lockedIn, 0)}</b> more than you put in — whatever the open legs do${open.some(l => l.qty < 0) ? ' (short legs still carry their own risk)' : ''}.</div>`;
  else if (open.length) say = `<div class="cp-say warn"><b>${money(r.atRisk, 0)}</b> is still in this trade (you put in ${money(r.paid, 0)}, took out ${money(r.received, 0)}). The open legs must bring back at least that for the whole trade to be risk-free${one ? ` — selling the ${esc(occLabel(one.symbol))} for <b>${f2(need)}</b> or more` : ''}. Now they're worth <b>${money(r.openValue, 0)}</b> → <b class="${r.pnl >= 0 ? 'up' : 'dn'}">${sgn(r.pnl)}</b> on the whole trade.</div>`;
  else say = `<div class="cp-say ${r.net >= 0 ? 'ok' : 'warn'}">Closed: the whole trade made <b class="${r.net >= 0 ? 'up' : 'dn'}">${sgn(r.net)}</b>.</div>`;
  const tile = (k, v, cls = '') => `<div class="cp-tile"><div class="k">${k}</div><div class="v ${cls}">${v}</div></div>`;
  el.innerHTML = `<div class="cp"><div class="tree-sec" style="display:flex;gap:6px;align-items:center">Trade campaign
      <select id="cpUnd" style="margin-left:6px">${[...new Set([C.und, ...groups.map(g => g.underlying)])].map(u => { const g = groups.find(x => x.underlying === u); return `<option ${u === C.und ? 'selected' : ''} value="${esc(u)}">${esc(u)}${g ? ` · ${g.open ? g.open + ' open' : 'closed'} · ${g.fills} fills` : ''}</option>`; }).join('')}</select>
      <span class="grow"></span><a class="btn sm" href="analyze.html?sym=${encodeURIComponent(C.und || '')}" target="_blank" title="Risk graph of this trade (P&L by price at expiry / a date / today), chain, what-if legs — own tab">Analyze ↗</a><button class="btn sm" id="cpReset" title="Back to: every fill since the first open leg was bought">Default fills</button><button class="btn sm" id="cpRef">⟳</button></div>
    <div class="cp-tiles">${tile('Put in', money(r.paid, 0))}${tile('Taken out', money(r.received, 0))}${tile(r.riskFree ? 'Locked in' : 'Still at risk', money(r.riskFree ? r.lockedIn : r.atRisk, 0), r.riskFree ? 'up' : '')}
      ${tile('Open legs now', money(r.openValue, 0))}${tile('Whole trade now', sgn(r.pnl), r.pnl >= 0 ? 'up' : 'dn')}${tile('Realized (closed legs)', sgn(r.realized), r.realized >= 0 ? 'up' : 'dn')}</div>
    ${say}
    ${r.payoff ? `<div style="margin:4px 0 2px"><b>At expiry ${esc(r.expiry || '')}</b> <span class="dim">· break-even ${r.breakevens.length ? r.breakevens.map(f2).join(' / ') : '—'} · ${esc(C.und)} now ${f2(r.spot)}</span></div>${payoff(r)}` : ''}
    <table><thead><tr><th>Leg</th><th>Status</th><th>Qty</th><th>Cash in / out</th><th>Realized</th><th>Mark</th><th>Value</th><th></th></tr></thead><tbody>
    ${r.legs.map(l => `<tr><td class="l mono">${esc(l.asset === 'option' ? occLabel(l.symbol) : l.symbol)}</td><td>${l.status}</td><td class="${l.qty > 0 ? 'up' : l.qty < 0 ? 'dn' : ''}">${l.qty ? qty(l.qty) : '—'}</td>
      <td class="${l.cash >= 0 ? 'up' : 'dn'}">${sgn(l.cash)}</td><td>${l.realized ? sgn(l.realized) : '—'}</td><td>${f2(l.mark)}</td><td>${l.qty ? money(l.value, 0) : '—'}</td>
      <td>${l.status === 'open' && l.asset === 'option' ? `<button class="btn sm" data-close="${esc(l.symbol)}" data-q="${l.qty}">Close</button>` : ''}</td></tr>`).join('')}</tbody></table>
    <div class="dim" style="margin:8px 0 3px">Fills — tick the ones that belong to this trade (${inc.size} of ${d.fills.length})</div>
    <table><thead><tr><th class="l">✓</th><th class="l">Date</th><th class="l">Action</th><th class="l">Contract</th><th>Qty</th><th>Price</th><th>Cash</th></tr></thead><tbody>
    ${d.fills.slice().reverse().map(f => { const opt = f.asset === 'option', buy = f.qty > 0, act = opt ? (buy ? (f.effect === 'closing' ? 'BTC' : 'BTO') : (f.effect === 'closing' ? 'STC' : 'STO')) : (buy ? 'BUY' : 'SELL');
      return `<tr class="${inc.has(f.id) ? '' : 'off'}"><td class="l"><input type="checkbox" data-f="${esc(f.id)}" ${inc.has(f.id) ? 'checked' : ''}></td><td class="l">${esc((f.t || '').slice(0, 10))}</td><td class="l">${act}</td><td class="l mono">${esc(opt ? occLabel(f.symbol) : f.symbol)}</td><td>${qty(Math.abs(f.qty))}</td><td>${hidden() ? '•••' : f2(f.price)}</td><td class="${f.cash >= 0 ? 'up' : 'dn'}">${sgn(f.cash)}</td></tr>`; }).join('')}</tbody></table>
    <div class="dim" style="font-size:11px;margin-top:4px">Cash includes fees. Still at risk = what you put in minus what you took out. At expiry: every open leg at its intrinsic value on the first open expiry (a later-expiring leg is worth at least that).</div></div>`;
  el.querySelector('#cpUnd').onchange = e => { C.und = e.target.value; C.und_set = true; renderCampaign(true); };
  el.querySelector('#cpRef').onclick = () => renderCampaign(true);
  el.querySelector('#cpReset').onclick = () => { delete (W.state.camp ||= {})[key()]; W.save(); renderCampaign(true); };
  el.querySelectorAll('[data-f]').forEach(cb => cb.onchange = () => {
    const s = new Set(C.data.include); if (cb.checked) s.add(cb.dataset.f); else s.delete(cb.dataset.f);
    (W.state.camp ||= {})[key()] = [...s]; W.save(); renderCampaign(true);
  });
  el.querySelectorAll('[data-close]').forEach(b => b.onclick = async () => {
    const q = +b.dataset.q, l = r.legs.find(x => x.symbol === b.dataset.close);
    const lim = prompt(`Close ${Math.abs(q)} ${occLabel(b.dataset.close)} — limit price (blank = market)`, l && l.mark ? l.mark.toFixed(2) : ''); if (lim == null) return;
    await placeOptionLive(b.dataset.close, q > 0 ? 'sell' : 'buy', Math.abs(q), +lim > 0 ? +lim : null);
    setTimeout(() => renderCampaign(true), 2500);
  });
}

function payoff(r) {
  const P = r.payoff, Wd = 560, H = 150, pad = 4;
  const xs = P.map(p => p[0]), ys = P.map(p => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(0, ...ys), y1 = Math.max(0, ...ys);
  const X = x => pad + (x - x0) / (x1 - x0) * (Wd - 2 * pad), Y = y => H - pad - (y - y0) / ((y1 - y0) || 1) * (H - 2 * pad);
  const path = P.map((p, i) => `${i ? 'L' : 'M'}${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join('');
  const area = `${path}L${X(x1)},${Y(0)}L${X(x0)},${Y(0)}Z`;
  const sx = r.spot ? X(r.spot) : null;
  return `<svg viewBox="0 0 ${Wd} ${H}" style="width:100%;height:${H}px">
    <defs><clipPath id="cpUp"><rect x="0" y="0" width="${Wd}" height="${Y(0)}"/></clipPath><clipPath id="cpDn"><rect x="0" y="${Y(0)}" width="${Wd}" height="${H}"/></clipPath></defs>
    <path d="${area}" fill="rgba(8,153,129,.22)" clip-path="url(#cpUp)"/><path d="${area}" fill="rgba(242,54,69,.2)" clip-path="url(#cpDn)"/>
    <line x1="0" x2="${Wd}" y1="${Y(0)}" y2="${Y(0)}" stroke="currentColor" opacity=".35"/>
    <path d="${path}" fill="none" stroke="#2962ff" stroke-width="1.6"/>
    ${r.breakevens.map(b => `<line x1="${X(b)}" x2="${X(b)}" y1="0" y2="${H}" stroke="#f5a623" stroke-dasharray="3 3"/><text x="${X(b) + 3}" y="12" font-size="10" fill="#f5a623">${b.toFixed(2)}</text>`).join('')}
    ${sx != null ? `<line x1="${sx}" x2="${sx}" y1="0" y2="${H}" stroke="currentColor" opacity=".5"/><text x="${sx + 3}" y="${H - 6}" font-size="10" fill="currentColor" opacity=".7">now ${r.spot.toFixed(2)}</text>` : ''}
    <text x="4" y="${Y(y1) + 10}" font-size="10" fill="currentColor" opacity=".6" class="pv">${hidden() ? '' : money(y1, 0)}</text><text x="4" y="${Y(y0) - 3}" font-size="10" fill="currentColor" opacity=".6">${hidden() ? '' : money(y0, 0)}</text></svg>`;
}
