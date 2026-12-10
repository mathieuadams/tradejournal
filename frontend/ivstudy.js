// Swing → IVR vs price: the IV rank and the price, same day and the moves after (direction and size).
S.ivs = S.ivs || { cfg: null, v: null };

async function ivLoad() {
  const el = $('#sw-body'); if (!el) return;
  let v;
  try { v = await api('/ivstudy'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  S.ivs.v = v; if (!S.ivs.cfg) S.ivs.cfg = { ...v.cfg };
  if (S.sw.kind !== 'ivs' || !$('#sw-body')) return;
  $('#sw-body').innerHTML = ivHtml();
  clearTimeout(ivLoad.h); if (v.job && v.job.status === 'running') ivLoad.h = setTimeout(ivLoad, 4000);
}

function ivHtml() {
  const T = S.ivs, c = T.cfg, v = T.v || {}, r = v.res, j = v.job || {}, run = j.status === 'running';
  const pc = (x, d = 2) => x == null ? '—' : (x > 0 ? '+' : '') + (x * 100).toFixed(d) + '%', p0 = x => x == null ? '—' : (x * 100).toFixed(0) + '%';
  const sz = x => x == null ? '—' : (x * 100).toFixed(2) + '%', cr = x => x == null ? '—' : (x > 0 ? '+' : '') + x.toFixed(3);
  const pt = x => x == null ? '—' : (x > 0 ? '+' : '') + x.toFixed(1);
  let h = `<section class="panel"><div class="hd"><h2>IVR vs price</h2><span class="dim" style="font-size:13px">how the IV rank and the price move together, and what the IV rank says about the next move</span><div class="grow"></div>
      <button class="btn" data-ivb="reset">Defaults</button><button class="btn primary" data-ivb="run" style="margin-left:6px" ${run ? 'disabled' : ''}>${run ? 'Running…' : 'Run'}</button></div>
    ${run ? `<div class="bd dim">${esc(j.msg || 'Running…')}</div>` : j.status === 'error' ? `<div class="bd loss">${esc(j.msg || '')}</div>` : ''}
    <div class="bd" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
      <label class="f">Universe<select data-iv="universe"><option value="list"${c.universe === 'list' ? ' selected' : ''}>These symbols</option><option value="nasdaq100"${c.universe === 'nasdaq100' ? ' selected' : ''}>Nasdaq-100 (today's members)</option></select></label>
      <label class="f">Symbols<input data-iv="symbols" type="text" value="${esc(c.symbols)}" style="width:420px"></label>
      <label class="f">IVR change over (days)<input data-iv="chgDays" type="number" step="1" value="${c.chgDays}" style="width:90px"></label>
      <label class="f">Big move (%)<input data-iv="bigMove" type="number" step="0.5" value="${c.bigMove}" style="width:90px"></label>
      <label class="f">Std-dev channel length (bars)<input data-iv="length" type="number" step="50" value="${c.length}" style="width:110px"></label></div>
    <div class="bd note">Data: Unusual Whales daily IV rank (1 year) and close, as far back as your plan goes (API Basic / Advance: Jan 2024). IVR in points (0-100). Forward returns: close to close after 1 / 5 / 20 days.</div></section>`;
  if (!r) return h + `<div class="panel"><div class="empty">Press Run.</div></div>`;
  if (r.zone) h += ivZone(r.zone);
  const s = r.same;
  h += `<section class="panel"><div class="hd"><h2>Same day</h2><span class="dim" style="font-size:13px">${r.n} symbols · ${r.days} days · ${esc(r.from || '')} → ${esc(r.to || '')}</span></div><div class="bd">
    <div class="kv">
      <div><div class="k">Corr(return, IVR change)</div><div class="v"><b>${cr(s.corr)}</b> <span class="dim">(t ${s.t ?? '—'})</span></div></div>
      <div><div class="k">Up days (${s.upDays.n})</div><div class="v">IVR ${pt(s.upDays.dR)} pts · fell on ${p0(s.upDays.ivrDown)}</div></div>
      <div><div class="k">Down days (${s.downDays.n})</div><div class="v">IVR ${pt(s.downDays.dR)} pts · rose on ${p0(s.downDays.ivrUp)}</div></div>
      <div><div class="k">Up ≥ ${r.cfg.bigMove}% (${s.bigUp.n})</div><div class="v">IVR ${pt(s.bigUp.dR)} pts</div></div>
      <div><div class="k">Down ≥ ${r.cfg.bigMove}% (${s.bigDown.n})</div><div class="v">IVR ${pt(s.bigDown.dR)} pts</div></div></div></div></section>`;
  const fw = r.fwd;
  h += `<section class="panel"><div class="hd"><h2>Does the IVR say anything about the next move?</h2><span class="dim" style="font-size:13px">correlations, all symbols pooled</span></div><div class="bd" style="overflow:auto">
    <table class="tbl"><thead><tr><th>Next</th><th class="r">IVR level → direction</th><th class="r">IVR level → size (|return|)</th><th class="r">IVR change (${r.cfg.chgDays}d) → direction</th><th class="r">Days</th></tr></thead><tbody>
    ${['1', '5', '20'].map(k => `<tr><td>${k} day${k === '1' ? '' : 's'}</td><td class="r">${cr(fw[k].rankDir)} <span class="dim">t ${fw[k].rankDirT ?? '—'}</span></td><td class="r">${cr(fw[k].rankSize)} <span class="dim">t ${fw[k].rankSizeT ?? '—'}</span></td><td class="r">${cr(fw[k].chgDir)} <span class="dim">t ${fw[k].chgDirT ?? '—'}</span></td><td class="r">${fw[k].n}</td></tr>`).join('')}</tbody></table>
    <div class="note">5- and 20-day windows overlap day to day, so their t-stats overstate the evidence (roughly divide by √5 and √20).</div></div></section>`;
  const btab = (title, rows, lab) => `<section class="panel"><div class="hd"><h2>${title}</h2></div><div class="bd" style="overflow:auto">
    <table class="tbl"><thead><tr><th>${lab}</th><th class="r">Days</th>${['1', '5', '20'].map(k => `<th class="r">Avg ${k}d</th><th class="r">Up ${k}d</th><th class="r">Size ${k}d</th>`).join('')}</tr></thead><tbody>
    ${rows.map(x => `<tr><td>${x.lo <= -1000 ? `< ${x.hi}` : x.hi >= 1000 ? `≥ ${x.lo}` : `${x.lo} – ${Math.min(100, x.hi)}`}</td><td class="r">${x.n}</td>${['1', '5', '20'].map(k => `<td class="r ${cls(x['avg' + k])}">${pc(x['avg' + k])}</td><td class="r">${p0(x['up' + k])}</td><td class="r">${sz(x['size' + k])}</td>`).join('')}</tr>`).join('')}
    <tr class="dim"><td>All days</td><td class="r">${r.days}</td>${['1', '5', '20'].map(k => `<td class="r">${pc(r.base[k].avg)}</td><td class="r">${p0(r.base[k].up)}</td><td class="r">${sz(r.base[k].size)}</td>`).join('')}</tr></tbody></table></div></section>`;
  h += btab('By IVR level', r.levels, 'IV rank');
  h += btab(`By IVR change over ${r.cfg.chgDays} days`, r.changes, 'IVR change (pts)');
  h += `<section class="panel"><div class="hd"><h2>Per symbol</h2><span class="dim" style="font-size:13px">most negative same-day link first</span></div><div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th>Symbol</th><th>From</th><th class="r">Days</th><th class="r">IVR now</th><th class="r">Same day corr</th><th class="r">IVR → 20d direction</th><th class="r">IVR → 20d size</th><th class="r">Avg 20d, IVR ≥ 80</th><th class="r">Avg 20d, IVR &lt; 20</th></tr></thead><tbody>
    ${r.syms.map(x => `<tr><td><b>${esc(x.sym)}</b></td><td>${esc(x.from)}</td><td class="r">${x.days}</td><td class="r">${x.rank}</td><td class="r">${cr(x.same)}</td><td class="r">${cr(x.rankDir20)}</td><td class="r">${cr(x.rankSize20)}</td><td class="r ${cls(x.up20HighRank)}">${pc(x.up20HighRank)}</td><td class="r ${cls(x.up20LowRank)}">${pc(x.up20LowRank)}</td></tr>`).join('')}</tbody></table>
    ${r.missing && r.missing.length ? `<div class="note">Skipped: ${esc(r.missing.join(', '))}</div>` : ''}</div></section>`;
  return h;
}

function ivZone(Z) {
  const pc = x => x == null ? '—' : (x > 0 ? '+' : '') + (x * 100).toFixed(1) + '%', p0 = x => x == null ? '—' : (x * 100).toFixed(0) + '%';
  const zl = x => x.lo <= -99 ? `≤ −3σ` : x.hi >= 99 ? `≥ +3σ` : `${x.lo > 0 ? '+' : x.lo < 0 ? '−' : ''}${Math.abs(x.lo)} → ${x.hi > 0 ? '+' : x.hi < 0 ? '−' : ''}${Math.abs(x.hi)}σ`;
  const ivl = ([a, b]) => b > 100 ? `IVR ≥ ${a}` : `IVR ${a}–${b}`;
  const cell = x => !x || !x.n || x.avg20 == null ? `<td class="r dim">${x && x.n ? x.n : '—'}</td><td></td>` : `<td class="r ${cls(x.avg20)}">${pc(x.avg20)} <span class="dim">(${x.n})</span></td><td class="r">${p0(x.down20)}</td>`;
  const B = Z.base, F = Z.focus;
  const fr = (lab, x) => !x || !x.n || x.avg20 == null ? `<tr><td>${lab}</td><td class="r">${x ? x.n : 0}</td><td colspan="5" class="dim">too few days</td></tr>` :
    `<tr><td>${lab}</td><td class="r">${x.n}</td><td class="r ${cls(x.avg5)}">${pc(x.avg5)}</td><td class="r ${cls(x.avg20)}"><b>${pc(x.avg20)}</b></td><td class="r">${p0(x.down20)}</td><td class="r">${p0(x.dd5)}</td><td class="r">${x.t ?? '—'}</td></tr>`;
  return `<section class="panel"><div class="hd"><h2>Std-dev channel × IV rank → the next move</h2><span class="dim" style="font-size:13px">${Z.length}-bar channel, point in time · ${Z.days} days · the close's place in the channel</span></div><div class="bd" style="overflow:auto">
    <table class="tbl"><thead><tr><th>Near the top / bottom</th><th class="r">Days</th><th class="r">Avg 5d</th><th class="r">Avg 20d</th><th class="r">Down after 20d</th><th class="r">Drop ≥5% within 20d</th><th class="r">t (20d blocks)</th></tr></thead><tbody>
    ${fr('All days (baseline)', B)}
    ${fr('<b>≥ +3σ, IVR ≥ 80</b>', F.top.highIvr)}${fr('≥ +3σ, IVR ≥ 80, channel rising', F.top.highIvrRising)}${fr('≥ +3σ, IVR ≥ 80 and up 10+ pts in 5d', F.top.highIvrUp)}${fr('≥ +3σ, IVR < 50', F.top.lowIvr)}
    ${fr('<b>≤ −3σ, IVR ≥ 80</b>', F.bottom.highIvr)}${fr('≤ −3σ, IVR < 50', F.bottom.lowIvr)}</tbody></table>
    <table class="tbl" style="margin-top:12px"><thead><tr><th rowspan="2">Channel zone</th><th colspan="2" class="r">All</th>${Z.ivg.map(g => `<th colspan="2" class="r">${ivl(g)}</th>`).join('')}<th colspan="2" class="r">Channel rising</th><th colspan="2" class="r">Channel falling</th></tr>
      <tr><th class="r">Avg 20d (days)</th><th class="r">Down</th>${Z.ivg.map(() => '<th class="r">Avg 20d</th><th class="r">Down</th>').join('')}<th class="r">Avg 20d</th><th class="r">Down</th><th class="r">Avg 20d</th><th class="r">Down</th></tr></thead><tbody>
    ${Z.rows.slice().reverse().map(x => `<tr><td><b>${zl(x)}</b></td>${cell(x.all)}${x.ivr.map(cell).join('')}${cell(x.rising)}${cell(x.falling)}</tr>`).join('')}</tbody></table>
    <div class="note">"Down" = the share of days whose close 20 trading days later is lower. A downturn signal would show a negative average and a "Down" share well above the baseline's ${p0(B.down20)}. t uses independent 20-day blocks (days ÷ 20), so it's conservative.</div></div></section>`;
}

document.addEventListener('change', e => {
  const t = e.target; if (!(t.dataset && t.dataset.iv) || !S.ivs.cfg) return;
  S.ivs.cfg[t.dataset.iv] = t.type === 'number' ? +t.value : t.value;
});
document.addEventListener('click', async e => {
  const b = e.target.closest && e.target.closest('[data-ivb]'); if (!b) return;
  const T = S.ivs, a = b.dataset.ivb;
  try {
    if (a === 'reset') { T.cfg = { ...T.v.default }; $('#sw-body').innerHTML = ivHtml(); }
    if (a === 'run') { await api('/ivstudy', { method: 'POST', body: { cfg: T.cfg } }); ivLoad(); }
  } catch (err) { toast(err.message); }
});
