// Swing -> Duomo: the Duomo Method v1 on the forex majors (H1 working timeframe, H4 above). Spec: project doc duomo/spec.md.
S.dm = S.dm || { mode: 'context', lv: { pair: 'AUDUSD', tf: 'H1', date: '2020-11-30' } };

async function dmLoad() {
  const el = $('#sw-body'); if (!el) return;
  let v;
  try { v = await api('/duomo'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  S.dm.v = v; if (!S.dm.cfg) S.dm.cfg = { ...v.cfg };
  if (S.sw.kind !== 'duomo' || !$('#sw-body')) return;
  $('#sw-body').innerHTML = dmHtml();
  clearTimeout(dmLoad.h); if (v.job && v.job.status === 'running') dmLoad.h = setTimeout(() => dmLoad().catch(() => {}), 4000);
}

const DM_F = [['pairs', 'Pairs', 'text', 330], ['tfs', 'Timeframe ladder', 'text', 140], ['start', 'From', 'date'], ['split', 'Test period from', 'date'], ['families', 'Level families', 'text', 200],
  ['zz', 'Swing size (ATR)', 0.1], ['tol', 'Touch tolerance (ATR)', 0.05], ['buf', 'Stop buffer (ATR)', 0.05], ['minRR', 'Min reward / risk', 0.1], ['acct', 'Account ($, for lots)', 1000], ['riskPct', 'Risk a full trade (%)', 0.1],
  ['herd', 'Herd candle (ATR)', 0.5], ['slip', 'Slippage (pips)', 0.1], ['maxHold', 'Max hold (hours)', 10],
  ['sdMove', 'S/D burst (ATR)', 0.1], ['sdMax', 'S/D max height (ATR)', 0.1], ['rzMax', 'Reversal zone max width (ATR)', 0.1], ['rzErr', 'RZ erratic ratio', 0.05]];

function dmHtml() {
  const D = S.dm, c = D.cfg, v = D.v || {}, j = v.job || {}, run = j.status === 'running', r = v.res;
  const f = ([k, lab, st, w]) => `<label class="f">${lab}<input data-dm="${k}" type="${st === 'text' ? 'text' : st === 'date' ? 'date' : 'number'}" ${typeof st === 'number' ? `step="${st}"` : ''} value="${esc(String(c[k] ?? ''))}" style="width:${w || (st === 'text' ? 150 : st === 'date' ? 140 : 90)}px"></label>`;
  const sel = (k, lab, opts) => `<label class="f">${lab}<select data-dm="${k}">${opts.map(([a, b]) => `<option value="${a}"${String(c[k]) === String(a) ? ' selected' : ''}>${b}</option>`).join('')}</select></label>`;
  let h = `<section class="panel"><div class="hd"><h2>Duomo Method · v1</h2><span class="dim" style="font-size:13px">forex majors · timeframe ladder (higher timeframes dominant) · double confirmations at significant levels</span><div class="grow"></div>
      <button class="btn" data-dmb="reset">Defaults</button><button class="btn primary" data-dmb="run" style="margin-left:6px" ${run ? 'disabled' : ''}>${run ? 'Running…' : 'Run'}</button></div>
    ${run ? `<div class="bd dim">${esc(j.msg || 'Running…')}</div>` : j.status === 'error' ? `<div class="bd loss">${esc(j.msg || '')}</div>` : ''}
    <div class="bd" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">${DM_F.map(f).join('')}
      ${sel('work', 'Working timeframe (entries)', [['H1', 'H1'], ['M15', 'M15 (downloads minute data)'], ['H4', 'H4']])}${sel('structTf', 'Structure from', [['H4', 'H4'], ['D1', 'D1'], ['H1', 'H1'], ['W1', 'W1']])}
      ${sel('macro', 'Structure filter', [['probe', 'Against / weak: probe trade'], ['with', 'Trade with it only'], ['any', 'Ignore']])}${sel('stopMode', 'Stop', [['setup', 'Setup break'], ['structure', 'Structure (last swing)'], ['level', 'Setup + nearby level inside'], ['soft', 'Soft (close through the level) + hard past the swing']])}${sel('veto', 'Higher timeframe the other way', [['true', 'Veto (dominant)'], ['false', 'Ignore']])}${sel('tgtHigher', 'Targets', [['true', 'Own + higher timeframe levels'], ['false', 'Own levels only']])}${sel('single', 'Confirmations', [['false', 'Double only'], ['true', 'Single allowed']])}
      ${sel('noRzSwing', 'RZ + swing', [['true', 'Not independent'], ['false', 'Independent']])}</div>
    <div class="bd note">Levels: swings (zig zag at the swing size × ATR, body edge or wick), Darvas boxes (bodies), supply / demand zones, reversal zones, the 13 EMA. Each timeframe of the ladder gets its own levels from its own candles, and its closes are judged on its own closes. A setup is two Type 1 / 2 / 3 closes the same way at independent levels: one on the working timeframe, the other on the working or a higher timeframe whose close is still pending (not broken, not completed, until its next candle ends). A pending higher-timeframe close the other way vetoes the trade. Entry next open · stop past the setup wick · target the next level on the clear side. Two exits compared: <b>fixed</b> (stop / target) and <b>context</b> (break → next level, rejection → out, lower low / higher high → out, weakness → half out, opposite confirmation → out). Costs: typical spread + slippage. Data: Dukascopy bid, hourly from 2016 (and minute files for M15). See every timeframe on the chart with Workspace → Duomo → Multi-timeframe. Not yet in: Fibonacci, trend lines, ABCD.</div></section>`;
  h += dmLevelsPanel();
  if (!r) return h + `<div class="panel"><div class="empty">Press Run.</div></div>`;
  const M = r.modes[D.mode] || {}, s = M.sum || {};
  const pc = x => x == null ? '—' : (x * 100).toFixed(0) + '%', R = x => x == null ? '—' : (x > 0 ? '+' : '') + (+x).toFixed(2);
  const row = (lab, x) => `<tr><td>${esc(String(lab))}</td><td class="r">${x.n}</td><td class="r">${pc(x.win)}</td><td class="r ${cls(x.avgR)}"><b>${R(x.avgR)}</b></td><td class="r ${cls(x.sumR)}">${x.sumR ?? '—'}</td><td class="r">${x.pf ?? '—'}</td><td class="r loss">${x.ddR ?? '—'}</td><td class="r ${x.ddPct > 10 ? 'loss' : ''}" title="At 1 % risk a full trade; the method's line: 10 % (15 % at tricky times)">${x.ddPct ?? '—'}${x.ddPct != null ? ' %' : ''}</td><td class="r" title="Longest losing streak · odds of one that long over these trades">${x.streak ?? '—'}${x.streakP != null ? ` · ${(x.streakP * 100).toFixed(0)} %` : ''}</td><td class="r">${x.t ?? '—'}</td></tr>`;
  const th = first => `<thead><tr><th>${first}</th><th class="r">Trades</th><th class="r">Win</th><th class="r">Avg R</th><th class="r">Total R</th><th class="r">PF</th><th class="r">Max DD (R)</th><th class="r">Max DD %</th><th class="r">Losing streak</th><th class="r">t</th></tr></thead>`;
  const tbl = (title, rows) => `<div style="flex:1 1 600px;min-width:0;overflow:auto"><table class="tbl" style="min-width:600px">${th(title)}<tbody>${(rows || []).map(x => row(x.key, x)).join('')}</tbody></table></div>`;
  const modes = Object.keys(r.modes).map(k => `<button class="btn${D.mode === k ? ' primary' : ''}" data-dmm="${k}">${k === 'fixed' ? 'Fixed exits' : 'Context exits'}</button>`).join(' ');
  h += `<section class="panel"><div class="hd"><h2>Results</h2><span class="dim" style="font-size:13px">${esc(r.P.pairs)} · ${esc(r.at.replace('T', ' ').slice(0, 16))} · R after costs</span><div class="grow"></div>${modes}</div><div class="bd" style="overflow:auto">
    ${Object.keys(r.errors || {}).length ? `<div class="note loss">No data: ${esc(Object.keys(r.errors).join(', '))}</div>` : ''}
    <table class="tbl">${th('')}<tbody>${row('All', s.all || {})}${row('Train (before ' + r.P.split + ')', s.train || {})}${row('Test (from ' + r.P.split + ')', s.test || {})}</tbody></table>
    <div style="margin-top:10px">${dmCurve(M.list || [])}</div>
    <div style="display:flex;gap:16px;flex-wrap:wrap;margin-top:12px">${tbl('Pair', s.pair)}${tbl('Year', s.year)}${tbl('Level families', s.fams)}${tbl('Close types', s.types)}${tbl('Side', s.side)}${tbl('Exit', s.why)}${tbl('Setup legs (timeframes)', s.legs)}${tbl('Harmonisation', s.harm)}${tbl('Target level', s.tgtTf)}${tbl('Zone touch', s.edge)}${s.probe ? tbl('Probe trades', s.probe) : ''}</div></div></section>`;
  const L = (M.list || []).slice(-200).reverse();
  h += `<section class="panel"><div class="hd"><h2>Trades</h2><span class="dim" style="font-size:13px">last ${L.length} of ${(M.list || []).length} · UTC</span><div class="grow"></div><button class="btn" data-dmb="csv">CSV</button></div><div class="bd" style="overflow:auto;max-height:520px">
    <table class="tbl"><thead><tr><th>Entry</th><th>Pair</th><th>Side</th><th class="r">Price</th><th class="r">Stop</th><th class="r">Target</th><th>Levels</th><th>Types</th><th>Exit</th><th class="r">R</th></tr></thead><tbody>
    ${L.map(t => `<tr><td>${esc(t.entry)}</td><td>${t.pair}</td><td>${t.side}</td><td class="r">${t.px}</td><td class="r">${t.stop}</td><td class="r">${t.tgt}</td><td class="dim" style="font-size:12px">${esc(t.levels.join(' · '))}</td><td>${esc(t.types)}</td><td>${esc(t.why)} <span class="dim">${esc(t.exit)}</span></td><td class="r ${cls(t.R)}">${R(t.R)}</td></tr>`).join('')}</tbody></table></div></section>`;
  return h;
}

function dmCurve(ts) {
  if (ts.length < 2) return '';
  const W = 900, H = 160;
  let e = 0; const pts = ts.map(t => (e += t.R));
  const lo = Math.min(0, ...pts), hi = Math.max(0, ...pts), sy = y => H - 6 - (y - lo) / ((hi - lo) || 1) * (H - 12);
  const d = pts.map((y, i) => `${i ? 'L' : 'M'}${(i / (pts.length - 1) * W).toFixed(1)},${sy(y).toFixed(1)}`).join('');
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px"><line x1="0" x2="${W}" y1="${sy(0)}" y2="${sy(0)}" stroke="currentColor" opacity=".2"/><path d="${d}" fill="none" stroke="var(--accent,#4c8bf5)" stroke-width="1.5"/></svg><div class="dim" style="font-size:12px">Cumulative R, trade by trade (${ts[0].entry.slice(0, 10)} → ${ts[ts.length - 1].entry.slice(0, 10)})</div>`;
}

function dmLevelsPanel() {
  const D = S.dm, q = D.lv, x = D.lvRes, ck = D.check;
  let h = `<section class="panel"><div class="hd"><h2>Levels at a date</h2><span class="dim" style="font-size:13px">what the engine maps, to compare with the course charts</span><div class="grow"></div><button class="btn" data-dmb="check">Check the spec's test cases</button></div>
    <div class="bd" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
      <label class="f">Pair<input data-dmlv="pair" value="${esc(q.pair)}" style="width:90px"></label>
      <label class="f">Timeframe<select data-dmlv="tf">${['W1', 'D1', 'H4', 'H1', 'M15'].map(t => `<option${q.tf === t ? ' selected' : ''}>${t}</option>`).join('')}</select></label>
      <label class="f">End of day (UTC)<input type="date" data-dmlv="date" value="${esc(q.date)}"></label>
      <button class="btn primary" data-dmb="levels">Show</button></div>`;
  if (x && x.error) h += `<div class="bd loss">${esc(x.error)}</div>`;
  else if (x) {
    h += `<div class="bd"><div class="dim" style="font-size:13px">${esc(x.pair)} ${esc(x.tf)} · close ${x.close} · ATR ${x.atr} pips · ${x.levels.length} levels</div>${dmChart(x)}
      <div style="overflow:auto;max-height:300px"><table class="tbl"><thead><tr><th>Level</th><th>Family</th><th class="r">Low</th><th class="r">High</th><th class="r">Pips from close</th><th class="r">Strength</th></tr></thead><tbody>
      ${x.levels.map(l => `<tr><td>${esc(l.name)}</td><td>${esc(l.fam)}</td><td class="r">${l.lo}</td><td class="r">${l.hi}</td><td class="r">${l.dist}</td><td class="r">${l.strength}</td></tr>`).join('')}</tbody></table></div></div>`;
  }
  if (ck) {
    h += `<div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th>Case</th><th>Pair · TF · date</th><th>Course level</th><th>Nearest engine level</th><th class="r">Off by (pips)</th><th class="r">ATR</th></tr></thead><tbody>
      ${ck.map(c => `<tr><td>${esc(c.id)}</td><td>${esc(c.pair)} · ${esc(c.tf)} · ${esc(c.date)}</td><td>${c.lo === c.hi ? c.lo : c.lo + ' – ' + c.hi} <span class="dim">${esc(c.note)}</span></td><td>${c.error ? `<span class="loss">${esc(c.error)}</span>` : c.nearest ? esc(c.nearest.name) : '—'}</td><td class="r ${c.pips != null && c.pips <= (c.atr || 0) * 0.25 ? 'win' : c.pips != null ? 'loss' : ''}">${c.pips ?? '—'}</td><td class="r">${c.atr ?? '—'}</td></tr>`).join('')}</tbody></table>
      <div class="note">Green = within a quarter ATR of the course's level.</div></div>`;
  }
  return h + `</section>`;
}

function dmChart(x) {
  const C = x.candles; if (!C || !C.length) return '';
  const W = 900, H = 320, n = C.length, cw = W / n;
  let lo = Math.min(...C.map(c => c[3])), hi = Math.max(...C.map(c => c[2]));
  const pad = (hi - lo) * 0.15; lo -= pad; hi += pad;
  const sy = y => H - (y - lo) / (hi - lo) * H;
  const col = { swing: '#4c8bf5', darvas: '#b07cf0', sd: '#e0a030', rz: '#e05a5a', ema: '#3aa76d', fib: '#e040fb' };
  let g = '';
  for (const l of x.levels) {
    if (l.hi < lo || l.lo > hi) continue;
    if (l.lo === l.hi) g += `<line x1="0" x2="${W}" y1="${sy(l.lo)}" y2="${sy(l.lo)}" stroke="${col[l.fam] || '#888'}" stroke-width="1" opacity=".8"${l.fam === 'ema' ? ' stroke-dasharray="4 3"' : ''}><title>${esc(l.name)}</title></line>`;
    else g += `<rect x="0" width="${W}" y="${sy(l.hi)}" height="${Math.max(1, sy(l.lo) - sy(l.hi))}" fill="${col[l.fam] || '#888'}" opacity=".18"><title>${esc(l.name)}</title></rect>`;
  }
  C.forEach((c, i) => {
    const X = i * cw + cw / 2, up = c[4] >= c[1], k = up ? '#3aa76d' : '#e05a5a';
    g += `<line x1="${X}" x2="${X}" y1="${sy(c[2])}" y2="${sy(c[3])}" stroke="${k}"/><rect x="${X - cw * 0.35}" width="${cw * 0.7}" y="${sy(Math.max(c[1], c[4]))}" height="${Math.max(1, Math.abs(sy(c[1]) - sy(c[4])))}" fill="${k}"/>`;
  });
  const legend = Object.entries(col).map(([k, v]) => `<span style="color:${v}">■</span> ${k}`).join(' &nbsp; ');
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px;background:rgba(127,127,127,.04)">${g}</svg><div class="dim" style="font-size:12px;margin-bottom:8px">${legend} · last ${n} candles</div>`;
}

document.addEventListener('input', ev => {
  const t = ev.target;
  if (t.dataset && t.dataset.dm != null) { const k = t.dataset.dm, d = S.dm.v && S.dm.v.defaults; S.dm.cfg[k] = d && typeof d[k] === 'number' ? +t.value : d && typeof d[k] === 'boolean' ? t.value === 'true' : t.value; }
  if (t.dataset && t.dataset.dmlv != null) S.dm.lv[t.dataset.dmlv] = t.value;
});

document.addEventListener('click', async ev => {
  const el = ev.target.closest('[data-dmb],[data-dmm]'); if (!el) return;
  const D = S.dm;
  try {
    if (el.dataset.dmm) { D.mode = el.dataset.dmm; $('#sw-body').innerHTML = dmHtml(); return; }
    const a = el.dataset.dmb;
    if (a === 'reset') { D.cfg = { ...D.v.defaults }; $('#sw-body').innerHTML = dmHtml(); return; }
    if (a === 'run') { el.disabled = true; await api('/duomo', { method: 'POST', body: { cfg: D.cfg } }); toast('Duomo backtest started.'); setTimeout(dmLoad, 1500); return; }
    if (a === 'levels') {
      el.disabled = true;
      try { D.lvRes = await api(`/duomo/levels?pair=${encodeURIComponent(D.lv.pair)}&tf=${D.lv.tf}&date=${D.lv.date}`); } catch (e) { D.lvRes = { error: e.message }; }
      $('#sw-body').innerHTML = dmHtml(); return;
    }
    if (a === 'check') { el.disabled = true; D.check = (await api('/duomo/check')).cases; $('#sw-body').innerHTML = dmHtml(); return; }
    if (a === 'csv') {
      const L = (D.v.res.modes[D.mode] || {}).list || [], k = ['entry', 'exit', 'pair', 'side', 'px', 'xp', 'stop', 'tgt', 'R', 'why', 'bars', 'fams', 'types', 'legs', 'harm', 'harmTfs', 'tgtTf', 'edge', 'st', 'work', 'probe', 'probeWhy', 'pips', 'lots'];
      const csv = [k.join(',') + ',levels', ...L.map(t => k.map(x => t[x]).join(',') + ',"' + t.levels.join(' | ') + '"')].join('\n');
      const b = document.createElement('a'); b.href = URL.createObjectURL(new Blob([csv], { type: 'text/csv' })); b.download = `duomo_${D.mode}_trades.csv`; b.click(); URL.revokeObjectURL(b.href);
    }
  } catch (e) { toast(e.message); el.disabled = false; }
});
