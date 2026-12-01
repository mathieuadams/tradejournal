// Swing → QQQ income (QQQI style): hold QQQ, sell calls on part of it (monthly expiry ~45 days out), vs QQQ buy-and-hold.
S.qi = S.qi || { cfg: null, r: null, busy: false };
const qm = v => money(v, false);

async function qiLoad() {
  const el = $('#sw-body'); if (!el) return;
  const Q = S.qi;
  if (!Q.cfg) {
    try { const v = await api('/qqqi'); Q.cfg = { ...v.cfg }; Q.r = v.res; } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  }
  el.innerHTML = qiHtml();
}

const QI_F = [
  ['start', 'Starting account ($)', 1000], ['from', 'From (date)', null], ['cover', 'Calls on (% of the account)', 5],
  ['otm1', 'Tranche 1: % out of the money', 0.5], ['otm2', 'Tranche 2: % out of the money', 0.5], ['w1', 'Tranche 1 share (%)', 5],
  ['dte', 'Expiry: days out (monthly)', 1], ['dteMin', 'At least (days)', 1], ['rollDte', 'Roll at days left (0 = hold to expiry)', 1],
  ['take', 'Buy back at % of premium kept (0 = off)', 5], ['testPct', 'Roll when price is % above strike (0 = off)', 0.5],
  ['dist', 'Distribution (% a year, 0 = reinvest)', 0.5], ['ivMult', 'Volatility × (VXN)', 0.05], ['skew', 'Skew (vol points per 1% OTM)', 0.1],
  ['spread', 'Fill (% from the model price)', 0.5]];

