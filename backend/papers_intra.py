"""Papers -> intraday mode: opening-range strategies on Alpaca 5-minute bars (SIP, 2016 on), split-adjusted, regular hours.

Data: store "i5/{SYM}/{YYYY}" = {date: [[minute from 09:30, o, h, l, c, v], ...]} (bar start), fetched with the user's
Alpaca key in batches of symbols x one year (Alpaca's multi-symbol bars endpoint), shared by every user (market data).
"i5/_have/{SYM}" = {"y": {YYYY: last date stored}, "done": [final years]}.

The strategy (Zarattini, Barbon & Aziz's ORB family, every knob exposed):
  each day, the stocks "in play": opening-range volume / its average over the last rvol_n days >= rvol_min, price, ATR and
  average-volume floors, an optional daily-bar filter (yesterday's values); ranked by that relative volume, top_n kept.
  Direction: the first range's candle (up -> long, down -> short, doji -> none), or both sides, or long / short only.
  Entry: a stop order at the range high (long) / low (short) after the range, until last_entry; or at the range's close.
  Stop: a fraction of the 14-day ATR, the range, or a % of the price. Optional target in R. Flat at exit_time.
  Size: risk_pct of equity per trade, at most max_lev / top_n of equity per position (the paper: 1% risk, 4x leverage).
A 5-minute bar that holds both the entry and the stop counts as stopped (conservative; the paper used 1-minute bars)."""
import math
import time
from datetime import date, datetime, timedelta

import store
from util import BadRequest, iso, now_ny

FROM = "2016-01-01"
DEFAULT = {"range_min": 5, "direction": "candle", "entry": "stop", "stop": {"type": "atr", "mult": 0.1, "n": 14}, "target_r": 0,
           "exit_time": "16:00", "last_entry": "15:55", "rvol_min": 1.0, "rvol_n": 14, "top_n": 20, "min_price": 5.0, "min_atr": 0.5,
           "min_avg_vol": 1000000, "risk_pct": 1.0, "max_lev": 4.0, "filter": None}
BATCH = 40


def _mins(hm):
    h, m = map(int, str(hm).split(":"))
    return (h - 9) * 60 + m - 30


def clean(i):
    i = {**DEFAULT, **(i or {})}
    out = dict(DEFAULT)
    try:
        out["range_min"] = int(i["range_min"]) if int(i["range_min"]) in (5, 10, 15, 30, 60) else 5
        for k, lo, hi in (("target_r", 0, 50), ("rvol_min", 0, 1000), ("min_price", 0, 10000), ("min_atr", 0, 1000),
                          ("min_avg_vol", 0, 1e10), ("risk_pct", 0.01, 10), ("max_lev", 0.1, 10)):
            out[k] = max(lo, min(hi, float(i[k])))
        out["rvol_n"] = max(2, min(60, int(i["rvol_n"])))
        out["top_n"] = max(1, min(500, int(i["top_n"])))
    except (TypeError, ValueError, KeyError):
        raise BadRequest("Spec: intraday numbers are off.")
    out["direction"] = i["direction"] if i["direction"] in ("candle", "both", "long", "short") else "candle"
    out["entry"] = i["entry"] if i["entry"] in ("stop", "close") else "stop"
    st = i.get("stop") or {}
    if st.get("type") not in ("atr", "range", "pct"):
        raise BadRequest("Spec: intraday.stop.type is atr / range / pct.")
    out["stop"] = {"type": st["type"], "mult": float(st.get("mult", 0.1)), "n": int(st.get("n", 14)), "pct": float(st.get("pct", 1))}
    for k in ("exit_time", "last_entry"):
        try:
            m = _mins(i[k])
        except Exception:
            raise BadRequest(f"Spec: intraday.{k} is HH:MM.")
        if not 0 < m <= 390:
            raise BadRequest(f"Spec: intraday.{k} must be in the session (09:35-16:00).")
        out[k] = i[k]
    if _mins(out["last_entry"]) <= out["range_min"]:
        raise BadRequest("Spec: last_entry must come after the opening range.")
    out["filter"] = i.get("filter")
    return out


# ---------------------------------------------------------------- data

def _have(sym):
    return store.get_json(f"i5/_have/{sym}") or {"y": {}, "done": []}


