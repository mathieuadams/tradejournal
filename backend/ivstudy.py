"""Swing -> IVR vs price: how the IV rank and the price move together, and whether the IV rank says anything about the
next move (its direction, its size).

Data: Unusual Whales iv-rank history (date, close, 1-year IV rank, IV) per symbol, the same series as the IV crush study
(ivcrush.iv_series) - as far back as the token's plan goes (API Basic / Advance: 2024-01-11). Cached a day per symbol.

  * Same day: corr(daily return, daily IVR change); the IVR change on up / down / big days.
  * Level: IVR buckets (0-20 ... 80-100) -> the next 1 / 5 / 20 days: average return, % up, average size (|return|).
  * Change: the IVR change over `chgDays` in buckets -> the same forward numbers.
  * Correlations pooled over all the symbols (days overlap for 5 / 20 days: the t-stats there are optimistic) and per symbol."""
import math
import time
from datetime import timedelta

import store
from util import iso, now_ny

DEFAULT = {"universe": "list", "symbols": "SPY,QQQ,IWM,AAPL,MSFT,NVDA,AMZN,META,GOOGL,TSLA,AMD,AVGO,NFLX,JPM,XOM",
           "chgDays": 5, "bigMove": 2.0, "length": 500, "hold": 20, "costPct": 5.0}
H = (1, 5, 20)
LEVELS = [(0, 20), (20, 40), (40, 60), (60, 80), (80, 101)]
CHG = [(-1000, -20), (-20, -5), (-5, 5), (5, 20), (20, 1000)]
ZONES = [(-99, -3), (-3, -2), (-2, -1), (-1, 1), (1, 2), (2, 3), (3, 99)]   # the close's place in the std-dev channel (σ)
IVG = [(0, 20), (20, 50), (50, 80), (80, 101)]


def clean(c):
    c = dict(c or {})
    out = {k: c.get(k, v) for k, v in DEFAULT.items()}
    out["universe"] = out["universe"] if out["universe"] in ("list", "nasdaq100") else "list"
    syms = [s.strip().upper() for s in str(out["symbols"] or "").replace(";", ",").replace(" ", ",").split(",") if s.strip()]
    out["symbols"] = ",".join(dict.fromkeys(syms))[:2000] or DEFAULT["symbols"]
    try:
        out["chgDays"] = max(1, min(60, int(out["chgDays"])))
    except (TypeError, ValueError):
        out["chgDays"] = DEFAULT["chgDays"]
    for k, lo, hi in (("hold", 5, 60),):
        try:
            out[k] = max(lo, min(hi, int(out[k])))
        except (TypeError, ValueError):
            out[k] = DEFAULT[k]
    try:
        out["costPct"] = max(0.0, min(50.0, float(out["costPct"])))
    except (TypeError, ValueError):
        out["costPct"] = DEFAULT["costPct"]
    try:
        out["length"] = max(50, min(2000, int(out["length"])))
    except (TypeError, ValueError):
        out["length"] = DEFAULT["length"]
    try:
        out["bigMove"] = max(0.2, min(20.0, float(out["bigMove"])))
    except (TypeError, ValueError):
        out["bigMove"] = DEFAULT["bigMove"]
    return out


def _k(sub, what):
    return f"ivstudy/u/{sub}/{what}"


def series(sub, tok, sym):
    """[[date, close, rank, iv], ...] (cached a day)."""
    import ivcrush
    key = f"ivstudy/s/{sym}"
    hit = store.get_json(key) or {}
    if hit.get("rows") is not None and hit.get("at", "") >= iso(now_ny() - timedelta(hours=20)):
        return hit["rows"]
    rows = ivcrush.iv_series(tok, sym)
    store.put_json(key, {"rows": rows, "at": iso(now_ny())})
    return rows


# ---------------------------------------------------------------- statistics

def corr(x, y):
    n = len(x)
    if n < 10:
        return None, n
    mx, my = sum(x) / n, sum(y) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(x, y))
    sxx = sum((a - mx) ** 2 for a in x)
    syy = sum((b - my) ** 2 for b in y)
    if sxx <= 0 or syy <= 0:
        return None, n
    return round(sxy / math.sqrt(sxx * syy), 3), n


