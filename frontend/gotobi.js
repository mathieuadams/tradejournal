// Swing → Gotobi (USDJPY): short the 09:55 Tokyo fix on gotobi days (Ito & Yamada 2017), the controls, and the ramp into the fix.
S.gb = S.gb || { cfg: null, v: null };

async function gbLoad() {
  const el = $('#sw-body'); if (!el) return;
  let v;
  try { v = await api('/gotobi'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  S.gb.v = v; if (!S.gb.cfg) S.gb.cfg = { ...v.cfg };
  if (S.sw.kind !== 'gotobi' || !$('#sw-body')) return;
  $('#sw-body').innerHTML = gbHtml();
  clearTimeout(gbLoad.h); if (v.job && v.job.status === 'running') gbLoad.h = setTimeout(gbLoad, 4000);
}

const GB_F = [['entry', 'Entry (UTC, 00:55 = 09:55 Tokyo)', 'text'], ['exit', 'Exit (UTC)', 'text'], ['stop', 'Stop (pips)', 0.5], ['slip', 'Slippage (pips)', 0.1],
  ['commission', 'Commission (pips)', 0.1], ['risk', 'Risk per trade (%)', 0.1], ['start', 'From', 'date'], ['end', 'To', 'date'],
  ['ramp', 'Ramp starts (UTC, 23:00 = 08:00 Tokyo)', 'text'], ['rampStop', 'Ramp long stop (pips, 0 = none)', 0.5], ['randoms', 'Random calendars', 100]];

function gbHtml() {
  const G = S.gb, c = G.cfg, v = G.v || {}, r = v.res, j = v.job || {}, run = j.status === 'running';
  const p = x => x == null ? '—' : (x > 0 ? '+' : '') + (+x).toFixed(2), pc = x => x == null ? '—' : (x * 100).toFixed(0) + '%', pc1 = x => x == null ? '—' : (x * 100).toFixed(1) + '%';
  const f = ([k, lab, st]) => `<label class="f">${lab}<input data-gb="${k}" type="${st === 'text' ? 'text' : st === 'date' ? 'date' : 'number'}" ${typeof st === 'number' ? `step="${st}"` : ''} value="${esc(String(c[k] ?? ''))}" style="width:${st === 'text' ? 150 : 100}px"></label>`;
  let h = `<section class="panel"><div class="hd"><h2>Gotobi · USDJPY Tokyo fix</h2><span class="dim" style="font-size:13px">short at 09:55 Tokyo on gotobi days, out at 10:30 · and the ramp into the fix</span><div class="grow"></div>
      <button class="btn" data-gbb="reset">Defaults</button><button class="btn primary" data-gbb="run" style="margin-left:6px" ${run ? 'disabled' : ''}>${run ? 'Running…' : 'Run'}</button></div>
    ${run ? `<div class="bd dim">${esc(j.msg || 'Running…')}</div>` : j.status === 'error' ? `<div class="bd loss">${esc(j.msg || '')}</div>` : ''}
    <div class="bd" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">${GB_F.map(f).join('')}</div>
    <div class="bd note">Gotobi days: the 5th, 10th, 15th, 20th, 25th, 30th and the last day of February; on a weekend or a Japanese holiday, the business day before. Data: Dukascopy 1-minute USDJPY (bid; the spread measured from ask candles every 10th day). The first run downloads 2016 → yesterday (a few minutes).</div></section>`;
  if (!r) return h + `<div class="panel"><div class="empty">Press Run.</div></div>`;
  const row = (lab, x) => `<tr><td>${lab}</td><td class="r">${x.n}</td><td class="r ${cls(x.pips)}"><b>${p(x.pips)}</b></td><td class="r">${x.t ?? '—'}</td><td class="r">${pc(x.win)}</td><td class="r">${pc(x.stopped)}</td></tr>`;
  h += `<section class="panel"><div class="hd"><h2>The trade</h2><span class="dim" style="font-size:13px">${r.days} business days ${esc(r.from)} → ${esc(r.to)} · spread ${r.spread} pips (${r.spreadDays} days measured) + ${r.cfg.slip} slippage</span></div><div class="bd" style="overflow:auto">
    ${r.holidayWarning ? '<div class="note loss">The Japanese holiday list ends in 2026: later gotobi days may be off by one.</div>' : ''}
    <table class="tbl"><thead><tr><th></th><th class="r">Trades</th><th class="r">Pips / trade (net)</th><th class="r">t</th><th class="r">Win</th><th class="r">Stopped</th></tr></thead><tbody>
    ${row('Gotobi days', r.gotobi)}${row('Same trade, other days', r.other)}${row('Gotobi, 2018 on (after the paper)', r.afterPaper)}</tbody></table>
    <div class="note">After ${r.cfg.commission} pip commission: <b>${p(r.netCommission)}</b> pips per gotobi trade. Average move 09:00 → fix: gotobi ${p(r.path.into[0])} vs other ${p(r.path.into[1])} · fix → exit: gotobi ${p(r.path.after[0])} vs other ${p(r.path.after[1])} (USDJPY up = +).</div>
    <div style="display:flex;gap:24px;flex-wrap:wrap;margin-top:8px">
      <table class="tbl" style="width:auto"><thead><tr><th>Calendar shifted</th><th class="r">Pips</th></tr></thead><tbody>${Object.entries(r.shift).map(([k, x]) => `<tr><td>${+k > 0 ? '+' : ''}${k} day${Math.abs(k) > 1 ? 's' : ''}</td><td class="r">${p(x)}</td></tr>`).join('')}<tr><td><b>Real</b></td><td class="r"><b>${p(r.gotobi.pips)}</b></td></tr></tbody></table>
      <table class="tbl" style="width:auto"><thead><tr><th>${r.random.n} random calendars</th><th class="r">Pips</th></tr></thead><tbody><tr><td>Best</td><td class="r">${p(r.random.best)}</td></tr><tr><td>Median</td><td class="r">${p(r.random.median)}</td></tr><tr><td>Reached the real result</td><td class="r">${r.random.reached}</td></tr></tbody></table>
      <table class="tbl" style="width:auto"><thead><tr><th>Money (${r.cfg.risk}% risk, after commission)</th><th class="r"></th></tr></thead><tbody><tr><td>Growth over ${r.money.years} years</td><td class="r">×${r.money.x}</td></tr><tr><td>Per year</td><td class="r ${cls(r.money.cagr)}">${pc1(r.money.cagr)}</td></tr><tr><td>Max drawdown</td><td class="r loss">${pc1(r.money.mdd)}</td></tr></tbody></table></div></div></section>`;
  h += `<section class="panel"><div class="hd"><h2>By year</h2></div><div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th>Year</th><th class="r">Gotobi trades</th><th class="r">Pips / trade</th><th class="r">t</th><th class="r">Other days</th><th class="r">Money</th></tr></thead><tbody>
    ${r.years.map(y => `<tr><td>${y.year}</td><td class="r">${y.gotobi.n}</td><td class="r ${cls(y.gotobi.pips)}">${p(y.gotobi.pips)}</td><td class="r">${y.gotobi.t ?? '—'}</td><td class="r ${cls(y.other.pips)}">${p(y.other.pips)}</td><td class="r ${cls(r.money.byYear[y.year])}">${pc1(r.money.byYear[y.year])}</td></tr>`).join('')}</tbody></table></div></section>`;
  h += `<section class="panel"><div class="hd"><h2>Average Tokyo morning</h2><span class="dim" style="font-size:13px">USDJPY pips vs 09:00 Tokyo, minute by minute</span></div><div class="bd">${gbPath(r)}</div></section>`;
  for (const x of r.ramp) {
    h += `<section class="panel"><div class="hd"><h2>The ramp from ${esc(x.tokyo)} Tokyo</h2><span class="dim" style="font-size:13px">${esc(x.start)} UTC → the fix, then the fix → ${esc(r.cfg.exit)} UTC (USDJPY up = +)</span></div><div class="bd" style="overflow:auto">
      <div class="kv">
        <div><div class="k">Ramp, gotobi / other</div><div class="v"><b>${p(x.ramp[0])}</b> / ${p(x.ramp[1])} <span class="dim">(t ${x.rampT ?? '—'}, up ${pc(x.upShare)})</span></div></div>
        <div><div class="k">After the fix, gotobi / other</div><div class="v"><b>${p(x.after[0])}</b> / ${p(x.after[1])}</div></div>
        <div><div class="k">Given back on average</div><div class="v"><b>${x.giveBack == null ? '—' : pc(x.giveBack)}</b> of the ramp</div></div>
        <div><div class="k">Days that ramped up (${x.upDays})</div><div class="v">all back ${pc(x.allBack)} · half ${pc(x.halfBack)} · kept rising ${pc(x.keptRising)}</div></div>
        <div><div class="k">Bigger ramp → bigger drop?</div><div class="v">${x.slope == null ? '—' : p(x.slope)} pips per pip <span class="dim">(corr ${x.corr ?? '—'})</span></div></div>
        <div><div class="k">The ramp traded long</div><div class="v ${cls(x.long.gotobi)}"><b>${p(x.long.gotobi)}</b> <span class="dim">(t ${x.long.t ?? '—'}, win ${pc(x.long.win)}; other ${p(x.long.other)})</span></div></div>
        <div><div class="k">Long the ramp + short the fix</div><div class="v ${cls(x.both.pips)}"><b>${p(x.both.pips)}</b> pips / day <span class="dim">(t ${x.both.t ?? '—'}, before 2× commission)</span></div></div></div>
      <table class="tbl" style="margin-top:10px"><thead><tr><th>Gotobi days by ramp size</th><th class="r">Days</th><th class="r">Ramp</th><th class="r">After the fix</th><th class="r">The fix short (net)</th><th class="r">t</th></tr></thead><tbody>
        ${x.terciles.map(t => `<tr><td>${esc(t.label)}</td><td class="r">${t.days}</td><td class="r">${p(t.ramp)}</td><td class="r">${p(t.after)}</td><td class="r ${cls(t.fix)}">${p(t.fix)}</td><td class="r">${t.fixT ?? '—'}</td></tr>`).join('')}</tbody></table>
      <div class="note">By year (gotobi): ${x.byYear.map(y => `${y.year} ramp ${p(y.ramp)} · long ${p(y.long)} · after ${p(y.after)}`).join(' &nbsp;|&nbsp; ')}</div></div></section>`;
  }
  h += `<section class="panel"><div class="hd"><h2>Every day</h2><div class="grow"></div><button class="btn" data-gbb="csv">Export (CSV)</button></div></section>`;
  return h;
}

function gbPath(r) {
  const a = r.avgPath.gotobi || [], b = r.avgPath.other || [], n = Math.max(a.length, b.length); if (n < 2) return '';
  const W = 900, H = 220, all = [...a, ...b].filter(x => x != null), lo = Math.min(0, ...all), hi = Math.max(0, ...all);
  const X = i => i / (n - 1) * W, Y = y => H - 14 - (y - lo) / ((hi - lo) || 1) * (H - 28);
  const line = (v, col) => `<polyline fill="none" stroke="${col}" stroke-width="2" points="${v.map((y, i) => y == null ? '' : `${X(i).toFixed(1)},${Y(y).toFixed(1)}`).filter(Boolean).join(' ')}"/>`;
  const em = (+r.cfg.entry.slice(0, 2)) * 60 + (+r.cfg.entry.slice(3));
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px"><line x1="0" x2="${W}" y1="${Y(0)}" y2="${Y(0)}" stroke="#555" stroke-dasharray="3 3"/>
    <line x1="${X(em)}" x2="${X(em)}" y1="0" y2="${H}" stroke="#888" stroke-dasharray="4 4"/>${line(b, '#868c99')}${line(a, '#f7a600')}
    <text x="${X(em) + 4}" y="12" fill="#888" font-size="11">fix ${(+r.cfg.entry.slice(0, 2) + 9) % 24}:${r.cfg.entry.slice(3)}</text></svg>
    <div class="dim" style="font-size:12px"><span style="color:#f7a600">■</span> gotobi days &nbsp; <span style="color:#868c99">■</span> other days · 09:00 → ${(+r.cfg.exit.slice(0, 2) + 9) % 24}:${r.cfg.exit.slice(3)} Tokyo</div>`;
}

document.addEventListener('change', e => {
  const t = e.target; if (!(t.dataset && t.dataset.gb) || !S.gb.cfg) return;
  S.gb.cfg[t.dataset.gb] = t.type === 'number' ? +t.value : t.value;
});
document.addEventListener('click', async e => {
  const b = e.target.closest && e.target.closest('[data-gbb]'); if (!b) return;
  const G = S.gb, a = b.dataset.gbb;
  try {
    if (a === 'reset') { G.cfg = { ...G.v.default }; $('#sw-body').innerHTML = gbHtml(); }
    if (a === 'run') { await api('/gotobi', { method: 'POST', body: { cfg: G.cfg } }); gbLoad(); }
    if (a === 'csv') {
      const r = G.v && G.v.res; if (!r) return;
      const rows = ['day,gotobi,net_pips,stopped,into_fix_pips,after_fix_pips', ...r.trades.map(t => [t.day, t.gotobi, t.net, t.stopped, t.into, t.after].join(','))];
      const u = URL.createObjectURL(new Blob([rows.join('\n')], { type: 'text/csv' }));
      const l = document.createElement('a'); l.href = u; l.download = 'gotobi_days.csv'; l.click(); URL.revokeObjectURL(u);
    }
  } catch (err) { toast(err.message); }
});
