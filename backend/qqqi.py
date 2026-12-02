"""QQQ income: QQQI style (hold QQQ, sell index calls) or a rotation of the Nasdaq-100's strongest stocks with calls on
the holdings, against QQQ buy-and-hold with the same money in and out.

What QQQI's holdings show (Dec 2026): the Nasdaq-100 at index weights, short NDX calls of the monthly expiry ~45 days
out (Jan 15 2027 on Dec 1), two strikes a few % out of the money, on about half of the assets.

Modes:
  - "qqq": the account holds QQQ;
  - "rot": every day, week, month or quarter, the Nasdaq-100 members of that day (FMP constituents, walked back through the
    historical changes) ranked by their return over `lookback` sessions; the top `topN` held at equal weight, the
    names that leave the list sold (their calls bought back first), the money put in the new ones (and the kept ones
    brought back to equal weight when `rebal` is on).
Calls (Black-Scholes, sold `spread` % under the model, bought back `spread` % over it, settled in cash at expiry for
the intrinsic value — the shares stay):
  - money over the per-stock limit ("rot") goes into `park`: SPY, QQQI, QQQ, a bond fund (BND / AGG total market,
    TLT 20+ years, IEF 7-10 years, SHY 1-3 years, SGOV T-bills — T-bill yields before a fund existed), or cash;
  - stock calls ("rot"): on every whole 100 shares of a holding, `stockOtm` % out of the money, volatility = the
    stock's 6-month realized × `stockIv` at the sale, then moved with the market's (VXN) until bought back — a short
    realized window would swing with every jump and let the model sell high and buy back low, which a real option
    chain doesn't allow;
  - QQQ calls: on `cover` % of the account (less what the stock calls already cover), two tranches (otm1 / otm2,
    weight w1), volatility = VXN (FMP ^VXN; else VIX × 1.2; else QQQ's 20-day realized × 1.1) × ivMult less `skew`
    points per 1% out of the money. Sized on the account's value at each sale, so the contracts grow with it;
  - the monthly expiry (third Friday) closest to `dte` days, at least `dteMin` away; bought back and rewritten at
    `rollDte` days left, at `take` % of the premium kept, or when the price is `testPct` % above the strike.
Puts: `qqqOpt` = "put" sells QQQ puts instead, secured by cash: `cover` % of the account is kept in cash (earning
the T-bill rate) and the puts are sized on it, so they add no leverage; `stockOpt` = "put" sells puts on each 100
shares held instead of calls (that does add exposure: margin). Strikes by `stockDelta` / `qqqDelta` (e.g. 0.20: the
strike whose delta is 0.20 at the sale) when set, else by % out of the money.
Collateral (`acct`): sold puts need cash on the side. "cash" (a cash account / IRA): each put is secured by its full
strike in cash. "margin" (Reg T, the exchange minimum): a stock put needs its value plus max(20% of the stock − the
out-of-the-money amount, 10% of the strike); an index-ETF put 15% / 10% (broad index). Calls are covered by the
shares (QQQ calls by the holdings) and need nothing more. `putCash` % of the account is kept in cash for the stock puts, plus what the index puts take
(`cover` % in a cash account, about a fifth of it on margin), more when the open puts need more; a put is only sold when the free collateral covers it; when a fall raises the
requirement past the cash, holdings are sold to meet it (a margin call, counted).
Shorts ("rot", margin account only): the bottom `shortN` of the same ranking sold short at equal weight,
`shortPct` % of the account in all, rebalanced with the longs (names leaving the bottom bought back). Reg T: the
proceeds stay in cash and 50% more is set aside (150% of the short value); below 130% the longs are sold to meet the
call. Borrowing costs `borrowBps` a year on the short value; the dividends are paid (adjusted prices).
Market filter (`regime` = "ema", off by default — the strategy is unchanged without it): the index ETF's close
against its `emaFast` and `emaSlow` EMAs (yesterday's close, acted on today). Defensive when it is below the slow one,
the fast one, both or either (`defWhen`), for `confirm` sessions in a row; back to normal the same way. Defensive:
by `defMode`: "calls" = everything into the index ETF with covered calls on `defCover` % of it; "short" =
the index ETF sold short for `defShort` % of the account (margin account; Reg T collateral, borrowing cost), the rest
in cash at the T-bill rate; "cash" = all in cash at the T-bill rate (money parked in a bond fund stays there in all
three) (the QQQ option settings: delta or the
tranches); the rotation, the stock options, the puts and the shorts are closed and paused. Normal: the strategy as set,
the rotation rebuilt at once.
Taxes (`tax`): "none" (an IRA), "estimate" (shown, not paid) or "pay" (paid from the account at each year end, so
the results are after tax). Each sale of shares is long-term when the position (held since it was opened) is over a
year old, else short-term — an approximation: shares added to a position later count as old as the position; short
sales, options (QQQ / stock options: not index options) and interest are short-term; losses offset gains and the net
loss carries forward. Dividends are inside the adjusted prices and not taxed here. Buy-and-hold is never taxed (it
never sells), so "pay" shows the full tax drag of trading.
Money in: `start`, then `addMonthly` at each month start (plus `addStep` more a month for each full year since the start) and the one-off `adds` ("2020-03-16:25000, …"); it buys
the current holdings (QQQ in "qqq"). Money out: `dist` % a year, monthly (0 = all reinvested).
Returns are time-weighted (units, like a fund's NAV), so adding money doesn't count as performance; QQQ buy-and-hold
gets the same money on the same days. Prices are dividend-adjusted (dividends included)."""
import math
import time
from datetime import date, timedelta

import space
import store
from util import BadRequest, iso, now_ny

DEFAULT = {"mode": "qqq", "start": 100000.0, "from": "2012-01-01", "addMonthly": 0.0, "addStep": 0.0, "adds": "", "dist": 0.0,
           "topN": 25, "lookback": 63, "every": "quarter", "rebal": 1, "whole": 0, "costBps": 2.0,
           "stockCalls": 1, "stockOtm": 5.0, "stockIv": 1.1,
           "cover": 50.0, "otm1": 2.0, "otm2": 4.5, "w1": 50.0, "dte": 45, "dteMin": 30, "rollDte": 0, "take": 0.0, "testPct": 0.0,
           "ivMult": 1.0, "skew": 0.4, "spread": 2.0, "split": 0.6,
           "maxContracts": 200, "maxPerStock": 5000000.0, "park": "SPY",
           "stockOpt": "call", "stockDelta": 0.0, "qqqOpt": "call", "qqqDelta": 0.0, "index": "ndx",
           "acct": "cash", "putCash": 30.0, "shortN": 0, "shortPct": 20.0, "borrowBps": 50.0,
           "regime": "off", "emaFast": 20, "emaSlow": 200, "defWhen": "both", "defCover": 100.0, "confirm": 1,
           "defMode": "calls", "defShort": 50.0, "tax": "none", "taxSt": 37.0, "taxLt": 20.0}
INDEX = {"ndx": {"etf": "QQQ", "name": "Nasdaq-100", "now": "nasdaq-constituent", "hist": "historical-nasdaq-constituent",
                 "vol": (("^VXN", 1.0, "VXN (Nasdaq-100 volatility index)"), ("^VIX", 1.2, "VIX × 1.2 (no VXN history)"))},
         "spx": {"etf": "SPY", "name": "S&P 500", "now": "sp500-constituent", "hist": "historical-sp500-constituent",
                 "vol": (("^VIX", 1.0, "VIX (S&P 500 volatility index)"),)}}
# T-bill yield by year (approximate averages): cash earns it — the collateral of the puts, money waiting to be invested
TBILL = {2005: 3.1, 2006: 4.7, 2007: 4.4, 2008: 1.4, 2009: 0.15, 2010: 0.14, 2011: 0.05, 2012: 0.09, 2013: 0.06, 2014: 0.03, 2015: 0.05,
         2016: 0.32, 2017: 0.93, 2018: 1.94, 2019: 2.06, 2020: 0.37, 2021: 0.05, 2022: 2.02, 2023: 5.07, 2024: 5.0, 2025: 4.2, 2026: 3.7}
R = 0.04
PARKS = ("SPY", "QQQI", "QQQ", "BND", "AGG", "TLT", "IEF", "SHY", "SGOV", "cash")
BONDS = ("BND", "AGG", "TLT", "IEF", "SHY", "SGOV")
FIXED = ("mode", "start", "from", "addMonthly", "adds", "dist", "whole", "costBps", "spread", "split", "ivMult", "skew", "stockIv",
         "maxContracts", "maxPerStock", "park", "index", "acct", "tax", "taxSt", "taxLt")