def _tstat(r, n):
    if r is None or n < 4 or abs(r) >= 1:
        return None
    return round(r * math.sqrt((n - 2) / (1 - r * r)), 1)


def _mean(v):
    return sum(v) / len(v) if v else None


def _bucket_rows(pts, edges, key):
    """pts: dicts with key + f1/f5/f20 -> per bucket: n, avg return, % up, avg size for each horizon."""
    out = []
    for lo, hi in edges:
        g = [p for p in pts if lo <= p[key] < hi]
        row = {"lo": lo, "hi": hi, "n": len(g)}
        for h in H:
            f = [p[f"f{h}"] for p in g if p.get(f"f{h}") is not None]
            row[f"avg{h}"] = round(_mean(f), 5) if f else None
            row[f"up{h}"] = round(sum(1 for x in f if x > 0) / len(f), 3) if f else None
            row[f"size{h}"] = round(_mean([abs(x) for x in f]), 5) if f else None
            row[f"n{h}"] = len(f)
        out.append(row)
    return out


def chan_z(b, L):
    """{date: (z of the close in the point-in-time std-dev channel, slope sign)} from daily bars (FMP, longer history)."""
    import sdc
    sl = []
    base, sd = sdc.channel(b, L, sl)
    out = {}
    for i, x in enumerate(b):
        if base[i] is not None and sd[i]:
            out[x[0]] = (round((x[4] - base[i]) / sd[i], 3), 1 if (sl[i] or 0) > 0 else -1)
    return out


def points(rows, chg, zmap=None):
    """Per day: return, IVR change, the IVR change over `chg` days, forward returns (+ the channel z, slope)."""
    zmap = zmap or {}
    pts = []
    for i in range(1, len(rows)):
        d, c, rk = rows[i][0], rows[i][1], rows[i][2]
        c0, rk0 = rows[i - 1][1], rows[i - 1][2]
        if not c or not c0 or rk is None or rk0 is None:
            continue
        p = {"d": d, "rank": rk, "r1": c / c0 - 1, "dR": rk - rk0,
             "dRk": (rk - rows[i - chg][2]) if i >= chg and rows[i - chg][2] is not None else None}
        for h in H:
            p[f"f{h}"] = rows[i + h][1] / c - 1 if i + h < len(rows) and rows[i + h][1] else None
        lo = [rows[j][1] for j in range(i + 1, min(len(rows), i + 21)) if rows[j][1]]
        p["dd20"] = min(lo) / c - 1 if len(lo) >= 15 else None       # the worst close within 20 days
        z = zmap.get(d)
        p["z"], p["slope"] = (z[0], z[1]) if z else (None, None)
        pts.append(p)
    return pts


