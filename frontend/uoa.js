// Swing → Unusual options: Unusual Whales' unusual screener day by day, what "unusual" means for each stock (a z-score
// of ask-side premium against its own days), and what the stock did 1 / 5 / 10 / 20 sessions after.
S.uo = S.uo || { cfg: null, from: '2023-01-01', mode: 'list', sort: 'prem', q: '', exit: 'hold' };

async function uoLoad() {
  const el = $('#sw-body'); if (!el) return;
  let r;
  try { r = await api('/uoa'); S.uo.rv = await api('/uoa/rev'); S.uo.mv = await api('/uoa/mine'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  S.uo.v = r;
  if (!S.uo.rcfg) S.uo.rcfg = { ...S.uo.rv.cfg };
  if (!S.uo.mcfg) S.uo.mcfg = { ...S.uo.mv.cfg };
  if (S.uo.mode === 'list' && !S.uo.list) { try { S.uo.list = await api('/uoa/list'); } catch (e) { S.uo.list = { rows: [], days: [], err: e.message }; } }
  if (!S.uo.cfg) S.uo.cfg = { ...r.cfg };
  if (S.sw.kind !== 'uoa' || !$('#sw-body')) return;
  $('#sw-body').innerHTML = uoShell(r);
  clearTimeout(uoLoad.h);
  const rj = S.uo.rv && S.uo.rv.job, mj = S.uo.mv && S.uo.mv.job, on = x => x && x.status === 'running' && !x.stale;
  if (on(r.job) || on(rj) || on(mj)) uoLoad.h = setTimeout(() => S.sw.kind === 'uoa' && uoLoad(), 5000);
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
      <label class="f">View<select data-uomode>${[['list', 'List — every unusual contract, no filter'], ['study', 'Studies']].map(([v, t]) => `<option value="${v}"${S.uo.mode === v ? ' selected' : ''}>${t}</option>`).join('')}</select></label>
      ${S.uo.mode === 'list' ? uoListHtml() : `
      <label class="f">Study${sel('mode', [['mine', 'Edge finder (search the measures, check honestly)'], ['flow', 'Stock flow (z-score vs its own days)'], ['jump', 'Jump bets (far out of the money, about to expire)'], ['rev', 'Before the jumps (work backward)']])}</label>
      ${c.mode === 'mine' ? uoMineForm() : c.mode === 'rev' ? uoRevForm() : `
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
    <div style="margin-top:12px">${r.res ? (r.res.mode === 'jump' ? uoJumpHtml(r.res) : uoResHtml(r.res)) : ''}</div>`}`}`}`;
}

function uoListHtml() {
  const L = S.uo.list || { rows: [], days: [] }, U = S.uo;
  const pc = (x, k = 0) => x == null ? '—' : (x * 100).toFixed(k) + '%';
  const k = x => x == null ? '—' : Math.abs(x) >= 1e6 ? '$' + (x / 1e6).toFixed(2) + 'M' : '$' + Math.round(x / 1e3) + 'k';
  const q = (U.q || '').trim().toUpperCase();
  const rows = L.rows.filter(x => !q || x.sym.startsWith(q)).sort((a, b) => (b[U.sort] ?? -1e18) - (a[U.sort] ?? -1e18));
  const th = (key, lab) => `<th class="r" style="cursor:pointer" data-uosort="${key}">${lab}${U.sort === key ? ' ▾' : ''}</th>`;
  const body = rows.slice(0, 2000).map(x => `<tr><td><b>${esc(x.sym)}</b></td><td class="${x.type === 'call' ? 'gain' : 'loss'}">${x.type === 'call' ? 'Call' : 'Put'}</td><td class="mono">${esc(x.exp)}</td><td class="r">${x.K}</td>
    <td class="r">${x.S != null ? '$' + x.S.toFixed(2) : '—'}</td><td class="r">${x.dte ?? '—'}</td><td class="r">${pc(x.otm, 1)}</td><td class="r">${x.vol.toLocaleString('en-US')}</td><td class="r">${x.oi.toLocaleString('en-US')}</td>
    <td class="r">${x.volOi ?? '∞'}</td><td class="r"><b>${k(x.prem)}</b></td><td class="r">${x.px != null ? '$' + x.px.toFixed(2) : '—'}</td><td class="r">${pc(x.ask)}</td><td class="r">${pc(x.sweep)}</td><td class="r">${pc(x.multi)}</td><td class="mono">${esc(x.er || '')}</td></tr>`).join('');
  return `<label class="f">Day<select data-uoday>${L.days.map(d => `<option${d === L.day ? ' selected' : ''}>${d}</option>`).join('')}</select></label>
      <label class="f">Ticker<input data-uoq value="${esc(U.q || '')}" placeholder="all" style="width:90px"></label>
      <button class="btn" data-uo="today">Refresh the latest day</button>
      <span class="dim" style="font-size:13px">${L.err ? esc(L.err) : `${rows.length.toLocaleString('en-US')} contracts on ${esc(L.day || '—')} · ${L.rows.filter(x => x.type === 'call').length} calls · ${L.rows.filter(x => x.type === 'put').length} puts`}</span></div>
    <p class="note" style="padding:0 16px 10px">Every contract Unusual Whales flagged that day (their unusual preset: volume > open interest, out of the money, 60 days or less, ask-side ≥ 50%, premium ≥ $10k, volume ≥ 200), as it came — no filter of ours. Click a column to sort. Ask / sweep / multi-leg = share of the contract's volume.</p></section>
    <section class="panel" style="margin-top:12px"><div class="tbl-wrap"><table class="tbl"><thead><tr><th>Stock</th><th>Type</th><th>Expiry</th><th class="r">Strike</th>
      ${th('S', 'Price')}${th('dte', 'Days')}${th('otm', 'OTM')}${th('vol', 'Volume')}${th('oi', 'Open int.')}${th('volOi', 'Vol ÷ OI')}${th('prem', 'Premium')}${th('px', 'Avg fill')}${th('ask', 'Ask')}${th('sweep', 'Sweep')}${th('multi', 'Multi-leg')}<th>Earnings</th></tr></thead>
      <tbody>${body || '<tr><td colspan="16" class="dim">no data for this day — download first (Data above)</td></tr>'}</tbody></table></div></section>`;
}

function uoMineForm() {
  const c = S.uo.mcfg, mv = S.uo.mv || {}, j = mv.job || {}, run = j.status === 'running' && !j.stale;
  const sel = (key, opts) => `<select data-uom="${key}">${opts.map(([v, t]) => `<option value="${v}"${String(c[key]) === String(v) ? ' selected' : ''}>${t}</option>`).join('')}</select>`;
  const num = (key, step, w = 90) => `<input type="number" step="${step}" data-uom="${key}" value="${c[key]}" style="width:${w}px">`;
  return `<label class="f">Side${sel('side', [['call', 'Calls'], ['put', 'Puts']])}</label>
      <label class="f">Outcome${sel('outcome', [['x5', 'Stock − SPY, 5 sessions'], ['x10', 'Stock − SPY, 10 sessions'], ['x20', 'Stock − SPY, 20 sessions'], ['opt', 'The option, held to expiry']])}</label>
      <label class="f">Min stock-days per rule${num('minN', 10)}</label><label class="f">Chance checks${num('shuffles', 1)}</label><label class="f">Cap per $1 (option)${num('cap', 1)}</label>
      <label class="f">From<input type="date" data-uom="from" value="${esc(c.from)}"></label>
      <button class="btn primary" data-uo="mine" ${run ? 'disabled' : ''}>Search</button></div>
    ${j.status === 'error' ? `<div class="bd loss">Last run failed: ${esc(j.msg || '')}</div>` : j.msg ? `<div class="bd dim">${esc(j.msg)}</div>` : ''}
    <p class="note" style="padding:0 16px 14px"><b>Edge finder</b>: every contract of the screen (one side) with 16 measures known that day — how far out of the money (% and std devs), days to expiry, fill, premium, contracts, volume ÷ open interest, ask / sweep / multi-leg shares, share of the stock's options volume, other flagged contracts that day, days to earnings, the stock's last 5 and 20 sessions, SPY's last 20 — and the outcome. On the <b>train days only</b>, each measure is cut in fifths and every range (bottom, bottom two, middle, top two, top) is tried alone and in pairs: ~3,000 rules. Each rule is scored by how much it beats the average contract (t-stat counting each stock-day once). <b>Two honest checks</b>: the test days, never used to choose; and the same search on outcomes shuffled between stock-days — the best t found there is what chance alone gives with this many rules. Worth a look: train t well above chance <i>and</i> test t ≥ 2.</p></section>
    <div style="margin-top:12px">${mv.res ? uoMineHtml(mv.res) : ''}</div>`;
}

function uoMineHtml(r) {
  const pc = (x, k = 2) => x == null ? '—' : (x * 100).toFixed(k) + '%';
  const val = x => x == null ? '—' : r.cfg.outcome === 'opt' ? (x >= 0 ? '+' : '') + x.toFixed(2) + ' per $1' : pc(x);
  const fx = v => Math.abs(v) >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : Math.abs(v) >= 1e3 ? (v / 1e3).toFixed(0) + 'k' : Math.abs(v) >= 10 ? v.toFixed(0) : Math.abs(v) >= 1 ? v.toFixed(2) : v.toFixed(3);
  const RG = { 'bottom fifth': [0, 0], 'bottom two fifths': [0, 1], 'middle': [1, 3], 'top two fifths': [3, 4], 'top fifth': [4, 4] };
  const cond = ([k, lab]) => { const cut = r.cuts[k], [lo, hi] = RG[lab]; const a = lo > 0 ? fx(cut[lo - 1]) : null, b = hi < 4 ? fx(cut[hi]) : null;
    return `${esc(r.labels[k])} <span class="dim">${a && b ? `${a} … ${b}` : a ? `> ${a}` : `≤ ${b}`}</span>`; };
  const ch = r.chance.filter(x => x != null), best = ch.length ? Math.max(...ch) : null;
  const st = s => !s || !s.n ? '<td class="r dim" colspan="4">—</td>' : `<td class="r">${s.n.toLocaleString('en-US')}</td><td class="r ${cls(s.avg)}">${val(s.avg)}</td><td class="r">${pc(s.win, 0)}</td><td class="r">${s.t ?? '—'}</td>`;
  const rows = r.rules.map((x, i) => { const ok = best != null && x.tVsAll > best && (x.testVsAll || 0) >= 2;
    return `<tr${ok ? ' style="background:rgba(34,197,94,.08)"' : ''}><td>${i + 1}</td><td style="font-size:12px;line-height:1.5">${x.rule.map(cond).join('<br>+ ')}</td>${st(x.train)}<td class="r"><b>${x.tVsAll}</b></td>${st(x.test)}<td class="r ${(x.testVsAll || 0) >= 2 ? 'gain' : ''}"><b>${x.testVsAll ?? '—'}</b></td><td>${ok ? '✓ above chance, holds on test' : ''}</td></tr>`; }).join('');
  const b = r.base;
  return `<section class="panel"><div class="hd"><h2>Edge finder · ${r.cfg.side === 'put' ? 'puts' : 'calls'} · ${esc(r.outLabel)}</h2><button class="btn sm" data-uo="minecsv" style="margin-left:8px">Export for review (CSV)</button><span class="dim" style="font-size:13px">${r.contracts.toLocaleString('en-US')} contracts · ${esc(r.from)} → ${esc(r.to)} · test from ${esc(r.split)} · ${r.rulesTried.toLocaleString('en-US')} rules tried · ${esc((r.at || '').slice(0, 16).replace('T', ' '))}</span></div>
      <div class="bd">Every contract: train ${val(b.train.avg)} (t ${b.train.t ?? '—'}, ${b.train.n.toLocaleString('en-US')} stock-days) · test ${val(b.test.avg)} (t ${b.test.t ?? '—'}). <b>Chance:</b> the best rule on shuffled outcomes reached t ${ch.length ? ch.join(' / ') : '—'} — a rule's "t vs all" must clear ${best != null ? best : 'that'} to mean anything.</div>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th>#</th><th>Rule (ranges from the train days)</th><th class="r">Train stock-days</th><th class="r">Avg</th><th class="r">Win</th><th class="r">t</th><th class="r">t vs all</th><th class="r">Test stock-days</th><th class="r">Avg</th><th class="r">Win</th><th class="r">t</th><th class="r">t vs all</th><th></th></tr></thead><tbody>${rows}</tbody></table></div></section>`;
}

function uoRevForm() {
  const c = S.uo.rcfg, rv = S.uo.rv || {}, j = rv.job || {}, run = j.status === 'running' && !j.stale;
  const sel = (key, opts) => `<select data-uor="${key}">${opts.map(([v, t]) => `<option value="${v}"${String(c[key]) === String(v) ? ' selected' : ''}>${t}</option>`).join('')}</select>`;
  const num = (key, step, w = 90) => `<input type="number" step="${step}" data-uor="${key}" value="${c[key]}" style="width:${w}px">`;
  return `<label class="f">Jump side${sel('side', [['call', 'Up (calls before)'], ['put', 'Down (puts before)']])}</label>
      <label class="f">Jump ≥ (close to close)${num('jump', 0.01)}</label><label class="f">Stocks${sel('universe', [['spx_ndx', 'S&P 500 + Nasdaq-100'], ['spx', 'S&P 500'], ['ndx', 'Nasdaq-100']])}</label>
      <label class="f">Options expiring within (days)${num('maxDte', 1)}</label><label class="f">Far = ≥ (std devs)${num('farSd', 0.25)}</label><label class="f">Cheap = ≤ ($)${num('cheap', 0.05)}</label>
      <label class="f">Control days per jump${num('ctrl', 1)}</label><label class="f">From<input type="date" data-uor="from" value="${esc(c.from)}"></label>
      <button class="btn primary" data-uo="rev" ${run ? 'disabled' : ''}>Run study</button></div>
    ${j.status === 'error' ? `<div class="bd loss">Last run failed: ${esc(j.msg || '')}</div>` : j.msg ? `<div class="bd dim">${esc(j.msg)}</div>` : ''}
    <p class="note" style="padding:0 16px 14px"><b>Before the jumps</b>: every day a stock closed ≥ the jump above (or below) the day before — not within a day of earnings (FMP dates) — and, for each, ordinary days of the same stock picked at random (controls). For the trading day before each, the option chain of that side expiring within the set days (Unusual Whales, by date; one request per stock-day, cached): far (≥ the std devs, the stock's 20-day volatility × √ days left), cheap, bought (ask-side ≥ 50%) — contracts, share of the side's volume, premium, volume ÷ open interest, the ladder of strikes at ≥ 5× their open interest; and the same for all out-of-the-money contracts; and against the stock's own previous 20 days (Unusual Whales options-volume): the side's volume, ask-side volume and premium vs their 20-day average, and the far premium vs a usual day's premium — so a stock that's simply busy isn't taken for a tip. For each measure and threshold: the share of jumps it flags, the share of ordinary days it flags, the <b>lift</b> (how much more often before a jump) on the train and test days, and the <b>hit rate</b> scaled to the real share of jump days — what you'd get trading every flag.</p></section>
    <div style="margin-top:12px">${rv.res ? uoRevHtml(rv.res) : ''}</div>`;
}

function uoRevHtml(r) {
  const pc = (x, k = 1) => x == null ? '—' : (x * 100).toFixed(k) + '%';
  const v = x => x == null ? '—' : Math.abs(x) >= 1e6 ? (x / 1e6).toFixed(1) + 'M' : Math.abs(x) >= 1e3 ? (x / 1e3).toFixed(1) + 'k' : Math.abs(x) < 1 ? x.toFixed(3) : (+x).toFixed(2);
  const $m = x => x == null ? '—' : (x < 0 ? '−$' : '+$') + Math.abs(Math.round(x)).toLocaleString('en-US');
  const comp = r.measures.map(m => `<tr><td>${esc(m.label)}${m.have != null ? `<div class="dim" style="font-size:11px">${m.have.toLocaleString('en-US')} days with it</div>` : ''}</td><td class="r">${v(m.jumps)}</td><td class="r">${v(m.ctrl)}</td><td class="r">${v(m.jumpsP90)}</td><td class="r">${v(m.ctrlP90)}</td></tr>`).join('');
  const E = S.uo.exit || 'hold', g = (o, e = E) => o && typeof o === 'object' ? o[e] : (e === 'hold' ? o : null);
  const EXL = { hold: 'Hold to expiry', tp2: 'Take profit at 2×', tp3: 'Take profit at 3×', tp5: 'Take profit at 5×', tp10: 'Take profit at 10×', tp20: 'Take profit at 20×', best: 'Best moment (ceiling)' };
  const tab = r.table.map(t => `<tr><td>${esc(t.label)}</td><td class="r">≥ ${v(t.at)}</td><td class="r">${pc(t.jumps)}</td><td class="r">${pc(t.ctrl)}</td><td class="r"><b>${t.lift ?? '—'}×</b></td><td class="r">${t.liftTrain ?? '—'}× / ${t.liftTest ?? '—'}×</td><td class="r">${pc(t.precision, 2)}</td>
    <td class="r">${t.pl && t.pl.reach2 != null ? pc(t.pl.reach2) + ' / ' + pc(t.pl.reach5) : '—'}</td>
    <td class="r ${cls(g(t.pl))}"><b>${$m(g(t.pl))}</b></td><td class="r"><span class="${cls(g(t.plTrain))}">${$m(g(t.plTrain))}</span> / <span class="${cls(g(t.plTest))}">${$m(g(t.plTest))}</span></td></tr>`).join('');
  const jl = r.jumps.slice().reverse().slice(0, 200).map(x => `<tr><td><b>${esc(x.sym)}</b></td><td class="mono">${esc(x.day)}</td><td class="r ${cls(x.move)}">${pc(x.move)}</td><td class="r">$${x.S.toFixed(2)}</td><td class="r">${v(x.farVol)}</td><td class="r">${pc(x.farShare, 0)}</td><td class="r">$${v(x.farPrem)}</td><td class="r">${x.ladder}</td><td class="r">${v(x.farVolOi)}</td><td class="r">${pc(x.otmAsk, 0)}</td><td class="r">${pc(x.sideShare, 0)}</td><td class="r">${x.pl ? x.pl.bestX + '×' : '—'}</td><td class="r ${x.pl ? cls(x.pl.hold) : ''}">${x.pl ? $m(x.pl.hold) : '—'}</td><td>${x.top ? `${esc(x.top[0])} ${x.top[1]} · ${v(x.top[2])} vs OI ${v(x.top[3])} · $${x.top[4]}` : ''}</td></tr>`).join('');
  return `<section class="panel"><div class="hd"><h2>Before the jumps · ${r.cfg.side === 'put' ? 'down' : 'up'} ≥ ${pc(r.cfg.jump, 0)}</h2><button class="btn sm" data-uo="revcsv" style="margin-left:8px">Export for review (CSV)</button><span class="dim" style="font-size:13px">${r.nJumps} jumps (not earnings) · ${r.nCtrl} control days · ${r.stocks} stocks · ${esc(r.first)} → ${esc(r.last)} · jump days are ${pc(r.base, 2)} of all stock-days${r.denied ? ` · ${r.denied} too old for your plan` : ''} · ${esc((r.at || '').slice(0, 16).replace('T', ' '))}</span></div>
      <div class="bd"><b>The money test:</b> on each flagged day, $1,000 split over its (up to 3) largest far, cheap, bought contracts at their average fill, held to expiry (payoff from the stock's close); ordinary days weighted to their real frequency (each control day stands for ${r.w} ordinary days). Every day with any far, cheap, bought contract: ${Object.keys(EXL).map(e => `${EXL[e]} <b class="${cls(g(r.plAny, e))}">${$m(g(r.plAny, e))}</b>`).join(' · ')} per $1,000${r.plAny && r.plAny.reach2 != null ? ` · reached 2× at some point on ${pc(r.plAny.reach2)} of days, 5× on ${pc(r.plAny.reach5)}` : ''}.
      <div style="margin-top:8px"><label class="f" style="display:inline-flex">Exit for the table<select data-uoexit>${Object.entries(EXL).map(([k, l]) => `<option value="${k}"${k === E ? ' selected' : ''}>${l}</option>`).join('')}</select></label></div>
      <div class="dim" style="font-size:12px;margin-top:6px">Path from the stock's daily bars: a contract's value at a day's high (calls) or low (puts) is taken as its intrinsic value there — a floor, since time value is left out, so a take-profit really fills at least that early. "Best moment" sells at the best intraday point: the ceiling, perfect timing. A flag is worth trading only if the P/L is positive on both the train and test days.</div></div>
      <div class="bd"><b>The day before: jumps vs ordinary days</b> <span class="dim">(median, and the 90th percentile)</span></div>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Measure</th><th class="r">Before jumps</th><th class="r">Ordinary days</th><th class="r">Jumps, 90th</th><th class="r">Ordinary, 90th</th></tr></thead><tbody>${comp}</tbody></table></div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>Which flag works</h2><span class="dim" style="font-size:12px">highest lift first · a lift that holds on the train and test days is the one to trust · hit rate = the share of flags followed by a jump, at the real frequency of jumps</span></div>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Measure</th><th class="r">Threshold</th><th class="r">Jumps flagged</th><th class="r">Ordinary days flagged</th><th class="r">Lift</th><th class="r">Train / test lift</th><th class="r">Hit rate</th><th class="r">Reached 2× / 5× at some point</th><th class="r">P/L per flag ($1,000) · ${esc(EXL[E])}</th><th class="r">Train / test</th></tr></thead><tbody>${tab}</tbody></table></div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>The jumps and the day before</h2><span class="dim" style="font-size:13px">the latest ${Math.min(200, r.jumps.length)} of ${r.jumps.length.toLocaleString('en-US')} (all in the export)</span></div>
      <div class="tbl-wrap"><table class="tbl"><thead><tr><th>Stock</th><th>Jump day</th><th class="r">Move</th><th class="r">Price before</th><th class="r">Far contracts</th><th class="r">Far share</th><th class="r">Far premium</th><th class="r">Ladder</th><th class="r">Far vol ÷ OI</th><th class="r">OTM ask</th><th class="r">Side share</th><th class="r">Best reached</th><th class="r">Held to expiry ($1,000)</th><th>Most traded contract</th></tr></thead><tbody>${jl}</tbody></table></div></section>`;
}

function uoJumpHtml(r) {
  const pc = (x, k = 0) => x == null ? '—' : (x * 100).toFixed(k) + '%';
  const m = x => x == null ? '—' : (x < 0 ? '−$' : '$') + Math.abs(Math.round(x)).toLocaleString('en-US');
  const k = x => x == null ? '—' : Math.abs(x) >= 1e6 ? '$' + (x / 1e6).toFixed(1) + 'M' : '$' + Math.round(x / 1e3) + 'k';
  const E = S.uo.exit || 'hold', EXL = { hold: 'Hold to expiry', tp2: 'Take profit at 2×', tp3: 'Take profit at 3×', tp5: 'Take profit at 5×', tp10: 'Take profit at 10×', tp20: 'Take profit at 20×', best: 'Best moment (ceiling)' };
  const ex = s => s && s.exits && s.exits[E] != null ? `<td class="r">${pc(s.reach2)} / ${pc(s.reach5)} / ${pc(s.reach10)}</td><td class="r ${cls(s.exits[E])}"><b>${m(s.exits[E])}</b></td>` : '<td class="r">—</td><td class="r">—</td>';
  const st = (lab, s) => !s || !s.n ? `<tr><td>${lab}</td><td class="r">0</td><td colspan="10" class="dim">none expired yet</td></tr>` :
    `<tr><td>${lab}</td><td class="r">${s.n.toLocaleString('en-US')}</td><td class="r">${pc(s.itm)}</td><td class="r">${pc(s.x10)}</td><td class="r">${s.avgMult}×</td><td class="r">${s.medMult}×</td><td class="r">${s.maxMult}×</td>
     <td class="r ${cls(s.pl)}">${m(s.pl)}</td><td class="r ${cls(s.plNoTop)}">${m(s.plNoTop)}</td><td class="r">${pc(s.best, 1)}</td>${ex(s)}</tr>`;
  const head = `<thead><tr><th></th><th class="r">Contracts</th><th class="r">Ended in the money</th><th class="r">≥ 10×</th><th class="r">Avg multiple</th><th class="r">Median</th><th class="r">Best</th><th class="r">P/L, $1,000 each</th><th class="r">Without the top 3</th><th class="r">Avg best close move</th><th class="r">Reached 2× / 5× / 10×</th><th class="r">P/L · ${EXL[E]}</th></tr></thead>`;
  const line = x => `<tr><td><b>${esc(x.sym)}</b></td><td class="mono">${esc(x.day)}</td><td>${esc(x.exp)} ${x.K}${r.cfg.side === 'put' ? 'P' : 'C'}</td><td class="r">${x.td}</td><td class="r">$${x.S.toFixed(2)}</td><td class="r">${pc(x.otm, 1)}</td><td class="r"><b>${x.dist ?? '—'}</b></td>
    <td class="r">$${x.px != null ? x.px.toFixed(2) : '—'}</td><td class="r">${x.vol.toLocaleString('en-US')}</td><td class="r">${x.oi ? x.oi.toLocaleString('en-US') : '0'}</td><td class="r">${pc(x.ask)}</td><td class="r">${k(x.prem)}</td>
    <td class="r">${x.Sx != null ? '$' + x.Sx.toFixed(2) : '<span class="dim">open</span>'}</td><td class="r ${x.mult > 1 ? 'gain' : x.mult != null ? 'loss' : ''}">${x.mult != null ? x.mult + '×' : '—'}</td><td class="r ${x.bestX > 1 ? 'gain' : ''}">${x.bestX != null ? x.bestX + '×' : '—'}</td><td class="r">${pc(x.best, 1)}</td></tr>`;
  const lhead = '<thead><tr><th>Stock</th><th>Day</th><th>Contract</th><th class="r">Days left</th><th class="r">Price</th><th class="r">OTM</th><th class="r">Std devs</th><th class="r">Paid</th><th class="r">Contracts</th><th class="r">OI</th><th class="r">Ask</th><th class="r">Premium</th><th class="r">Close at expiry</th><th class="r">Multiple at expiry</th><th class="r">Best reached</th><th class="r">Best close move</th></tr></thead>';
  return `<section class="panel"><div class="hd"><h2>Jump bets · ${r.cfg.side === 'put' ? 'puts' : 'calls'}</h2><span class="dim" style="font-size:13px">${r.days} days of data · ${esc(r.from)} → ${esc(r.to)} · test from ${esc(r.split)} · ${r.nSignals.toLocaleString('en-US')} flagged of ${r.contracts.toLocaleString('en-US')} contracts · ${r.nLadders} stock-days · ${esc((r.at || '').slice(0, 16).replace('T', ' '))}</span><div class="grow"></div><button class="btn sm" data-uo="jcsv">Export (CSV)</button></div>
      <div class="bd"><label class="f" style="display:inline-flex">Exit<select data-uoexit>${Object.entries(EXL).map(([k, l]) => `<option value="${k}"${k === E ? ' selected' : ''}>${l}</option>`).join('')}</select></label>
        <span class="dim" style="font-size:12px;margin-left:10px">Exits from the stock's daily bars: at a day's high (calls) / low (puts) the option is worth at least its intrinsic value there — a take-profit at T× fills when that reaches T×, else held to expiry; "best moment" = sold at the best intraday point (the ceiling).</span></div>
      <div class="tbl-wrap"><table class="tbl">${head}<tbody>${st('<b>Flagged</b> — all', r.signals.all)}${st('Flagged — train', r.signals.train)}${st('Flagged — test', r.signals.test)}
        ${st('Same kind, without the size / buying — all', r.same.all)}${st('Same kind — train', r.same.train)}${st('Same kind — test', r.same.test)}
        ${Object.entries(r.byDist).map(([lab, s]) => st('Flagged, ' + lab, s)).join('')}</tbody></table></div></section>
    <section class="panel" style="margin-top:12px"><div class="hd"><h2>Today (${esc(r.to)}) and still open</h2></div>
      <div class="tbl-wrap"><table class="tbl">${lhead}<tbody>${r.today.map(line).join('') || '<tr><td colspan="16" class="dim">nothing flagged on the last day</td></tr>'}
      ${r.open.length ? '<tr><td colspan="16" class="dim" style="padding-top:12px">Not expired yet</td></tr>' + r.open.map(line).join('') : ''}</tbody></table></div></section>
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

document.addEventListener('change', async ev => {
  const t = ev.target; if (!t.dataset) return;
  if ('uomode' in t.dataset) { S.uo.mode = t.value; if (t.value === 'list') S.uo.list = null; return uoLoad(); }
  if ('uoday' in t.dataset) { S.uo.list = await api('/uoa/list?day=' + encodeURIComponent(t.value)); $('#sw-body').innerHTML = uoShell(S.uo.v); return; }
  if ('uoexit' in t.dataset) { S.uo.exit = t.value; $('#sw-body').innerHTML = uoShell(S.uo.v); return; }
  if ('uoq' in t.dataset) { S.uo.q = t.value; $('#sw-body').innerHTML = uoShell(S.uo.v); return; }
  if (t.dataset.uov) S.uo.cfg[t.dataset.uov] = ['side', 'from', 'mode'].includes(t.dataset.uov) ? t.value : +t.value;
  if (t.dataset.uov === 'mode' && S.uo.v && $('#sw-body')) $('#sw-body').innerHTML = uoShell(S.uo.v);
  if (t.dataset.uod) S.uo[t.dataset.uod] = t.value;
  if (t.dataset.uom) S.uo.mcfg[t.dataset.uom] = ['side', 'from', 'outcome'].includes(t.dataset.uom) ? t.value : +t.value;
  if (t.dataset.uor) S.uo.rcfg[t.dataset.uor] = ['side', 'from', 'universe'].includes(t.dataset.uor) ? t.value : +t.value;
});
document.addEventListener('click', async ev => {
  const so = ev.target.closest('[data-uosort]');
  if (so && $('#sw-body')) { S.uo.sort = so.dataset.uosort; $('#sw-body').innerHTML = uoShell(S.uo.v); return; }
  const el = ev.target.closest('[data-uo]'); if (!el || !$('#sw-body')) return;
  const a = el.dataset.uo, U = S.uo;
  try {
    if (a === 'data') { el.disabled = true; await api('/uoa/data', { method: 'POST', body: { from: U.from } }); toast('Download started: one request per trading day, in the background.'); setTimeout(uoLoad, 1500); return; }
    if (a === 'run') { el.disabled = true; await api('/uoa', { method: 'POST', body: { cfg: U.cfg } }); toast('Study started.'); setTimeout(uoLoad, 1500); return; }
    if (a === 'today') { el.disabled = true; el.textContent = 'Downloading…'; S.uo.list = await api('/uoa/list', { method: 'POST', body: {} }); return uoLoad(); }
    if (a === 'mine') { el.disabled = true; await api('/uoa/mine', { method: 'POST', body: { cfg: U.mcfg } }); toast('Edge finder started.'); setTimeout(uoLoad, 1500); return; }
    if (a === 'rev') { el.disabled = true; await api('/uoa/rev', { method: 'POST', body: { cfg: U.rcfg } }); toast('Study started: one Unusual Whales request per stock-day, in the background.'); setTimeout(uoLoad, 1500); return; }
    if (a === 'revcsv' || a === 'minecsv') {
      const q = v => v == null ? '' : typeof v === 'object' ? q(JSON.stringify(v)) : /[",\n]/.test(String(v)) ? '"' + String(v).replace(/"/g, '""') + '"' : String(v);
      const out = [];
      if (a === 'revcsv') {
        const r = U.rv && U.rv.res; if (!r) return;
        const E = r.exits || ['hold'];
        out.push('# PARAMETERS', 'parameter,value', ...Object.entries(r.cfg).map(([k, v]) => q(k) + ',' + q(v)),
          '', '# SUMMARY', 'figure,value', ...[['jumps', r.nJumps], ['control_days', r.nCtrl], ['stocks', r.stocks], ['from', r.first], ['to', r.last], ['test_from', r.split],
            ['jump_share_of_stock_days', r.base], ['control_weight', r.w], ['too_old_for_plan', r.denied]].map(([k, v]) => q(k) + ',' + q(v)),
          '', '# ANY DAY WITH FAR CHEAP BOUGHT CONTRACTS: P/L PER $1,000', 'exit,pl', ...E.map(e => q(e) + ',' + q(r.plAny && r.plAny[e])),
          'reached_2x,' + q(r.plAny && r.plAny.reach2), 'reached_5x,' + q(r.plAny && r.plAny.reach5),
          '', '# THE DAY BEFORE: JUMPS VS ORDINARY DAYS', 'measure,key,days_with_it,jumps_median,ordinary_median,jumps_p90,ordinary_p90',
          ...r.measures.map(m => [m.label, m.key, m.have, m.jumps, m.ctrl, m.jumpsP90, m.ctrlP90].map(q).join(',')),
          '', '# WHICH FLAG WORKS', ['measure', 'key', 'threshold', 'jumps_flagged', 'ordinary_flagged', 'lift', 'lift_train', 'lift_test', 'hit_rate', 'reached_2x', 'reached_5x',
            ...E.flatMap(e => ['pl_' + e, 'pl_' + e + '_train', 'pl_' + e + '_test'])].join(','),
          ...r.table.map(t => [t.label, t.key, t.at, t.jumps, t.ctrl, t.lift, t.liftTrain, t.liftTest, t.precision, t.pl && t.pl.reach2, t.pl && t.pl.reach5,
            ...E.flatMap(e => [t.pl && t.pl[e], t.plTrain && t.plTrain[e], t.plTest && t.plTest[e]])].map(q).join(',')));
        const keys = ['sym', 'day', 'pday', 'move', 'S', 'farVol', 'farShare', 'farPrem', 'ladder', 'farVolOi', 'otmAsk', 'otmVolOi', 'sideShare', 'otmSweep', 'farRel', 'premRel', 'volRel', 'askRel'];
        out.push('', '# THE JUMPS AND THE DAY BEFORE (' + r.jumps.length + ')', [...keys, 'best_reached_x', 'best_close_x', ...E.map(e => 'pl_' + e), 'top_contract_exp', 'top_strike', 'top_volume', 'top_oi', 'top_avg_price'].join(','));
        r.jumps.forEach(x => out.push([...keys.map(k => x[k]), x.pl && x.pl.bestX, x.pl && x.pl.bestCloseX, ...E.map(e => x.pl && x.pl[e]), ...(x.top || ['', '', '', '', ''])].map(q).join(',')));
        var name = `before_the_jumps_${r.cfg.side}_${(r.last || '').slice(0, 10)}.csv`;
      } else {
        const r = U.mv && U.mv.res; if (!r) return;
        out.push('# PARAMETERS', 'parameter,value', ...Object.entries(r.cfg).map(([k, v]) => q(k) + ',' + q(v)),
          '', '# SUMMARY', 'figure,value', ...[['outcome', r.outLabel], ['contracts', r.contracts], ['train_contracts', r.trainN], ['test_contracts', r.testN], ['from', r.from], ['to', r.to],
            ['test_from', r.split], ['rules_tried', r.rulesTried], ['chance_best_t', (r.chance || []).join(' / ')],
            ['all_train_avg', r.base.train.avg], ['all_train_t', r.base.train.t], ['all_test_avg', r.base.test.avg], ['all_test_t', r.base.test.t]].map(([k, v]) => q(k) + ',' + q(v)),
          '', '# FIFTHS (cut points from the train days)', 'measure,key,p20,p40,p60,p80', ...Object.entries(r.cuts).map(([k, c]) => [r.labels[k], k, ...(c || [])].map(q).join(',')),
          '', '# RULES', 'rank,rule,t_vs_all_train,train_stock_days,train_contracts,train_avg,train_win,train_t,test_stock_days,test_contracts,test_avg,test_win,test_t,t_vs_all_test');
        r.rules.forEach((x, i) => out.push([i + 1, x.rule.map(([k, l]) => `${r.labels[k]}: ${l}`).join(' + '), x.tVsAll, x.train.n, x.train.contracts, x.train.avg, x.train.win, x.train.t,
          x.test.n, x.test.contracts, x.test.avg, x.test.win, x.test.t, x.testVsAll].map(q).join(',')));
        var name = `edge_finder_${r.cfg.side}_${r.cfg.outcome}_${(r.to || '').slice(0, 10)}.csv`;
      }
      const b = new Blob([out.join('\n')], { type: 'text/csv' }), l = document.createElement('a');
      l.href = URL.createObjectURL(b); l.download = name; l.click(); URL.revokeObjectURL(l.href);
      return;
    }
    if (a === 'jcsv') {
      const r = U.v && U.v.res; if (!r) return;
      const q = v => v == null ? '' : /[",\n]/.test(String(v)) ? '"' + String(v).replace(/"/g, '""') + '"' : String(v);
      const keys = ['day', 'sym', 'S', 'K', 'exp', 'td', 'otm', 'dist', 'px', 'vol', 'oi', 'volOi', 'ask', 'prem', 'er', 'Sx', 'mult', 'bestX', 'best'];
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
