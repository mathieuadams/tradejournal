"""Options flow and gamma walls for the workspace chart (Unusual Whales, the user's token).

GET /uwchart?sym=QQQ&days=5&wallDays=120 -> {"sym", "days": [{"day", "call_wall", "put_wall", "flip", "magnet"}],
                                 "alerts": [[t (epoch s), "C" | "P", premium, ask share, strike, expiry, underlying, sweep]]}
  - walls: GET /api/stock/{T}/gex-levels?date=… (source oi) per trading day;
  - alerts: GET /api/option-trades/flow-alerts?ticker_symbol=T&newer_than=…&older_than=…&min_premium=25000&limit=500,
    paged back by time inside each day (up to 8 pages).
A finished day is kept in S3 (it can't change); today is refetched after 5 minutes. A futures chart (NQ / MNQ, ES / MES)
asks for its ETF (QQQ / SPY): the chart converts the levels with the futures / ETF ratio of each day."""
from datetime import datetime, timedelta, timezone

import store
import time
import uwhales
from util import BadRequest, iso, now_ny

ETF_FOR = {"NQ": "QQQ", "MNQ": "QQQ", "ES": "SPY", "MES": "SPY", "YM": "DIA", "MYM": "DIA", "RTY": "IWM", "M2K": "IWM"}
MIN_PREM = 25000
PAGES = 8


def _f(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def trading_days(n, today=None):
    d = today or now_ny().date()
    out = []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return sorted(out)


def _cached(key, day, fn):
    today = now_ny().date().isoformat()
    hit = store.get_json(key)
    if hit is not None and (day < today or hit.get("at", "") > iso(now_ny() - timedelta(minutes=5))):
        return hit
    v = fn()
    v["at"] = iso(now_ny())
    store.put_json(key, v)
    return v


LEVELS = ("call_wall", "put_wall", "flip", "magnet")


def walls_day(tok, sym, day):
    """The day's levels. Today they move as the price and the open interest do: every change seen (at most one look
    every 5 minutes, while a chart asks) is kept in "steps" [[epoch, call_wall, put_wall, flip, magnet], ...], and the
    day keeps them once it is over."""
    key = f"uwchart/gex/{sym}/{day}"

    def get():
        try:
            lv = uwhales._get(tok, f"stock/{sym}/gex-levels", {"source": "oi", "date": day})
        except Exception as e:                        # no levels that day (holiday, before the plan's history)
            return {"day": day, "err": str(e)[:120]}
        lv = lv.get("data", lv) if isinstance(lv, dict) else {}
        v = {"day": day, "call_wall": _f(lv.get("call_wall")), "put_wall": _f(lv.get("put_wall")),
             "flip": _f(lv.get("gamma_flip")), "magnet": _f(lv.get("gamma_magnet"))}
        if day == now_ny().date().isoformat():
            steps = list((store.get_json(key) or {}).get("steps") or [])
            row = [int(time.time())] + [v[k] for k in LEVELS]
            if any(row[1:]) and (not steps or steps[-1][1:] != row[1:]):
                steps.append(row)
            v["steps"] = steps[-200:]
        return v
    return _cached(key, day, get)


def _ts(s):
    d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def alerts_day(tok, sym, day):
    def get():
        start = f"{day}T00:00:00Z"
        end = (datetime.fromisoformat(day) + timedelta(days=1)).strftime("%Y-%m-%dT06:00:00Z")   # the whole NY day
        rows, older, seen = [], end, set()
        for _ in range(PAGES):
            try:
                r = uwhales._get(tok, "option-trades/flow-alerts", {"ticker_symbol": sym, "newer_than": start, "older_than": older,
                                                                     "min_premium": MIN_PREM, "limit": 500})
            except Exception as e:
                return {"day": day, "rows": rows, "err": str(e)[:120]}
            data = (r.get("data") if isinstance(r, dict) else r) or []
            new = 0
            for x in data:
                t = x.get("created_at")
                key = (t, x.get("option_chain"), x.get("total_premium"))
                if not t or key in seen:
                    continue
                seen.add(key)
                new += 1
                prem = _f(x.get("total_premium")) or 0.0
                ask, bid = _f(x.get("total_ask_side_prem")) or 0.0, _f(x.get("total_bid_side_prem")) or 0.0
                typ = "C" if str(x.get("type", "")).lower().startswith("c") else "P"
                rows.append([int(_ts(t).timestamp()), typ, round(prem), round(ask / (ask + bid), 3) if ask + bid > 0 else None,
                             _f(x.get("strike")), str(x.get("expiry") or "")[:10], _f(x.get("underlying_price")), bool(x.get("has_sweep"))])
            if len(data) < 500 or not new:
                break
            older = min(x.get("created_at") for x in data if x.get("created_at"))
        rows.sort()
        return {"day": day, "rows": rows}
    return _cached(f"uwchart/flow/{sym}/{day}", day, get)


BUDGET = 20.0                                       # seconds per request (the API times out at 29): the rest comes on the next refresh


def _many(fn, tok, sym, ds, workers, t_end):
    """fn(tok, sym, day) for each day, in parallel, newest first; days not reached in time are left out (cached ones come back fast)."""
    import time
    from concurrent.futures import ThreadPoolExecutor, wait
    out = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(fn, tok, sym, d): d for d in sorted(ds, reverse=True)}
        done, rest = wait(futs, timeout=max(0.5, t_end - time.time()))
        for f in rest:
            f.cancel()
        for f in done:
            try:
                out[futs[f]] = f.result()
            except Exception as e:
                out[futs[f]] = {"day": futs[f], "err": str(e)[:120]}
    return [out[d] for d in sorted(out)], len(ds) - len(out)


def build(sub, sym, days=5, wall_days=None):
    import time
    sym = (sym or "").upper().strip()
    etf = ETF_FOR.get(sym, sym)
    etf = uwhales.check_sym(etf)
    days = max(1, min(60, int(days or 5)))
    wall_days = max(days, min(500, int(wall_days or days)))       # the walls can go back much further than the flow (one call a day)
    tok = uwhales.token(sub)
    t_end = time.time() + BUDGET
    walls, w_left = _many(walls_day, tok, etf, trading_days(wall_days), 16, t_end - 6)
    flows, f_left = _many(alerts_day, tok, etf, trading_days(days), 8, t_end)
    alerts = [r for f in flows for r in f.get("rows") or []]
    errs = sorted({f["err"] for f in walls + flows if f.get("err")})
    if w_left or f_left:
        errs = [f"still loading {w_left} days of walls, {f_left} of flow: refresh in a moment"] + errs
    if not any(w.get("call_wall") or w.get("put_wall") for w in walls) and not alerts and errs:
        raise BadRequest(f"Unusual Whales: {errs[0]}")
    return {"sym": sym, "etf": etf, "days": [{k: w.get(k) for k in ("day", "call_wall", "put_wall", "flip", "magnet", "steps")} for w in walls],
            "alerts": alerts, "minPrem": MIN_PREM, "notes": errs[:3]}