def clean(cfg):
    c = {**DEFAULT, **{k: v for k, v in (cfg or {}).items() if k in DEFAULT and v is not None}}
    f = lambda k, lo, hi: max(lo, min(hi, float(c[k])))
    out = {"mode": "rot" if c["mode"] == "rot" else "qqq", "start": f("start", 1000, 1e9), "addMonthly": f("addMonthly", 0, 1e8), "addStep": f("addStep", -1e7, 1e7),
           "dist": f("dist", 0, 40), "topN": int(f("topN", 1, 100)), "lookback": int(f("lookback", 5, 504)),
           "every": c["every"] if c["every"] in ("day", "week", "month") else "quarter", "rebal": 1 if c["rebal"] else 0, "whole": 1 if c["whole"] else 0,
           "costBps": f("costBps", 0, 100), "stockCalls": 1 if c["stockCalls"] else 0, "stockOtm": f("stockOtm", -5, 50), "stockIv": f("stockIv", 0.3, 3),
           "cover": f("cover", 0, 100), "otm1": f("otm1", -5, 30), "otm2": f("otm2", -5, 30), "w1": f("w1", 0, 100),
           "dte": int(f("dte", 7, 120)), "dteMin": int(f("dteMin", 1, 120)), "rollDte": int(f("rollDte", 0, 60)), "take": f("take", 0, 99),
           "testPct": f("testPct", 0, 30), "ivMult": f("ivMult", 0.3, 3), "skew": f("skew", 0, 3), "spread": f("spread", 0, 20),
           "split": f("split", 0.3, 0.9), "maxContracts": int(f("maxContracts", 0, 1e6)), "maxPerStock": f("maxPerStock", 0, 1e11),
           "park": c["park"] if c["park"] in PARKS else "SPY",
           "stockOpt": "put" if c.get("stockOpt") == "put" else "call", "stockDelta": f("stockDelta", 0, 0.6),
           "qqqOpt": "put" if c.get("qqqOpt") == "put" else "call", "qqqDelta": f("qqqDelta", 0, 0.6),
           "index": "spx" if c.get("index") == "spx" else "ndx",
           "acct": "margin" if c.get("acct") == "margin" else "cash", "putCash": f("putCash", 0, 100),
           "shortN": int(f("shortN", 0, 100)), "shortPct": f("shortPct", 0, 100), "borrowBps": f("borrowBps", 0, 5000),
           "regime": "ema" if c.get("regime") == "ema" else "off", "emaFast": int(f("emaFast", 2, 400)), "emaSlow": int(f("emaSlow", 5, 400)),
           "defWhen": c.get("defWhen") if c.get("defWhen") in ("slow", "fast", "both", "either") else "both",
           "defCover": f("defCover", 0, 100), "confirm": int(f("confirm", 1, 20)),
           "defMode": c.get("defMode") if c.get("defMode") in ("calls", "short", "cash") else "calls", "defShort": f("defShort", 0, 100),
           "tax": c.get("tax") if c.get("tax") in ("none", "estimate", "pay") else "none", "taxSt": f("taxSt", 0, 70), "taxLt": f("taxLt", 0, 70)}
    try:
        out["from"] = date.fromisoformat(str(c["from"])[:10]).isoformat()
    except ValueError:
        out["from"] = DEFAULT["from"]
    adds = []
    for part in str(c.get("adds") or "").replace(";", ",").split(","):
        if ":" in part:
            d, a = part.split(":", 1)
            try:
                adds.append((date.fromisoformat(d.strip()).isoformat(), float(a.strip().replace("$", "").replace("_", ""))))
            except ValueError:
                continue
    out["adds"] = ", ".join(f"{d}:{a:g}" for d, a in sorted(adds))
    return out


def _adds(c):
    return [(p.split(":")[0], float(p.split(":")[1])) for p in c["adds"].split(", ") if ":" in p]


# ---------------------------------------------------------------- data

def _px(sub, sym, since="2005-01-01"):
    """{date: dividend-adjusted close} from FMP, kept a day."""
    k = f"qqqi/px/{sym}"
    hit = store.get_json(k)
    if hit is not None and hit.get("at", "") >= iso(now_ny() - timedelta(hours=20)):
        return hit["c"]
    import fmp
    try:
        raw = fmp._get(fmp._key(sub), "historical-price-eod/dividend-adjusted", {"symbol": sym, "from": since}) or []
    except BadRequest as e:
        if "key" in str(e).lower():
            raise
        raw = []
    raw = raw if isinstance(raw, list) else (raw.get("historical") or [])
    c = {str(r["date"])[:10]: float(r.get("adjClose") or r.get("close")) for r in raw if r.get("date") and (r.get("adjClose") or r.get("close"))}
    store.put_json(k, {"c": c, "at": iso(now_ny())})
    return c


def universe(sub, idx="ndx"):
    """The index's members through time: {"cur": [...], "chg": [[date, added, removed], ...]} (FMP), kept a week."""
    I = INDEX[idx]
    k = "qqqi/uni" if idx == "ndx" else f"qqqi/uni/{idx}"
    hit = store.get_json(k)
    if hit and hit.get("at", "") >= iso(now_ny() - timedelta(days=7)):
        return hit
    import fmp
    key = fmp._key(sub)
    cur = sorted({str(r.get("symbol") or "").upper() for r in fmp._get(key, I["now"], {}) or [] if r.get("symbol")})
    chg, note = [], ""
    try:
        for r in fmp._get(key, I["hist"], {}) or []:
            d = str(r.get("date") or r.get("dateAdded") or "")[:10]
            if d:
                chg.append([d, str(r.get("symbol") or "").upper(), str(r.get("removedTicker") or "").upper()])
    except Exception as e:
        note = f"No historical changes from FMP ({str(e)[:80]}): today's members are used for the whole period (survivorship bias)."
    chg.sort()
    out = {"cur": cur, "chg": chg, "note": note, "at": iso(now_ny())}
    store.put_json(k, out)
    return out


def members_on(uni, d):
    """The members on day d: today's list, with the later changes undone."""
    s = set(uni["cur"])
    for cd, added, removed in sorted(uni["chg"], reverse=True):
        if cd <= d:
            break
        if added:
            s.discard(added)
        if removed:
            s.add(removed)
    return s


def _joined(p, q):
    """`p` with `q` (scaled to meet it) before its first day: QQQI only trades since 2024."""
    if not p:
        return dict(q)
    first = min(p)
    if first in q and q[first] > 0:
        k = p[first] / q[first]
        return {**{d: v * k for d, v in q.items() if d < first}, **p}
    return p


def _tbill_joined(p, q):
    """`p` with a T-bill account (the yield of each year) before its first day, on QQQ's calendar."""
    ds = sorted(q)
    if not p:
        p = {}
    first = min(p) if p else ds[-1]
    before = [d for d in ds if d < first]
    if not before:
        return p
    v = p.get(first, 100.0)
    out = {}
    for d in reversed(before):                          # walk back from the fund's first price
        v /= 1 + TBILL.get(int(d[:4]), 2.0) / 100 / 252
        out[d] = v
    return {**out, **p}


def mix_prices(sub, q):
    """The baseline: SPY and QQQI (QQQ before QQQI's first day), dividend-adjusted (distributions reinvested)."""
    spy = _px(sub, "SPY")
    qqqi = _joined(_px(sub, "QQQI"), q)
    return {"SPY": spy or dict(q), "QQQI": qqqi, "since": min(_px(sub, "QQQI") or {"": ""}) or None}


def _vol_series(sub, closes, idx="ndx"):
    """{date: annual vol (fraction)} of the index, and its source."""
    k = "qqqi/vol" if idx == "ndx" else f"qqqi/vol/{idx}"
    hit = store.get_json(k) or {}
    if hit.get("v") and hit.get("at", "") >= iso(now_ny() - timedelta(hours=20)):
        return hit["v"], hit["src"]
    v, src = {}, None
    try:
        import fmp
        key = fmp._key(sub)
        for sym, mult, name in INDEX[idx]["vol"]:
            raw = fmp._get(key, "historical-price-eod/full", {"symbol": sym, "from": "2000-01-01"}) or []
            raw = raw if isinstance(raw, list) else (raw.get("historical") or [])
            v = {str(r["date"])[:10]: float(r["close"]) * mult / 100 for r in raw if r.get("date") and r.get("close")}
            if len(v) > 500:
                src = name
                break
    except Exception as e:
        print("qqqi vol", e)
        v = {}
    if len(v) < 500:
        v = {d: x * 1.1 for d, x in _realized(closes).items()}
        src = f"20-day realized volatility of {INDEX[idx]['etf']} × 1.1 (no volatility index from FMP)"
    store.put_json(k, {"v": v, "src": src, "at": iso(now_ny())})
    return v, src


