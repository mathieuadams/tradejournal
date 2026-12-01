"""QQQI-style income: hold the Nasdaq-100 (QQQ) and sell index calls on part of it, monthly expiry ~45 days out.

What the fund's holdings show (Dec 2026): the Nasdaq-100 stocks at index weights, and short NDX calls of the monthly
expiry about 45 days out (Jan 15 2027 on Dec 1), two strikes a few % out of the money, on about half of the assets.
Here, without NDX: QQQ shares (dividend-adjusted closes, so the dividends stay in) and QQQ calls priced with
Black-Scholes:
  - volatility = the Nasdaq-100 volatility index (VXN, FMP ^VXN) × ivMult, less `skew` vol points per 1% out of the money
    (index calls trade below at-the-money volatility); without ^VXN: VIX × 1.2; without both: 20-day realized × 1.1;
  - a sale fills `spread` % under the model price, a buy-back the same over it;
  - settlement like NDX: cash, at expiry, max(0, S − K) × 100 per contract;
  - coverage = the share of the account written, split into the tranches (out-of-the-money %, weight);
  - expiry = the monthly one (third Friday) closest to `dte` days, at least `dteMin` away;
  - management: hold to expiry (default), or buy back and write the next at `rollDte` days left, at `take` % of the
    premium kept, or when the price is `testPct` % above the strike;
  - distributions: `dist` % a year of the account, paid at each month end (QQQI pays monthly), or reinvested (0).
The account and QQQ buy-and-hold start with `start` dollars; the "total" line adds back every distribution paid, so it
compares with buy-and-hold one to one."""
import math
from datetime import date, timedelta

import store
from util import BadRequest, iso, now_ny

DEFAULT = {"start": 100000.0, "from": "2012-01-01", "cover": 50.0, "otm1": 2.0, "otm2": 4.5, "w1": 50.0, "dte": 45, "dteMin": 30,
           "rollDte": 0, "take": 0.0, "testPct": 0.0, "dist": 0.0, "ivMult": 1.0, "skew": 0.4, "spread": 2.0, "whole": 0}
R = 0.04


def clean(cfg):
    c = {**DEFAULT, **{k: v for k, v in (cfg or {}).items() if k in DEFAULT and v is not None}}
    f = lambda k, lo, hi: max(lo, min(hi, float(c[k])))
    out = {"start": f("start", 1000, 1e9), "cover": f("cover", 0, 100), "otm1": f("otm1", -5, 30), "otm2": f("otm2", -5, 30), "w1": f("w1", 0, 100),
           "dte": int(f("dte", 7, 120)), "dteMin": int(f("dteMin", 1, 120)), "rollDte": int(f("rollDte", 0, 60)), "take": f("take", 0, 99),
           "testPct": f("testPct", 0, 30), "dist": f("dist", 0, 40), "ivMult": f("ivMult", 0.3, 3), "skew": f("skew", 0, 3),
           "spread": f("spread", 0, 20), "whole": 1 if c.get("whole") else 0}
    try:
        out["from"] = date.fromisoformat(str(c["from"])[:10]).isoformat()
    except ValueError:
        out["from"] = DEFAULT["from"]
    return out


# ---------------------------------------------------------------- data

def _vol_series(sub, closes):
    """{date: annual vol (fraction)} and its source."""
    k = "qqqi/vol"
    hit = store.get_json(k) or {}
    if hit.get("v") and hit.get("at", "") >= iso(now_ny() - timedelta(hours=20)):
        return hit["v"], hit["src"]
    v, src = {}, None
    try:
        import fmp
        key = fmp._key(sub)
        for sym, mult, name in (("^VXN", 1.0, "VXN (Nasdaq-100 volatility index)"), ("^VIX", 1.2, "VIX × 1.2 (no VXN history)")):
            raw = fmp._get(key, "historical-price-eod/full", {"symbol": sym, "from": "2000-01-01"}) or []
            raw = raw if isinstance(raw, list) else (raw.get("historical") or [])
            v = {str(r["date"])[:10]: float(r["close"]) * mult / 100 for r in raw if r.get("date") and r.get("close")}
            if len(v) > 500:
                src = name
                break
    except Exception as e:
        print("qqqi vol", e)
        v = {}
    if len(v) < 500:                                    # realized volatility of QQQ, 20 days, × 1.1
        ds = sorted(closes)
        v = {}
        for i in range(21, len(ds)):
            rs = [math.log(closes[ds[j]] / closes[ds[j - 1]]) for j in range(i - 19, i + 1)]
            m = sum(rs) / len(rs)
            v[ds[i]] = 1.1 * math.sqrt(sum((x - m) ** 2 for x in rs) / (len(rs) - 1) * 252)
        src = "20-day realized volatility of QQQ × 1.1 (no VXN / VIX from FMP)"
    store.put_json(k, {"v": v, "src": src, "at": iso(now_ny())})
    return v, src