function qiHtml() {
  const Q = S.qi, c = Q.cfg || {}, r = Q.r;
  const inp = ([k, lab, step]) => `<label class="f">${lab}<input data-qi="${k}" ${k === 'from' ? 'type="date"' : `type="number" step="${step}"`} value="${esc(String(c[k] ?? ''))}" style="width:120px"></label>`;
  const form = `<section class="panel"><div class="hd"><h2>QQQ income (QQQI style)</h2><span class="dim" style="font-size:13px">hold the Nasdaq-100, sell calls on part of it every month · vs QQQ buy-and-hold</span><div class="grow"></div>
      <label class="dim" style="font-size:13px;margin-right:10px"><input type="checkbox" data-qi="whole" ${c.whole ? 'checked' : ''}> Whole contracts</label>
      <button class="btn" data-qib="reset">Defaults (from the holdings)</button><button class="btn primary" data-qib="run" style="margin-left:6px">${Q.busy ? 'Running…' : 'Run'}</button>${r ? '<button class="btn" data-qib="csv" style="margin-left:6px">Export (CSV)</button>' : ''}</div>
    <div class="bd" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">${QI_F.map(inp).join('')}</div>
    <p class="note" style="padding:0 16px 12px">From QQQI's holdings (Dec 1 2026): the Nasdaq-100 stocks at index weights, and short NDX calls of the <b>monthly expiry about 45 days out</b> (Jan 15 2027), <b>two strikes a few % out of the money</b>, 1,350 contracts each — about <b>half</b> of the $14.7B fund. Here with QQQ: QQQ shares (dividends included) and QQQ calls priced with Black-Scholes at the Nasdaq-100 volatility index (VXN) less a skew for out-of-the-money strikes; cash-settled at expiry like NDX. A model, not real option prices: check the premiums against a live chain before trading.</p></section>`;
  if (!r) return form;
  const pc = (x, k = 1) => x == null ? '—' : (x * 100).toFixed(k) + '%', usd = x => x == null ? '—' : qm(x);
  const st = r.stats;
  const row = (lab, s) => `<tr><td>${lab}</td><td class="r">${usd(s.end)}</td><td class="r">${pc(s.total)}</td><td class="r">${pc(s.cagr, 2)}</td><td class="r">${pc(s.vol)}</td><td class="r loss">${pc(s.maxDD)}</td><td class="r">${s.sharpe ?? '—'}</td></tr>`;
  const W = 1100, H = 300, P = 50, cv = r.curve, lo = Math.min(...cv.map(x => Math.min(x[1], x[3]))), hi = Math.max(...cv.map(x => Math.max(x[2], x[3])));
  const X = i => P + i / (cv.length - 1) * (W - P - 10), Y = v => 10 + (Math.log(hi) - Math.log(v)) / (Math.log(hi) - Math.log(lo) || 1) * (H - 40);
  const line = (k, col, dash) => `<polyline fill="none" stroke="${col}" stroke-width="1.6" ${dash ? 'stroke-dasharray="4 3"' : ''} points="${cv.map((e, i) => X(i).toFixed(1) + ',' + Y(e[k]).toFixed(1)).join(' ')}"/>`;
  const yt = [lo, Math.sqrt(lo * hi), hi].map(v => `<text x="4" y="${Y(v) + 4}" font-size="11" fill="var(--muted)">${qm(v)}</text>`).join('');
  const xt = [0, Math.floor(cv.length / 2), cv.length - 1].map(i => `<text x="${X(i)}" y="${H - 8}" font-size="11" fill="var(--muted)" text-anchor="middle">${cv[i][0]}</text>`).join('');
  const chart = `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto">${yt}${xt}${line(3, '#94a3b8', 1)}${r.distPaid ? line(1, '#f59e0b') : ''}${line(2, '#22c55e')}</svg>
    <div class="dim" style="font-size:12px;padding:0 16px 10px"><span style="color:#22c55e">━</span> the strategy (total, distributions added back) · ${r.distPaid ? '<span style="color:#f59e0b">━</span> the account after distributions · ' : ''}<span style="color:#94a3b8">╌</span> QQQ buy-and-hold · log scale</div>`;
  const t = r.today, cl = r.calls, cap = r.capture;
  const todayHtml = `<section class="panel" style="margin-top:12px"><div class="hd"><h2>Today with ${qm(r.cfg.start)}</h2><span class="dim" style="font-size:13px">QQQ ${t.S} on ${esc(t.date)} · VXN ${pc(t.vol)}</span></div>
    <div class="bd">Hold <b>${t.shares}</b> QQQ shares. Sell calls expiring <b>${esc(t.exp)}</b> (${t.dte} days):</div>
    <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Strike</th><th class="r">Out of the money</th><th class="r">Contracts (exact)</th><th class="r">Whole contracts</th><th class="r">Model price</th><th class="r">Vol used</th><th class="r">Premium (exact)</th></tr></thead><tbody>
      ${t.legs.map(l => `<tr><td class="mono">${l.K}</td><td class="r">${pc(l.otm)}</td><td class="r">${l.n}</td><td class="r"><b>${l.whole}</b></td><td class="r">$${l.px.toFixed(2)}</td><td class="r">${pc(l.iv)}</td><td class="r">${qm(l.premium)}</td></tr>`).join('')}</tbody></table></div>
    <div class="bd dim">Premium about ${qm(t.premium)} for the cycle — about ${pc(t.yieldPerYear)} a year on the account at this volatility. With ${qm(r.cfg.start)} one QQQ contract covers ${qm(t.S * 100)}, so whole contracts make the coverage lumpy.</div></section>`;
  const yrs = `<section class="panel" style="margin-top:12px"><div class="hd"><h2>By year</h2></div><div class="tbl-wrap"><table class="tbl"><thead><tr><th>Year</th><th class="r">Strategy (total)</th><th class="r">QQQ</th><th class="r">Difference</th><th class="r">Net option income</th><th class="r">… of the account</th></tr></thead><tbody>
    ${r.years.map(y => `<tr><td>${y.year}</td><td class="r ${cls(y.total)}">${pc(y.total)}</td><td class="r ${cls(y.qqq)}">${pc(y.qqq)}</td><td class="r ${cls(y.total - y.qqq)}">${pc(y.total - y.qqq)}</td><td class="r ${cls(y.income)}">${money(y.income)}</td><td class="r">${pc(y.incomePct)}</td></tr>`).join('')}</tbody></table></div></section>`;
  const trd = `<section class="panel" style="margin-top:12px"><div class="hd"><h2>Calls written</h2><span class="dim" style="font-size:13px">the last ${r.trades.length}, newest first</span></div><details style="padding:0 16px 10px"><summary class="dim">show</summary><div class="tbl-wrap"><table class="tbl"><thead><tr><th>Sold</th><th>Expiry</th><th class="r">Strike</th><th class="r">QQQ then</th><th class="r">Contracts</th><th class="r">Premium</th><th>Closed</th><th class="r">QQQ then</th><th class="r">Paid</th><th class="r">P/L</th><th>Why</th></tr></thead><tbody>
    ${r.trades.map(x => `<tr><td class="mono">${esc(x.open)}</td><td class="mono">${esc(x.exp)}</td><td class="r">${x.K}</td><td class="r">${x.S0}</td><td class="r">${x.n}</td><td class="r">$${x.prem.toFixed(2)}</td><td class="mono">${esc(x.close)}</td><td class="r">${x.S1}</td><td class="r">$${x.paid.toFixed(2)}</td><td class="r ${cls(x.pl)}">${money(x.pl)}</td><td>${esc(x.why)}</td></tr>`).join('')}</tbody></table></div></details></section>`;
  return form + `<section class="panel" style="margin-top:12px"><div class="hd"><h2>Result</h2><span class="dim" style="font-size:13px">${esc(r.from)} → ${esc(r.to)} · prices: ${esc(r.priceSrc)} · volatility: ${esc(r.volSrc)}</span></div>
    <div class="tbl-wrap"><table class="tbl"><thead><tr><th></th><th class="r">End value</th><th class="r">Total return</th><th class="r">Per year</th><th class="r">Volatility</th><th class="r">Max drawdown</th><th class="r">Sharpe</th></tr></thead><tbody>
      ${row('<b>Strategy (total)</b>', st.total)}${r.distPaid ? row('Account after distributions', st.account) : ''}${row('QQQ buy-and-hold', st.qqq)}</tbody></table></div>
    <div class="bd">${cl.n} call cycles · ${cl.expiredWorthless} expired worthless · net option P/L <span class="${cls(cl.pl)}">${money(cl.pl)}</span> (premium ${qm(cl.premium)}, paid back ${qm(cl.paid)}) · monthly capture vs QQQ: <b>${cap.up == null ? '—' : Math.round(cap.up * 100) + '%'}</b> of the up months, <b>${cap.down == null ? '—' : Math.round(cap.down * 100) + '%'}</b> of the down months${r.distPaid ? ` · distributions paid ${qm(r.distPaid)}` : ''}</div>
    ${chart}</section>` + todayHtml + yrs + trd;
}