def _realized(closes, n=20):
    ds = sorted(closes)
    out = {}
    rs = [0.0] + [math.log(closes[ds[i]] / closes[ds[i - 1]]) if closes[ds[i - 1]] > 0 else 0.0 for i in range(1, len(ds))]
    for i in range(n + 1, len(ds)):
        w = rs[i - n + 1:i + 1]
        m = sum(w) / n
        out[ds[i]] = math.sqrt(sum((x - m) ** 2 for x in w) / (n - 1) * 252)
    return out


def load(sub, c, prog=lambda m: None):
    """Everything a run needs: QQQ, its volatility, and (rotation) the members' prices and volatilities."""
    etf = INDEX[c["index"]]["etf"]                      # the index's ETF: kept under "QQQ" inside the run
    q = _px(sub, etf)
    if len(q) < 300:
        raise BadRequest(f"No {etf} history: connect FMP on the Data page.")
    vols, vsrc = _vol_series(sub, q, c["index"])
    data = {"QQQ": q, "_vol": vols, "_vsrc": vsrc}
    data["_mix"] = mix_prices(sub, q)
    if c["mode"] == "rot" and c["park"] not in (etf, "cash"):
        p = _px(sub, c["park"])
        if c["park"] in BONDS:                          # a bond fund younger than the run (SGOV: 2020): T-bills before it
            p = _tbill_joined(p, q)
        elif c["park"] == "QQQI" or len(p) < 300:       # QQQI trades since 2024: QQQ before, joined at its first day
            p = _joined(p, q)
        data["_park"] = p
    if c["mode"] == "rot":
        uni = universe(sub, c["index"])
        syms = set(uni["cur"]) | {x[2] for x in uni["chg"] if x[2]} | {x[1] for x in uni["chg"] if x[1]}
        syms = sorted(s for s in syms if s)
        for i, s in enumerate(syms):
            if i % 10 == 0:
                prog(f"Prices of the Nasdaq-100 members: {i + 1}–{min(i + 10, len(syms))} of {len(syms)}")
            px = _px(sub, s)
            if len(px) > 60:
                data[s] = px
        data["_uni"] = uni
    return data


# ---------------------------------------------------------------- pricing

