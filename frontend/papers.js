// Swing → Papers: research papers in (PDF / link / text), Claude reads them, the strategy is backtested, the edge is filed.
S.pp = S.pp || { v: null, open: null, d: null, f: { kind: '', timeframe: '', style: '', verdict: '', q: '' }, by: 'style', url: '', text: '', name: '', model: 'claude-sonnet-5-5', spec: null, busy: '' };
const PP_WAIT = ['queued', 'reading', 'rerun', 'testing', 'verdict', 'judging'];
const PP_VCOL = { works: 'gain', decayed: 'warnT', weak: 'dim', fails: 'loss', untested: 'dim' };
const PP_LAB = s => String(s || '').replace(/_/g, ' ');

async function ppLoad(keepDetail) {
  const el = $('#sw-body'); if (!el) return;
  let v;
  try { v = await api('/papers'); } catch (e) { el.innerHTML = `<div class="panel"><div class="bd loss">${esc(e.message)}</div></div>`; return; }
  const P = S.pp; P.v = v;
  if (P.open && (!keepDetail || !P.d || PP_WAIT.includes((v.items.find(x => x.id === P.open) || {}).status) || ((P.d.item || {}).status !== (v.items.find(x => x.id === P.open) || {}).status))) {
    try { P.d = await api('/papers/' + P.open); } catch (e) { P.open = null; P.d = null; }
  }
  if (S.sw.kind !== 'papers' || !$('#sw-body')) return;
  ppRender();
  clearTimeout(ppLoad.h);
  if ((v.job && v.job.status === 'running') || v.items.some(x => PP_WAIT.includes(x.status))) ppLoad.h = setTimeout(() => ppLoad(true), 5000);
}

function ppRender() {
  const el = $('#sw-body'); if (!el) return;
  const y = window.scrollY, ta = $('#pp-spec'), sp = ta ? ta.value : null;
  el.innerHTML = ppHtml();
  if (sp != null && $('#pp-spec') && S.pp.spec != null) $('#pp-spec').value = S.pp.spec;
  window.scrollTo(0, y);
}

const ppPc = x => x == null ? '—' : (x * 100).toFixed(1) + '%';
const ppN = (x, d = 2) => x == null ? '—' : (+x).toFixed(d);
const ppMed = xs => { xs = xs.filter(x => x != null).sort((a, b) => a - b); return xs.length ? xs[Math.floor((xs.length - 1) / 2)] : null; };

function ppHtml() {
  const P = S.pp, v = P.v || { items: [], lists: {} }, j = v.job || {}, run = j.status === 'running';
  const it = v.items || [];
  let h = `<section class="panel"><div class="hd"><h2>Research papers</h2><span class="dim" style="font-size:13px">Drop a paper → Claude reads it → the strategy is backtested (daily bars, 2008 on; out of sample = after publication) → the edge is filed</span><div class="grow"></div>
      ${it.some(x => PP_WAIT.includes(x.status)) && !run ? '<button class="btn" data-ppb="process">Process the queue</button>' : ''}</div>
    ${!(v.claude || {}).connected ? `<div class="bd warnT">Connect the Anthropic API first (Data → Anthropic): Claude reads the papers with your key.</div>` : ''}
    ${run ? `<div class="bd dim">${esc(j.msg || 'Working…')}</div>` : j.status === 'error' ? `<div class="bd loss">${esc(j.msg || '')}</div>` : ''}
    <div class="bd" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px">
      <div id="pp-drop" style="border:1px dashed #3A4352;border-radius:10px;padding:18px;text-align:center">
        <div style="margin-bottom:8px"><b>Drop PDFs here</b> <span class="dim">or</span></div>
        <label class="btn primary" style="cursor:pointer">Choose PDFs<input type="file" id="pp-file" accept="application/pdf,.pdf" multiple style="display:none"></label>
        ${P.busy ? `<div class="dim" style="margin-top:8px">${esc(P.busy)}</div>` : ''}</div>
      <div><label class="f" style="display:block">Link (SSRN, arXiv, any PDF or page)<input id="pp-url" value="${esc(P.url)}" placeholder="https://papers.ssrn.com/sol3/papers.cfm?abstract_id=…" style="width:100%"></label>
        <div style="margin-top:6px;display:flex;gap:8px;align-items:center"><button class="btn primary" data-ppb="url">Add link</button>
          <label class="f" style="margin:0">Model<select id="pp-model">${[['claude-sonnet-5-5', 'Sonnet (default)'], ['claude-opus-5-5', 'Opus (deeper)'], ['claude-haiku-5-5', 'Haiku (cheap)']].map(([k, l]) => `<option value="${k}"${P.model === k ? ' selected' : ''}>${l}</option>`).join('')}</select></label></div>
        <div class="note">SSRN blocks downloads from servers (Cloudflare): when a link fails, press <i>Download This Paper</i> on SSRN and drop the PDF here. arXiv and direct PDF links work.</div></div>
      <div><label class="f" style="display:block">…or paste the text<textarea id="pp-text" rows="3" style="width:100%" placeholder="Abstract + method + results">${esc(P.text)}</textarea></label>
        <div style="margin-top:6px;display:flex;gap:8px"><input id="pp-name" value="${esc(P.name)}" placeholder="Title" style="flex:1"><button class="btn" data-ppb="text">Add text</button></div></div>
    </div></section>`;
  h += ppLessons(v, it) + ppWorks(it) + ppLib(it);
  if (P.open && P.d) h += ppDetail(P.d);
  return h;
}