def analyse(per, c):
    """per: {sym: points} -> the tables."""
    allp = [p for v in per.values() for p in v]
    big = c["bigMove"] / 100
    same_r, same_n = corr([p["r1"] for p in allp], [p["dR"] for p in allp])
    up = [p["dR"] for p in allp if p["r1"] > 0]
    dn = [p["dR"] for p in allp if p["r1"] < 0]
    bup = [p["dR"] for p in allp if p["r1"] >= big]
    bdn = [p["dR"] for p in allp if p["r1"] <= -big]
    same = {"corr": same_r, "n": same_n, "t": _tstat(same_r, same_n),
            "upDays": {"n": len(up), "dR": round(_mean(up), 2) if up else None, "ivrDown": round(sum(1 for x in up if x < 0) / len(up), 3) if up else None},
            "downDays": {"n": len(dn), "dR": round(_mean(dn), 2) if dn else None, "ivrUp": round(sum(1 for x in dn if x > 0) / len(dn), 3) if dn else None},
            "bigUp": {"n": len(bup), "dR": round(_mean(bup), 2) if bup else None},
            "bigDown": {"n": len(bdn), "dR": round(_mean(bdn), 2) if bdn else None}}
    fwd = {}
    for h in H:
        q = [p for p in allp if p[f"f{h}"] is not None]
        a, n = corr([p["rank"] for p in q], [p[f"f{h}"] for p in q])
        b, _ = corr([p["rank"] for p in q], [abs(p[f"f{h}"]) for p in q])
        qc = [p for p in q if p["dRk"] is not None]
        cc, nc = corr([p["dRk"] for p in qc], [p[f"f{h}"] for p in qc])
        fwd[str(h)] = {"rankDir": a, "rankDirT": _tstat(a, n), "rankSize": b, "rankSizeT": _tstat(b, n), "chgDir": cc, "chgDirT": _tstat(cc, nc),
                       "n": n, "overlap": h > 1}
    syms = []
    for s, v in per.items():
        if len(v) < 30:
            continue
        a, n = corr([p["r1"] for p in v], [p["dR"] for p in v])
        q = [p for p in v if p["f20"] is not None]
        b, _ = corr([p["rank"] for p in q], [p["f20"] for p in q])
        z, _ = corr([p["rank"] for p in q], [abs(p["f20"]) for p in q])
        syms.append({"sym": s, "days": len(v), "from": v[0]["d"], "rank": round(v[-1]["rank"], 1), "same": a, "rankDir20": b, "rankSize20": z,
                     "up20HighRank": round(_mean([p["f20"] for p in q if p["rank"] >= 80]), 4) if any(p["rank"] >= 80 for p in q) else None,
                     "up20LowRank": round(_mean([p["f20"] for p in q if p["rank"] < 20]), 4) if any(p["rank"] < 20 for p in q) else None})
    syms.sort(key=lambda x: x["same"] if x["same"] is not None else 0)
    base = {}
    for h in H:
        f = [p[f"f{h}"] for p in allp if p[f"f{h}"] is not None]
        base[str(h)] = {"avg": round(_mean(f), 5) if f else None, "up": round(sum(1 for x in f if x > 0) / len(f), 3) if f else None,
                        "size": round(_mean([abs(x) for x in f]), 5) if f else None}
    zone = _zones(allp, c)
    return {"zone": zone, "same": same, "levels": _bucket_rows(allp, LEVELS, "rank"),
            "changes": _bucket_rows([p for p in allp if p["dRk"] is not None], CHG, "dRk"),
            "fwd": fwd, "base": base, "syms": syms, "days": len(allp),
            "from": min((p["d"] for p in allp), default=None), "to": max((p["d"] for p in allp), default=None)}


def _cell(g):
    f5 = [p["f5"] for p in g if p["f5"] is not None]
    f20 = [p["f20"] for p in g if p["f20"] is not None]
    dd = [p["dd20"] for p in g if p["dd20"] is not None]
    if not f20:
        return {"n": len(g)}
    m = _mean(f20)
    sdv = math.sqrt(sum((x - m) ** 2 for x in f20) / max(1, len(f20) - 1)) if len(f20) > 1 else 0
    return {"n": len(g), "avg5": round(_mean(f5), 4) if f5 else None, "avg20": round(m, 4), "down20": round(sum(1 for x in f20 if x < 0) / len(f20), 3),
            "dd5": round(sum(1 for x in dd if x <= -0.05) / len(dd), 3) if dd else None, "t": round(m / sdv * math.sqrt(len(f20) / 20), 1) if sdv else None}


def _zones(allp, c):
    """The channel zone (σ) x the IV rank group -> the next 5 / 20 days: average, % down after 20 days, % that drop 5%+
    at some close within 20 days. t: on independent 20-day blocks (n / 20)."""
    q = [p for p in allp if p.get("z") is not None]
    if not q:
        return None
    rows = []
    for lo, hi in ZONES:
        g = [p for p in q if lo <= p["z"] < hi]
        row = {"lo": lo, "hi": hi, "all": _cell(g), "ivr": [_cell([p for p in g if a <= p["rank"] < b]) for a, b in IVG],
               "rising": _cell([p for p in g if p["slope"] > 0]), "falling": _cell([p for p in g if p["slope"] < 0])}
        rows.append(row)
    top = [p for p in q if p["z"] >= 3]
    bot = [p for p in q if p["z"] <= -3]
    focus = {"top": {"highIvr": _cell([p for p in top if p["rank"] >= 80]), "lowIvr": _cell([p for p in top if p["rank"] < 50]),
                     "highIvrRising": _cell([p for p in top if p["rank"] >= 80 and p["slope"] > 0]),
                     "highIvrUp": _cell([p for p in top if p["rank"] >= 80 and (p["dRk"] or 0) >= 10])},
             "bottom": {"highIvr": _cell([p for p in bot if p["rank"] >= 80]), "lowIvr": _cell([p for p in bot if p["rank"] < 50])}}
    return {"rows": rows, "ivg": IVG, "focus": focus, "base": _cell(q), "days": len(q), "length": c["length"]}


