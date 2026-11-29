"""Options flow before each earnings release: who was positioned, and which way, the session before the release.

For every release of the earnings study (Earnings SPY / QQQ) since the Unusual Whales history starts: the option chains
(calls and puts expiring within 30 days, Unusual Whales stock/{T}/option-contracts by date, cached — shared with
"Before the jumps") of the release's base day (the last close before the reaction: the day before a pre-market release,
the release day for an after-close one). Measures, known before the release:
  - ofImplied: the move the options priced: the first expiry on / after day 0, the at-the-money call + put (average
    fills) ÷ the price;
  - far contracts: strikes beyond 1.5 x that implied move (calls above, puts below), that expiry or the next, bought
    (ask-side >= 50%): ofFarCall / ofFarPut premium, ofFarLean = (calls - puts) ÷ (calls + puts);
  - ofLean: all out-of-the-money premium bought at the ask, (calls - puts) ÷ (calls + puts);
  - ofVolOi: volume ÷ open interest of the contracts expiring right after the release (new positions);
  - against the same stock's previous releases (up to 8, at least 3): ofFarLeanZ, ofLeanZ, ofFarZ (log of far call +
    put premium) — unusual for that stock's earnings, not just big.
  - ofIvr / ofIv: the IV rank (0-100, 1 year) and IV on the base day (Unusual Whales iv-rank, shared with IV crush);
  - gamma: each contract's implied volatility from its average fill (Black-Scholes), its gamma x open interest x 100 x
    S² x 1% (dollar gamma per 1% move), calls +, puts − (dealers short the calls / long the puts bought, the usual
    reading), summed by strike over the expiries within 30 days. ofCallWall: the strike at / above the price with the
    most call gamma, as a distance (K ÷ S − 1); ofPutWall the same below with puts; ofCallWallImp / ofPutWallImp those
    distances ÷ the implied move (< 1: the wall sits inside the expected move); ofNetGex = (call − put) ÷ (call + put).
  - the IV run-up: ofIvRise5 / ofIvRise10 / ofIvRise20 = IV on the base day ÷ IV 5 / 10 / 20 sessions before − 1;
    ofIvVsBase = IV on the base day ÷ the stock's own baseline − 1, the baseline being the median IV of the sessions
    65 to 15 before the base day (at least 30 of them: before the run-up starts);
  - the summary ranks them (Spearman) against the size of the move: |gap|, |base -> day-0 close| and |gap| ÷ implied.
They join the release rows as signals (fundamentals.NUM_SIGNALS), so the strategy backtest's and the real-option
"what separates winners from losers" tables rank them like every other signal, train and test halves included. The
summary here: the day-0 open -> close move (an entry at the open, after the IV crush) and the gap, by the lean, and the
realized move ÷ the implied move."""
import math
import time
from datetime import date, timedelta

import space
import store
from util import BadRequest, iso, now_ny

START = "2023-12-01"
SIGNALS = [("ofLean", "Options before the release: lean of out-of-the-money buying (calls − puts)"),
           ("ofFarLean", "Options before the release: lean of far, bought contracts (calls − puts)"),
           ("ofFarCall", "Options before the release: far calls bought ($)"), ("ofFarPut", "Options before the release: far puts bought ($)"),
           ("ofImplied", "Options before the release: implied move"), ("ofVolOi", "Options before the release: volume ÷ open interest, post-release expiry"),
           ("ofLeanZ", "Options before the release: lean vs its previous releases (z)"),
           ("ofFarLeanZ", "Options before the release: far lean vs its previous releases (z)"),
           ("ofFarZ", "Options before the release: far premium vs its previous releases (z)"),
           ("ofIvr", "Options before the release: IV rank (1 year)"), ("ofIv", "Options before the release: implied volatility"),
           ("ofNetGex", "Options before the release: net gamma (calls − puts) ÷ total"),
           ("ofCallWall", "Options before the release: call gamma wall, distance above"), ("ofPutWall", "Options before the release: put gamma wall, distance below"),
           ("ofCallWallImp", "Options before the release: call wall ÷ implied move"), ("ofPutWallImp", "Options before the release: put wall ÷ implied move"),
           ("ofIvRise5", "Options before the release: IV rise over 5 sessions"), ("ofIvRise10", "Options before the release: IV rise over 10 sessions"),
           ("ofIvRise20", "Options before the release: IV rise over 20 sessions"), ("ofIvVsBase", "Options before the release: IV vs the stock's own baseline")]
