"""Swing -> Std-dev channel: how stocks behave when they touch the lower lines of a long standard-deviation channel.

Universe, pit "yes" (point in time, the default): a stock is in on a day if that day its market cap (FMP history) was over
`minCap`, its 50-day average volume over `minVol` M shares and its real (un-split) price over `minPrice`. Candidates: today's
stocks over `candCap` ($2B) + the companies delisted since `from` - no survivorship bias from today's list.
pit "no": today's companies over `minCap` / `minVol` / `minPrice` applied to the past (survivorship bias).
Benchmarks: the same trades with SPY / QQQ over the same days, SPY / QQQ bought and held with the peak capital, and
`nRand` random entries with the same rules.
Prices: FMP dividend-adjusted daily bars from 2008.

The channel is the TradingView "Standard Deviation Channel" (linear regression of the close over `length` bars, lines at
k x the standard deviation of the residuals, divisor length-1), computed POINT IN TIME: each day fits only the bars up
to that day (the indicator itself refits on the last bar, so on a chart its past looks better than it was).

Study: a touch = the first day the low reaches the -2 (or -3) line. After it: how often the close gets back above the
line (5/10/20 days), how often the high reaches -1, 0 and +1 (each day's own lines) within `horizon` days and how fast,
how often it goes on to the next lower line first, the forward returns - for all touches, with a bullish FVG active,
with the inertia green, and both.

Long touches (the low reaching -3..+1 from above) and short touches (the high reaching +3..-1 from below) are studied,
each towards the lines beyond it.
Strategy (one position per symbol, entry at a daily close; side long or short, mirrored: "green" = with the trade):
  entry  "touch": the touch day; "reclaim": the first close back above the touched line within `win` days;
         "fvg": the first new bullish FVG within `win` days of the touch.
  channel direction (the regression slope, at the touch and the entry): slope = off / up / down / with (up for a long,
         down for a short); applies to the study too.
  filters at the entry: fvg = off / active (a bullish FVG is active, TOS memory) / new (one formed in the last `fvgK` days);
         inertia = off / green (70/40/20-day inertia all rising) / notRed.
  exit   the high reaches the `target` line (filled at it, or at the open above it); stop = none / lower (a close below the
         next lower line) / pct (`stopPct`% under the entry); fvgStop = new (an FVG against the trade forms: out at that
         close) / active (one is active that wasn't at the entry); else after `maxHold` sessions at the close.
Optimizer: random search over the settings ticked, ranked on the train period (before `split`), the test period beside it."""
import math
import random
import time
from datetime import timedelta

import store
from util import BadRequest, iso, now_ny

FROM = "2008-01-01"
DEFAULT = {"minCap": 50.0, "minVol": 5.0, "minPrice": 10.0, "priceAtEntry": "no", "extra": "", "length": 1000, "horizon": 120, "side": "long", "line": -2, "entry": "reclaim", "win": 10,
           "fvg": "off", "fvgK": 10, "inertia": "off", "slope": "off", "target": 0, "stop": "lower", "stopPct": 10.0, "fvgStop": "off", "maxHold": 120,
           "from": "2012-01-01", "split": "2021-01-01", "cost": 0.05,
           "pit": "yes", "candCap": 2.0, "nRand": 2000,
           "opt": "stock", "optDelta": 0.6, "optDte": 90, "optWidth": 5.0, "ivMult": 1.2, "optCost": 3.0}
SPACE = {"side": ["long", "short", "both"], "length": [500, 750, 1000, 1250, 1500], "line": [-3, -2, -1, 0, 1, 2, 3], "entry": ["touch", "reclaim", "fvg"], "win": [3, 5, 10, 20],
         "fvg": ["off", "active", "new"], "fvgK": [5, 10, 20], "inertia": ["off", "green", "notRed"], "slope": ["off", "up", "down", "with"], "target": [-3, -2, -1, 0, 1, 2, 3],
         "stop": ["none", "lower", "pct"], "stopPct": [5.0, 8.0, 12.0, 20.0], "fvgStop": ["off", "new", "active"], "maxHold": [20, 40, 60, 120, 250],
         "opt": ["stock", "call", "debit", "credit"], "optDelta": [0.3, 0.4, 0.5, 0.6, 0.7, 0.8], "optDte": [30, 45, 60, 90, 120, 180], "optWidth": [3.0, 5.0, 10.0]}
CHOICES = {"slope": ("off", "up", "down", "with"), "priceAtEntry": ("no", "yes"), "side": ("long", "short", "both"), "line": (-3, -2, -1, 0, 1, 2, 3), "entry": ("touch", "reclaim", "fvg"), "fvg": ("off", "active", "new"),
           "inertia": ("off", "green", "notRed"), "target": (-3, -2, -1, 0, 1, 2, 3), "stop": ("none", "lower", "pct"),
           "fvgStop": ("off", "new", "active"), "opt": ("stock", "call", "debit", "credit"), "pit": ("yes", "no")}
LONG_LINES, SHORT_LINES = (-3, -2, -1, 0, 1), (3, 2, 1, 0, -1)


def clean(c):
    c = dict(c or {})
    out = {}
    for k, v in DEFAULT.items():
        x = c.get(k, v)
        try:
            out[k] = x if isinstance(v, str) else type(v)(x)
        except (TypeError, ValueError):
            out[k] = v
        if k in CHOICES and out[k] not in CHOICES[k]:
            out[k] = v
    out["length"] = max(50, min(3000, out["length"]))
    out["horizon"] = max(5, min(500, out["horizon"]))
    out["win"] = max(1, min(60, out["win"]))
    out["fvgK"] = max(1, min(60, out["fvgK"]))
    out["maxHold"] = max(1, min(1000, out["maxHold"]))
    out["stopPct"] = max(0.5, min(60.0, out["stopPct"]))
    out["minCap"] = max(1.0, min(5000.0, out["minCap"]))
    out["minVol"] = max(0.0, min(500.0, out["minVol"]))
    out["minPrice"] = max(0.0, min(10000.0, out["minPrice"]))
    out["cost"] = max(0.0, min(2.0, out["cost"]))
    out["candCap"] = max(0.5, min(out["minCap"], out["candCap"]))
    out["nRand"] = max(0, min(5000, out["nRand"]))
    for k in ("from", "split"):
        out[k] = str(out[k])[:10]
    out["extra"] = ",".join(s.strip().upper() for s in str(out["extra"]).replace(" ", ",").split(",") if s.strip() and "/" not in s)[:400]
    return out


def date_diff(a, b):
    from datetime import date
    return (date.fromisoformat(b) - date.fromisoformat(a)).days


def _k(sub, what):
    return f"sdc/u/{sub}/{what}"


# ---------------------------------------------------------------- data

