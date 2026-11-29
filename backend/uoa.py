"""Unusual options activity: a screen and a study of what the stock did after.

Data: Unusual Whales' "unusual" screener, one trading day per request (GET /api/option-activity/unusual?date=…, the
Hottest Chains screener with the unusual preset: volume > open interest, out of the money, DTE <= 60, ask-side >= 50%
of the volume, premium >= $10k, common stock / ADR / ETF, volume >= 200), the 200 largest by premium each day, kept in
store uoa/d/<date>. As far back as the token allows (a 403 marks the start).

Unusual, statistically, per stock and day (calls, or puts for the bearish side):
  - ask-side premium = sum over its contracts of premium x ask-side volume / volume (bought, not sold);
  - z = (log(1 + today's ask-side premium) - mean) / std of the same over the stock's previous `look` trading days of
    the data (0 on days it wasn't in the screen) — unusual for that stock, not just big;
  - vol/OI (volume-weighted over its contracts), the ask-side share, the sweep share, the multi-leg share (spreads and
    stock-and-option trades: hedges more than bets), how far out of the money, days to expiry, the premium as a share of
    the stock's options volume that day, days to the next earnings.
A signal: z >= minZ, ask-side premium >= minPrem, vol/OI >= minVolOi, ask share >= minAsk, multi-leg share <= maxMulti,
price >= minPx, earnings not within `earnGap` days (calls bought before earnings are not unusual), and the bias (calls
- puts ask-side premium) on the signal's side.

Mode "jump" (jump bets, per contract): far out of the money for the time left (distance to the strike >= jDist standard
deviations of the stock's own daily volatility x sqrt(trading days to expiry)), expiring within jDays trading days,
cheap (average fill <= jPx), bought in size (>= jVol contracts, premium >= jPrem, ask-side >= jAsk, volume >= jVolOi x
open interest), no earnings inside the window. Outcome: the payoff at expiry (the stock's close on, or just before, the
expiry) as a multiple of the price paid; compared with the same kind of contract without the size / buying.

Outcome: the stock's close-to-close return 1 / 5 / 10 / 20 sessions after the signal day's close (FMP daily closes), and
the same minus SPY's (excess). Compared with every stock-day of the screen that isn't a signal (the preset alone) and
with SPY. The first `split` of the days is the train period: choose thresholds there, check them on the test days."""
import math
import time
from datetime import date, timedelta

import store
from util import BadRequest, iso, now_ny

H = (1, 5, 10, 20)
DEFAULT = {"side": "call", "minZ": 2.0, "look": 60, "minPrem": 100000.0, "minVolOi": 1.0, "minAsk": 0.6, "maxMulti": 0.3, "minPx": 5.0,
           "earnGap": 10, "maxDte": 60, "split": 0.6, "from": "2023-01-01",
           "mode": "flow", "jDist": 1.5, "jDays": 5, "jPx": 0.5, "jVol": 5000, "jVolOi": 5.0, "jAsk": 0.6, "jPrem": 50000.0, "jVolLen": 20}
FIELDS = ("sym", "type", "exp", "K", "S", "tvol", "vol", "oi", "prem", "ask", "sweep", "multi", "smulti", "er")


def clean(cfg):
    c = {**DEFAULT, **{k: v for k, v in (cfg or {}).items() if k in DEFAULT}}
    for k, lo, hi in (("minZ", -5, 20), ("look", 20, 250), ("minPrem", 0, 1e9), ("minVolOi", 0, 100), ("minAsk", 0, 1), ("maxMulti", 0, 1),
                      ("minPx", 0, 10000), ("earnGap", 0, 60), ("maxDte", 1, 365), ("split", 0.3, 0.9), ("jDist", 0, 10), ("jDays", 1, 30),
                      ("jPx", 0.01, 50), ("jVol", 0, 1e7), ("jVolOi", 0, 1000), ("jAsk", 0, 1), ("jPrem", 0, 1e9), ("jVolLen", 5, 120)):
        try:
            c[k] = max(lo, min(hi, float(c[k])))
        except (TypeError, ValueError):
            c[k] = DEFAULT[k]
    for k in ("look", "earnGap", "maxDte", "jDays", "jVolLen"):
        c[k] = int(c[k])
    c["mode"] = "jump" if c["mode"] == "jump" else "flow"
    c["side"] = "put" if c["side"] == "put" else "call"
    f = str(c["from"])[:10]
    c["from"] = f if len(f) == 10 else DEFAULT["from"]
    return c


