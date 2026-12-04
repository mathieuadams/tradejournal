// Swing → Confidence diagonal: the thinkorswim confidence (candle colors) on the workspace watchlist, and a call diagonal
// (long ~60-delta / ~60 days to expiration, short 20-delta weeklies bought back at 75%) opened on its signal.
S.dg = S.dg || { cfg: null, v: null, ws: null };

async function wsWatchlist() {            // the workspace (same site, /ws) keeps its watchlist in its saved state
  try {
    const t = await Auth.token();
    const r = await fetch('/ws/api/state', { headers: { Authorization: 'Bearer ' + t } });
    if (!r.ok) return null;
    const s = await r.json();
    return (s.watchlist || []).filter(x => !String(x).includes('/'));
  } catch { return null; }
}

async function dgLoad() {
  const el = $('#sw-body'); if (!el) return;
  const D = S.dg;
  let v;
  try { v = await api('/diag'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  D.v = v;
  if (!D.cfg) D.cfg = { ...v.cfg };
  if (D.ws == null) { D.ws = await wsWatchlist() || []; if (!D.cfg.symbols && D.ws.length) D.cfg.symbols = D.ws.join(','); }
  if (S.sw.kind !== 'diag' || !$('#sw-body')) return;
  $('#sw-body').innerHTML = dgHtml();
  if (v.job && v.job.status === 'running') { clearTimeout(dgLoad.h); dgLoad.h = setTimeout(dgLoad, 3000); }
}

const DG_F = [['exit', 'Exit', [['signal', 'Bear FVG / red / no bull FVG (or expiration)'], ['expiry', 'Hold the long to expiration']]], ['from', 'Trades from', null], ['win', 'Signal window (sessions)', 1], ['longDelta', 'Long call delta', 0.05], ['longDte', 'Long: days to expiration', 1], ['longDteMin', '… at least', 1],
  ['shortDelta', 'Short call delta', 0.05], ['shortMinDte', 'Short: weekly at least (days)', 1], ['take', 'Buy the short back at (% earned)', 5], ['ivMult', 'IV × 30-day realized', 0.05],
  ['spread', 'Bid/ask spread (% of price)', 0.5], ['fee', 'Fee per contract ($)', 0.05]];
const DG_COL = { green: '#00b43c', lightgreen: '#90ee90', yellow: '#ffff00', red: '#ff3232', darkred: '#c83232' };

function dgHtml() {
  const D = S.dg, c = D.cfg, v = D.v || {}, r = v.res, j = v.job || {}, run = j.status === 'running';
  const pc = x => x == null ? '—' : (x * 100).toFixed(1) + '%', m = x => x == null ? '—' : money(x, false);
  const field = ([k, lab, st]) => Array.isArray(st)
    ? `<label class="f">${lab}<select data-dg="${k}">${st.map(([v, l]) => `<option value="${v}" ${c[k] === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label>`
    : `<label class="f">${lab}<input data-dg="${k}" ${st == null ? 'type="date"' : `type="number" step="${st}"`} value="${esc(String(c[k] ?? ''))}" style="width:110px"></label>`;
  let h = `<section class="panel"><div class="hd"><h2>Confidence diagonal</h2><span class="dim" style="font-size:13px">thinkorswim confidence signal → long call + weekly short calls</span><div class="grow"></div>
      <button class="btn" data-dgb="ws">Use the workspace watchlist${D.ws && D.ws.length ? ` (${D.ws.length})` : ''}</button>
      <button class="btn" data-dgb="reset" style="margin-left:6px">Defaults</button>
      <button class="btn primary" data-dgb="run" style="margin-left:6px" ${run ? 'disabled' : ''}>${run ? 'Running…' : 'Run'}</button></div>
    ${run ? `<div class="bd dim">${esc(j.msg || 'Running…')}</div>` : j.status === 'error' ? `<div class="bd loss">${esc(j.msg || '')}</div>` : ''}
    <div class="bd"><label class="f" style="width:100%">Symbols<input data-dg="symbols" value="${esc(c.symbols || '')}" style="width:100%" placeholder="AAPL,NVDA,…"></label></div>
    <div class="bd" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end;padding-top:4px">${DG_F.map(field).join('')}</div>
    <div class="bd note">Entry at a daily close when: the candles turned from red to green / yellow, and a bearish FVG was cancelled with a bullish FVG active, both within the window, and the close is above the 21 EMA.
      ${c.exit === 'signal' ? 'Needs a bullish FVG active and no bearish one. Everything is closed at the first close with a bearish FVG, red candles or no bullish FVG (else the long runs to expiration)' : 'Long call held to expiration'}; a 20-delta call is sold on the closest weekly and bought back at ${c.take}% earned (else it expires), then the next weekly. One trade at a time per symbol, 1 contract. Black-Scholes prices (IV = realized × the multiplier).</div></section>`;
  if (!r) return h + `<div class="panel"><div class="empty">Press Run.</div></div>`;
  const s = r.stats || {};
  h += `<section class="panel"><div class="hd"><h2>Today</h2><span class="dim" style="font-size:13px">${esc(r.at.slice(0, 16).replace('T', ' '))}</span></div><div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th>Symbol</th><th>Signal</th><th class="r">Close</th><th class="r">Conf</th><th>Color</th><th>> 21 EMA</th><th>Red → green</th><th>Bear FVG → bull</th><th>Bull FVG</th><th>Bear FVG</th><th>Last signal</th><th>Exit now</th><th>Open trade</th></tr></thead><tbody>
    ${r.today.map(x => `<tr><td><b>${esc(x.sym)}</b> <span class="dim">${esc(x.sector)}</span></td><td>${x.signal ? '<span class="pill ok">ENTER</span>' : ''}</td><td class="r">${x.c.toFixed(2)}</td><td class="r ${cls(x.conf)}">${x.conf}</td>
      <td><span style="display:inline-block;width:10px;height:10px;border-radius:2px;background:${DG_COL[x.color]}"></span> ${x.color}</td><td>${x.aboveEma ? '✓' : ''}</td><td>${x.colorFlip ? '✓' : ''}</td><td>${x.fvgFlip ? '✓' : ''}</td>
      <td>${x.bull ? x.bull.map(n => n.toFixed(2)).join('–') : ''}</td><td>${x.bear ? x.bear.map(n => n.toFixed(2)).join('–') : ''}</td><td>${esc(x.lastSignal || '')}</td><td>${x.exitNow ? '<span class="loss">yes</span>' : ''}</td>
      <td>${x.open ? `${x.open.K} C ${esc(x.open.exp)} · ${m(x.open.pnl)}${x.open.shortNow ? ` · short ${x.open.shortNow.K} C ${esc(x.open.shortNow.exp)}` : ''}` : ''}</td></tr>`).join('')}</tbody></table>
    ${r.missing && r.missing.length ? `<div class="note">No prices for: ${esc(r.missing.join(', '))}</div>` : ''}</div></section>`;
  h += `<section class="panel"><div class="hd"><h2>Backtest</h2><span class="dim" style="font-size:13px">closed trades, 1 contract each</span></div><div class="bd"><div class="kv">
    <div><div class="k">Trades</div><div class="v">${s.n || 0}</div></div><div><div class="k">Win rate</div><div class="v">${pc(s.win)}</div></div><div><div class="k">P/L</div><div class="v ${cls(s.pnl)}">${m(s.pnl)}</div></div>
    <div><div class="k">Avg return on the debit</div><div class="v ${cls(s.avgRet)}">${pc(s.avgRet)}</div></div><div><div class="k">Profit factor</div><div class="v">${s.pf ?? '—'}</div></div><div><div class="k">Avg days</div><div class="v">${s.avgDays ?? '—'}</div></div>
    <div><div class="k">Long calls P/L</div><div class="v ${cls(s.longPl)}">${m(s.longPl)}</div></div><div><div class="k">Short calls net</div><div class="v ${cls(s.shortNet)}">${m(s.shortNet)}</div></div><div><div class="k">Shorts sold · kept ≥ target or expired</div><div class="v">${s.shorts ?? 0} · ${pc(s.takeRate)}</div></div></div>
    ${r.curve.length > 1 ? `<div style="margin-top:12px">${dgCurve(r.curve)}</div>` : ''}</div></section>`;
  h += `<section class="panel"><div class="hd"><h2>By symbol</h2></div><div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th>Symbol</th><th class="r">Trades</th><th class="r">Win</th><th class="r">P/L</th><th class="r">Avg return</th><th class="r">PF</th><th class="r">Open</th></tr></thead><tbody>
    ${r.bySym.map(x => `<tr><td>${esc(x.sym)}</td><td class="r">${x.n}</td><td class="r">${pc(x.win)}</td><td class="r ${cls(x.pnl)}">${m(x.pnl)}</td><td class="r ${cls(x.avgRet)}">${pc(x.avgRet)}</td><td class="r">${x.pf ?? '—'}</td><td class="r">${x.open || ''}</td></tr>`).join('')}</tbody></table></div></section>`;
  h += `<section class="panel"><div class="hd"><h2>By year</h2></div><div class="bd"><table class="tbl"><thead><tr><th>Year</th><th class="r">Trades</th><th class="r">Win</th><th class="r">P/L</th></tr></thead><tbody>
    ${r.years.map(y => `<tr><td>${y.year}</td><td class="r">${y.n}</td><td class="r">${pc(y.w / y.n)}</td><td class="r ${cls(y.pnl)}">${m(y.pnl)}</td></tr>`).join('')}</tbody></table></div></section>`;
  h += `<section class="panel"><div class="hd"><h2>Trades</h2><div class="grow"></div><button class="btn" data-dgb="csv">Export (CSV)</button></div><div class="bd" style="overflow:auto;max-height:520px"><table class="tbl"><thead><tr><th>Symbol</th><th>Entry</th><th>Exit</th><th class="r">Stock</th><th>Long call</th><th class="r">Debit</th><th class="r">Long at end</th><th class="r">Shorts</th><th class="r">Shorts net</th><th class="r">P/L</th><th class="r">Return</th><th>Why out</th></tr></thead><tbody>
    ${r.trades.slice().reverse().map(t => `<tr><td>${esc(t.sym)}${t.open ? ' <span class="pill warn">open</span>' : ''}</td><td>${esc(t.entry)}</td><td>${esc(t.exit)}</td><td class="r">${t.S0} → ${t.S1}</td><td>${t.K} C ${esc(t.exp)}</td><td class="r">${t.debit.toFixed(2)}</td><td class="r">${t.longEnd.toFixed(2)}</td>
      <td class="r">${t.shorts} (${t.won} kept)</td><td class="r ${cls(t.shortNet)}">${t.shortNet.toFixed(2)}</td><td class="r ${cls(t.pnl)}">${m(t.pnl)}</td><td class="r ${cls(t.ret)}">${pc(t.ret)}</td><td>${esc(t.why || '')}</td></tr>`).join('')}</tbody></table></div></section>`;
  return h;
}

function dgCurve(cv) {
  const W = 900, H = 160, ys = cv.map(x => x[1]), lo = Math.min(0, ...ys), hi = Math.max(0, ...ys), sy = y => H - 6 - (y - lo) / ((hi - lo) || 1) * (H - 12);
  const pts = cv.map((x, i) => `${(i / (cv.length - 1) * W).toFixed(1)},${sy(x[1]).toFixed(1)}`).join(' ');
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:${H}px"><line x1="0" x2="${W}" y1="${sy(0)}" y2="${sy(0)}" stroke="#555" stroke-dasharray="3 3"/><polyline fill="none" stroke="#2962ff" stroke-width="2" points="${pts}"/></svg>
    <div class="dim" style="font-size:12px;display:flex;justify-content:space-between"><span>${esc(cv[0][0])}</span><span>cumulative P/L (closed trades)</span><span>${esc(cv[cv.length - 1][0])}</span></div>`;
}

document.addEventListener('change', e => {
  const k = e.target.dataset && e.target.dataset.dg; if (!k || !S.dg.cfg) return;
  S.dg.cfg[k] = e.target.type === 'number' ? +e.target.value : e.target.value; if (k === 'exit') $('#sw-body').innerHTML = dgHtml();
});
document.addEventListener('click', async e => {
  const b = e.target.closest && e.target.closest('[data-dgb]'); if (!b) return;
  const D = S.dg, a = b.dataset.dgb;
  if (a === 'reset') { D.cfg = { ...D.v.default, symbols: D.cfg.symbols }; $('#sw-body').innerHTML = dgHtml(); }
  if (a === 'ws') { D.ws = await wsWatchlist(); if (!D.ws) return toast('Couldn’t read the workspace watchlist (open the workspace once).'); D.cfg.symbols = D.ws.join(','); $('#sw-body').innerHTML = dgHtml(); }
  if (a === 'run') { try { await api('/diag', { method: 'POST', body: { cfg: D.cfg } }); dgLoad(); } catch (err) { toast(err.message); } }
  if (a === 'csv') {
    const r = D.v && D.v.res; if (!r) return;
    const rows = ['symbol,entry,exit,open,stock_in,stock_out,long_strike,long_exp,debit,long_end,shorts,shorts_kept,shorts_net,pnl,return,why',
      ...r.trades.map(t => [t.sym, t.entry, t.exit, t.open, t.S0, t.S1, t.K, t.exp, t.debit, t.longEnd, t.shorts, t.won, t.shortNet, t.pnl, t.ret, t.why || ''].join(','))];
    const u = URL.createObjectURL(new Blob([rows.join('\n')], { type: 'text/csv' }));
    const l = document.createElement('a'); l.href = u; l.download = 'confidence_diagonal.csv'; l.click(); URL.revokeObjectURL(u);
  }
});
