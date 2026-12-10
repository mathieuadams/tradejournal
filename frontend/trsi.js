// Swing → Triple RSI (Quantified Strategies) on the Nasdaq-100 (point in time) and QQQ itself.
S.tr = S.tr || { cfg: null, v: null };

async function trLoad() {
  const el = $('#sw-body'); if (!el) return;
  let v;
  try { v = await api('/trsi'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  S.tr.v = v; if (!S.tr.cfg) S.tr.cfg = { ...v.cfg };
  if (S.sw.kind !== 'trsi' || !$('#sw-body')) return;
  $('#sw-body').innerHTML = trHtml();
  clearTimeout(trLoad.h); if (v.job && v.job.status === 'running') trLoad.h = setTimeout(trLoad, 4000);
}

const TR_F = [['universe', 'Universe', [['nasdaq100', 'Nasdaq-100 stocks (point in time)'], ['qqq', 'QQQ only']]], ['rsiLen', 'RSI length', 1],
  ['below', 'RSI below', 1], ['falls', 'RSI falling (days in a row)', 1], ['lookback', '… and N days ago', 1], ['was', '… RSI was below', 1],
  ['ma', 'Close above the MA (days, 0 = off)', 10], ['exitAbove', 'Exit: RSI closes above', 1], ['maxHold', 'Max hold (days, 0 = off)', 1],
  ['stopPct', 'Stop % (0 = off)', 0.5], ['from', 'From', 'date'], ['split', 'Train / test split', 'date'], ['cost', 'Cost per side (%)', 0.01]];

function trHtml() {
  const T = S.tr, c = T.cfg, v = T.v || {}, r = v.res, j = v.job || {}, run = j.status === 'running';
  const pc = x => x == null ? '—' : (x * 100).toFixed(1) + '%', pc0 = x => x == null ? '—' : (x * 100).toFixed(0) + '%';
  const f = ([k, lab, st]) => Array.isArray(st)
    ? `<label class="f">${lab}<select data-tr="${k}">${st.map(([o, l]) => `<option value="${o}"${c[k] === o ? ' selected' : ''}>${esc(l)}</option>`).join('')}</select></label>`
    : `<label class="f">${lab}<input data-tr="${k}" type="${st === 'date' ? 'date' : 'number'}" ${typeof st === 'number' ? `step="${st}"` : ''} value="${esc(String(c[k] ?? ''))}" style="width:${st === 'date' ? 140 : 90}px"></label>`;
  let h = `<section class="panel"><div class="hd"><h2>Triple RSI</h2><span class="dim" style="font-size:13px">Quantified Strategies · buy the close when all four are true, sell the close when RSI(5) &gt; 50</span><div class="grow"></div>
      <button class="btn" data-trb="reset">Defaults</button><button class="btn primary" data-trb="run" style="margin-left:6px" ${run ? 'disabled' : ''}>${run ? 'Running…' : 'Run'}</button></div>
    ${run ? `<div class="bd dim">${esc(j.msg || 'Running…')}</div>` : j.status === 'error' ? `<div class="bd loss">${esc(j.msg || '')}</div>` : ''}
    <div class="bd" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">${TR_F.map(f).join('')}</div>
    <div class="bd note">1. RSI(${c.rsiLen}) below ${c.below} · 2. it fell ${c.falls} days in a row · 3. it was below ${c.was} ${c.lookback} days ago · 4. the close is above its ${c.ma}-day MA. Long only, one position per stock, in and out at the close. Nasdaq-100: a stock counts only while it was a member (FMP's list + its changes); prices dividend-adjusted.</div></section>`;
  if (!r) return h + `<div class="panel"><div class="empty">Press Run.</div></div>`;
  const row = (lab, x) => !x || !x.n ? `<tr><td>${lab}</td><td class="r">0</td><td colspan="8"></td></tr>` : `<tr><td>${lab}</td><td class="r">${x.n}</td><td class="r">${pc0(x.win)}</td><td class="r ${cls(x.avg)}">${pc(x.avg)}</td><td class="r">${pc(x.med)}</td><td class="r">${x.pf ?? '—'}</td><td class="r">${x.days}</td><td class="r">${x.perDay == null ? '—' : (x.perDay * 100).toFixed(3) + '%'}</td><td class="r">${x.t ?? '—'}</td><td class="r loss">${pc(x.worst)}</td></tr>`;
  const s = r.stats, q = r.qqq || {};
  h += `<section class="panel"><div class="hd"><h2>Results</h2><span class="dim" style="font-size:13px">${r.cfg.universe === 'qqq' ? 'QQQ' : `${r.n} Nasdaq-100 stocks (current + removed)`} · per trade after ${r.cfg.cost}% a side</span></div><div class="bd" style="overflow:auto">
    <table class="tbl"><thead><tr><th></th><th class="r">Trades</th><th class="r">Win</th><th class="r">Avg</th><th class="r">Median</th><th class="r">PF</th><th class="r">Avg days</th><th class="r">Per day held</th><th class="r">t-stat</th><th class="r">Worst</th></tr></thead><tbody>
    ${row('All', s.all)}${row(`Train (before ${esc(r.cfg.split)})`, s.train)}${row('Test', s.test)}
    ${r.cfg.universe !== 'qqq' && q.stats ? row('<span class="dim">QQQ itself</span>', q.stats.all) + row('<span class="dim">&nbsp;&nbsp;QQQ, test</span>', q.stats.test) : ''}
    ${r.bench ? Object.entries(r.bench.same).map(([k, x]) => row(`<span class="dim">${k} over the same days</span>`, x)).join('') : ''}</tbody></table>
    ${q.equity ? `<div class="note">QQQ all-in, one trade at a time: ×${q.equity.x} (${q.equity.trades} trades, ${q.equity.daysIn} days in the market, max drawdown ${pc(q.equity.mdd)}) vs QQQ bought and held from ${esc(r.cfg.from)}: ×${q.buyHold ?? '—'}.</div>` : ''}
    ${r.bench ? `<div class="note">Trades that beat ${Object.entries(r.bench.beat).map(([k, x]) => `${k} over the same days: ${pc0(x)}`).join(' · ')}</div>` : ''}</div></section>`;
  if (r.bench && typeof sdPnl === 'function') h += sdPnl(r.bench);
  h += `<section class="panel"><div class="hd"><h2>By year</h2></div><div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th>Year</th><th class="r">Trades</th><th class="r">Win</th><th class="r">Avg</th><th class="r">PF</th></tr></thead><tbody>
    ${r.years.map(y => `<tr><td>${y.year}</td><td class="r">${y.n}</td><td class="r">${pc0(y.win)}</td><td class="r ${cls(y.avg)}">${pc(y.avg)}</td><td class="r">${y.pf ?? '—'}</td></tr>`).join('')}</tbody></table></div></section>`;
  h += `<section class="panel"><div class="hd"><h2>Now</h2><span class="dim" style="font-size:13px">RSI(${r.cfg.rsiLen}) under ${r.cfg.below + 10} on the last close · ${r.open.length} open trade(s)</span></div><div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th>Symbol</th><th>Date</th><th class="r">Close</th><th class="r">RSI</th><th class="r">RSI ${r.cfg.lookback}d ago</th><th>Above MA</th><th>Signal</th></tr></thead><tbody>
    ${(r.today || []).map(x => `<tr><td><b>${esc(x.sym)}</b></td><td>${esc(x.date)}</td><td class="r">${x.close}</td><td class="r">${x.rsi}</td><td class="r">${x.rsi3 ?? '—'}</td><td>${x.aboveMa ? '✓' : ''}</td><td>${x.signal ? '<b class="gain">BUY</b>' : ''}</td></tr>`).join('') || '<tr><td colspan="7" class="dim">None</td></tr>'}</tbody></table></div></section>`;
  h += `<section class="panel"><div class="hd"><h2>Trades</h2><span class="dim" style="font-size:13px">last ${Math.min(800, r.trades.length)}</span><div class="grow"></div><button class="btn" data-trb="csv">Export (CSV)</button></div><div class="bd" style="overflow:auto;max-height:520px">
    <table class="tbl"><thead><tr><th>Symbol</th><th>Entry</th><th>Exit</th><th class="r">In</th><th class="r">Out</th><th class="r">RSI in</th><th class="r">Return</th><th class="r">Days</th><th>Why</th></tr></thead><tbody>
    ${r.trades.slice().reverse().map(t => `<tr><td>${esc(t.sym)}</td><td>${esc(t.entry)}</td><td>${esc(t.exit)}</td><td class="r">${t.px}</td><td class="r">${t.xp}</td><td class="r">${t.rsi}</td><td class="r ${cls(t.ret)}">${pc(t.ret)}</td><td class="r">${t.days}</td><td>${t.why === 'target' ? 'RSI exit' : esc(t.why)}</td></tr>`).join('')}</tbody></table></div></section>`;
  return h;
}

document.addEventListener('change', e => {
  const t = e.target; if (!(t.dataset && t.dataset.tr) || !S.tr.cfg) return;
  S.tr.cfg[t.dataset.tr] = t.type === 'number' ? +t.value : t.value;
});
document.addEventListener('click', async e => {
  const b = e.target.closest && e.target.closest('[data-trb]'); if (!b) return;
  const T = S.tr, a = b.dataset.trb;
  try {
    if (a === 'reset') { T.cfg = { ...T.v.default }; $('#sw-body').innerHTML = trHtml(); }
    if (a === 'run') { await api('/trsi', { method: 'POST', body: { cfg: T.cfg } }); trLoad(); }
    if (a === 'csv') {
      const r = T.v && T.v.res; if (!r) return;
      const rows = ['symbol,entry,exit,in,out,rsi_in,return,days,why', ...r.trades.map(t => [t.sym, t.entry, t.exit, t.px, t.xp, t.rsi, t.ret, t.days, t.why].join(','))];
      const u = URL.createObjectURL(new Blob([rows.join('\n')], { type: 'text/csv' }));
      const l = document.createElement('a'); l.href = u; l.download = 'triple_rsi_trades.csv'; l.click(); URL.revokeObjectURL(u);
    }
  } catch (err) { toast(err.message); }
});