def universe(sub, c, refresh=False):
    key = _k(sub, "universe")
    hit = store.get_json(key) or {}
    if not refresh and hit.get("rows") and hit.get("at", "") >= iso(now_ny() - timedelta(days=7)) \
            and hit.get("minCap") == c["minCap"] and hit.get("minVol") == c["minVol"] and hit.get("minPrice", 0) == c["minPrice"]:
        return hit
    import allstocks
    import fmp
    k = fmp._key(sub)
    raw = fmp._get(k, "company-screener", {"marketCapMoreThan": int(c["minCap"] * 1e9), "exchange": "NYSE,NASDAQ,AMEX", "isEtf": "false",
                                           "isFund": "false", "isActivelyTrading": "true", "limit": 2000}) or []
    rows = []
    for r in raw if isinstance(raw, list) else []:
        s = allstocks._alp(r.get("symbol"))
        if not s or r.get("isEtf") or r.get("isFund") or float(r.get("marketCap") or 0) < c["minCap"] * 1e9:
            continue
        if r.get("price") is not None and float(r.get("price") or 0) < c["minPrice"]:
            continue                                    # under the minimum price today
        av = None
        try:
            p = fmp._get(k, "profile", {"symbol": fmp._sym(s)}) or []
            p = p[0] if isinstance(p, list) and p else {}
            av = p.get("averageVolume") or p.get("volAvg")
        except Exception:
            p = {}
        av = float(av or r.get("volume") or 0)
        if av >= c["minVol"] * 1e6:
            rows.append({"sym": s, "name": r.get("companyName") or p.get("companyName") or s, "cap": round(float(r.get("marketCap") or 0) / 1e9, 1),
                         "price": r.get("price"),
                         "avgVol": round(av / 1e6, 2), "sector": r.get("sector") or p.get("sector") or ""})
    rows.sort(key=lambda x: -x["cap"])
    hit = {"rows": rows, "at": iso(now_ny()), "minCap": c["minCap"], "minVol": c["minVol"], "minPrice": c["minPrice"]}
    store.put_json(key, hit)
    return hit


def prices(sub, sym, until=None):
    key = f"sdc/px2/{sym}"
    hit = store.get_json(key) or {}
    if hit.get("b") and (hit.get("at", "") >= iso(now_ny() - timedelta(hours=18)) or hit.get("final")):
        return hit["b"]
    import fmp
    try:
        raw = fmp._get(fmp._key(sub), "historical-price-eod/dividend-adjusted", {"symbol": fmp._sym(sym), "from": FROM}) or []
    except Exception:
        return hit.get("b")
    raw = raw if isinstance(raw, list) else (raw.get("historical") or [])
    b = sorted([str(r["date"])[:10], float(r.get("adjOpen") or r.get("open")), float(r.get("adjHigh") or r.get("high")),
                float(r.get("adjLow") or r.get("low")), float(r.get("adjClose") or r.get("close")), float(r.get("volume") or 0)]
               for r in raw if r.get("date") and (r.get("adjClose") or r.get("close")) and (r.get("adjLow") or r.get("low")))
    b = [x for x in b if x[1] > 0 and x[2] >= x[3] > 0]
    if until:
        b = [x for x in b if x[0] <= until]           # a delisted ticker: its bars stop there (a later company may reuse it)
    store.put_json(key, {"b": b, "at": iso(now_ny()), "final": bool(until)})
    return b


def channel(b, L, slope=None):
    """Point-in-time regression channel: (base, std) per day (None before `L` bars)."""
    n = len(b)
    base, sd = [None] * n, [None] * n
    slope = [] if slope is None else slope
    slope.clear()
    slope.extend([None] * n)
    if n < L or L < 3:
        return base, sd
    sx = L * (L - 1) / 2
    sxx = (L - 1) * L * (2 * L - 1) / 6
    den = L * sxx - sx * sx
    sy = sky = syy = 0.0
    for t in range(n):
        y = b[t][4]
        sy += y
        sky += t * y
        syy += y * y
        if t >= L:
            yo = b[t - L][4]
            sy -= yo
            sky -= (t - L) * yo
            syy -= yo * yo
        if t >= L - 1:
            s0 = t - L + 1
            sxy = sky - s0 * sy
            sl = (L * sxy - sx * sy) / den
            a = (sy - sl * sx) / L
            sse = syy - a * sy - sl * sxy
            base[t] = a + sl * (L - 1)
            slope[t] = sl
            sd[t] = math.sqrt(max(0.0, sse) / (L - 1))
    return base, sd


def eligible(b, p, c):
    """ok[i]: market cap that day >= minCap, 50-day average volume >= minVol M shares, the price then (split-adjusted
    back to the real price) >= minPrice; and the 50-day average volume per day."""
    import bisect
    n = len(b)
    cd = [x[0] for x in p["cap"]]
    spl = p.get("spl") or []
    hasv = len(b[0]) > 5 and any(x[5] for x in b[-60:])
    sv, ok, av = 0.0, [False] * n, [None] * n
    for i, x in enumerate(b):
        if hasv:
            sv += x[5]
            if i >= 50:
                sv -= b[i - 50][5]
            av[i] = sv / min(i + 1, 50)
        j = bisect.bisect_right(cd, x[0]) - 1
        cap = p["cap"][j][1] if j >= 0 and date_diff(cd[j], x[0]) <= 10 else None    # no market cap data near that day: out
        if cap is None or cap < c["minCap"] or (hasv and av[i] < c["minVol"] * 1e6):
            continue
        f = 1.0
        for d, r in spl:
            if d > x[0]:
                f *= r
        ok[i] = x[4] * f >= c["minPrice"]
    return ok, av


class Sym:
    """One symbol's bars and the indicator series (channels cached per length)."""

    def __init__(self, sym, b):
        import diag
        self.sym, self.b = sym, b
        self.d = [x[0] for x in b]
        self.ch = {}
        self.slopes = {}
        fv = diag.fvg(b)
        self.bullA = [x[2] is not None for x in fv]
        self.bullNew = [x[4] for x in fv]
        self.bearA = [x[0] is not None for x in fv]
        self.bearNew = [x[5] for x in fv]
        rg = diag.regime(b)
        self.green = [x[0] for x in rg]
        self.red = [x[1] for x in rg]
        self.touch = {}
        self.ok = None                                  # point in time: eligible that day (cap, volume, price)
        self.av = [None] * len(b)

    def set_pit(self, p, c):
        self.ok, self.av = eligible(self.b, p, c)

    def okay(self, i):
        return self.ok is None or self.ok[i]

    def chan(self, L):
        if L not in self.ch:
            sl = []
            self.ch[L] = channel(self.b, L, sl)
            self.slopes[L] = sl
        return self.ch[L]

    def slope_ok(self, L, t, side, rule):
        """The channel's direction (regression slope) at day t: rule off / up / down / with (up for a long, down for a short)."""
        if rule == "off":
            return True
        self.chan(L)
        sl = self.slopes[L][t]
        if sl is None:
            return False
        want = (1 if side > 0 else -1) if rule == "with" else (1 if rule == "up" else -1)
        return sl * want > 0

    def line(self, L, t, m):
        base, sd = self.chan(L)
        return None if base[t] is None else base[t] + m * sd[t]

    def touches(self, L, m, side=1):
        """Long (side 1): the first day the low reaches line m from above; short (-1): the high reaches it from below."""
        k = (L, m, side)
        if k not in self.touch:
            out, prev = [], False
            base, sd = self.chan(L)
            for t in range(len(self.b)):
                if base[t] is None:
                    continue
                ln = base[t] + m * sd[t]
                on = self.b[t][3] <= ln if side > 0 else self.b[t][2] >= ln
                if on and not prev:
                    out.append(t)
                prev = on
            self.touch[k] = out
        return self.touch[k]

    def fvg_with(self, side):
        return (self.bullA, self.bullNew) if side > 0 else (self.bearA, self.bearNew)

    def inertia_with(self, side):
        return (self.green, self.red) if side > 0 else (self.red, self.green)