# ---------------------------------------------------------------- volatility trading: the straddle

def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def straddle(iv, T):
    """At-the-money straddle as a fraction of the price (Black-Scholes, no rates): 2 (2 N(σ√T / 2) - 1)."""
    return 2 * (2 * _ncdf(iv * math.sqrt(T) / 2) - 1)


IVRV = [(0, 0.8), (0.8, 1.0), (1.0, 1.25), (1.25, 1.6), (1.6, 99)]


def vol_points(rows, hold, ern=()):
    """Per day: the IV, the trailing 20-day realized vol, and the short at-the-money straddle sold at the IV and held
    `hold` trading days to its expiry: premium (% of the price), the move, the seller's return on the premium, the
    realized vol over the hold, and whether an earnings date falls inside."""
    import bisect
    out = []
    cl = [r[1] for r in rows]
    ern = sorted(ern)
    for i in range(21, len(rows) - hold):
        iv = rows[i][3]
        if iv is None or not cl[i]:
            continue
        iv = iv / 100 if iv > 3 else iv                           # % -> fraction
        if not 0.03 < iv < 5:
            continue
        lr = [math.log(cl[j] / cl[j - 1]) for j in range(i - 19, i + 1) if cl[j] and cl[j - 1]]
        rv = math.sqrt(sum(x * x for x in lr) / len(lr) * 252) if len(lr) >= 15 else None
        fr = [math.log(cl[j] / cl[j - 1]) for j in range(i + 1, i + hold + 1) if cl[j] and cl[j - 1]]
        rvf = math.sqrt(sum(x * x for x in fr) / len(fr) * 252) if len(fr) >= hold * 0.8 else None
        prem = straddle(iv, hold / 252)
        mv = abs(cl[i + hold] / cl[i] - 1)
        k = bisect.bisect_right(ern, rows[i][0])
        e_in = k < len(ern) and ern[k] <= rows[i + hold][0]
        out.append({"d": rows[i][0], "iv": iv, "rank": rows[i][2], "rv": rv, "ivrv": iv / rv if rv else None, "rvf": rvf,
                    "prem": prem, "move": mv, "sell": (prem - mv) / prem, "earn": e_in})
    return out


def _vcell(g, cost):
    g = [p for p in g]
    if not g:
        return {"n": 0}
    sr = [p["sell"] - cost for p in g]                           # the seller, after the round-trip cost (share of the premium)
    m = _mean(sr)
    sdv = math.sqrt(sum((x - m) ** 2 for x in sr) / max(1, len(sr) - 1)) if len(sr) > 1 else 0
    vrp = [p["iv"] - p["rvf"] for p in g if p["rvf"] is not None]
    return {"n": len(g), "iv": round(_mean([p["iv"] for p in g]), 3), "rvf": round(_mean([p["rvf"] for p in g if p["rvf"] is not None]), 3) if vrp else None,
            "vrp": round(_mean(vrp), 3) if vrp else None, "prem": round(_mean([p["prem"] for p in g]), 4), "move": round(_mean([p["move"] for p in g]), 4),
            "ratio": round(_mean([p["move"] / p["prem"] for p in g]), 3), "sell": round(m, 3), "win": round(sum(1 for x in sr if x > 0) / len(sr), 3),
            "worst": round(min(sr), 2), "p5": round(sorted(sr)[max(0, int(len(sr) * 0.05) - 1)], 2),
            "buy": round(_mean([-x - 2 * cost for x in sr]) if sr else 0, 3), "t": round(m / sdv * math.sqrt(len(sr) / 20), 1) if sdv else None}