VER = 3
RUNUP = ("ofIvRise5", "ofIvRise10", "ofIvRise20", "ofIvVsBase", "ofIvr", "ofImplied")
KEYS = [k for k, _ in SIGNALS]


def _key(sub):
    return f"{space.pre(sub)}/earnflow"


R = 0.04


def _iv(px, S, K, T, call):
    """Implied volatility of a fill (bisection), None when the price is below intrinsic or nonsensical."""
    from ivcrush import bs
    if px <= 0 or T <= 0 or px <= max(0.0, (S - K) if call else (K - S)) * 0.999:
        return None
    lo, hi = 0.01, 6.0
    if bs(S, K, T, hi, R, call) < px:
        return None
    for _ in range(50):
        m = (lo + hi) / 2
        lo, hi = (m, hi) if bs(S, K, T, m, R, call) < px else (lo, m)
    return (lo + hi) / 2


def _gamma(S, K, T, v):
    d1 = (math.log(S / K) + (R + v * v / 2) * T) / (v * math.sqrt(T))
    return math.exp(-d1 * d1 / 2) / math.sqrt(2 * math.pi) / (S * v * math.sqrt(T))


def gamma_walls(calls, puts, S, base):
    """(call wall K, put wall K, call gamma $, put gamma $) — see the module notes."""
    b = date.fromisoformat(base)
    by = {}
    tot = [0.0, 0.0]
    for i, rows in enumerate((calls, puts)):
        for x in rows:
            K, oi, avg = x[2], x[4], x[6]
            if not oi or not avg or K <= 0:
                continue
            T = max((date.fromisoformat(x[1]) - b).days, 0.5) / 365
            v = _iv(avg, S, K, T, i == 0)
            if not v:
                continue
            g = _gamma(S, K, T, v) * oi * 100 * S * S * 0.01
            by.setdefault(K, [0.0, 0.0])[i] += g
            tot[i] += g
    cw = max(((g[0], K) for K, g in by.items() if K >= S and g[0] > 0), default=None)
    pw = max(((g[1], K) for K, g in by.items() if K <= S and g[1] > 0), default=None)
    return (cw[1] if cw else None), (pw[1] if pw else None), tot[0], tot[1]


def measures(calls, puts, S, day0, base=None, ivr=None):
    """See the module notes. calls / puts: [[occ, exp, K, vol, oi, ask, avg, sweep]]; ivr: (rank, iv) of the base day."""
    exps = sorted({x[1] for x in calls + puts if x[1] >= day0})
    if not exps or not S:
        return None
    e0 = exps[0]
    near = lambda rows: min((x for x in rows if x[1] == e0 and x[6] > 0), key=lambda x: abs(x[2] - S), default=None)
    c0, p0 = near(calls), near(puts)
    imp = (c0[6] + p0[6]) / S if c0 and p0 else None
    use = set(exps[:2])
    band = 1.5 * (imp or 0.05)
    bought = lambda x: x[3] and x[5] / x[3] >= 0.5
    fc = sum(x[3] * x[6] * 100 for x in calls if x[1] in use and x[2] >= S * (1 + band) and bought(x))
    fp = sum(x[3] * x[6] * 100 for x in puts if x[1] in use and x[2] <= S * (1 - band) and bought(x))
    oc = sum(x[5] * x[6] * 100 for x in calls if x[2] > S)
    op = sum(x[5] * x[6] * 100 for x in puts if x[2] < S)
    v0 = sum(x[3] for x in calls + puts if x[1] == e0)
    oi0 = sum(x[4] for x in calls + puts if x[1] == e0)
    q = lambda a, b: round((a - b) / (a + b), 4) if a + b > 0 else None
    out = {"ofImplied": round(imp, 4) if imp else None, "ofFarCall": round(fc), "ofFarPut": round(fp), "ofFarLean": q(fc, fp), "ofLean": q(oc, op),
           "ofVolOi": round(v0 / oi0, 3) if oi0 else None, "_far": math.log1p(fc + fp), "v": VER}
    if ivr:
        out.update({k: v for k, v in ivr.items() if v is not None})
    if base:
        cw, pw, gc, gp = gamma_walls(calls, puts, S, base)
        out["ofNetGex"] = q(gc, gp)
        if cw:
            out["ofCallWall"] = round(cw / S - 1, 4)
            out["ofCallWallImp"] = round(out["ofCallWall"] / imp, 3) if imp else None
        if pw:
            out["ofPutWall"] = round(pw / S - 1, 4)
            out["ofPutWallImp"] = round(-out["ofPutWall"] / imp, 3) if imp else None
    return out


