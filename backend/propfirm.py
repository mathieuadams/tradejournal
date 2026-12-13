"""Running -> Prop firm challenge: would the strategies pass a futures prop-firm evaluation?

Each strategy's trades (the study's full history, then paper) are replayed in a challenge account starting on every
trading day in turn: profit target, max loss limit (end-of-day or trade-by-trade trailing, or static; it stops trailing
once the floor reaches the starting balance, plus `lock`), optional daily loss limit (a soft stop for the day, or a
fail), consistency (best day <= x% of the total profit), minimum days and a time limit. Size in minis or micros
(micro = a tenth of the mini's P&L, its own commission). Out: pass rate, why the rest failed, days to pass, the cost of
getting funded (fees / pass rate), for each size, so the best size shows.

The trailing here runs on closed trades: a trade's open loss is not seen, so "intraday trailing" is a bit kinder than
the real rule (the drawdown inside a trade can breach first)."""
import statistics
from datetime import date, timedelta

import store
import strategy
from util import BadRequest

FIRMS = {
    "topstep50": {"name": "Topstep 50K Combine", "target": 3000, "mll": 2000, "trail": "eod", "lock": 0, "dll": 0, "dllHard": False,
                  "consistency": 50, "minDays": 2, "maxMinis": 5, "fee": 49, "maxDays": 60},
    "topstep100": {"name": "Topstep 100K Combine", "target": 6000, "mll": 3000, "trail": "eod", "lock": 0, "dll": 0, "dllHard": False,
                   "consistency": 50, "minDays": 2, "maxMinis": 10, "fee": 99, "maxDays": 60},
    "apex50eod": {"name": "Apex 50K (EOD trailing)", "target": 3000, "mll": 2000, "trail": "eod", "lock": 100, "dll": 0, "dllHard": False,
                  "consistency": 0, "minDays": 1, "maxMinis": 6, "fee": 167, "maxDays": 60},
    "apex50intra": {"name": "Apex 50K (intraday trailing)", "target": 3000, "mll": 2000, "trail": "intraday", "lock": 100, "dll": 0, "dllHard": False,
                    "consistency": 0, "minDays": 1, "maxMinis": 6, "fee": 167, "maxDays": 60},
    "tpt50": {"name": "Take Profit Trader 50K Test", "target": 3000, "mll": 2000, "trail": "eod", "lock": 0, "dll": 0, "dllHard": False,
              "consistency": 0, "minDays": 3, "maxMinis": 6, "fee": 170, "maxDays": 60},
    "mffu50": {"name": "MyFundedFutures 50K Rapid", "target": 3000, "mll": 2000, "trail": "eod", "lock": 0, "dll": 0, "dllHard": False,
               "consistency": 0, "minDays": 1, "maxMinis": 4, "fee": 150, "maxDays": 60},
}
MICRO_COMM = 0.62                                       # $ a side, a micro contract (approx.)


def clean(r):
    base = dict(FIRMS.get(r.get("firm") or "topstep50") or FIRMS["topstep50"])
    out = {"firm": r.get("firm") if r.get("firm") in FIRMS else "topstep50", **base}
    try:
        for k, lo, hi in (("target", 100, 1e6), ("mll", 100, 1e6), ("lock", 0, 1e5), ("dll", 0, 1e6), ("consistency", 0, 100), ("minDays", 0, 60),
                          ("maxMinis", 1, 100), ("fee", 0, 10000), ("maxDays", 5, 500)):
            if r.get(k) not in (None, ""):
                out[k] = max(lo, min(hi, float(r[k])))
    except (TypeError, ValueError):
        raise BadRequest("Prop firm settings must be numbers.")
    if r.get("trail") in ("eod", "intraday", "static"):
        out["trail"] = r["trail"]
    if "dllHard" in r:
        out["dllHard"] = bool(r["dllHard"])
    out["unit"] = "micro" if r.get("unit") == "micro" else "mini"
    out["source"] = r.get("source") if r.get("source") in ("study", "paper", "both") else "both"
    return out


def _trades(sub, s, source):
    st = strategy.trades(sub, s["id"], "study") if source in ("study", "both") else []
    pp = strategy.trades(sub, s["id"], "paper") if source in ("paper", "both") else []
    pp = [t for t in pp if t.get("status", "closed") == "closed"]
    if st and pp:                                          # paper continues after the study's last day
        last = max(t["d"] for t in st)
        pp = [t for t in pp if t["d"] > last]
    out = []
    for t in st + pp:
        if t.get("why") == "open" or t.get("gross") is None:
            continue
        c = t.get("c") or 1
        out.append({"d": t["d"], "out": t.get("out") or t["d"], "g1": t["gross"] / c, "c1": t["cost"] / c, "s": t.get("s")})
    return sorted(out, key=lambda t: (t["d"], t["out"]))


def _unit_pnl(t, unit, comm_mini):
    """One contract's net P&L, mini or micro."""
    if unit == "mini":
        return t["g1"] - t["c1"]
    slip = max(0.0, t["c1"] - 2 * comm_mini)               # the mini's slippage in $, a micro's is a tenth
    return t["g1"] / 10 - (2 * MICRO_COMM + slip / 10)