CAPIDX = "sdc/capidx"


def candidates(sub, c):
    """Point in time: every stock that may have been over minCap since `from`: today's listed stocks over candCap
    ($2B, so the ones that shrank since are in) + the companies delisted since `from` (FMP). Cached a week."""
    key = _k(sub, "cand")
    hit = store.get_json(key) or {}
    if hit.get("rows") and hit.get("at", "") >= iso(now_ny() - timedelta(days=7)) and hit.get("candCap") == c["candCap"] and hit.get("from") == c["from"]:
        return hit
    import allstocks
    import fmp
    k = fmp._key(sub)
    raw = fmp._get(k, "company-screener", {"marketCapMoreThan": int(c["candCap"] * 1e9), "exchange": "NYSE,NASDAQ,AMEX", "isEtf": "false",
                                           "isFund": "false", "isActivelyTrading": "true", "limit": 6000}) or []
    rows = {}
    for r in raw if isinstance(raw, list) else []:
        s_ = allstocks._alp(r.get("symbol"))
        if s_ and not r.get("isEtf") and not r.get("isFund"):
            rows[s_] = {"sym": s_, "name": r.get("companyName") or s_, "sector": r.get("sector") or "", "price": r.get("price"),
                        "capNow": round(float(r.get("marketCap") or 0) / 1e9, 1), "dl": None}
    for page in range(300):
        raw = fmp._get(k, "delisted-companies", {"page": page, "limit": 100}) or []
        if not isinstance(raw, list) or not raw:
            break
        old = False
        for r in raw:
            s_, d = allstocks._alp(r.get("symbol")), str(r.get("delistedDate") or "")[:10]
            if d and d < c["from"]:
                old = True
                continue
            if s_ and str(r.get("exchange") or "").upper() in allstocks.EXCH and s_ not in rows:
                rows[s_] = {"sym": s_, "name": r.get("companyName") or s_, "sector": "", "price": None, "capNow": None, "dl": d or None}
        if old and page > 2:
            break
    hit = {"rows": sorted(rows.values(), key=lambda x: x["sym"]), "at": iso(now_ny()), "candCap": c["candCap"], "from": c["from"]}
    store.put_json(key, hit)
    return hit


def _caps(sub, sym, dl):
    """[[date, $B]] daily market cap from FMP (to the delisting date)."""
    import fmp
    raw = fmp._get(fmp._key(sub), "historical-market-capitalization", {"symbol": fmp._sym(sym), "from": FROM, "to": dl or None, "limit": 5000}) or []
    out = sorted([str(r["date"])[:10], round(float(r["marketCap"]) / 1e9, 2)] for r in raw if isinstance(raw, list) and r.get("date") and r.get("marketCap"))
    return [x for x in out if not dl or x[0] <= dl]


def _splits(sub, sym):
    import fmp
    try:
        raw = fmp._get(fmp._key(sub), "splits", {"symbol": fmp._sym(sym)}) or []
    except Exception:
        return []
    return sorted([str(r["date"])[:10], float(r.get("numerator") or 1) / float(r.get("denominator") or 1)]
                  for r in raw if isinstance(raw, list) and r.get("date") and r.get("numerator") and r.get("denominator"))


def pit(sub, sym, dl):
    """Market caps + splits for one symbol (cached; a month for a listed stock, for good once delisted)."""
    key = f"sdc/pit/{sym}"
    hit = store.get_json(key) or {}
    if hit.get("cap") is not None and (dl or hit.get("at", "") >= iso(now_ny() - timedelta(days=30))):
        return hit
    hit = {"cap": _caps(sub, sym, dl), "spl": _splits(sub, sym), "at": iso(now_ny())}
    store.put_json(key, hit)
    return hit


def _pool(fn, items, deadline, n=8):
    """fn over items on n threads; stops taking new ones at the deadline. {item: result}."""
    from concurrent.futures import ThreadPoolExecutor
    out = {}
    with ThreadPoolExecutor(n) as ex:
        futs = {}
        for it in items:
            if deadline and time.time() > deadline:
                break
            futs[ex.submit(fn, it)] = it
        for f, it in futs.items():
            try:
                out[it] = f.result()
            except Exception:
                out[it] = None
    return out


def load_pit(sub, c, prog=lambda m: None, deadline=None):
    """Point-in-time universe: the candidates' highest market cap since `from` (index, one FMP call each, once), then
    the bars of those that ever reached minCap; each Sym gets its day-by-day eligibility (cap, volume, price then)."""
    cand = candidates(sub, c)
    rows = {r["sym"]: r for r in cand["rows"]}
    idx = store.get_json(CAPIDX) or {}
    todo = [s_ for s_, r in rows.items() if s_ not in idx or (not r["dl"] and idx[s_].get("at", "") < iso(now_ny() - timedelta(days=30)))]
    done = 0
    while todo:
        if deadline and time.time() > deadline:
            store.put_json(CAPIDX, idx)
            raise TimeoutError
        part, todo = todo[:200], todo[200:]
        prog(f"Point-in-time universe: market caps {len(rows) - len(todo)}/{len(rows)}…")

        def one(s_):
            p = pit(sub, s_, rows[s_]["dl"])
            cs = [x[1] for x in p["cap"] if x[0] >= c["from"]]
            return {"max": max(cs) if cs else 0.0, "at": p["at"]}
        got = _pool(one, part, deadline)
        for s_, v in got.items():
            if v is not None:
                idx[s_] = v
        done += 1
        if done % 5 == 0:
            store.put_json(CAPIDX, idx)
        if len(got) < len(part):
            store.put_json(CAPIDX, idx)
            raise TimeoutError
    store.put_json(CAPIDX, idx)
    keep = [s_ for s_ in rows if (idx.get(s_) or {}).get("max", 0) >= c["minCap"]]
    extra = [s_ for s_ in (c.get("extra") or "").split(",") if s_]
    for s_ in extra:
        if s_ not in keep:
            keep.append(s_)
            rows.setdefault(s_, {"sym": s_, "name": s_, "sector": "", "price": None, "capNow": None, "dl": None})
    prog(f"Prices: {len(keep)} stocks that were over ${c['minCap']:g}B at some point…")

    def bars(s_):
        return prices(sub, s_, rows[s_]["dl"]), pit(sub, s_, rows[s_]["dl"])
    from datetime import date
    cut = (date.fromisoformat(c["from"]) - timedelta(days=int(c["length"] * 1.5) + 120)).isoformat()   # the bars the channel needs
    out, miss, urows = [], [], []
    for i0 in range(0, len(keep), 100):
        if deadline and time.time() > deadline:
            raise TimeoutError                          # the bars are cached as they come: the next run goes faster
        prog(f"Prices: {min(len(keep), i0 + 100)}/{len(keep)} stocks that were over ${c['minCap']:g}B at some point ({len(out)} in the universe)…")
        part = keep[i0:i0 + 100]
        got = _pool(bars, part, None)
        for s_ in part:
            b, p = got.get(s_) or (None, None)
            got[s_] = None
            b = [x for x in (b or []) if x[0] >= cut]
            if len(b) <= 300:
                miss.append(s_)
                continue
            ok, av = (None, [None] * len(b)) if s_ in extra else eligible(b, p, c)   # the extra symbols: in every day, as asked
            on = [b[i][0] for i in range(len(b)) if (ok is None or ok[i]) and b[i][0] >= c["from"]]
            if not on:
                continue                                # never in the universe since `from`: not loaded (memory)
            S = Sym(s_, b)
            S.ok, S.av = ok, av
            out.append(S)
            r = rows[s_]
            urows.append({"sym": s_, "name": r["name"], "sector": r["sector"], "price": r["price"], "cap": r["capNow"] if r["capNow"] is not None else "delisted",
                          "avgVol": round(av[-1] / 1e6, 2) if av[-1] else None, "first": on[0], "last": on[-1], "dl": r["dl"]})
    urows.sort(key=lambda x: x["first"])
    return out, {"rows": urows, "at": cand["at"], "n": len(urows), "pit": True}, miss