def ivr_on(rows, day):
    """IV rank, IV, the IV run-up and IV vs the baseline on the last day on / before `day` (within 5 days), from
    [[date, close, rank, iv]]. None when there's no such day."""
    import bisect
    ds = [r[0] for r in rows]
    i = bisect.bisect_right(ds, day) - 1
    if i < 0 or (date.fromisoformat(day) - date.fromisoformat(ds[i])).days > 5:
        return None
    iv = rows[i][3]
    out = {"ofIvr": rows[i][2], "ofIv": iv}
    if iv:
        for n in (5, 10, 20):
            p = rows[i - n][3] if i - n >= 0 else None
            out[f"ofIvRise{n}"] = round(iv / p - 1, 4) if p else None
        base = sorted(r[3] for r in rows[max(0, i - 65):max(0, i - 15)] if r[3])
        out["ofIvVsBase"] = round(iv / base[len(base) // 2] - 1, 4) if len(base) >= 30 else None
    return out


def _ivr_rows(tok, sym, need):
    """The stock's IV rank history (ivc/uw/<SYM>, the IV crush download), fetched when missing or not reaching `need`."""
    import ivcrush
    rows = store.get_json(f"ivc/uw/{sym}")
    if rows is None or (rows and rows[-1][0] < need and store.get_json(f"ivc/uwf/{sym}") != need):
        try:
            rows = ivcrush.iv_series(tok, sym, (store.get_json("ivc/uwix") or {}).get("way") or "date+1y")
        except Exception as e:
            print("earnflow ivr", sym, e)
            rows = rows or []
        store.put_json(f"ivc/uw/{sym}", rows)
        store.put_json(f"ivc/uwf/{sym}", need)        # asked up to `need`: not again for the same releases
    return rows or []


def _z(v, prev):
    prev = [p for p in prev if p is not None]
    if v is None or len(prev) < 3:
        return None
    m = sum(prev) / len(prev)
    sd = math.sqrt(sum((p - m) ** 2 for p in prev) / (len(prev) - 1))
    return round((v - m) / sd, 3) if sd > 0 else None


def run_job(sub, prog, deadline):
    """Every release since START: its base day's chains (cached), its measures; then the z vs its previous releases."""
    import ivcrush
    import uoarev
    import uwhales
    tok = uwhales.token(sub)
    rows = (store.get_json(f"{space.pre(sub)}/study_rows") or {}).get("rows") or []
    if not rows:
        raise BadRequest("Run the event study first.")
    key = _key(sub)
    st = store.get_json(key) or {}
    vals = st.get("vals") or {}
    stale = lambda k: k not in vals or (vals[k] or {}).get("v") != VER     # measured by an older version: again (chains cached)
    todo = [r for r in rows if r.get("base") and r.get("day0") and r["base"] >= START and stale(f"{r['sym']}|{r['day0']}")]
    from concurrent.futures import ThreadPoolExecutor
    last = now_ny().strftime("%Y-%m-%d")
    closes, ivrs = {}, {}
    for sym in sorted({r["sym"] for r in todo[:400]}):  # price and IV rank files per stock, before the threads (no shared writes)
        if time.time() > deadline:
            break
        closes[sym] = ivcrush.stock_daily(sub, sym, last)[1]
        ivrs[sym] = _ivr_rows(tok, sym, max(r["base"] for r in todo if r["sym"] == sym))

    def one(r):
        try:
            calls = uoarev.chain_day(tok, r["sym"], r["base"], "call", 30)
            puts = uoarev.chain_day(tok, r["sym"], r["base"], "put", 30)
        except BadRequest as e:
            return r, ("denied" if "403" in str(e) else None)
        S = (closes.get(r["sym"]) or {}).get(r["base"])
        return r, measures(calls, puts, S, r["day0"], r["base"], ivr_on(ivrs.get(r["sym"]) or [], r["base"])) if S else None
    denied = st.get("denied", 0)
    todo = [r for r in todo if r["sym"] in closes]
    with ThreadPoolExecutor(6) as ex:
        for i in range(0, len(todo), 30):
            if time.time() > deadline:
                break
            prog(f"Options before the releases: {len(vals) + 1}–{len(vals) + min(30, len(todo) - i)} of {len(vals) + len(todo) - i}")
            for r, m in ex.map(one, todo[i:i + 30]):
                if m == "denied":
                    denied += 1
                vals[f"{r['sym']}|{r['day0']}"] = m if isinstance(m, dict) else {"v": VER}
    st.update(vals=vals, denied=denied, at=iso(now_ny()))
    store.put_json(key, st)
    if any(r.get("base") and r.get("day0") and r["base"] >= START and stale(f"{r['sym']}|{r['day0']}") for r in rows):
        return False
    # the z-scores: each release against the same stock's previous ones (up to 8)
    by = {}
    for k in sorted(vals, key=lambda k: k.split("|")[1]):
        by.setdefault(k.split("|")[0], []).append(k)
    for sym, ks in by.items():
        for i, k in enumerate(ks):
            v = vals[k]
            if not v.get("ofImplied"):
                continue
            prev = [vals[p] for p in ks[max(0, i - 8):i] if vals[p].get("ofImplied")]
            v["ofLeanZ"] = _z(v.get("ofLean"), [p.get("ofLean") for p in prev])
            v["ofFarLeanZ"] = _z(v.get("ofFarLean"), [p.get("ofFarLean") for p in prev])
            v["ofFarZ"] = _z(v.get("_far"), [p.get("_far") for p in prev])
    st["vals"] = vals
    st["summary"] = summary(merge(sub, rows))
    store.put_json(key, st)
    return True


def merge(sub, rows):
    """The measures onto the release rows (in place); returns the rows."""
    vals = (store.get_json(_key(sub)) or {}).get("vals") or {}
    if not vals:
        return rows
    for r in rows:
        v = vals.get(f"{r.get('sym')}|{r.get('day0')}")
        if v:
            for k in KEYS:
                if v.get(k) is not None:
                    r[k] = v[k]
    return rows


def summary(rows):
    """By thirds of the lean: day-0 open -> close (entry at the open), the gap, and realized ÷ implied move."""
    import backtest
    xs = [r for r in rows if r.get("ofImplied")]
    out = {"n": len(xs)}
    if len(xs) < 30:
        return out
    rr = [abs(r["gap"]) / r["ofImplied"] for r in xs if r.get("gap") is not None and r["ofImplied"] > 0]
    out["realizedVsImplied"] = round(sorted(rr)[len(rr) // 2], 3) if rr else None
    out["beatImplied"] = round(sum(1 for x in rr if x > 1) / len(rr), 3) if rr else None
    up = [r for r in xs if (r.get("r1") or 0) > 0 and r.get("ofCallWall") is not None]
    dn = [r for r in xs if (r.get("r1") or 0) < 0 and r.get("ofPutWall") is not None]
    if up:
        out["callWallHeld"] = round(sum(1 for r in up if r["r1"] <= r["ofCallWall"]) / len(up), 3)
    if dn:
        out["putWallHeld"] = round(sum(1 for r in dn if r["r1"] >= r["ofPutWall"]) / len(dn), 3)
    out["nUp"], out["nDn"] = len(up), len(dn)
    hi = [abs(r["gap"]) / r["ofImplied"] for r in xs if r.get("gap") is not None and (r.get("ofIvr") or 0) >= 50]
    lo = [abs(r["gap"]) / r["ofImplied"] for r in xs if r.get("gap") is not None and r.get("ofIvr") is not None and r["ofIvr"] < 50]
    med = lambda a: round(sorted(a)[len(a) // 2], 3) if a else None
    out["rviHighIvr"], out["rviLowIvr"] = med(hi), med(lo)
    out["corr"] = corr(xs)
    for k in ("ofLean", "ofFarLean", "ofLeanZ", "ofFarLeanZ", "ofIvr", "ofNetGex", "ofCallWallImp", "ofPutWallImp", "ofIvRise10", "ofIvVsBase"):
        ps = sorted(((r[k], r) for r in xs if r.get(k) is not None), key=lambda p: p[0])
        if len(ps) < 30:
            continue
        n = len(ps)
        th = []
        for a, b in ((0, n // 3), (n // 3, 2 * n // 3), (2 * n // 3, n)):
            part = [r for _, r in ps[a:b]]
            o2c = [v for v in (backtest._o2c(r) for r in part) if v is not None]
            gap = [r["gap"] for r in part if r.get("gap") is not None]
            ag = [abs(r["gap"]) for r in part if r.get("gap") is not None]
            rv = [abs(r["gap"]) / r["ofImplied"] for r in part if r.get("gap") is not None and r["ofImplied"] > 0]
            th.append({"lo": ps[a][0], "hi": ps[b - 1][0], "n": len(part), "o2c": round(sum(o2c) / len(o2c), 5) if o2c else None,
                       "o2cUp": round(sum(1 for v in o2c if v > 0) / len(o2c), 3) if o2c else None,
                       "absGap": round(sum(ag) / len(ag), 5) if ag else None, "rvi": round(sorted(rv)[len(rv) // 2], 3) if rv else None,
                       "gap": round(sum(gap) / len(gap), 5) if gap else None, "gapUp": round(sum(1 for v in gap if v > 0) / len(gap), 3) if gap else None})
        out[k] = th
    return out


def _job():
    return "earnflow" if space.get() == "spy" else f"earnflow-{space.get()}"


def _rank(a):
    o = sorted(range(len(a)), key=lambda i: a[i])
    r = [0.0] * len(a)
    i = 0
    while i < len(o):
        j = i
        while j + 1 < len(o) and a[o[j + 1]] == a[o[i]]:
            j += 1
        for k in range(i, j + 1):
            r[o[k]] = (i + j) / 2
        i = j + 1
    return r


def spearman(x, y):
    """(rho, t, n) of the rank correlation; None under 20 pairs."""
    n = len(x)
    if n < 20:
        return None
    rx, ry = _rank(x), _rank(y)
    mx, my = sum(rx) / n, sum(ry) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx, sy = math.sqrt(sum((a - mx) ** 2 for a in rx)), math.sqrt(sum((b - my) ** 2 for b in ry))
    if not sx or not sy:
        return None
    rho = sxy / sx / sy
    t = rho * math.sqrt((n - 2) / max(1e-12, 1 - rho * rho))
    return {"rho": round(rho, 3), "t": round(t, 2), "n": n}


def corr(xs):
    """Each run-up measure vs the size of the move: |gap|, |base -> day-0 close| (r1) and |gap| ÷ implied move;
    with the first and second half of the releases (by date) separately: a sign that holds in both is more than luck."""
    ys = {"absGap": lambda r: abs(r["gap"]) if r.get("gap") is not None else None,
          "absR1": lambda r: abs(r["r1"]) if r.get("r1") is not None else None,
          "rvi": lambda r: abs(r["gap"]) / r["ofImplied"] if r.get("gap") is not None and r.get("ofImplied") else None}
    mid = sorted(r["day0"] for r in xs)[len(xs) // 2] if xs else ""
    out = []
    for k in RUNUP:
        row = {"key": k}
        for yk, f in ys.items():
            ps = [(r[k], f(r), r["day0"] < mid) for r in xs if r.get(k) is not None and f(r) is not None]
            row[yk] = spearman([p[0] for p in ps], [p[1] for p in ps])
            if yk == "absGap":
                a = [p for p in ps if p[2]]
                b = [p for p in ps if not p[2]]
                row["h1"] = spearman([p[0] for p in a], [p[1] for p in a])
                row["h2"] = spearman([p[0] for p in b], [p[1] for p in b])
        out.append(row)
    return out


def view(sub):
    import jobs
    st = store.get_json(_key(sub)) or {}
    j = jobs.status(sub, _job())
    if j.get("status") == "running" and j.get("at", "") < iso(now_ny() - timedelta(minutes=20)):
        j["stale"] = True
    vals = st.get("vals") or {}
    return {"n": sum(1 for v in vals.values() if v.get("ofImplied")), "tried": len(vals), "denied": st.get("denied", 0), "at": st.get("at"),
            "summary": st.get("summary"), "job": j}


def start(sub):
    import jobs
    import uwhales
    uwhales.token(sub)
    return jobs.start(sub, _job(), "earnflow", {})
