"""IV crush on the S&P 500: sell out-of-the-money puts when a stock's IV rank is high, buy them back at 50% of the
credit. Data: Unusual Whales (the user's token; history from 2022).

Universe: the current S&P 500 (FMP sp500-constituent), saved when the IV history is downloaded.

Data:
  - IV rank: GET /api/stock/{T}/iv-rank?date=<end>&timespan=1y (date, close, iv_rank_1y, volatility), a year per call
    walking back to 2022, per stock, kept
    in store ivc/uw/<T> (job "ivcdata", ~500 calls).
  - The puts, fetched by the backtest when it needs them (cached, so a second run is fast): the contracts listed on the
    entry day (GET /api/stock/{T}/option-contracts?date=…&option_type=put, via optreal.chain_on), then each candidate
    contract's daily history (GET /api/option-contract/{OCC}/historic: NBBO bid / ask, last, implied volatility).

Rules (per stock, one put at a time on a stock):
  - Volume: the stock's average daily volume over the `volLen` sessions before the day >= minVol million shares
    (Alpaca daily bars; 0 = off).
  - Trend (option, maLen > 0): the `maLen`-day daily moving average (SMA or EMA, FMP closes): with maAbove the day's
    close above it, with maRise the average rising (higher than maRiseDays sessions before); either or both.
  - Newer stocks out: listed (FMP ipoDate) at least minAge years before the day (0 = off).
  - Entry: IV rank (Unusual Whales, 1 year) >= `rank` → the expiry nearest `dte` days (within dteMin-dteMax); the strike
    for the target `delta` from the stock's IV (Black-Scholes), then of the 3 listed strikes nearest it, the one whose
    delta that day (its own IV) is nearest the target (within 0.10), premium >= minPx. Sold at the day's NBBO bid
    (no NBBO: last - slip).
  - Exit, checked on each daily row of the contract: the NBBO ask (no NBBO: last + slip) <= (1 - take) x the credit →
    bought back there; loss >= stop x the credit (0 = off); `manage` days to expiry (0 = hold); else it expires (strike
    - the stock's close, or 0). A day the contract has no row is skipped.
  - Roll (option): from `rollDte` days to expiry, when the put is tested (its delta >= rollDelta), buy it back and sell
    a put of a later expiry (nearest `dte`, within dteMin-dteMax), only for a net credit >= rollMin a share: rollMode
    "out" = in time at the same strike, "down" = also down to a lower strike, "both" = the same strike or lower (the
    lowest that gives the credit); at most rollMax rolls. No
    credit roll: closed. Take profit / stop then measured on the net credit received over all the legs.
  - Commission `comm` a contract each side (none when it expires worthless).
Portfolio: at most `maxPos` puts open; the day's candidates taken in IV-rank order while there's room. Each position:
`n` contracts = (equity x alloc / maxPos) / collateral; skipped when credit x 100 x n < minCredit dollars (0 = off). Collateral (cash-secured: strike x 100; margin: Reg T ≈ max(20% of the price
- the OTM amount, 10% of the strike) x 100); fewer than 1: skipped. Equity marked to market every day (mid)."""
import math
import time
from datetime import date, timedelta
from statistics import NormalDist

import store
from util import BadRequest, iso, now_ny

START = "2022-01-01"
DEFAULT = {"rank": 30.0, "dte": 45, "dteMin": 30, "dteMax": 60, "delta": 0.20, "take": 0.50, "manage": 21, "stop": 0.0,
           "maxPos": 20, "minPx": 0.20, "slip": 0.03, "comm": 0.65, "acct": 500000.0, "alloc": 1.0, "coll": "cash", "split": 0.6,
           "from": "2022-03-01", "fill": "nbbo", "roll": 0, "rollDte": 21, "rollDelta": 0.40, "rollMin": 0.10, "rollMax": 3, "rollMode": "both", "minVol": 2.0, "volLen": 20, "maLen": 0, "maType": "sma", "maAbove": 1, "maRise": 0, "maRiseDays": 5, "minAge": 2.0, "minCredit": 100.0}
RATES = {2021: .0005, 2022: .0202, 2023: .0507, 2024: .0497, 2025: .0420, 2026: .0370, 2027: .0350}


def clean(cfg):
    c = {**DEFAULT, **{k: v for k, v in (cfg or {}).items() if k in DEFAULT}}
    for k, lo, hi in (("rank", 0, 100), ("dte", 7, 88), ("dteMin", 1, 85), ("dteMax", 7, 88), ("delta", 0.03, 0.5),
                      ("take", 0.1, 0.95), ("manage", 0, 60), ("stop", 0, 10), ("maxPos", 1, 200), ("minPx", 0.01, 5), ("slip", 0, 1),
                      ("comm", 0, 5), ("acct", 1000, 1e9), ("alloc", 0.05, 5), ("split", 0.3, 0.9),
                      ("roll", 0, 1), ("minVol", 0, 1000), ("volLen", 5, 252), ("maLen", 0, 400), ("maAbove", 0, 1), ("maRise", 0, 1), ("maRiseDays", 1, 60), ("minAge", 0, 30), ("minCredit", 0, 100000), ("rollDte", 1, 60), ("rollDelta", 0.1, 0.9), ("rollMin", 0, 5), ("rollMax", 1, 10)):
        try:
            c[k] = max(lo, min(hi, float(c[k])))
        except (TypeError, ValueError):
            c[k] = DEFAULT[k]
    for k in ("dte", "dteMin", "dteMax", "manage", "maxPos", "roll", "rollDte", "rollMax", "volLen", "maLen", "maAbove", "maRise", "maRiseDays"):
        c[k] = int(c[k])
    c["coll"] = "margin" if c["coll"] == "margin" else "cash"
    c["fill"] = "mid" if c["fill"] == "mid" else "nbbo"
    c["rollMode"] = c["rollMode"] if c["rollMode"] in ("out", "down", "both") else "both"
    c["maType"] = "ema" if c["maType"] == "ema" else "sma"
    f = str(c["from"])[:10]
    c["from"] = f if len(f) == 10 and f >= START else DEFAULT["from"]
    return c


# ---------------------------------------------------------------- Black-Scholes

def _ncdf(x):
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def bs(S, K, T, v, r, call):
    if T <= 0 or v <= 0:
        return max(0.0, (S - K) if call else (K - S))
    sq = v * math.sqrt(T)
    d1 = (math.log(S / K) + (r + v * v / 2) * T) / sq
    d2 = d1 - sq
    if call:
        return S * _ncdf(d1) - K * math.exp(-r * T) * _ncdf(d2)
    return K * math.exp(-r * T) * _ncdf(-d2) - S * _ncdf(-d1)


def put_delta(S, K, T, v, r):
    if T <= 0 or v <= 0:
        return -1.0 if K > S else 0.0
    d1 = (math.log(S / K) + (r + v * v / 2) * T) / (v * math.sqrt(T))
    return _ncdf(d1) - 1


def strike_for(S, T, v, r, delta):
    """The strike of a put with delta -`delta`."""
    d1 = NormalDist().inv_cdf(1 - delta)
    return S * math.exp(-d1 * v * math.sqrt(T) + (r + v * v / 2) * T)


def rate(day):
    return RATES.get(int(day[:4]), 0.03)


