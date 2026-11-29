// Swing → Unusual options: Unusual Whales' unusual screener day by day, what "unusual" means for each stock (a z-score
// of ask-side premium against its own days), and what the stock did 1 / 5 / 10 / 20 sessions after.
S.uo = S.uo || { cfg: null, from: '2023-01-01' };

async function uoLoad() {
  const el = $('#sw-body'); if (!el) return;
  let r;
  try { r = await api('/uoa'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  S.uo.v = r;
  if (!S.uo.cfg) S.uo.cfg = { ...r.cfg };
  if (S.sw.kind !== 'uoa' || !$('#sw-body')) return;
  $('#sw-body').innerHTML = uoShell(r);
  clearTimeout(uoLoad.h);
  if (r.job && r.job.status === 'running' && !r.job.stale) uoLoad.h = setTimeout(() => S.sw.kind === 'uoa' && uoLoad(), 5000);
}

function uoShell(r) {
  const c = S.uo.cfg, d = r.data, j = r.job || {}, run = j.status === 'running' && !j.stale;
  const sel = (key, opts) => `<select data-uov="${key}">${opts.map(([v, t]) => `<option value="${v}"${String(c[key]) === String(v) ? ' selected' : ''}>${t}</option>`).join('')}</select>`;
  const num = (key, step, w = 90) => `<input type="number" step="${step}" data-uov="${key}" value="${c[key]}" style="width:${w}px">`;
  const jmsg = j.status === 'error' ? `<div class="bd loss">Last job failed: ${esc(j.msg || '')}</div>` : j.stale ? `<div class="bd loss">The last job stopped answering (${esc(j.msg || '')}): start it again.</div>` : j.msg ? `<div class="bd dim">${esc(j.msg)}</div>` : '';
  return `<section class="panel"><div class="hd"><h2>Unusual options — what the stock did after</h2><div class="grow"></div>${run ? `<span class="dim">${esc(j.msg || 'Running…')}</span>` : ''}</div>
    <div class="bd" style="display:flex;gap:12px;align-items:end;flex-wrap:wrap"><b>Data</b>
      <span class="dim">${d.days ? `Unusual Whales' unusual screener: ${d.days} days, ${esc(d.first)} → ${esc(d.last)} · ${d.rows.toLocaleString('en-US')} contracts` : 'none yet'}${d.denied ? ` · your plan's history stops after ${esc(d.denied)}` : ''}</span><div class="grow"></div>
      <label class="f">From<input type="date" data-uod="from" value="${esc(S.uo.from)}"></label>
      <button class="btn" data-uo="data" ${run ? 'disabled' : ''}>${d.days ? 'Update' : 'Download'}</button></div>${jmsg}
    <div class="bd" style="display:flex;gap:12px;flex-wrap:wrap;align-items:end;border-top:1px solid var(--line)">
      <label class="f">Study${sel('mode', [['flow', 'Stock flow (z-score vs its own days)'], ['jump', 'Jump bets (far out of the money, about to expire)']])}</label>
      <label class="f">Side${sel('side', [['call', 'Calls (bullish)'], ['put', 'Puts (bearish)']])}</label>
      ${c.mode === 'jump' ? `<label class="f">Distance ≥ (std devs)${num('jDist', 0.25)}</label><label class="f">Trading days to expiry ≤${num('jDays', 1)}</label>
      <label class="f">Price paid ≤ ($)${num('jPx', 0.05)}</label><label class="f">Contracts ≥${num('jVol', 500, 100)}</label><label class="f">Premium ≥ ($)${num('jPrem', 10000, 110)}</label>
      <label class="f">Volume / OI ≥${num('jVolOi', 0.5)}</label><label class="f">Bought at the ask ≥${num('jAsk', 0.05)}</label><label class="f">Volatility over (days)${num('jVolLen', 1)}</label>
      <label class="f">Skip if earnings within (days)${num('earnGap', 1)}</label><label class="f">From<input type="date" data-uov="from" value="${esc(c.from)}"></label>
      <button class="btn primary" data-uo="run" ${run ? 'disabled' : ''}>Run study</button></div>
    <p class="note" style="padding:0 16px 14px"><b>Jump bets</b>, per contract: far out of the money for the time left — distance = how far the strike is (%) ÷ (the stock's daily volatility over the last N sessions × √ trading days to expiry), in standard deviations — about to expire, cheap, and bought in size (contracts, premium, ask-side share, volume ÷ open interest: new positions), with no earnings inside the window (a known event isn't a tip). Outcome: the payoff at expiry (the stock's close on, or just before, the expiry date, FMP) as a multiple of the average price paid, and the share that finished in the money. Compared with <b>the same kind of contract</b> (as far, as short, as cheap) <b>without</b> the size or the buying: that's the base rate. "Without the top 3" shows how much hangs on a few trades. The first 60% of the days are the train period.</p></section>
    <div style="margin-top:12px">${r.res ? (r.res.mode === 'jump' ? uoJumpHtml(r.res) : uoResHtml(r.res)) : ''}</div>` : `
      <label class="f">z-score ≥${num('minZ', 0.25)}</label>
      <label class="f">vs its last (days)${num('look', 5)}</label>
      <label class="f">Ask-side premium ≥ ($)${num('minPrem', 25000, 110)}</label>
      <label class="f">Volume / OI ≥${num('minVolOi', 0.25)}</label>
      <label class="f">Ask-side share ≥${num('minAsk', 0.05)}</label>
      <label class="f">Multi-leg share ≤${num('maxMulti', 0.05)}</label>
      <label class="f">Price ≥ ($)${num('minPx', 1)}</label>
      <label class="f">Days to expiry ≤${num('maxDte', 1)}</label>
      <label class="f">Skip if earnings within (days)${num('earnGap', 1)}</label>
      <label class="f">From<input type="date" data-uov="from" value="${esc(c.from)}"></label>
      <button class="btn primary" data-uo="run" ${run ? 'disabled' : ''}>Run study</button></div>
    <p class="note" style="padding:0 16px 14px">Data: Unusual Whales' unusual screener for each trading day (their preset: volume > open interest, out of the money, 60 days or less, ask-side ≥ 50%, premium ≥ $10k, volume ≥ 200), the 200 largest by premium. <b>Unusual for that stock</b>: the day's ask-side premium (premium × ask-side volume ÷ volume, summed over its contracts) against its own last N trading days — z = (log(1 + today) − mean) ÷ std, days it wasn't in the screen counting as 0. A <b>signal</b> also needs the other thresholds, more ask-side premium on its side than on the other (calls − puts), and no earnings within the set days (call buying before earnings is routine). Outcome: the stock's close-to-close return 1 / 5 / 10 / 20 sessions after the signal day's close (FMP), and the same minus SPY (excess); for puts, the sign is flipped so positive = right. Compared with every other stock-day of the screen (the preset alone) and SPY. The first 60% of the days are the train period: choose the thresholds there, judge them on the test days.</p></section>
    <div style="margin-top:12px">${r.res ? (r.res.mode === 'jump' ? uoJumpHtml(r.res) : uoResHtml(r.res)) : ''}</div>`}`;
}

function uoJumpHtml(r) {
  const pc = (x, k = 0) => x == null ? '—' : (x * 100).toFixed(k) + '%';
  const m = x => x == null ? '—' : (x < 0 ? '−$' : '$') + Math.abs(Math.round(x)).toLocaleString('en-US');
  const k = x => x == null ? '—' : Math.abs(x) >= 1e6 ? '$' + (x / 1e6).toFixed(1) + 'M' : '$' + Math.round(x / 1e3) + 'k';
  const st = (lab, s) => !s || !s.n ? `<tr><td>${lab}</td><td class="r">0</td><td colspan="8" class="dim">none expired yet</td></tr>` :
    `<tr><td>${lab}</td><td class="r">${s.n.toLocaleString('en-US')}</td><td class="r">${pc(s.itm)}</td><td class="r">${pc(s.x10)}</td><td class="r">${s.avgMult}×</td><td class="r">${s.medMult}×</td><td class="r">${s.maxMult}×</td>
     <td class="r ${cls(s.pl)}">${m(s.pl)}</td><td class="r ${cls(s.plNoTop)}">${m(s.plNoTop)}</td><td class="r">${pc(s.best, 1)}</td></tr>`;
  const head = '<thead><tr><th></th><th class="r">Contracts</th><th class="r">Ended in the money</th><th class="r">≥ 10×</th><th class="r">Avg multiple</th><th class="r">Median</th><th class="r">Best</th><th class="r">P/L, $1,000 each</th><th class="r">Without the top 3</th><th class="r">Avg best close move</th></tr></thead>';
  const line = x => `<tr><td><b>${esc(x.sym)}</b></td><td class="mono">${esc(x.day)}</td><td>${esc(x.exp)} ${x.K}${r.cfg.side === 'put' ? 'P' : 'C'}</td><td class="r">${x.td}</td><td class="r">$${x.S.toFixed(2)}</td><td class="r">${pc(x.otm, 1)}</td><td class="r"><b>${x.dist ?? '—'}</b></td>
    <td class="r">$${x.px != null ? x.px.toFixed(2) : '—'}</td><td class="r">${x.vol.toLocaleString('en-US')}</td><td class="r">${x.oi ? x.oi.toLocaleString('en-US') : '0'}</td><td class="r">${pc(x.ask)}</td><td class="r">${k(x.prem)}</td>
    <td class="r">${x.Sx != null ? '$' + x.Sx.toFixed(2) : '<span class="dim">open</span>'}</td><td class="r ${x.mult > 1 ? 'gain' : x.mult != null ? 'loss' : ''}">${x.mult != null ? x.mult + '×' : '—'}</td><td class="r">${pc(x.best, 1)}</td></tr>`;
  const lhead = '<thead><tr><th>Stock</th><th>Day</th><th>Contract</th><th class="r">Days left</th><th class="r">Price</th><th class="r">OTM</th><th class="r">Std devs</th><th class="r">Paid</th><th class="r">Contracts</th><th class="r">OI</th><th class="r">Ask</th><th class="r">Premium</th><th class="r">Close at expiry</th><th class="r">Multiple</th><th class="r">Best close move</th></tr></thead>';
  return `<section class="panel"><div class="hd"><h2>Jump bets · ${r.cfg.side === 'put' ? 'puts' : 'calls'}</h2><span class="dim" style="font-size:13px">${r.days} days of data · ${esc(r.from)} → ${esc(r.to)} · test from ${esc(r.split)} · ${r.nSignals.toLocaleString('en-US')} flagged of ${r.contracts.toLocaleString('en-US')} contracts · ${r.nLadders} stock-days · ${esc((r.at || '').slice(0, 16).replace('T', ' '))}</span><div class="grow"></div><button class="btn sm" data-uo="jcsv">Export (CSV)</button></div>
      <div class="tbl-wrap"><table class="tbl">${head}<tbody>${st('<b>Flagged</b> — all', r.signals.all)}${st('Flagged — train', r.signals.train)}${st('Flagged — test', r.signals.test)}
        ${st('Same kind, without the size / buying — all', r.same.all)}${st('Same kind — train', r.same.train)}${st('Same kind — test', r.same.test)}
        ${Object.entries(r.byDist).map(([lab, s]) => st('Flagged, ' + lab, s)).join('')}</tbody></table></div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>Today (${esc(r.to)}) and still open</h2></div>
      <div class="tbl-wrap"><table class="tbl">${lhead}<tbody>${r.today.map(line).join('') || '<tr><td colspan="15" class="dim">nothing flagged on the last day</td></tr>'}
      ${r.open.length ? '<tr><td colspan="15" class="dim" style="padding-top:12px">Not expired yet</td></tr>' + r.open.map(line).join('') : ''}</tbody></table></div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>Ladders</h2><span class="dim" style="font-size:13px">stock-days with flagged contracts: how many strikes, contracts and premium</span></div>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Stock</th><th>Day</th><th class="r">Strikes</th><th class="r">Contracts</th><th class="r">Premium</th><th class="r">Nearest (std devs)</th><th class="r">Best multiple</th><th class="r">Best close move</th></tr></thead><tbody>
      ${r.ladders.slice().reverse().slice(0, 200).map(g => `<tr><td><b>${esc(g.sym)}</b></td><td class="mono">${esc(g.day)}</td><td class="r">${g.strikes}</td><td class="r">${g.contracts.toLocaleString('en-US')}</td><td class="r">${k(g.prem)}</td><td class="r">${g.minDist}</td><td class="r">${g.maxMult != null ? g.maxMult + '×' : '<span class="dim">open</span>'}</td><td class="r">${pc(g.best, 1)}</td></tr>`).join('')}</tbody></table></div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>Flagged contracts</h2><span class="dim" style="font-size:13px">the latest ${Math.min(300, r.trades.length)} of ${r.nSignals.toLocaleString('en-US')}</span></div>
      <div class="tbl-wrap"><table class="tbl">${lhead}<tbody>${r.trades.slice(-300).reverse().map(line).join('')}</tbody></table></div></section>`;
}

function uoResHtml(r) {
  const pc = (x, k = 2) => x == null ? '—' : (x * 100).toFixed(k) + '%';
  const m = x => x == null ? '—' : '$' + (Math.abs(x) >= 1e6 ? (x / 1e6).toFixed(1) + 'M' : Math.round(x / 1e3) + 'k');
  const H = [1, 5, 10, 20];
  const cell = s => !s || !s.n ? '<td class="r dim" colspan="1">—</td>' : `<td class="r ${cls(s.avg)}" title="median ${pc(s.med)} · 10th ${pc(s.p10)} · 90th ${pc(s.p90)}">${pc(s.avg)} <span class="dim">· ${pc(s.win, 0)} · t ${s.t ?? '—'}</span></td>`;
  const row = (lab, b, pre) => `<tr><td>${lab}</td><td class="r">${(b.n || 0).toLocaleString('en-US')}</td>${H.map(n => cell(b[pre + n])).join('')}</tr>`;
  const head = `<thead><tr><th></th><th class="r">Stock-days</th>${H.map(n => `<th class="r">${n} session${n > 1 ? 's' : ''} (avg · win · t)</th>`).join('')}</tr></thead>`;
  const side = r.cfg.side === 'put' ? 'puts (returns flipped: + = the stock fell)' : 'calls';
  const tbl = pre => `<div class="tbl-wrap"><table class="tbl">${head}<tbody>
      ${row('<b>Signals</b> — all', r.signals.all, pre)}${row('Signals — train', r.signals.train, pre)}${row('Signals — test', r.signals.test, pre)}
      ${row('Preset alone — all', r.preset.all, pre)}${row('Preset alone — train', r.preset.train, pre)}${row('Preset alone — test', r.preset.test, pre)}
      ${pre === 'r' ? `<tr><td>SPY (every day)</td><td class="r">${(r.spy.r1.n || 0).toLocaleString('en-US')}</td>${H.map(n => cell(r.spy['r' + n])).join('')}</tr>` : ''}</tbody></table></div>`;
  const drv = r.drivers.map(g => `<tr><td>${esc(g.label)}<div class="dim" style="font-size:11px">${g.n.toLocaleString('en-US')} stock-days</div></td>
      ${g.thirds.map(t => `<td class="r"><span class="dim mono" style="font-size:11px">${fx(t.lo)} … ${fx(t.hi)}</span><br><span class="${cls(t.avg)}">${pc(t.avg)}</span> <span class="dim">· ${pc(t.win, 0)}</span></td>`).join('')}
      <td class="r ${cls(g.spread)}">${pc(g.spread)}</td><td class="r"><span class="${cls(g.train)}">${pc(g.train)}</span> / <span class="${cls(g.test)}">${pc(g.test)}</span></td><td>${g.consistent ? '✓ both halves' : '<span class="dim">flips</span>'}</td></tr>`).join('');
  const line = x => `<tr><td><b>${esc(x.sym)}</b></td><td class="mono">${esc(x.day)}</td><td class="r">$${x.S.toFixed(2)}</td><td class="r"><b>${x.z ?? '—'}</b></td><td class="r">${m(x.ask)}</td><td class="r">${x.volOi}</td><td class="r">${pc(x.askShare, 0)}</td><td class="r">${pc(x.sweep, 0)}</td><td class="r">${pc(x.multi, 0)}</td><td class="r">${pc(x.otm, 1)}</td><td class="r">${x.dte}</td><td class="mono">${esc(x.er || '')}</td><td>${x.big ? `${esc(x.big[0])} ${x.big[1]}${x.big[2]} <span class="dim">${m(x.big[3])}</span>` : ''}</td>${H.map(n => `<td class="r ${cls(x['x' + n])}">${pc(x['x' + n], 1)}</td>`).join('')}</tr>`;
  const lhead = `<thead><tr><th>Stock</th><th>Day</th><th class="r">Price</th><th class="r">z</th><th class="r">Ask prem</th><th class="r">Vol/OI</th><th class="r">Ask</th><th class="r">Sweep</th><th class="r">Multi-leg</th><th class="r">OTM</th><th class="r">DTE</th><th>Earnings</th><th>Largest contract</th>${H.map(n => `<th class="r">+${n}d excess</th>`).join('')}</tr></thead>`;
  return `<section class="panel"><div class="hd"><h2>Results · ${side}</h2><span class="dim" style="font-size:13px">${r.days} days of data · study ${esc(r.from)} → ${esc(r.to)} · test from ${esc(r.split)} · ${r.nSignals.toLocaleString('en-US')} signals of ${r.stockDays.toLocaleString('en-US')} stock-days · ${esc((r.at || '').slice(0, 16).replace('T', ' '))}</span><div class="grow"></div><button class="btn sm" data-uo="csv">Export signals (CSV)</button></div>
      <div class="bd"><b>Excess return vs SPY</b> <span class="dim">(the stock minus SPY, same sessions)</span></div>${tbl('x')}
      <div class="bd"><b>Raw return</b></div>${tbl('r')}</section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>Today: signals on ${esc(r.to)}</h2><span class="dim" style="font-size:13px">${r.today.length} signals · then the near misses (z within 1 of the threshold)</span></div>
      <div class="tbl-wrap"><table class="tbl">${lhead}<tbody>${r.today.map(line).join('') || `<tr><td colspan="${13 + H.length}" class="dim">none</td></tr>`}
      ${r.near.length ? `<tr><td colspan="${13 + H.length}" class="dim" style="padding-top:12px">Near misses</td></tr>` + r.near.map(line).join('') : ''}</tbody></table></div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>What separates the better stock-days</h2><span class="dim" style="font-size:12px">every stock-day of the screen with a z-score, split in thirds by each measure — average 10-session excess return and win rate per third; High − Low on the train / test days</span></div>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Measure</th><th class="r">Low third</th><th class="r">Middle</th><th class="r">High third</th><th class="r">High − Low</th><th class="r">Train / test</th><th></th></tr></thead><tbody>${drv}</tbody></table></div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>Signals</h2><span class="dim" style="font-size:13px">the latest ${Math.min(300, r.trades.length)} of ${r.nSignals.toLocaleString('en-US')}</span></div>
      <div class="tbl-wrap"><table class="tbl">${lhead}<tbody>${r.trades.slice(-300).reverse().map(line).join('')}</tbody></table></div></section>`;
}

function fx(v) {
  const a = Math.abs(v);
  return a >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : a >= 1e3 ? (v / 1e3).toFixed(0) + 'k' : a >= 10 ? v.toFixed(0) : a >= 1 ? v.toFixed(2) : v.toFixed(3);
}

document.addEventListener('change', ev => {
  const t = ev.target; if (!t.dataset) return;
  if (t.dataset.uov) S.uo.cfg[t.dataset.uov] = ['side', 'from', 'mode'].includes(t.dataset.uov) ? t.value : +t.value;
  if (t.dataset.uov === 'mode' && S.uo.v && $('#sw-body')) $('#sw-body').innerHTML = uoShell(S.uo.v);
  if (t.dataset.uod) S.uo[t.dataset.uod] = t.value;
});
document.addEventListener('click', async ev => {
  const el = ev.target.closest('[data-uo]'); if (!el || !$('#sw-body')) return;
  const a = el.dataset.uo, U = S.uo;
  try {
    if (a === 'data') { el.disabled = true; await api('/uoa/data', { method: 'POST', body: { from: U.from } }); toast('Download started: one request per trading day, in the background.'); setTimeout(uoLoad, 1500); return; }
    if (a === 'run') { el.disabled = true; await api('/uoa', { method: 'POST', body: { cfg: U.cfg } }); toast('Study started.'); setTimeout(uoLoad, 1500); return; }
    if (a === 'jcsv') {
      const r = U.v && U.v.res; if (!r) return;
      const q = v => v == null ? '' : /[",\n]/.test(String(v)) ? '"' + String(v).replace(/"/g, '""') + '"' : String(v);
      const keys = ['day', 'sym', 'S', 'K', 'exp', 'td', 'otm', 'dist', 'px', 'vol', 'oi', 'volOi', 'ask', 'prem', 'er', 'Sx', 'mult', 'best'];
      const out = ['# PARAMETERS', 'parameter,value', ...Object.entries(r.cfg).map(([k, v]) => q(k) + ',' + q(v)), '', '# FLAGGED CONTRACTS', keys.join(',')];
      r.trades.forEach(x => out.push(keys.map(k => q(x[k])).join(',')));
      const b = new Blob([out.join('\n')], { type: 'text/csv' }), l = document.createElement('a');
      l.href = URL.createObjectURL(b); l.download = `jump_bets_${r.cfg.side}_${r.to}.csv`; l.click(); URL.revokeObjectURL(l.href);
      return;
    }
    if (a === 'csv') {
      const r = U.v && U.v.res; if (!r) return;
      const q = v => v == null ? '' : /[",\n]/.test(String(v)) ? '"' + String(v).replace(/"/g, '""') + '"' : String(v);
      const out = ['# PARAMETERS', 'parameter,value', ...Object.entries(r.cfg).map(([k, v]) => q(k) + ',' + q(v)), '',
        '# SIGNALS', 'day,symbol,price,z,ask_premium,premium,vol_oi,ask_share,sweep_share,multileg_share,otm,dte,earnings,calls_minus_puts,share_of_options_volume,contracts,largest_contract,r1,r5,r10,r20,x1,x5,x10,x20'];
      r.trades.forEach(x => out.push([x.day, x.sym, x.S, x.z, x.ask, x.prem, x.volOi, x.askShare, x.sweep, x.multi, x.otm, x.dte, x.er, x.bias, x.shareTvol, x.contracts,
        x.big ? `${x.big[0]} ${x.big[1]}${x.big[2]}` : '', x.r1, x.r5, x.r10, x.r20, x.x1, x.x5, x.x10, x.x20].map(q).join(',')));
      const b = new Blob([out.join('\n')], { type: 'text/csv' }), l = document.createElement('a');
      l.href = URL.createObjectURL(b); l.download = `unusual_options_${r.cfg.side}_${r.to}.csv`; l.click(); URL.revokeObjectURL(l.href);
    }
  } catch (e) { toast(e.message); uoLoad(); }
});
