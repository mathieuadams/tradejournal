"""Before the jumps: work backward from big moves to the options traded the day before.

1. Jumps: every day a stock of the S&P 500 or the Nasdaq-100 closed >= `jump` above the previous close (calls side; puts
   side: <= -`jump`), since the start of the Unusual Whales history (FMP daily closes). A jump within one trading day of
   an earnings release (FMP earnings dates) is left out: a known event, not a tip.
2. Controls: for each jump, `ctrl` other days of the same stock, picked at random (seeded) among its ordinary days (no
   jump, no earnings, within 3 days of nothing) — the days a pattern must NOT show up on.
3. For each jump and control day, the option chain of the trading day before (Unusual Whales stock/{T}/option-contracts
   with date, one type, expiring within `maxDte` days): per contract volume, open interest, ask-side volume, average
   price, sweep volume. Kept in store uoa/ch/<T>/<day>/<C|P>.
4. Measures of the day before, on the out-of-the-money contracts of that side:
   - far volume: contracts >= `farSd` standard deviations out of the money (the stock's 20-day daily volatility x
     sqrt(trading days to expiry)) and priced <= `cheap`, bought (ask-side share >= 0.5);
   - their share of the day's volume of that side; their premium; volume / open interest; the ask-side share;
   - the ladder: how many of those strikes traded >= 5x their open interest;
   - the same measures for all out-of-the-money contracts.
5. For each measure and threshold: the share of jumps flagged (coverage), the share of control days flagged, the lift
   (how much more often before a jump), and the hit rate scaled to the real share of jump days (precision)."""
import math
import random
import time
from datetime import date, timedelta

import store
from util import BadRequest, iso, now_ny

DEFAULT = {"side": "call", "jump": 0.05, "maxDte": 10, "farSd": 1.5, "cheap": 0.5, "ctrl": 2, "from": "2024-01-01", "universe": "spx_ndx"}
MEASURES = [("farVol", "Far, cheap, bought: contracts"), ("farShare", "Far, cheap, bought: share of the side's volume"),
            ("farPrem", "Far, cheap, bought: premium ($)"), ("ladder", "Ladder: far strikes at >= 5× open interest"),
            ("farVolOi", "Far, cheap, bought: volume ÷ open interest"), ("otmAsk", "Out of the money: ask-side share"),
            ("otmVolOi", "Out of the money: volume ÷ open interest"), ("sideShare", "Side's share of all short-dated volume"),
            ("otmSweep", "Out of the money: sweep share"), ("farRel", "Far, cheap, bought premium ÷ the stock's usual daily premium (20 d)"),
            ("premRel", "Side's premium ÷ its 20-day average"), ("volRel", "Side's volume ÷ its 20-day average"),
            ("askRel", "Side's ask-side volume ÷ its 20-day average")]


def clean(cfg):
    c = {**DEFAULT, **{k: v for k, v in (cfg or {}).items() if k in DEFAULT}}
    for k, lo, hi in (("jump", 0.01, 0.5), ("maxDte", 1, 45), ("farSd", 0, 10), ("cheap", 0.01, 20), ("ctrl", 1, 5)):
        try:
            c[k] = max(lo, min(hi, float(c[k])))
        except (TypeError, ValueError):
            c[k] = DEFAULT[k]
    c["maxDte"], c["ctrl"] = int(c["maxDte"]), int(c["ctrl"])
    c["side"] = "put" if c["side"] == "put" else "call"
    c["universe"] = c["universe"] if c["universe"] in ("spx", "ndx", "spx_ndx") else "spx_ndx"
    f = str(c["from"])[:10]
    c["from"] = f if len(f) == 10 else DEFAULT["from"]
    return c


