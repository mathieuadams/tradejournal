"""Swing -> Triple RSI (Quantified Strategies): buy at the close when
  1. the 5-day RSI is below 30,
  2. the 5-day RSI has fallen three days in a row,
  3. the 5-day RSI was below 60 three trading days ago,
  4. the close is above its 200-day moving average;
sell at the close when the 5-day RSI closes above 50 (their exit rule). Long only, one position per stock.

Universe: the Nasdaq-100 point in time (FMP's current list + its add / remove history: a stock counts only while it was a
member), and QQQ itself as its own line. Prices: FMP dividend-adjusted daily (shared with the std-dev channel).
Benchmarks: each trade's $1,000 in QQQ / SPY over the same days, and QQQ / SPY bought and held (sdc.bench)."""
import time
from datetime import timedelta

import store
from util import iso, now_ny

FROM = "2008-01-01"
DEFAULT = {"universe": "nasdaq100", "rsiLen": 5, "below": 30.0, "falls": 3, "lookback": 3, "was": 60.0, "ma": 200,
           "exitAbove": 50.0, "maxHold": 0, "stopPct": 0.0, "from": "2010-01-01", "split": "2021-01-01", "cost": 0.05}
UNIVERSES = ("nasdaq100", "qqq")


def clean(c):
    c = dict(c or {})
    out = {}
    for k, v in DEFAULT.items():
        x = c.get(k, v)
        try:
            out[k] = x if isinstance(v, str) else type(v)(x)
        except (TypeError, ValueError):
            out[k] = v
    if out["universe"] not in UNIVERSES:
        out["universe"] = DEFAULT["universe"]
    out["rsiLen"] = max(2, min(50, out["rsiLen"]))
    out["falls"] = max(0, min(10, out["falls"]))
    out["lookback"] = max(1, min(20, out["lookback"]))
    out["ma"] = max(0, min(400, out["ma"]))
    out["maxHold"] = max(0, min(500, out["maxHold"]))
    out["stopPct"] = max(0.0, min(50.0, out["stopPct"]))
    out["cost"] = max(0.0, min(2.0, out["cost"]))
    for k in ("from", "split"):
        out[k] = str(out[k] or DEFAULT[k])[:10]
    if out["from"] < FROM:
        out["from"] = FROM
    return out


def _k(sub, what):
    return f"trsi/u/{sub}/{what}"


# ---------------------------------------------------------------- the universe, point in time

IDX = {"ndx": ("nasdaq-constituent", "historical-nasdaq-constituent"), "spx": ("sp500-constituent", "historical-sp500-constituent")}


def members(sub, which="ndx"):
    """{sym: [[start, end], ...]} index membership ("" = open-ended) from FMP's current list and its history of
    changes (Nasdaq-100 "ndx" or S&P 500 "spx"). Cached a week."""
    key = "trsi/ndx" if which == "ndx" else "trsi/" + which
    hit = store.get_json(key) or {}
    if hit.get("m") and hit.get("at", "") >= iso(now_ny() - timedelta(days=7)):
        return hit["m"]
    import fmp
    k = fmp._key(sub)
    cur = [str(r.get("symbol") or "").upper().replace(".", "-") for r in (fmp._get(k, IDX[which][0], {}) or []) if r.get("symbol")]
    try:
        hist = fmp._get(k, IDX[which][1], {}) or []
    except Exception:
        hist = []
    ev = []                                                 # (date, sym, +1 added / -1 removed)
    for r in hist if isinstance(hist, list) else []:
        d = str(r.get("date") or r.get("dateAdded") or "")[:10]
        if not d:
            continue
        a = str(r.get("symbol") or "").upper().replace(".", "-")
        x = str(r.get("removedTicker") or "").upper().replace(".", "-")
        if a:
            ev.append((d, a, 1))
        if x:
            ev.append((d, x, -1))
    ev.sort()
    m, open_ = {}, {}                                       # open_[s]: the start of its current membership
    for d, s_, kind in ev:                                  # replay the changes from the oldest
        if kind > 0:
            open_.setdefault(s_, d)
        else:
            m.setdefault(s_, []).append([open_.pop(s_, ""), d])
    for s_ in set(cur) | set(open_):
        if s_ in open_:
            m.setdefault(s_, []).append([open_[s_], ""])
        elif s_ not in m:
            m[s_] = [["", ""]]                              # a member since before the history
        elif m[s_][-1][1]:
            m[s_].append([m[s_][-1][1], ""])                # in the current list after its last recorded removal
    m = {s: iv for s, iv in m.items() if s and iv}
    store.put_json(key, {"m": m, "at": iso(now_ny())})
    return m