def load(sub, c, prog=lambda m: None, deadline=None):
    if c.get("pit") == "yes":
        return load_pit(sub, c, prog, deadline)
    u = universe(sub, c)
    syms = [r["sym"] for r in u["rows"]]
    for s in (c.get("extra") or "").split(","):
        if s and s not in syms:
            syms.append(s)
    out, miss = [], []
    for i, s in enumerate(syms):
        if deadline and time.time() > deadline:
            raise TimeoutError
        if i % 10 == 0:
            prog(f"Prices {i + 1}/{len(syms)}…")
        b = prices(sub, s)
        if b and len(b) > 300:
            out.append(Sym(s, b))
        else:
            miss.append(s)
    return out, u, miss


# ---------------------------------------------------------------- study

def study(syms, c):
    """{"long": {line: {group: stats}}, "short": {...}}: groups all / fvg (an FVG with the trade active at the touch) /
    inertia (with the trade: green long, red short) / both / fvgAfter (a new FVG with the trade within `win` days)."""
    L, H = c["length"], c["horizon"]
    res = {}
    for side, lines in ((1, LONG_LINES), (-1, SHORT_LINES)):
        out = {}
        for m in lines:
            groups = {"all": [], "fvg": [], "inertia": [], "both": [], "fvgAfter": []}
            for S in syms:
                fa, fn = S.fvg_with(side)
                iw, _ = S.inertia_with(side)
                for t in S.touches(L, m, side):
                    if S.d[t] < c["from"] or not S.okay(t) or (S.ok is None and c.get("priceAtEntry") == "yes" and S.b[t][4] < c.get("minPrice", 0)) \
                            or not S.slope_ok(L, t, side, c.get("slope", "off")):
                        continue
                    e = _event(S, L, t, m, H, side)
                    groups["all"].append(e)
                    if fa[t]:
                        groups["fvg"].append(e)
                    if iw[t]:
                        groups["inertia"].append(e)
                    if fa[t] and iw[t]:
                        groups["both"].append(e)
                    if any(fn[j] for j in range(t, min(len(S.b), t + c["win"] + 1))):
                        groups["fvgAfter"].append(e)
            out[str(m)] = {g: _agg(v, m, side) for g, v in groups.items()}
        res["long" if side > 0 else "short"] = out
    return res


BREAK_LINES = (3, 2, 1, 0, -1, -2, -3)


def breaks(syms, c):
    """Line breaks: the first close beyond a line in the direction of travel (down: a close under the line after a close
    above it; up: the opposite). What follows within the horizon: reach the next line in the break's direction (and the
    one after), or close back across within 10 days, or reach the line on the other side first.
    {"down": {line: stats}, "up": {line: stats}}, each also split by the channel's direction (rising / falling)."""
    L, H = c["length"], c["horizon"]
    ev = {(d, m): {"all": [], "rising": [], "falling": []} for d in (-1, 1) for m in BREAK_LINES}
    for S in syms:
        base, sd = S.chan(L)
        b, n = S.b, len(S.b)
        sl = S.slopes.get(L) or [None] * n
        zc, zh, zl = [None] * n, [None] * n, [None] * n            # the close / high / low in σ from the middle, that day's line
        for i in range(n):
            if base[i] is not None and sd[i]:
                zc[i], zh[i], zl[i] = (b[i][4] - base[i]) / sd[i], (b[i][2] - base[i]) / sd[i], (b[i][3] - base[i]) / sd[i]
        for t in range(1, n):
            if zc[t] is None or zc[t - 1] is None or S.d[t] < c["from"] or not S.okay(t):
                continue
            for m in BREAK_LINES:
                d = -1 if zc[t] < m <= zc[t - 1] else 1 if zc[t - 1] <= m < zc[t] else 0
                if not d:
                    continue
                e = {"next": None, "next2": None, "back": None, "opp": None}
                c0, worst = b[t][4], 0.0
                for j in range(t + 1, min(n, t + H + 1)):
                    if zc[j] is None:
                        continue
                    if e["next"] is None and ((zh[j] >= m + 1) if d > 0 else (zl[j] <= m - 1)):
                        e["next"] = j - t
                    if e["next2"] is None and ((zh[j] >= m + 2) if d > 0 else (zl[j] <= m - 2)):
                        e["next2"] = j - t
                    if e["back"] is None and j - t <= 10 and (zc[j] - m) * d < 0:
                        e["back"] = j - t
                    if e["opp"] is None and ((zl[j] <= m - 1) if d > 0 else (zh[j] >= m + 1)):
                        e["opp"] = j - t
                    worst = min(worst, (b[j][3] / c0 - 1) if d > 0 else (1 - b[j][2] / c0))
                e["dd"] = worst
                e["fwd20"] = ((b[t + 20][4] / c0 - 1) * d) if t + 20 < n else None
                g = ev[(d, m)]
                g["all"].append(e)
                if sl[t] is not None:
                    g["rising" if sl[t] > 0 else "falling"].append(e)
    return {key: {str(m): {g: _break_agg(v) for g, v in ev[(d, m)].items()} for m in BREAK_LINES} for d, key in ((-1, "down"), (1, "up"))}