def _n(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def universe(sub, which):
    import fmp
    key = f"uoa/rev/uni/{which}"
    u = store.get_json(key, max_age=7 * 86400)
    if u:
        return u
    syms = set()
    if which in ("spx", "spx_ndx"):
        syms |= set(fmp.sp500(sub, 0)["current"])
    if which in ("ndx", "spx_ndx"):
        syms |= set(fmp.nasdaq100(sub, 0)["current"])
    u = sorted(s for s in syms if s)
    store.put_json(key, u)
    return u


def chain_day(tok, sym, day, typ, max_dte):
    """The contracts of one type expiring within max_dte days, as traded on `day`: [[occ, exp, K, vol, oi, ask, avg, sweep]]."""
    import uwhales
    key = f"uoa/ch/{sym}/{day}/{typ[0].upper()}{max_dte}"
    hit = store.get_json(key)
    if hit is not None:
        return hit
    out, page = [], 0
    while page < 10:
        r = uwhales._get_retry(tok, f"stock/{sym.replace('-', '.')}/option-contracts",
                               {"date": day, "option_type": typ, "max_dte": max_dte, "limit": 500, "page": page})
        rows = (r.get("data") if isinstance(r, dict) else r) or []
        for x in rows:
            if not isinstance(x, dict):
                continue
            o = uwhales._occ(x.get("option_symbol"))
            vol = _n(x.get("volume")) or 0
            if not o or o[1] != typ[0].upper() or vol <= 0:
                continue
            out.append([x["option_symbol"], o[0], o[2], vol, _n(x.get("open_interest")) or 0, _n(x.get("ask_volume")) or 0,
                        _n(x.get("avg_price")) or 0, _n(x.get("sweep_volume")) or 0])
        if len(rows) < 500:
            break
        page += 1
    store.put_json(key, out)
    return out


import threading
_OV, _OVL = {}, threading.Lock()


TARGETS = (2, 3, 5, 10, 20)
EXITS = ["hold"] + [f"tp{t}" for t in TARGETS] + ["best"]


def option_path(K, avg, pday, exp, call, cl, hi, lo):
    """What a contract bought at `avg` on `pday` did up to its expiry, from the stock's daily bars: the payoff at expiry,
    the most it was worth at any close, and at any intraday extreme (its intrinsic value there — a floor: time value
    left out), all as multiples of `avg`; and the exits: a take-profit at T x fills when the intraday intrinsic reaches
    T x (else held to expiry); "best" = sold at the best intraday intrinsic (the ceiling, perfect timing).
    None when the expiry is past the data."""
    ks = sorted(cl)
    if not ks or exp > ks[-1] or avg <= 0:
        return None
    days = [k for k in ks if pday < k <= exp]
    if not days:
        return None
    iv = lambda S: max(0.0, S - K) if call else max(0.0, K - S)
    at_exp = iv(cl[days[-1]]) / avg
    best_close = max(iv(cl[k]) for k in days) / avg
    best = max(iv((hi if call else lo).get(k, cl[k])) for k in days) / avg
    out = {"hold": at_exp, "best": max(best, best_close), "bestClose": best_close}
    for t in TARGETS:
        out[f"tp{t}"] = float(t) if out["best"] >= t else at_exp
    return out


def ov_history(tok, sym):
    """One fetch per stock per run (worker threads share it)."""
    with _OVL:
        lk = _OV.setdefault(sym, [threading.Lock(), None])
    with lk[0]:
        if lk[1] is None:
            lk[1] = _ov_history(tok, sym)
        return lk[1]


def _ov_history(tok, sym):
    """{date: [call vol, put vol, call ask vol, put ask vol, call premium, put premium]} — Unusual Whales options-volume,
    500 trading days a request (then asked again with a date before the oldest, in case the endpoint takes one)."""
    import uwhales
    key = f"uoa/ov/{sym}"
    hit = store.get_json(key, max_age=24 * 3600)
    if hit is not None:
        return hit
    out, before = {}, None
    for _ in range(3):
        p = {"limit": 500, **({"date": before} if before else {})}
        try:
            r = uwhales._get_retry(tok, f"stock/{sym.replace('-', '.')}/options-volume", p)
        except BadRequest as e:
            print("uoarev ov", sym, e)
            break
        n0 = len(out)
        for x in (r.get("data") if isinstance(r, dict) else r) or []:
            d = str(x.get("date") or "")[:10]
            if d:
                out[d] = [_n(x.get(k)) or 0 for k in ("call_volume", "put_volume", "call_volume_ask_side", "put_volume_ask_side", "call_premium", "put_premium")]
        if len(out) == n0 or not out:
            break
        before = (date.fromisoformat(min(out)) - timedelta(days=1)).isoformat()
    store.put_json(key, out)
    return out


def relative(ov, pday, far_prem, c):
    """The day before vs the stock's own previous 20 trading days (options-volume): the side's volume, ask-side volume and
    premium, and the far-cheap premium as a share of a usual day's premium."""
    ks = sorted(k for k in ov if k <= pday)
    if not ks or ks[-1] != pday or len(ks) < 21:
        return {"volRel": None, "askRel": None, "premRel": None, "farRel": None}
    j = 0 if c["side"] == "call" else 1
    prev = [ov[k] for k in ks[-21:-1]]
    m = lambda i: sum(x[i] for x in prev) / len(prev)
    t = ov[pday]
    q = lambda a, b: round(a / b, 3) if b else None
    return {"volRel": q(t[j], m(j)), "askRel": q(t[2 + j], m(2 + j)), "premRel": q(t[4 + j], m(4 + j)), "farRel": q(far_prem, m(4 + j))}


def measures(rows, other_vol, S, sd, day, cal_i, cal, c):
    """The day-before measures of one side's chain (see the module notes)."""
    call = c["side"] == "call"
    tot = sum(r[3] for r in rows)
    otm, far = [], []
    for occ, exp, K, vol, oi, ask, avg, sweep in rows:
        o = (K / S - 1) if call else (1 - K / S)
        if o <= 0:
            continue
        td = max(1, sum(1 for e in cal[cal_i + 1:cal_i + 40] if e <= exp))
        otm.append((vol, oi, ask, avg, sweep))
        dist = o / (sd * math.sqrt(td)) if sd else 0
        if dist >= c["farSd"] and 0 < avg <= c["cheap"] and vol and ask / vol >= 0.5:
            far.append((vol, oi, ask, avg, K, exp))
    fv = sum(v for v, *_ in far)
    foi = sum(o for _, o, *_ in far)
    ov = sum(v for v, *_ in otm)
    ooi = sum(o for _, o, *_ in otm)
    return {"farVol": fv, "farShare": round(fv / tot, 4) if tot else 0, "farPrem": round(sum(v * a * 100 for v, _, _, a, *_ in far)),
            "ladder": sum(1 for v, o, *_ in far if v >= 5 * max(o, 1) and v >= 500), "farVolOi": round(fv / foi, 2) if foi else (99.0 if fv else 0),
            "otmAsk": round(sum(a for _, _, a, *_ in otm) / ov, 3) if ov else 0, "otmVolOi": round(ov / ooi, 2) if ooi else (99.0 if ov else 0),
            "sideShare": round(tot / (tot + other_vol), 3) if tot + other_vol else 0, "otmSweep": round(sum(s for *_, s in otm) / ov, 3) if ov else 0,
            "far": [[K, exp, round(a, 3), v] for v, _, _, a, K, exp in sorted(far, key=lambda f: -f[0] * f[3])[:3]]}


def events(sub, c, syms, px, earn):
    """Jumps and their controls: [(sym, day, kind)] with day = the jump's (or control's) day."""
    out = []
    rnd = random.Random(f"{c['side']}{c['jump']}")
    for s in syms:
        cl = px.get(s) or {}
        ds = sorted(d for d in cl if d >= c["from"])
        allds = sorted(cl)
        pos = {d: i for i, d in enumerate(allds)}
        er = set()
        for e in earn.get(s) or []:
            if e in pos:
                i = pos[e]
                er |= set(allds[max(0, i - 1):i + 3])
            else:                                       # a weekend / holiday date: the next session and its neighbours
                nxt = [d for d in allds if d > e][:2]
                er |= set(nxt)
        jumps, quiet = [], []
        for d in ds:
            i = pos[d]
            if i < 21:
                continue
            r = cl[d] / cl[allds[i - 1]] - 1
            big = r >= c["jump"] if c["side"] == "call" else r <= -c["jump"]
            if big and d not in er:
                jumps.append(d)
            elif abs(r) < c["jump"] / 2 and d not in er:
                quiet.append(d)
        near = set()
        for d in jumps:
            i = pos[d]
            near |= set(allds[max(0, i - 3):i + 4])
        quiet = [d for d in quiet if d not in near]
        for d in jumps:
            out.append((s, d, "jump"))
        for d in rnd.sample(quiet, min(len(quiet), len(jumps) * c["ctrl"])):
            out.append((s, d, "ctrl"))
    return out


def run_job(sub, prog, deadline):
    import ivcrush
    import fmp
    import uwhales
    tok = uwhales.token(sub)
    key = f"uoa/rev/run/{sub}"
    _OV.clear()
    st = store.get_json(key) or {}
    c = clean(st.get("cfg"))
    last = now_ny().strftime("%Y-%m-%d")
    syms = universe(sub, c["universe"])
    if not st.get("ev"):
        prog(f"Before the jumps: daily prices and earnings dates of {len(syms)} stocks…")
        from concurrent.futures import ThreadPoolExecutor
        px, earn = {}, {}

        def one(s):
            try:
                cl = ivcrush.stock_daily(sub, s, last)[1]
            except Exception as e:
                print("uoarev px", s, e)
                cl = {}
            try:
                er = [r["date"] for r in fmp.earnings(sub, s, max_age_h=24 * 7)]
            except Exception as e:
                print("uoarev earnings", s, e)
                er = []
            return s, cl, er
        with ThreadPoolExecutor(8) as ex:
            for i in range(0, len(syms), 40):
                if time.time() > deadline:
                    return False
                for s, cl, er in ex.map(one, syms[i:i + 40]):
                    px[s], earn[s] = cl, er
        ev = events(sub, c, syms, px, earn)
        cal = sorted((px.get("SPY") or ivcrush.stock_daily(sub, "SPY", last)[1]).keys())
        st.update(ev=ev, cal=cal, done={}, n=len(ev))
        store.put_json(key, st)
    ev, cal = st["ev"], st["cal"]
    ci = {d: i for i, d in enumerate(cal)}
    done = st["done"]
    typ = c["side"]
    other = "put" if typ == "call" else "call"
    from concurrent.futures import ThreadPoolExecutor
    pxc = {}

    def one(e):
        s, d, kind = e
        cl = pxc.get(s)
        if cl is None:
            cl = pxc[s] = ivcrush.stock_daily(sub, s, last)[1]
        ks = sorted(k for k in cl if k < d)
        if len(ks) < 22 or d not in cl:
            return e, None
        pday = ks[-1]                                   # the stock's trading day before
        if pday not in ci:
            return e, None
        try:
            rows = chain_day(tok, s, pday, typ, c["maxDte"])
            orows = chain_day(tok, s, pday, other, c["maxDte"])
        except BadRequest as ex_:
            if "403" in str(ex_):                       # older than the plan's history
                return e, "denied"
            print("uoarev chain", s, pday, ex_)
            return e, None
        S = cl[pday]
        r = [math.log(cl[b] / cl[a]) for a, b in zip(ks[-21:], ks[-20:]) if cl[a] > 0 and cl[b] > 0]
        m = sum(r) / len(r)
        sd = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1))
        mv = measures(rows, sum(x[3] for x in orows), S, sd, pday, ci[pday], cal, c)
        try:
            mv.update(relative(ov_history(tok, s), pday, mv["farPrem"], c))
        except Exception as ex_:
            print("uoarev relative", s, ex_)
        top = max(rows, key=lambda x: x[3] * x[6], default=None)
        return e, {**mv, "S": S, "move": round(cl[d] / S - 1, 4) if d in cl else None, "pday": pday,
                   "top": [top[1], top[2], top[3], top[4], round(top[6], 2)] if top else None}
    todo = [e for e in ev if f"{e[0]}|{e[1]}|{e[2]}" not in done]
    with ThreadPoolExecutor(6) as ex:
        for i in range(0, len(todo), 30):
            if time.time() > deadline:
                break
            prog(f"Before the jumps: option chains {len(done) + 1}–{len(done) + min(30, len(todo) - i)} / {len(ev)}")
            for e, mv in ex.map(one, todo[i:i + 30]):
                done[f"{e[0]}|{e[1]}|{e[2]}"] = mv
    st["done"] = done
    store.put_json(key, st)
    if len(done) < len(ev):
        return False
    res = result(c, ev, done, cal)
    store.put_json(f"uoa/rev/res/{sub}", res)
    store.put_json(key, {"cfg": c})
    return True