def _n(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- data: the screener, one day per request

def _ix():
    return store.get_json("uoa/ix") or {"days": {}, "first": None, "denied": None}


def status():
    ix = _ix()
    ds = sorted(ix["days"])
    return {"days": len(ds), "first": ds[0] if ds else None, "last": ds[-1] if ds else None, "denied": ix.get("denied"), "at": ix.get("at"),
            "rows": sum(ix["days"].values())}


def trading_days(sub, start):
    """Trading days from `start` to the last close (SPY's daily bars, FMP)."""
    import ivcrush
    _, cl = ivcrush.stock_daily(sub, "SPY", now_ny().strftime("%Y-%m-%d"))
    return sorted(d for d in cl if d >= start)


def fetch_day(tok, day):
    """All of the day's unusual contracts (page after page of 200, largest premium first) -> compact rows (see FIELDS)."""
    import uwhales
    got, seen = [], set()
    for page in range(25):                              # 200 a page; stop when a page brings nothing new
        r = uwhales._get_retry(tok, "option-activity/unusual", {"date": day, "limit": 200, "order": "premium", "order_direction": "desc", "page": page})
        rows = [x for x in ((r.get("data") if isinstance(r, dict) else r) or []) if isinstance(x, dict)]
        new = [x for x in rows if x.get("option_symbol") not in seen]
        seen |= {x.get("option_symbol") for x in new}
        got += new
        if len(rows) < 200 or not new:
            break
    out = []
    for x in got:
        occ = str(x.get("option_symbol") or "")
        sym = occ[:-15].strip() if len(occ) > 15 else str(x.get("ticker") or x.get("underlying_symbol") or "")
        vol = _n(x.get("volume")) or 0
        if not sym or vol <= 0:
            continue
        typ = str(x.get("option_type") or ("call" if occ[-9:-8] == "C" else "put")).lower()
        out.append([sym, typ, str(x.get("expiry") or "")[:10], _n(x.get("strike")), _n(x.get("stock_price")), _n(x.get("ticker_vol")), vol,
                    _n(x.get("open_interest")) or 0, _n(x.get("premium")) or 0, _n(x.get("ask_side_volume")) or 0, _n(x.get("sweep_volume")) or 0,
                    _n(x.get("multileg_volume")) or 0, _n(x.get("stock_multi_leg_volume")) or 0, str(x.get("next_earnings_date") or "")[:10] or None])
    return out


def download(sub, p, prog, deadline):
    """The job: every trading day since `from` not kept yet (the last 2 always fetched again), newest first so a 403
    (older than the plan allows) ends it. Params to carry on with, or None when done."""
    import uwhales
    tok = uwhales.token(sub)
    start = p.get("from") or "2023-01-01"
    ix = _ix()
    days = trading_days(sub, start)
    todo = [d for d in reversed(days) if d not in ix["days"] or d >= days[-2]]
    for k, d in enumerate(todo):
        if time.time() > deadline:
            ix["at"] = iso(now_ny())
            store.put_json("uoa/ix", ix)
            return p
        if ix.get("denied") and d <= ix["denied"]:
            continue
        prog(f"Unusual options: {d} ({k + 1} / {len(todo)})")
        try:
            rows = fetch_day(tok, d)
        except BadRequest as e:
            if "403" in str(e) or "historic" in str(e).lower():    # older than the token may ask: the history starts after
                ix["denied"] = d
                break
            raise
        store.put_json(f"uoa/d/{d}", rows)
        ix["days"][d] = len(rows)
        if k % 20 == 0:
            ix["at"] = iso(now_ny())
            store.put_json("uoa/ix", ix)
    ix["at"] = iso(now_ny())
    store.put_json("uoa/ix", ix)
    return None


# ---------------------------------------------------------------- stock-days

def stock_days(day, rows):
    """One day's rows -> {sym: {"call": agg, "put": agg, "S", "er"}}; agg: ask-side premium, premium, vol/OI, shares, …"""
    out = {}
    for r in rows:
        x = dict(zip(FIELDS, r))
        if not x["S"] or not x["exp"]:
            continue
        g = out.setdefault(x["sym"], {"S": x["S"], "er": x["er"], "tvol": x["tvol"] or 0})
        a = g.setdefault(x["type"], {"ask": 0.0, "prem": 0.0, "vol": 0.0, "oi": 0.0, "sweep": 0.0, "multi": 0.0, "n": 0, "otm": 0.0, "dte": 0.0,
                                     "big": None})
        share = min(1.0, x["ask"] / x["vol"]) if x["vol"] else 0.0
        a["ask"] += x["prem"] * share
        a["prem"] += x["prem"]
        a["vol"] += x["vol"]
        a["oi"] += x["oi"]
        a["sweep"] += x["sweep"]
        a["multi"] += x["multi"] + x["smulti"]
        a["n"] += 1
        w = x["prem"]
        a["otm"] += w * (abs(x["K"] / x["S"] - 1) if x["K"] else 0)
        a["dte"] += w * max(0, (date.fromisoformat(x["exp"]) - date.fromisoformat(day)).days)
        if a["big"] is None or x["prem"] > a["big"][3]:
            a["big"] = [x["exp"], x["K"], x["type"][0].upper(), x["prem"]]
    for g in out.values():
        for t in ("call", "put"):
            a = g.get(t)
            if a:
                a["otm"] = a["otm"] / a["prem"] if a["prem"] else 0
                a["dte"] = a["dte"] / a["prem"] if a["prem"] else 0
    return out


def build(c):
    """Every stock-day of the screen, with its z-score of ask-side premium vs its own last `look` days (0 when absent).
    -> [{day, sym, S, z, ask, prem, volOi, askShare, sweep, multi, otm, dte, er, bias, shareTvol, big}] (the chosen side)."""
    ix = _ix()
    days = sorted(ix["days"])
    hist, out = {}, []
    for i, d in enumerate(days):
        sd = stock_days(d, store.get_json(f"uoa/d/{d}") or [])
        for sym, g in sd.items():
            a = g.get(c["side"])
            o = g.get("put" if c["side"] == "call" else "call") or {}
            v = math.log1p(a["ask"]) if a else 0.0
            past = hist.get(sym) or {}
            z = None
            if i >= c["look"] // 2:                     # a stock new to the screen: all its past days count as 0
                w = [past.get(days[j], 0.0) for j in range(max(0, i - c["look"]), i)]
                m = sum(w) / len(w)
                sd_ = math.sqrt(sum((x - m) ** 2 for x in w) / (len(w) - 1)) if len(w) > 1 else 0
                z = (v - m) / sd_ if sd_ > 0 else (9.0 if v > m else 0.0)
            hist.setdefault(sym, {})[d] = v
            if not a or d < c["from"]:
                continue
            out.append({"day": d, "sym": sym, "S": g["S"], "z": round(z, 2) if z is not None else None, "ask": round(a["ask"]), "prem": round(a["prem"]),
                        "volOi": round(a["vol"] / a["oi"], 2) if a["oi"] else 99.0, "askShare": round(a["ask"] / a["prem"], 3) if a["prem"] else 0,
                        "sweep": round(a["sweep"] / a["vol"], 3) if a["vol"] else 0, "multi": round(min(1.0, a["multi"] / a["vol"]), 3) if a["vol"] else 0,
                        "otm": round(a["otm"], 4), "dte": round(a["dte"], 1), "er": g["er"],
                        "bias": round(a["ask"] - (o.get("ask") or 0)), "shareTvol": round(a["vol"] / g["tvol"], 3) if g["tvol"] else None,
                        "contracts": a["n"], "big": a["big"]})
    return out, days


def is_signal(x, c):
    if x["z"] is None or x["z"] < c["minZ"] or x["ask"] < c["minPrem"] or x["volOi"] < c["minVolOi"] or x["askShare"] < c["minAsk"]:
        return False
    if x["multi"] > c["maxMulti"] or x["S"] < c["minPx"] or x["dte"] > c["maxDte"] or x["bias"] <= 0:
        return False
    if c["earnGap"] and x["er"]:
        gap = (date.fromisoformat(x["er"]) - date.fromisoformat(x["day"])).days
        if 0 <= gap <= c["earnGap"]:
            return False
    return True


# ---------------------------------------------------------------- outcomes

def _fwd(cl, ds, day, n):
    """Close-to-close return n sessions after `day` (None when not there yet)."""
    i = ds.get(day)
    if i is None:
        return None
    keys = ds["~k"]
    if i + n >= len(keys):
        return None
    a, b = cl[keys[i]], cl[keys[i + n]]
    return b / a - 1 if a else None


def _stats(v):
    v = [x for x in v if x is not None]
    if not v:
        return {"n": 0}
    m = sum(v) / len(v)
    sd = math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1)) if len(v) > 1 else 0
    s = sorted(v)
    return {"n": len(v), "avg": round(m, 5), "med": round(s[len(s) // 2], 5), "win": round(sum(1 for x in v if x > 0) / len(v), 3),
            "t": round(m / (sd / math.sqrt(len(v))), 2) if sd else None, "p10": round(s[len(s) // 10], 5), "p90": round(s[len(s) * 9 // 10], 5)}


def _prices(sub, syms, last, prog, deadline):
    """{sym: {date: close}} for SPY and `syms` (FMP, cached per stock); None when out of time."""
    import ivcrush
    from concurrent.futures import ThreadPoolExecutor
    px = {}

    def one(s):
        try:
            return s, ivcrush.stock_daily(sub, s, last)[1]
        except Exception as e:
            print("uoa px", s, e)
            return s, {}
    allsyms = ["SPY"] + [x for x in syms if x != "SPY"]
    with ThreadPoolExecutor(8) as ex:
        for i in range(0, len(allsyms), 80):
            if time.time() > deadline:
                return None
            prog(f"Unusual options: daily prices {i + 1}–{min(i + 80, len(allsyms))} / {len(allsyms)}")
            for s, cl in ex.map(one, allsyms[i:i + 80]):
                px[s] = cl
    return px


def run_job(sub, prog, deadline):
    """The study: stock-days, signals, forward returns (FMP closes per stock, cached), results. True when done."""
    st = store.get_json(f"uoa/run/{sub}") or {}
    c = clean(st.get("cfg"))
    if not _ix()["days"]:
        raise BadRequest("No unusual options data yet: download it first.")
    if c["mode"] == "jump":
        return jump_job(sub, c, prog, deadline)
    prog("Unusual options: stock-days and z-scores…")
    rows, days = build(c)
    last = days[-1]
    syms = sorted({x["sym"] for x in rows})
    px = _prices(sub, syms, last, prog, deadline)
    if px is None:
        return False                                    # prices are cached: the next pass is quicker
    idx = {}
    for s, cl in px.items():
        ks = sorted(cl)
        idx[s] = {**{d: i for i, d in enumerate(ks)}, "~k": ks}
    spy, spi = px.get("SPY") or {}, idx.get("SPY") or {"~k": []}
    for x in rows:
        cl, ds = px.get(x["sym"]) or {}, idx.get(x["sym"]) or {"~k": []}
        sg = -1 if c["side"] == "put" else 1
        for n in H:
            r, m = _fwd(cl, ds, x["day"], n), _fwd(spy, spi, x["day"], n)
            x[f"r{n}"] = round(sg * r, 5) if r is not None else None
            x[f"x{n}"] = round(sg * (r - m), 5) if r is not None and m is not None else None
        x["sig"] = is_signal(x, c)
    res = _result(c, rows, days, spy, spi)
    store.put_json(f"uoa/res/{sub}", res)
    store.put_json(f"uoa/run/{sub}", {"cfg": c})
    return True


DRIVERS = [("z", "z-score of ask-side premium (vs its own days)"), ("ask", "Ask-side premium ($)"), ("volOi", "Volume / open interest"),
           ("askShare", "Ask-side share of the premium"), ("sweep", "Sweep share of the volume"), ("multi", "Multi-leg share (spreads, hedges)"),
           ("otm", "Out of the money (% of the price)"), ("dte", "Days to expiry (premium-weighted)"), ("shareTvol", "Share of the stock's options volume"),
           ("bias", "Calls − puts ask-side premium ($)")]


def _result(c, rows, days, spy, spi):
    split = days[int(len(days) * c["split"])] if days else None
    sig = [x for x in rows if x["sig"]]
    rest = [x for x in rows if not x["sig"]]

    def block(xs, a=None, b=None):
        xs = [x for x in xs if (a is None or x["day"] >= a) and (b is None or x["day"] < b)]
        return {**{f"r{n}": _stats([x[f"r{n}"] for x in xs]) for n in H}, **{f"x{n}": _stats([x[f"x{n}"] for x in xs]) for n in H}, "n": len(xs)}
    spyr = {f"r{n}": _stats([_fwd(spy, spi, d, n) * (-1 if c["side"] == "put" else 1) if _fwd(spy, spi, d, n) is not None else None
                            for d in days if d >= c["from"]]) for n in H}
    drv = []                                            # what separates the better signals (10-session excess), all stock-days
    base = [x for x in rows if x.get("x10") is not None and x["z"] is not None]
    for k, lab in DRIVERS:
        pr = sorted((x[k], x["x10"], x["day"]) for x in base if isinstance(x.get(k), (int, float)))
        if len(pr) < 60:
            continue
        n = len(pr)
        th = [pr[i * n // 3:(i + 1) * n // 3] for i in range(3)]
        g = [{"lo": a[0][0], "hi": a[-1][0], "n": len(a), "avg": round(sum(p[1] for p in a) / len(a), 5), "win": round(sum(1 for p in a if p[1] > 0) / len(a), 3)} for a in th]
        halves = []
        for part in ([p for p in pr if p[2] < split], [p for p in pr if p[2] >= split]):
            m = len(part)
            if m < 30:
                halves.append(None)
                continue
            lo, hi = part[:m // 3], part[-(m // 3):]
            halves.append(round(sum(p[1] for p in hi) / len(hi) - sum(p[1] for p in lo) / len(lo), 5))
        sp = round(g[2]["avg"] - g[0]["avg"], 5)
        drv.append({"key": k, "label": lab, "n": n, "thirds": g, "spread": sp, "train": halves[0], "test": halves[1],
                    "consistent": None not in halves and (halves[0] > 0) == (halves[1] > 0) == (sp > 0)})
    drv.sort(key=lambda d: (not d["consistent"], -abs(d["spread"])))
    last = days[-1] if days else None
    today = sorted([x for x in rows if x["day"] == last and x["sig"]], key=lambda x: -(x["z"] or 0))
    near = sorted([x for x in rows if x["day"] == last and not x["sig"] and (x["z"] or 0) >= c["minZ"] - 1], key=lambda x: -(x["z"] or 0))[:40]
    lean = lambda x: {k: x[k] for k in ("day", "sym", "S", "z", "ask", "prem", "volOi", "askShare", "sweep", "multi", "otm", "dte", "er", "bias", "shareTvol",
                                        "contracts", "big", "r1", "r5", "r10", "r20", "x1", "x5", "x10", "x20")}
    return {"cfg": c, "at": iso(now_ny()), "from": max(c["from"], days[0]) if days else None, "to": last, "split": split, "days": len(days),
            "stockDays": len(rows), "signals": {"all": block(sig), "train": block(sig, None, split), "test": block(sig, split)},
            "preset": {"all": block(rest), "train": block(rest, None, split), "test": block(rest, split)}, "spy": spyr,
            "drivers": drv, "today": [lean(x) for x in today], "near": [lean(x) for x in near],
            "trades": [lean(x) for x in sorted(sig, key=lambda x: x["day"])][-3000:], "nSignals": len(sig)}


# ---------------------------------------------------------------- jump bets: far out of the money, about to expire, bought in size

def jump_rows(c, px):
    """Every contract of the screen with what it needed: trading days to expiry, the distance to the strike in standard
    deviations of the stock's own volatility over those days, the average fill, then the stock's close on (or just
    before) the expiry, the payoff at expiry and the multiple of the price paid."""
    ix = _ix()
    days = sorted(ix["days"])
    cal = sorted((px.get("SPY") or {}).keys())
    ci = {d: i for i, d in enumerate(cal)}
    vol, hilo = {}, {}

    def sigma(sym, day):
        """The stock's daily volatility over the `jVolLen` sessions up to `day` (log returns of FMP closes)."""
        k = (sym, day)
        if k not in vol:
            cl = px.get(sym) or {}
            ds = [d for d in sorted(cl) if d <= day][-(c["jVolLen"] + 1):]
            r = [math.log(cl[b] / cl[a]) for a, b in zip(ds, ds[1:]) if cl[a] > 0 and cl[b] > 0]
            m = sum(r) / len(r) if r else 0
            vol[k] = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1)) if len(r) > 2 else None
        return vol[k]
    out = []
    for d in days:
        if d < c["from"]:
            continue
        for r in store.get_json(f"uoa/d/{d}") or []:
            x = dict(zip(FIELDS, r))
            if x["type"] != c["side"] or not x["S"] or not x["K"] or not x["exp"] or x["exp"] <= d:
                continue
            # trading days to expiry (the calendar of SPY's closes; past its end: weekdays)
            if d in ci:
                td = sum(1 for e in cal[ci[d] + 1:] if e <= x["exp"])
                if x["exp"] > cal[-1]:
                    e = date.fromisoformat(cal[-1])
                    while e.isoformat() < x["exp"]:
                        e += timedelta(days=1)
                        td += e.weekday() < 5
            else:
                continue
            if td < 1 or td > 30:
                continue
            sg = sigma(x["sym"], d)
            otm = (x["K"] / x["S"] - 1) if c["side"] == "call" else (1 - x["K"] / x["S"])
            dist = otm / (sg * math.sqrt(td)) if sg else None
            price = x["prem"] / (x["vol"] * 100) if x["vol"] else None
            cl = px.get(x["sym"]) or {}
            ends = [e for e in sorted(cl) if d < e <= x["exp"]]
            done = x["exp"] <= (max(cl) if cl else "")
            Sx = cl[ends[-1]] if ends and done else None
            pay = (max(0.0, Sx - x["K"]) if c["side"] == "call" else max(0.0, x["K"] - Sx)) if Sx is not None else None
            best = max(((cl[e] - x["S"]) / x["S"] * (1 if c["side"] == "call" else -1) for e in ends), default=None)
            import uoarev
            hl = hilo.get(x["sym"])
            if hl is None:
                have = store.get_json(f"ivc/px/{x['sym']}") or {}
                hl = hilo[x["sym"]] = (have.get("h") or {}, have.get("l") or {})
            path = uoarev.option_path(x["K"], price, d, x["exp"], c["side"] == "call", cl, hl[0], hl[1]) if price else None
            out.append({"day": d, "sym": x["sym"], "S": x["S"], "K": x["K"], "exp": x["exp"], "td": td, "otm": round(otm, 4),
                        "sd": round(sg, 4) if sg else None, "dist": round(dist, 2) if dist is not None else None, "px": round(price, 3) if price else None,
                        "vol": int(x["vol"]), "oi": int(x["oi"]), "volOi": round(x["vol"] / x["oi"], 1) if x["oi"] else None,
                        "ask": round(x["ask"] / x["vol"], 3) if x["vol"] else 0, "prem": round(x["prem"]), "er": x["er"],
                        "Sx": Sx, "pay": round(pay, 3) if pay is not None else None, "mult": round(pay / price, 2) if pay is not None and price else None,
                        "itm": (pay > 0) if pay is not None else None, "best": round(best, 4) if best is not None else None,
                        "bestX": round(path["best"], 2) if path else None, "path": {k: round(v, 3) for k, v in path.items()} if path else None})
    return out


def is_jump(x, c):
    if x["dist"] is None or x["px"] is None or x["dist"] < c["jDist"] or x["td"] > c["jDays"] or x["px"] > c["jPx"]:
        return False
    if x["vol"] < c["jVol"] or x["ask"] < c["jAsk"] or x["prem"] < c["jPrem"]:
        return False
    if x["oi"] and x["vol"] / x["oi"] < c["jVolOi"]:
        return False
    if c["earnGap"] and x["er"]:
        gap = (date.fromisoformat(x["er"]) - date.fromisoformat(x["day"])).days
        if 0 <= gap <= max(c["earnGap"], x["td"] + 3):  # earnings inside the bet's window: a known event, not a tip
            return False
    return True


def _jstats(xs):
    import uoarev
    xs = [x for x in xs if x["mult"] is not None]
    if not xs:
        return {"n": 0}
    ps = [x["path"] for x in xs if x.get("path")]
    exits = {e: round(sum(1000 * (p[e] - 1) for p in ps)) for e in uoarev.EXITS} if ps else {}
    reach = {f"reach{t}": round(sum(1 for p in ps if p["best"] >= t) / len(ps), 3) for t in (2, 5, 10)} if ps else {}
    m = sorted(x["mult"] for x in xs)
    pl = [1000 * (x["mult"] - 1) for x in xs]                       # $1,000 in each, held to expiry
    s = sorted(pl, reverse=True)
    return {"n": len(xs), "itm": round(sum(1 for x in xs if x["itm"]) / len(xs), 3), "x10": round(sum(1 for v in m if v >= 10) / len(xs), 3),
            "avgMult": round(sum(m) / len(m), 2), "medMult": m[len(m) // 2], "maxMult": m[-1], "pl": round(sum(pl)), "plNoTop": round(sum(pl) - sum(s[:3])),
            "best": round(sum(x["best"] for x in xs if x["best"] is not None) / len(xs), 4), "exits": exits, **reach}


def jump_job(sub, c, prog, deadline):
    prog("Jump bets: contracts…")
    ix = _ix()
    days = sorted(ix["days"])
    syms = set()
    for d in days:
        if d >= c["from"]:
            syms |= {r[0] for r in store.get_json(f"uoa/d/{d}") or [] if r[1] == c["side"]}
    px = _prices(sub, sorted(syms), days[-1], prog, deadline)
    if px is None:
        return False
    prog("Jump bets: payoffs…")
    rows = jump_rows(c, px)
    for x in rows:
        x["sig"] = is_jump(x, c)
    split = days[int(len(days) * c["split"])] if days else None
    sig = [x for x in rows if x["sig"]]
    # the same kind of contract (as far out, as short-dated, as cheap) without the size / buying: the base rate
    same = [x for x in rows if not x["sig"] and x["dist"] is not None and x["px"] is not None and x["dist"] >= c["jDist"] and x["td"] <= c["jDays"]
            and x["px"] <= c["jPx"]]

    def block(xs):
        return {"all": _jstats(xs), "train": _jstats([x for x in xs if x["day"] < split]), "test": _jstats([x for x in xs if x["day"] >= split])}
    ladders = {}
    for x in sig:
        ladders.setdefault((x["sym"], x["day"]), []).append(x)
    lad = sorted(({"sym": k[0], "day": k[1], "strikes": len(v), "contracts": sum(x["vol"] for x in v), "prem": sum(x["prem"] for x in v),
                   "minDist": min(x["dist"] for x in v), "best": v[0]["best"], "maxMult": max((x["mult"] or 0) for x in v) if any(x["mult"] is not None for x in v) else None,
                   "done": all(x["mult"] is not None for x in v)} for k, v in ladders.items()), key=lambda g: g["day"])
    by = {}
    for lo, hi in ((1, 2), (2, 3), (3, 99)):
        by[f"{lo}–{hi if hi < 99 else '…'} SD"] = _jstats([x for x in sig if lo <= x["dist"] < hi])
    last = days[-1]
    lean = lambda x: {k: x[k] for k in ("day", "sym", "S", "K", "exp", "td", "otm", "dist", "px", "vol", "oi", "volOi", "ask", "prem", "er", "Sx", "mult", "best", "bestX")}
    res = {"cfg": c, "mode": "jump", "at": iso(now_ny()), "from": max(c["from"], days[0]), "to": last, "split": split, "days": len(days), "contracts": len(rows),
           "signals": block(sig), "same": block(same), "byDist": by, "ladders": lad[-300:], "nLadders": len(lad),
           "today": [lean(x) for x in sorted([x for x in sig if x["day"] == last], key=lambda x: -x["vol"])],
           "open": [lean(x) for x in sorted([x for x in sig if x["mult"] is None], key=lambda x: x["day"])][-60:],
           "trades": [lean(x) for x in sorted(sig, key=lambda x: x["day"])][-3000:], "nSignals": len(sig)}
    store.put_json(f"uoa/res/{sub}", res)
    store.put_json(f"uoa/run/{sub}", {"cfg": c})
    return True


# ---------------------------------------------------------------- the list: every unusual contract of a day, no filter

def day_list(day=None):
    """One day's contracts as they came (newest day by default), plus the days available."""
    ix = _ix()
    days = sorted(ix["days"], reverse=True)
    d = day if day in ix["days"] else (days[0] if days else None)
    rows = []
    for r in store.get_json(f"uoa/d/{d}") or [] if d else []:
        x = dict(zip(FIELDS, r))
        dte = (date.fromisoformat(x["exp"]) - date.fromisoformat(d)).days if x["exp"] else None
        otm = None
        if x["S"] and x["K"]:
            otm = (x["K"] / x["S"] - 1) if x["type"] == "call" else (1 - x["K"] / x["S"])
        rows.append({"sym": x["sym"], "type": x["type"], "exp": x["exp"], "K": x["K"], "S": x["S"], "dte": dte, "otm": round(otm, 4) if otm is not None else None,
                     "vol": x["vol"], "oi": x["oi"], "volOi": round(x["vol"] / x["oi"], 1) if x["oi"] else None, "prem": x["prem"],
                     "px": round(x["prem"] / (x["vol"] * 100), 3) if x["vol"] else None, "ask": round(x["ask"] / x["vol"], 3) if x["vol"] else None,
                     "sweep": round(x["sweep"] / x["vol"], 3) if x["vol"] else None, "multi": round((x["multi"] + x["smulti"]) / x["vol"], 3) if x["vol"] else None,
                     "tvol": x["tvol"], "er": x["er"]})
    rows.sort(key=lambda x: -(x["prem"] or 0))
    return {"day": d, "days": days[:400], "rows": rows}


def refresh_today(sub):
    """Download the latest trading day now (the list's Refresh)."""
    import uwhales
    tok = uwhales.token(sub)
    days = trading_days(sub, (now_ny() - timedelta(days=10)).strftime("%Y-%m-%d"))
    if not days:
        raise BadRequest("No trading day found.")
    d = days[-1]
    rows = fetch_day(tok, d)
    store.put_json(f"uoa/d/{d}", rows)
    ix = _ix()
    ix["days"][d] = len(rows)
    ix["at"] = iso(now_ny())
    store.put_json("uoa/ix", ix)
    return day_list(d)


# ---------------------------------------------------------------- API

def view(sub):
    import jobs
    st = store.get_json(f"uoa/run/{sub}") or {}
    j = jobs.status(sub, "uoa")
    if j.get("status") == "running" and j.get("at", "") < iso(now_ny() - timedelta(minutes=20)):
        j["stale"] = True
    return {"cfg": clean(st.get("cfg")), "res": store.get_json(f"uoa/res/{sub}"), "data": status(), "job": j}


def data_start(sub, start):
    import jobs
    import uwhales
    uwhales.token(sub)
    s = str(start or "2023-01-01")[:10]
    return jobs.start(sub, "uoa", "uoadata", {"from": s})


def run_start(sub, cfg):
    import jobs
    if not status()["days"]:
        raise BadRequest("No unusual options data yet: download it first.")
    store.put_json(f"uoa/run/{sub}", {"cfg": clean(cfg)})
    return jobs.start(sub, "uoa", "uoarun", {})
