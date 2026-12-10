"""Swing -> Confidence diagonal: the thinkorswim "VwapVolumeADRFVGstrategy" confidence (-100..+100, the candle colors)
on daily bars, and a call diagonal opened on its signal.

Signal (at a daily close), all of:
  - the candles turned from red to green / light green / yellow within the last `win` sessions (and are not red now),
  - an active bearish FVG was cancelled while a bullish FVG is active, within the last `win` sessions,
  - the close is above the 21-day EMA.
Trade (one at a time per symbol, 1 contract):
  - buy a call of delta `longDelta` on the monthly expiry closest to `longDte` days, held to its expiration, or
    (exit = "signal") closed with the short at the first close with a bearish FVG active, red candles or no bullish FVG
    active (then a bullish FVG must be active and no bearish one at the entry);
  - sell a call of delta `shortDelta` on the closest weekly (Friday at least `shortMinDte` days away, not after the long);
    bought back once `take`% of its premium is earned (else it expires / settles at intrinsic), then the next weekly is sold.
Options are priced with Black-Scholes: IV = 30-day realized volatility x `ivMult`; `spread`% of each price is paid as the
bid/ask spread (half on each side) plus `fee` per contract. Prices: Alpaca daily bars (split adjusted).

The confidence (ported line by line from the TOS study; inertiaTS = the 20/40/70-day linear-regression value; its
HighestAll offset is a constant so only "rising" matters): regime points from the inertia colors, the daily High-Volume Close
(HVC) and its ADR bands, the VWAP anchored at each HVC change, the FVG memory (gap > 33% of the 20-day ATR, ended by a
close through it), and the SPY / sector-ETF confidence (0-100). Colors: >20 green, 0..20 light green, -20..0 yellow,
< -20 red, exactly 0 dark red (counted as red)."""
import math
from datetime import date, timedelta

import store
from util import BadRequest, iso, now_ny

FROM = "2018-01-01"
DEFAULT = {"symbols": "", "from": "2019-01-01", "win": 5, "longDelta": 0.60, "longDte": 60, "longDteMin": 40, "shortDelta": 0.20,
           "shortMinDte": 3, "take": 75.0, "ivMult": 1.15, "spread": 4.0, "fee": 0.65, "ema": 21, "exit": "signal",
           "ivSource": "uw", "chanLen": 500, "sizing": "auto", "split": "2023-01-01", "sizeTable": "", "maxSize": 2.0}
# sizing grid: IV rank groups x the close's place in the std-dev channel (σ), at the entry
IVR_G = [(0, 20), (20, 50), (50, 80), (80, 101)]
Z_G = [(-99, -2), (-2, 0), (0, 2), (2, 99)]
SECTORS = {
    "XLK": "AAPL MSFT NVDA AVGO CRM ADBE AMD INTC CSCO TXN QCOM ORCL MU NOW PANW LRCX KLAC AMAT APP DDOG",
    "XLY": "AMZN TSLA HD MCD NKE LOW SBUX TJX BKNG TGT MAR GM F ROST EBAY",
    "XLU": "NEE DUK SO D AEP EXC XEL SRE ED WEC PEG EIX PNW",
    "XLV": "LLY UNH JNJ MRK TMO ABT ABBV MDT BMY PFE DHR GILD AMGN ISRG ZTS SYK HUM CVS",
    "XLB": "LIN APD SHW ECL NEM NUE FCX DOW DD MLM VMC ALB NTR BLL IP CF FMC",
    "XLF": "JPM BAC WFC GS MS BLK AXP C SCHW CME PNC USB CB AIG BK TFC",
}
SECTOR_OF = {s: etf for etf, names in SECTORS.items() for s in names.split()}


