// Swing → IV crush: sell out-of-the-money puts on S&P 500 stocks when their IV rank is high, buy back at 50% of the credit.
S.iv = S.iv || { cfg: null };

async function ivLoad() {
  const el = $('#sw-body'); if (!el) return;
  let r;
  try { r = await api('/ivcrush'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  S.iv.v = r;
  if (!S.iv.cfg) S.iv.cfg = { ...r.cfg };
  if (S.sw.kind !== 'ivc' || !$('#sw-body')) return;
  $('#sw-body').innerHTML = ivShell(r);
  const oj = r.opt && r.opt.job, live = (r.job && r.job.status === 'running' && !r.job.stale) || (oj && oj.status === 'running' && !oj.stale);
  clearTimeout(ivLoad.h);
  if (live) ivLoad.h = setTimeout(() => S.sw.kind === 'ivc' && ivLoad(), 5000);
}

function ivShell(r) {
  const c = S.iv.cfg, d = r.data, j = r.job || {}, run = j.status === 'running' && !j.stale, I = S.iv;
  const sel = (key, opts) => `<select data-ivv="${key}">${opts.map(([v, t]) => `<option value="${v}"${String(c[key]) === String(v) ? ' selected' : ''}>${t}</option>`).join('')}</select>`;
  const num = (key, step) => `<input type="number" step="${step}" data-ivv="${key}" value="${c[key]}" style="width:90px">`;
  const jmsg = j.status === 'error' ? `<div class="bd loss">Last job failed: ${esc(j.msg || '')}</div>` : j.stale ? `<div class="bd loss">The last job stopped answering (${esc(j.msg || '')}): start it again.</div>` : run || j.status === 'done' ? `<div class="bd dim">${esc(j.msg || '')}</div>` : '';
  return `<section class="panel"><div class="hd"><h2>IV crush — sell S&amp;P 500 puts when IV is high</h2><div class="grow"></div>${run ? `<span class="dim">${esc(j.msg || 'Running…')}</span>` : ''}</div>
    <div class="bd" style="display:flex;gap:12px;align-items:center;flex-wrap:wrap"><b>Data</b>
      <span class="dim">${d.syms ? `S&P 500: ${d.syms} stocks (FMP, ${esc((d.uniAt || '').slice(0, 10))}) · IV rank history: ${d.have} stocks${d.first ? ', ' + esc(d.first) + ' → ' + esc(d.last) : ''}` : 'none yet'} · Unusual Whales (IV rank, option chains and daily option prices, from 2022)</span><div class="grow"></div>
      <button class="btn" data-iv="data" ${run ? 'disabled' : ''}>${d.have ? 'Update' : 'Download'} IV history</button></div>${d.first && d.first > '2022-06-30' ? `<div class="bd ${d.first > new Date(Date.now() - 400 * 864e5).toISOString().slice(0, 10) ? 'loss' : 'dim'}">Unusual Whales gave IV rank history only from ${esc(d.first)}${d.ways ? ' (tried: ' + Object.entries(d.ways).map(([k, v]) => `${esc(k)} → ${v[0] ? esc(v[0]) + ', ' + v[1] + ' days' : 'nothing'}`).join(' · ') + ')' : ''}: click Update IV history${d.ways ? ' again, or check what history your Unusual Whales plan includes' : ''}.</div>` : ''}${jmsg}
    <div class="bd" style="display:flex;gap:12px;flex-wrap:wrap;align-items:end;border-top:1px solid var(--line)">
      <label class="f">IV rank ≥${num('rank', 5)}</label>
      <label class="f">Avg volume ≥ (M shares, 0 = off)${num('minVol', 0.5)}</label><label class="f">over (days)${num('volLen', 1)}</label>
      <label class="f">Daily MA${sel('maLen', [[0, 'Off'], [21, '21'], [55, '55'], [89, '89'], [200, '200']])}</label><span style="display:contents"${c.maLen ? '' : ' class="dim" title="pick a Daily MA first"'}><label class="f">MA type${sel('maType', [['sma', 'SMA'], ['ema', 'EMA']])}</label><label class="f">Price vs MA${sel('maAbove', [[1, 'Above it'], [0, 'Any']])}</label><label class="f">MA direction${sel('maRise', [[0, 'Any'], [1, 'Rising']])}</label><label class="f">rising over (days)${num('maRiseDays', 1)}</label></span><label class="f">Listed for at least (years, 0 = off)${num('minAge', 0.5)}</label>
      <label class="f">Put delta${sel('delta', [[0.1, '0.10'], [0.15, '0.15'], [0.2, '0.20'], [0.25, '0.25'], [0.3, '0.30'], [0.4, '0.40']])}</label>
      <label class="f">Days to expiry (target)${num('dte', 1)}</label><label class="f">min${num('dteMin', 1)}</label><label class="f">max${num('dteMax', 1)}</label>
      <label class="f">Take profit (% of credit)${sel('take', [[0.25, '25%'], [0.5, '50%'], [0.75, '75%']])}</label>
      <label class="f">Close at DTE (0 = hold)${num('manage', 1)}</label>
      <label class="f">Stop (× credit, 0 = off)${num('stop', 0.5)}</label>
      <label class="f">Min credit per position ($, 0 = off)${num('minCredit', 25)}</label><label class="f">Min premium ($)${num('minPx', 0.05)}</label>
      <label class="f">Max open puts${num('maxPos', 1)}</label>
      <label class="f">Collateral${sel('coll', [['cash', 'Cash-secured (strike × 100)'], ['margin', 'Margin (Reg T ≈ 20%)']])}</label>
      <label class="f">Allocation (× equity)${num('alloc', 0.1)}</label>
      <label class="f">Account ($)${num('acct', 10000)}</label>
      <label class="f">Slippage $ / share (mid or no NBBO)${num('slip', 0.01)}</label><label class="f">Commission $ / contract${num('comm', 0.05)}</label>
      <label class="f">Roll when tested${sel('roll', [[0, 'Off'], [1, 'On (for a credit)']])}</label>
      <label class="f">Roll to${sel('rollMode', [['both', 'Later expiry, same strike or lower'], ['out', 'Later expiry, same strike (in time)'], ['down', 'Later expiry, lower strike (down in price)']])}</label><label class="f">from DTE${num('rollDte', 1)}</label><label class="f">tested = delta ≥${num('rollDelta', 0.05)}</label><label class="f">min net credit ($)${num('rollMin', 0.05)}</label><label class="f">max rolls${num('rollMax', 1)}</label>
      <label class="f">Fill${sel('fill', [['nbbo', 'NBBO (sell at bid, buy at ask)'], ['mid', 'Mid ± slippage']])}</label>
      <label class="f">Backtest from<input type="date" data-ivv="from" value="${c.from}"></label>
      <button class="btn primary" data-iv="run" ${run ? 'disabled' : ''}>Run backtest</button>${run && j.job === 'ivcrun' ? '<button class="btn" data-iv="stop">■ Stop</button>' : ''}</div>
    <p class="note" style="padding:0 16px 14px">IV rank: Unusual Whales' 1-year IV rank of each stock (0–100: where today's implied volatility sits between its low and high of the last year). Entry when IV rank ≥ the threshold, the daily moving average filter passes (if a Daily MA is picked — 21 / 55 / 89 / 200, SMA or EMA, FMP closes: price above it and/or the average rising, i.e. higher than N sessions before; with Daily MA Off, neither applies), it has been listed for at least the minimum years (FMP IPO date; newer stocks and spin-offs out) and its average daily volume over the previous N sessions ≥ the minimum (FMP daily bars, all exchanges): the expiry nearest the target days (within min–max); the strike for the target delta from the stock's IV, then the listed strikes nearest it in turn (up to 3), the first whose delta that day (its own IV) is within 0.03 of the target, else the nearest; sold at the day's NBBO bid. One put per stock at a time; at most "max open puts" at once, the highest IV ranks first. Exit on the contract's daily prices: its NBBO ask ≤ (1 − take profit) × the net credit → bought back there; or at the DTE exit; or the stop; else expiry (strike − price). Roll (on): from the roll DTE, a tested put (delta ≥ the limit, from its own IV that day) is bought back and a later expiry (nearest the target days) is sold — in time at the same strike, down in price at a lower strike, or either (the lowest strike that still gives the minimum net credit); no credit roll → closed; after a roll, take profit and stop use the net credit of all the legs. Size: equity × allocation ÷ max open puts ÷ the collateral of one contract; a position whose credit (premium × 100 × contracts) is under the minimum credit is skipped. Option chains (one per stock per week) and the contracts' daily prices are kept in one file per stock: Unusual Whales is only asked for what isn't there yet (a new chain or contract, or new days of a live contract). Universe: today's S&P 500 (companies removed in the period are not in it). The first 60% of the days are the train period.</p></section>
    ${ivOptHtml(r.opt)}
    <div style="margin-top:12px">${r.res ? ivResHtml(r.res) : ''}</div>`;
}

function ivOptHtml(o) {
  const pc = (x, k = 1) => x == null ? '—' : (x * 100).toFixed(k) + '%';
  const oj = (o && o.job) || {}, on = oj.status === 'running' && !oj.stale;
  const NAMES = { rank: 'IV rank ≥', delta: 'Put delta', dte: 'Days to expiry', dteMin: 'min DTE', dteMax: 'max DTE', take: 'Take profit', manage: 'Close at DTE', stop: 'Stop (× credit)',
    roll: 'Roll', rollMode: 'Roll to', rollDelta: 'Tested = delta ≥', rollDte: 'Roll from DTE', maxPos: 'Max open puts', minVol: 'Avg volume ≥ (M)', maLen: 'Daily MA', maType: 'MA type', maAbove: 'Price vs MA', maRise: 'MA direction', minAge: 'Listed ≥ (years)', minCredit: 'Min credit / position ($)' };
  const val = (k, v) => k === 'take' ? Math.round(v * 100) + '%' : k === 'roll' ? (v ? 'on' : 'off') : k === 'manage' && !v ? 'hold' : k === 'stop' && !v ? 'off' : k === 'minVol' && !v ? 'off' : k === 'maLen' && !v ? 'off' : k === 'maType' ? String(v).toUpperCase() : k === 'maRise' ? (v ? 'rising' : 'any') : k === 'maAbove' ? (v ? 'above' : 'any') : k === 'minAge' && !v ? 'off' : k === 'minCredit' && !v ? 'off' : v;
  const b = (o && o.board) || [];
  const runs = (o && o.runs) || [];
  const rows = b.map((x, i) => { const tr = x.train || {}, te = x.test || {}; return `<tr${i < 5 ? ' style="background:rgba(34,197,94,.06)"' : ''}><td>${i + 1}</td><td class="r"><b>${x.score ?? '—'}</b></td>
    <td class="r">${tr.n ?? 0}</td><td class="r">${tr.n ? pc(tr.win, 0) : '—'}</td><td class="r ${cls(tr.total)}">${pc(tr.total)}</td><td class="r">${tr.sharpe ?? '—'}</td><td class="r loss">${pc(tr.mdd)}</td>
    <td class="r">${te.n ?? 0}</td><td class="r">${te.n ? pc(te.win, 0) : '—'}</td><td class="r ${cls(te.total)}">${pc(te.total)}</td><td class="r">${te.sharpe ?? '—'}</td><td class="r loss">${pc(te.mdd)}</td>
    <td><details><summary class="dim" style="cursor:pointer">show</summary><div style="font-size:12px;line-height:1.5">${Object.keys(NAMES).filter(k => k in x.p).map(k => `${NAMES[k]}: <b>${esc(String(val(k, x.p[k])))}</b>`).join('<br>')}</div></details></td>
    <td><button class="btn sm" data-iv-use="${i}">Use</button></td></tr>`; }).join('');
  return `<section class="panel" style="margin-top:12px"><div class="hd"><h2>Optimizer</h2>
    ${on ? '<button class="btn" data-iv="optstop">■ Stop</button>' : '<button class="btn primary" data-iv="opt">▶ Start</button>'}
    <button class="btn" data-iv="optre" ${on ? 'disabled' : ''}>Restart</button>
    <span class="dim" style="font-size:13px;margin-left:8px">${o ? `${(o.tried || 0).toLocaleString('en-US')} settings tried · round ${o.round || 0}` : 'not run yet'}${on ? ' · ' + esc(oj.msg || 'running…') : o && o.stop ? ' · stopping at the next batch…' : ''}</span></div>
    ${runs.length ? `<div class="bd dim" style="font-size:12px">Rounds: ${runs.slice(-6).reverse().map(x => `${esc((x.at || '').slice(11, 16))} ${x.n} tried · best ${x.best ?? '—'} · ${x.min} min`).join(' · ')}</div>` : ''}
    <div class="note" style="padding:4px 16px 8px">Round after round until you stop it: each round tries ${'40'} settings on every stock — the current rules first, then changes of 1–2 settings (moving average included) of the best ones so far (2/3) and random ones; never the same twice. Ranked by the <b>train</b> Sharpe only (days before ${esc((o && o.split) || '—')}, 30+ train trades); the <b>test</b> days are never used to choose: a setting good on both is the one to try. Equity on closed trades. Fixed: account, allocation, costs, fill, collateral, backtest start, volume days. Start continues the board; Restart clears it.</div>
    ${b.length ? `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>#</th><th class="r">Score</th><th class="r">Train trades</th><th class="r">Win</th><th class="r">Total</th><th class="r">Sharpe</th><th class="r">DD</th><th class="r">Test trades</th><th class="r">Win</th><th class="r">Total</th><th class="r">Sharpe</th><th class="r">DD</th><th>Settings</th><th></th></tr></thead><tbody>${rows}</tbody></table></div>` : ''}</section>`;
}

function ivResHtml(r) {
  const pc = (x, k = 1) => x == null ? '—' : (x * 100).toFixed(k) + '%';
  const m = x => x == null ? '—' : (x < 0 ? '−$' : '$') + Math.abs(x).toLocaleString('en-US', { maximumFractionDigits: 0 });
  const head = '<thead><tr><th></th><th class="r">Trades</th><th class="r">Win</th><th class="r">Total</th><th class="r">CAGR</th><th class="r">Sharpe</th><th class="r">Max DD</th><th class="r">P&amp;L</th><th class="r">Avg / trade</th><th class="r">Avg return on collateral</th><th class="r">t</th><th class="r">Worst</th><th class="r">Held (days)</th><th class="r">Open (avg)</th><th>Exits</th></tr></thead>';
  const row = (lab, x) => !x || !x.n ? `<tr><td>${lab}</td><td class="r">0</td><td colspan="13" class="dim">no trades</td></tr>` :
    `<tr><td>${lab}</td><td class="r">${x.n.toLocaleString('en-US')}</td><td class="r">${pc(x.win, 0)}</td><td class="r ${cls(x.total)}">${pc(x.total)}</td><td class="r">${pc(x.cagr)}</td><td class="r">${x.sharpe ?? '—'}</td><td class="r loss">${pc(x.mdd)}</td><td class="r ${cls(x.pnl)}">${m(x.pnl)}</td><td class="r ${cls(x.avg)}">${m(x.avg)}</td><td class="r">${pc(x.avgRet, 2)}</td><td class="r">${x.t ?? '—'}</td><td class="r loss">${m(x.worst)}</td><td class="r">${x.days}</td><td class="r">${x.avgOpen ?? '—'}</td><td class="dim" style="font-size:12px">${Object.entries(x.why || {}).map(([k, v]) => `${k} ${v}`).join(' · ')}</td></tr>`;
  let svg = '';
  const cv = r.curve, bc = [];
  if (cv.length > 1) {
    const W = 900, H = 240, P = 70, all = cv.concat(bc).map(e => e[1]), lo = Math.min(...all), hi = Math.max(...all);
    const t0 = new Date(cv[0][0]).getTime(), t1 = new Date(cv[cv.length - 1][0]).getTime();
    const X = d => P + (new Date(d).getTime() - t0) / Math.max(1, t1 - t0) * (W - P - 10), Y = v => 10 + (hi - v) / Math.max(1e-9, hi - lo) * (H - 30);
    const sx = X(r.split), line = (a, col) => `<polyline fill="none" stroke="${col}" stroke-width="1.6" points="${a.map(e => X(e[0]).toFixed(1) + ',' + Y(e[1]).toFixed(1)).join(' ')}"/>`;
    svg = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto"><line x1="${sx}" x2="${sx}" y1="10" y2="${H - 20}" stroke="var(--line)" stroke-dasharray="4 4"/><text x="${sx + 4}" y="20" font-size="11" fill="currentColor" opacity=".6">test →</text>
      ${line(bc, '#9ca3af')}${line(cv, '#3b82f6')}<text x="4" y="${Y(hi) + 4}" font-size="11" fill="currentColor">${m(hi)}</text><text x="4" y="${Y(lo)}" font-size="11" fill="currentColor">${m(lo)}</text></svg>
      <div class="dim" style="font-size:12px;padding:0 16px 8px">equity, puts marked to market daily (mid)</div>`;
  }
  const bk = r.byRank.map(b => `<tr><td>IV rank ${b.range}</td><td class="r">${(b.n || 0).toLocaleString('en-US')}</td><td class="r">${b.n ? pc(b.win, 0) : '—'}</td><td class="r ${cls(b.avg)}">${b.n ? m(b.avg) : '—'}</td><td class="r ${cls(b.avgRet)}">${b.n ? pc(b.avgRet, 2) : '—'}</td><td class="r">${b.t ?? '—'}</td><td class="r loss">${b.n ? m(b.worst) : '—'}</td></tr>`).join('');
  const syms = (a, t) => `<div><b style="font-size:13px">${t}</b><table class="tbl"><tbody>${a.map(g => `<tr><td>${esc(g.sym)}</td><td class="r">${g.n}</td><td class="r">${Math.round(g.win / g.n * 100)}%</td><td class="r ${cls(g.pnl)}">${m(g.pnl)}</td></tr>`).join('')}</tbody></table></div>`;
  const today = (r.today || []).map(x => `<tr><td><b>${esc(x.sym)}</b></td><td class="mono">${esc(x.day)}</td><td class="r">$${x.S.toFixed(2)}</td><td class="r">${x.iv != null ? pc(x.iv, 0) : '—'}</td><td class="r">${x.rank}</td><td class="r">${x.vol ? (x.vol / 1e6).toFixed(1) + 'M' : '—'}</td></tr>`).join('');
  const tr = r.trades.slice(-300).reverse().map(t => `<tr><td><b>${esc(t.sym)}</b></td><td class="mono">${esc(t.in)}</td><td class="mono">${esc(t.out)}</td><td>${esc(t.exp)} ${t.K}P${t.rolls ? ` → ${esc(t.exp2)} ${t.K2}P` : ''}</td><td class="r">$${t.S.toFixed(2)}</td><td class="r">${t.rank}</td><td class="r">${t.delta.toFixed(2)}</td><td class="r">$${t.credit.toFixed(2)}</td><td class="r" title="${(t.legs || []).slice(1).map(l => `${l.day}: bought back $${l.debit}, sold ${l.exp} ${l.K}P $${l.credit}`).join('\n')}">${t.rolls || ''}</td><td class="r">$${(t.net ?? t.credit).toFixed(2)}</td><td class="r">${t.be != null ? '$' + t.be.toFixed(2) : ''}</td><td class="r">$${t.exitPx.toFixed(2)}</td><td>${esc(t.why)}</td><td class="r">${t.n}</td><td class="r ${cls(t.pnl)}">${m(t.pnl)}</td></tr>`).join('');
  return `<section class="panel"><div class="hd"><h2>Results</h2><span class="dim" style="font-size:13px">${r.syms} stocks · ${(r.cands || 0).toLocaleString('en-US')} candidate trades · ${esc(r.from)} → ${esc(r.to)} · test from ${esc(r.split)} · ${esc((r.at || '').slice(0, 16).replace('T', ' '))}</span><div class="grow"></div><button class="btn sm" data-iv="csv">Export trades (CSV)</button></div>
      <div class="tbl-wrap"><table class="tbl">${head}<tbody>${row(`<b>IV rank ≥ ${r.cfg.rank}</b> — all`, r.all)}${row('Train', r.train)}${row('Test', r.test)}</tbody></table></div>${svg}</section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>Open positions</h2><span class="dim" style="font-size:13px">${(r.open || []).length} puts open on ${esc(r.to)} · break-even = current strike − net credit (every roll's credit lowers it)</span></div>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Stock</th><th>Sold</th><th>Put now</th><th class="r">DTE</th><th class="r">Stock</th><th class="r">First credit</th><th>Rolls (bought back → sold, net)</th><th class="r">Net credit</th><th class="r">Break-even</th><th class="r">Put mid</th><th class="r">Contracts</th><th class="r">Unrealized P&amp;L</th></tr></thead><tbody>
      ${(r.open || []).map(t => `<tr><td><b>${esc(t.sym)}</b></td><td class="mono">${esc(t.in)}</td><td>${esc(t.exp2)} ${t.K2}P</td><td class="r">${t.dte}</td><td class="r">$${t.S1.toFixed(2)}</td><td class="r">$${t.credit.toFixed(2)}</td>
        <td style="font-size:12px">${t.legs.slice(1).map(l => `${esc(l.day)}: −$${l.debit.toFixed(2)} → ${esc(l.exp)} ${l.K}P +$${l.credit.toFixed(2)} (<span class="${cls(l.credit - l.debit)}">${l.credit - l.debit >= 0 ? '+' : '−'}$${Math.abs(l.credit - l.debit).toFixed(2)}</span>)`).join('<br>') || '<span class="dim">none</span>'}</td>
        <td class="r">$${t.net.toFixed(2)}</td><td class="r"><b>$${t.be.toFixed(2)}</b></td><td class="r">$${t.mark.toFixed(2)}</td><td class="r">${t.n}</td><td class="r ${cls(t.pnl)}">${m(t.pnl)}</td></tr>`).join('') || '<tr><td colspan="12" class="dim">none</td></tr>'}</tbody></table></div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>By IV rank at entry</h2><span class="dim" style="font-size:13px">every candidate trade (before the max-open limit), one contract each</span></div>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th></th><th class="r">Trades</th><th class="r">Win</th><th class="r">Avg / contract</th><th class="r">Avg return on collateral</th><th class="r">t</th><th class="r">Worst</th></tr></thead><tbody>${bk}</tbody></table></div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>Today: IV rank ≥ ${r.cfg.rank}</h2><span class="dim" style="font-size:13px">${r.todayN} stocks at their last day of data, highest first</span></div>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Stock</th><th>Day</th><th class="r">Price</th><th class="r">IV</th><th class="r">IV rank</th><th class="r">Avg volume</th></tr></thead><tbody>${today || '<tr><td colspan="6" class="dim">none</td></tr>'}</tbody></table></div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>By stock</h2></div><div class="bd" style="display:grid;grid-template-columns:1fr 1fr;gap:16px">${syms(r.bestSyms, 'Best')}${syms(r.worstSyms, 'Worst')}</div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>Trades</h2><span class="dim" style="font-size:13px">the latest ${Math.min(300, r.trades.length)} of ${r.nTrades.toLocaleString('en-US')}</span></div>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Stock</th><th>Sold</th><th>Closed</th><th>Put</th><th class="r">Price</th><th class="r">IV rank</th><th class="r">Delta</th><th class="r">Credit</th><th class="r">Rolls</th><th class="r">Net credit</th><th class="r">Break-even</th><th class="r">Exit</th><th>Why</th><th class="r">Contracts</th><th class="r">P&amp;L</th></tr></thead><tbody>${tr}</tbody></table></div></section>`;
}

document.addEventListener('change', ev => {
  const t = ev.target; if (!t.dataset) return;
  if (t.dataset.ivv) S.iv.cfg[t.dataset.ivv] = ['coll', 'fill', 'from', 'rollMode', 'maType'].includes(t.dataset.ivv) ? t.value : +t.value;
  if (t.dataset.ivv === 'maLen' && S.iv.v && $('#sw-body')) $('#sw-body').innerHTML = ivShell(S.iv.v);
});
document.addEventListener('click', async ev => {
  const el = ev.target.closest('[data-iv],[data-iv-use]'); if (!el || !$('#sw-body')) return;
  const a = el.dataset.iv, I = S.iv;
  try {
    if (el.dataset.ivUse != null) { Object.assign(I.cfg, I.v.opt.board[+el.dataset.ivUse].p); $('#sw-body').innerHTML = ivShell(I.v); toast('Setting applied: run the backtest.'); return; }
    if (a === 'opt' || a === 'optre') { el.disabled = true; await api('/ivcrush/opt', { method: 'POST', body: { cfg: I.cfg, restart: a === 'optre' } }); toast('Optimizer started: it keeps going until you stop it.'); setTimeout(ivLoad, 1500); return; }
    if (a === 'optstop') { el.disabled = true; await api('/ivcrush/opt/stop', { method: 'POST', body: {} }); toast('Stopping at the next batch of stocks (the round in progress is dropped).'); setTimeout(ivLoad, 1500); return; }
    if (a === 'stop') { el.disabled = true; await api('/ivcrush/stop', { method: 'POST', body: {} }); toast('Stopping the backtest at the next batch of stocks.'); setTimeout(ivLoad, 1500); return; }
    if (a === 'data') { el.disabled = true; await api('/ivcrush/data', { method: 'POST', body: {} }); toast('Download started: it runs in the background.'); setTimeout(ivLoad, 1500); return; }
    if (a === 'run') { el.disabled = true; await api('/ivcrush', { method: 'POST', body: { cfg: I.cfg } }); toast('Backtest started: the first run fetches the option prices (can take hours).'); setTimeout(ivLoad, 1500); return; }
    if (a === 'csv') {
      const r = I.v && I.v.res; if (!r) return;
      const rows = [['symbol', 'sold', 'closed', 'expiry', 'strike', 'stock_price', 'iv_rank', 'put_iv', 'delta', 'credit', 'rolls', 'net_credit', 'exit_price', 'why', 'contract', 'legs', 'contracts', 'pnl', 'return_on_collateral', 'days']]
        .concat(r.trades.map(t => [t.sym, t.in, t.out, t.exp, t.K, t.S, t.rank, t.iv0, t.delta, t.credit, t.rolls || 0, t.net ?? t.credit, t.exitPx, '"' + t.why + '"', t.occ, '"' + (t.legs || []).map(l => `${l.day} ${l.exp} ${l.K}P +${l.credit}${l.debit != null ? ' -' + l.debit : ''}`).join(' | ') + '"', t.n, t.pnl, t.ret, t.days]));
      const b = new Blob([rows.map(x => x.join(',')).join('\n')], { type: 'text/csv' });
      const u = URL.createObjectURL(b), l = document.createElement('a'); l.href = u; l.download = 'ivcrush_trades.csv'; l.click(); URL.revokeObjectURL(u);
    }
  } catch (e) { toast(e.message); ivLoad(); }
});