def vol_study(vper, c):
    cost = c["costPct"] / 100
    allv = [p for v in vper.values() for p in v]
    if not allv:
        return None
    noe = [p for p in allv if not p["earn"]]
    grp = lambda pts, key, edges: [{"lo": lo, "hi": hi, **_vcell([p for p in pts if p.get(key) is not None and lo <= p[key] < hi], cost)} for lo, hi in edges]
    combo = []
    for lo, hi in LEVELS:
        for a, b in IVRV:
            g = [p for p in noe if lo <= p["rank"] < hi and p["ivrv"] is not None and a <= p["ivrv"] < b]
            combo.append({"rank": [lo, hi], "ivrv": [a, b], **_vcell(g, cost)})
    syms = []
    for s_, v in vper.items():
        ne = [p for p in v if not p["earn"]]
        if len(ne) >= 40:
            x = _vcell(ne, cost)
            syms.append({"sym": s_, "n": x["n"], "iv": x["iv"], "vrp": x["vrp"], "ratio": x["ratio"], "sell": x["sell"], "win": x["win"], "worst": x["worst"],
                         "ivNow": round(v[-1]["iv"], 3), "rankNow": v[-1]["rank"]})
    syms.sort(key=lambda x: -x["sell"])
    return {"all": _vcell(allv, cost), "noEarn": _vcell(noe, cost), "earn": _vcell([p for p in allv if p["earn"]], cost),
            "byRank": grp(noe, "rank", LEVELS), "byIvrv": grp(noe, "ivrv", IVRV), "combo": combo, "syms": syms,
            "hold": c["hold"], "cost": c["costPct"], "days": len(allv)}


# ---------------------------------------------------------------- the run

def run_job(sub, prog, deadline):
    import uwhales
    st = store.get_json(_k(sub, "run")) or {}
    c = clean(st.get("cfg"))
    if c["universe"] == "nasdaq100":
        import trsi
        m = trsi.members(sub)
        syms = sorted(s for s, iv in m.items() if trsi.member_on(iv, now_ny().date().isoformat()))
    else:
        syms = c["symbols"].split(",")
    tok = uwhales.token(sub)
    per, miss, vper = {}, [], {}
    for i, s in enumerate(syms):
        if time.time() > deadline - 45:
            return False                                    # cached as they come: go on in a new run
        prog(f"IV rank history {i + 1}/{len(syms)}: {s}…")
        try:
            rows = series(sub, tok, s)
        except Exception as e:
            miss.append(f"{s} ({str(e)[:60]})")
            continue
        if len(rows) < 40:
            miss.append(f"{s} (no history)")
            continue
        try:
            import sdc
            zmap = chan_z(sdc.prices(sub, s), c["length"])
        except Exception as e:
            zmap = {}
            miss.append(f"{s} channel ({str(e)[:40]})")
        per[s] = points(rows, c["chgDays"], zmap)
        try:
            import fmp
            ern = [e["date"] for e in fmp.earnings(sub, s)] if s not in ("SPY", "QQQ", "IWM", "DIA") else []
        except Exception:
            ern = []
        vper[s] = vol_points(rows, c["hold"], ern)
    prog("Statistics…")
    res = analyse(per, c)
    res["vol"] = vol_study(vper, c)
    res.update(cfg=c, at=iso(now_ny()), n=len(per), missing=miss)
    store.put_json(_k(sub, "res"), res)
    return True


def run_start(sub, cfg):
    import jobs
    store.put_json(_k(sub, "run"), {"cfg": clean(cfg), "at": iso(now_ny())})
    return jobs.start(sub, "ivstudy", "ivstudyrun", {})


def view(sub):
    import jobs
    st = store.get_json(_k(sub, "run")) or {}
    return {"cfg": clean(st.get("cfg")), "res": store.get_json(_k(sub, "res")), "job": jobs.status(sub, "ivstudy"), "default": DEFAULT}