function qiCsv() {
  const r = S.qi.r; if (!r) return;
  const q = v => v == null ? '' : /[",\n]/.test(String(v)) ? `"${String(v).replace(/"/g, '""')}"` : String(v);
  const L = ['# QQQ income (QQQI style)', Object.keys(r.cfg).join(','), Object.values(r.cfg).map(q).join(','), '',
    '# Result', 'line,end,total,cagr,vol,maxDD,sharpe', ...Object.entries(r.stats).map(([k, s]) => [k, s.end, s.total, s.cagr, s.vol, s.maxDD, s.sharpe].map(q).join(',')), '',
    '# By year', 'year,strategy_total,qqq,option_income,option_income_pct', ...r.years.map(y => [y.year, y.total, y.qqq, y.income, y.incomePct].map(q).join(',')), '',
    '# Calls (newest first)', 'sold,expiry,strike,qqq_then,contracts,premium,closed,qqq_then,paid,pl,why', ...r.trades.map(x => [x.open, x.exp, x.K, x.S0, x.n, x.prem, x.close, x.S1, x.paid, x.pl, x.why].map(q).join(',')), '',
    '# Daily (sampled)', 'date,account,total,qqq', ...r.curve.map(x => x.map(q).join(','))];
  const a = document.createElement('a'); a.href = URL.createObjectURL(new Blob([L.join('\n')], { type: 'text/csv' })); a.download = `qqq_income_${r.to}.csv`; a.click();
}

document.addEventListener('change', e => {
  const k = e.target.dataset && e.target.dataset.qi; if (!k || !S.qi.cfg) return;
  S.qi.cfg[k] = k === 'whole' ? (e.target.checked ? 1 : 0) : k === 'from' ? e.target.value : +e.target.value;
});
document.addEventListener('click', async e => {
  const b = e.target.closest && e.target.closest('[data-qib]'); if (!b) return;
  const Q = S.qi;
  if (b.dataset.qib === 'csv') return qiCsv();
  if (b.dataset.qib === 'reset') { const v = await api('/qqqi'); Q.cfg = { ...v.default }; $('#sw-body').innerHTML = qiHtml(); return; }
  if (b.dataset.qib === 'run') {
    Q.busy = true; b.textContent = 'Running…'; b.disabled = true;
    try { Q.r = await api('/qqqi', { method: 'POST', body: { cfg: Q.cfg } }); Q.cfg = { ...Q.r.cfg }; }
    catch (err) { toast(err.message); }
    finally { Q.busy = false; if (S.sw.kind === 'qqqi' && $('#sw-body')) $('#sw-body').innerHTML = qiHtml(); }
  }
});