def _calendar(a, b):
    d, out = date.fromisoformat(a), []
    e = date.fromisoformat(b)
    while d <= e:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def simulate(days, cal, R, n):
    """Every start day: walk forward until pass / fail / time out. days: {date: [trade P&L for 1 unit, in order]}."""
    tgt, mll, lock, dll = R["target"], R["mll"], R["lock"], R["dll"]
    cons, mind, maxd, trail = R["consistency"] / 100, int(R["minDays"]), int(R["maxDays"]), R["trail"]
    res = {"pass": 0, "mll": 0, "dll": 0, "time": 0, "open": 0, "days": [], "starts": 0}
    for k in range(len(cal)):
        if not days.get(cal[k]):
            continue                                       # a challenge starts on a day the strategy trades
        res["starts"] += 1
        bal, hw, floor, best, traded, done = 0.0, 0.0, -mll, 0.0, 0, None
        for j in range(k, min(len(cal), k + maxd)):
            ts = days.get(cal[j]) or []
            day = 0.0
            for p in ts:
                if dll and day <= -dll:
                    break
                v = p * n
                if dll and day + v < -dll and not R["dllHard"]:
                    v = -dll - day                          # the platform flattens at the limit (approx.)
                day += v
                bal += v
                if trail == "intraday":
                    hw = max(hw, bal)
                    floor = max(floor, min(hw - mll, lock))
                if bal <= floor:
                    done = "mll"
                    break
            if done:
                break
            if dll and R["dllHard"] and day <= -dll:
                done = "dll"
                break
            if ts:
                traded += 1
                best = max(best, day)
            if trail == "eod":
                hw = max(hw, bal)
                floor = max(floor, min(hw - mll, lock))
            if bal >= tgt and traded >= mind and (not cons or best <= cons * bal):
                done = "pass"
                res["days"].append(j - k + 1)
                break
        if done is None:
            done = "time" if k + maxd <= len(cal) else "open"
        res[done] += 1
    return res


def run(sub, r):
    R = clean(r or {})
    rows, combo = [], {}
    strats = [s for s in strategy._all(sub) if (s.get("paper") or {}).get("on") or (s.get("paper") or {}).get("kill")]
    if r.get("ids"):
        strats = [s for s in strategy._all(sub) if s["id"] in set(r["ids"])]
    if not strats:
        return {"rules": R, "firms": {k: v["name"] for k, v in FIRMS.items()}, "presets": FIRMS, "rows": [], "sizes": [],
                "msg": "No strategies in paper trading: start one in Research to simulate it here."}
    comm_mini = strategy.COSTS["comm"]
    maxn = int(R["maxMinis"] * (10 if R["unit"] == "micro" else 1))
    sizes = sorted({x for x in ([1, 2, 3, 4, 5, 6, 8, 10, 12, 15, 20, 25, 30, 40, 50, 60, 80, 100] if R["unit"] == "micro" else range(1, 16)) if x <= maxn})
    allc = []
    for s in strats:
        ts = _trades(sub, s, R["source"])
        if len(ts) < 5:
            rows.append({"id": s["id"], "name": s["name"], "error": "Not enough trades."})
            continue
        days = {}
        for t in ts:
            p = _unit_pnl(t, R["unit"], comm_mini)
            days.setdefault(t["d"], []).append(p)
            combo.setdefault(t["d"], []).append((t["out"], p))
        cal = _calendar(ts[0]["d"], ts[-1]["d"])
        allc.append(cal)
        rows.append(_row(s["id"], s["name"], days, cal, R, sizes, len(ts)))
    if len(strats) > 1 and allc:
        days = {d: [p for _, p in sorted(v)] for d, v in combo.items()}
        cal = _calendar(min(c[0] for c in allc), max(c[-1] for c in allc))
        rows.append(_row("all", "All of them in one account", days, cal, R, sizes, sum(len(v) for v in days.values())))
    return {"rules": R, "firms": {k: v["name"] for k, v in FIRMS.items()}, "presets": FIRMS, "rows": rows, "sizes": sizes}


def _row(sid, name, days, cal, R, sizes, n_tr):
    dn = [sum(v) for v in days.values()]
    per = []
    for n in sizes:
        x = simulate(days, cal, R, n)
        dec = x["pass"] + x["mll"] + x["dll"] + x["time"]
        pr = x["pass"] / dec if dec else None
        med = statistics.median(x["days"]) if x["days"] else None
        months = (statistics.mean(x["days"]) / 21 if x["days"] else 1)
        per.append({"n": n, "starts": dec, "pass": round(pr, 3) if pr is not None else None, "mll": round(x["mll"] / dec, 3) if dec else None,
                    "dll": round(x["dll"] / dec, 3) if dec else None, "time": round(x["time"] / dec, 3) if dec else None,
                    "days": med, "cost": round(R["fee"] * max(1, months) / pr) if pr else None})
    ok = [p for p in per if p["pass"] is not None]
    best = max(ok, key=lambda p: (p["pass"], -(p["days"] or 999))) if ok else None
    return {"id": sid, "name": name, "trades": n_tr, "tradeDays": len(days), "from": cal[0], "to": cal[-1],
            "day": {"avg": round(statistics.mean(dn), 1), "worst": round(min(dn), 1), "best": round(max(dn), 1),
                    "sd": round(statistics.pstdev(dn), 1)}, "sizes": per, "best": best}