def result(c, ev, done, cal):
    rows = []
    for s, d, kind in ev:
        mv = done.get(f"{s}|{d}|{kind}")
        if mv and mv != "denied":
            rows.append({"sym": s, "day": d, "kind": kind, **mv})
    J = [x for x in rows if x["kind"] == "jump"]
    C = [x for x in rows if x["kind"] == "ctrl"]
    denied = sum(1 for v in done.values() if v == "denied")
    # the real share of jump days among all stock-days (for the precision): jumps / (jumps + ordinary days)
    nj = sum(1 for e in ev if e[2] == "jump")
    syms = {e[0] for e in ev}
    span = len([d for d in cal if d >= c["from"]])
    base = nj / max(1, len(syms) * span)
    split = sorted(x["day"] for x in rows)[int(len(rows) * 0.6)] if rows else None
    tab = []
    for k, lab in MEASURES:
        vals = sorted({x[k] for x in J + C if x.get(k) is not None})
        if not vals:
            continue
        cuts = sorted({vals[int(len(vals) * q)] for q in (0.5, 0.75, 0.9, 0.95, 0.99) if int(len(vals) * q) < len(vals)})
        for t in cuts:
            if t <= 0:
                continue

            def rate(xs):
                return sum(1 for x in xs if (x.get(k) or 0) >= t) / len(xs) if xs else 0
            cov, fp = rate(J), rate(C)
            lift = cov / fp if fp else None
            prec = (cov * base) / (cov * base + fp * (1 - base)) if cov or fp else None
            trn = [rate([x for x in J if x["day"] < split]), rate([x for x in C if x["day"] < split])]
            tst = [rate([x for x in J if x["day"] >= split]), rate([x for x in C if x["day"] >= split])]
            tab.append({"key": k, "label": lab, "at": t, "jumps": round(cov, 4), "ctrl": round(fp, 4), "lift": round(lift, 2) if lift else None,
                        "precision": round(prec, 4) if prec is not None else None,
                        "liftTrain": round(trn[0] / trn[1], 2) if trn[1] else None, "liftTest": round(tst[0] / tst[1], 2) if tst[1] else None})
    tab.sort(key=lambda x: -(x["lift"] or 0))
    # the money test: $1,000 split over the (up to 3) largest far, cheap, bought contracts of each flagged day, held to
    # expiry; ordinary days weighted to their real frequency (each control stands for w ordinary days)
    pxs = {}

    def payoff(x):
        """$1,000 split over the day's (up to 3) far, cheap, bought contracts -> P/L for each exit (see option_path)."""
        if not x.get("far"):
            return None
        if x["sym"] not in pxs:
            have = store.get_json(f"ivc/px/{x['sym']}") or {}
            pxs[x["sym"]] = (have.get("c") or {}, have.get("h") or {}, have.get("l") or {})
        cl, hi, lo = pxs[x["sym"]]
        paths = [option_path(K, avg, x["pday"], exp, c["side"] == "call", cl, hi, lo) for K, exp, avg, _ in x["far"]]
        if not paths or any(p_ is None for p_ in paths):
            return None
        return {e: round(1000 * (sum(p_[e] for p_ in paths) / len(paths) - 1), 2) for e in EXITS} | \
            {"bestCloseX": round(sum(p_["bestClose"] for p_ in paths) / len(paths), 2), "bestX": round(sum(p_["best"] for p_ in paths) / len(paths), 2)}
    for x in J + C:
        x["pl"] = payoff(x)
    w = (nj / base - nj) / max(1, sum(1 for e in ev if e[2] == "ctrl")) if base else 1

    def money(t_, xs_j, xs_c):
        """{exit: weighted P/L per flagged day} plus the share of flagged days whose contracts reached 2x / 5x at some
        point (intraday)."""
        pj = [x["pl"] for x in xs_j if (x.get(t_[0]) or 0) >= t_[1] and x["pl"] is not None]
        pc_ = [x["pl"] for x in xs_c if (x.get(t_[0]) or 0) >= t_[1] and x["pl"] is not None]
        den = len(pj) + w * len(pc_)
        if not den:
            return None
        out = {e: round((sum(p_[e] for p_ in pj) + w * sum(p_[e] for p_ in pc_)) / den, 2) for e in EXITS}
        for t in (2, 5):
            out[f"reach{t}"] = round((sum(1 for p_ in pj if p_["bestX"] >= t) + w * sum(1 for p_ in pc_ if p_["bestX"] >= t)) / den, 4)
        return out
    for t in tab:
        k_ = (t["key"], t["at"])
        t["pl"] = money(k_, J, C)
        t["plTrain"] = money(k_, [x for x in J if x["day"] < split], [x for x in C if x["day"] < split])
        t["plTest"] = money(k_, [x for x in J if x["day"] >= split], [x for x in C if x["day"] >= split])
    allpl = money(("farVol", 1e-9), J, C)
    def q(xs, k, p):
        v = sorted(x[k] for x in xs if x.get(k) is not None)
        return v[int(len(v) * p)] if len(v) >= 10 else None
    comp = [{"key": k, "label": lab, "jumps": q(J, k, 0.5), "ctrl": q(C, k, 0.5), "jumpsP90": q(J, k, 0.9), "ctrlP90": q(C, k, 0.9),
             "have": sum(1 for x in J + C if x.get(k) is not None)} for k, lab in MEASURES]
    return {"cfg": c, "at": iso(now_ny()), "nJumps": len(J), "nCtrl": len(C), "denied": denied, "base": round(base, 5), "split": split, "plAny": allpl,
            "w": round(w, 2),
            "stocks": len(syms), "measures": comp, "table": tab[:80],
            "exits": EXITS, "jumps": [{k: v for k, v in x.items() if k != "far"} for x in sorted(J, key=lambda x: x["day"])[-400:]], "first": min((x["day"] for x in rows), default=None),
            "last": max((x["day"] for x in rows), default=None)}


def view(sub):
    import jobs
    st = store.get_json(f"uoa/rev/run/{sub}") or {}
    j = jobs.status(sub, "uoarev")
    if j.get("status") == "running" and j.get("at", "") < iso(now_ny() - timedelta(minutes=20)):
        j["stale"] = True
    return {"cfg": clean(st.get("cfg")), "res": store.get_json(f"uoa/rev/res/{sub}"), "job": j}


def start(sub, cfg):
    import jobs
    import uwhales
    uwhales.token(sub)
    store.put_json(f"uoa/rev/run/{sub}", {"cfg": clean(cfg)})
    return jobs.start(sub, "uoarev", "uoarev", {})
