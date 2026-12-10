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
           "chgDays": 5, "bigMove": 2.0}
H = (1, 5, 20)
LEVELS = [(0, 20), (20, 40), (40, 60), (60, 80), (80, 101)]
CHG = [(-1000, -20), (-20, -5), (-5, 5), (5, 20), (20, 1000)]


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


def points(rows, chg):
    """Per day: return, IVR change, the IVR change over `chg` days, forward returns."""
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
    return {"same": same, "levels": _bucket_rows(allp, LEVELS, "rank"),
            "changes": _bucket_rows([p for p in allp if p["dRk"] is not None], CHG, "dRk"),
            "fwd": fwd, "base": base, "syms": syms, "days": len(allp),
            "from": min((p["d"] for p in allp), default=None), "to": max((p["d"] for p in allp), default=None)}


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
    per, miss = {}, []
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
        per[s] = points(rows, c["chgDays"])
    prog("Statistics…")
    res = analyse(per, c)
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