def fetch(sub, syms, frm, prog, deadline):
    """Stores what is missing. False when out of time (go on in a new run)."""
    import alpaca
    from util import ny_to_utc, utc_to_ny
    if not alpaca.status(sub).get("connected"):
        raise BadRequest("Intraday tests need Alpaca (Data → Alpaca): 5-minute bars since 2016.")
    c, feed = alpaca.creds(sub), alpaca.status(sub)["feed"]
    today = now_ny().date()
    haves = {s: _have(s) for s in syms}
    for y in range(int(frm[:4]), today.year + 1):
        ys = str(y)
        need = [s for s in syms if ys not in haves[s]["done"] and haves[s]["y"].get(ys, "") < (today - timedelta(days=1)).isoformat()]
        for k in range(0, len(need), BATCH):
            if time.time() > deadline:
                return False
            part = need[k:k + BATCH]
            last = min((haves[s]["y"].get(ys) or f"{ys}-01-01") for s in part)
            prog(f"Intraday bars {ys}: {k + len(part)} / {len(need)} symbols…")
            start = ny_to_utc(datetime.combine(date.fromisoformat(last), datetime.min.time()))
            end = min(ny_to_utc(datetime(y + 1, 1, 1)), datetime.utcnow() - timedelta(minutes=16 if feed == "sip" else 0))
            got, token = {s: {} for s in part}, None
            for _ in range(5000):
                r = alpaca._get(c, "stocks/bars", {"symbols": ",".join(part), "timeframe": "5Min", "start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                                   "end": end.strftime("%Y-%m-%dT%H:%M:%SZ"), "limit": 10000, "adjustment": "split",
                                                   "feed": feed, "sort": "asc", "page_token": token})
                for s, bs in (r.get("bars") or {}).items():
                    for b in bs:
                        t = utc_to_ny(datetime.strptime(b["t"][:19], "%Y-%m-%dT%H:%M:%S"))
                        mm = (t.hour - 9) * 60 + t.minute - 30
                        if 0 <= mm < 390:
                            got.setdefault(s, {}).setdefault(t.strftime("%Y-%m-%d"), []).append([mm, b["o"], b["h"], b["l"], b["c"], b.get("v", 0)])
                token = r.get("next_page_token")
                if not token:
                    break
            for s in part:
                key = f"i5/{s}/{ys}"
                cur = (store.get_json(key) or {}) if haves[s]["y"].get(ys) else {}
                cur = {d: v for d, v in cur.items() if d < last}
                cur.update(got.get(s) or {})
                store.put_json(key, cur)
                h = haves[s]
                if y < today.year:
                    h["y"][ys] = max(cur) if cur else f"{ys}-12-31"
                    if ys not in h["done"]:
                        h["done"].append(ys)
                else:
                    h["y"][ys] = max(cur) if cur else (today - timedelta(days=1)).isoformat()
                store.put_json(f"i5/_have/{s}", h)
    return True


def days(sym, frm):
    out = {}
    for y in range(int(frm[:4]), now_ny().year + 1):
        out.update(store.get_json(f"i5/{sym}/{y}") or {})
    return {d: sorted(v) for d, v in out.items() if d >= frm and v}


# ---------------------------------------------------------------- one symbol: every day's candidate

def candidates(sym, dd, I, cost, ok, data_filter=None):
    """[{day, rvol, triggered trade or None}] for the days the stock passes the floors (ranking is done across symbols)."""
    ds = sorted(dd)
    R, ex, le = I["range_min"], _mins(I["exit_time"]), _mins(I["last_entry"])
    daily, frv = [], []
    for d in ds:
        bs = dd[d]
        daily.append([d, bs[0][1], max(b[2] for b in bs), min(b[3] for b in bs), bs[-1][4], sum(b[5] for b in bs)])
        frv.append(sum(b[5] for b in bs if b[0] < R))
    n_atr = I["stop"]["n"] if I["stop"]["type"] == "atr" else 14
    tr = [daily[0][2] - daily[0][3]] + [max(daily[i][2] - daily[i][3], abs(daily[i][2] - daily[i - 1][4]), abs(daily[i][3] - daily[i - 1][4]))
                                        for i in range(1, len(daily))]
    flt = data_filter(daily) if data_filter else None
    out, N = [], I["rvol_n"]
    for i in range(max(N, n_atr, 14), len(ds)):
        d = ds[i]
        if not ok(d):
            continue
        atr = sum(tr[i - n_atr:i]) / n_atr                     # through yesterday
        avgv = sum(x[5] for x in daily[i - 14:i]) / 14
        base = sum(frv[i - N:i]) / N
        bs = dd[d]
        if not base or bs[0][0] != 0 or bs[0][1] < I["min_price"] or atr < I["min_atr"] or avgv < I["min_avg_vol"]:
            continue
        rv = frv[i] / base
        if rv < I["rvol_min"] or (flt is not None and not flt[i - 1]):
            continue
        rng = [b for b in bs if b[0] < R]
        after = [b for b in bs if b[0] >= R]
        if not rng or not after:
            continue
        hi, lo, o, c = max(b[2] for b in rng), min(b[3] for b in rng), rng[0][1], rng[-1][4]
        side = I["direction"]
        if side == "candle":
            side = "long" if c > o else "short" if c < o else None
        out.append({"day": d, "sym": sym, "rvol": rv, "t": _trade(after, side, hi, lo, c, atr, I, R, ex, le, cost) if side else None})
    return out


