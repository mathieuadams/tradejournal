// Running → Prop firm challenge: the running strategies replayed in a prop-firm evaluation, starting on every trading day.
S.pf = S.pf || { r: null, busy: false, err: '', q: { firm: 'topstep50', unit: 'mini', source: 'both' }, open: null };

async function pfLoad() {
  const P = S.pf; P.busy = true; P.err = ''; pfPaint();
  try { P.r = await api('/propfirm?' + new URLSearchParams(Object.entries(P.q).filter(([, v]) => v !== '' && v != null)).toString()); }
  catch (e) { P.err = e.message; }
  P.busy = false; pfPaint();
}
function pfPaint() { const el = $('#pf-box'); if (el) el.innerHTML = pfHtml(); }

function pfHtml() {
  const P = S.pf, r = P.r, R = (r && r.rules) || {}, q = P.q;
  const pc = x => x == null ? '—' : Math.round(x * 100) + '%';
  const num = (k, lab, w = 80, title = '') => `<label class="f" title="${esc(title)}">${lab}<input type="number" data-pf="${k}" value="${q[k] ?? R[k] ?? ''}" style="width:${w}px"></label>`;
  let h = `<section class="panel" style="margin-top:16px"><div class="hd"><h2>Prop firm challenge</h2><span class="dim" style="font-size:13px">Would these strategies pass an evaluation? Their trades (study history, then paper) replayed in a challenge started on every trading day</span></div>
    <div class="bd" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
      <label class="f">Firm<select data-pf="firm">${Object.entries((r && r.firms) || { topstep50: 'Topstep 50K Combine' }).map(([k, v]) => `<option value="${k}"${q.firm === k ? ' selected' : ''}>${esc(v)}</option>`).join('')}</select></label>
      <label class="f">Contracts<select data-pf="unit"><option value="mini"${q.unit === 'mini' ? ' selected' : ''}>Minis (NQ / ES)</option><option value="micro"${q.unit === 'micro' ? ' selected' : ''}>Micros (MNQ / MES)</option></select></label>
      <label class="f">Trades<select data-pf="source">${[['both', 'Study + paper'], ['study', 'Study only'], ['paper', 'Paper only']].map(([k, l]) => `<option value="${k}"${q.source === k ? ' selected' : ''}>${l}</option>`).join('')}</select></label>
      ${num('target', 'Profit target $')}${num('mll', 'Max loss $')}
      <label class="f">Drawdown<select data-pf="trail">${[['eod', 'End-of-day trailing'], ['intraday', 'Intraday trailing'], ['static', 'Static']].map(([k, l]) => `<option value="${k}"${(q.trail || R.trail) === k ? ' selected' : ''}>${l}</option>`).join('')}</select></label>
      ${num('dll', 'Daily loss $', 80, '0 = none')}${num('consistency', 'Best day ≤ % of profit', 70, '0 = no consistency rule')}${num('minDays', 'Min days', 60)}${num('maxDays', 'Time limit (days)', 70)}${num('maxMinis', 'Max minis', 60)}${num('fee', 'Fee / month $', 70)}
      <button class="btn primary" data-pfb="run" ${P.busy ? 'disabled' : ''}>${P.busy ? 'Simulating…' : 'Simulate'}</button></div>`;
  if (P.err) h += `<div class="bd loss">${esc(P.err)}</div>`;
  if (r && r.msg) h += `<div class="bd dim">${esc(r.msg)}</div>`;
  if (r && r.rows && r.rows.length) {
    h += `<div class="bd note">${esc(R.name || '')}: +$${R.target} target, $${R.mll} ${R.trail === 'static' ? 'static' : R.trail === 'eod' ? 'end-of-day trailing' : 'intraday trailing'} max loss${R.dll ? `, $${R.dll} daily loss (${R.dllHard ? 'fails' : 'stops the day'})` : ''}${R.consistency ? `, best day ≤ ${R.consistency}% of profit` : ''}${R.minDays ? `, ${R.minDays} days min` : ''}, ${R.maxDays} trading days max. Rules change: check them with the firm. Drawdown is measured on closed trades, so intraday trailing comes out a little kinder than the real thing.</div>
    <div class="bd" style="overflow:auto"><table class="tbl" style="min-width:900px"><thead><tr><th>Strategy</th><th class="r">Trades</th><th class="r">Avg day</th><th class="r">Worst day</th><th class="r">Best size</th><th class="r">Pass</th><th class="r">Blown (max loss)</th><th class="r">Daily loss</th><th class="r">Ran out of time</th><th class="r">Days to pass</th><th class="r">Cost to get funded</th><th></th></tr></thead><tbody>
    ${r.rows.map(x => { if (x.error) return `<tr><td>${esc(x.name)}</td><td colspan="11" class="dim">${esc(x.error)}</td></tr>`;
      const b = x.best || {}, open = P.open === x.id;
      return `<tr${x.id === 'all' ? ' style="border-top:2px solid var(--line)"' : ''}><td><b>${esc(x.name)}</b><div class="sub">${esc(x.from)} → ${esc(x.to)} · ${b.starts || 0} challenges</div></td><td class="r">${x.trades}</td>
        <td class="r ${cls(x.day.avg)}">${money(x.day.avg)}</td><td class="r loss">${money(x.day.worst)}</td><td class="r"><b>${b.n || '—'}</b> ${R.unit === 'micro' ? 'micro' : 'mini'}${b.n > 1 ? 's' : ''}</td>
        <td class="r ${b.pass >= 0.5 ? 'gain' : b.pass >= 0.3 ? '' : 'loss'}"><b>${pc(b.pass)}</b></td><td class="r">${pc(b.mll)}</td><td class="r">${R.dllHard ? pc(b.dll) : '—'}</td><td class="r">${pc(b.time)}</td><td class="r">${b.days ?? '—'}</td><td class="r">${b.cost != null ? money(b.cost, false) : '—'}</td>
        <td><button class="btn sm" data-pfo="${x.id}">${open ? 'Hide sizes' : 'All sizes'}</button></td></tr>
        ${open ? `<tr><td colspan="12"><table class="tbl"><thead><tr><th class="r">Size</th><th class="r">Pass</th><th class="r">Blown</th><th class="r">Daily loss</th><th class="r">Out of time</th><th class="r">Median days</th><th class="r">Cost to get funded</th><th class="r">Challenges</th></tr></thead><tbody>
          ${x.sizes.map(z => `<tr${z.n === b.n ? ' style="background:rgba(80,120,200,.12)"' : ''}><td class="r">${z.n}</td><td class="r"><b>${pc(z.pass)}</b></td><td class="r">${pc(z.mll)}</td><td class="r">${pc(z.dll)}</td><td class="r">${pc(z.time)}</td><td class="r">${z.days ?? '—'}</td><td class="r">${z.cost != null ? money(z.cost, false) : '—'}</td><td class="r">${z.starts}</td></tr>`).join('')}</tbody></table></td></tr>` : ''}`; }).join('')}
    </tbody></table></div>
    <div class="bd note">Pass = hit the target within the rules before the time limit. Cost to get funded = monthly fee × months per attempt ÷ pass rate. "Best size" maximises the pass rate. The study history is in-sample for most strategies: expect live pass rates to be lower.</div>`;
  } else if (P.busy) h += `<div class="bd dim">Simulating…</div>`;
  return h + '</section>';
}

document.addEventListener('change', e => {
  const t = e.target; if (!t || !t.dataset || !t.dataset.pf) return;
  const P = S.pf, k = t.dataset.pf;
  if (k === 'firm') { P.q = { firm: t.value, unit: P.q.unit, source: P.q.source }; return pfLoad(); }
  P.q[k] = t.value;
  if (k === 'unit' || k === 'source' || k === 'trail') pfLoad();
});
document.addEventListener('click', e => {
  const b = e.target.closest && e.target.closest('[data-pfb],[data-pfo]'); if (!b) return;
  if (b.dataset.pfb === 'run') return pfLoad();
  if (b.dataset.pfo) { S.pf.open = S.pf.open === b.dataset.pfo ? null : b.dataset.pfo; pfPaint(); }
});