function ppLessons(v, items) {
  const P = S.pp, done = items.filter(x => x.status === 'done'), sy = v.synth, run = (v.job || {}).status === 'running';
  if (!done.length) return '';
  const title = id => { const x = items.find(i => i.id === id); return x ? `<a href="#" data-ppo="${id}">${esc((x.title || '').slice(0, 50))}</a>` : ''; };
  const refs = ids => (ids || []).map(title).filter(Boolean).join(', ');
  const stale = !sy || sy.n !== done.length;
  let h = `<section class="panel"><div class="hd"><h2>Lessons learned</h2><span class="dim" style="font-size:13px">${done.length} paper${done.length === 1 ? '' : 's'}${sy ? ` · playbook from ${sy.n} on ${esc((sy.at || '').slice(0, 10))}` : ''}${stale && sy ? ' · out of date' : ''}</span><div class="grow"></div>
    <button class="btn" data-ppb="lessons">${P.allLessons ? 'Playbook' : 'Every lesson'}</button><button class="btn primary" data-ppb="synth" style="margin-left:6px" ${run ? 'disabled' : ''}>${sy ? 'Rebuild playbook' : 'Build playbook'}</button></div>`;
  if (sy && sy.error && (sy.errorAt || '') >= (sy.at || '')) h += `<div class="bd loss">Last rebuild failed: ${esc(sy.error)}</div>`;
  if (sy && sy._truncated) h += `<div class="bd note">Claude's answer was cut off at its length limit; the sections below are what came through.</div>`;
  if (P.allLessons || !sy || !sy.headline) {
    const by = {};
    for (const x of done) (by[x.style || 'other'] = by[x.style || 'other'] || []).push(x);
    h += `<div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th>Paper</th><th>Verdict</th><th>Lesson</th><th>Use it</th><th>Works when</th><th>Fails when</th></tr></thead><tbody>
      ${Object.entries(by).sort().map(([k, xs]) => `<tr><td colspan="6" style="padding-top:12px"><b>${esc(PP_LAB(k))}</b></td></tr>` + xs.sort((a, b) => (b.score || 0) - (a.score || 0)).map(x => `<tr>
        <td style="min-width:180px"><a href="#" data-ppo="${x.id}">${esc((x.title || '').slice(0, 70))}</a><div class="dim" style="font-size:12px">${esc(x.timeframe || '')} · ${x.year || ''}</div></td>
        <td><b class="${PP_VCOL[x.verdict] || ''}">${esc(x.verdict || '')}</b> ${x.score ?? ''}</td><td>${esc(x.lesson || '')}</td><td>${esc(x.use || '')}</td><td class="dim">${esc(x.worksWhen || '')}</td><td class="dim">${esc(x.failsWhen || '')}</td></tr>`).join('')).join('')}</tbody></table></div>`;
    return h + '</section>';
  }
  const conf = { high: 'gain', medium: '', low: 'dim' };
  h += `<div class="bd"><p style="margin-top:0;font-size:15px">${esc(sy.headline || '')}</p>
    <h3 style="margin:10px 0 6px">Principles</h3><table class="tbl"><thead><tr><th>Rule</th><th>Why</th><th>Confidence</th><th>Papers</th></tr></thead><tbody>
    ${(sy.principles || []).map(x => `<tr><td><b>${esc(x.rule || '')}</b></td><td>${esc(x.why || '')}</td><td class="${conf[x.confidence] || ''}">${esc(x.confidence || '')}</td><td style="font-size:12px">${refs(x.papers)}</td></tr>`).join('')}</tbody></table></div>
    <div class="bd" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(320px,1fr));gap:14px">
      <div><h3 style="margin:0 0 6px">By style</h3>${(sy.by_style || []).map(x => `<div style="margin-bottom:8px"><b>${esc(PP_LAB(x.style))}</b><div><span class="gain">Works:</span> ${esc(x.works || '')}</div><div><span class="loss">Fails:</span> ${esc(x.fails || '')}</div><div style="font-size:12px">${refs(x.papers)}</div></div>`).join('')}</div>
      <div><h3 style="margin:0 0 6px">By time frame</h3>${(sy.by_timeframe || []).map(x => `<div style="margin-bottom:6px"><b>${esc(x.timeframe || '')}</b>: ${esc(x.summary || '')}</div>`).join('')}
        <h3 style="margin:12px 0 6px">Regimes</h3><div>${esc(sy.regimes || '')}</div></div>
      <div><h3 style="margin:0 0 6px">Filters for swing trades</h3><ul style="margin:0;padding-left:18px">${(sy.filters || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul>
        <h3 style="margin:12px 0 6px">Red flags in papers</h3><ul style="margin:0;padding-left:18px">${(sy.red_flags || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul></div>
      <div><h3 style="margin:0 0 6px">Gaps</h3><ul style="margin:0;padding-left:18px">${(sy.gaps || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul>
        <h3 style="margin:12px 0 6px">Papers to look for next</h3><ul style="margin:0;padding-left:18px">${(sy.next_papers || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul></div></div>`;
  return h + '</section>';
}

