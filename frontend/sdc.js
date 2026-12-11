// Swing → Std-dev channel: the lower lines of a long (1000-bar) regression channel on big, liquid stocks: what happens
// after a touch (study), a strategy with FVG / inertia filters, and an optimizer.
S.sd = S.sd || { cfg: null, v: null, keys: null, by: 't', minN: 30, showU: false, grp: 'all' };

async function sdLoad() {
  const el = $('#sw-body'); if (!el) return;
  const D = S.sd;
  let v;
  try { v = await api('/sdc'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  D.v = v;
  if (!D.cfg) D.cfg = { ...v.cfg };
  if (!D.keys) { D.keys = v.opt.keys.length ? v.opt.keys : Object.keys(v.space).filter(k => k !== 'side'); D.by = v.opt.by; D.minN = v.opt.minN; }
  if (S.sw.kind !== 'sdc' || !$('#sw-body')) return;
  $('#sw-body').innerHTML = sdHtml();
  const busy = (v.job && v.job.status === 'running') || (v.opt.job && v.opt.job.status === 'running');
  clearTimeout(sdLoad.h); if (busy) sdLoad.h = setTimeout(sdLoad, 4000);
}

const SD_LBL = { side: 'Side', length: 'Channel length (bars)', line: 'Touched line', entry: 'Entry', win: 'Entry window (days after the touch)', fvg: 'FVG filter', fvgK: 'New FVG within (days)',
  inertia: 'Inertia filter', slope: 'Channel direction', target: 'Target line', stop: 'Stop', stopPct: 'Stop (%)', fvgStop: 'FVG stop', maxHold: 'Max hold (days)',
  opt: 'Trade with', optDelta: 'Delta', optDte: 'Days to expiry', optWidth: 'Credit spread width (%)' };
const SIG = k => k === 0 ? 'Middle (0)' : (k > 0 ? '+' : '−') + Math.abs(k) + 'σ';
const SD_OPT = { slope: [['off', 'Any'], ['up', 'Rising'], ['down', 'Falling'], ['with', 'With the trade (rising long / falling short)']], priceAtEntry: [['no', 'No (today only)'], ['yes', 'Yes (split-adjusted prices)']], pit: [['yes', 'Point in time (cap, volume, price at the entry)'], ['no', "Today's list (survivorship bias)"]], side: [['long', 'Long (touch from above, up)'], ['short', 'Short (touch from below, down)'], ['both', 'Both (short mirrored: lines with the sign flipped)']], line: [-3, -2, -1, 0, 1, 2, 3].map(k => [k, SIG(k)]),
  entry: [['touch', 'At the touch'], ['reclaim', 'Close back across the line'], ['fvg', 'First new FVG with the trade']],
  fvg: [['off', 'Off'], ['active', 'FVG with the trade active'], ['new', 'New FVG with the trade']], inertia: [['off', 'Off'], ['green', 'With the trade (green long / red short)'], ['notRed', 'Not against']],
  target: [-3, -2, -1, 0, 1, 2, 3].map(k => [k, SIG(k)]), stop: [['none', 'None'], ['lower', 'Close past the next line against'], ['pct', '% against the entry']],
  opt: [['stock', 'Stock'], ['call', 'Long call (put for a short)'], ['debit', 'Debit spread: short strike at the target line'], ['credit', 'Credit spread: sell a put (call for a short) at the delta']],
  fvgStop: [['off', 'Off'], ['new', 'New FVG against (bearish long / bullish short)'], ['active', 'FVG against active (not at entry)']] };

function sdField(k, lab, st) {
  const c = S.sd.cfg;
  if (SD_OPT[k]) return `<label class="f">${lab}<select data-sd="${k}">${SD_OPT[k].map(([v, l]) => `<option value="${v}" ${String(c[k]) === String(v) ? 'selected' : ''}>${l}</option>`).join('')}</select></label>`;
  return `<label class="f">${lab}<input data-sd="${k}" ${st == null ? 'type="date"' : st === 'text' ? 'type="text" style="width:220px"' : `type="number" step="${st}" style="width:100px"`} value="${esc(String(c[k] ?? ''))}"></label>`;
}

function sdPnl(B) {
  const names = Object.keys(B.series), col = { 'Strategy': '#4ea1ff', 'SPY same days': '#f0b429', 'QQQ same days': '#c084fc', 'Random (scaled)': '#94a3b8', 'SPY buy & hold': '#22c55e', 'QQQ buy & hold': '#ef4444' };
  const W = 1000, H = 300, pl = 70, pb = 24, all = names.flatMap(n => B.series[n]), lo = Math.min(0, ...all), hi = Math.max(1, ...all), n = B.grid.length;
  const X = i => pl + (W - pl - 10) * i / Math.max(1, n - 1), Y = v => 10 + (H - pb - 10) * (hi - v) / (hi - lo || 1);
  const money = v => (v < 0 ? '−$' : '$') + Math.abs(Math.round(v)).toLocaleString();
  const ticks = [0, 0.25, 0.5, 0.75, 1].map(f => lo + (hi - lo) * f);
  const yrs = B.grid.map((g, i) => [g.slice(0, 4), i]).filter(([y, i]) => i === 0 || B.grid[i - 1].slice(0, 4) !== y);
  const svg = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto">
    ${ticks.map(v => `<line x1="${pl}" x2="${W - 10}" y1="${Y(v)}" y2="${Y(v)}" stroke="#2a3140" stroke-width="1"/><text x="${pl - 6}" y="${Y(v) + 4}" fill="#8b95a7" font-size="11" text-anchor="end">${money(v)}</text>`).join('')}
    <line x1="${pl}" x2="${W - 10}" y1="${Y(0)}" y2="${Y(0)}" stroke="#55607a" stroke-width="1"/>
    ${yrs.map(([y, i]) => `<text x="${X(i)}" y="${H - 6}" fill="#8b95a7" font-size="11" text-anchor="middle">${y}</text>`).join('')}
    ${names.map(k => `<polyline fill="none" stroke="${col[k] || '#aaa'}" stroke-width="${k === 'Strategy' ? 2.4 : 1.4}" ${k.includes('hold') ? 'stroke-dasharray="5 4"' : ''} points="${B.series[k].map((v, i) => X(i).toFixed(1) + ',' + Y(v).toFixed(1)).join(' ')}"/>`).join('')}</svg>`;
  return `<section class="panel"><div class="hd"><h2>P&amp;L</h2><span class="dim" style="font-size:13px">$1,000 per trade, booked at the exit · peak ${B.peak} open at once = $${B.cap.toLocaleString()} of capital · ${B.years} years</span></div>
    <div class="bd">${svg}<div style="display:flex;gap:14px;flex-wrap:wrap;font-size:12px;margin:6px 0">${names.map(k => `<span><span style="display:inline-block;width:14px;height:3px;background:${col[k] || '#aaa'};vertical-align:middle"></span> ${esc(k)}</span>`).join('')}</div>
    <table class="tbl"><thead><tr><th></th><th class="r">P&amp;L</th><th class="r">Per year</th><th class="r">On the peak capital</th><th class="r">Max drawdown</th></tr></thead><tbody>
    ${B.summary.map(x => `<tr><td>${esc(x.name)}</td><td class="r ${cls(x.pnl)}">${money(x.pnl)}</td><td class="r ${cls(x.perYr)}">${money(x.perYr)}</td><td class="r">${x.onCap == null ? '—' : (x.onCap * 100).toFixed(1) + '%'}</td><td class="r loss">${money(x.mdd)}</td></tr>`).join('')}</tbody></table>
    <div class="note">Same days: each trade's $1,000 in SPY / QQQ from its entry to its exit instead. Buy &amp; hold: the peak capital in SPY / QQQ from the first entry. Random: the random trades' P&amp;L scaled to the strategy's number of trades. Month-end points; open trades not counted.</div></div></section>`;
}

function sdBreaks(r) {
  const B = r.study.breaks, pc = x => x == null ? '—' : (x * 100).toFixed(1) + '%', dd = x => x == null ? '—' : x;
  const SG = k => (k > 0 ? '+' : k < 0 ? '−' : '') + Math.abs(k) + 'σ';
  const D = S.sd; D.brk = D.brk || 'all';
  const tab = (key, title) => {
    const d = key === 'down' ? -1 : 1;
    return `<div class="dim" style="font-size:13px;margin:8px 0 4px">${title}</div><table class="tbl"><thead><tr><th>Broke</th><th class="r">Times</th><th class="r">Next line</th><th class="r">Reach it</th><th class="r">Reach the one after</th><th class="r">Close back across ≤10d</th><th class="r">Line behind first</th><th class="r">Next line first</th><th class="r">Median worst</th><th class="r">Median 20d</th><th class="r">Right at 20d</th></tr></thead><tbody>
      ${['3', '2', '1', '0', '-1', '-2', '-3'].map(m => { const x = ((B[key] || {})[m] || {})[D.brk] || {}; const k = +m;
        if (!x.n) return `<tr><td>${SG(k)}</td><td class="r">0</td><td colspan="9"></td></tr>`;
        return `<tr><td><b>${SG(k)}</b></td><td class="r">${x.n}</td><td class="r">${SG(k + d)}</td><td class="r"><b>${pc(x.next)}</b> <span class="dim">(${dd(x.nextDays)}d)</span></td><td class="r">${pc(x.next2)} <span class="dim">(${dd(x.next2Days)}d)</span></td>
          <td class="r">${pc(x.back10)}</td><td class="r loss">${pc(x.oppFirst)}</td><td class="r gain">${pc(x.nextFirst)}</td><td class="r loss">${pc(x.dd)}</td><td class="r ${cls(x.fwd20)}">${pc(x.fwd20)}</td><td class="r">${pc(x.win20)}</td></tr>`; }).join('')}</tbody></table>`;
  };
  return `<section class="panel"><div class="hd"><h2>Line breaks</h2><span class="dim" style="font-size:13px">the first close through a line → does it carry on to the next line, or come back? · within ${r.cfg.horizon} trading days</span><div class="grow"></div>
      <select id="sd-brk">${[['all', 'All breaks'], ['rising', 'Channel rising'], ['falling', 'Channel falling']].map(([g, l]) => `<option value="${g}" ${D.brk === g ? 'selected' : ''}>${l}</option>`).join('')}</select></div><div class="bd" style="overflow:auto">
    ${tab('down', 'Broke DOWN through the line (a close under it after a close above) → the next line below?')}
    ${tab('up', 'Broke UP through the line (a close above it after a close under) → the next line above?')}
    <div class="note">"Next line first" vs "Line behind first": which it reaches first, the next line in the break's direction or the line on the other side of the one it broke. "Worst", "20d" and "Right" are in the break's direction (a break down gains when the price falls).</div></div></section>`;
}

function sdHtml() {
  const D = S.sd, v = D.v || {}, r = v.res, j = v.job || {}, run = j.status === 'running';
  const pc = x => x == null ? '—' : (x * 100).toFixed(1) + '%', dd = x => x == null ? '—' : x;
  let h = `<section class="panel"><div class="hd"><h2>Std-dev channel</h2><span class="dim" style="font-size:13px">touches of the lower lines on large, liquid stocks</span><div class="grow"></div>
      <button class="btn" data-sdb="reset">Defaults</button><button class="btn primary" data-sdb="run" style="margin-left:6px" ${run ? 'disabled' : ''}>${run ? 'Running…' : 'Run'}</button></div>
    ${run ? `<div class="bd dim">${esc(j.msg || 'Running…')}</div>` : j.status === 'error' ? `<div class="bd loss">${esc(j.msg || '')}</div>` : ''}
    <div class="bd"><div class="dim" style="font-size:12px;margin-bottom:4px">Universe</div><div style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
      ${sdField('pit', 'Universe', 1)}${sdField('minCap', 'Market cap over ($B)', 1)}${sdField('minVol', 'Avg volume over (M shares)', 0.5)}${sdField('minPrice', 'Price over ($)', 1)}${D.cfg.pit === 'no' ? sdField('priceAtEntry', 'Price rule also at the entry', 1) : sdField('candCap', 'Candidates: today over ($B) + delisted', 0.5)}${sdField('extra', 'Extra symbols', 'text')}${sdField('nRand', 'Random trades', 100)}</div>
      ${D.cfg.pit !== 'no' ? '<div class="note">Point in time: a stock is in on a day if that day its market cap, 50-day average volume and real (un-split) price pass the rules. Candidates: today\'s stocks over the floor + the companies delisted since From. The first run reads the market-cap history of every candidate (several minutes, then cached).</div>' : ''}</div>
    <div class="bd"><div class="dim" style="font-size:12px;margin-bottom:4px">Study</div><div style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
      ${sdField('length', SD_LBL.length, 50)}${sdField('horizon', 'Look ahead (days)', 10)}${sdField('from', 'From', null)}${sdField('split', 'Train / test split', null)}</div></div>
    <div class="bd"><div class="dim" style="font-size:12px;margin-bottom:4px">Strategy</div><div style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
      ${['side', 'slope', 'line', 'entry', 'win', 'fvg', 'fvgK', 'inertia', 'target', 'stop', 'stopPct', 'fvgStop', 'maxHold'].map(k => sdField(k, SD_LBL[k], 1)).join('')}${sdField('cost', 'Cost per side (%)', 0.01)}</div>
      </div>
    <div class="bd"><div class="dim" style="font-size:12px;margin-bottom:4px">Options</div><div style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
      ${sdField('opt', SD_LBL.opt, 1)}${sdField('optDelta', SD_LBL.optDelta, 0.05)}${sdField('optDte', SD_LBL.optDte, 5)}${sdField('optWidth', SD_LBL.optWidth, 1)}${sdField('ivMult', 'IV = realized vol ×', 0.05)}${sdField('optCost', 'Option cost per side (% of price)', 0.5)}</div>
      <div class="note">Same entries and exits, priced with Black-Scholes (IV = 60-day realized vol × the multiplier, floor 15%). Out at the stock's exit or at expiry, whichever comes first. Return = on the premium paid (call, debit) or on the risk (credit: width − credit).</div>
      <div class="note">The channel is fitted each day on the bars up to that day (no look-ahead), like the TradingView indicator on that day's last bar. Today's universe is used for the past (survivorship bias: the stocks that made it to $50B are in it).</div></div></section>`;
  if (!r) return h + sdOptHtml() + `<div class="panel"><div class="empty">Press Run (the first run loads the prices: a few minutes).</div></div>`;
  h += `<section class="panel"><div class="hd"><h2>Universe</h2><span class="dim" style="font-size:13px">${r.universe.n} stocks${r.universe.pit ? ' in at some point (point in time)' : ' (today\'s list)'} · ${esc(r.universe.at.slice(0, 10))}</span><div class="grow"></div><button class="btn" data-sdb="uni">${D.showU ? 'Hide' : 'Show'}</button></div>
    ${D.showU ? `<div class="bd" style="overflow:auto;max-height:360px"><table class="tbl"><thead><tr><th>Symbol</th><th>Name</th><th>Sector</th><th class="r">Price</th><th class="r">Cap ($B)</th><th class="r">Avg vol (M)</th>${r.universe.pit ? '<th>In from</th><th>Last day in</th><th>Delisted</th>' : ''}</tr></thead><tbody>
      ${r.universe.rows.map(x => `<tr><td>${esc(x.sym)}</td><td>${esc(x.name)}</td><td>${esc(x.sector)}</td><td class="r">${x.price == null ? '—' : (+x.price).toFixed(2)}</td><td class="r">${esc(String(x.cap ?? '—'))}</td><td class="r">${x.avgVol ?? '—'}</td>${r.universe.pit ? `<td>${esc(x.first || '')}</td><td>${esc(x.last || '')}</td><td>${esc(x.dl || '')}</td>` : ''}</tr>`).join('')}</tbody></table></div>` : ''}
    ${r.missing && r.missing.length ? `<div class="bd note">No prices: ${esc(r.missing.join(', '))}</div>` : ''}</section>`;
  // the answer: touched a line → did it go on to the next lines (up for long touches, down for short ones), how often, how fast
  const GR = [['all', 'All touches'], ['fvg', 'FVG with the move active at the touch'], ['inertia', 'Inertia with the move (green up / red down)'], ['both', 'Both'], ['fvgAfter', `New FVG with the move within ${r.cfg.win} days`]];
  const side = (key, lines, title) => {
    const cols = [-3, -2, -1, 0, 1, 2, 3];
    return `<div class="dim" style="font-size:13px;margin:6px 0">${title}</div><table class="tbl"><thead><tr><th>Touched</th><th class="r">Times</th><th class="r">Close back across ≤10d</th>
      ${cols.map(k => `<th class="r">Reach ${SIG(k)}</th>`).join('')}<th class="r">Next line against first</th><th class="r">Median worst</th><th class="r">Median 60d</th><th class="r">Right at 60d</th></tr></thead><tbody>
      ${lines.map(m => { const x = ((r.study[key] || {})[m] || {})[D.grp] || {}; if (!x.n) return `<tr><td>${SIG(m)}</td><td class="r">0</td><td colspan="12"></td></tr>`;
        return `<tr><td><b>${SIG(m)}</b></td><td class="r">${x.n}</td><td class="r">${pc(x.reclaim10)}</td>
          ${cols.map(k => { const h = x.hit[k]; return h ? `<td class="r"><b>${pc(h[0])}</b> <span class="dim">(${dd(h[1])}d)</span></td>` : '<td></td>'; }).join('')}
          <td class="r loss">${pc(x.againstFirst)}</td><td class="r loss">${pc(x.dd)}</td><td class="r ${cls(x.fwd60)}">${pc(x.fwd60)}</td><td class="r">${pc(x.up60)}</td></tr>`; }).join('')}</tbody></table>`;
  };
  h += `<section class="panel"><div class="hd"><h2>The answer</h2><span class="dim" style="font-size:13px">${r.universe.n} stocks · ${r.cfg.length}-bar channel${r.cfg.slope !== 'off' ? ' · channel ' + ({ up: 'rising', down: 'falling', with: 'with the move' })[r.cfg.slope] : ''} · within ${r.cfg.horizon} trading days · median days in ( )</span><div class="grow"></div>
      <select id="sd-grp">${GR.map(([g, l]) => `<option value="${g}" ${D.grp === g ? 'selected' : ''}>${l}</option>`).join('')}</select></div><div class="bd" style="overflow:auto">
    ${r.study.long ? side('long', ['-3', '-2', '-1', '0', '1'], 'Long: the low touches the line from above → does it go up to the lines above?') : ''}
    ${r.study.short ? side('short', ['3', '2', '1', '0', '-1'], 'Short: the high touches the line from below → does it go down to the lines below?') : '<div class="note">Run again for the short side.</div>'}
    <div class="note">A touch = the first day the low (long) / high (short) reaches the line. "Reach" = a later high (long) / low (short) at that day's line. "Worst" and "60d" are in the move's direction (a short gains when the price falls).</div></div></section>`;
  if (r.study.breaks) h += sdBreaks(r);
  const s = r.stats;
  const row = (lab, x) => `<tr><td>${lab}</td><td class="r">${x.n || 0}</td><td class="r">${pc(x.win)}</td><td class="r ${cls(x.avg)}">${pc(x.avg)}</td><td class="r ${cls(x.med)}">${pc(x.med)}</td><td class="r">${x.pf ?? '—'}</td>
    <td class="r">${x.days ?? '—'}</td><td class="r">${x.perDay == null ? '—' : (x.perDay * 100).toFixed(3) + '%'}</td><td class="r">${x.t ?? '—'}</td><td class="r">${pc(x.target)}</td><td class="r">${pc(x.stop)}</td><td class="r">${pc(x.fvg)}</td><td class="r loss">${pc(x.worst)}</td></tr>`;
  h += `<section class="panel"><div class="hd"><h2>Strategy</h2><span class="dim" style="font-size:13px">one position per stock · returns per trade after costs${r.cfg.opt && r.cfg.opt !== 'stock' ? ' · ' + esc(SD_OPT.opt.find(o => o[0] === r.cfg.opt)[1]) + ` · delta ${r.cfg.optDelta} · ${r.cfg.optDte}d` : ''}</span></div><div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th></th><th class="r">Trades</th><th class="r">Win</th><th class="r">Avg</th><th class="r">Median</th><th class="r">PF</th><th class="r">Avg days</th><th class="r">Per day held</th><th class="r">t-stat</th><th class="r">At target</th><th class="r">Stopped</th><th class="r">… by FVG</th><th class="r">Worst</th></tr></thead><tbody>
    ${row('All', s.all)}${s.long ? row('&nbsp;&nbsp;Long', s.long) + row('&nbsp;&nbsp;Short', s.short) : ''}${row(`Train (before ${esc(r.cfg.split)})`, s.train)}${row('Test', s.test)}
    ${r.random ? row(`<span class="dim">Random entries (${r.random.all.n}, same rules)</span>`, r.random.all) + row('<span class="dim">&nbsp;&nbsp;Random, train</span>', r.random.train) + row('<span class="dim">&nbsp;&nbsp;Random, test</span>', r.random.test) : ''}
    ${r.bench ? Object.entries(r.bench.same).map(([k, x]) => row(`<span class="dim">${k} over the same days</span>`, x)).join('') : ''}</tbody></table>
    ${r.bench ? `<div class="note">Trades that beat ${Object.entries(r.bench.beat).map(([k, x]) => `${k} over the same days: ${pc(x)}`).join(' · ')}</div>` : ''}
    <table class="tbl" style="margin-top:10px"><thead><tr><th>Year</th><th class="r">Trades</th><th class="r">Win</th><th class="r">Avg</th><th class="r">PF</th></tr></thead><tbody>
    ${r.years.map(y => `<tr><td>${y.year}</td><td class="r">${y.n}</td><td class="r">${pc(y.win)}</td><td class="r ${cls(y.avg)}">${pc(y.avg)}</td><td class="r">${y.pf ?? '—'}</td></tr>`).join('')}</tbody></table></div></section>`;
  if (r.bench) h += sdPnl(r.bench);
  h += `<section class="panel"><div class="hd"><h2>Now</h2><span class="dim" style="font-size:13px">${r.cfg.side === 'short' ? 'closest to the top' : r.cfg.side === 'both' ? 'furthest from the middle' : 'closest to the bottom'} of the channel (z = σ from the middle)${r.open.length ? ` · ${r.open.length} open trade(s)` : ''}</span></div><div class="bd" style="overflow:auto;max-height:420px"><table class="tbl"><thead><tr><th>Symbol</th><th class="r">Close</th><th class="r">Channel / yr</th><th class="r">z</th><th class="r">Low z</th><th class="r">High z</th>${[-3, -2, -1, 0, 1, 2, 3].map(k => `<th class="r">${SIG(k)}</th>`).join('')}<th>Bull FVG</th><th>Bear FVG</th><th>Inertia</th><th>Last touch</th></tr></thead><tbody>
    ${r.today.map(x => `<tr><td><b>${esc(x.sym)}</b>${x.recent ? ' <span class="pill ok">touch</span>' : ''}${r.open.some(o => o.sym === x.sym) ? ' <span class="pill warn">open</span>' : ''}</td><td class="r">${x.c.toFixed(2)}</td><td class="r ${cls(x.slopeYr)}">${x.slopeYr == null ? '—' : (x.slopeYr * 100).toFixed(0) + '%'}</td><td class="r ${cls(x.z)}">${x.z}</td><td class="r">${x.lowZ}</td><td class="r">${x.highZ ?? ''}</td>
      ${[-3, -2, -1, 0, 1, 2, 3].map(k => `<td class="r">${x.lines[k] ?? ''}</td>`).join('')}<td>${x.bullFvg ? '✓' : ''}</td><td>${x.bearFvg ? '✓' : ''}</td><td>${x.green ? '<span class="gain">green</span>' : x.red ? '<span class="loss">red</span>' : 'yellow'}</td><td>${esc(x.lastTouch || '')}</td></tr>`).join('')}</tbody></table></div></section>`;
  h += sdOptHtml();
  h += `<section class="panel"><div class="hd"><h2>Trades</h2><span class="dim" style="font-size:13px">last ${r.trades.length}</span><div class="grow"></div><button class="btn" data-sdb="csv">Export (CSV)</button></div><div class="bd" style="overflow:auto;max-height:480px"><table class="tbl"><thead><tr><th>Symbol</th><th>Touch</th><th>Entry</th><th>Exit</th><th class="r">In</th><th class="r">Out</th><th class="r">Return</th>${r.cfg.opt !== 'stock' ? '<th class="r">Strike</th><th class="r">2nd strike</th><th class="r">IV</th><th class="r">Stock</th>' : ''}<th class="r">Days</th><th>Why</th></tr></thead><tbody>
    ${r.trades.slice().reverse().map(t => `<tr><td>${esc(t.sym)} <span class="dim">${t.side === 'short' ? 'short' : 'long'}</span></td><td>${esc(t.touch)}</td><td>${esc(t.entry)}</td><td>${esc(t.exit)}</td><td class="r">${t.px}</td><td class="r">${t.xp}</td><td class="r ${cls(t.ret)}">${pc(t.ret)}</td>${r.cfg.opt !== 'stock' ? `<td class="r">${t.k ?? ''}</td><td class="r">${t.k2 ?? ''}</td><td class="r">${t.iv == null ? '' : pc(t.iv)}</td><td class="r ${cls(t.sret)}">${pc(t.sret)}</td>` : ''}<td class="r">${t.days}</td><td>${esc(t.why)}</td></tr>`).join('')}</tbody></table></div></section>`;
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
  if (e.target.id === 'sd-brk' && S.sd) { S.sd.brk = e.target.value; $('#sw-body').innerHTML = sdHtml(); return; }
  const t = e.target, D = S.sd;
  if (t.dataset && t.dataset.sd && D.cfg) { const k = t.dataset.sd, num = t.type === 'number' || ['line', 'target'].includes(k); D.cfg[k] = num ? +t.value : t.value; if (k === 'pit') $('#sw-body').innerHTML = sdHtml(); }
  if (t.id === 'sd-grp') { D.grp = t.value; $('#sw-body').innerHTML = sdHtml(); }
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
      const rows = ['symbol,side,touch,entry,exit,in,out,return,days,why,strike,strike2,iv,stock_return', ...r.trades.map(t => [t.sym, t.side || 'long', t.touch, t.entry, t.exit, t.px, t.xp, t.ret, t.days, t.why, t.k ?? '', t.k2 ?? '', t.iv ?? '', t.sret ?? ''].join(','))];
      const u = URL.createObjectURL(new Blob([rows.join('\n')], { type: 'text/csv' }));
      const l = document.createElement('a'); l.href = u; l.download = 'stddev_channel_trades.csv'; l.click(); URL.revokeObjectURL(u);
    }
  } catch (err) { toast(err.message); }
});