def _n(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def call_px(S, K, T, v):
    if T <= 0 or v <= 0:
        return max(0.0, S - K)
    sq = v * math.sqrt(T)
    d1 = (math.log(S / K) + (R + v * v / 2) * T) / sq
    return S * _n(d1) - K * math.exp(-R * T) * _n(d1 - sq)


def put_px(S, K, T, v):
    return call_px(S, K, T, v) - S + K * math.exp(-R * T) if T > 0 else max(0.0, K - S)


def strike_for_delta(S, T, v, delta, put):
    """The strike whose call delta is `delta` (put: whose put delta is −`delta`)."""
    from statistics import NormalDist
    if T <= 0 or v <= 0:
        return S
    d1 = NormalDist().inv_cdf(1 - delta if put else delta)
    return S * math.exp(-d1 * v * math.sqrt(T) + (R + v * v / 2) * T)


def _round_k(S, K):
    return round(K, 2 if S < 25 else 0 if S > 200 else 1)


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

def run(c, data):
    q = data["QQQ"]
    vols = data["_vol"]
    days = [d for d in sorted(q) if d >= c["from"]]
    if len(days) < 60:
        raise BadRequest("Not enough QQQ history after the start date.")
    rot = c["mode"] == "rot"
    allq = sorted(q)
    qi = {d: i for i, d in enumerate(allq)}
    if rot and "_rv" not in data:                    # each stock's 20-day realized volatility (once per data load)
        data["_rv"] = {s: _realized(px, 126) for s, px in data.items() if not s.startswith("_") and s != "QQQ"}
    rv = data.get("_rv") or {}
    lastvol = [0.2]

    def qvol(d):
        if d in vols:
            lastvol[0] = vols[d]
        return lastvol[0]
    sp, cost = c["spread"] / 100, c["costBps"] / 1e4
    tranches = [(c["otm1"] / 100, c["w1"] / 100), (c["otm2"] / 100, 1 - c["w1"] / 100)]
    adds = dict(_adds(c))
    hold = {}                                           # sym -> shares
    last_px = {}
    cash, units, dist_paid, contributed, interest = 0.0, 0.0, 0.0, 0.0, 0.0
    margin_calls, skipped, coll, borrow = 0, 0, [], 0.0
    carry = [0.0]
    bh_sh = 0.0
    mix = data.get("_mix") or {}
    mx_sh, mx_last = {"SPY": 0.0, "QQQI": 0.0}, {}

    def mpx(k, d):
        v = (mix.get(k) or {}).get(d)
        if v:
            mx_last[k] = v
        return mx_last.get(k)
    legs, trades, curve, income = [], [], [], {}
    rebal_log = []
    note = (data.get("_uni") or {}).get("note", "")

    PARK = None if (not rot or c["park"] == "cash") else "QQQ" if c["park"] == INDEX[c["index"]]["etf"] else "_P"
    cap = c["maxPerStock"] or float("inf")
    basis, realized, sbasis, since = {}, {}, {}, {}
    gains, held_days, traded = {}, [], {}            # per year: st / lt / opt / int / cost / tax; closed positions' days; $ traded

    def gain(d, k, v):
        g = gains.setdefault(d[:4], {"st": 0.0, "lt": 0.0, "opt": 0.0, "int": 0.0, "cost": 0.0, "tax": 0.0})
        g[k] += v
    shorts_on = (rot and c["shortN"] > 0 and c["shortPct"] > 0 and c["acct"] == "margin") or \
        (c["regime"] == "ema" and c["defMode"] == "short" and c["defShort"] > 0 and c["acct"] == "margin")

    def px_of(s, d):
        v = (q if s == "QQQ" else data.get("_park", {}) if s == "_P" else data.get(s) or {}).get(d)
        if v:
            last_px[s] = v
        return last_px.get(s)

    def leg_val(l, d, S):
        T = max(0.0, (date.fromisoformat(l["exp"]) - date.fromisoformat(d)).days / 365)
        if l["u"] == "QQQ":                            # out-of-the-money calls trade below at-the-money volatility, puts above
            otm = (l["K"] / S - 1) * 100 if not l.get("put") else (1 - l["K"] / S) * 100
            iv = max(0.03, qvol(d) * c["ivMult"] + (1 if l.get("put") else -1) * c["skew"] / 100 * max(0.0, otm))
        else:                                           # fixed at the sale, then moved with the market's volatility
            iv = max(0.05, l["iv0"] * c["stockIv"] * (qvol(d) / l["v0"] if l.get("v0") else 1.0))
        return (put_px if l.get("put") else call_px)(S, l["K"], T, iv)

    def liab(d):
        return sum(leg_val(l, d, px_of(l["u"], d)) * 100 * l["n"] for l in legs)

    def nav_of(d):
        return sum(n * px_of(s, d) for s, n in hold.items()) + cash - liab(d)

    def close_leg(l, d, why):
        S = px_of(l["u"], d)
        settle = date.fromisoformat(d) >= date.fromisoformat(l["exp"])
        px = (max(0.0, l["K"] - S) if l.get("put") else max(0.0, S - l["K"])) if settle else leg_val(l, d, S) * (1 + sp)
        trades.append({"u": l["u"], "type": "put" if l.get("put") else "call", "open": l["open"], "exp": l["exp"], "K": l["K"], "n": round(l["n"], 4), "S0": round(l["S0"], 2),
                       "prem": round(l["prem"], 3), "close": d, "S1": round(S, 2), "paid": round(px, 3),
                       "pl": round((l["prem"] - px) * 100 * l["n"], 2), "why": why})
        legs.remove(l)
        gain(d, "opt", (l["prem"] - px) * 100 * l["n"])
        income[d[:4]] = income.get(d[:4], 0.0) - px * 100 * l["n"]
        return px * 100 * l["n"]

    def expiry(d):
        return monthly_expiry(date.fromisoformat(d), c["dte"], c["dteMin"])

    def sell_leg(u, d, S, K, n, iv0, put=False):
        exp = expiry(d)
        l = {"u": u, "open": d, "exp": exp.isoformat(), "K": K, "n": n, "S0": S, "iv0": iv0, "v0": qvol(d), "put": put}
        l["prem"] = leg_val(l, d, S) * (1 - sp)
        legs.append(l)
        income[d[:4]] = income.get(d[:4], 0.0) + l["prem"] * 100 * n
        return l["prem"] * 100 * n

    def trade(s, dn, d):
        """Buy (dn > 0) or sell shares; returns the cash change, costs included."""
        nonlocal cash
        p = px_of(s, d)
        before = hold.get(s, 0.0)
        traded[d[:4]] = traded.get(d[:4], 0.0) + abs(dn) * p
        if before < 0 or (before == 0 and dn < 0):     # a short: basis = the proceeds
            if dn < 0:
                sbasis[s] = sbasis.get(s, 0.0) + (-dn) * p
            else:
                f = min(1.0, dn / -before)
                g_ = sbasis.get(s, 0.0) * f - dn * p
                realized[s] = realized.get(s, 0.0) + g_
                gain(d, "st", g_)
                sbasis[s] = sbasis.get(s, 0.0) * (1 - f)
        elif dn > 0:
            basis[s] = basis.get(s, 0.0) + dn * p
        elif before > 0:
            f = min(1.0, -dn / before)
            g_ = (-dn) * p - basis.get(s, 0.0) * f
            realized[s] = realized.get(s, 0.0) + g_
            age = (date.fromisoformat(d) - date.fromisoformat(since.get(s, d))).days
            gain(d, "lt" if age > 365 else "st", g_)
            if f >= 1.0 - 1e-9:
                held_days.append(age)
            basis[s] = basis.get(s, 0.0) * (1 - f)
        hold[s] = before + dn
        if before == 0 or (before > 0) != (hold[s] > 0):  # a new position (or flipped side): held since today
            since[s] = d
        if abs(hold[s]) < 1e-9:
            del hold[s]
            since.pop(s, None)
        cash -= dn * p + abs(dn) * p * cost

    puts_on = (c["qqqOpt"] == "put" and c["cover"] > 0) or (rot and c["stockCalls"] and c["stockOpt"] == "put")

    def req_one(u, S, K, mark):
        """Collateral of one short put contract (see the module notes)."""
        if c["acct"] == "cash":
            return K * 100
        otm = max(0.0, S - K)
        a, b = (0.15, 0.10) if u == "QQQ" else (0.20, 0.10)
        return (mark + max(a * S - otm, b * K)) * 100

    def req_total(d):
        return sum(req_one(l["u"], px_of(l["u"], d), l["K"], leg_val(l, d, px_of(l["u"], d))) * l["n"] for l in legs if l.get("put"))

    def short_val(d):
        return sum(-n * px_of(s, d) for s, n in hold.items() if n < 0)

    def reserve(d):
        """Cash kept: for the puts `putCash` % of the account, or what the open puts need if more; for the shorts 150% of
        their value (the proceeds + 50%)."""
        r = 1.5 * short_val(d) if shorts_on else 0.0
        if not puts_on or defensive:
            return r
        q_need = (c["cover"] / 100 * (1.0 if c["acct"] == "cash" else 0.2)) if c["qqqOpt"] == "put" else 0.0   # what the index puts take
        return r + max((c["putCash"] / 100 + q_need) * max(0.0, nav_of(d)), req_total(d))

    def buy(s, amount, d):
        n = amount / px_of(s, d) / (1 + cost)
        if c["whole"]:
            n = math.floor(n)
        if n > 0:
            trade(s, n, d)

    def invest(amount, d):
        """Put `amount` of cash into the holdings: QQQ in "qqq"; in "rot" the stocks at equal shares, each up to the cap
        per stock, the rest in the parking asset (SPY / QQQI / QQQ; or left in cash)."""
        if amount <= 0:
            return
        if defensive and c["defMode"] != "calls":      # defensive in short / cash: the money waits in cash (T-bills)
            return
        if not rot or defensive:
            buy("QQQ", amount, d)
            return
        names = [s for s in hold if s != PARK and hold[s] > 0 and px_of(s, d)]
        left = amount
        for s in names:
            room = max(0.0, cap - hold[s] * px_of(s, d))
            a = min(amount / len(names), room)
            if a > 0:
                buy(s, a, d)
                left -= a
        if PARK and left > 1 and px_of(PARK, d):
            buy(PARK, left, d)

    def rebalance(d, i):
        """Rotation: rank the members by their return over `lookback` sessions (to yesterday's close), hold the top N."""
        nonlocal cash
        k = qi[d]
        if k - c["lookback"] - 1 < 0:
            return
        d1, d0 = allq[k - 1], allq[k - 1 - c["lookback"]]
        mem = members_on(data["_uni"], d)
        if "_bad" not in data:                          # days a price jumps over 45%: most likely a split the data missed
            data["_bad"] = {}
            for s2, px2 in data.items():
                if s2.startswith("_"):
                    continue
                ks = sorted(px2)
                data["_bad"][s2] = [ks[j] for j in range(1, len(ks)) if px2[ks[j - 1]] > 0 and abs(px2[ks[j]] / px2[ks[j - 1]] - 1) > 0.45]
        sc = []
        for s in mem:
            px = data.get(s)
            if not px or d1 not in px or d0 not in px or d not in px or px[d0] <= 0:
                continue
            if any(d0 < b <= d for b in data["_bad"].get(s, ())):
                continue
            sc.append((px[d1] / px[d0] - 1, s))
        sc.sort(reverse=True)
        top = [s for _, s in sc[:c["topN"]]]
        if not top:
            return
        bottom = [s for _, s in sc[::-1][:c["shortN"]] if s not in top] if shorts_on else []
        out_ = [s for s in hold if s not in top and s != PARK and hold[s] > 0]
        cover_ = [s for s in hold if hold[s] < 0 and s not in bottom]
        for l in [l for l in legs if l["u"] in out_]:          # their calls first (bought back: paid from the cash)
            cash -= close_leg(l, d, "left the list")
        for s in out_:
            trade(s, -hold[s], d)
        for s in cover_:                                # shorts that left the bottom: bought back
            trade(s, -hold[s], d)
        nav = sum(n * px_of(s, d) for s, n in hold.items()) + cash - liab(d)
        if bottom:                                      # the shorts, to equal weight
            ws = min(c["shortPct"] / 100 * nav / len(bottom), cap)
            for s in bottom:
                dn = (-ws - hold.get(s, 0.0) * px_of(s, d)) / px_of(s, d)
                if c["whole"]:
                    dn = math.floor(dn) if dn > 0 else -math.floor(-dn)
                if abs(dn) > 1e-9:
                    trade(s, dn, d)
        w = min((nav - reserve(d) + short_val(d)) / len(top), cap)     # equal weight, at most the cap per stock (the rest: parking)
        moves = []
        for s in top:                                   # to equal weight (kept names only when `rebal`)
            cur = hold.get(s, 0.0) * px_of(s, d)
            if s in hold and not c["rebal"] and cur <= cap:
                continue
            dn = (w - cur) / px_of(s, d) / (1 + cost)
            if c["whole"]:
                dn = math.floor(dn) if dn > 0 else -math.floor(-dn)
            if abs(dn) > 1e-9:
                moves.append((s, dn))
        for s, dn in moves:                             # sales first, then buys (the parking asset pays what's missing)
            if dn < 0:
                trade(s, dn, d)
        need = sum(dn * px_of(s, d) * (1 + cost) for s, dn in moves if dn > 0)
        if PARK and PARK in hold and need > cash:
            trade(PARK, -min(hold[PARK], (need - cash) / px_of(PARK, d)), d)
        for s, dn in moves:
            if dn > 0:
                trade(s, dn, d)
        for l in [l for l in legs if l["u"] != "QQQ" and hold.get(l["u"], 0) < 100 * l["n"] - 1e-6]:
            cash -= close_leg(l, d, "fewer shares")
        rebal_log.append({"date": d, "in": [s for s in top if s not in out_ and s not in (rebal_log[-1]["top"] if rebal_log else [])],
                          "out": out_, "top": top, "short": bottom})

    ema_f, ema_s = {}, {}
    if c["regime"] == "ema":
        af, as_ = 2 / (c["emaFast"] + 1), 2 / (c["emaSlow"] + 1)
        ef = es = None
        for dd in allq:
            x = q[dd]
            ef = x if ef is None else ef + af * (x - ef)
            es = x if es is None else es + as_ * (x - es)
            ema_f[dd], ema_s[dd] = ef, es
    defensive, streak, regime_log, def_days = False, 0, [], 0

    def wants_def(dd):
        """Yesterday's close against its EMAs: defensive?"""
        x = q.get(dd)
        if x is None or dd not in ema_f:
            return False
        bf, bs = x < ema_f[dd], x < ema_s[dd]
        return {"slow": bs, "fast": bf, "both": bf and bs, "either": bf or bs}[c["defWhen"]]

    def go_defensive(d):
        nonlocal cash
        for l in list(legs):                            # every option closed (the index calls are written again below)
            cash -= close_leg(l, d, "market filter")
        keep_bonds = PARK == "_P" and c["park"] in BONDS   # money parked in a bond fund stays there
        out = [s2 for s2 in hold if not (keep_bonds and s2 == PARK)]
        if c["defMode"] == "calls":
            out = [s2 for s2 in out if s2 != "QQQ" or hold[s2] < 0]
        for s2 in out:                                  # stocks, shorts (and a stock-fund parking) out; the ETF too unless "calls"
            trade(s2, -hold[s2], d)
        if c["defMode"] == "short" and shorts_on:       # short the index ETF
            nv = nav_of(d)
            n = c["defShort"] / 100 * max(0.0, nv) / px_of("QQQ", d)
            if c["whole"]:
                n = math.floor(n)
            if n > 0:
                trade("QQQ", -n, d)

    def go_normal(d, i):
        nonlocal cash
        for l in list(legs):
            cash -= close_leg(l, d, "market filter")
        if "QQQ" in hold and hold["QQQ"] < 0:             # cover the ETF short
            trade("QQQ", -hold["QQQ"], d)
        if rot and "QQQ" in hold and PARK != "QQQ":
            trade("QQQ", -hold["QQQ"], d)
        if rot:
            rebalance(d, i)

    prev_m = None
    for i, d in enumerate(days):
        S = px_of("QQQ", d)
        if c["regime"] == "ema" and i > 0:              # the market filter, on yesterday's close
            w_def = wants_def(allq[qi[d] - 1])
            streak = streak + 1 if w_def != defensive else 0
            if streak >= c["confirm"]:
                defensive, streak = w_def, 0
                pk0 = hold.get(PARK, 0.0) if PARK else 0.0
                go_defensive(d) if defensive else go_normal(d, i)
                regime_log.append({"date": d, "to": "defensive" if defensive else "normal", "px": round(S, 2),
                                   "parked": [round(pk0, 4), round(hold.get(PARK, 0.0) if PARK else 0.0, 4)]})
        if defensive:
            def_days += 1
        if rot:
            for s in hold:
                px_of(s, d)
        # money in
        add = adds.get(d, 0.0) + (c["start"] if i == 0 else 0.0)
        if prev_m and d[:7] != prev_m:                 # the monthly add, raised by `addStep` at each anniversary of the start
            yrs = int(d[:4]) - int(days[0][:4]) - (1 if d[5:] < days[0][5:] else 0)
            add += max(0.0, c["addMonthly"] + c["addStep"] * yrs)
        new_m = prev_m is None or d[:7] != prev_m
        if add:
            nav0 = nav_of(d) if i else 0.0
            unit = (nav0 / units) if units > 0 else 1.0
            units += add / unit if unit > 0 else 0.0
            contributed += add
            cash += add
            bh_sh += add / S
            for k in mx_sh:                             # the baseline: half and half
                if mpx(k, d):
                    mx_sh[k] += add / 2 / mpx(k, d)
        # distribution at each month start
        if new_m and i and c["dist"] > 0:
            nav0 = nav_of(d)
            pay = max(0.0, nav0) * c["dist"] / 100 / 12
            if units > 0 and nav0 > 0:
                units -= pay / (nav0 / units)           # paid out like a withdrawal: the unit value (total return) unchanged
            cash -= pay
            dist_paid += pay
        # rotation
        new_w = i == 0 or date.fromisoformat(d).isocalendar()[1] != date.fromisoformat(days[i - 1]).isocalendar()[1]
        due = {"day": True, "week": new_w, "month": new_m, "quarter": new_m and int(d[5:7]) in (1, 4, 7, 10)}[c["every"]]
        if rot and not defensive and (i == 0 or due):
            rebalance(d, i)
        earn = cash - (short_val(d) if shorts_on else 0.0)   # cash earns the T-bill rate (not the short proceeds)
        if earn > 0:
            it = earn * TBILL.get(int(d[:4]), 3.0) / 100 / 252
            cash += it
            interest += it
            gain(d, "int", it)
        res = reserve(d)
        if cash - res > 1e-6:
            invest(cash - res, d)
        # the calls
        for l in list(legs):
            Su = px_of(l["u"], d)
            dl = (date.fromisoformat(l["exp"]) - date.fromisoformat(d)).days
            why = None
            if dl <= 0:
                why = "expiry"
            elif c["rollDte"] and dl <= c["rollDte"]:
                why = f"{c['rollDte']} days left"
            elif c["take"] and leg_val(l, d, Su) <= l["prem"] * (1 - c["take"] / 100):
                why = f"{c['take']:.0f}% kept"
            elif c["testPct"] and (Su <= l["K"] * (1 - c["testPct"] / 100) if l.get("put") else Su >= l["K"] * (1 + c["testPct"] / 100)):
                why = "tested"
            if why:
                cash -= close_leg(l, d, why)
        if i < len(days) - 1:
            covered = 0.0
            if rot and c["stockCalls"] and not defensive:
                for s, n in list(hold.items()):
                    if s == PARK:
                        continue
                    lots = min(int(n // 100), c["maxContracts"] or 10 ** 9) - int(sum(l["n"] for l in legs if l["u"] == s))
                    Su = px_of(s, d)
                    if lots >= 1 and Su:
                        iv0 = rv.get(s, {}).get(d) or 0.3
                        put = c["stockOpt"] == "put"
                        if c["stockDelta"]:
                            T = (expiry(d) - date.fromisoformat(d)).days / 365
                            K = strike_for_delta(Su, T, iv0 * c["stockIv"], c["stockDelta"], put)
                        else:
                            K = Su * (1 - c["stockOtm"] / 100) if put else Su * (1 + c["stockOtm"] / 100)
                        K = _round_k(Su, K)
                        if put:                         # only what the free collateral covers
                            T = (expiry(d) - date.fromisoformat(d)).days / 365
                            one = req_one(s, Su, K, put_px(Su, K, T, iv0 * c["stockIv"]))
                            fit = int(max(0.0, cash - req_total(d)) // one) if one > 0 else 0
                            if fit < lots:
                                skipped += lots - fit
                                lots = fit
                        if lots >= 1:
                            cash += sell_leg(s, d, Su, K, lots, iv0, put)
                covered = sum(px_of(l["u"], d) * 100 * l["n"] for l in legs if l["u"] != "QQQ" and not l.get("put"))
            cov = (c["defCover"] if c["defMode"] == "calls" else 0.0) if defensive else c["cover"]
            if cov > 0 and not any(l["u"] == "QQQ" for l in legs):
                nav = nav_of(d)
                put = c["qqqOpt"] == "put" and not defensive
                # calls: on the holdings not already covered; puts: secured by the cash kept for them (cover % of the account)
                room = cov / 100 * nav if put else max(0.0, min(cov / 100 * nav, nav - covered))
                T = (expiry(d) - date.fromisoformat(d)).days / 365
                if c["qqqDelta"]:
                    ks = [(round(strike_for_delta(S, T, qvol(d) * c["ivMult"], c["qqqDelta"], put)), 1.0)]
                else:
                    ks = [(round(S * (1 - otm if put else 1 + otm)), w) for otm, w in tranches]
                kavg = sum(k * w for k, w in ks) / max(1e-9, sum(w for _, w in ks))
                ntot = min(room / (100 * (kavg if put else S)), c["maxContracts"] or 10 ** 9)
                if put:                                 # the free collateral caps the contracts
                    one = req_one("QQQ", S, kavg, put_px(S, kavg, T, qvol(d) * c["ivMult"]))
                    cap_n = max(0.0, cash - req_total(d)) / one if one > 0 else 0.0
                    if cap_n < ntot - 1e-9:
                        skipped += 1
                        ntot = cap_n
                for (K, w), n in zip(ks, split_contracts(ntot, [w for _, w in ks], c["whole"])):
                    if n > 0:
                        cash += sell_leg("QQQ", d, S, K, n, 0.2, put)
        if shorts_on:                                   # borrowing the shorted shares
            fee = short_val(d) * c["borrowBps"] / 1e4 / 252
            cash -= fee
            borrow += fee
            gain(d, "cost", fee)
        need = (req_total(d) if puts_on else 0.0) + (1.3 * short_val(d) if shorts_on else 0.0)
        if cash < need - 1e-6 and need > 0:              # a margin call: the puts / shorts need more than the cash
            margin_calls += 1
            short = need - cash
            nav_st = sum(n * px_of(s, d) for s, n in hold.items() if n > 0)
            if nav_st > 0:
                f = min(1.0, short / nav_st)
                for s in [s for s in hold if hold[s] > 0]:
                    trade(s, -hold[s] * f, d)
        if (puts_on or shorts_on) and i % 5 == 0:
            nv = nav_of(d)
            if nv > 0:
                coll.append((cash / nv, need / nv))
        if cash < -1e-6:                                # pay buy-backs / settlements by selling a slice of the longs
            nav_st = sum(n * px_of(s, d) for s, n in hold.items() if n > 0)
            if nav_st > 0:
                f = min(1.0, -cash / nav_st)
                for s in [s for s in hold if hold[s] > 0]:
                    trade(s, -hold[s] * f, d)
        if c["tax"] != "none" and (i == len(days) - 1 or days[i + 1][:4] != d[:4]):   # the year's tax, at its last session
            g = gains.setdefault(d[:4], {"st": 0.0, "lt": 0.0, "opt": 0.0, "int": 0.0, "cost": 0.0, "tax": 0.0})
            st_ = g["st"] + g["opt"] + g["int"] - g["cost"] - carry[0]
            lt_ = g["lt"]
            if st_ < 0:                                 # net losses offset the other kind, the rest carries forward
                lt_ += st_
                st_ = 0.0
            if lt_ < 0:
                st_ += lt_
                lt_ = 0.0
            carry[0] = -min(0.0, st_)
            st_ = max(0.0, st_)
            tx = st_ * c["taxSt"] / 100 + lt_ * c["taxLt"] / 100
            g["tax"] = tx
            if c["tax"] == "pay" and tx > 0:
                cash -= tx                              # a real cost: the units stay, their value drops
                if cash < 0:
                    nav_st = sum(n * px_of(s, d) for s, n in hold.items() if n > 0)
                    if nav_st > 0:
                        f = min(1.0, -cash / nav_st)
                        for s in [s for s in hold if hold[s] > 0]:
                            trade(s, -hold[s] * f, d)
        nav = nav_of(d)
        mv = sum(n * (mpx(k, d) or 0) for k, n in mx_sh.items())
        if new_m and i and mv > 0 and all(mpx(k, d) for k in mx_sh):   # back to 50 / 50 each month
            mx_sh = {k: mv / 2 / mpx(k, d) for k in mx_sh}
        curve.append([d, round(nav, 2), round(nav / units, 6) if units else 1.0, round(bh_sh * S, 2), round(contributed, 2), round(dist_paid, 2),
                      round(mv, 2)])
        prev_m = d[:7]
    d = days[-1]
    contrib = {}
    for s2 in set(basis) | set(realized) | set(sbasis):
        n2 = hold.get(s2, 0.0)
        un = (n2 * (px_of(s2, d) or 0) - basis.get(s2, 0.0)) if n2 > 0 else (sbasis.get(s2, 0.0) + n2 * (px_of(s2, d) or 0)) if n2 < 0 else 0.0
        contrib[s2] = realized.get(s2, 0.0) + un
    for t in trades:
        k = t["u"] if t["u"] != "QQQ" or PARK != "QQQ" else "QQQ"
        contrib.setdefault(k, 0.0)
    opt_pl = {}
    for t in trades:
        opt_pl[t["u"]] = opt_pl.get(t["u"], 0.0) + t["pl"]
    return {"curve": curve, "trades": trades, "legs": legs, "income": income, "dist": dist_paid, "contributed": contributed,
            "contrib": {k: (round(v, 2), round(opt_pl.get(k, 0.0), 2)) for k, v in contrib.items()}, "park": PARK, "interest": round(interest, 2), "borrow": round(borrow, 2),
            "gains": {y: {k: round(v, 2) for k, v in g.items()} for y, g in gains.items()}, "traded": {y: round(v, 2) for y, v in traded.items()},
            "heldDays": held_days,
            "regime": {"log": regime_log, "defDays": def_days, "days": len(days), "now": defensive, "mode": c["defMode"]} if c["regime"] == "ema" else None,
            "shortPl": round(sum(v for k, v in contrib.items() if k in sbasis), 2),
            "collateral": {"marginCalls": margin_calls, "skipped": skipped, "cashAvg": round(sum(x[0] for x in coll) / len(coll), 4) if coll else None,
                           "needAvg": round(sum(x[1] for x in coll) / len(coll), 4) if coll else None,
                           "needMax": round(max((x[1] for x in coll), default=0), 4) if coll else None},
            "hold": {s: n for s, n in hold.items()}, "since": dict(since), "cash": cash, "rebal": rebal_log, "note": note}


# ---------------------------------------------------------------- stats

def _ser_stats(vals, dates):
    if len(vals) < 3:
        return {}
    yrs = max(1e-9, (date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days / 365.25)
    rets = [vals[i] / vals[i - 1] - 1 for i in range(1, len(vals)) if vals[i - 1] > 0]
    m = sum(rets) / len(rets)
    sd = math.sqrt(sum((x - m) ** 2 for x in rets) / max(1, len(rets) - 1)) * math.sqrt(252)
    peak, dd = vals[0], 0.0
    for x in vals:
        peak = max(peak, x)
        dd = min(dd, x / peak - 1)
    tot = vals[-1] / vals[0] - 1
    return {"total": round(tot, 4), "cagr": round((1 + tot) ** (1 / yrs) - 1, 4) if tot > -1 else -1, "vol": round(sd, 4),
            "maxDD": round(dd, 4), "sharpe": round((m * 252 - R) / sd, 2) if sd else None}


def _bh_units(curve, k=3):
    """A benchmark (column k: QQQ, or the SPY / QQQI mix), time-weighted: its value per unit with the same money in."""
    out, units = [], 0.0
    for i, x in enumerate(curve):
        add = x[4] - (curve[i - 1][4] if i else 0.0)
        val_before = x[k] - add
        unit = val_before / units if units > 0 else 1.0
        if add:
            units += add / unit
        out.append(x[k] / units if units else 1.0)
    return out


def stats(c, r):
    cv = r["curve"]
    ds = [x[0] for x in cv]
    u = [x[2] for x in cv]
    bu = _bh_units(cv)
    sp = int(len(cv) * c["split"])
    st = {"strategy": _ser_stats(u, ds), "qqq": _ser_stats(bu, ds),
          "train": _ser_stats(u[:sp], ds[:sp]), "test": _ser_stats(u[sp - 1:], ds[sp - 1:]),
          "qqqTrain": _ser_stats(bu[:sp], ds[:sp]), "qqqTest": _ser_stats(bu[sp - 1:], ds[sp - 1:])}
    st["strategy"].update(end=cv[-1][1], contributed=cv[-1][4], dist=cv[-1][5])
    st["qqq"].update(end=cv[-1][3], contributed=cv[-1][4])
    mu = _bh_units(cv, 6)
    st.update(mix=_ser_stats(mu, ds), mixTrain=_ser_stats(mu[:sp], ds[:sp]), mixTest=_ser_stats(mu[sp - 1:], ds[sp - 1:]))
    st["mix"].update(end=cv[-1][6], contributed=cv[-1][4])
    r["_mu"] = mu
    return st, ds[sp] if sp < len(ds) else ds[-1], u, bu


def _capture(cv, u, bu):
    by = {}
    for x, a, b in zip(cv, u, bu):
        by[x[0][:7]] = (a, b)
    ks = sorted(by)
    up, dn = [], []
    for a, b in zip(ks, ks[1:]):
        rs, rb = by[b][0] / by[a][0] - 1, by[b][1] / by[a][1] - 1
        (up if rb > 0 else dn).append((rs, rb))
    cap = lambda xs: round(sum(x[0] for x in xs) / sum(x[1] for x in xs), 3) if xs and sum(x[1] for x in xs) else None
    return {"up": cap(up), "down": cap(dn)}


def px_now_gain(data, s, sd, d, q):
    """The price change since the position was opened (the adjusted prices: dividends included)."""
    px = q if s == "QQQ" else data.get("_park") if s == "_P" else data.get(s) or {}
    a, b = px.get(sd), px.get(d)
    return b / a - 1 if a and b else 0.0


def today(c, data, r):
    """What to hold now, from the run's last day: the positions, and the calls to sell (expiry, strikes, contracts)."""
    q = data["QQQ"]
    d = max(q)
    S, v = q[d], data["_vol"].get(d) or list(data["_vol"].values())[-1]
    exp = monthly_expiry(date.fromisoformat(d), c["dte"], c["dteMin"])
    T = (exp - date.fromisoformat(d)).days / 365
    nav = r["curve"][-1][1]
    pos = []
    for s, n in sorted(r["hold"].items(), key=lambda x: -x[1] * (q[d] if x[0] == "QQQ" else (data.get("_park") or {}).get(d, 0) if x[0] == "_P" else (data.get(x[0]) or {}).get(d, 0))):
        park = s == r.get("park")
        p = q[d] if s == "QQQ" else (data.get("_park") or {}).get(d) if s == "_P" else (data.get(s) or {}).get(d)
        if not p:
            continue
        lots = min(int(n // 100), c["maxContracts"] or 10 ** 9) if c["mode"] == "rot" and c["stockCalls"] and not park and n > 0 else 0
        put = c["stockOpt"] == "put"
        iv = (_realized(data[s], 126).get(d) or 0.3) * c["stockIv"] if lots else None
        K = None
        if lots:
            K = _round_k(p, strike_for_delta(p, T, iv, c["stockDelta"], put) if c["stockDelta"] else p * (1 - c["stockOtm"] / 100 if put else 1 + c["stockOtm"] / 100))
        sd = (r.get("since") or {}).get(s)
        pos.append({"sym": c["park"] if s == "_P" else INDEX[c["index"]]["etf"] if s == "QQQ" else s, "park": park, "short": n < 0,
                    "since": sd, "days": (date.fromisoformat(d) - date.fromisoformat(sd)).days if sd else None,
                    "gain": round(px_now_gain(data, s, sd, d, q), 4) if sd else None, "shares": round(n, 3), "px": round(p, 2), "value": round(n * p, 2), "w": round(n * p / nav, 4) if nav else None,
                    "calls": lots, "type": "put" if put else "call", "K": K,
                    "callPx": round((put_px if put else call_px)(p, K, T, iv) * (1 - c["spread"] / 100), 2) if lots else None})
    covered = sum(x["px"] * 100 * x["calls"] for x in pos if x["type"] == "call")
    dfn = (r.get("regime") or {}).get("now")
    cov = (c["defCover"] if c["defMode"] == "calls" else 0.0) if dfn else c["cover"]
    qput = c["qqqOpt"] == "put" and not dfn
    room = cov / 100 * nav if qput else max(0.0, min(cov / 100 * nav, nav - covered))
    legs = []
    if c["qqqDelta"]:
        tr = [(round(strike_for_delta(S, T, v * c["ivMult"], c["qqqDelta"], qput)), 1.0)]
    else:
        tr = [(round(S * (1 - o / 100 if qput else 1 + o / 100)), w / 100) for o, w in ((c["otm1"], c["w1"]), (c["otm2"], 100 - c["w1"]))]
    kavg = sum(k * w for k, w in tr) / max(1e-9, sum(w for _, w in tr))
    mx = c["maxContracts"] or 10 ** 9
    exact = split_contracts(min(room / (100 * (kavg if qput else S)), mx), [w for _, w in tr], 0)
    whole = split_contracts(min(room / (100 * (kavg if qput else S)), mx), [w for _, w in tr], 1)
    for (K, w), n, nw in zip(tr, exact, whole):
        if w <= 0 or cov <= 0:
            continue
        otm = (1 - K / S) if qput else (K / S - 1)
        iv = max(0.03, v * c["ivMult"] + (1 if qput else -1) * c["skew"] / 100 * max(0.0, otm * 100))
        px = (put_px if qput else call_px)(S, K, T, iv) * (1 - c["spread"] / 100)
        legs.append({"K": K, "type": "put" if qput else "call", "otm": round(otm, 4), "n": round(n, 3), "whole": nw, "px": round(px, 2), "iv": round(iv, 4),
                     "premium": round(px * 100 * n, 2)})
    return {"date": d, "defensive": bool(dfn), "defMode": c["defMode"], "S": round(S, 2), "vol": round(v, 4), "exp": exp.isoformat(), "dte": (exp - date.fromisoformat(d)).days, "nav": round(nav, 2),
            "positions": pos, "legs": legs, "stockPremium": round(sum(x["callPx"] * 100 * x["calls"] for x in pos if x["calls"]), 2),
            "premium": round(sum(x["premium"] for x in legs), 2)}


def result(c, data, r):
    etf = INDEX[c["index"]]["etf"]
    st, split, u, bu = stats(c, r)
    cv = r["curve"]
    years, prev = [], None
    by = {}
    mu = r["_mu"]
    for x, a, b, m in zip(cv, u, bu, mu):
        by.setdefault(x[0][:4], [x, a, b, m, x, a, b, m])[4:] = [x, a, b, m]
    for y in sorted(by):
        f = by[y]
        base = prev or (f[0], 1.0, 1.0, 1.0)
        g = (r.get("gains") or {}).get(y) or {}
        navs = [x[1] for x in cv if x[0][:4] == y]
        avg = sum(navs) / len(navs) if navs else 0
        years.append({"year": y, "strategy": round(f[5] / base[1] - 1, 4), "qqq": round(f[6] / base[2] - 1, 4), "mix": round(f[7] / base[3] - 1, 4),
                      "end": f[4][1], "income": round(r["income"].get(y, 0.0), 2),
                      "incomePct": round(r["income"].get(y, 0.0) / f[0][1], 4) if f[0][1] else None,
                      "st": g.get("st", 0.0), "lt": g.get("lt", 0.0), "opt": g.get("opt", 0.0), "int": g.get("int", 0.0), "tax": g.get("tax", 0.0),
                      "turnover": round((r.get("traded") or {}).get(y, 0.0) / 2 / avg, 3) if avg > 0 else None})
        prev = (f[4], f[5], f[6], f[7])
    t = r["trades"]
    step = max(1, len(cv) // 900)
    pick = cv[::step] + ([cv[-1]] if (len(cv) - 1) % step else [])
    ui = {x[0]: (a, b, m) for x, a, b, m in zip(cv, u, bu, mu)}
    warn = []
    if (st["strategy"].get("cagr") or 0) > 0.4:
        warn.append(f"{st['strategy']['cagr'] * 100:.0f}% a year is far beyond any fund on record: treat it as a model or data problem until "
                    "the option prices are checked against real quotes.")
    if cv[-1][1] > 2e8:
        warn.append(f"The account ends at ${cv[-1][1] / 1e9:.1f}B: at that size the trades would move the stocks and the option markets "
                    "(no liquidity limit is modelled).")
    note = " ".join([r["note"]] + warn).strip()
    return {"cfg": c, "from": cv[0][0], "to": cv[-1][0], "split": split, "volSrc": data["_vsrc"], "note": note, "stats": st,
            "capture": _capture(cv, u, bu),
            "taxes": {"total": round(sum(g.get("tax", 0.0) for g in (r.get("gains") or {}).values()), 2),
                      "st": round(sum(g.get("st", 0.0) + g.get("opt", 0.0) + g.get("int", 0.0) - g.get("cost", 0.0) for g in (r.get("gains") or {}).values()), 2),
                      "lt": round(sum(g.get("lt", 0.0) for g in (r.get("gains") or {}).values()), 2),
                      "heldAvg": round(sum(r["heldDays"]) / len(r["heldDays"]), 1) if r.get("heldDays") else None,
                      "heldMedian": sorted(r["heldDays"])[len(r["heldDays"]) // 2] if r.get("heldDays") else None,
                      "closed": len(r.get("heldDays") or []), "longShare": round(sum(1 for x in r["heldDays"] if x > 365) / len(r["heldDays"]), 3) if r.get("heldDays") else None},
            "interest": r["interest"], "regime": r["regime"], "collateral": r["collateral"], "borrow": r["borrow"], "shortPl": r["shortPl"], "calls": {"n": len(t), "puts": sum(1 for x in t if x.get("type") == "put"), "stock": sum(1 for x in t if x["u"] != "QQQ"), "qqq": sum(1 for x in t if x["u"] == "QQQ"),
                      "expiredWorthless": sum(1 for x in t if x["why"] == "expiry" and x["paid"] == 0),
                      "pl": round(sum(x["pl"] for x in t), 2), "plStock": round(sum(x["pl"] for x in t if x["u"] != "QQQ"), 2),
                      "plQqq": round(sum(x["pl"] for x in t if x["u"] == "QQQ"), 2)},
            "years": years, "curve": [[x[0], x[1], x[3], x[4], ui[x[0]][0], ui[x[0]][1], ui[x[0]][2]] for x in pick],
            "mixSince": (data.get("_mix") or {}).get("since"),
            "trades": [{**x, "u": etf if x["u"] == "QQQ" else x["u"]} for x in t[-500:][::-1]], "rebal": r["rebal"][-40:][::-1], "today": today(c, data, r),
            "etf": etf, "indexName": INDEX[c["index"]]["name"],
            "contrib": sorted(([c["park"] if k == "_P" else etf if k == "QQQ" else k, v[0], v[1]] for k, v in r["contrib"].items()), key=lambda x: -(x[1] + x[2]))}


# ---------------------------------------------------------------- jobs: a run, the optimizer

def _k(sub, what):
    return f"qqqi/u/{sub}/{what}"


def run_job(sub, prog, deadline):
    st = store.get_json(_k(sub, "run")) or {}
    c = clean(st.get("cfg"))
    prog("Loading the prices…")
    data = load(sub, c, prog)
    prog("Running the account…")
    res = result(c, data, run(c, data))
    store.put_json(_k(sub, "res"), res)
    return True


SPACE = {"topN": [10, 15, 20, 25, 30, 40], "lookback": [21, 42, 63, 126, 189, 252], "every": ["day", "week", "month", "quarter"], "rebal": [0, 1],
         "stockCalls": [0, 1], "stockOtm": [2, 3, 5, 8, 10, 15], "cover": [0, 25, 50, 75, 100], "otm1": [0, 1, 2, 3, 5],
         "otm2": [2, 3, 4.5, 6, 8], "w1": [0, 50, 100], "dte": [30, 45, 60], "rollDte": [0, 7, 14, 21], "take": [0, 50, 75],
         "testPct": [0, 2, 5], "stockOpt": ["call", "put"], "stockDelta": [0, 0.1, 0.15, 0.2, 0.25, 0.3],
         "qqqOpt": ["call", "put"], "qqqDelta": [0, 0.1, 0.15, 0.2, 0.25, 0.3], "shortN": [0, 5, 10, 20], "shortPct": [10, 20, 30, 50],
         "regime": ["off", "ema"], "emaFast": [10, 20, 50], "emaSlow": [100, 150, 200], "defWhen": ["slow", "fast", "both", "either"],
         "defCover": [0, 50, 100], "confirm": [1, 3, 5], "defMode": ["calls", "short", "cash"], "defShort": [25, 50, 100]}
QQQ_KEYS = ("cover", "otm1", "otm2", "w1", "dte", "rollDte", "take", "testPct", "qqqOpt", "qqqDelta",
            "regime", "emaFast", "emaSlow", "defWhen", "defCover", "confirm", "defMode", "defShort")


def _pkey(p):
    return "|".join(f"{k}={p[k]}" for k in sorted(p))


def propose(base, board, tried, n, rnd, keys):
    out, seen = [], set(tried)

    def add(p):
        k = _pkey(p)
        if k not in seen:
            seen.add(k)
            out.append(p)
    if not board:
        b = {}
        for k in keys:
            v = base[k]
            b[k] = v if v in SPACE[k] else (min(SPACE[k], key=lambda x: abs(x - v)) if not isinstance(v, str) else SPACE[k][0])
        add(b)
    top = [x["p"] for x in board[:10]]
    for _ in range(n * 30):
        if len(out) >= n:
            break
        if top and len(out) < n * 2 // 3:
            p = dict(rnd.choice(top))
            for k in rnd.sample(keys, min(len(keys), rnd.choice((1, 1, 2)))):
                vals = SPACE[k]
                if isinstance(vals[0], str):
                    p[k] = rnd.choice(vals)
                else:
                    i = vals.index(p[k]) if p[k] in vals else rnd.randrange(len(vals))
                    p[k] = vals[max(0, min(len(vals) - 1, i + rnd.choice((-1, 1))))]
        else:
            p = {k: rnd.choice(SPACE[k]) for k in keys}
        add(p)
    return out


RANKS = ("sharpe", "cagr", "calmar", "cagrdd")


def _score(st, by, dd_max=0.25):
    """The train part's: Sharpe; return a year; return a year ÷ max drawdown (Calmar: more return for each % lost
    at the worst); or return a year among the settings whose max drawdown stays within dd_max (the others ranked below
    by how far over they are)."""
    tr = st.get("train") or {}
    cagr, dd = tr.get("cagr"), abs(tr.get("maxDD") or 0)
    if by == "cagr":
        return cagr
    if by == "calmar":
        return round(cagr / max(dd, 0.01), 3) if cagr is not None else None
    if by == "cagrdd":
        if cagr is None:
            return None
        return round(cagr, 4) if dd <= dd_max else round(-1 - (dd - dd_max), 4)
    return tr.get("sharpe")


def opt_job(sub, prog, deadline):
    """Settings after settings until stopped: each one a full run; the board keeps the best by the train half's
    Sharpe (or return a year), the test half shown beside it."""
    import random
    key = _k(sub, "opt")
    st = store.get_json(key) or {}
    if st.get("stop"):
        st.update(running=False, stop=False)
        store.put_json(key, st)
        return True
    base = clean(st.get("cfg"))
    keys = [k for k in SPACE if (base["mode"] == "rot" or k in QQQ_KEYS) and (base["acct"] == "margin" or k not in ("shortN", "shortPct"))]
    if st.get("keys"):                                  # only the settings ticked for the search; the others stay as set
        keys = [k for k in keys if k in st["keys"]] or keys
    prog("Optimizer: loading the prices…")
    data = load(sub, base, prog)
    rnd = random.Random()
    board, tried = st.get("board") or [], st.get("tried") or []
    n0 = len(tried)
    while time.time() < deadline - 60:
        if (store.get_json(key) or {}).get("stop"):
            st = store.get_json(key) or st
            st.update(running=False, stop=False, board=board, tried=tried)
            store.put_json(key, st)
            return True
        for p in propose(base, board, tried, 4, rnd, keys):
            c = clean({**base, **p})
            t0 = time.time()
            try:
                r = run(c, data)
                sts, split, _, _ = stats(c, r)
            except BadRequest:
                tried.append(_pkey(p))
                continue
            tried.append(_pkey(p))
            sig = (sts["train"].get("cagr"), sts["train"].get("maxDD"), sts["test"].get("cagr"), sts["test"].get("maxDD"))
            if any(tuple(x.get("sig") or ()) == sig for x in board):    # the same result (a setting that changes nothing here)
                continue
            board.append({"p": p, "sig": list(sig), "score": _score(sts, st.get("by") or "sharpe", st.get("ddMax") or 0.25), "train": sts["train"],
                          "test": sts["test"], "all": {k: sts["strategy"].get(k) for k in ("cagr", "maxDD", "sharpe", "vol")}, "calls": len(r["trades"])})
            board.sort(key=lambda x: x["score"] if x["score"] is not None else -99, reverse=True)
            board = board[:100]
            best = board[0]["score"]
            prog(f"Optimizer: {len(tried):,} settings tried · {len(board)} different results kept · best score {best} · {time.time() - t0:.1f} s a run")
        st.update(board=board, tried=tried, at=iso(now_ny()), split=split)
        store.put_json(key, {**(store.get_json(key) or {}), "board": board, "tried": tried, "at": st["at"], "split": split})
        if st.get("maxRuns") and len(tried) - n0 >= st["maxRuns"]:
            st2 = store.get_json(key) or {}
            st2.update(running=False)
            store.put_json(key, st2)
            return True
    return False


def run_start(sub, cfg):
    import jobs
    c = clean(cfg)
    store.put_json(_k(sub, "run"), {"cfg": c, "at": iso(now_ny())})
    return jobs.start(sub, "qqqi", "qqqirun", {})


def opt_start(sub, cfg, restart=False, by="sharpe", runs=None, dd_max=None, keys=None):
    import jobs
    key = _k(sub, "opt")
    c = clean(cfg)
    keys = [k for k in (keys or []) if k in SPACE]
    by = by if by in RANKS else "sharpe"
    dd_max = max(0.02, min(0.9, float(dd_max))) if dd_max else 0.25
    st = {} if restart else (store.get_json(key) or {})
    if st.get("cfg") and (any(st["cfg"].get(k) != c[k] for k in FIXED) or sorted(st.get("keys") or []) != sorted(keys)
                          or any(st["cfg"].get(k) != c[k] for k in SPACE if keys and k not in keys)):
        st = {}                                         # the fixed settings (or what's searched) changed: the board isn't comparable any more
    if st.get("board") and (st.get("by") != by or st.get("ddMax") != dd_max):      # a new ranking: re-score what's there
        for x in st["board"]:
            x["score"] = _score({"train": x["train"]}, by, dd_max)
        st["board"].sort(key=lambda x: x["score"] if x["score"] is not None else -99, reverse=True)
    st.update(cfg=c, by=by, ddMax=dd_max, keys=keys, stop=False, running=True, maxRuns=int(runs) if runs else None)
    store.put_json(key, st)
    return jobs.start(sub, "qqqiopt", "qqqiopt", {})


def opt_stop(sub):
    import jobs
    key = _k(sub, "opt")
    st = store.get_json(key) or {}
    st["stop"] = True
    store.put_json(key, st)
    j = jobs.status(sub, "qqqiopt")
    if j.get("status") != "running" or j.get("at", "") < iso(now_ny() - timedelta(minutes=20)):
        jobs.set_status(sub, "qqqiopt", status="done", msg="Optimizer stopped.")
        st.update(stop=False, running=False)
        store.put_json(key, st)
    return {"ok": True}


def view(sub):
    import jobs
    st = store.get_json(_k(sub, "run")) or {}
    o = store.get_json(_k(sub, "opt")) or {}
    j, oj = jobs.status(sub, "qqqi"), jobs.status(sub, "qqqiopt")
    for x in (j, oj):
        if x.get("status") == "running" and x.get("at", "") < iso(now_ny() - timedelta(minutes=20)):
            x["stale"] = True
    opt = {"board": (o.get("board") or [])[:50], "tried": len(o.get("tried") or []), "by": o.get("by") or "sharpe", "ddMax": o.get("ddMax") or 0.25, "split": o.get("split"),
           "cfg": o.get("cfg"), "keys": o.get("keys") or [], "job": oj, "at": o.get("at")} if o else {"job": oj}
    return {"cfg": clean(st.get("cfg")), "res": store.get_json(_k(sub, "res")), "job": j, "opt": opt, "default": DEFAULT, "space": SPACE}