function ppWorks(items) {
  const P = S.pp, done = items.filter(x => x.status === 'done');
  if (!done.length) return '';
  const key = x => P.by === 'markets' ? (x.markets && x.markets.length ? x.markets : ['—']) : [x[P.by] || '—'];
  const g = {};
  for (const x of done) for (const k of key(x)) (g[k] = g[k] || []).push(x);
  const rows = Object.entries(g).map(([k, xs]) => {
    const vc = n => xs.filter(x => x.verdict === n).length, t = xs.filter(x => x.t);
    const best = xs.slice().sort((a, b) => (b.score || 0) - (a.score || 0))[0];
    return { k, n: xs.length, tested: t.length, works: vc('works'), decayed: vc('decayed'), weak: vc('weak'), fails: vc('fails'),
      post: ppMed(t.map(x => x.t.post)), bench: ppMed(t.map(x => x.t.benchPost)), score: ppMed(xs.map(x => x.score)), best };
  }).sort((a, b) => (b.works - a.works) || ((b.score || 0) - (a.score || 0)));
  const good = done.filter(x => x.verdict === 'works' || (x.score || 0) >= 60).sort((a, b) => (b.score || 0) - (a.score || 0));
  return `<section class="panel"><div class="hd"><h2>What works</h2><span class="dim" style="font-size:13px">${done.length} papers read · post-publication Sharpe vs the benchmark's over the same years</span><div class="grow"></div>
      <label class="f" style="margin:0">Group by<select data-ppf="by">${[['style', 'Style'], ['timeframe', 'Time frame'], ['markets', 'Market'], ['kind', 'Kind']].map(([k, l]) => `<option value="${k}"${P.by === k ? ' selected' : ''}>${l}</option>`).join('')}</select></label></div>
    <div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th>${esc(PP_LAB(P.by))}</th><th class="r">Papers</th><th class="r">Tested</th><th class="r">Works</th><th class="r">Decayed</th><th class="r">Weak</th><th class="r">Fails</th><th class="r">Median score</th><th class="r">Median Sharpe after pub.</th><th class="r">Benchmark</th><th>Best</th></tr></thead><tbody>
    ${rows.map(r => `<tr><td><b>${esc(PP_LAB(r.k))}</b></td><td class="r">${r.n}</td><td class="r">${r.tested}</td><td class="r gain">${r.works || ''}</td><td class="r">${r.decayed || ''}</td><td class="r dim">${r.weak || ''}</td><td class="r loss">${r.fails || ''}</td><td class="r">${r.score ?? '—'}</td><td class="r ${r.post != null && r.bench != null ? cls(r.post - r.bench) : ''}">${ppN(r.post)}</td><td class="r dim">${ppN(r.bench)}</td>
      <td>${r.best ? `<a href="#" data-ppo="${r.best.id}">${esc((r.best.title || '').slice(0, 60))}</a>` : ''}</td></tr>`).join('')}</tbody></table></div>
    ${good.length ? `<div class="bd"><h3 style="margin:4px 0 8px">Edges that hold up</h3>${good.slice(0, 12).map(x => `<div style="margin-bottom:10px"><a href="#" data-ppo="${x.id}"><b>${esc(x.title || '')}</b></a> <span class="dim">${esc([PP_LAB(x.style), x.timeframe, x.year].filter(Boolean).join(' · '))} · score ${x.score ?? '—'}</span>
      <div>${esc(x.edge || x.claim || '')}</div>${x.use ? `<div class="dim">Use: ${esc(x.use)}</div>` : ''}${x.lesson ? `<div class="dim">Lesson: ${esc(x.lesson)}</div>` : ''}</div>`).join('')}</div>` : ''}</section>`;
}

function ppLib(items) {
  const P = S.pp, f = P.f, L = (P.v || {}).lists || {};
  const sel = (k, opts) => `<select data-ppf="${k}"><option value="">All</option>${(opts || []).map(o => `<option value="${o}"${f[k] === o ? ' selected' : ''}>${esc(PP_LAB(o))}</option>`).join('')}</select>`;
  const q = f.q.toLowerCase();
  const xs = items.filter(x => (!f.kind || x.kind === f.kind) && (!f.timeframe || x.timeframe === f.timeframe) && (!f.style || x.style === f.style)
    && (!f.verdict || x.verdict === f.verdict) && (!q || [x.title, x.authors, x.claim, x.edge, x.note].join(' ').toLowerCase().includes(q)));
  const st = x => x.status === 'done' ? `<span class="${PP_VCOL[x.verdict] || ''}"><b>${esc(x.verdict || 'done')}</b></span>`
    : x.status === 'error' ? `<span class="loss" title="${esc(x.msg || '')}">error</span>` : `<span class="dim">${esc(x.msg || x.status)}</span>`;
  return `<section class="panel"><div class="hd"><h2>Library</h2><span class="dim" style="font-size:13px">${items.length} paper${items.length === 1 ? '' : 's'}</span><div class="grow"></div></div>
    <div class="bd" style="display:flex;gap:10px;flex-wrap:wrap;align-items:end">
      <label class="f">Kind${sel('kind', L.kinds)}</label><label class="f">Time frame${sel('timeframe', L.timeframes)}</label><label class="f">Style${sel('style', L.styles)}</label>
      <label class="f">Verdict${sel('verdict', L.verdicts)}</label><label class="f">Search<input data-ppf="q" value="${esc(f.q)}" style="width:180px"></label></div>
    <div class="bd" style="overflow:auto"><table class="tbl"><thead><tr><th>Paper</th><th>Kind</th><th>Time frame</th><th>Style</th><th>Status</th><th class="r">Score</th>
      <th class="r" title="Strategy Sharpe, whole test">Sharpe</th><th class="r" title="Before the paper came out">Pre</th><th class="r" title="After the paper came out (truly out of sample)">Post</th><th class="r">Bench post</th><th class="r">CAGR</th><th class="r">Max DD</th><th class="r">Trades</th><th class="r">Paper Sharpe</th></tr></thead><tbody>
    ${xs.map(x => { const t = x.t || {}; return `<tr data-ppo="${x.id}" style="cursor:pointer${P.open === x.id ? ';background:rgba(80,120,200,.12)' : ''}">
      <td><b>${esc((x.title || '').slice(0, 90))}</b><div class="dim" style="font-size:12px">${esc([x.authors, x.year].filter(Boolean).join(' · ').slice(0, 90))}</div></td>
      <td>${esc(x.kind || '')}</td><td>${esc(x.timeframe || '')}</td><td>${esc(PP_LAB(x.style))}</td><td>${st(x)}</td><td class="r">${x.score ?? ''}</td>
      <td class="r">${ppN(t.all)}</td><td class="r">${ppN(t.pre)}</td><td class="r ${t.post != null && t.benchPost != null ? cls(t.post - t.benchPost) : ''}"><b>${ppN(t.post)}</b></td><td class="r dim">${ppN(t.benchPost)}</td>
      <td class="r ${cls(t.cagr)}">${ppPc(t.cagr)}</td><td class="r loss">${ppPc(t.mdd)}</td><td class="r">${t.n ?? ''}</td><td class="r dim">${ppN(x.paperSharpe)}</td></tr>`; }).join('') || '<tr><td colspan="14" class="dim">No papers yet.</td></tr>'}</tbody></table></div></section>`;
}