def member_on(iv, d):
    return any((not a or a <= d) and (not b or d < b) for a, b in iv)


# ---------------------------------------------------------------- indicators

def rsi(c, n):
    """Wilder's RSI (TradingView's ta.rsi)."""
    out = [None] * len(c)
    if len(c) <= n:
        return out
    g = l = 0.0
    for i in range(1, n + 1):
        ch = c[i] - c[i - 1]
        g += max(ch, 0.0)
        l += max(-ch, 0.0)
    g, l = g / n, l / n
    out[n] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    for i in range(n + 1, len(c)):
        ch = c[i] - c[i - 1]
        g = (g * (n - 1) + max(ch, 0.0)) / n
        l = (l * (n - 1) + max(-ch, 0.0)) / n
        out[i] = 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    return out


def sma(c, n):
    out, s = [None] * len(c), 0.0
    for i, x in enumerate(c):
        s += x
        if i >= n:
            s -= c[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def signal(r, c, ma, i, cfg):
    """The four entry rules on bar i."""
    L, k = cfg["falls"], cfg["lookback"]
    if i < max(L, k) or r[i] is None or r[i] >= cfg["below"]:
        return False
    if any(r[i - j] is None or r[i - j - 1] is None or r[i - j] >= r[i - j - 1] for j in range(L)):
        return False                                        # fell on each of the last `falls` days
    if r[i - k] is None or r[i - k] >= cfg["was"]:
        return False
    if cfg["ma"] and (ma[i] is None or c[i] <= ma[i]):
        return False
    return True


def trades(sym, b, cfg, ok=lambda d: True):
    """The trades on one symbol: in at the signal's close, out at the close the RSI goes above exitAbove (or maxHold /
    the stop)."""
    d = [x[0] for x in b]
    c = [x[4] for x in b]
    r = rsi(c, cfg["rsiLen"])
    ma = sma(c, cfg["ma"]) if cfg["ma"] else [None] * len(c)
    cost = cfg["cost"] / 100
    out, i, n = [], 0, len(b)
    while i < n:
        if d[i] < cfg["from"] or not ok(d[i]) or not signal(r, c, ma, i, cfg):
            i += 1
            continue
        e, px = i, c[i]
        stop = px * (1 - cfg["stopPct"] / 100) if cfg["stopPct"] else None
        x, why, xp = None, "open", c[-1]
        for j in range(e + 1, n):
            if stop and b[j][3] <= stop:
                x, why, xp = j, "stop", min(b[j][1], stop)
                break
            if r[j] is not None and r[j] > cfg["exitAbove"]:
                x, why, xp = j, "target", c[j]
                break
            if cfg["maxHold"] and j - e >= cfg["maxHold"]:
                x, why, xp = j, "time", c[j]
                break
        if x is None:
            x = n - 1
        out.append({"sym": sym, "side": "long", "touch": d[e], "entry": d[e], "exit": d[x], "px": round(px, 2), "xp": round(xp, 2),
                    "ret": round(xp / px - 1 - 2 * cost, 4), "days": x - e, "why": why, "rsi": round(r[e], 1)})
        i = x + 1
    return out


def equity(ts):
    """All-in, one trade at a time in entry order (the article's portfolio): growth, CAGR, max drawdown, time in market."""
    closed = sorted((t for t in ts if t["why"] != "open"), key=lambda t: t["entry"])
    eq, pk, mdd, last, days, path = 1.0, 1.0, 0.0, "", 0, []
    for t in closed:
        if t["entry"] < last:
            continue                                        # busy: already in a trade
        eq *= 1 + t["ret"]
        pk = max(pk, eq)
        mdd = min(mdd, eq / pk - 1)
        last, days = t["exit"], days + t["days"]
        path.append([t["exit"], round(eq, 4)])
    return {"x": round(eq, 3), "mdd": round(mdd, 4), "trades": len(path), "daysIn": days, "path": path}


# ---------------------------------------------------------------- the run

def run_job(sub, prog, deadline):
    import sdc
    st = store.get_json(_k(sub, "run")) or {}
    c = clean(st.get("cfg"))
    m = members(sub) if c["universe"] == "nasdaq100" else {}
    syms = sorted(m) if c["universe"] == "nasdaq100" else []
    prog(f"Prices: {len(syms)} Nasdaq-100 members (current + removed) + QQQ / SPY…")

    def one(s):
        return sdc.prices(sub, s)
    got = sdc._pool(one, syms + ["QQQ", "SPY"], deadline - 60)
    if len(got) < len(syms) + 2 and time.time() > deadline - 60:
        return False                                        # cached as they come: go on in a new run
    prog("Backtest…")
    ts, miss = [], []
    for s in syms:
        b = got.get(s)
        if not b or len(b) < 250:
            miss.append(s)
            continue
        iv = m[s]
        ts += trades(s, b, c, lambda d, iv=iv: member_on(iv, d))
    ts.sort(key=lambda t: t["entry"])
    qb = got.get("QQQ") or []
    qq = trades("QQQ", qb, c) if qb else []
    idx = {"QQQ": got.get("QQQ"), "SPY": got.get("SPY")}
    main = ts if c["universe"] == "nasdaq100" else qq
    years_q = (len(qb) / 252) if qb else None
    res = {"cfg": c, "at": iso(now_ny()), "n": len(syms), "missing": miss,
           "stats": sdc.split_stats(main, c["split"]), "years": sdc.by_year(main), "trades": main[-800:],
           "qqq": {"stats": sdc.split_stats(qq, c["split"]), "equity": equity(qq), "trades": qq[-300:],
                   "buyHold": round(qb[-1][4] / next(x[4] for x in qb if x[0] >= c["from"]) , 3) if qb else None},
           "bench": sdc.bench(main, [], idx), "open": [t for t in main if t["why"] == "open"],
           "today": _today(got, syms, m, c)}
    store.put_json(_k(sub, "res"), res)
    return True


def _today(got, syms, m, c):
    """The members with all four rules true on the last bar."""
    out = []
    for s in syms + ["QQQ"]:
        b = got.get(s)
        if not b or len(b) < 250 or (s != "QQQ" and not member_on(m[s], b[-1][0])):
            continue
        cl = [x[4] for x in b]
        r = rsi(cl, c["rsiLen"])
        ma = sma(cl, c["ma"]) if c["ma"] else [None] * len(cl)
        i = len(b) - 1
        if r[i] is not None and (r[i] < c["below"] + 10):
            out.append({"sym": s, "date": b[i][0], "close": round(cl[i], 2), "rsi": round(r[i], 1),
                        "rsi3": round(r[i - c["lookback"]], 1) if r[i - c["lookback"]] is not None else None,
                        "aboveMa": bool(c["ma"] and ma[i] and cl[i] > ma[i]), "signal": signal(r, cl, ma, i, c)})
    out.sort(key=lambda x: (not x["signal"], x["rsi"]))
    return out[:40]


def run_start(sub, cfg):
    import jobs
    store.put_json(_k(sub, "run"), {"cfg": clean(cfg), "at": iso(now_ny())})
    return jobs.start(sub, "trsi", "trsirun", {})


def view(sub):
    import jobs
    st = store.get_json(_k(sub, "run")) or {}
    return {"cfg": clean(st.get("cfg")), "res": store.get_json(_k(sub, "res")), "job": jobs.status(sub, "trsi"), "default": DEFAULT}
