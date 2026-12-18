// Top bar clock (Pacific time) with the countdown to the opening bell / the close, as on a trading platform.
// NYSE hours 9:30-16:00 New York (6:30 am - 1 pm PT); holidays and 1 pm early closes below.
const HOLI = new Set(['2026-12-25', '2027-01-01', '2027-01-18', '2027-02-15', '2027-03-26', '2027-05-31', '2027-06-18', '2027-07-05',
  '2027-09-06', '2027-11-25', '2027-12-24', '2028-01-17', '2028-02-21', '2028-04-14', '2028-05-29', '2028-06-19', '2028-07-04',
  '2028-09-04', '2028-11-23', '2028-12-25']);
const EARLY = new Set(['2026-12-24', '2027-11-26', '2028-07-03', '2028-11-24']);    // the close at 1 pm New York
const nyParts = t => Object.fromEntries(new Intl.DateTimeFormat('en-US', { timeZone: 'America/New_York', hourCycle: 'h23',
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', weekday: 'short' })
  .formatToParts(t).map(p => [p.type, p.value]));
// the UTC ms of a New York wall time on day `ymd` (handles DST)
function nyTime(ymd, h, m) {
  const guess = Date.UTC(+ymd.slice(0, 4), +ymd.slice(5, 7) - 1, +ymd.slice(8, 10), h, m);
  const p = nyParts(guess), asUtc = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute);
  return guess - (asUtc - guess);
}
const ymdOf = t => { const p = nyParts(t); return `${p.year}-${p.month}-${p.day}`; };
const tradingDay = ymd => { const wd = new Date(ymd + 'T12:00:00Z').getUTCDay(); return wd > 0 && wd < 6 && !HOLI.has(ymd); };
const addDay = ymd => new Date(Date.parse(ymd + 'T12:00:00Z') + 864e5).toISOString().slice(0, 10);
function session(now) {
  let d = ymdOf(now);
  for (let i = 0; i < 10; i++, d = addDay(d)) {
    if (!tradingDay(d)) continue;
    const open = nyTime(d, 9, 30), close = nyTime(d, EARLY.has(d) ? 13 : 16, 0);
    if (now < open) return { state: now >= nyTime(d, 4, 0) && i === 0 ? 'pre' : 'closed', at: open };
    if (now < close) return { state: 'open', at: close, early: EARLY.has(d) };
  }
  return { state: 'closed', at: null };
}
const dur = ms => { const s = Math.max(0, Math.floor(ms / 1000)), d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60), x = s % 60;
  const p2 = n => String(n).padStart(2, '0'); return d ? `${d}d ${h}h ${p2(m)}m` : `${h}:${p2(m)}:${p2(x)}`; };
const pt = new Intl.DateTimeFormat('en-US', { timeZone: 'America/Los_Angeles', hour: 'numeric', minute: '2-digit', second: '2-digit' });
const ptDay = new Intl.DateTimeFormat('en-US', { timeZone: 'America/Los_Angeles', weekday: 'short', hour: 'numeric', minute: '2-digit' });

export function startClock(el) {
  if (!el) return;
  const tick = () => {
    const now = Date.now(), s = session(now);
    const what = s.state === 'open' ? `<i class="ck-dot open"></i>Market open · closes in <b>${dur(s.at - now)}</b>${s.early ? ' (early close)' : ''}`
      : s.at ? `<i class="ck-dot ${s.state}"></i>${s.state === 'pre' ? 'Pre-market' : 'Closed'} · opening bell in <b>${dur(s.at - now)}</b>` : 'Closed';
    el.innerHTML = `<span class="ck-time">${pt.format(now)} PT</span><span class="ck-sep"></span>${what}`;
    el.title = s.at ? `${s.state === 'open' ? 'Close' : 'Opening bell'}: ${ptDay.format(s.at)} PT` : '';
  };
  tick(); setInterval(tick, 1000);
}
export const _session = session;   // tests