function ppCurve(c) {
  if (!c || c.length < 2) return '';
  const W = 900, H = 220, lo = Math.min(...c.map(x => Math.min(x[1], x[2]))), hi = Math.max(...c.map(x => Math.max(x[1], x[2])));
  const ly = v => H - 18 - (Math.log(v) - Math.log(lo)) / ((Math.log(hi) - Math.log(lo)) || 1) * (H - 30);
  const pts = k => c.map((x, i) => `${(i / (c.length - 1) * W).toFixed(1)},${ly(x[k]).toFixed(1)}`).join(' ');
  const yrs = []; let last = '';
  c.forEach((x, i) => { if (x[0].slice(0, 4) !== last) { last = x[0].slice(0, 4); if (+last % 2 === 0) yrs.push([i, last]); } });
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto;display:block">
    ${yrs.map(([i, yv]) => `<line x1="${i / (c.length - 1) * W}" x2="${i / (c.length - 1) * W}" y1="0" y2="${H - 16}" stroke="#2a3140"/><text x="${i / (c.length - 1) * W + 3}" y="${H - 3}" fill="#7d8796" font-size="11">${yv}</text>`).join('')}
    <polyline points="${pts(2)}" fill="none" stroke="#7d8796" stroke-width="1.3"/><polyline points="${pts(1)}" fill="none" stroke="#4da3ff" stroke-width="1.8"/></svg>
    <div class="dim" style="font-size:12px"><span style="color:#4da3ff">━</span> strategy ×${c.at(-1)[1]} &nbsp; <span>━</span> benchmark ×${c.at(-1)[2]} (log scale)</div>`;
}

function ppOutliers(r) {
  const O = r.outliers || {}, list = r.list || [], P = S.pp;
  const big = O.trades || list.slice().sort((a, b) => Math.abs(b.ret) - Math.abs(a.ret)).slice(0, 15);
  const wild = (r.years || []).filter(y => Math.abs(y.ret) > 2), gl = O.glitches || [];
  const trow = t => `<tr><td><b>${esc(t.sym)}</b></td><td>${esc(t.side || '')}</td><td>${esc(t.entry)}${t.in ? ' ' + esc(t.in) : ''}</td><td>${esc(t.exit)}${t.out ? ' ' + esc(t.out) : ''}</td><td class="r">${t.px}</td><td class="r">${t.xp}</td><td class="r ${cls(t.ret)}"><b>${ppPc(t.ret)}</b></td><td class="dim">${esc(t.why || '')}</td></tr>`;
  const th = '<thead><tr><th>Symbol</th><th>Side</th><th>In</th><th>Out</th><th class="r">Price in</th><th class="r">Price out</th><th class="r">Return</th><th></th></tr></thead>';
  let h = `<div class="bd" id="pp-out"><h3 style="margin:0 0 6px">Outliers${wild.length ? ` <span class="loss" style="font-size:13px">— suspicious: ${wild.map(y => `${y.year} ${ppPc(y.ret)}`).join(', ')}</span>` : ''}</h3>`;
  if (!r.outliers) h += `<div class="note warnT">This result predates the data scan: press <b>Run this spec</b> to scan the prices for bad prints and unadjusted splits (repaired automatically) and to see the biggest days.</div>`;
  if (gl.length) h += `<div style="overflow:auto;margin-bottom:10px"><b>Price data problems</b> <span class="dim">(${O.cleaned ? 'spikes and unadjusted splits repaired before the test; "jump" = flagged only' : 'not repaired: "clean_data": false'})</span>
    <table class="tbl"><thead><tr><th>Symbol</th><th>Date</th><th class="r">Prev close</th><th class="r">Close</th><th class="r">Next close</th><th class="r">Move</th><th>Kind</th><th></th></tr></thead><tbody>
    ${gl.slice(0, 40).map(g => `<tr><td><b>${esc(g.sym)}</b></td><td>${esc(g.date)}</td><td class="r">${g.prev}</td><td class="r">${g.close}</td><td class="r">${g.next ?? '—'}</td><td class="r ${cls(g.move)}">${ppPc(g.move)}</td><td>${esc(g.kind)}${g.ratio ? ` 1:${g.ratio}` : ''}</td><td class="${g.fixed ? 'gain' : 'dim'}">${g.fixed ? 'repaired' : 'kept'}</td></tr>`).join('')}</tbody></table></div>`;
  else if (r.outliers) h += `<div class="dim" style="margin-bottom:8px">No bad prints or unadjusted splits found in the universe's prices.</div>`;
  if ((O.days || []).length) h += `<div style="overflow:auto;margin-bottom:10px"><b>Biggest days</b><table class="tbl"><thead><tr><th>Date</th><th class="r">Portfolio</th><th>Made by</th></tr></thead><tbody>
    ${O.days.map(x => `<tr><td>${esc(x.date)}</td><td class="r ${cls(x.ret)}"><b>${ppPc(x.ret)}</b></td><td>${x.by.map(y => `<b>${esc(y.sym)}</b> ${y.from} → ${y.to} (<span class="${cls(y.move)}">${ppPc(y.move)}</span>, weight ${ppPc(y.w)})`).join(' · ')}</td></tr>`).join('')}</tbody></table></div>`;
  h += `<div style="overflow:auto"><b>Biggest trades</b><table class="tbl">${th}<tbody>${big.map(trow).join('')}</tbody></table></div>`;
  if (P.year) {
    const ys = list.filter(t => (t.exit || '').startsWith(P.year)).sort((a, b) => Math.abs(b.ret) - Math.abs(a.ret)).slice(0, 15);
    h += `<div style="overflow:auto;margin-top:10px"><b>${esc(P.year)}: biggest trades</b> <a href="#" data-ppb="yearclose">close</a><table class="tbl">${th}<tbody>${ys.map(trow).join('') || '<tr><td colspan="8" class="dim">No closed trades listed that year.</td></tr>'}</tbody></table></div>`;
  }
  return h + '</div>';
}