def _n(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def uw_sym(sym):
    return sym.replace("-", ".")


# ---------------------------------------------------------------- the universe and the IV history

def universe(sub=None, refresh=False):
    u = store.get_json("ivc/uni")
    if (refresh or not u) and sub:
        import fmp
        syms = sorted(set(fmp.sp500(sub, 0)["current"]))
        if not syms:
            raise BadRequest("FMP returned no S&P 500 list (connect FMP on the Data page).")
        u = {"syms": syms, "at": iso(now_ny())}
        store.put_json("ivc/uni", u)
    return u or {"syms": [], "at": None}


def _ixd():
    return store.get_json("ivc/uwix") or {"s": {}}


def status():
    ix, u = _ixd(), universe()
    have = [ix["s"][s] for s in u["syms"] if s in ix["s"]]
    return {"syms": len(u["syms"]), "uniAt": u["at"], "have": len(have), "first": min((h["first"] for h in have if h.get("first")), default=None),
            "last": max((h["last"] for h in have if h.get("last")), default=None), "at": ix.get("at"), "way": ix.get("way"), "ways": ix.get("ways")}


IV_WAYS = ("date+1y", "start", "date", "1y")


def iv_series(tok, sym, way="date+1y"):
    """[[date, close, IV rank 0-100, IV or None], ...] from 2022 (Unusual Whales iv-rank). `way`: how the history is asked
    for: "date+1y" a year up to `date` per call, walking back; "start" timespan=2022-01-01 in one call; "date" the
    default span up to `date` per call, walking back; "1y" the last year in one call."""
    import uwhales
    rows = {}

    def take(r):
        for x in (r.get("data") if isinstance(r, dict) else r) or []:
            if not isinstance(x, dict):
                continue
            d = str(x.get("date") or "")[:10]
            rk, c = _n(x.get("iv_rank_1y")), _n(x.get("close"))
            if d and rk is not None and c:
                rows[d] = [d, c, rk, _n(x.get("volatility") or x.get("iv") or x.get("implied_volatility"))]
    path = f"stock/{uw_sym(sym)}/iv-rank"
    if way in ("start", "1y"):
        take(uwhales._get_retry(tok, path, {"timespan": START if way == "start" else "1y"}))
    else:
        d = now_ny().date()
        miss = 0
        for _ in range(80):
            n0 = len(rows)
            try:
                take(uwhales._get_retry(tok, path, {"date": d.isoformat(), **({"timespan": "1y"} if way == "date+1y" else {})}))
            except BadRequest:                          # not a trading day / nothing that day: a day earlier
                miss += 1
                if miss > 4:
                    break
                d -= timedelta(days=1)
                continue
            if len(rows) == n0 or min(rows) <= START:
                break
            d = date.fromisoformat(min(rows)) - timedelta(days=1)
    out = sorted(rows.values())
    if out and max(r[2] for r in out) <= 1.5:          # a 0-1 scale
        for r in out:
            r[2] = round(r[2] * 100, 2)
    return out


def best_way(tok, sym="AAPL"):
    """Each way of asking on one stock: the one reaching furthest back (then the most days). ({way: (first, n)}, best)."""
    seen = {}
    for w in IV_WAYS:
        try:
            r = iv_series(tok, sym, w)
        except Exception as e:
            print("ivcrush way", w, e)
            r = []
        seen[w] = (r[0][0] if r else None, len(r))
        if r and r[0][0] <= "2022-02-01":
            break
    ok = [w for w in seen if seen[w][0]]
    best = min(ok, key=lambda w: (seen[w][0], -seen[w][1])) if ok else IV_WAYS[0]
    return seen, best


def download(sub, p, prog, deadline):
    """The job: the universe, then every stock's IV rank history. Params to carry on with, or None when done."""
    import uwhales
    tok = uwhales.token(sub)
    syms = universe(sub, refresh=not p.get("uni"))["syms"]
    p = {**p, "uni": True}
    done = set(p.get("done") or [])
    ix = _ixd()
    if not p.get("way"):
        prog("IV rank history: finding how far back Unusual Whales goes…")
        seen, way = best_way(tok, "AAPL" if "AAPL" in syms else syms[0])
        p["way"] = way
        ix["way"], ix["ways"] = way, {k: list(v) for k, v in seen.items()}
        store.put_json("ivc/uwix", ix)
    for k, s in enumerate(syms):
        if s in done:
            continue
        if time.time() > deadline:
            store.put_json("ivc/uwix", ix)
            return {**p, "done": sorted(done)}
        prog(f"IV rank history {len(done) + 1} / {len(syms)}: {s}")
        try:
            rows = iv_series(tok, s, p["way"])
        except Exception as e:                         # a ticker Unusual Whales doesn't know: noted, go on
            print("ivcrush iv", s, e)
            rows = []
        store.put_json(f"ivc/uw/{s}", rows)
        ix["s"][s] = {"n": len(rows), "first": rows[0][0] if rows else None, "last": rows[-1][0] if rows else None}
        done.add(s)
        if len(done) % 25 == 0:
            ix["at"] = iso(now_ny())
            store.put_json("ivc/uwix", ix)
    ix["at"] = iso(now_ny())
    store.put_json("ivc/uwix", ix)
    return None


# ---------------------------------------------------------------- one stock

def _px(row, side, c):
    """What we get selling (side "bid") / pay buying back ("ask") on a daily row; None without a usable price."""
    b, a, last = row.get("nbbo_bid"), row.get("nbbo_ask"), row.get("last_price")
    if b and a and a >= b > 0:
        if c["fill"] == "mid":
            m = (a + b) / 2
            return m - c["slip"] if side == "bid" else m + c["slip"]
        return b if side == "bid" else a
    if last and last > 0:
        return last - c["slip"] if side == "bid" else last + c["slip"]
    return None


def _mid(row):
    b, a, last = row.get("nbbo_bid"), row.get("nbbo_ask"), row.get("last_price")
    return (a + b) / 2 if b and a and a >= b else last


import threading
_TL = threading.local()
WORKERS = 8                                            # stocks downloaded / simulated at once


class _Memo:
    """One stock's chains / contract histories, per thread (each worker thread handles one stock at a time)."""
    def _d(self):
        if not hasattr(_TL, "m"):
            _TL.m = {}
        return _TL.m

    def get(self, k, default=None):
        return self._d().get(k, default)

    def __contains__(self, k):
        return k in self._d()

    def __getitem__(self, k):
        return self._d()[k]

    def __setitem__(self, k, v):
        self._d()[k] = v

    def clear(self):
        self._d().clear()


_MEMO = _Memo()


# ---------------------------------------------------------------- the option database: one file per stock
# ivc/db/<SYM>: {"c": {day: [[occ, expiry, strike, oi], ...]}, "h": {occ: {date: [bid, ask, last, iv]}}, "f": {occ: the
# stock's last day when fetched}} — every chain
# and contract history this strategy has used for the stock. Loaded once per stock, written back only when something
# was added. Unusual Whales is asked only for what it doesn't hold: a chain never seen, a contract never seen, or a live
# contract whose last day is before the stock's last day (new days to add). Older per-contract caches (optreal) are
# read first, so nothing already downloaded is downloaded again.
F_ = ("nbbo_bid", "nbbo_ask", "last_price", "implied_volatility")


def db_open(sym, rows):
    d = store.get_json(f"ivc/db/{root_of(sym)}") or {}
    _MEMO["db"] = {"c": d.get("c") or {}, "h": d.get("h") or {}, "f": d.get("f") or {}}
    _MEMO["dirty"] = False
    _MEMO["lastday"] = rows[-1][0] if rows else ""


def db_close(sym):
    if _MEMO.get("dirty"):
        store.put_json(f"ivc/db/{root_of(sym)}", _MEMO["db"])
    _MEMO["dirty"] = False


def root_of(sym):
    return "".join(ch for ch in sym.upper() if ch.isalnum())


def _chain(tok, sym, day, dte):
    """The puts listed, from the chain of the first trading day of `day`'s week (one download a week per stock, whatever
    the settings: the listed expiries / strikes barely change within a week; never a later day, so no look-ahead)."""
    import optreal
    wk = date.fromisoformat(day).isocalendar()[:2]
    a = (_MEMO.get(("w", sym)) or {}).get(wk, day)
    if a > day:
        a = day
    k = ("c", sym, a)
    if k not in _MEMO:
        db = _MEMO.get("db")
        if db is not None and a in db["c"]:
            _MEMO[k] = [tuple(x) for x in db["c"][a]]
        else:
            _MEMO[k] = optreal.chain_on(tok, sym, a, False, 42)
            if db is not None:
                db["c"][a] = [list(x) for x in _MEMO[k]]
                _MEMO["dirty"] = True
    return _MEMO[k]


def stock_daily(sub, sym, lastday):
    """({date: shares traded, all US exchanges}, {date: close}) of the stock: FMP daily bars (historical-price-eod/full,
    from 2022 so a 200-day average is ready when the IV history starts); Alpaca only when FMP fails and the Alpaca feed
    is SIP (IEX counts only its own trades). Kept in ivc/px/<SYM>; fetched again only when the stock has a newer day."""
    key = f"ivc/px/{root_of(sym)}"
    have = store.get_json(key) or {}
    v, cl = have.get("v") or {}, have.get("c") or {}
    if v and have.get("h") is not None and (max(v) >= lastday or have.get("asked", "") >= lastday):
        return v, cl
    src, hi, lo = None, {}, {}
    try:
        import fmp
        raw = fmp._get(fmp._key(sub), "historical-price-eod/full", {"symbol": sym, "from": "2022-01-01"}) or []
        raw = raw if isinstance(raw, list) else (raw.get("historical") or [])
        v = {str(r["date"])[:10]: float(r["volume"]) for r in raw if r.get("date") and r.get("volume") is not None}
        cl = {str(r["date"])[:10]: float(r["close"]) for r in raw if r.get("date") and r.get("close")}
        hi = {str(r["date"])[:10]: float(r["high"]) for r in raw if r.get("date") and r.get("high")}
        lo = {str(r["date"])[:10]: float(r["low"]) for r in raw if r.get("date") and r.get("low")}
        src = "FMP"
    except Exception as e:
        print("ivcrush daily fmp", sym, e)
    if not v:
        try:
            import alpaca
            if alpaca.status(sub).get("feed") == "sip":
                rows = alpaca.daily_range(sub, sym, "2022-01-01")
                v, cl = {r[0]: float(r[5]) for r in rows}, {r[0]: float(r[4]) for r in rows}
                hi, lo = {r[0]: float(r[2]) for r in rows}, {r[0]: float(r[3]) for r in rows}
                src = "Alpaca SIP"
        except Exception as e:
            print("ivcrush daily alpaca", sym, e)
    store.put_json(key, {"v": v, "c": cl, "h": hi, "l": lo, "asked": lastday, "src": src})
    return v, cl


def stock_hilo(sym):
    """({date: high}, {date: low}) as kept by stock_daily (call it first)."""
    have = store.get_json(f"ivc/px/{root_of(sym)}") or {}
    return have.get("h") or {}, have.get("l") or {}


def stock_volume(sub, sym, lastday):
    return stock_daily(sub, sym, lastday)[0]


def listed_since(sub, sym):
    """The stock's first trading day (FMP profile ipoDate; spin-offs: their own listing), kept in ivc/ipo/<SYM>.
    None: unknown (then not filtered)."""
    key = f"ivc/ipo/{root_of(sym)}"
    have = store.get_json(key)
    if have is not None:
        return have.get("d")
    d = None
    try:
        import fmp
        raw = fmp._get(fmp._key(sub), "profile", {"symbol": sym}) or []
        p = raw[0] if isinstance(raw, list) and raw else (raw if isinstance(raw, dict) else {})
        d = str(p.get("ipoDate") or "")[:10] or None
    except Exception as e:
        print("ivcrush ipo", sym, e)
        return None                                     # not kept: asked again next time
    store.put_json(key, {"d": d})
    return d


def moving_avg(close, n, kind="sma"):
    """{date: the n-day simple / exponential average of the close, that day included}."""
    out, ds = {}, sorted(close)
    if kind == "ema":
        k, e = 2 / (n + 1), None
        for i, d in enumerate(ds):
            e = close[d] if e is None else e + k * (close[d] - e)
            if i >= n - 1:
                out[d] = e
        return out
    run = 0.0
    for i, d in enumerate(ds):
        run += close[d]
        if i >= n:
            run -= close[ds[i - n]]
        if i >= n - 1:
            out[d] = run / n
    return out


def avg_volume(vol, n):
    """{date: average shares a day over the `n` sessions before it} (that day excluded: known at the entry)."""
    out, ds = {}, sorted(vol)
    run = 0.0
    for i, d in enumerate(ds):
        if i >= n:
            out[d] = run / n
            run -= vol[ds[i - n]]
        run += vol[d]
    if len(ds) >= n:                                    # the day after the last one known
        out["~next"] = run / n
    return out


def _weeks(sym, rows):
    w = {}
    for r in rows:
        w.setdefault(date.fromisoformat(r[0]).isocalendar()[:2], r[0])
    _MEMO[("w", sym)] = w


def _hist(tok, occ):
    import optreal
    import uwhales
    k = ("h", occ)
    if k in _MEMO:
        return _MEMO[k]
    db = _MEMO.get("db")
    got = db["h"].get(occ) if db is not None else None
    if got is not None:
        seen = db["f"].get(occ, "")                     # the stock's last day when it was fetched
        if uwhales._occ(occ)[0] < seen or seen >= (_MEMO.get("lastday") or ""):    # expired then, or no newer day since
            _MEMO[k] = {d: dict(zip(F_, v)) for d, v in got.items()}
            return _MEMO[k]
    h = optreal.history(tok, occ)                       # its own cache first, Unusual Whales only when needed
    if db is not None:
        db["h"][occ] = {d: [r.get(f) for f in F_] for d, r in h.items()}
        db["f"][occ] = _MEMO.get("lastday") or ""
        _MEMO["dirty"] = True
    _MEMO[k] = h
    return h


CALLS = [0]


def _count_calls():
    """Count the Unusual Whales requests made from here (what isn't in the cache yet)."""
    import uwhales
    if getattr(uwhales._get_retry, "counted", False):
        return
    f = uwhales._get_retry

    def g(*a, **k):
        CALLS[0] += 1                                   # approximate across threads: a progress figure only
        return f(*a, **k)
    g.counted = True
    uwhales._get_retry = g


def _entry(tok, sym, day, S, iv, c):
    """(occ, expiry, strike, credit, delta, its IV, history) of the put to sell on `day`, or None."""
    ch = [x for x in _chain(tok, sym, day, c["dte"]) if x[2] < S]
    d0 = date.fromisoformat(day)
    exps = sorted({x[1] for x in ch if c["dteMin"] <= (date.fromisoformat(x[1]) - d0).days <= c["dteMax"]},
                  key=lambda e: abs((date.fromisoformat(e) - d0).days - c["dte"]))
    if not exps:
        return None
    ex = exps[0]
    T = (date.fromisoformat(ex) - d0).days / 365
    k0 = strike_for(S, T, iv or 0.35, rate(day), c["delta"])
    near = sorted((x for x in ch if x[1] == ex), key=lambda x: abs(x[2] - k0))[:3]
    best = None
    for occ, _, k, _ in near:
        h = _hist(tok, occ)
        row = h.get(day)
        if not row:
            continue
        credit = _px(row, "bid", c)
        v = row.get("implied_volatility")
        if not credit or credit < c["minPx"] or not v:
            continue
        dl = abs(put_delta(S, k, T, v, rate(day)))
        if best is None or abs(dl - c["delta"]) < abs(best[4] - c["delta"]):
            best = (occ, ex, k, round(credit, 3), round(dl, 3), v, h)
        if abs(best[4] - c["delta"]) <= 0.03:           # close enough: no need to download the next strikes
            break
    if best and abs(best[4] - c["delta"]) <= 0.10:
        return best
    return None


def _coll(c, S, K, credit):
    if c["coll"] == "cash":
        return K * 100
    return (max(0.2 * S - max(0.0, S - K), 0.1 * K) + credit) * 100


def _tested(S, K, T, row, day, c):
    """The put is "tested": its delta (its own IV that day) >= rollDelta; without an IV, the price within 2% of the strike."""
    v = row.get("implied_volatility") if row else None
    if v:
        return abs(put_delta(S, K, T, v, rate(day))) >= c["rollDelta"]
    return S <= K * 1.02


def _roll(tok, sym, day, S, pos, cost, c):
    """Roll to a later expiry (nearest `dte` within dteMin-dteMax) for a net credit of at least rollMin a share. rollMode
    "out": the same strike; "down": a lower strike (the lowest of the 4 listed below that gives the credit); "both":
    the same strike or one of the 3 below (the lowest that gives the credit). The expiry nearest `dte` is tried first,
    then the next 2 in the window.
    (occ, expiry, strike, credit, IV, history); None: priced, but no roll gives the credit; "nodata": no price for any
    candidate that day (then the put is held and the roll tried again the next day)."""
    d0 = date.fromisoformat(day)
    ch = [x for x in _chain(tok, sym, day, c["dte"]) if x[1] > pos["exp"] and x[2] <= pos["K"]]
    exps = sorted({x[1] for x in ch if c["dteMin"] <= (date.fromisoformat(x[1]) - d0).days <= c["dteMax"]},
                  key=lambda e: abs((date.fromisoformat(e) - d0).days - c["dte"]))
    if not exps:
        return "nodata"
    priced = False
    for ex in exps[:3]:                                 # the expiry nearest the target first, then the next ones
        ks = sorted((x for x in ch if x[1] == ex), key=lambda x: -x[2])
        if c["rollMode"] == "out":                      # in time only: the same strike
            ks = [x for x in ks if x[2] == pos["K"]]
        elif c["rollMode"] == "down":                   # down in price: a lower strike (the 4 listed below)
            ks = [x for x in ks if x[2] < pos["K"]][:4]
        else:                                           # either: the same strike or one of the 3 below
            ks = ks[:4]
        for occ, _, k, _ in sorted(ks, key=lambda x: x[2]):
            h = _hist(tok, occ)
            row = h.get(day)
            if not row:
                continue
            bid = _px(row, "bid", c)
            if bid is None:
                continue
            priced = True
            if bid - cost >= c["rollMin"]:
                return occ, ex, k, round(bid, 3), row.get("implied_volatility"), h
    return None if priced else "nodata"


def sim_symbol(tok, sym, rows, c, cal):
    """Candidate trades of one stock: entry / exit (rolls included), the P&L of one contract and its daily marks
    (indexed on the calendar `cal` ({day: i}), from the day after entry) in the form the portfolio uses: first credit -
    mark = the position's value so far (net credit received - the open put's mid)."""
    out, pos = [], None
    close = {r[0]: r[1] for r in rows}
    if ("w", sym) not in _MEMO:
        _weeks(sym, rows)
    av = avg_volume(_MEMO.get("vol") or {}, c["volLen"]) if c["minVol"] > 0 else {}
    vlast = max((k for k in av if k != "~next"), default="")
    vmin = c["minVol"] * 1e6
    cl = _MEMO.get("close") or {}
    ma = moving_avg(cl, c["maLen"], c["maType"]) if c["maLen"] > 0 else {}
    malast = max(ma, default="")

    mad = sorted(ma)
    mai = {d: i for i, d in enumerate(mad)}
    ipo = _MEMO.get("ipo")
    age_ok = lambda day: not c["minAge"] or not ipo or (date.fromisoformat(day) - date.fromisoformat(ipo)).days >= c["minAge"] * 365.25

    def above_ma(day, S):
        """The day's close above its daily moving average (FMP closes; after FMP's last day: today's price vs the last
        average), and with maRise: the average higher than maRiseDays sessions before (rising)."""
        if c["maLen"] <= 0 or not (c["maAbove"] or c["maRise"]):
            return True
        if day in ma and day in cl:
            d, ok = day, cl[day] > ma[day]
        elif day > malast and malast != "":
            d, ok = malast, S > ma[malast]
        else:
            return False
        if not c["maAbove"]:                            # direction only
            ok = True
        if ok and c["maRise"]:
            i = mai[d] - c["maRiseDays"]
            ok = i >= 0 and ma[d] > ma[mad[i]]
        return ok
    for day, S, rk, iv in rows:
        if day not in cal or day < c["from"]:
            continue
        ci = cal[day]
        if pos:
            dte = (date.fromisoformat(pos["exp"]) - date.fromisoformat(day)).days
            row = pos["h"].get(day)
            why, px = None, None
            if dte <= 0:
                why, px = "expired", max(0.0, pos["K"] - (close.get(pos["exp"]) or S))
            elif row:
                ask = _px(row, "ask", c)
                m = _mid(row)
                if m is not None:
                    pos["last"] = m
                if ask is not None and ask <= pos["net"] * (1 - c["take"]):
                    why, px = "take", ask
                elif ask is not None and c["stop"] > 0 and ask >= pos["net"] * (1 + c["stop"]):
                    why, px = "stop", ask
                elif ask is not None and c["roll"] and dte <= c["rollDte"] and _tested(S, pos["K"], dte / 365, row, day, c):
                    r = _roll(tok, sym, day, S, pos, ask, c) if len(pos["legs"]) <= c["rollMax"] else None
                    if r == "nodata":                   # no price for the new put that day: hold, try again tomorrow
                        pass
                    elif r:
                        occ, ex, k, bid, v, h = r
                        pos["legs"].append({"day": day, "occ": occ, "exp": ex, "K": k, "credit": bid, "debit": round(ask, 3)})
                        pos.update(occ=occ, exp=ex, K=k, h=h, net=round(pos["net"] - ask + bid, 3), fees=pos["fees"] + 2 * c["comm"],
                                   last=(_mid(h.get(day) or {}) or bid))
                    else:
                        why, px = ("tested: no credit roll" if len(pos["legs"]) <= c["rollMax"] else "tested: max rolls"), ask
                elif ask is not None and c["manage"] > 0 and dte <= c["manage"]:
                    why, px = "manage", ask
            while len(pos["marks"]) < ci - pos["i"] - 1:
                pos["marks"].append(pos["marks"][-1] if pos["marks"] else pos["credit"])
            adj = pos["credit"] - pos["net"]
            if why:
                fee = pos["fees"] + (c["comm"] if (why != "expired" or px > 0) else 0.0)
                pnl = (pos["net"] - px) * 100 - fee
                pos["marks"].append(px + adj)
                out.append({"sym": sym, "in": pos["in"], "out": day, "exp": pos["legs"][0]["exp"], "K": pos["legs"][0]["K"], "S": pos["S"],
                            "occ": pos["legs"][0]["occ"], "credit": pos["credit"], "net": pos["net"], "exitPx": round(px, 2), "why": why,
                            "pnl": round(pnl, 2), "rank": pos["rank"], "iv0": pos["iv0"], "delta": pos["delta"], "coll": pos["coll"],
                            "rolls": len(pos["legs"]) - 1, "legs": pos["legs"], "K2": pos["K"], "exp2": pos["exp"], "be": round(pos["K"] - pos["net"], 2), "i": pos["i"], "j": ci, "marks": [round(x, 3) for x in pos["marks"]]})
                pos = None
            else:
                pos["marks"].append(pos["last"] + adj)
                continue
        if pos is None and rk >= c["rank"] and (vmin <= 0 or ((av.get(day) if day <= vlast else av.get("~next")) or 0) >= vmin) and above_ma(day, S) and age_ok(day):
            e = _entry(tok, sym, day, S, iv, c)
            if e:
                occ, ex, k, credit, dl, v, h = e
                pos = {"occ": occ, "in": day, "exp": ex, "K": k, "S": S, "credit": credit, "net": credit, "fees": c["comm"], "iv0": round(v, 4),
                       "rank": round(rk, 1), "delta": dl, "coll": round(_coll(c, S, k, credit), 2), "i": ci, "marks": [], "last": credit, "h": h,
                       "legs": [{"day": day, "occ": occ, "exp": ex, "K": k, "credit": credit, "debit": None}]}
    if pos and pos["i"] < len(cal) - 1:                 # still open on the last day: kept as an open position
        last = rows[-1][0]
        while len(pos["marks"]) < len(cal) - pos["i"] - 1:
            pos["marks"].append(pos["marks"][-1] if pos["marks"] else pos["credit"])
        dte = (date.fromisoformat(pos["exp"]) - date.fromisoformat(last)).days
        out.append({"sym": sym, "in": pos["in"], "out": None, "open": True, "asOf": last, "exp": pos["legs"][0]["exp"], "K": pos["legs"][0]["K"],
                    "S": pos["S"], "S1": rows[-1][1], "occ": pos["occ"], "credit": pos["credit"], "net": pos["net"], "mark": round(pos["last"], 3),
                    "dte": dte, "why": "open", "pnl": round((pos["net"] - pos["last"]) * 100 - pos["fees"] - c["comm"], 2), "rank": pos["rank"],
                    "iv0": pos["iv0"], "delta": pos["delta"], "coll": pos["coll"], "rolls": len(pos["legs"]) - 1, "legs": pos["legs"],
                    "K2": pos["K"], "exp2": pos["exp"], "be": round(pos["K"] - pos["net"], 2), "i": pos["i"], "j": 10 ** 9,
                    "marks": [round(x, 3) for x in pos["marks"]]})
    return out


# ---------------------------------------------------------------- portfolio and stats

def portfolio(cands, days, c):
    """Candidates -> accepted trades and the daily equity: the day's candidates in IV-rank order while there's room."""
    by_in = {}
    for t in cands:
        by_in.setdefault(t["i"], []).append(t)
    eq = c["acct"]
    open_, done, curve = [], [], []
    for i, day in enumerate(days):
        keep = []
        for t, n in open_:
            if t["j"] == i:
                eq += t["pnl"] * n
                done.append({**{k: v for k, v in t.items() if k not in ("marks", "i", "j")}, "n": n, "pnl": round(t["pnl"] * n, 2),
                             "ret": round(t["pnl"] / t["coll"], 5), "days": (date.fromisoformat(t["out"]) - date.fromisoformat(t["in"])).days})
            else:
                keep.append((t, n))
        open_ = keep
        held = {t["sym"] for t, _ in open_}
        for t in sorted(by_in.get(i, []), key=lambda t: -t["rank"]):
            if len(open_) >= c["maxPos"]:
                break
            if t["sym"] in held:
                continue
            n = int(max(0.0, eq) * c["alloc"] / c["maxPos"] // t["coll"])
            if n >= 1 and t["credit"] * 100 * n >= c["minCredit"]:      # the position's credit at least minCredit dollars
                open_.append((t, n))
                held.add(t["sym"])
        mtm = 0.0
        for t, n in open_:
            k = i - t["i"] - 1
            m = t["marks"][k] if 0 <= k < len(t["marks"]) else t["credit"]
            mtm += (t["credit"] - m) * 100 * n
        curve.append([day, round(eq + mtm, 2), len(open_)])
    portfolio.open = [{**{k: v for k, v in t.items() if k not in ("marks", "i", "j")}, "n": n, "pnl": round(t["pnl"] * n, 2)}
                      for t, n in open_ if t.get("open")]
    return done, curve


def _stats(trades, curve, a=None, b=None):
    ts = [t for t in trades if (a is None or t["in"] >= a) and (b is None or t["in"] < b)]
    cv = [x for x in curve if (a is None or x[0] >= a) and (b is None or x[0] < b)]
    if not ts:
        return {"n": 0}
    pn = [t["pnl"] for t in ts]
    rs = [t["ret"] for t in ts]
    m = sum(rs) / len(rs)
    sd = math.sqrt(sum((x - m) ** 2 for x in rs) / (len(rs) - 1)) if len(rs) > 1 else 0
    out = {"n": len(ts), "win": round(sum(1 for x in pn if x > 0) / len(ts), 3), "pnl": round(sum(pn), 2), "avg": round(sum(pn) / len(ts), 2),
           "avgRet": round(m, 5), "t": round(m / (sd / math.sqrt(len(rs))), 2) if sd else None, "worst": round(min(pn), 2), "best": round(max(pn), 2),
           "days": round(sum(t["days"] for t in ts) / len(ts), 1), "why": {}}
    for t in ts:
        out["why"][t["why"]] = out["why"].get(t["why"], 0) + 1
    if len(cv) > 1 and cv[0][1] > 0:
        peak, mdd = cv[0][1], 0.0
        dr = []
        for k, (_, v, _) in enumerate(cv):
            peak = max(peak, v)
            mdd = min(mdd, v / peak - 1)
            if k and cv[k - 1][1] > 0:
                dr.append(v / cv[k - 1][1] - 1)
        tot = cv[-1][1] / cv[0][1] - 1
        yrs = max(0.25, (date.fromisoformat(cv[-1][0]) - date.fromisoformat(cv[0][0])).days / 365.25)
        mu = sum(dr) / len(dr) if dr else 0
        s2 = math.sqrt(sum((x - mu) ** 2 for x in dr) / (len(dr) - 1)) if len(dr) > 1 else 0
        out.update(total=round(tot, 4), cagr=round((1 + tot) ** (1 / yrs) - 1, 4) if tot > -1 else None, mdd=round(mdd, 4),
                   sharpe=round(mu / s2 * math.sqrt(252), 2) if s2 else None, avgOpen=round(sum(x[2] for x in cv) / len(cv), 1))
    return out


# ---------------------------------------------------------------- the backtest job

def run_job(sub, prog, deadline):
    """The backtest over every stock with IV history; partial candidates kept between invocations. True when done."""
    import uwhales
    tok = uwhales.token(sub)
    _count_calls()
    CALLS[0] = 0
    st = store.get_json(f"ivc/run/{sub}") or {}
    c = clean(st.get("cfg"))
    ix = _ixd()
    syms = [s for s in universe()["syms"] if (ix["s"].get(s) or {}).get("n")]
    if not syms:
        raise BadRequest("No IV history yet: download it first.")
    if not st.get("cal"):
        cal = set()
        for s in syms[:40]:
            cal |= {r[0] for r in store.get_json(f"ivc/uw/{s}") or []}
        st.update(cal=sorted(d for d in cal if d >= c["from"]), done=[], parts=0)
        store.put_json(f"ivc/run/{sub}", st)
    cal = st["cal"]
    ci = {d: i for i, d in enumerate(cal)}
    done = set(st["done"])
    part = {"f": [], "today": []}

    def one(s):
        rows = store.get_json(f"ivc/uw/{s}") or []
        _MEMO.clear()
        db_open(s, rows)
        if (c["minVol"] > 0 or c["maLen"] > 0) and rows:
            _MEMO["vol"], _MEMO["close"] = stock_daily(sub, s, rows[-1][0])
        if c["minAge"] > 0:
            _MEMO["ipo"] = listed_since(sub, s)
        try:
            f = sim_symbol(tok, s, rows, c, ci)
        except BadRequest as e:                         # a ticker without option data: go on
            print("ivcrush sim", s, e)
            f = []
        db_close(s)
        av = avg_volume(_MEMO.get("vol") or {}, c["volLen"]).get("~next") if c["minVol"] > 0 else None
        ok = rows and (c["minVol"] <= 0 or (av or 0) >= c["minVol"] * 1e6)
        if ok and c["maLen"] > 0:
            ma = moving_avg(_MEMO.get("close") or {}, c["maLen"], c["maType"])
            mk = sorted(ma)
            ok = bool(ma) and (not c["maAbove"] or rows[-1][1] > ma[mk[-1]]) and (not c["maRise"] or (len(mk) > c["maRiseDays"] and ma[mk[-1]] > ma[mk[-1 - c["maRiseDays"]]]))
        ipo = _MEMO.get("ipo")
        if ok and c["minAge"] and ipo:
            ok = (date.fromisoformat(rows[-1][0]) - date.fromisoformat(ipo)).days >= c["minAge"] * 365.25
        _MEMO.clear()
        return s, f, ({"sym": s, "day": rows[-1][0], "S": rows[-1][1], "rank": rows[-1][2], "iv": rows[-1][3], "vol": av} if ok else None)
    todo = [s for s in syms if s not in done]
    from concurrent.futures import ThreadPoolExecutor
    stopped = False
    with ThreadPoolExecutor(WORKERS) as ex:
        longest = 0.0
        for i in range(0, len(todo), WORKERS):
            if time.time() + longest * 1.3 > deadline:  # the next batch might not finish in this invocation
                break
            if (store.get_json(f"ivc/run/{sub}") or {}).get("stop"):
                stopped = True
                break
            t0 = time.time()
            batch = todo[i:i + WORKERS]
            prog(f"Backtest {len(done) + 1}–{len(done) + len(batch)} / {len(syms)}: {', '.join(batch)} · {CALLS[0]:,} option downloads in this pass (the rest from the cache)")
            for s, f, today in ex.map(one, batch):
                part["f"] += f
                if today:
                    part["today"].append(today)
                done.add(s)
            longest = max(longest, time.time() - t0)
    if stopped or (store.get_json(f"ivc/run/{sub}") or {}).get("stop"):     # stopped: the partial results are dropped
        for k in range(st.get("parts") or 0):
            store.delete(f"ivc/run/{sub}/p{k}")
        store.put_json(f"ivc/run/{sub}", {"cfg": c})
        return "stopped"
    store.put_json(f"ivc/run/{sub}/p{st['parts']}", part)
    st.update(done=sorted(done), parts=st["parts"] + 1)
    store.put_json(f"ivc/run/{sub}", st)
    if len(done) < len(syms):
        return False
    prog("Portfolio…")
    f, today = [], []
    for k in range(st["parts"]):
        p = store.get_json(f"ivc/run/{sub}/p{k}") or {}
        f += p.get("f") or []
        today += p.get("today") or []
        store.delete(f"ivc/run/{sub}/p{k}")
    store.put_json(f"ivc/res/{sub}", _result(c, cal, f, today, len(syms)))
    store.put_json(f"ivc/run/{sub}", {"cfg": c})
    return True


def _result(c, cal, f, today, nsym):
    trades, curve = portfolio(f, cal, c)
    opens = sorted(portfolio.open, key=lambda t: t["pnl"])
    f = [t for t in f if not t.get("open")]
    split = cal[int(len(cal) * c["split"])] if cal else None
    buckets = []
    edges = sorted({c["rank"], 50.0, 70.0, 90.0, 100.01})
    for lo, hi in zip(edges, edges[1:]):
        if lo < c["rank"]:
            continue
        ts = [dict(t, ret=t["pnl"] / t["coll"], days=(date.fromisoformat(t["out"]) - date.fromisoformat(t["in"])).days) for t in f if lo <= t["rank"] < hi]
        buckets.append({"range": f"{lo:g}–{min(hi, 100):g}", **_stats(ts, [])})
    bysym = {}
    for t in trades:
        g = bysym.setdefault(t["sym"], {"sym": t["sym"], "n": 0, "pnl": 0.0, "win": 0})
        g["n"] += 1
        g["pnl"] += t["pnl"]
        g["win"] += t["pnl"] > 0
    syms = sorted(bysym.values(), key=lambda g: g["pnl"])
    for g in syms:
        g["pnl"] = round(g["pnl"], 2)
    step = max(1, len(curve) // 1200)
    hot = sorted([x for x in today if x["rank"] >= c["rank"]], key=lambda x: -x["rank"])
    return {"cfg": c, "at": iso(now_ny()), "syms": nsym, "cands": len(f), "from": cal[0] if cal else None, "to": cal[-1] if cal else None, "split": split,
            "all": _stats(trades, curve), "train": _stats(trades, curve, None, split), "test": _stats(trades, curve, split),
            "byRank": buckets, "worstSyms": syms[:15], "bestSyms": syms[-15:][::-1],
            "curve": [x[:2] for x in curve[::step]], "trades": trades[-20000:], "nTrades": len(trades),
            "today": hot[:80], "todayN": len(hot), "open": opens}


# ---------------------------------------------------------------- the optimizer

DTE_WIN = {30: (21, 40), 45: (35, 60), 60: (45, 75)}
SPACE = {"rank": [20, 25, 30, 35, 40, 45, 50, 55, 60, 65, 70, 75, 80], "delta": [0.1, 0.15, 0.2, 0.25, 0.3, 0.35], "dte": [30, 45, 60],
         "take": [0.25, 0.4, 0.5, 0.6, 0.75], "manage": [0, 7, 14, 21], "stop": [0, 1, 1.5, 2, 3], "roll": [0, 1],
         "rollMode": ["both", "out", "down"], "rollDelta": [0.3, 0.4, 0.5], "rollDte": [7, 14, 21], "maxPos": [10, 20, 30],
         "minVol": [0, 1, 2, 5], "maLen": [0, 21, 55, 89, 200], "maType": ["sma", "ema"], "maAbove": [0, 1], "maRise": [0, 1],
         "minAge": [0, 1, 2, 3], "minCredit": [0, 50, 100, 200, 300]}
ROUND = 40                                             # settings per round (one pass over the stocks)


def _key(p):
    return "|".join(f"{k}={p[k]}" for k in sorted(p))


def _settings(c):
    p = {k: c[k] for k in SPACE}
    p["dteMin"], p["dteMax"] = DTE_WIN.get(p["dte"], (c["dteMin"], c["dteMax"]))
    return p


def propose(base, board, tried, n, rnd):
    """The next round: the current rules first, then changes of 1-2 settings of the best ones so far (2/3), the rest
    random; never one already tried."""
    out, keys = [], set(tried)

    def add(p):
        p = dict(p)
        p["dteMin"], p["dteMax"] = DTE_WIN[p["dte"]]
        k = _key(p)
        if k not in keys:
            keys.add(k)
            out.append(p)
    if not board:
        b = _settings(base)
        b["dte"] = min(SPACE["dte"], key=lambda x: abs(x - b["dte"]))
        for k in SPACE:
            if b[k] not in SPACE[k]:
                b[k] = min(SPACE[k], key=lambda x: abs(x - b[k])) if not isinstance(b[k], str) else SPACE[k][0]
        add(b)
    top = [x["p"] for x in board[:10]]
    for _ in range(n * 20):
        if len(out) >= n:
            break
        if top and len(out) < n * 2 // 3:
            p = dict(rnd.choice(top))
            for k in rnd.sample(list(SPACE), rnd.choice((1, 1, 2))):
                vals = SPACE[k]
                i = vals.index(p[k]) if p[k] in vals else rnd.randrange(len(vals))
                p[k] = vals[max(0, min(len(vals) - 1, i + rnd.choice((-1, 1))))] if not isinstance(vals[0], str) else rnd.choice(vals)
        else:
            p = {k: rnd.choice(v) for k, v in SPACE.items()}
        add(p)
    return out


def _light(cands, n, c):
    """The portfolio on closed trades only (fast): (accepted [(in, pnl, ret)], equity per day)."""
    by_in = {}
    for t in cands:
        by_in.setdefault(t[0], []).append(t)
    eq, open_, done, curve = c["acct"], [], [], []
    for i in range(n):
        keep = []
        for t, k in open_:
            if t[1] == i:
                eq += t[2] * k
                done.append((t[0], t[2] * k, t[2] / t[3]))
            else:
                keep.append((t, k))
        open_ = keep
        held = {t[5] for t, _ in open_}
        for t in sorted(by_in.get(i, []), key=lambda t: -t[4]):
            if len(open_) >= c["maxPos"]:
                break
            if t[5] in held:
                continue
            k = int(max(0.0, eq) * c["alloc"] / c["maxPos"] // t[3])
            if k >= 1 and (t[6] if len(t) > 6 else 1e9) * 100 * k >= c["minCredit"]:
                open_.append((t, k))
                held.add(t[5])
        curve.append(eq)
    return done, curve


def _ostats(done, curve, a, b, ndays):
    ts = [x for x in done if a <= x[0] < b]
    cv = curve[a:b]
    if len(cv) < 2 or not ts:
        return {"n": len(ts)}
    peak, mdd, dr = cv[0], 0.0, []
    for k, v in enumerate(cv):
        peak = max(peak, v)
        mdd = min(mdd, v / peak - 1 if peak > 0 else -1)
        if k and cv[k - 1] > 0:
            dr.append(v / cv[k - 1] - 1)
    mu = sum(dr) / len(dr)
    sd = math.sqrt(sum((x - mu) ** 2 for x in dr) / (len(dr) - 1)) if len(dr) > 1 else 0
    tot = cv[-1] / cv[0] - 1
    return {"n": len(ts), "win": round(sum(1 for x in ts if x[1] > 0) / len(ts), 3), "total": round(tot, 4),
            "cagr": round((1 + tot) ** (252 / len(cv)) - 1, 4) if tot > -1 else None, "mdd": round(mdd, 4),
            "sharpe": round(mu / sd * math.sqrt(252), 2) if sd else None, "avgRet": round(sum(x[2] for x in ts) / len(ts), 5)}


def _score(train):
    return train.get("sharpe") if train.get("n", 0) >= 30 and train.get("sharpe") is not None else None


def opt_job(sub, prog, deadline):
    """The optimizer, like Research's: round after round until stopped. A round = ROUND settings (see propose) on every
    stock (each stock's data loaded once for all of them), then each setting's portfolio; the board keeps the best by
    the train Sharpe (30+ train trades). Returns True when stopped."""
    import random
    import uwhales
    tok = uwhales.token(sub)
    _count_calls()
    CALLS[0] = 0
    key = f"ivc/opt/{sub}"
    st = store.get_json(key) or {}
    if st.get("stop"):
        st.update(running=False, stop=False, g=None)
        store.put_json(key, st)
        return True
    base = clean(st.get("cfg"))
    ix = _ixd()
    syms = [s for s in universe()["syms"] if (ix["s"].get(s) or {}).get("n")]
    if not syms:
        raise BadRequest("No IV history yet: download it first.")
    if not st.get("cal"):
        cal = set()
        for s in syms[:40]:
            cal |= {r[0] for r in store.get_json(f"ivc/uw/{s}") or []}
        st["cal"] = sorted(d for d in cal if d >= base["from"])
    cal = st["cal"]
    ci = {d: i for i, d in enumerate(cal)}
    if not st.get("g"):                                 # a new round
        rnd = random.Random()
        g = propose(base, st.get("board") or [], st.get("tried") or [], ROUND, rnd)
        st.update(g=g, done=[], parts=0, round=st.get("round", 0) + 1, t0=time.time())
        store.put_json(key, st)
    g = st["g"]
    done = set(st["done"])
    part = [[] for _ in g]
    best = (st.get("board") or [{}])[0].get("score")

    def one(s):
        rows = store.get_json(f"ivc/uw/{s}") or []
        _MEMO.clear()
        db_open(s, rows)
        if rows and any(p.get("minVol", base["minVol"]) > 0 or p.get("maLen", base["maLen"]) > 0 for p in g):
            _MEMO["vol"], _MEMO["close"] = stock_daily(sub, s, rows[-1][0])
        if any(p.get("minAge", base["minAge"]) > 0 for p in g):
            _MEMO["ipo"] = listed_since(sub, s)
        res = []
        for p in g:
            try:
                ts = sim_symbol(tok, s, rows, {**base, **p}, ci)
            except BadRequest as e:
                print("ivcrush opt", s, e)
                ts = []
            res.append([[t["i"], t["j"], t["pnl"], t["coll"], t["rank"], s, t["credit"]] for t in ts])          # open ones: j never reached
        db_close(s)
        _MEMO.clear()
        return s, res
    todo = [s for s in syms if s not in done]
    from concurrent.futures import ThreadPoolExecutor
    stopped = False
    with ThreadPoolExecutor(WORKERS) as ex:
        longest = 0.0
        for i in range(0, len(todo), WORKERS):
            if time.time() + longest * 1.3 > deadline:  # the next batch might not finish in this invocation
                break
            if (store.get_json(key) or {}).get("stop"):
                stopped = True
                break
            t0 = time.time()
            batch = todo[i:i + WORKERS]
            prog(f"Optimizer round {st['round']} · stocks {len(done) + 1}–{len(done) + len(batch)} / {len(syms)} · {len(g)} settings · "
                 f"{len(st.get('tried') or []):,} tried · best {best if best is not None else '—'} · {CALLS[0]:,} option downloads in this pass")
            for s, res in ex.map(one, batch):
                for k, ts in enumerate(res):
                    part[k] += ts
                done.add(s)
            longest = max(longest, time.time() - t0)
    store.put_json(f"{key}/p{st['parts']}", part)
    st.update(done=sorted(done), parts=st["parts"] + 1)
    cur = store.get_json(key) or {}
    if stopped or cur.get("stop"):                      # stopped mid-round: that round's settings are dropped
        for k in range(st["parts"]):
            store.delete(f"{key}/p{k}")
        st.update(running=False, stop=False, g=None, done=[], parts=0)
        store.put_json(key, st)
        return True
    store.put_json(key, st)
    if len(done) < len(syms):
        return False
    prog(f"Optimizer round {st['round']}: portfolios…")
    allc = [[] for _ in g]
    for k in range(st["parts"]):
        for i, x in enumerate(store.get_json(f"{key}/p{k}") or []):
            allc[i] += x
        store.delete(f"{key}/p{k}")
    n = len(cal)
    sp = int(n * base["split"])
    board = st.get("board") or []
    for p, cands in zip(g, allc):
        dn, cv = _light(cands, n, {**base, **p})
        tr = _ostats(dn, cv, 0, sp, n)
        board.append({"p": p, "score": _score(tr), "train": tr, "test": _ostats(dn, cv, sp, n, n), "all": _ostats(dn, cv, 0, n, n),
                      "round": st["round"]})
    board.sort(key=lambda x: x["score"] if x["score"] is not None else -99, reverse=True)
    runs = (st.get("runs") or [])[-20:] + [{"at": iso(now_ny()), "n": len(g), "best": board[0]["score"] if board else None,
                                            "min": round((time.time() - st.get("t0", time.time())) / 60, 1)}]
    st.update(board=board[:100], tried=(st.get("tried") or []) + [_key(p) for p in g], g=None, done=[], parts=0, runs=runs,
              split=cal[sp] if cal else None, syms=len(syms), at=iso(now_ny()))
    if st.get("maxRound") and st["round"] >= st["maxRound"]:     # a set number of rounds (tests)
        st.update(running=False)
        store.put_json(key, st)
        return True
    store.put_json(key, st)
    return False                                        # next round


def opt_start(sub, cfg, restart=False, rounds=None):
    import jobs
    import uwhales
    uwhales.token(sub)
    if not status()["have"]:
        raise BadRequest("No IV history yet: download it first.")
    key = f"ivc/opt/{sub}"
    st = {} if restart else (store.get_json(key) or {})
    if restart:
        old = store.get_json(key) or {}
        for k in range(old.get("parts") or 0):
            store.delete(f"{key}/p{k}")
    c = clean(cfg)
    if st.get("cfg") and any(st["cfg"].get(k) != c[k] for k in ("from", "split", "acct", "alloc", "comm", "slip", "fill", "coll", "volLen")):
        st = {}                                         # the fixed settings changed: the board isn't comparable any more
    st.update(cfg=c, stop=False, running=True, g=None, done=[], parts=0, maxRound=(st.get("round", 0) + int(rounds)) if rounds else None)
    store.put_json(key, st)
    return jobs.start(sub, "ivcopt", "ivcopt", {})


def opt_stop(sub):
    key = f"ivc/opt/{sub}"
    st = store.get_json(key) or {}
    st["stop"] = True
    store.put_json(key, st)
    opt_stop_now(sub)
    return {"ok": True}


# ---------------------------------------------------------------- API

def view(sub):
    import jobs
    st = store.get_json(f"ivc/run/{sub}") or {}
    j = jobs.status(sub, "ivcrush")
    if j.get("status") == "running" and j.get("at", "") < iso(now_ny() - timedelta(minutes=20)):
        j["stale"] = True
    o = store.get_json(f"ivc/opt/{sub}") or {}
    oj = jobs.status(sub, "ivcopt")
    if oj.get("status") == "running" and oj.get("at", "") < iso(now_ny() - timedelta(minutes=20)):
        oj["stale"] = True
    opt = {k: o.get(k) for k in ("split", "syms", "at", "runs", "round", "cfg", "stop")} if o else None
    if opt is not None:
        opt["board"] = (o.get("board") or [])[:50]
        opt["tried"] = len(o.get("tried") or [])
        opt["job"] = oj
    return {"cfg": clean(st.get("cfg")), "res": store.get_json(f"ivc/res/{sub}"), "data": status(), "job": j, "opt": opt}


def data_start(sub):
    import jobs
    import uwhales
    uwhales.token(sub)                                  # connected?
    return jobs.start(sub, "ivcrush", "ivcdata", {})


def run_stop(sub):
    """Stop the backtest at its next batch of stocks (or now, when its job no longer answers)."""
    import jobs
    st = store.get_json(f"ivc/run/{sub}") or {}
    st["stop"] = True
    store.put_json(f"ivc/run/{sub}", st)
    j = jobs.status(sub, "ivcrush")
    if j.get("status") != "running" or j.get("at", "") < iso(now_ny() - timedelta(minutes=20)):
        jobs.set_status(sub, "ivcrush", status="done", msg="IV crush backtest stopped.")
    return {"ok": True}


def opt_stop_now(sub):
    import jobs
    j = jobs.status(sub, "ivcopt")
    if j.get("status") != "running" or j.get("at", "") < iso(now_ny() - timedelta(minutes=20)):
        jobs.set_status(sub, "ivcopt", status="done", msg="IV crush optimizer stopped.")
        st = store.get_json(f"ivc/opt/{sub}") or {}
        st.update(stop=False, running=False, g=None, done=[], parts=0)
        store.put_json(f"ivc/opt/{sub}", st)


def run_start(sub, cfg):
    import jobs
    import uwhales
    uwhales.token(sub)
    c = clean(cfg)
    if not status()["have"]:
        raise BadRequest("No IV history yet: download it first.")
    store.put_json(f"ivc/run/{sub}", {"cfg": c})
    return jobs.start(sub, "ivcrush", "ivcrun", {})
