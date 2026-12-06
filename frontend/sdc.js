// Swing → Std-dev channel: the lower lines of a long (1000-bar) regression channel on big, liquid stocks: what happens
// after a touch (study), a strategy with FVG / inertia filters, and an optimizer.
S.sd = S.sd || { cfg: null, v: null, keys: null, by: 't', minN: 30, showU: false };

async function sdLoad() {
  const el = $('#sw-body'); if (!el) return;
  const D = S.sd;
  let v;
  try { v = await api('/sdc'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  D.v = v;
  if (!D.cfg) D.cfg = { ...v.cfg };
  if (!D.keys) { D.keys = v.opt.keys.length ? v.opt.keys : Object.keys(v.space); D.by = v.opt.by; D.minN = v.opt.minN; }
  if (S.sw.kind !== 'sdc' || !$('#sw-body')) return;
  $('#sw-body').innerHTML = sdHtml();
  const busy = (v.job && v.job.status === 'running') || (v.opt.job && v.opt.job.status === 'running');
  clearTimeout(sdLoad.h); if (busy) sdLoad.h = setTimeout(sdLoad, 4000);
}

const SD_LBL = { length: 'Channel length (bars)', line: 'Touched line', entry: 'Entry', win: 'Entry window (days after the touch)', fvg: 'FVG filter', fvgK: 'New FVG within (days)',
  inertia: 'Inertia filter', target: 'Target line', stop: 'Stop', stopPct: 'Stop (%)', maxHold: 'Max hold (days)' };
const SD_OPT = { line: [[-2, '−2σ'], [-3, '−3σ']], entry: [['touch', 'At the touch'], ['reclaim', 'Close back above the line'], ['fvg', 'First new bullish FVG']],
  fvg: [['off', 'Off'], ['active', 'Bullish FVG active'], ['new', 'New bullish FVG']], inertia: [['off', 'Off'], ['green', 'Green'], ['notRed', 'Not red']],
  target: [[-1, '−1σ'], [0, 'Middle (0)'], [1, '+1σ'], [2, '+2σ']], stop: [['none', 'None'], ['lower', 'Close below the next line down'], ['pct', '% under the entry']] };

function sdField(k, lab, st) {
  const c = S.sd.cfg;
  if (SD_OPT[k]) return `<label class="f">${lab}<select data-sd="${k}">${SD_OPT[k].map(([v, l]) => `<option value="${v}" ${String(c[k]) === String(v) ? 'selected' : ''}>${l}</option>`).join('')}</select></label>`;
  return `<label class="f">${lab}<input data-sd="${k}" ${st == null ? 'type="date"' : st === 'text' ? 'type="text" style="width:220px"' : `type="number" step="${st}" style="width:100px"`} value="${esc(String(c[k] ?? ''))}"></label>`;
}

function sdHtml() {
  const D = S.sd, v = D.v || {}, r = v.res, j = v.job || {}, run = j.status === 'running';
  const pc = x => x == null ? '—' : (x * 100).toFixed(1) + '%', dd = x => x == null ? '—' : x;
  let h = `<section class="panel"><div class="hd"><h2>Std-dev channel</h2><span class="dim" style="font-size:13px">touches of the lower lines on large, liquid stocks</span><div class="grow"></div>
      <button class="btn" data-sdb="reset">Defaults</button><button class="btn primary" data-sdb="run" style="margin-left:6px" ${run ? 'disabled' : ''}>${run ? 'Running…' : 'Run'}</button></div>
    ${run ? `<div class="bd dim">${esc(j.msg || 'Running…')}</div>` : j.status === 'error' ? `<div class="bd loss">${esc(j.msg || '')}</div>` : ''}
    <div class="bd"><div class="dim" style="font-size:12px;margin-bottom:4px">Universe</div><div style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
      ${sdField('minCap', 'Market cap over ($B)', 1)}${sdField('minVol', 'Avg volume over (M shares)', 0.5)}${sdField('extra', 'Extra symbols', 'text')}</div></div>
    <div class="bd"><div class="dim" style="font-size:12px;margin-bottom:4px">Study</div><div style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
      ${sdField('length', SD_LBL.length, 50)}${sdField('horizon', 'Look ahead (days)', 10)}${sdField('from', 'From', null)}${sdField('split', 'Train / test split', null)}</div></div>
    <div class="bd"><div class="dim" style="font-size:12px;margin-bottom:4px">Strategy</div><div style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
      ${['line', 'entry', 'win', 'fvg', 'fvgK', 'inertia', 'target', 'stop', 'stopPct', 'maxHold'].map(k => sdField(k, SD_LBL[k], 1)).join('')}${sdField('cost', 'Cost per side (%)', 0.01)}</div>
      <div class="note">The channel is fitted each day on the bars up to that day (no look-ahead), like the TradingView indicator on that day's last bar. Today's universe is used for the past (survivorship bias: the stocks that made it to $50B are in it).</div></div></section>`;
  if (!r) return h + sdOptHtml() + `<div class="panel"><div class="empty">Press Run (the first run loads the prices: a few minutes).</div></div>`;
  h += `<section class="panel"><div class="hd"><h2>Universe</h2><span class="dim" style="font-size:13px">${r.universe.n} stocks · ${esc(r.universe.at.slice(0, 10))}</span><div class="grow"></div><button class="btn" data-sdb="uni">${D.showU ? 'Hide' : 'Show'}</button></div>
    ${D.showU ? `<div class="bd" style="overflow:auto;max-height:360px"><table class="tbl"><thead><tr><th>Symbol</th><th>Name</th><th>Sector</th><th class="r">Cap ($B)</th><th class="r">Avg vol (M)</th></tr></thead><tbody>
      ${r.universe.rows.map(x => `<tr><td>${esc(x.sym)}</td><td>${esc(x.name)}</td><td>${esc(x.sector)}</td><td class="r">${x.cap}</td><td class="r">${x.avgVol}</td></tr>`).join('')}</tbody></table></div>` : ''}
    ${r.missing && r.missing.length ? `<div class="bd note">No prices: ${esc(r.missing.join(', '))}</div>` : ''}</section>`;
  // the simple answer: touched a line → did it reach the one above, how often, how fast
  const one = (m, up, g, lab) => { const x = (r.study[m] || {})[g] || {}; return x.n ? `<tr><td>${lab}</td><td class="r">${x.n}</td><td class="r"><b>${pc(x['hit' + up])}</b></td><td class="r">${dd(x['days' + up])}</td>
    <td class="r">${pc(x.hit0)}</td><td class="r loss">${pc(x.lowerFirst)}</td></tr>` : `<tr><td>${lab}</td><td class="r">0</td><td colspan="4"></td></tr>`; };
  h += `<section class="panel"><div class="hd"><h2>The answer</h2><span class="dim" style="font-size:13px">${r.universe.n} stocks · ${r.cfg.length}-bar channel · within ${r.cfg.horizon} trading days of the touch</span></div><div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th>Touched</th><th class="r">Times</th><th class="r">Reached the line above</th><th class="r">Median days</th><th class="r">Reached the middle</th><th class="r">Went one line lower first</th></tr></thead><tbody>
    ${one('-2', -1, 'all', '−2σ → −1σ')}${one('-2', -1, 'fvg', '&nbsp;&nbsp;with a bullish FVG')}${one('-2', -1, 'green', '&nbsp;&nbsp;with inertia green')}
    ${one('-3', -2, 'all', '−3σ → −2σ')}${one('-3', -2, 'fvg', '&nbsp;&nbsp;with a bullish FVG')}${one('-3', -2, 'green', '&nbsp;&nbsp;with inertia green')}</tbody></table>
    <div class="note">A touch = the first day the low reaches the line. "Reached" = a later high at or above that line (the lines move a little each day). Details, the strategy and the optimizer are below.</div></div></section>`;
  const G = [['all', 'All touches'], ['fvg', 'Bullish FVG active at the touch'], ['green', 'Inertia green at the touch'], ['both', 'Both'], ['fvgAfter', `New bullish FVG within ${r.cfg.win} days`]];
  for (const m of ['-2', '-3']) {
    const t = r.study[m];
    h += `<section class="panel"><div class="hd"><h2>Touches of the ${m === '-2' ? '−2σ' : '−3σ'} line</h2><span class="dim" style="font-size:13px">${r.cfg.length}-bar channel · within ${r.cfg.horizon} days · median days in ( )</span></div><div class="bd" style="overflow:auto"><table class="tbl"><thead><tr>
      <th></th><th class="r">Touches</th><th class="r">Close back above ≤5d</th><th class="r">≤10d</th><th class="r">≤20d</th>${m === '-3' ? '<th class="r">Reach −2σ</th>' : ''}<th class="r">Reach −1σ</th><th class="r">Reach middle</th><th class="r">Reach +1σ</th>
      <th class="r">Hit ${m === '-2' ? '−3σ' : '−4σ'}</th><th class="r">… before −1σ</th><th class="r">Median max drop</th><th class="r">Median 20d</th><th class="r">60d</th><th class="r">120d</th><th class="r">Up after 60d</th></tr></thead><tbody>
      ${G.map(([g, lab]) => { const x = t[g] || {}; return x.n ? `<tr><td>${lab}</td><td class="r">${x.n}</td><td class="r">${pc(x.reclaim5)}</td><td class="r">${pc(x.reclaim10)}</td><td class="r">${pc(x.reclaim20)}</td>
        ${m === '-3' ? `<td class="r">${pc(x['hit-2'])} (${dd(x['days-2'])})</td>` : ''}<td class="r">${pc(x['hit-1'])} (${dd(x['days-1'])})</td><td class="r">${pc(x.hit0)} (${dd(x.days0)})</td><td class="r">${pc(x.hit1)} (${dd(x.days1)})</td>
        <td class="r loss">${pc(x.lower)}</td><td class="r">${pc(x.lowerFirst)}</td><td class="r loss">${pc(x.dd)}</td><td class="r ${cls(x.fwd20)}">${pc(x.fwd20)}</td><td class="r ${cls(x.fwd60)}">${pc(x.fwd60)}</td><td class="r ${cls(x.fwd120)}">${pc(x.fwd120)}</td><td class="r">${pc(x.up60)}</td></tr>`
        : `<tr><td>${lab}</td><td class="r">0</td><td colspan="14"></td></tr>`; }).join('')}</tbody></table></div></section>`;
  }
  const s = r.stats;
  const row = (lab, x) => `<tr><td>${lab}</td><td class="r">${x.n || 0}</td><td class="r">${pc(x.win)}</td><td class="r ${cls(x.avg)}">${pc(x.avg)}</td><td class="r ${cls(x.med)}">${pc(x.med)}</td><td class="r">${x.pf ?? '—'}</td>
    <td class="r">${x.days ?? '—'}</td><td class="r">${x.perDay == null ? '—' : (x.perDay * 100).toFixed(3) + '%'}</td><td class="r">${x.t ?? '—'}</td><td class="r">${pc(x.target)}</td><td class="r">${pc(x.stop)}</td><td class="r loss">${pc(x.worst)}</td></tr>`;
  h += `<section class="panel"><div class="hd"><h2>Strategy</h2><span class="dim" style="font-size:13px">one position per stock · returns per trade after costs</span></div><div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th></th><th class="r">Trades</th><th class="r">Win</th><th class="r">Avg</th><th class="r">Median</th><th class="r">PF</th><th class="r">Avg days</th><th class="r">Per day held</th><th class="r">t-stat</th><th class="r">At target</th><th class="r">Stopped</th><th class="r">Worst</th></tr></thead><tbody>
    ${row('All', s.all)}${row(`Train (before ${esc(r.cfg.split)})`, s.train)}${row('Test', s.test)}</tbody></table>
    <table class="tbl" style="margin-top:10px"><thead><tr><th>Year</th><th class="r">Trades</th><th class="r">Win</th><th class="r">Avg</th><th class="r">PF</th></tr></thead><tbody>
    ${r.years.map(y => `<tr><td>${y.year}</td><td class="r">${y.n}</td><td class="r">${pc(y.win)}</td><td class="r ${cls(y.avg)}">${pc(y.avg)}</td><td class="r">${y.pf ?? '—'}</td></tr>`).join('')}</tbody></table></div></section>`;
  h += `<section class="panel"><div class="hd"><h2>Now</h2><span class="dim" style="font-size:13px">closest to the bottom of the channel (z = σ from the middle)${r.open.length ? ` · ${r.open.length} open trade(s)` : ''}</span></div><div class="bd" style="overflow:auto;max-height:420px"><table class="tbl"><thead><tr><th>Symbol</th><th class="r">Close</th><th class="r">z</th><th class="r">Low z</th><th class="r">−3σ</th><th class="r">−2σ</th><th class="r">−1σ</th><th class="r">Middle</th><th class="r">+1σ</th><th>Bull FVG</th><th>Inertia</th><th>Last touch</th></tr></thead><tbody>
    ${r.today.map(x => `<tr><td><b>${esc(x.sym)}</b>${x.recent ? ' <span class="pill ok">touch</span>' : ''}${r.open.some(o => o.sym === x.sym) ? ' <span class="pill warn">open</span>' : ''}</td><td class="r">${x.c.toFixed(2)}</td><td class="r ${cls(x.z)}">${x.z}</td><td class="r">${x.lowZ}</td>
      ${[-3, -2, -1, 0, 1].map(k => `<td class="r">${x.lines[k]}</td>`).join('')}<td>${x.bullFvg ? '✓' : ''}</td><td>${x.green ? '<span class="gain">green</span>' : x.red ? '<span class="loss">red</span>' : 'yellow'}</td><td>${esc(x.lastTouch || '')}</td></tr>`).join('')}</tbody></table></div></section>`;
  h += sdOptHtml();
  h += `<section class="panel"><div class="hd"><h2>Trades</h2><span class="dim" style="font-size:13px">last ${r.trades.length}</span><div class="grow"></div><button class="btn" data-sdb="csv">Export (CSV)</button></div><div class="bd" style="overflow:auto;max-height:480px"><table class="tbl"><thead><tr><th>Symbol</th><th>Touch</th><th>Entry</th><th>Exit</th><th class="r">In</th><th class="r">Out</th><th class="r">Return</th><th class="r">Days</th><th>Why</th></tr></thead><tbody>
    ${r.trades.slice().reverse().map(t => `<tr><td>${esc(t.sym)}</td><td>${esc(t.touch)}</td><td>${esc(t.entry)}</td><td>${esc(t.exit)}</td><td class="r">${t.px}</td><td class="r">${t.xp}</td><td class="r ${cls(t.ret)}">${pc(t.ret)}</td><td class="r">${t.days}</td><td>${esc(t.why)}</td></tr>`).join('')}</tbody></table></div></section>`;
  return h;
}

function sdOptHtml() {
  const D = S.sd, v = D.v || {}, o = v.opt || {}, oj = o.job || {}, run = oj.status === 'running';
  const pc = x => x == null ? '—' : (x * 100).toFixed(1) + '%';
  const st = x => x && x.n ? `${x.n} · ${pc(x.win)} · ${pc(x.avg)} · PF ${x.pf ?? '—'} · t ${x.t ?? '—'}` : '—';
  const fmt = (k, val) => { const op = SD_OPT[k]; const f = op && op.find(([a]) => String(a) === String(val)); return f ? f[1] : val; };
  return `<section class="panel"><div class="hd"><h2>Optimizer</h2><span class="dim" style="font-size:13px">${o.tried || 0} tried · ranked on the train period, the test period beside it</span><div class="grow"></div>
      <label class="f" style="margin-right:8px">Rank by <select id="sd-by">${[['t', 't-stat (avg × √trades / spread)'], ['pf', 'Profit factor'], ['win', 'Win rate'], ['perDay', 'Return per day held']].map(([a, l]) => `<option value="${a}" ${D.by === a ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      <label class="f" style="margin-right:8px">Min trades <input id="sd-minn" type="number" value="${D.minN}" style="width:70px"></label>
      ${run ? '<button class="btn" data-sdb="ostop">Stop</button>' : '<button class="btn primary" data-sdb="ostart">Start</button><button class="btn" data-sdb="orestart" style="margin-left:6px">Restart</button>'}</div>
    <div class="bd" style="font-size:12.5px"><b>Search:</b> ${Object.keys(v.space || {}).map(k => `<label style="margin-right:10px;white-space:nowrap"><input type="checkbox" data-sdk="${k}" ${(D.keys || []).includes(k) ? 'checked' : ''}> ${SD_LBL[k] || k}</label>`).join('')}
      <span class="dim">(the others stay as set above)</span></div>
    ${run ? `<div class="bd dim">${esc(oj.msg || 'Running…')}</div>` : ''}
    ${(o.board || []).length ? `<div class="bd" style="overflow:auto;max-height:460px"><table class="tbl"><thead><tr><th></th><th class="r">Score</th><th>Settings</th><th>Train: trades · win · avg · PF · t</th><th>Test</th></tr></thead><tbody>
      ${o.board.map((b, i) => `<tr><td><button class="btn" data-sdb="use" data-i="${i}">Use</button></td><td class="r">${b.score}</td><td style="font-size:12px">${Object.entries(b.p).map(([k, val]) => `${SD_LBL[k] || k}: <b>${esc(String(fmt(k, val)))}</b>`).join(' · ')}</td>
        <td style="font-size:12px">${st(b.train)}</td><td style="font-size:12px" class="${cls(b.test && b.test.avg)}">${st(b.test)}</td></tr>`).join('')}</tbody></table></div>` : ''}</section>`;
}

document.addEventListener('change', e => {
  const t = e.target, D = S.sd;
  if (t.dataset && t.dataset.sd && D.cfg) { const k = t.dataset.sd, num = t.type === 'number' || ['line', 'target'].includes(k); D.cfg[k] = num ? +t.value : t.value; }
  if (t.dataset && t.dataset.sdk) { const ks = new Set(D.keys || []); t.checked ? ks.add(t.dataset.sdk) : ks.delete(t.dataset.sdk); D.keys = [...ks]; }
  if (t.id === 'sd-by') D.by = t.value;
  if (t.id === 'sd-minn') D.minN = +t.value || 30;
});
document.addEventListener('click', async e => {
  const b = e.target.closest && e.target.closest('[data-sdb]'); if (!b) return;
  const D = S.sd, a = b.dataset.sdb;
  try {
    if (a === 'reset') { D.cfg = { ...D.v.default }; $('#sw-body').innerHTML = sdHtml(); }
    if (a === 'run') { await api('/sdc', { method: 'POST', body: { cfg: D.cfg } }); sdLoad(); }
    if (a === 'uni') { D.showU = !D.showU; $('#sw-body').innerHTML = sdHtml(); }
    if (a === 'ostart' || a === 'orestart') { await api('/sdc/opt', { method: 'POST', body: { cfg: D.cfg, keys: D.keys, by: D.by, minN: D.minN, restart: a === 'orestart' } }); sdLoad(); }
    if (a === 'ostop') { await api('/sdc/opt/stop', { method: 'POST' }); sdLoad(); }
    if (a === 'use') { const x = D.v.opt.board[+b.dataset.i]; D.cfg = { ...D.cfg, ...x.p }; await api('/sdc', { method: 'POST', body: { cfg: D.cfg } }); toast('Settings applied: running.'); sdLoad(); }
    if (a === 'csv') {
      const r = D.v && D.v.res; if (!r) return;
      const rows = ['symbol,touch,entry,exit,in,out,return,days,why', ...r.trades.map(t => [t.sym, t.touch, t.entry, t.exit, t.px, t.xp, t.ret, t.days, t.why].join(','))];
      const u = URL.createObjectURL(new Blob([rows.join('\n')], { type: 'text/csv' }));
      const l = document.createElement('a'); l.href = u; l.download = 'stddev_channel_trades.csv'; l.click(); URL.revokeObjectURL(u);
    }
  } catch (err) { toast(err.message); }
});