function ppDetail(d) {
  const it = d.item || {}, p = d.paper, r = d.res, P = S.pp;
  let h = `<section class="panel" id="pp-detail"><div class="hd"><h2>${esc((it.title || '').slice(0, 120))}</h2><div class="grow"></div>
    <button class="btn" data-ppb="reread">Read again</button><button class="btn" data-ppb="verdict" style="margin-left:6px">Judge again</button>
    <button class="btn danger" data-ppb="del" style="margin-left:6px">Delete</button><button class="btn" data-ppb="close" style="margin-left:6px">Close</button></div>`;
  if (it.status === 'error') h += `<div class="bd loss">${esc(it.msg || '')}</div>`;
  else if (PP_WAIT.includes(it.status)) h += `<div class="bd dim">${esc(it.msg || it.status)}</div>`;
  if (!p) return h + '</section>';
  const e = p.edge || {}, v = p.verdict, ps = p.paper_stats || {};
  h += `<div class="bd"><div class="dim">${esc([p.authors, p.year, p.venue].filter(Boolean).join(' · '))} · ${esc(p.kind)} · ${esc(p.timeframe)} (${esc(p.holding || '')}) · ${esc(PP_LAB(p.style))} · ${esc((p.markets || []).map(PP_LAB).join(', '))}${(it.src || {}).url ? ` · <a href="${esc(it.src.url)}" target="_blank" rel="noopener">source</a>` : ''}</div>
    <p>${esc(p.summary || '')}</p></div>`;
  if (v) h += `<div class="bd" style="border-left:3px solid #4da3ff;margin:0 16px 12px;padding-left:12px">
      <div><b class="${PP_VCOL[v.verdict] || ''}" style="font-size:16px">${esc(v.verdict)}</b> · score ${v.score}/100</div>
      <p><b>Edge in our data:</b> ${esc(v.edge_found || '')}</p>
      <div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(280px,1fr));gap:10px">
        <div><b>Works when</b><div>${esc(v.works_when || '')}</div></div><div><b>Fails when</b><div>${esc(v.fails_when || '')}</div></div>
        <div><b>vs the paper</b><div>${esc(v.vs_paper || '')}</div></div><div><b>Use it</b><div>${esc(v.use_it || '')}</div></div></div>
      <p><b>Lesson:</b> ${esc(v.lesson || '')}</p>${(v.next_tests || []).length ? `<div class="dim">Next tests: ${v.next_tests.map(esc).join(' · ')}</div>` : ''}</div>`;
  h += `<div class="bd" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px">
    <div><h3 style="margin:0 0 6px">The edge (paper's claim)</h3>${[['Claim', e.claim], ['Mechanism', e.mechanism], ['Persistence', e.persistence], ['Conditions', e.conditions], ['Evidence', e.evidence], ['Sample', e.sample]]
      .filter(x => x[1]).map(([k, x]) => `<div style="margin-bottom:4px"><span class="dim">${k}:</span> ${esc(x)}</div>`).join('')}</div>
    <div><h3 style="margin:0 0 6px">Rules</h3><ol style="margin:0;padding-left:18px">${(p.rules || []).map(x => `<li>${esc(x)}</li>`).join('')}</ol>
      ${p.approx ? `<div class="note">Our approximation: ${esc(p.approx)}</div>` : ''}${!p.testable ? `<div class="note warnT">Not testable here: ${esc(p.untestable_reason || p.specError || 'no spec')}</div>` : ''}</div>
    <div><h3 style="margin:0 0 6px">Caveats</h3><ul style="margin:0;padding-left:18px">${(p.caveats || []).map(x => `<li>${esc(x)}</li>`).join('')}</ul></div></div>`;
  if (r && r.error) h += `<div class="bd loss">Backtest: ${esc(r.error)}</div>`;
  if (r && r.port) {
    const row = (lab, m, cl = '') => !m || m.cagr == null ? `<tr><td>${lab}</td><td colspan="7" class="dim">—</td></tr>` : `<tr class="${cl}"><td>${lab}</td><td class="r ${cls(m.cagr)}">${ppPc(m.cagr)}</td><td class="r"><b>${ppN(m.sharpe)}</b></td><td class="r">${ppN(m.sortino)}</td><td class="r loss">${ppPc(m.mdd)}</td><td class="r">${ppPc(m.vol)}</td><td class="r">${m.exposure == null ? '—' : ppPc(m.exposure)}</td><td class="r">×${m.x}</td></tr>`;
    const B = r.bench, Po = r.port, sy = r.split.slice(0, 4);
    h += `<div class="bd" style="overflow:auto"><h3 style="margin:0 0 6px">Backtest <span class="dim" style="font-size:13px;font-weight:normal">${r.universeN} symbol(s)${r.slots ? ` · ${r.slots} slots` : ''} · ${r.taken} of ${r.signals} trades taken · costs ${r.spec.cost_bps ?? 5} bp a side · out of sample from ${esc(r.split)}${r.missing && r.missing.length ? ` · no data: ${esc(r.missing.slice(0, 8).join(', '))}` : ''}</span></h3>
      <table class="tbl"><thead><tr><th></th><th class="r">CAGR</th><th class="r">Sharpe</th><th class="r">Sortino</th><th class="r">Max DD</th><th class="r">Vol</th><th class="r">In market</th><th class="r">Growth</th></tr></thead><tbody>
      <tr class="dim"><td>The paper says</td><td class="r">${ppPc(ps.cagr)}</td><td class="r">${ppN(ps.sharpe)}</td><td></td><td class="r">${ppPc(ps.mdd)}</td><td colspan="3">${ps.win != null ? `win ${ppPc(ps.win)}` : ''}${ps.avg_trade != null ? ` · avg trade ${ppPc(ps.avg_trade)}` : ''}</td></tr>
      ${row('Strategy, all', Po.all)}${row(`Strategy, before ${sy}`, Po.pre)}${row(`<b>Strategy, after ${sy}</b>`, Po.post)}
      ${row(`<span class="dim">${esc(B.sym)}, all</span>`, B.all)}${row(`<span class="dim">${esc(B.sym)}, after ${sy}</span>`, B.post)}</tbody></table>
      ${ppCurve(r.curve)}</div>${ppOutliers(r)}`;
    const ts = r.trades || {}, trow = (lab, x) => !x || !x.n ? `<tr><td>${lab}</td><td class="r">0</td><td colspan="6"></td></tr>` : `<tr><td>${lab}</td><td class="r">${x.n}</td><td class="r">${ppPc(x.win)}</td><td class="r ${cls(x.avg)}">${ppPc(x.avg)}</td><td class="r">${x.pf ?? '—'}</td><td class="r">${x.days}</td><td class="r">${x.t ?? '—'}</td><td class="r loss">${ppPc(x.worst)}</td></tr>`;
    h += `<div class="bd" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:14px">
      <div style="overflow:auto"><h3 style="margin:0 0 6px">Trades (every signal, after costs)</h3><table class="tbl"><thead><tr><th></th><th class="r">N</th><th class="r">Win</th><th class="r">Avg</th><th class="r">PF</th><th class="r">Days</th><th class="r">t</th><th class="r">Worst</th></tr></thead><tbody>
        ${trow('All', ts.all)}${trow(`Before ${sy}`, ts.train)}${trow(`After ${sy}`, ts.test)}</tbody></table></div>
      <div style="overflow:auto"><h3 style="margin:0 0 6px">By market regime</h3><table class="tbl"><thead><tr><th></th><th class="r">Days</th><th class="r">Ann. return</th><th class="r">Sharpe</th><th class="r">Trades</th><th class="r">Win</th><th class="r">Avg</th></tr></thead><tbody>
        ${(r.regimes || []).map(x => `<tr><td>${esc(x.label)}</td><td class="r">${x.days}</td><td class="r ${cls(x.ann)}">${ppPc(x.ann)}</td><td class="r">${ppN(x.sharpe)}</td><td class="r">${x.trades.n || 0}</td><td class="r">${x.trades.n ? ppPc(x.trades.win) : ''}</td><td class="r ${cls(x.trades.avg)}">${x.trades.n ? ppPc(x.trades.avg) : ''}</td></tr>`).join('')}</tbody></table>
        ${r.volCuts ? `<div class="note">Vol = SPY 20-day realised: calm under ${ppPc(r.volCuts[0])}, stressed over ${ppPc(r.volCuts[1])}.</div>` : ''}</div></div>`;
    const mini = (title, xs) => `<div style="overflow:auto"><h3 style="margin:0 0 6px">${title}</h3><table class="tbl"><thead><tr><th></th><th class="r">N</th><th class="r">Win</th><th class="r">Avg</th></tr></thead><tbody>
      ${xs.map(x => `<tr><td>${x.key}</td><td class="r">${x.n || 0}</td><td class="r">${x.n ? ppPc(x.win) : ''}</td><td class="r ${cls(x.avg)}">${x.n ? ppPc(x.avg) : ''}</td></tr>`).join('')}</tbody></table></div>`;
    h += `<div class="bd" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:14px">
      <div style="overflow:auto"><h3 style="margin:0 0 6px">By year</h3><table class="tbl"><thead><tr><th>Year</th><th class="r">Strategy</th><th class="r">${esc(B.sym)}</th><th class="r">Trades</th></tr></thead><tbody>
        ${(r.years || []).map(x => `<tr data-ppy="${x.year}" style="cursor:pointer${Math.abs(x.ret) > 2 ? ';background:rgba(220,80,60,.15)' : ''}" title="Click: this year's biggest trades"><td>${x.year}</td><td class="r ${cls(x.ret)}">${ppPc(x.ret)}</td><td class="r dim">${ppPc(x.bench)}</td><td class="r">${x.n}</td></tr>`).join('')}</tbody></table></div>
      ${mini('Entry weekday', r.weekday || [])}${mini('Entry month', r.month || [])}</div>`;
    if (r.R) {
      const RR = r.R, rr = (lab, x) => !x || !x.n ? `<tr><td>${esc(lab)}</td><td class="r">0</td><td colspan="4"></td></tr>` : `<tr><td>${esc(lab)}</td><td class="r">${x.n}</td><td class="r ${cls(x.avgR)}"><b>${ppN(x.avgR, 3)}</b></td><td class="r">${ppPc(x.win)}</td><td class="r">${ppPc(x.stop)}</td><td class="r ${cls(x.sumR)}">${x.sumR}</td></tr>`;
      const tb = (title, rows) => `<div style="overflow:auto"><h3 style="margin:0 0 6px">${title}</h3><table class="tbl"><thead><tr><th></th><th class="r">Trades</th><th class="r">Avg R</th><th class="r">Win</th><th class="r">Stopped</th><th class="r">Total R</th></tr></thead><tbody>${rows}</tbody></table></div>`;
      const I = r.intraday || {};
      h += `<div class="bd note">Intraday: 5-minute bars from ${esc(r.dataFrom || '')} · ${I.range_min}-min range, ${esc(I.direction)}, ${esc(I.entry)} entry, stop ${esc(I.stop.type === 'atr' ? I.stop.mult + '× ATR(' + I.stop.n + ')' : I.stop.type === 'pct' ? I.stop.pct + '%' : 'the range')}${I.target_r ? `, target ${I.target_r}R` : ''}, flat ${esc(I.exit_time)} · top ${I.top_n} by relative volume ≥ ${I.rvol_min} · ${I.risk_pct}% risk, ≤ ${I.max_lev}× leverage. A bar holding both the entry and the stop counts as stopped.</div>
        <div class="bd" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:14px">
        ${tb('R per trade', rr('All', RR.all) + rr(`Before ${sy}`, RR.pre) + rr(`After ${sy}`, RR.post) + (RR.side || []).map(x => rr(x.key, x)).join(''))}
        ${tb('By relative volume', (RR.rvol || []).map(x => rr(x.key, x)).join(''))}
        ${tb('By entry time', (RR.time || []).map(x => rr(x.key, x)).join(''))}
        ${tb('By year', (RR.year || []).map(x => rr(x.key, x)).join(''))}</div>`;
    }
    if ((r.variants || []).length) h += `<div class="bd" style="overflow:auto"><h3 style="margin:0 0 6px">Variants</h3><table class="tbl"><thead><tr><th></th><th class="r">CAGR</th><th class="r">Sharpe</th><th class="r">Sharpe before</th><th class="r">Sharpe after</th><th class="r">Max DD</th><th class="r">Trades</th><th></th></tr></thead><tbody>
      ${r.variants.map((x, i) => x.error ? `<tr><td>${esc(x.name)}</td><td colspan="7" class="loss">${esc(x.error)}</td></tr>` : `<tr><td>${esc(x.name)}</td><td class="r ${cls(x.port.all.cagr)}">${ppPc(x.port.all.cagr)}</td><td class="r"><b>${ppN(x.port.all.sharpe)}</b></td><td class="r">${ppN(x.port.pre.sharpe)}</td><td class="r">${ppN(x.port.post.sharpe)}</td><td class="r loss">${ppPc(x.port.all.mdd)}</td><td class="r">${(x.trades || {}).n ?? ''}</td><td><button class="btn" data-ppv="${i}">Load spec</button></td></tr>`).join('')}</tbody></table></div>`;
    const now = r.now || [], op = r.open || [];
    h += `<div class="bd"><h3 style="margin:0 0 6px">Now</h3>${r.holding ? `<div>Holding (last rebalance): <b>${esc(r.holding.join(', ') || 'nothing')}</b></div>` : ''}
      ${r.nowLabel ? `<div>${esc(r.nowLabel)}: ${now.map(x => `<b>${esc(x.sym)}</b> ${x.rvol}× ${x.side ? `<span class="${cls(x.R)}">${esc(x.side)} ${ppN(x.R)}R</span>` : '<span class="dim">no trade</span>'}`).join(' · ') || '—'}</div>`
        : now.length ? `<div>Entry signal on the last close: ${now.map(x => `<b class="gain">${esc(x.sym)}</b> ${x.close}`).join(' · ')}</div>` : r.spec.mode === 'signal' ? '<div class="dim">No entry signal on the last close.</div>' : ''}
      ${op.length && r.spec.mode === 'signal' ? `<div>Open: ${op.map(t => `${esc(t.sym)} since ${esc(t.entry)} (${ppPc(t.ret)})`).join(' · ')}</div>` : ''}</div>`;
    h += `<div class="bd"><button class="btn" data-ppb="csv">Export trades (CSV)</button> <span class="dim">${(r.list || []).length} closed trades</span></div>`;
  }
  const spec = P.spec != null ? P.spec : JSON.stringify(p.spec || {}, null, 1);
  h += `<div class="bd"><h3 style="margin:0 0 6px">Strategy spec <span class="dim" style="font-size:13px;font-weight:normal">edit and run again (rule language: signal / rotation / intraday (5-min ORB), sma ema rsi atr roc zscore vol ibs gap dow dom …, "sym" for another ticker)</span></h3>
    <textarea id="pp-spec" rows="12" style="width:100%;font-family:monospace;font-size:12px">${esc(spec)}</textarea>
    <div style="margin-top:6px"><button class="btn primary" data-ppb="rerun">Run this spec</button> <button class="btn" data-ppb="specreset">Back to the paper's</button></div></div>
    <div class="bd"><h3 style="margin:0 0 6px">My notes</h3><textarea id="pp-note" rows="3" style="width:100%">${esc(it.note || '')}</textarea></div></section>`;
  return h;
}