def _break_agg(es):
    n = len(es)
    if not n:
        return {"n": 0}
    pct = lambda f: round(sum(1 for e in es if f(e)) / n, 3)
    return {"n": n, "next": pct(lambda e: e["next"] is not None), "nextDays": _med(e["next"] for e in es),
            "next2": pct(lambda e: e["next2"] is not None), "next2Days": _med(e["next2"] for e in es),
            "back10": pct(lambda e: e["back"] is not None), "opp": pct(lambda e: e["opp"] is not None),
            "nextFirst": pct(lambda e: e["next"] is not None and (e["opp"] is None or e["next"] < e["opp"])),
            "oppFirst": pct(lambda e: e["opp"] is not None and (e["next"] is None or e["opp"] < e["next"])),
            "dd": _med(e["dd"] for e in es), "fwd20": _med(e["fwd20"] for e in es),
            "win20": round(sum(1 for e in es if e["fwd20"] is not None and e["fwd20"] > 0) / max(1, sum(1 for e in es if e["fwd20"] is not None)), 3)}


def _event(S, L, t, m, H, side):
    """What followed one touch: days to close back across the line, to reach each line in the trade's direction,
    to reach the next line against it; the worst move against and the forward returns (in the trade's direction)."""
    b = S.b
    n = len(b)
    e = {"reclaim": None, "hit": {}, "against": None}
    c0 = b[t][4]
    worst = 0.0
    fav = [k for k in range(-3, 4) if (k - m) * side > 0]
    for j in range(t, min(n, t + H + 1)):
        if e["reclaim"] is None and (b[j][4] - S.line(L, j, m)) * side > 0:
            e["reclaim"] = j - t
        if j > t:
            for k in fav:
                if k not in e["hit"] and ((b[j][2] >= S.line(L, j, k)) if side > 0 else (b[j][3] <= S.line(L, j, k))):
                    e["hit"][k] = j - t
            if e["against"] is None and ((b[j][3] <= S.line(L, j, m - 1)) if side > 0 else (b[j][2] >= S.line(L, j, m + 1))):
                e["against"] = j - t
        worst = min(worst, (b[j][3] / c0 - 1) if side > 0 else (1 - b[j][2] / c0))
    e["first"] = e["against"] is not None and (m + side not in e["hit"] or e["against"] < e["hit"][m + side])
    e["dd"] = worst
    e["fwd"] = {h: ((b[t + h][4] / c0 - 1) * side) if t + h < n else None for h in (20, 60, 120)}
    return e