def clean(c):
    c = dict(c or {})
    out = {}
    for k, v in DEFAULT.items():
        x = c.get(k, v)
        if isinstance(v, str):
            out[k] = str(x or v)
        else:
            try:
                out[k] = type(v)(x)
            except (TypeError, ValueError):
                out[k] = v
    out["win"] = max(1, min(30, out["win"]))
    out["longDelta"] = max(0.3, min(0.95, out["longDelta"]))
    out["shortDelta"] = max(0.05, min(0.5, out["shortDelta"]))
    out["longDte"] = max(14, min(400, out["longDte"]))
    out["longDteMin"] = max(7, min(out["longDte"], out["longDteMin"]))
    out["shortMinDte"] = max(1, min(14, out["shortMinDte"]))
    out["take"] = max(0.0, min(100.0, out["take"]))
    out["ivMult"] = max(0.3, min(4.0, out["ivMult"]))
    out["spread"] = max(0.0, min(50.0, out["spread"]))
    out["ema"] = max(2, min(200, out["ema"]))
    out["exit"] = out["exit"] if out["exit"] in ("signal", "expiry") else "signal"
    out["ivSource"] = out["ivSource"] if out["ivSource"] in ("uw", "realized") else "uw"
    out["sizing"] = out["sizing"] if out["sizing"] in ("flat", "auto", "table") else "auto"
    out["chanLen"] = max(50, min(2000, out["chanLen"]))
    out["maxSize"] = max(1.0, min(5.0, out["maxSize"]))
    tb = []
    for x in str(out["sizeTable"] or "").split(","):
        try:
            tb.append(max(0.0, min(out["maxSize"], float(x))))
        except ValueError:
            tb.append(1.0)
    out["sizeTable"] = ",".join(f"{x:g}" for x in (tb + [1.0] * 16)[:16])
    syms = []
    for s in str(out["symbols"]).replace(";", ",").replace(" ", ",").upper().split(","):
        s = s.strip()
        if s and "/" not in s and s not in syms and len(s) <= 8:
            syms.append(s)
    out["symbols"] = ",".join(syms[:60])
    return out


# ---------------------------------------------------------------- the confidence, on daily bars [[d, o, h, l, c, v], ...]

def _linreg_rising(c, n):
    """ta.linreg(close, n, 0) > its previous value, per day (rolling sums: O(days))."""
    out = [False] * len(c)
    if n < 2:
        return out
    sx = n * (n - 1) / 2
    sxx = (n - 1) * n * (2 * n - 1) / 6
    den = n * sxx - sx * sx
    sy = sky = 0.0
    prev = None
    for i, y in enumerate(c):
        sy += y
        sky += i * y
        if i >= n:
            sy -= c[i - n]
            sky -= (i - n) * c[i - n]
        if i >= n - 1:
            sxy = sky - (i - n + 1) * sy
            sl = (n * sxy - sx * sy) / den
            v = (sy - sl * sx) / n + sl * (n - 1)
            out[i] = prev is not None and v > prev + 1e-12 * abs(v)
            prev = v
    return out


def _tr(b, i):
    h, l = b[i][2], b[i][3]
    if i == 0:
        return h - l
    pc = b[i - 1][4]
    return max(h - l, abs(h - pc), abs(l - pc))