async function ppUpload(files) {
  const P = S.pp;
  for (const f of files) {
    if (!/\.pdf$/i.test(f.name) && f.type !== 'application/pdf') { toast(f.name + ': not a PDF.'); continue; }
    if (f.size > 32 * 1024 * 1024) { toast(f.name + ': over 32 MB.'); continue; }
    const id = [...crypto.getRandomValues(new Uint8Array(5))].map(b => b.toString(16).padStart(2, '0')).join('');
    const buf = new Uint8Array(await f.arrayBuffer()), CH = 3 * 1024 * 1024, n = Math.ceil(buf.length / CH);
    for (let i = 0; i < n; i++) {
      P.busy = `Uploading ${f.name} (${i + 1}/${n})…`; ppRender();
      const part = buf.subarray(i * CH, (i + 1) * CH); let s = '';
      for (let k = 0; k < part.length; k += 0x8000) s += String.fromCharCode.apply(null, part.subarray(k, k + 0x8000));
      await api('/papers/upload', { method: 'POST', body: { id, i, data: btoa(s) } });
    }
    await api('/papers', { method: 'POST', body: { id, parts: n, name: f.name.replace(/\.pdf$/i, ''), model: P.model } });
  }
  P.busy = ''; ppLoad();
}

document.addEventListener('input', e => {
  const t = e.target, P = S.pp; if (!t || !t.id) return;
  if (t.id === 'pp-url') P.url = t.value;
  if (t.id === 'pp-text') P.text = t.value;
  if (t.id === 'pp-name') P.name = t.value;
  if (t.id === 'pp-spec') P.spec = t.value;
});
document.addEventListener('change', async e => {
  const t = e.target, P = S.pp; if (!t) return;
  if (t.id === 'pp-model') P.model = t.value;
  if (t.id === 'pp-file' && t.files.length) { try { await ppUpload([...t.files]); } catch (err) { P.busy = ''; toast(err.message); ppRender(); } }
  if (t.id === 'pp-note' && P.open) { try { await api(`/papers/${P.open}/note`, { method: 'POST', body: { note: t.value } }); toast('Saved.'); } catch (err) { toast(err.message); } }
  if (t.dataset && t.dataset.ppf) { if (t.dataset.ppf === 'by') P.by = t.value; else P.f[t.dataset.ppf] = t.value; ppRender(); }
});
document.addEventListener('dragover', e => { if (e.target.closest && e.target.closest('#pp-drop')) { e.preventDefault(); e.target.closest('#pp-drop').style.borderColor = '#4da3ff'; } });
document.addEventListener('drop', async e => {
  const z = e.target.closest && e.target.closest('#pp-drop'); if (!z) return;
  e.preventDefault();
  try { await ppUpload([...e.dataTransfer.files]); } catch (err) { S.pp.busy = ''; toast(err.message); ppRender(); }
});
document.addEventListener('click', async e => {
  const P = S.pp, o = e.target.closest && e.target.closest('[data-ppo]');
  if (o && $('#sw-body') && S.sw.kind === 'papers') {
    e.preventDefault(); P.open = o.dataset.ppo; P.spec = null; P.year = null;
    try { P.d = await api('/papers/' + P.open); } catch (err) { return toast(err.message); }
    ppRender(); const dd = $('#pp-detail'); if (dd) dd.scrollIntoView({ behavior: 'smooth' }); return;
  }
  const yb = e.target.closest && e.target.closest('[data-ppy]');
  if (yb) { P.year = yb.dataset.ppy; ppRender(); const o2 = $('#pp-out'); if (o2) o2.scrollIntoView({ behavior: 'smooth' }); return; }
  const vb = e.target.closest && e.target.closest('[data-ppv]');
  if (vb && P.d && P.d.res) { P.spec = JSON.stringify(P.d.res.variants[+vb.dataset.ppv].spec, null, 1); ppRender(); return; }
  const b = e.target.closest && e.target.closest('[data-ppb]'); if (!b) return;
  const a = b.dataset.ppb;
  try {
    if (a === 'url') { if (!P.url.trim()) return toast('Paste a link.'); await api('/papers', { method: 'POST', body: { url: P.url.trim(), model: P.model } }); P.url = ''; return ppLoad(); }
    if (a === 'text') { await api('/papers', { method: 'POST', body: { text: P.text, name: P.name, model: P.model } }); P.text = ''; P.name = ''; return ppLoad(); }
    if (a === 'synth') { await api('/papers/synth', { method: 'POST' }); return ppLoad(); }
    if (a === 'yearclose') { e.preventDefault(); P.year = null; return ppRender(); }
    if (a === 'lessons') { P.allLessons = !P.allLessons; return ppRender(); }
    if (a === 'process') { await api('/papers/process', { method: 'POST' }); return ppLoad(); }
    if (a === 'close') { P.open = null; P.d = null; P.spec = null; return ppRender(); }
    if (a === 'del') { if (!confirm('Delete this paper and its results?')) return; await api('/papers/' + P.open, { method: 'DELETE' }); P.open = null; P.d = null; return ppLoad(); }
    if (a === 'reread' || a === 'verdict') { P.d = await api(`/papers/${P.open}/${a}`, { method: 'POST' }); return ppLoad(true); }
    if (a === 'specreset') { P.spec = null; return ppRender(); }
    if (a === 'rerun') {
      let spec; try { spec = JSON.parse($('#pp-spec').value); } catch (err) { return toast('The spec is not valid JSON: ' + err.message); }
      P.d = await api(`/papers/${P.open}/rerun`, { method: 'POST', body: { spec } }); P.spec = null; return ppLoad(true);
    }
    if (a === 'csv') {
      const r = P.d && P.d.res; if (!r) return;
      const rows = ['symbol,side,entry,exit,in,out,return,days,why,R,rvol,time_in,time_out', ...(r.list || []).map(t => [t.sym, t.side, t.entry, t.exit, t.px, t.xp, t.ret, t.days, t.why, t.R ?? '', t.rvol ?? '', t.in ?? '', t.out ?? ''].join(','))];
      const u = URL.createObjectURL(new Blob([rows.join('\n')], { type: 'text/csv' }));
      const l = document.createElement('a'); l.href = u; l.download = 'paper_trades.csv'; l.click(); URL.revokeObjectURL(u);
    }
  } catch (err) { toast(err.message); }
});