def _n(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def call_px(S, K, T, v):
    if T <= 0 or v <= 0:
        return max(0.0, S - K)
    sq = v * math.sqrt(T)
    d1 = (math.log(S / K) + (R + v * v / 2) * T) / sq
    return S * _n(d1) - K * math.exp(-R * T) * _n(d1 - sq)


def monthly_expiry(d, dte, dte_min):
    """The third Friday (monthly) closest to `dte` days after d, at least `dte_min` days away."""
    best = None
    y, m = d.year, d.month
    for _ in range(8):
        first = date(y, m, 1)
        fri = first + timedelta(days=(4 - first.weekday()) % 7 + 14)
        n = (fri - d).days
        if n >= dte_min and (best is None or abs(n - dte) < abs((best - d).days - dte)):
            best = fri
        m += 1
        if m > 12:
            y, m = y + 1, 1
    return best


def split_contracts(total, weights, whole):
    """Contracts per tranche: by weight; whole = the total rounded to whole contracts, the remainder to the largest
    weights (a small account writes 1 contract on the main tranche rather than none)."""
    if not whole:
        return [total * w for w in weights]
    n = int(round(total))
    base = [math.floor(n * w) for w in weights]
    for i in sorted(range(len(weights)), key=lambda i: -(n * weights[i] - base[i]) - weights[i] * 1e-6)[:n - sum(base)]:
        base[i] += 1
    return base


# ---------------------------------------------------------------- the account

def run(sub, cfg):
    import holistudy
    c = clean(cfg)
    rows, psrc = holistudy._daily(sub, "QQQ")
    closes = {r[0]: r[4] for r in rows}
    vols, vsrc = _vol_series(sub, closes)
    days = [d for d in sorted(closes) if d >= c["from"]]
    if len(days) < 60:
        raise BadRequest("Not enough QQQ history after the start date.")
    vol_at = lambda d, last=[0.2]: (last.__setitem__(0, vols[d]) or vols[d]) if d in vols else last[0]
    tranches = [(c["otm1"] / 100, c["w1"] / 100), (c["otm2"] / 100, 1 - c["w1"] / 100)]
    S0 = closes[days[0]]
    shares, cash, dist_paid = c["start"] / S0, 0.0, 0.0
    bh_sh = c["start"] / S0
    legs, trades, curve, months = [], [], [], {}
    income = {}
    sp = c["spread"] / 100

    def price(leg, S, d, v):
        T = max(0.0, (date.fromisoformat(leg["exp"]) - date.fromisoformat(d)).days / 365)
        iv = max(0.03, v * c["ivMult"] - c["skew"] / 100 * max(0.0, (leg["K"] / S - 1) * 100))
        return call_px(S, leg["K"], T, iv)

    def write(d, S, v):
        nav = shares * S + cash - sum(price(l, S, d, v) * 100 * l["n"] for l in legs)
        exp = monthly_expiry(date.fromisoformat(d), c["dte"], c["dteMin"])
        ns = split_contracts(c["cover"] / 100 * nav / (100 * S), [w for _, w in tranches], c["whole"])
        for (otm, w), n in zip(tranches, ns):
            if n <= 0:
                continue
            K = round(S * (1 + otm))
            leg = {"open": d, "exp": exp.isoformat(), "K": K, "n": n, "S0": S, "otm": otm}
            px = price(leg, S, d, v) * (1 - sp)
            leg["prem"] = px
            legs.append(leg)
            yield leg, px * 100 * n

    def close(leg, d, S, v, why):
        settle = date.fromisoformat(d) >= date.fromisoformat(leg["exp"])
        px = max(0.0, S - leg["K"]) if settle else price(leg, S, d, v) * (1 + sp)
        trades.append({"open": leg["open"], "exp": leg["exp"], "K": leg["K"], "n": round(leg["n"], 4), "S0": round(leg["S0"], 2), "prem": round(leg["prem"], 3),
                       "close": d, "S1": round(S, 2), "paid": round(px, 3), "pl": round((leg["prem"] - px) * 100 * leg["n"], 2), "why": why})
        return px * 100 * leg["n"]

    prev_month = None
    for i, d in enumerate(days):
        S, v = closes[d], vol_at(d)
        ym = d[:7]
        # month end (the first session of a new month): distribution, or reinvest the cash
        if prev_month and ym != prev_month:
            nav = shares * S + cash - sum(price(l, S, d, v) * 100 * l["n"] for l in legs)
            if c["dist"] > 0:
                pay = nav * c["dist"] / 100 / 12
                cash -= pay
                dist_paid += pay
                months.setdefault(prev_month, {})["dist"] = round(pay, 2)
            if cash > 0:
                shares += cash / S
                cash = 0.0
        prev_month = ym
        # manage the open calls
        for leg in list(legs):
            dl = (date.fromisoformat(leg["exp"]) - date.fromisoformat(d)).days
            why = None
            if dl <= 0:
                why = "expiry"
            elif c["rollDte"] and dl <= c["rollDte"]:
                why = f"{c['rollDte']} days left"
            elif c["take"] and price(leg, S, d, v) <= leg["prem"] * (1 - c["take"] / 100):
                why = f"{c['take']:.0f}% of the premium kept"
            elif c["testPct"] and S >= leg["K"] * (1 + c["testPct"] / 100):
                why = "tested"
            if why:
                cost = close(leg, d, S, v, why)
                cash -= cost
                legs.remove(leg)
                income[d[:4]] = income.get(d[:4], 0.0) - cost
        if not legs and c["cover"] > 0 and i < len(days) - 1:
            for leg, got in list(write(d, S, v)):
                cash += got
                income[d[:4]] = income.get(d[:4], 0.0) + got
        if cash < 0:                                    # pay a settlement / buy-back by selling shares
            shares += cash / S
            cash = 0.0
        liab = sum(price(l, S, d, v) * 100 * l["n"] for l in legs)
        nav = shares * S + cash - liab
        curve.append([d, round(nav, 2), round(nav + dist_paid, 2), round(bh_sh * S, 2)])
    return c, curve, trades, legs, income, months, dist_paid, psrc, vsrc, closes, vols


def _stats(curve, k, start):
    vals = [x[k] for x in curve]
    yrs = max(1e-9, (date.fromisoformat(curve[-1][0]) - date.fromisoformat(curve[0][0])).days / 365.25)
    rets = [vals[i] / vals[i - 1] - 1 for i in range(1, len(vals)) if vals[i - 1] > 0]
    m = sum(rets) / len(rets) if rets else 0
    sd = math.sqrt(sum((x - m) ** 2 for x in rets) / max(1, len(rets) - 1)) * math.sqrt(252)
    peak, dd = vals[0], 0.0
    for x in vals:
        peak = max(peak, x)
        dd = min(dd, x / peak - 1)
    cagr = (vals[-1] / start) ** (1 / yrs) - 1 if vals[-1] > 0 else -1
    return {"end": round(vals[-1], 2), "total": round(vals[-1] / start - 1, 4), "cagr": round(cagr, 4), "vol": round(sd, 4),
            "maxDD": round(dd, 4), "sharpe": round((m * 252 - R) / sd, 2) if sd else None}


def _capture(curve):
    """Monthly up / down capture of the total line vs QQQ."""
    by = {}
    for d, nav, tot, bh in curve:
        by[d[:7]] = (tot, bh)
    ks = sorted(by)
    up, dn = [], []
    for a, b in zip(ks, ks[1:]):
        rs, rb = by[b][0] / by[a][0] - 1, by[b][1] / by[a][1] - 1
        (up if rb > 0 else dn).append((rs, rb))
    cap = lambda xs: round(sum(x[0] for x in xs) / sum(x[1] for x in xs), 3) if xs and sum(x[1] for x in xs) else None
    return {"up": cap(up), "down": cap(dn), "nUp": len(up), "nDown": len(dn)}


def today(c, closes, vols):
    """What the account would hold today with `start` dollars: shares, and the calls to write now."""
    d = max(closes)
    S, v = closes[d], vols.get(d) or vols[max(vols)]
    exp = monthly_expiry(date.fromisoformat(d), c["dte"], c["dteMin"])
    T = (exp - date.fromisoformat(d)).days / 365
    out = []
    tr = ((c["otm1"] / 100, c["w1"] / 100), (c["otm2"] / 100, 1 - c["w1"] / 100))
    wh = split_contracts(c["cover"] / 100 * c["start"] / (100 * S), [w for _, w in tr], 1)
    for (otm, w), nw in zip(tr, wh):
        if w <= 0:
            continue
        K = round(S * (1 + otm))
        iv = max(0.03, v * c["ivMult"] - c["skew"] / 100 * max(0.0, otm * 100))
        px = call_px(S, K, T, iv) * (1 - c["spread"] / 100)
        n = c["cover"] / 100 * c["start"] * w / (100 * S)
        out.append({"K": K, "otm": round(otm, 4), "n": round(n, 3), "whole": nw, "px": round(px, 2), "iv": round(iv, 4),
                    "premium": round(px * 100 * n, 2)})
    mo = sum(x["premium"] for x in out)
    return {"date": d, "S": round(S, 2), "vol": round(v, 4), "exp": exp.isoformat(), "dte": (exp - date.fromisoformat(d)).days,
            "shares": round(c["start"] / S, 3), "legs": out, "premium": round(mo, 2),
            "yieldPerYear": round(mo / c["start"] * 365 / max(1, (exp - date.fromisoformat(d)).days), 4)}


def study(sub, cfg):
    c, curve, trades, legs, income, months, dist_paid, psrc, vsrc, closes, vols = run(sub, cfg)
    years = {}
    for d, nav, tot, bh in curve:
        y = years.setdefault(d[:4], {"first": (nav, tot, bh)})
        y["last"] = (nav, tot, bh)
    prev = None
    yr = []
    for y in sorted(years):
        f, l = years[y]["first"], years[y]["last"]
        base = prev or (c["start"], c["start"], c["start"])
        yr.append({"year": y, "total": round(l[1] / base[1] - 1, 4), "qqq": round(l[2] / base[2] - 1, 4),
                   "income": round(income.get(y, 0.0), 2), "incomePct": round(income.get(y, 0.0) / base[0], 4) if base[0] else None})
        prev = l
    t = trades
    step = max(1, len(curve) // 900)
    res = {"cfg": c, "from": curve[0][0], "to": curve[-1][0], "priceSrc": psrc, "volSrc": vsrc,
           "stats": {"account": _stats(curve, 1, c["start"]), "total": _stats(curve, 2, c["start"]), "qqq": _stats(curve, 3, c["start"])},
           "capture": _capture(curve), "distPaid": round(dist_paid, 2),
           "calls": {"n": len(t), "expiredWorthless": sum(1 for x in t if x["why"] == "expiry" and x["paid"] == 0),
                     "pl": round(sum(x["pl"] for x in t), 2), "won": sum(1 for x in t if x["pl"] > 0),
                     "premium": round(sum(x["prem"] * 100 * x["n"] for x in t), 2), "paid": round(sum(x["paid"] * 100 * x["n"] for x in t), 2)},
           "years": yr, "curve": curve[::step] + ([curve[-1]] if (len(curve) - 1) % step else []), "trades": t[-400:][::-1],
           "open": [{**l, "prem": round(l["prem"], 3), "n": round(l["n"], 4)} for l in legs], "today": today(c, closes, vols)}
    store.put_json(f"qqqi/u/{sub}/last", {"res": res, "at": iso(now_ny())})
    return res


def view(sub):
    hit = store.get_json(f"qqqi/u/{sub}/last") or {}
    return {"cfg": (hit.get("res") or {}).get("cfg") or DEFAULT, "res": hit.get("res"), "default": DEFAULT}