def _sma(xs, n):
    out, s = [None] * len(xs), 0.0
    for i, x in enumerate(xs):
        s += x
        if i >= n:
            s -= xs[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def _ema(xs, n):
    out, e, k = [], None, 2 / (n + 1)
    for x in xs:
        e = x if e is None else e + k * (x - e)
        out.append(e)
    return out


def regime(b):
    c = [x[4] for x in b]
    r = [_linreg_rising(c, n) for n in (70, 40, 20)]
    out = []
    for i in range(len(b)):
        u = [x[i] for x in r]
        ap, an = all(u), not any(u)
        out.append((ap, an, not ap and not an))
    return out


def reg_pts(rg, i, gc):
    if i < 1:
        return 0.0
    (ap, an, iy), (pp, pn, py) = rg[i], rg[i - 1]
    if pn and iy:
        return 2.0
    if py and ap:
        return 1.5
    if ap and pp:
        return gc
    if iy and py:
        return 0.5
    if an and pn:
        return -2.0
    if pn and ap:
        return 1.5
    if py and an:
        return -2.0
    if pp and iy:
        return -1.0
    return 0.0


def hvc(b):
    """The daily High-Volume Close: the close of the last 21-day-highest-volume day (set the day after it)."""
    out, cur = [], None
    for i in range(len(b)):
        if i >= 1:
            j = i - 1
            if j >= 20 and b[j][5] >= max(x[5] for x in b[j - 20:j + 1]):
                cur = b[j][4]
        out.append(cur)
    return out


def fvg(b):
    """TOS FVG memory: [(bearTop, bearBot, bullUp, bullLo, bullNew)] per day (None = no active gap)."""
    trs = _sma([_tr(b, i) for i in range(len(b))], 20)
    bt = bb = ut = ub = None
    out = []
    for i in range(len(b)):
        thr = 0.33 * trs[i] if trs[i] else None
        bear = bull = False
        if i >= 2 and thr is not None:
            g = b[i - 2][3] - b[i][2]
            bear = g > 0 and g > thr
            g = b[i][3] - b[i - 2][2]
            bull = g > 0 and g > thr
        c = b[i][4]
        if bear:
            bt, bb = b[i - 2][3], b[i][2]
        elif bt is not None and c > bt:
            bt = bb = None
        if bull:
            ut, ub = b[i][3], b[i - 2][2]
        elif ub is not None and c < ub:
            ut = ub = None
        out.append((bt, bb, ut, ub, bull, bear))
    return out


def etf_conf(b):
    """{date: 0..100}: the SPY / sector confidence (TOS SymConfFromSeries, daily)."""
    rg, hv, fv = regime(b), hvc(b), fvg(b)
    out = {}
    for i, x in enumerate(b):
        c, h = x[4], hv[i]
        hvp = 1.0 if (h and c > h) else 2.0 if (h and abs(c / h - 1) <= 0.015) else -2.0
        bull, bear = fv[i][4], fv[i][5]
        fp = 3.0 if bull else 0.5 if (not bull and not bear) else 0.0
        raw = reg_pts(rg, i, 2.0) + hvp + fp
        out[x[0]] = round(100 * max(0.0, min(7.0, raw)) / 7)
    return out


def confidence(b, spy, sec):
    """Per day: {conf, color, red, ema, bullA, bearA, fvgFlip, colorFlip}."""
    rg, hv, fv = regime(b), hvc(b), fvg(b)
    ema = _ema([x[4] for x in b], 21)
    out = []
    vs = tp = 0.0
    prev_h = object()
    for i, x in enumerate(b):
        d, o, hi, lo, c, v = x[:6]
        h = hv[i]
        if h != prev_h:
            vs, tp = v, (hi + lo + c) / 3 * v
        else:
            vs += v
            tp += (hi + lo + c) / 3 * v
        prev_h = h
        vw = tp / max(1, vs)
        bt, bb, ut, ub = fv[i][:4]
        bullA, bearA = ut is not None and ub is not None, bt is not None and bb is not None
        above, below = c > vw, c < vw
        near = h is not None and abs(c / h - 1) <= 0.015
        aboveH = h is not None and c > h
        belowH = h is not None and c < h and not near
        reg = reg_pts(rg, i, 3.0)
        sc, xc = spy.get(d, 0), sec.get(d, 0)
        fp = 3.0 if bullA else 0.5 if (not bearA and not bullA) else 0.0
        boost = 0.0
        if bullA:
            lo_, up_ = min(ut, ub), max(ut, ub)
            boost = 2.0 if c > up_ else 1.0 if lo_ <= c <= up_ else 0.0
        hp = 3.0 if aboveH else 1.0 if near else -2.0 if belowH else -1.0
        lv = lambda z: 3 if z >= 80 else 2 if z >= 60 else 0 if z >= 40 else -1
        sv = lambda z: 3 if z <= 20 else 2 if z <= 40 else 0 if z <= 60 else -1
        lr = 0.0 if ((not above and not bullA) or (bearA and not bullA)) else reg + fp + hp + boost + (2 if above else -1) + 0.5 * lv(sc) + 0.2 * lv(xc)
        fs = 3.0 if bearA else 0.5 if (not bearA and not bullA) else 0.0
        bs = 0.0
        if bearA:
            lo_, up_ = min(bt, bb), max(bt, bb)
            bs = 2.0 if c < lo_ else 1.0 if lo_ <= c <= up_ else 0.0
        hs = 3.0 if belowH else 1.0 if near else -2.0 if aboveH else -1.0
        sr = 0.0 if ((not below and not bearA) or (bullA and not bearA)) else -reg + fs + hs + bs + (2 if below else -1) + 0.5 * sv(sc) + 0.2 * sv(xc)
        conf = max(-100, min(100, round(100 * max(0.0, min(18.0, lr)) / 18 - 100 * max(0.0, min(18.0, sr)) / 18)))
        color = "green" if conf > 20 else "lightgreen" if conf > 0 else "yellow" if conf >= -20 and conf < 0 else "red" if conf < -20 else "darkred"
        red = color in ("red", "darkred")
        p = out[-1] if out else None
        out.append({"d": d, "c": c, "conf": conf, "color": color, "red": red, "ema": ema[i], "bullA": bullA, "bearA": bearA,
                    "colorFlip": bool(p and p["red"] and not red), "fvgFlip": bool(p and p["bearA"] and not bearA and bullA),
                    "bull": (min(ut, ub), max(ut, ub)) if bullA else None, "bear": (min(bt, bb), max(bt, bb)) if bearA else None,
                    "hvc": h, "vwap": vw})
    return out


def signals(cf, win):
    """Index list of signal days."""
    sig = []
    for i, x in enumerate(cf):
        if x["red"] or x["c"] <= x["ema"]:
            continue
        w = cf[max(0, i - win + 1):i + 1]
        if any(y["colorFlip"] for y in w) and any(y["fvgFlip"] for y in w):
            sig.append(i)
    return sig


def entry_ok(x, c):
    """With the signal exit, enter only with a bullish FVG active and no bearish one (else it would close at once)."""
    return c["exit"] != "signal" or (x.get("bullA", True) and not x.get("bearA", False))


def exit_now(x):
    return x.get("bearA") or x.get("red") or not x.get("bullA", True)


def why_exit(x):
    return "bearish FVG" if x.get("bearA") else "red candle" if x.get("red") else "no bullish FVG"


# ---------------------------------------------------------------- options

def _rvol(b, i, n=30):
    if i < n + 1:
        return None
    r = [math.log(b[k][4] / b[k - 1][4]) for k in range(i - n + 1, i + 1) if b[k - 1][4] > 0 and b[k][4] > 0]
    if len(r) < n // 2:
        return None
    m = sum(r) / len(r)
    return math.sqrt(sum((x - m) ** 2 for x in r) / max(1, len(r) - 1) * 252)


def _step(S):
    return 0.5 if S < 25 else 1.0 if S < 200 else 2.5 if S < 500 else 5.0


def _rnd(K, S, up):
    st = _step(S)
    return (math.ceil(K / st) if up else round(K / st)) * st


def _yrs(d0, d1):
    return max(0.0, (d1 - d0).days) / 365.0


def weekly(d, min_dte, last):
    """The closest Friday at least `min_dte` days away, not after `last`."""
    f = d + timedelta(days=(4 - d.weekday()) % 7)
    while (f - d).days < min_dte:
        f += timedelta(days=7)
    return f if f <= last else None


def backtest(c, b, cf, ivmap=None):
    """`ivmap` {date: IV (fraction)}: the option prices use that day's implied volatility (Unusual Whales) when there is
    one; else the realized vol x ivMult."""
    import qqqi
    trades, open_ = [], None
    ivmap = ivmap or {}

    def _vol(b_, i_, n=30):                             # noqa: F811 - the IV (as a "realized x mult" stand-in) of day i_
        x = ivmap.get(b_[i_][0])
        if x:
            return x / c["ivMult"]
        return _rvol(b_, i_, n)
    fee, h = c["fee"], c["spread"] / 200
    sig = set(signals(cf, c["win"]))
    i = 0
    n = len(b)
    while i < n:
        d = date.fromisoformat(b[i][0])
        if open_ and c["exit"] == "signal" and i > open_["i"] and exit_now(cf[i]):    # the setup broke: close everything at this close
            S = b[i][4]
            v = _vol(b, i) or open_["iv"] / c["ivMult"]
            iv = max(0.12, v * c["ivMult"])
            s = open_["short"]
            if s:
                ask = qqqi.call_px(S, s["K"], _yrs(d, date.fromisoformat(s["exp"])), iv * 0.95) * (1 + h)
                open_["shortNet"] += s["prem"] - ask
                open_["fees"] += fee
                open_["log"].append([b[i][0], "closed", s["K"], round(s["prem"], 2), round(ask, 2)])
            bid = qqqi.call_px(S, open_["K"], _yrs(d, date.fromisoformat(open_["exp"])), iv) * (1 - h)
            open_["fees"] += fee
            t = _close(open_, b[i][0], S, bid, False)
            t["why"] = why_exit(cf[i])
            trades.append(t)
            open_ = None
            i += 1
            continue
        if i in sig and b[i][0] >= c["from"] and open_ is None and entry_ok(cf[i], c):
            v = _vol(b, i)
            S = b[i][4]
            if v:
                iv = max(0.12, v * c["ivMult"])
                le = qqqi.monthly_expiry(d, c["longDte"], c["longDteMin"])
                T = _yrs(d, le)
                K = _rnd(qqqi.strike_for_delta(S, T, iv, c["longDelta"], False), S, False)
                debit = qqqi.call_px(S, K, T, iv) * (1 + h)
                open_ = {"sym": None, "i": i, "entry": b[i][0], "S0": S, "K": K, "exp": le.isoformat(), "debit": debit, "iv": iv,
                         "short": None, "shorts": 0, "won": 0, "itm": 0, "shortNet": 0.0, "fees": fee, "log": []}
        if open_:
            S = b[i][4]
            le = date.fromisoformat(open_["exp"])
            v = _vol(b, i) or open_["iv"] / c["ivMult"]
            iv = max(0.12, v * c["ivMult"])
            s = open_["short"]
            if s:                                       # manage the short call
                se = date.fromisoformat(s["exp"])
                if d >= se:
                    pay = max(0.0, S - s["K"])
                    open_["shortNet"] += s["prem"] - pay
                    open_["itm"] += 1 if pay > 0 else 0
                    open_["won"] += 1 if pay < s["prem"] else 0
                    open_["log"].append([b[i][0], "expired", s["K"], round(s["prem"], 2), round(pay, 2)])
                    open_["short"] = s = None
                else:
                    ask = qqqi.call_px(S, s["K"], _yrs(d, se), iv * 0.95) * (1 + h)   # shorter-dated, out of the money: a little less IV
                    if c["take"] > 0 and ask <= s["prem"] * (1 - c["take"] / 100):
                        open_["shortNet"] += s["prem"] - ask
                        open_["fees"] += fee
                        open_["won"] += 1
                        open_["log"].append([b[i][0], "take", s["K"], round(s["prem"], 2), round(ask, 2)])
                        open_["short"] = s = None
                        s = "wait"                      # the next weekly is sold at the next session
            if d >= le:                                 # the long expires: settle
                if isinstance(s, dict):
                    pay = max(0.0, S - s["K"])
                    open_["shortNet"] += s["prem"] - pay
                    open_["itm"] += 1 if pay > 0 else 0
                    open_["won"] += 1 if pay < s["prem"] else 0
                long_end = max(0.0, S - open_["K"])
                t = _close(open_, b[i][0], S, long_end, False)
                t["why"] = "expiration"
                trades.append(t)
                open_ = None
            elif s is None:                             # sell the closest weekly
                se = weekly(d, c["shortMinDte"], le)
                if se:
                    T = _yrs(d, se)
                    K = _rnd(qqqi.strike_for_delta(S, T, iv * 0.95, c["shortDelta"], False), S, True)
                    K = max(K, open_["K"])
                    prem = qqqi.call_px(S, K, T, iv * 0.95) * (1 - h)
                    if prem >= 0.05:
                        open_["short"] = {"K": K, "exp": se.isoformat(), "prem": prem, "at": b[i][0]}
                        open_["shorts"] += 1
                        open_["fees"] += fee
        i += 1
    if open_:                                           # still open: marked at the last close
        S, d = b[-1][4], date.fromisoformat(b[-1][0])
        v = _vol(b, n - 1) or open_["iv"] / c["ivMult"]
        iv = max(0.12, v * c["ivMult"])
        long_mark = qqqi.call_px(S, open_["K"], _yrs(d, date.fromisoformat(open_["exp"])), iv) * (1 - h)
        s = open_["short"]
        if s:
            open_["shortNet"] += s["prem"] - qqqi.call_px(S, s["K"], _yrs(d, date.fromisoformat(s["exp"])), iv * 0.95) * (1 + h)
        t = _close(open_, b[-1][0], S, long_mark, True)
        t["shortNow"] = {"K": s["K"], "exp": s["exp"], "prem": round(s["prem"], 2)} if s else None
        trades.append(t)
    return trades


def _close(o, d, S, long_end, is_open):
    pnl = 100 * (long_end - o["debit"] + o["shortNet"]) - o["fees"] - (0 if is_open else 0)
    return {"entry": o["entry"], "exit": d, "open": is_open, "S0": round(o["S0"], 2), "S1": round(S, 2), "K": o["K"], "exp": o["exp"],
            "debit": round(o["debit"], 2), "longEnd": round(long_end, 2), "shortNet": round(o["shortNet"], 2), "shorts": o["shorts"],
            "won": o["won"], "itm": o["itm"], "fees": round(o["fees"], 2), "pnl": round(pnl, 2),
            "ret": round(pnl / (100 * o["debit"]), 4) if o["debit"] > 0 else None,
            "days": (date.fromisoformat(d) - date.fromisoformat(o["entry"])).days, "log": o["log"][-30:]}


# ---------------------------------------------------------------- run

def _k(sub, what):
    return f"diag/u/{sub}/{what}"


def _bars(sub, sym):
    import fundamentals as F
    try:
        b = F.prices(sub, sym, FROM, max_age_h=18)
    except Exception:
        return None
    return [x[:6] for x in b if x[0] >= FROM and x[2] and x[3] and x[4] and len(x) >= 6]


def run(sub, c, prog=lambda m: None):
    syms = [s for s in c["symbols"].split(",") if s]
    if not syms:
        raise BadRequest("No symbols: add some to the workspace watchlist (or type them).")
    etfs = {}
    for e in ["SPY"] + sorted({SECTOR_OF[s] for s in syms if s in SECTOR_OF}):
        prog(f"Loading {e}…")
        eb = _bars(sub, e)
        etfs[e] = etf_conf(eb) if eb else {}
    rows, trades, today, missing = [], [], [], []
    tok, notes = None, []
    try:
        import uwhales
        tok = uwhales.token(sub)
    except Exception as e:
        notes.append(f"No Unusual Whales IV ({str(e)[:80]}): IV = realized x {c['ivMult']}, no IV rank.")
    for k, s in enumerate(syms):
        prog(f"{s} ({k + 1}/{len(syms)})…")
        b = _bars(sub, s)
        if not b or len(b) < 120:
            missing.append(s)
            continue
        sec = SECTOR_OF.get(s, "SPY")
        cf = confidence(b, etfs.get("SPY") or {}, etfs.get(sec) or {})
        ivr, ivmap = {}, {}
        if tok:
            try:
                import ivstudy
                for r_ in ivstudy.series(sub, tok, s):          # [date, close, rank, iv]
                    ivr[r_[0]] = r_[2]
                    if r_[3]:
                        ivmap[r_[0]] = r_[3] / 100 if r_[3] > 3 else r_[3]
            except Exception as e:
                notes.append(f"{s}: no IV history ({str(e)[:60]})")
        try:
            import ivstudy
            import sdc
            zmap = ivstudy.chan_z(sdc.prices(sub, s), c["chanLen"])
        except Exception:
            zmap = {}
        ts = backtest(c, b, cf, ivmap if c["ivSource"] == "uw" else None)
        for t in ts:
            t["sym"] = s
            t["ivr"] = _last_on(ivr, t["entry"])
            z = zmap.get(t["entry"])
            t["z"] = z[0] if z else None
        trades += ts
        x = cf[-1]
        sig = signals(cf, c["win"])
        w = cf[-c["win"]:]
        today.append({"sym": s, "d": x["d"], "c": x["c"], "conf": x["conf"], "color": x["color"], "aboveEma": x["c"] > x["ema"],
                      "ema": round(x["ema"], 2), "colorFlip": any(y["colorFlip"] for y in w), "fvgFlip": any(y["fvgFlip"] for y in w),
                      "bull": x["bull"], "bear": x["bear"], "signal": bool(sig and sig[-1] == len(cf) - 1 and entry_ok(x, c)),
                      "lastSignal": cf[sig[-1]]["d"] if sig else None, "sector": sec,
                      "exitNow": bool(exit_now(x)), "ivr": _last_on(ivr, x["d"]), "z": (zmap.get(x["d"]) or (None,))[0],
                      "open": next((t for t in ts if t["open"]), None)})
        closed = [t for t in ts if not t["open"]]
        rows.append({"sym": s, **_stats(closed), "open": sum(1 for t in ts if t["open"])})
    closed = [t for t in trades if not t["open"]]
    trades.sort(key=lambda t: t["entry"])
    size = sizing(closed, c)
    for t in trades:
        t["size"] = size["mult"](t)
    curve, cum = [], 0.0
    for t in sorted(closed, key=lambda t: t["exit"]):
        cum += t["pnl"]
        curve.append([t["exit"], round(cum, 2)])
    today.sort(key=lambda x: (not x["signal"], -x["conf"]))
    for x in today:                                     # the size the rule gives a signal today
        if x["signal"]:
            x["size"] = size["mult"]({"ivr": x.get("ivr"), "z": x.get("z")})
    return {"cfg": c, "at": iso(now_ny()), "stats": _stats(closed), "bySym": rows, "trades": trades[-500:], "today": today,
            "curve": curve, "missing": missing, "years": _years(closed), "sizing": {k: v for k, v in size.items() if k != "mult"},
            "notes": notes[:12]}


def _last_on(m, d):
    """The value on day d, else the last one before it (within 5 days)."""
    if d in m:
        return m[d]
    best = None
    for k in m:
        if k < d and (best is None or k > best):
            best = k
    return m[best] if best and (date.fromisoformat(d) - date.fromisoformat(best)).days <= 5 else None


def _cellof(t):
    """(IVR group, channel zone) of a trade's entry; None when unknown."""
    if t.get("ivr") is None or t.get("z") is None:
        return None
    gi = next((k for k, (a, b) in enumerate(IVR_G) if a <= t["ivr"] < b), None)
    zi = next((k for k, (a, b) in enumerate(Z_G) if a <= t["z"] < b), None)
    return None if gi is None or zi is None else gi * len(Z_G) + zi


def sizing(closed, c):
    """Contracts per trade from the IV rank and the channel zone at the entry.
    flat: 1. table: the 16 multipliers typed (IVR rows x zone columns). auto: from the trades before `split` only (no look
    ahead): cell multiplier = 1 + (cell's average return - all's) / the returns' spread, 0..maxSize, needing 5+ trades
    (else 1). Reports the grid, and flat vs sized on the test period (from `split`)."""
    cells = [[] for _ in range(len(IVR_G) * len(Z_G))]
    for t in closed:
        k = _cellof(t)
        if k is not None and t["ret"] is not None:
            cells[k].append(t)
    train = [t for t in closed if t["entry"] < c["split"] and t["ret"] is not None]
    rs = [t["ret"] for t in train]
    mu = sum(rs) / len(rs) if rs else 0.0
    sd = math.sqrt(sum((x - mu) ** 2 for x in rs) / max(1, len(rs) - 1)) if len(rs) > 1 else 0.0
    auto = []
    for k in range(len(cells)):
        tr = [t["ret"] for t in cells[k] if t["entry"] < c["split"]]
        if len(tr) >= 5 and sd > 0:
            auto.append(round(max(0.0, min(c["maxSize"], 1 + (sum(tr) / len(tr) - mu) / sd)), 2))
        else:
            auto.append(1.0)
    table = [float(x) for x in c["sizeTable"].split(",")]
    mults = auto if c["sizing"] == "auto" else table if c["sizing"] == "table" else [1.0] * len(cells)

    def mult(t):
        k = _cellof(t)
        return 1.0 if k is None else mults[k]
    grid = []
    for k, g in enumerate(cells):
        rr = [t["ret"] for t in g]
        grid.append({"ivr": list(IVR_G[k // len(Z_G)]), "z": list(Z_G[k % len(Z_G)]), "n": len(g),
                     "win": round(sum(1 for x in rr if x > 0) / len(rr), 3) if rr else None, "avgRet": round(sum(rr) / len(rr), 4) if rr else None,
                     "pnl": round(sum(t["pnl"] for t in g), 2), "auto": auto[k], "used": mults[k]})

    def perf(ts, sized):
        pts = sorted(ts, key=lambda t: t["exit"])
        cum = pk = mdd = 0.0
        cap = 0.0
        for t in pts:
            m = mult(t) if sized else 1.0
            cum += t["pnl"] * m
            pk = max(pk, cum)
            mdd = min(mdd, cum - pk)
            cap += 100 * t["debit"] * m
        n = sum(1 for t in pts if (mult(t) if sized else 1.0) > 0)
        return {"n": n, "pnl": round(cum, 2), "mdd": round(mdd, 2), "onDebit": round(cum / cap, 4) if cap else None}
    test = [t for t in closed if t["entry"] >= c["split"]]
    return {"mode": c["sizing"], "grid": grid, "ivrG": IVR_G, "zG": Z_G, "split": c["split"], "tagged": sum(len(g) for g in cells),
            "flat": perf(closed, False), "sized": perf(closed, True), "testFlat": perf(test, False), "testSized": perf(test, True), "mult": mult}


def _stats(ts):
    if not ts:
        return {"n": 0}
    w = [t for t in ts if t["pnl"] > 0]
    gl = -sum(t["pnl"] for t in ts if t["pnl"] < 0)
    return {"n": len(ts), "win": round(len(w) / len(ts), 3), "pnl": round(sum(t["pnl"] for t in ts), 2),
            "avgRet": round(sum(t["ret"] or 0 for t in ts) / len(ts), 4), "pf": round(sum(t["pnl"] for t in w) / gl, 2) if gl > 0 else None,
            "avgDays": round(sum(t["days"] for t in ts) / len(ts), 1), "shortNet": round(100 * sum(t["shortNet"] for t in ts), 2),
            "longPl": round(100 * sum(t["longEnd"] - t["debit"] for t in ts), 2), "shorts": sum(t["shorts"] for t in ts),
            "takeRate": round(sum(t["won"] for t in ts) / max(1, sum(t["shorts"] for t in ts)), 3)}


def _years(ts):
    out = {}
    for t in ts:
        y = t["exit"][:4]
        o = out.setdefault(y, {"year": y, "n": 0, "pnl": 0.0, "w": 0})
        o["n"] += 1
        o["pnl"] = round(o["pnl"] + t["pnl"], 2)
        o["w"] += 1 if t["pnl"] > 0 else 0
    return sorted(out.values(), key=lambda x: x["year"])


def run_job(sub, prog, deadline):
    st = store.get_json(_k(sub, "run")) or {}
    store.put_json(_k(sub, "res"), run(sub, clean(st.get("cfg")), prog))
    return True


def run_start(sub, cfg):
    import jobs
    c = clean(cfg)
    store.put_json(_k(sub, "run"), {"cfg": c, "at": iso(now_ny())})
    return jobs.start(sub, "diag", "diagrun", {})


def view(sub):
    import jobs
    st = store.get_json(_k(sub, "run")) or {}
    return {"cfg": clean(st.get("cfg")), "res": store.get_json(_k(sub, "res")), "job": jobs.status(sub, "diag"), "default": DEFAULT}