def _med(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def _agg(es, m, side):
    n = len(es)
    if not n:
        return {"n": 0}
    pct = lambda f: round(sum(1 for e in es if f(e)) / n, 3)
    out = {"n": n, "reclaim5": pct(lambda e: e["reclaim"] is not None and e["reclaim"] <= 5),
           "reclaim10": pct(lambda e: e["reclaim"] is not None and e["reclaim"] <= 10),
           "reclaim20": pct(lambda e: e["reclaim"] is not None and e["reclaim"] <= 20),
           "against": pct(lambda e: e["against"] is not None), "againstFirst": pct(lambda e: e["first"]), "dd": _med(e["dd"] for e in es), "hit": {}}
    for k in range(-3, 4):
        if (k - m) * side > 0:
            hit = [e["hit"][k] for e in es if k in e["hit"]]
            out["hit"][str(k)] = [round(len(hit) / n, 3), _med(hit)]
    for h in (20, 60, 120):
        v = [e["fwd"][h] for e in es if e["fwd"][h] is not None]
        out[f"fwd{h}"] = _med(v)
        out[f"up{h}"] = round(sum(1 for x in v if x > 0) / len(v), 3) if v else None
    return out


# ---------------------------------------------------------------- strategy

def trades(syms, c):
    return options(syms, _trades(syms, c), c)


def _trades(syms, c):
    """side "both": the long rules as set, and the short ones mirrored (touched line and target with the sign flipped),
    each side one position per stock at a time."""
    if c["side"] == "both":
        out = _trades(syms, {**c, "side": "long"}) + _trades(syms, {**c, "side": "short", "line": -c["line"], "target": -c["target"]})
        out.sort(key=lambda r: r["entry"])
        return out
    L, m, side = c["length"], c["line"], (1 if c["side"] == "long" else -1)
    if (c["target"] - m) * side <= 0:
        return []                                       # the target must be beyond the touched line, in the trade's direction
    cost = c["cost"] / 100
    out = []
    for S in syms:
        b, n = S.b, len(S.b)
        fa, fn = S.fvg_with(side)
        xa, xn = S.fvg_with(-side)                      # FVGs against the trade (bearish for a long, bullish for a short)
        iw, ia = S.inertia_with(side)
        busy = -1
        for t in S.touches(L, m, side):
            if t <= busy or S.d[t] < c["from"]:
                continue
            e = None
            for j in range(t, min(n, t + c["win"] + 1)):
                if c["entry"] == "touch":
                    e = t
                elif c["entry"] == "reclaim":
                    e = j if (b[j][4] - S.line(L, j, m)) * side > 0 else None
                else:
                    e = j if fn[j] else None
                if e is not None and not _filters_ok(S, e, side, c, fa, fn, iw, ia):
                    e = None
                if e is not None or c["entry"] == "touch":
                    break
            if e is None or e <= busy:
                continue
            px = b[e][4]
            if not S.okay(e) or (S.ok is None and c.get("priceAtEntry") == "yes" and px < c.get("minPrice", 0)):
                continue                                # not in the universe that day / under the minimum price at the entry
            x, why, xp = _exit(S, e, side, c, xa, xn)
            busy = x
            ret = (xp / px - 1) if side > 0 else (1 - xp / px)
            out.append({"sym": S.sym, "side": c["side"], "entry": S.d[e], "exit": S.d[x], "px": round(px, 2), "xp": round(xp, 2),
                        "ret": round(ret - 2 * cost, 4), "days": x - e, "why": why, "touch": S.d[t]})
    out.sort(key=lambda r: r["entry"])
    return out


def _rv(b, e, n=60):
    """Realized volatility (annualized) of the n closes up to bar e."""
    lo = max(1, e - n + 1)
    rs = [math.log(b[i][4] / b[i - 1][4]) for i in range(lo, e + 1) if b[i - 1][4] > 0 and b[i][4] > 0]
    if len(rs) < 10:
        return 0.3
    m = sum(rs) / len(rs)
    return math.sqrt(sum((x - m) ** 2 for x in rs) / (len(rs) - 1) * 252)


def options(syms, ts, c):
    """The same trades with options instead of the stock (Black-Scholes, IV = 60-day realized vol × ivMult, floor 15%).
    call:   long call (put for a short) at optDelta, optDte days.
    debit:  that call + a short call at the target line (puts for a short): capped at the target.
    credit: short put at optDelta (call for a short) + a long put optWidth % further out; return on the risk (width − credit).
    Out at the stock's exit or at expiry, whichever comes first. optCost = % of the option price paid per side."""
    import qqqi
    from datetime import date
    if c.get("opt", "stock") == "stock":
        return ts
    by = {S.sym: S for S in syms}
    k, cost = c["opt"], c["optCost"] / 100
    out = []
    for t in ts:
        S = by[t["sym"]]
        b, side = S.b, (1 if t["side"] == "long" else -1)
        put = side < 0                                   # the option type bought (long call / long put); credit: the one sold
        e = S.d.index(t["entry"])
        x = S.d.index(t["exit"])
        d0 = date.fromisoformat(t["entry"])
        exp = d0.toordinal() + c["optDte"]
        why = t["why"]
        S0, S1 = t["px"], t["xp"]
        if date.fromisoformat(t["exit"]).toordinal() > exp or (why == "open" and exp <= date.fromisoformat(S.d[-1]).toordinal()):
            x = max(i for i in range(e, len(b)) if date.fromisoformat(S.d[i]).toordinal() <= exp)
            S1, why = b[x][4], "expiry"
        T0 = c["optDte"] / 365
        T1 = max(0.0, (exp - date.fromisoformat(S.d[x]).toordinal()) / 365)
        if why == "expiry":
            T1 = 0.0
        v0 = max(0.15, _rv(b, e)) * c["ivMult"]
        v1 = max(0.15, _rv(b, x)) * c["ivMult"]
        px = (lambda Sx, K, T, v: qqqi.put_px(Sx, K, T, v)) if put else (lambda Sx, K, T, v: qqqi.call_px(Sx, K, T, v))
        if k in ("call", "debit"):
            K1 = qqqi._round_k(S0, qqqi.strike_for_delta(S0, T0, v0, c["optDelta"], put))
            K2 = None
            if k == "debit":
                tg = -c["target"] if (c["side"] == "both" and side < 0) else c["target"]
                K2 = qqqi._round_k(S0, S.line(c["length"], e, tg))
                if (K2 - K1) * side <= 0:
                    continue                             # the target line is not past the strike: no spread
            p0 = px(S0, K1, T0, v0) - (px(S0, K2, T0, v0) if K2 else 0)
            p1 = px(S1, K1, T1, v1) - (px(S1, K2, T1, v1) if K2 else 0)
            if p0 <= 0.01:
                continue
            ret = (p1 * (1 - cost) - p0 * (1 + cost)) / (p0 * (1 + cost))
        else:
            sold = not put                               # long trade: sell a put; short trade: sell a call
            pxs = (lambda Sx, K, T, v: qqqi.put_px(Sx, K, T, v)) if sold else (lambda Sx, K, T, v: qqqi.call_px(Sx, K, T, v))
            K1 = qqqi._round_k(S0, qqqi.strike_for_delta(S0, T0, v0, c["optDelta"], sold))
            K2 = qqqi._round_k(S0, K1 * (1 - side * c["optWidth"] / 100))
            w = abs(K1 - K2)
            if w <= 0:
                continue
            cr = pxs(S0, K1, T0, v0) - pxs(S0, K2, T0, v0)
            ex = pxs(S1, K1, T1, v1) - pxs(S1, K2, T1, v1)
            risk = w - cr * (1 - cost)
            if cr <= 0.01 or risk <= 0:
                continue
            ret = (cr * (1 - cost) - ex * (1 + cost)) / risk
        out.append({**t, "exit": S.d[x], "xp": round(S1, 2), "days": x - e, "why": why, "sret": t["ret"], "ret": round(max(-1.0, ret), 4),
                    "k": K1, "k2": K2, "iv": round(v0, 3)})
    return out


def _filters_ok(S, e, side, c, fa, fn, iw, ia):
    L = c["length"]
    if c["fvg"] == "active" and not fa[e]:
        return False
    if c["fvg"] == "new" and not any(fn[k] for k in range(max(0, e - c["fvgK"] + 1), e + 1)):
        return False
    if c["inertia"] == "green" and not iw[e]:
        return False
    if c["inertia"] == "notRed" and ia[e]:
        return False
    return S.slope_ok(L, e, side, c.get("slope", "off"))


def _exit(S, e, side, c, xa, xn):
    """(exit bar, why, price) for a position opened at bar e's close: target line / stop / FVG stop / maxHold / open."""
    b, n, L, m = S.b, len(S.b), c["length"], c["line"]
    px = b[e][4]
    stop_px = px * (1 - side * c["stopPct"] / 100)
    for j in range(e + 1, min(n, e + c["maxHold"] + 1)):
        o, h, l, cl = b[j][1:5]
        tg = S.line(L, j, c["target"])
        if c["stop"] == "pct" and ((l <= stop_px) if side > 0 else (h >= stop_px)):
            return j, "stop", (min(o, stop_px) if side > 0 else max(o, stop_px))
        if (h >= tg) if side > 0 else (l <= tg):
            return j, "target", (max(o, tg) if side > 0 else min(o, tg))
        if c["stop"] == "lower" and ((cl < S.line(L, j, m - 1)) if side > 0 else (cl > S.line(L, j, m + 1))):
            return j, "stop", cl
        if (c["fvgStop"] == "new" and xn[j]) or (c["fvgStop"] == "active" and xa[j] and not xa[e]):
            return j, "fvg", cl                          # an FVG against the trade: out at the close
    x = min(n - 1, e + c["maxHold"])
    return x, ("time" if x == e + c["maxHold"] else "open"), b[x][4]


def random_trades(syms, c, n=None, seed=7):
    """The same rules with the touch replaced by a random day: a random stock, a random day (in the universe that day,
    from `from`, channel and filters as set, the target beyond the price), same exits and costs; overlaps allowed."""
    n = c.get("nRand", 2000) if n is None else n
    rnd = random.Random(seed)
    L, cost = c["length"], c["cost"] / 100
    sides = [(1, {**c, "side": "long"}), (-1, {**c, "side": "short", "line": -c["line"], "target": -c["target"]})] if c["side"] == "both" \
        else [(1 if c["side"] == "long" else -1, c)]
    pools = []
    for S in syms:
        base, _ = S.chan(L)
        lo = next((i for i in range(len(S.b)) if base[i] is not None and S.d[i] >= c["from"]), None)
        if lo is not None and lo < len(S.b) - 2:
            pools.append((S, lo))
    out = []
    if not pools:
        return out
    tries = 0
    while len(out) < n and tries < n * 200:
        tries += 1
        S, lo = rnd.choice(pools)
        side, cc = rnd.choice(sides)
        e = rnd.randrange(lo, len(S.b) - 1)
        px = S.b[e][4]
        if not S.okay(e) or (S.ok is None and c.get("priceAtEntry") == "yes" and px < c.get("minPrice", 0)):
            continue
        tg = S.line(L, e, cc["target"])
        if tg is None or (tg - px) * side <= 0:
            continue
        fa, fn = S.fvg_with(side)
        iw, ia = S.inertia_with(side)
        if not _filters_ok(S, e, side, cc, fa, fn, iw, ia):
            continue
        xa, xn = S.fvg_with(-side)
        x, why, xp = _exit(S, e, side, cc, xa, xn)
        ret = (xp / px - 1) if side > 0 else (1 - xp / px)
        out.append({"sym": S.sym, "side": cc["side"], "entry": S.d[e], "exit": S.d[x], "px": round(px, 2), "xp": round(xp, 2),
                    "ret": round(ret - 2 * cost, 4), "days": x - e, "why": why, "touch": S.d[e]})
    out.sort(key=lambda r: r["entry"])
    return options(syms, out, c)


def _px_on(bars):
    """date -> close, and a lookup for the last close on or before a date."""
    import bisect
    ds = [x[0] for x in bars]
    cs = [x[4] for x in bars]

    def at(d):
        i = bisect.bisect_right(ds, d) - 1
        return cs[i] if i >= 0 else None
    return at


def bench(ts, rts, idx):
    """P&L with $1,000 per trade (booked at the exit) vs SPY / QQQ held over the same days with the same $1,000, the random
    trades (scaled to the same number of trades), and SPY / QQQ bought and held with the peak capital the strategy used."""
    closed = [t for t in ts if t["why"] != "open"]
    if not closed:
        return None
    at = {k: _px_on(v) for k, v in idx.items() if v}
    rows = {}
    for k, f in at.items():
        rr = []
        for t in closed:
            a, z = f(t["entry"]), f(t["exit"])
            rr.append({**t, "ret": round(z / a - 1, 4) if a and z else 0.0})
        rows[k] = rr
    ev = sorted([(t["entry"], 1) for t in ts] + [(t["exit"], -1) for t in ts], key=lambda e: (e[0], e[1]))
    peak = cur = 0
    for _, d in ev:
        cur += d
        peak = max(peak, cur)
    cap = peak * 1000.0
    start, end = min(t["entry"] for t in ts), max(t["exit"] for t in ts)
    # month-end grid
    from datetime import date
    grid, y, mth = [], int(start[:4]), int(start[5:7])
    while True:
        nxt = date(y + (mth == 12), mth % 12 + 1, 1)
        d = (nxt - timedelta(days=1)).isoformat()
        grid.append(min(d, end))
        if d >= end:
            break
        y, mth = nxt.year, nxt.month
    rclosed = [t for t in rts if t["why"] != "open"]
    scale = len(closed) / len(rclosed) if rclosed else 0

    def cum(lst, k=1.0):
        lst = sorted(lst, key=lambda t: t["exit"])
        out, s_, i = [], 0.0, 0
        for g in grid:
            while i < len(lst) and lst[i]["exit"] <= g:
                s_ += 1000.0 * lst[i]["ret"] * k
                i += 1
            out.append(round(s_))
        return out
    series = {"Strategy": cum(closed)}
    for k in rows:
        series[f"{k} same days"] = cum(rows[k])
    if rclosed:
        series["Random (scaled)"] = cum(rclosed, scale)
    for k, f in at.items():
        a = f(start)
        series[f"{k} buy & hold"] = [round(cap * (f(g) / a - 1)) if a and f(g) else 0 for g in grid]

    def mdd(v):
        pk, m = 0.0, 0.0
        for x in v:
            pk = max(pk, x)
            m = min(m, x - pk)
        return round(m)
    yrs = max(0.5, (date.fromisoformat(end) - date.fromisoformat(start)).days / 365.25)
    summ = []
    for name, v in series.items():
        summ.append({"name": name, "pnl": v[-1], "mdd": mdd(v), "perYr": round(v[-1] / yrs), "onCap": round(v[-1] / cap, 3) if cap else None})
    sd = {k: stats(v) for k, v in rows.items()}
    beat = {k: round(sum(1 for t, b in zip(closed, rows[k]) if t["ret"] > b["ret"]) / len(closed), 3) for k in rows}
    return {"grid": grid, "series": series, "summary": summ, "peak": peak, "cap": cap, "years": round(yrs, 1), "same": sd, "beat": beat,
            "random": stats(rts) if rts else None}


def stats(ts):
    ts = [t for t in ts if t["why"] != "open"]
    if not ts:
        return {"n": 0}
    r = [t["ret"] for t in ts]
    w = [x for x in r if x > 0]
    gl = -sum(x for x in r if x < 0)
    avg = sum(r) / len(r)
    sdv = math.sqrt(sum((x - avg) ** 2 for x in r) / max(1, len(r) - 1)) if len(r) > 1 else 0
    days = sum(t["days"] for t in ts) / len(ts)
    return {"n": len(ts), "win": round(len(w) / len(r), 3), "avg": round(avg, 4), "med": round(_med(r), 4), "pf": round(sum(w) / gl, 2) if gl > 0 else None,
            "days": round(days, 1), "perDay": round(avg / days, 5) if days > 0 else None, "t": round(avg / sdv * math.sqrt(len(r)), 2) if sdv > 0 else None,
            "worst": round(min(r), 4), "target": round(sum(1 for t in ts if t["why"] == "target") / len(ts), 3),
            "stop": round(sum(1 for t in ts if t["why"] in ("stop", "fvg")) / len(ts), 3), "fvg": round(sum(1 for t in ts if t["why"] == "fvg") / len(ts), 3)}


def split_stats(ts, split):
    out = {"all": stats(ts), "train": stats([t for t in ts if t["entry"] < split]), "test": stats([t for t in ts if t["entry"] >= split])}
    if len({t["side"] for t in ts}) > 1:
        out["long"] = stats([t for t in ts if t["side"] == "long"])
        out["short"] = stats([t for t in ts if t["side"] == "short"])
    return out


def by_year(ts):
    out = {}
    for t in ts:
        if t["why"] == "open":
            continue
        y = t["exit"][:4]
        o = out.setdefault(y, [])
        o.append(t)
    return [{"year": y, **stats(v)} for y, v in sorted(out.items())]


def today(syms, c):
    """Symbols touching / near the lower lines now."""
    L, m = c["length"], c["line"]
    out = []
    latest = max((S.d[-1] for S in syms), default="2000-01-01")
    for S in syms:
        t = len(S.b) - 1
        base, sd = S.chan(L)
        if base[t] is None or not sd[t] or not S.okay(t) or date_diff(S.d[t], latest) > 10:
            continue
        z = (S.b[t][4] - base[t]) / sd[t]
        sl = S.slopes[L][t]
        tz = S.touches(L, m, -1 if c["side"] == "short" else 1)
        last = S.d[tz[-1]] if tz else None
        out.append({"sym": S.sym, "d": S.d[t], "c": S.b[t][4], "z": round(z, 2), "lowZ": round((S.b[t][3] - base[t]) / sd[t], 2),
                    "highZ": round((S.b[t][2] - base[t]) / sd[t], 2), "slopeYr": round(sl * 252 / base[t], 4) if sl is not None and base[t] else None,
                    "lines": {k: round(base[t] + k * sd[t], 2) for k in (-3, -2, -1, 0, 1, 2, 3)}, "bullFvg": S.bullA[t], "bearFvg": S.bearA[t], "green": S.green[t],
                    "red": S.red[t], "lastTouch": last, "recent": bool(tz and t - tz[-1] <= c["win"])})
    out.sort(key=lambda x: x["z"] if c["side"] == "long" else -x["z"] if c["side"] == "short" else -abs(x["z"]))
    return out[:60]


# ---------------------------------------------------------------- jobs

def run_job(sub, prog, deadline):
    st = store.get_json(_k(sub, "run")) or {}
    c = clean(st.get("cfg"))
    try:
        syms, u, miss = load(sub, c, prog, deadline - 90)
    except TimeoutError:
        return False                                    # prices still loading (cached as they come): go on in the next run
    if time.time() > deadline - 420:
        return False                                    # loaded late in this run: study in a fresh one (the prices are cached now)
    prog(f"Study ({len(syms)} stocks)…")
    st_ = study(syms, c)
    prog("Line breaks…")
    st_["breaks"] = breaks(syms, c)
    prog("Backtest…")
    ts = trades(syms, c)
    prog("Random trades and SPY / QQQ…")
    rts = random_trades(syms, c) if c["nRand"] else []
    idx = {}
    for k in ("SPY", "QQQ"):
        try:
            idx[k] = prices(sub, k)
        except Exception:
            idx[k] = None
    res = {"cfg": c, "at": iso(now_ny()), "universe": {"n": len(u["rows"]), "rows": u["rows"], "at": u["at"], "pit": bool(u.get("pit"))}, "missing": miss,
           "study": st_, "stats": split_stats(ts, c["split"]), "years": by_year(ts), "trades": ts[-800:], "today": today(syms, c),
           "open": [t for t in ts if t["why"] == "open"], "random": split_stats(rts, c["split"]) if rts else None, "bench": bench(ts, rts, idx)}
    store.put_json(_k(sub, "res"), res)
    return True


def run_start(sub, cfg):
    import jobs
    store.put_json(_k(sub, "run"), {"cfg": clean(cfg), "at": iso(now_ny())})
    return jobs.start(sub, "sdc", "sdcrun", {})


def score(s, by, min_n):
    if not s or s.get("n", 0) < min_n:
        return None
    if by == "pf":
        return s.get("pf") or 0
    if by == "win":
        return s["win"]
    if by == "perDay":
        return s.get("perDay") or 0
    return s.get("t") or 0                              # "t": average return x sqrt(trades) / its spread


def norm(p, base):
    """Drop the settings that change nothing for these choices (no duplicate rows on the board); None if impossible."""
    c = {**base, **p}
    q = dict(p)
    if c.get("stop") != "pct":
        q.pop("stopPct", None)
    if c.get("fvg") != "new":
        q.pop("fvgK", None)
    if c.get("entry") == "touch":
        q.pop("win", None)
    if c.get("opt", "stock") == "stock":
        for k in ("optDelta", "optDte", "optWidth"):
            q.pop(k, None)
    elif c.get("opt") != "credit":
        q.pop("optWidth", None)
    side = -1 if c.get("side", "long") == "short" else 1          # "both": the long rules, the short side mirrored
    if (int(c["target"]) - int(c["line"])) * side <= 0:
        return None
    return q


def opt_job(sub, prog, deadline):
    st = store.get_json(_k(sub, "opt")) or {}
    if st.get("stop"):
        st["running"] = False
        store.put_json(_k(sub, "opt"), st)
        return True
    base = clean(st.get("cfg"))
    keys = [k for k in (st.get("keys") or list(SPACE)) if k in SPACE] or list(SPACE)
    try:
        syms, _, _ = load(sub, base, prog, deadline - 120)
    except TimeoutError:
        return False                                    # prices still loading: go on in the next run
    rnd = random.Random()
    board = st.get("board") or []
    board = [x for x in board if norm(x["p"], base) == x["p"]]           # old rows with ignored settings: dropped
    seen = {tuple(sorted(x["p"].items())) for x in board}
    by, min_n = st.get("by") or "t", int(st.get("minN") or 30)
    runs = 0
    left = (int(st["maxRuns"]) - int(st.get("tried") or 0)) if st.get("maxRuns") else None
    tries = 0
    while time.time() < deadline - 45 and (left is None or runs < left) and tries < 20000:
        tries += 1
        p = {k: rnd.choice(SPACE[k]) for k in keys}
        if rnd.random() < 0.5 and board:                # half the time: a nearby variant of a good one
            p = dict(rnd.choice(board[:10])["p"])
            k = rnd.choice(keys)
            p[k] = rnd.choice(SPACE[k])
        p = norm(p, base)
        if p is None:
            continue
        sig = tuple(sorted(p.items()))
        if sig in seen:
            continue
        seen.add(sig)
        c = clean({**base, **p})
        ss = split_stats(trades(syms, c), c["split"])
        sc = score(ss["train"], by, min_n)
        runs += 1
        if sc is not None:
            board.append({"p": p, "score": round(sc, 4), "train": ss["train"], "test": ss["test"], "all": ss["all"]})
            board.sort(key=lambda x: -x["score"])
            board = board[:60]
        if runs % 5 == 0:
            st = store.get_json(_k(sub, "opt")) or st
            if st.get("stop"):
                break
            st.update(board=board, tried=int(st.get("tried") or 0) + 5)
            store.put_json(_k(sub, "opt"), st)
            prog(f"Optimizer: {st['tried']} tried, best {board[0]['score'] if board else '—'}")
    st = store.get_json(_k(sub, "opt")) or st
    st.update(board=board, tried=int(st.get("tried") or 0) + runs % 5)
    if left is not None and runs >= left:
        st["stop"] = True
    done = st.get("stop") or (st.get("maxRuns") and st["tried"] >= st["maxRuns"])
    if done:
        st["running"] = False
    store.put_json(_k(sub, "opt"), st)
    return bool(done)


def opt_start(sub, cfg, keys=None, by="t", min_n=30, restart=False, runs=None):
    import jobs
    c = clean(cfg)
    keys = [k for k in (keys or []) if k in SPACE]
    st = store.get_json(_k(sub, "opt")) or {}
    fixed = [k for k in DEFAULT if k not in SPACE]
    if restart or not st.get("cfg") or any(st["cfg"].get(k) != c[k] for k in fixed) or sorted(st.get("keys") or []) != sorted(keys) \
            or st.get("by") != by or int(st.get("minN") or 30) != int(min_n):
        st = {"board": [], "tried": 0}
    st.update(cfg=c, keys=keys, by=by, minN=int(min_n), stop=False, running=True, maxRuns=int(runs) if runs else None, at=iso(now_ny()))
    store.put_json(_k(sub, "opt"), st)
    return jobs.start(sub, "sdcopt", "sdcopt", {})


def opt_stop(sub):
    st = store.get_json(_k(sub, "opt")) or {}
    st["stop"] = True
    store.put_json(_k(sub, "opt"), st)
    return {"ok": True}


def view(sub):
    import jobs
    st = store.get_json(_k(sub, "run")) or {}
    o = store.get_json(_k(sub, "opt")) or {}
    return {"cfg": clean(st.get("cfg")), "res": store.get_json(_k(sub, "res")), "job": jobs.status(sub, "sdc"), "default": DEFAULT,
            "space": SPACE, "opt": {"board": o.get("board") or [], "tried": o.get("tried") or 0, "keys": o.get("keys") or [], "by": o.get("by") or "t",
                                    "minN": o.get("minN") or 30, "running": o.get("running"), "job": jobs.status(sub, "sdcopt")}}