def _trade(after, side, hi, lo, c, atr, I, R, ex, le, cost):
    """The day's trade from the bars after the range (None: no entry)."""
    k0 = None
    if I["entry"] == "close":
        if side == "both":
            return None
        px, k0, e_min = c, 0, R
    else:
        for k, b in enumerate(after):
            if b[0] >= le:
                return None
            up, dn = b[2] >= hi, b[3] <= lo
            if side == "both":
                if up and dn:
                    return None                                 # both in one bar: unknown order
                if up or dn:
                    side = "long" if up else "short"
            if (side == "long" and up) or (side == "short" and dn):
                px = max(b[1], hi) if side == "long" else min(b[1], lo)
                k0, e_min = k, b[0]
                break
        if k0 is None:
            return None
    st = I["stop"]
    dist = atr * st["mult"] if st["type"] == "atr" else (hi - lo) if st["type"] == "range" else px * st["pct"] / 100
    if dist <= 0:
        return None
    sg = 1 if side == "long" else -1
    stop, tgt = px - sg * dist, (px + sg * dist * I["target_r"]) if I["target_r"] else None
    xp, why, x_min = None, "time", None
    for k in range(k0, len(after)):
        b = after[k]
        if b[0] >= ex:
            break
        if (sg > 0 and b[3] <= stop) or (sg < 0 and b[2] >= stop):
            xp = stop if k == k0 else (min(b[1], stop) if sg > 0 else max(b[1], stop))
            why, x_min = "stop", b[0]
            break
        if tgt and k > k0 and ((sg > 0 and b[2] >= tgt) or (sg < 0 and b[3] <= tgt)):
            xp = max(b[1], tgt) if sg > 0 else min(b[1], tgt)
            why, x_min = "target", b[0]
            break
        xp, x_min = b[4], b[0] + 5
    if xp is None:
        return None
    pnl = sg * (xp - px)
    w = min(I["risk_pct"] / 100 / (dist / px), I["max_lev"] / I["top_n"])
    return {"side": side, "px": round(px, 4), "xp": round(xp, 4), "R": round(pnl / dist, 3), "ret": pnl / px - 2 * cost, "w": w,
            "in": e_min, "out": x_min, "why": why, "stopPct": round(dist / px, 5)}


def _hm(m):
    return f"{9 + (m + 30) // 60:02d}:{(m + 30) % 60:02d}"


# ---------------------------------------------------------------- the backtest

