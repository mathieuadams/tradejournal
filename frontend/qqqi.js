// Swing → QQQ income: QQQI style (QQQ + index calls) or a rotation of the Nasdaq-100's strongest stocks with calls on
// the holdings; money in / out; an optimizer like the IV crush one (best settings on top, until stopped).
S.qi = S.qi || { cfg: null, v: null, by: 'calmar', dd: 0.25 };
const qm = v => money(v, false);

async function qiLoad(keep) {
  const el = $('#sw-body'); if (!el) return;
  const Q = S.qi;
  let v;
  try { v = await api('/qqqi'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  Q.v = v;
  if (!Q.cfg) { Q.cfg = { ...v.cfg }; if (v.opt && v.opt.by) { Q.by = v.opt.by; Q.dd = v.opt.ddMax || 0.25; } Q.keys = (v.opt && v.opt.keys) || []; }
  if (S.sw.kind !== 'qqqi' || !$('#sw-body')) return;
  $('#sw-body').innerHTML = qiHtml();
  const live = j => j && j.status === 'running' && !j.stale;
  if (live(v.job) || live(v.opt && v.opt.job)) { clearTimeout(qiLoad.h); qiLoad.h = setTimeout(() => qiLoad(true), 4000); }
}

const QI_GROUPS = [
  ['Money', [['start', 'Starting account ($)', 1000], ['from', 'From', null], ['addMonthly', 'Add each month ($)', 100], ['addStep', '… raised each year by ($ a month)', 50], ['adds', 'One-off adds (date:amount, …)', 'text'],
    ['dist', 'Distribution (% a year, 0 = reinvest)', 0.5]]],
  ['Market filter (off = the strategy as is)', [['regime', 'Filter', [['off', 'Off'], ['ema', 'On: index ETF vs its EMAs']]], ['emaFast', 'Fast EMA', 1], ['emaSlow', 'Slow EMA', 10],
    ['defWhen', 'Defensive when the close is below', [['both', 'both EMAs'], ['slow', 'the slow EMA'], ['fast', 'the fast EMA'], ['either', 'either EMA']]],
    ['confirm', 'For (sessions in a row)', 1],
    ['defMode', 'Defensive: do', [['calls', 'Hold the ETF + covered calls'], ['short', 'Short the ETF (margin account)'], ['cash', 'Go to cash (T-bills)']]],
    ['defCover', '… covered calls on (% of the ETF)', 10], ['defShort', '… short (% of the account)', 5]]],
  ['Taxes (sales held over a year = long-term; options, shorts, interest = short-term)', [['tax', 'Taxes', [['none', 'None (IRA)'], ['estimate', 'Estimate only (not paid)'], ['pay', 'Paid from the account each year end']]],
    ['taxSt', 'Short-term rate (%)', 1], ['taxLt', 'Long-term rate (%)', 1]]],
  ['Account (what sold puts need on the side)', [['acct', 'Account', [['cash', 'Cash / IRA: each put secured by its full strike'], ['margin', 'Margin (Reg T): ~20% of the stock, 15% for SPY / QQQ']]],
    ['putCash', 'Cash kept for the stock puts (% of the account)', 5]]],
  ['Rotation', [['topN', 'Hold the top', 1], ['lookback', 'Ranked on the last (sessions)', 1], ['every', 'Rebalance', [['quarter', 'Every quarter'], ['month', 'Every month'], ['week', 'Every week'], ['day', 'Every day']]],
    ['rebal', 'Kept names back to equal weight', [[1, 'Yes'], [0, 'No']]], ['costBps', 'Cost (bp a trade)', 0.5],
    ['shortN', 'Short the bottom (0 = off, margin only)', 1], ['shortPct', 'Shorts: % of the account', 5], ['borrowBps', 'Borrow cost (bp a year)', 10],
    ['maxPerStock', 'At most per stock ($, 0 = no limit)', 100000], ['park', 'Money over the limit in', [['SPY', 'SPY'], ['QQQI', 'QQQI (QQQ before 2024)'], ['QQQ', 'QQQ'], ['BND', 'Bonds: BND (total market)'], ['AGG', 'Bonds: AGG (total market)'],
      ['TLT', 'Bonds: TLT (20+ years)'], ['IEF', 'Bonds: IEF (7–10 years)'], ['SHY', 'Bonds: SHY (1–3 years)'], ['SGOV', 'T-bills: SGOV (0–3 months)'], ['cash', 'Cash (T-bill rate)']]]], 'rot'],
  ['Options on the stocks (each 100 shares held)', [['stockCalls', 'Sell them', [[1, 'Yes'], [0, 'No']]], ['stockOpt', 'Type', [['call', 'Calls (covered)'], ['put', 'Puts (adds exposure)']]],
    ['stockDelta', 'Strike at delta (0 = use %)', 0.05], ['stockOtm', '… or % out of the money', 0.5], ['stockIv', 'Volatility × (6-month realized)', 0.05]], 'rot'],
  ['Index ETF options (QQQ or SPY)', [['qqqOpt', 'Type', [['call', 'Calls on the holdings'], ['put', 'Puts secured by cash']]], ['cover', 'On (% of the account)', 5],
    ['qqqDelta', 'Strike at delta (0 = use the tranches)', 0.05], ['maxContracts', 'At most contracts per underlying', 10], ['otm1', 'Tranche 1: % OTM', 0.5], ['otm2', 'Tranche 2: % OTM', 0.5], ['w1', 'Tranche 1 share (%)', 5],
    ['ivMult', 'Volatility × (VXN / VIX)', 0.05], ['skew', 'Skew (vol pts per 1% OTM)', 0.1]]],
  ['Both kinds of calls', [['dte', 'Expiry: days out (monthly)', 1], ['dteMin', 'At least (days)', 1], ['rollDte', 'Roll at days left (0 = to expiry)', 1],
    ['take', 'Buy back at % kept (0 = off)', 5], ['testPct', 'Roll when % above strike (0 = off)', 0.5], ['spread', 'Fill (% from the model)', 0.5], ['split', 'Train share (optimizer)', 0.05]]]];

function qiForm() {
  const c = S.qi.cfg, rot = c.mode === 'rot';
  const inp = ([k, lab, t]) => Array.isArray(t)
    ? `<label class="f">${lab}<select data-qi="${k}">${t.map(([v, l]) => `<option value="${v}" ${String(c[k]) === String(v) ? 'selected' : ''}>${l}</option>`).join('')}</select></label>`
    : `<label class="f">${lab}<input data-qi="${k}" ${k === 'from' ? 'type="date"' : t === 'text' ? 'type="text" placeholder="2020-03-16:25000"' : `type="number" step="${t}"`} value="${esc(String(c[k] ?? ''))}" style="width:${t === 'text' ? 230 : 120}px"></label>`;
  return QI_GROUPS.filter(g => !g[2] || rot).map(([name, fs]) => `<div class="bd" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end;padding-top:4px"><b style="width:100%;font-size:12.5px">${name}</b>${fs.map(inp).join('')}</div>`).join('');
}

function qiHtml() {
  const Q = S.qi, c = Q.cfg, v = Q.v || {}, r = v.res, j = v.job || {}, run = j.status === 'running' && !j.stale;
  const index = `<select data-qi="index" style="margin-right:6px"><option value="ndx" ${c.index !== 'spx' ? 'selected' : ''}>Nasdaq-100 (QQQ)</option><option value="spx" ${c.index === 'spx' ? 'selected' : ''}>S&amp;P 500 (SPY)</option></select>`;
  const mode = `<select data-qi="mode"><option value="qqq" ${c.mode !== 'rot' ? 'selected' : ''}>QQQI style: hold the index ETF</option><option value="rot" ${c.mode === 'rot' ? 'selected' : ''}>Rotation: the index's top stocks</option></select>`;
  const form = `<section class="panel"><div class="hd"><h2>QQQ income</h2><span class="dim" style="font-size:13px">vs QQQ buy-and-hold with the same money in</span><div class="grow"></div>
      ${index}${mode}<label class="dim" style="font-size:13px;margin:0 10px"><input type="checkbox" data-qi="whole" ${c.whole ? 'checked' : ''}> Whole shares &amp; contracts</label>
      <button class="btn" data-qib="reset">Defaults</button><button class="btn primary" data-qib="run" style="margin-left:6px" ${run ? 'disabled' : ''}>${run ? 'Running…' : 'Run'}</button>${r ? '<button class="btn" data-qib="csv" style="margin-left:6px">Export (CSV)</button>' : ''}</div>
    ${run ? `<div class="bd dim">${esc(j.msg || 'Running…')}</div>` : j.status === 'error' ? `<div class="bd loss">${esc(j.msg || '')}</div>` : ''}
    ${qiForm()}
    <p class="note" style="padding:0 16px 12px">QQQI's holdings (Dec 1 2026): the Nasdaq-100 at index weights, short NDX calls of the <b>monthly expiry ~45 days out</b>, <b>two strikes a few % out of the money</b>, on about <b>half</b> the assets. Here with QQQ calls (and, in the rotation, calls on every 100 shares of a holding), priced with Black-Scholes — VXN for QQQ, the stock's 20-day realized volatility for a stock — and settled in cash at expiry (the shares stay). The QQQ calls are sized on the account at each sale, so the contracts grow with it. The rotation ranks the Nasdaq-100 members of each date (FMP's list, walked back through its changes) by their return over the lookback, holds the top N at equal weight, sells the names that leave the list (their calls bought back first). Returns are time-weighted, so money added doesn't count as performance; QQQ buy-and-hold gets the same money the same days. A model, not real option prices.</p></section>`;
  return form + (r ? qiResult(r) : '') + qiOpt();
}

function qiResult(r) {
  const E = r.etf || 'QQQ';
  const pc = (x, k = 1) => x == null ? '—' : (x * 100).toFixed(k) + '%', st = r.stats;
  const row = (lab, s, end) => `<tr><td>${lab}</td><td class="r">${end == null ? '—' : qm(end)}</td><td class="r">${pc(s.total)}</td><td class="r"><b>${pc(s.cagr, 2)}</b></td><td class="r">${pc(s.vol)}</td><td class="r loss">${pc(s.maxDD)}</td><td class="r">${s.sharpe ?? '—'}</td></tr>`;
  const W = 1100, H = 300, P = 54, cv = r.curve;
  const hasMix = cv.length && cv[0].length > 6;
  const lo = Math.min(...cv.map(x => Math.min(x[4], x[5], hasMix ? x[6] : Infinity))), hi = Math.max(...cv.map(x => Math.max(x[4], x[5], hasMix ? x[6] : -Infinity)));
  const X = i => P + i / (cv.length - 1) * (W - P - 10), Y = v => 10 + (Math.log(hi) - Math.log(v)) / (Math.log(hi) - Math.log(lo) || 1) * (H - 40);
  const line = (k, col, dash) => `<polyline fill="none" stroke="${col}" stroke-width="1.6" ${dash ? 'stroke-dasharray="4 3"' : ''} points="${cv.map((e, i) => X(i).toFixed(1) + ',' + Y(e[k]).toFixed(1)).join(' ')}"/>`;
  const si = cv.findIndex(x => x[0] >= r.split);
  const yt = [lo, Math.sqrt(lo * hi), hi].map(v => `<text x="4" y="${Y(v) + 4}" font-size="11" fill="var(--muted)">${(v * 100).toFixed(0)}</text>`).join('');
  const xt = [0, Math.floor(cv.length / 2), cv.length - 1].map(i => `<text x="${X(i)}" y="${H - 8}" font-size="11" fill="var(--muted)" text-anchor="middle">${cv[i][0]}</text>`).join('');
  const chart = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto">${yt}${xt}${si > 0 ? `<line x1="${X(si)}" x2="${X(si)}" y1="10" y2="${H - 30}" stroke="var(--line2)" stroke-dasharray="3 3"/><text x="${X(si) + 4}" y="20" font-size="11" fill="var(--muted)">test →</text>` : ''}${line(5, '#94a3b8', 1)}${hasMix ? line(6, '#f59e0b', 1) : ''}${line(4, '#22c55e')}</svg>
    <div class="dim" style="font-size:12px;padding:0 16px 10px"><span style="color:#22c55e">━</span> the strategy · <span style="color:#94a3b8">╌</span> ${E} buy-and-hold · ${hasMix ? '<span style="color:#f59e0b">╌</span> 50% SPY + 50% QQQI · ' : ''}growth of 100 (time-weighted), log scale</div>`;
  const t = r.today, cl = r.calls, cap = r.capture;
  const sp = n => n ? `${n}` : '—';
  const pos = `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Holding</th><th>Held since</th><th class="r">Days</th><th class="r">Since then</th><th class="r">Shares</th><th class="r">Price</th><th class="r">Value</th><th class="r">Weight</th><th class="r">Options to sell</th><th class="r">Strike</th><th class="r">Model price</th></tr></thead><tbody>
    ${t.positions.map(p => `<tr><td><b>${esc(p.sym)}</b>${p.park ? ' <span class="dim">(over the limit)</span>' : ''}${p.short ? ' <span class="loss">short</span>' : ''}</td><td class="mono">${esc(p.since || '—')}</td><td class="r">${p.days ?? '—'}</td><td class="r ${cls(p.short ? -p.gain : p.gain)}">${p.gain == null ? '—' : pc(p.gain)}</td><td class="r">${p.shares}</td><td class="r">${p.px}</td><td class="r">${qm(p.value)}</td><td class="r">${pc(p.w)}</td><td class="r">${p.calls ? `${p.calls} ${p.type}${p.calls > 1 ? 's' : ''}` : '—'}</td><td class="r">${p.K ?? '—'}</td><td class="r">${p.callPx != null ? '$' + p.callPx.toFixed(2) : '—'}</td></tr>`).join('')}</tbody></table></div>`;
  const legs = t.legs.length ? `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>${E} ${t.legs[0].type} strike</th><th class="r">OTM</th><th class="r">Contracts (exact)</th><th class="r">Whole</th><th class="r">Model price</th><th class="r">Vol used</th><th class="r">Premium (exact)</th></tr></thead><tbody>
    ${t.legs.map(l => `<tr><td class="mono">${l.K}</td><td class="r">${pc(l.otm)}</td><td class="r">${l.n}</td><td class="r"><b>${l.whole}</b></td><td class="r">$${l.px.toFixed(2)}</td><td class="r">${pc(l.iv)}</td><td class="r">${qm(l.premium)}</td></tr>`).join('')}</tbody></table></div>` : '';
  const todayHtml = `<section class="panel" style="margin-top:12px"><div class="hd"><h2>Now: ${qm(t.nav)}</h2>${t.defensive ? `<span class="pill warn" style="margin:0 8px">market filter: defensive — ${esc({ calls: 'ETF + covered calls', short: 'ETF short', cash: 'cash' }[t.defMode] || t.defMode)}</span>` : ''}<span class="dim" style="font-size:13px">the run's account on ${esc(t.date)} · ${E} ${t.S} · volatility index ${pc(t.vol)} · calls expiring <b>${esc(t.exp)}</b> (${t.dte} days)</span></div>
    ${pos}${legs}<div class="bd dim">Premium for the cycle: stocks ${qm(t.stockPremium)} · ${E} ${qm(t.premium)}.</div></section>`;
  const rb = r.rebal && r.rebal.length ? `<section class="panel" style="margin-top:12px"><div class="hd"><h2>Rebalances</h2><span class="dim" style="font-size:13px">the last ${r.rebal.length}, newest first</span></div><details style="padding:0 16px 10px"><summary class="dim">show</summary><div class="tbl-wrap"><table class="tbl"><thead><tr><th>Date</th><th>In</th><th>Out</th><th>Holding</th><th>Short</th></tr></thead><tbody>
    ${r.rebal.map(x => `<tr><td class="mono">${esc(x.date)}</td><td class="gain">${esc(x.in.join(' '))}</td><td class="loss">${esc(x.out.join(' '))}</td><td class="dim" style="font-size:11.5px">${esc(x.top.join(' '))}</td><td class="loss" style="font-size:11.5px">${esc((x.short || []).join(' '))}</td></tr>`).join('')}</tbody></table></div></details></section>` : '';
  const cb = r.contrib || [], cbRow = x => `<tr><td><b>${esc(x[0])}</b></td><td class="r ${cls(x[1])}">${money(x[1])}</td><td class="r ${cls(x[2])}">${money(x[2])}</td><td class="r ${cls(x[1] + x[2])}"><b>${money(x[1] + x[2])}</b></td></tr>`;
  const contrib = cb.length ? `<section class="panel" style="margin-top:12px"><div class="hd"><h2>Where the money came from</h2><span class="dim" style="font-size:13px">by holding: the shares (bought and sold, still held at the end) and the calls sold on them — check the top names: one stock or one bad price shouldn't carry the result</span></div>
    <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Holding</th><th class="r">Shares P/L</th><th class="r">Calls P/L</th><th class="r">Total</th></tr></thead><tbody>${cb.slice(0, 15).map(cbRow).join('')}
    ${cb.length > 25 ? '<tr><td colspan="4" class="dim">…</td></tr>' : ''}${cb.slice(Math.max(15, cb.length - 10)).map(cbRow).join('')}</tbody></table></div></section>` : '';
  const yrs = `<section class="panel" style="margin-top:12px"><div class="hd"><h2>By year</h2></div><div class="tbl-wrap"><table class="tbl"><thead><tr><th>Year</th><th class="r">Strategy</th><th class="r">${E}</th><th class="r">SPY + QQQI</th><th class="r">vs ${E}</th><th class="r">Account at year end</th><th class="r">Net option income</th><th class="r">… of the account</th><th class="r">Turnover</th><th class="r">Short-term gains</th><th class="r">Long-term gains</th><th class="r">Option P/L</th><th class="r">Interest</th><th class="r">Tax</th></tr></thead><tbody>
    ${r.years.map(y => `<tr><td>${y.year}</td><td class="r ${cls(y.strategy)}">${pc(y.strategy)}</td><td class="r ${cls(y.qqq)}">${pc(y.qqq)}</td><td class="r ${cls(y.mix)}">${pc(y.mix)}</td><td class="r ${cls(y.strategy - y.qqq)}">${pc(y.strategy - y.qqq)}</td><td class="r">${qm(y.end)}</td><td class="r ${cls(y.income)}">${money(y.income)}</td><td class="r">${pc(y.incomePct)}</td><td class="r">${y.turnover == null ? '—' : Math.round(y.turnover * 100) + '%'}</td><td class="r ${cls(y.st)}">${money(y.st)}</td><td class="r ${cls(y.lt)}">${money(y.lt)}</td><td class="r ${cls(y.opt)}">${money(y.opt)}</td><td class="r">${money(y.int)}</td><td class="r loss">${y.tax ? money(-y.tax) : '—'}</td></tr>`).join('')}</tbody></table></div></section>`;
  const trd = `<section class="panel" style="margin-top:12px"><div class="hd"><h2>Options sold</h2><span class="dim" style="font-size:13px">the last ${r.trades.length}, newest first</span></div><details style="padding:0 16px 10px"><summary class="dim">show</summary><div class="tbl-wrap"><table class="tbl"><thead><tr><th>On</th><th>Type</th><th>Sold</th><th>Expiry</th><th class="r">Strike</th><th class="r">Price then</th><th class="r">Contracts</th><th class="r">Premium</th><th>Closed</th><th class="r">Price then</th><th class="r">Paid</th><th class="r">P/L</th><th>Why</th></tr></thead><tbody>
    ${r.trades.map(x => `<tr><td><b>${esc(x.u)}</b></td><td>${esc(x.type || 'call')}</td><td class="mono">${esc(x.open)}</td><td class="mono">${esc(x.exp)}</td><td class="r">${x.K}</td><td class="r">${x.S0}</td><td class="r">${x.n}</td><td class="r">$${x.prem.toFixed(2)}</td><td class="mono">${esc(x.close)}</td><td class="r">${x.S1}</td><td class="r">$${x.paid.toFixed(2)}</td><td class="r ${cls(x.pl)}">${money(x.pl)}</td><td>${esc(x.why)}</td></tr>`).join('')}</tbody></table></div></details></section>`;
  return `<section class="panel" style="margin-top:12px"><div class="hd"><h2>Result · ${esc(r.indexName || 'Nasdaq-100')}</h2><span class="dim" style="font-size:13px">${esc(r.from)} → ${esc(r.to)} · test from ${esc(r.split)} · volatility: ${esc(r.volSrc)}</span></div>
    ${r.note ? `<div class="bd warn">${esc(r.note)}</div>` : ''}
    <div class="tbl-wrap"><table class="tbl"><thead><tr><th></th><th class="r">End value</th><th class="r">Total return</th><th class="r">Per year</th><th class="r">Volatility</th><th class="r">Max drawdown</th><th class="r">Sharpe</th></tr></thead><tbody>
      ${row('<b>Strategy</b>', st.strategy, st.strategy.end)}${row(E + ' buy-and-hold', st.qqq, st.qqq.end)}${st.mix ? row('50% SPY + 50% QQQI', st.mix, st.mix.end) : ''}
      ${row('<span class="dim">Strategy · train</span>', st.train)}${row(`<span class="dim">${E} · train</span>`, st.qqqTrain)}${st.mixTrain ? row('<span class="dim">SPY + QQQI · train</span>', st.mixTrain) : ''}
      ${row('<span class="dim">Strategy · test</span>', st.test)}${row(`<span class="dim">${E} · test</span>`, st.qqqTest)}${st.mixTest ? row('<span class="dim">SPY + QQQI · test</span>', st.mixTest) : ''}</tbody></table></div>
    ${st.mix ? `<div class="bd dim" style="font-size:12px">Baseline: half SPY, half QQQI, all distributions reinvested (dividend-adjusted prices), back to 50 / 50 each month, the same money in. QQQI trades since ${esc(r.mixSince || 'Jan 2024')}: before that its half is QQQ.</div>` : ''}
    <div class="bd">Money in ${qm(st.strategy.contributed)}${st.strategy.dist ? ` · distributions paid ${qm(st.strategy.dist)}` : ''} · ${cl.n} options sold (${cl.stock} on stocks, ${cl.qqq} on ${E}${cl.puts ? `, ${cl.puts} of them puts` : ''})${r.interest ? ` · interest on cash ${qm(r.interest)}` : ''}${r.borrow ? ` · shorts P/L <span class="${cls(r.shortPl)}">${money(r.shortPl)}</span>, borrowing ${qm(r.borrow)}` : ''} · ${cl.expiredWorthless} expired worthless · option P/L <span class="${cls(cl.pl)}">${money(cl.pl)}</span> (stocks ${money(cl.plStock)}, ${E} ${money(cl.plQqq)}) · monthly capture vs ${E}: <b>${cap.up == null ? '—' : Math.round(cap.up * 100) + '%'}</b> up, <b>${cap.down == null ? '—' : Math.round(cap.down * 100) + '%'}</b> down</div>
    ${r.taxes ? (() => { const t = r.taxes, ty = r.years.filter(y => y.turnover != null), avgT = ty.length ? ty.reduce((a, y) => a + y.turnover, 0) / ty.length : null; return `<div class="bd">Rotation: <b>${avgT == null ? '—' : Math.round(avgT * 100) + '%'}</b> of the account traded a year (one-way) · ${t.closed} positions closed, held <b>${t.heldAvg ?? '—'}</b> days on average (median ${t.heldMedian ?? '—'}), ${t.longShare == null ? '—' : Math.round(t.longShare * 100) + '%'} over a year · taxable: short-term ${money(t.st)}, long-term ${money(t.lt)}${t.total ? ` · tax <span class="loss">${money(-t.total)}</span> (${S.qi.cfg.tax === 'pay' ? 'paid: the results are after tax' : 'estimate: not taken out'})` : ' · taxes off (IRA)'} · ${E} buy-and-hold pays none until sold</div>`; })() : ''}
    ${r.collateral && r.collateral.cashAvg != null ? `<div class="bd">Collateral (${r.cfg.acct === 'margin' ? 'margin account, Reg T minimums' : 'cash account: full strike per put'}): cash on the side <b>${pc(r.collateral.cashAvg)}</b> of the account on average · the open puts needed <b>${pc(r.collateral.needAvg)}</b> on average, <b>${pc(r.collateral.needMax)}</b> at most · ${r.collateral.marginCalls ? `<span class="loss">${r.collateral.marginCalls} days with a margin call (holdings sold to meet it)</span>` : 'no margin call'} · ${r.collateral.skipped ? `${r.collateral.skipped} puts not sold for lack of collateral` : 'every put had its collateral'}</div>` : ''}
    ${r.regime ? `<div class="bd">Market filter: defensive <b>${pc(r.regime.defDays / r.regime.days)}</b> of the days (${esc({ calls: E + ' with covered calls', short: E + ' short', cash: 'in cash' }[r.regime.mode] || '')}), ${r.regime.log.length} switches${r.regime.log.length ? ` · last: ${esc(r.regime.log[r.regime.log.length - 1].to)} on ${esc(r.regime.log[r.regime.log.length - 1].date)}` : ''}
      <details><summary class="dim">the switches</summary><div class="dim mono" style="font-size:11.5px;line-height:1.6">${r.regime.log.slice().reverse().map(x => `${esc(x.date)} → ${esc(x.to)} (${x.px})`).join('<br>')}</div></details></div>` : ''}
    ${chart}</section>` + todayHtml + contrib + rb + yrs + trd;
}

const QI_KEYS = [['topN', 'Top N'], ['lookback', 'Lookback'], ['every', 'Rebalance'], ['rebal', 'Equal weight'], ['stockCalls', 'Stock options on'], ['stockOpt', 'Stock call/put'],
  ['stockDelta', 'Stock delta'], ['stockOtm', 'Stock % OTM'], ['qqqOpt', 'ETF call/put'], ['cover', 'ETF cover %'], ['qqqDelta', 'ETF delta'], ['otm1', 'Tranche 1'], ['otm2', 'Tranche 2'],
  ['w1', 'Tranche share'], ['dte', 'DTE'], ['rollDte', 'Roll DTE'], ['take', 'Buy back'], ['testPct', 'Roll when tested'], ['shortN', 'Short bottom'], ['shortPct', 'Short %'],
  ['regime', 'Filter on/off'], ['emaFast', 'Fast EMA'], ['emaSlow', 'Slow EMA'], ['defWhen', 'Defensive when'], ['confirm', 'Confirm'], ['defMode', 'Defensive mode'], ['defCover', 'Def. cover'], ['defShort', 'Def. short']];
const QI_IDX_KEYS = ['cover', 'otm1', 'otm2', 'w1', 'dte', 'rollDte', 'take', 'testPct', 'qqqOpt', 'qqqDelta', 'regime', 'emaFast', 'emaSlow', 'defWhen', 'defCover', 'confirm', 'defMode', 'defShort'];
function qiOpt() {
  const o = (S.qi.v || {}).opt || {}, j = o.job || {}, run = j.status === 'running' && !j.stale, b = o.board || [];
  const pc = (x, k = 1) => x == null ? '—' : (x * 100).toFixed(k) + '%';
  const desc = p => Object.entries(p).map(([k, v]) => `${k} ${v}`).join(' · ');
  const cal = t => t.cagr == null || !t.maxDD ? '—' : (t.cagr / Math.max(Math.abs(t.maxDD), 0.01)).toFixed(2);
  return `<section class="panel" style="margin-top:12px"><div class="hd"><h2>Optimizer</h2><span class="dim" style="font-size:13px">like the Research tab: settings after settings until you stop it, the best on top (chosen on the train part only)</span><div class="grow"></div>
      <label class="dim" style="font-size:13px;margin-right:8px">Rank by (train) <select id="qi-by">${[['calmar', 'Return a year ÷ max drawdown'], ['cagrdd', 'Return a year, drawdown at most…'], ['cagr', 'Return a year'], ['sharpe', 'Sharpe']].map(([k, l]) => `<option value="${k}" ${S.qi.by === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      ${S.qi.by === 'cagrdd' ? `<label class="dim" style="font-size:13px;margin-right:8px">Max drawdown <input id="qi-dd" type="number" step="1" min="2" max="90" value="${Math.round((S.qi.dd || 0.25) * 100)}" style="width:60px">%</label>` : ''}
      ${run ? '<button class="btn" data-qib="ostop">Stop</button>' : '<button class="btn primary" data-qib="ostart">Start</button><button class="btn" data-qib="orestart" style="margin-left:6px">Restart</button>'}</div>
    <div class="bd" style="font-size:12.5px"><b>Search only:</b> ${QI_KEYS.filter(([k]) => S.qi.cfg.mode === 'rot' || QI_IDX_KEYS.includes(k)).map(([k, l]) => `<label style="margin-right:10px;white-space:nowrap"><input type="checkbox" data-qik="${k}" ${(S.qi.keys || []).includes(k) ? 'checked' : ''}> ${l}</label>`).join('')}
      <span class="dim">(none ticked = all; the others stay as set above)</span></div>
    <div class="bd dim">${run ? esc(j.msg || 'Running…') : j.status === 'error' ? `<span class="loss">${esc(j.msg || '')}</span>` : ''} ${o.tried ? `· ${o.tried.toLocaleString('en-US')} settings tried${o.split ? ` · test from ${esc(o.split)}` : ''}` : 'Starts from the settings above (mode, money, costs fixed); searches the rotation, the stock calls and the QQQ calls.'} Changing the ranking and pressing Start re-ranks the board and goes on. Settings that give the same result as one already listed are shown once.</div>
    ${b.length ? `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>#</th><th>Settings</th><th class="r">Train: a year</th><th class="r">Max DD</th><th class="r">÷ DD</th><th class="r">Sharpe</th><th class="r">Test: a year</th><th class="r">Max DD</th><th class="r">÷ DD</th><th class="r">Sharpe</th><th></th></tr></thead><tbody>
      ${b.map((x, i) => `<tr><td>${i + 1}</td><td style="font-size:11.5px">${esc(desc(x.p))}</td><td class="r">${pc(x.train.cagr)}</td><td class="r loss">${pc(x.train.maxDD)}</td><td class="r">${cal(x.train)}</td><td class="r">${x.train.sharpe ?? '—'}</td><td class="r ${cls(x.test.cagr)}"><b>${pc(x.test.cagr)}</b></td><td class="r loss">${pc(x.test.maxDD)}</td><td class="r"><b>${cal(x.test)}</b></td><td class="r">${x.test.sharpe ?? '—'}</td><td><button class="btn" data-qiuse="${i}">Use</button></td></tr>`).join('')}</tbody></table></div>` : ''}</section>`;
}

function qiCsv() {
  const r = (S.qi.v || {}).res; if (!r) return;
  const q = v => v == null ? '' : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v);
  const L = ['# QQQ income', Object.keys(r.cfg).join(','), Object.values(r.cfg).map(q).join(','), '',
    '# Result', 'line,total,cagr,vol,maxDD,sharpe,end', ...Object.entries(r.stats).map(([k, s]) => [k, s.total, s.cagr, s.vol, s.maxDD, s.sharpe, s.end].map(q).join(',')), '',
    '# By year', 'year,strategy,qqq,spy_qqqi,account_end,option_income,option_income_pct,turnover,short_term,long_term,option_pl,interest,tax', ...r.years.map(y => [y.year, y.strategy, y.qqq, y.mix, y.end, y.income, y.incomePct, y.turnover, y.st, y.lt, y.opt, y.int, y.tax].map(q).join(',')), '',
    '# Now', 'sym,held_since,days,price_change_since,shares,price,value,weight,options,type,strike,option_price', ...r.today.positions.map(p => [p.sym, p.since, p.days, p.gain, p.shares, p.px, p.value, p.w, p.calls, p.type, p.K, p.callPx].map(q).join(',')), '',
    '# Where the money came from', 'holding,shares_pl,calls_pl', ...(r.contrib || []).map(x => x.map(q).join(',')), '',
    '# Rebalances', 'date,in,out,top,short', ...(r.rebal || []).map(x => [x.date, x.in.join(' '), x.out.join(' '), x.top.join(' '), (x.short || []).join(' ')].map(q).join(',')), '',
    '# Options (newest first)', 'on,type,sold,expiry,strike,price_then,contracts,premium,closed,price_then,paid,pl,why', ...r.trades.map(x => [x.u, x.type || 'call', x.open, x.exp, x.K, x.S0, x.n, x.prem, x.close, x.S1, x.paid, x.pl, x.why].map(q).join(',')), '',
    '# Daily (sampled)', 'date,account,qqq_account,money_in,strategy_unit,qqq_unit,spy_qqqi_unit', ...r.curve.map(x => x.map(q).join(','))];
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([L.join('\n')], { type: 'text/csv' })); a.download = `qqq_income_${r.to}.csv`; a.click();
}

document.addEventListener('change', e => {
  const k = e.target.dataset && e.target.dataset.qi; if (!k || !S.qi.cfg) return;
  const c = S.qi.cfg;
  c[k] = k === 'whole' ? (e.target.checked ? 1 : 0) : ['from', 'adds', 'mode', 'every', 'park', 'stockOpt', 'qqqOpt', 'index', 'acct', 'regime', 'defWhen', 'defMode', 'tax'].includes(k) ? e.target.value : +e.target.value;
  if (k === 'mode' || k === 'index') $('#sw-body').innerHTML = qiHtml();
});
document.addEventListener('change', e => {
  if (e.target.id === 'qi-by') { S.qi.by = e.target.value; $('#sw-body').innerHTML = qiHtml(); }
  if (e.target.dataset && e.target.dataset.qik) { const k = e.target.dataset.qik, ks = new Set(S.qi.keys || []); e.target.checked ? ks.add(k) : ks.delete(k); S.qi.keys = [...ks]; }
  if (e.target.id === 'qi-dd') S.qi.dd = Math.max(0.02, Math.min(0.9, +e.target.value / 100));
});
document.addEventListener('click', async e => {
  const u = e.target.closest && e.target.closest('[data-qiuse]');
  if (u) { const x = S.qi.v.opt.board[+u.dataset.qiuse]; S.qi.cfg = { ...S.qi.cfg, ...x.p }; $('#sw-body').innerHTML = qiHtml(); toast('Settings applied: press Run.'); return; }
  const b = e.target.closest && e.target.closest('[data-qib]'); if (!b) return;
  const Q = S.qi;
  try {
    if (b.dataset.qib === 'csv') return qiCsv();
    if (b.dataset.qib === 'reset') { Q.cfg = { ...Q.v.default, mode: Q.cfg.mode }; $('#sw-body').innerHTML = qiHtml(); return; }
    if (b.dataset.qib === 'run') { b.disabled = true; await api('/qqqi', { method: 'POST', body: { cfg: Q.cfg } }); }
    if (b.dataset.qib === 'ostart' || b.dataset.qib === 'orestart') await api('/qqqi/opt', { method: 'POST', body: { cfg: Q.cfg, by: Q.by, ddMax: Q.dd, keys: Q.keys || [], restart: b.dataset.qib === 'orestart' } });
    if (b.dataset.qib === 'ostop') await api('/qqqi/opt/stop', { method: 'POST', body: {} });
  } catch (err) { toast(err.message); }
  setTimeout(() => qiLoad(true), 800);
});