def backtest(sub, spec, data, mem, split, prog, deadline, syms, oks):
    """Like papers.backtest for mode "intraday". None when out of time fetching bars."""
    import papers
    import sdc
    I = clean(spec.get("intraday"))
    frm = max(spec.get("from") or FROM, FROM)
    if not fetch(sub, syms, frm, prog, deadline - 120):
        return None
    cost = float(spec.get("cost_bps", 2) or 0) / 1e4
    flt = None
    if I["filter"]:
        def flt(daily, f=I["filter"]):
            s = papers.Ser("_", daily)
            return papers.cond(f, s, data)
    prog(f"Intraday backtest: {len(syms)} symbols…")
    cands, missing = {}, []
    for s in syms:
        dd = days(s, frm)
        if len(dd) < 30:
            missing.append(s)
            continue
        for x in candidates(s, dd, I, cost, oks[s], flt):
            cands.setdefault(x["day"], []).append(x)
    if not cands:
        raise BadRequest("No intraday candidates (no data, or the floors / relative volume filter nothing in).")
    trades, rsd = [], {}
    for d, xs in cands.items():
        xs.sort(key=lambda x: -x["rvol"])
        for x in xs[:I["top_n"]]:
            t = x["t"]
            if not t:
                continue
            rsd[d] = rsd.get(d, 0.0) + t["w"] * t["ret"]
            trades.append({"sym": x["sym"], "side": t["side"], "entry": d, "exit": d, "px": t["px"], "xp": t["xp"], "ret": t["ret"], "R": t["R"],
                           "days": 0, "why": "stop" if t["why"] == "stop" else "target" if t["why"] == "target" else "time",
                           "rvol": round(x["rvol"], 2), "in": _hm(t["in"]), "out": _hm(t["out"]), "w": round(t["w"], 4)})
    bser = data.get(spec.get("benchmark") or "SPY") or data.get("SPY")
    cal = [d for d in bser.d if d >= min(cands)]
    rs = [(d, rsd.get(d, 0.0)) for d in cal]
    inm = {d for d in rsd}
    brs = [x for x in papers._bench_rs(bser.b, min(cands)) if x[0] >= cal[0]]
    pre, post = [x for x in rs if x[0] < split], [x for x in rs if x[0] >= split]
    bpre, bpost = [x for x in brs if x[0] < split], [x for x in brs if x[0] >= split]
    rg = papers.regimes(data, "SPY")
    reg, wd, mo = papers.breakdowns(trades, rs, rg)
    eq, beq, curve, bd = 1.0, 1.0, [], dict(brs)
    for k, (d, x) in enumerate(rs):
        eq *= 1 + x
        beq *= 1 + bd.get(d, 0.0)
        if k % 5 == 0 or k == len(rs) - 1:
            curve.append([d, round(eq, 4), round(beq, 4)])

    def rstat(ts):
        if not ts:
            return {"n": 0}
        rr = [t["R"] for t in ts]
        return {"n": len(ts), "avgR": round(sum(rr) / len(rr), 3), "win": round(sum(1 for x in rr if x > 0) / len(rr), 3),
                "stop": round(sum(1 for t in ts if t["why"] == "stop") / len(ts), 3), "sumR": round(sum(rr), 1)}
    buckets = [("1-2x", 1, 2), ("2-5x", 2, 5), ("5-10x", 5, 10), ("10-30x", 10, 30), ("30x+", 30, 1e9)]
    by_rvol = [{"key": k, **rstat([t for t in trades if a <= t["rvol"] < b])} for k, a, b in buckets]
    times = [("09:35-10:00", "09:35", "10:00"), ("10:00-10:30", "10:00", "10:30"), ("10:30-12:00", "10:30", "12:00"), ("12:00-16:00", "12:00", "16:01")]
    by_time = [{"key": k, **rstat([t for t in trades if a <= t["in"] < b])} for k, a, b in times]
    by_side = [{"key": k, **rstat([t for t in trades if t["side"] == k])} for k in ("long", "short")]
    by_year_r = [{"key": y, **rstat([t for t in trades if t["entry"][:4] == y])} for y in sorted({t["entry"][:4] for t in trades})]
    trades.sort(key=lambda t: (t["entry"], t["in"]))
    last = max(cands)
    now = [{"sym": x["sym"], "date": last, "rvol": round(x["rvol"], 2), "side": (x["t"] or {}).get("side"), "R": (x["t"] or {}).get("R")}
           for x in sorted(cands[last], key=lambda x: -x["rvol"])[:I["top_n"]]]
    return {"spec": spec, "intraday": I, "universeN": len(syms) - len(missing), "missing": missing[:50], "split": split, "slots": I["top_n"],
            "port": {"all": papers.metrics(rs, inm), "pre": papers.metrics(pre, inm), "post": papers.metrics(post, inm)},
            "bench": {"sym": bser.sym, "all": papers.metrics(brs), "pre": papers.metrics(bpre), "post": papers.metrics(bpost)},
            "trades": sdc.split_stats(trades, split), "taken": len(trades), "signals": sum(len(v) for v in cands.values()),
            "years": papers.years(rs, brs, trades), "regimes": reg, "volCuts": rg.get("volCuts"), "weekday": wd, "month": mo, "curve": curve,
            "R": {"all": rstat(trades), "pre": rstat([t for t in trades if t["entry"] < split]), "post": rstat([t for t in trades if t["entry"] >= split]),
                  "rvol": by_rvol, "time": by_time, "side": by_side, "year": by_year_r},
            "open": [], "now": now, "nowLabel": f"Stocks in play on {last}", "holding": None,
            "list": trades[-4000:], "at": iso(now_ny()), "dataFrom": min(cands),
            "outliers": {"cleaned": False, "glitches": [], "days": [{"date": d, "ret": round(x, 4), "by": sorted([{"sym": t["sym"], "from": t["px"], "to": t["xp"],
                         "move": round(t["ret"], 4), "contrib": round(t["w"] * t["ret"], 4), "w": t["w"], "entry": d} for t in trades if t["entry"] == d],
                         key=lambda y: -abs(y["contrib"]))[:5]} for d, x in sorted(rs, key=lambda x: -abs(x[1]))[:6]],
                         "trades": sorted(trades, key=lambda t: -abs(t["ret"]))[:15]}}
