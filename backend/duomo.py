"""Swing -> Duomo: the Duomo Method v1 (spec: project doc duomo/spec.md), backtested on the forex majors.

Data: Dukascopy free 1-hour BID candles, one file a month (shared store "duomo/h1/{PAIR}/{YYYY-MM}"), 2016 on.
Working timeframe H1; higher timeframe H4 (4-hour candles from 17:00 New York, the forex day); macro = the H4 structure.

Levels (each with a family, the waves it's built from, a strength):
  swing      zig zag pivots (threshold zz x ATR, confirmed only once price has turned by it: no look-ahead); the level sits at
             the pivot candle's body edge, at the wick for a doji or an abnormally long wick (spec 1.6); kept: the last
             `swingKeep` pivots + the major ones (wave >= 2x the median) for `majorLife` bars; a later pivot at it revives it
  darvas     Duomo variation on bodies: a close outside + a close back within 3 candles extends the box; 3 closes outside
             -> a new box (one side = the broken side, the other = the new extreme); tiny boxes (< 0.5 ATR) unused
  sd         supply / demand: the last opposite-colour candle before a burst of >= sdMove x ATR within 3 candles that
             closes beyond the last structure point; zone = that candle wick to wick; zones over sdMax x ATR dropped;
             retired after 3 retests or `sdLife` bars
  rz         reversal zone: >= 3 pivots whose [body edge, wick] ranges can all be touched by a band <= rzMax x ATR, but not by
             one line (else a swing explains it); kept only if the candles in it are more erratic (wick share) than the
             norm by rzErr; retired after `rzLife` bars without a new pivot in it
  ema        the 13 EMA (of the previous candle)
  fib        ABCD (spec 4.x): A -> B a zig zag leg (>= the median wave); its 38.2-78.6 retracements are one-way levels
             toward C; C (30-90% back) must be confirmed on one of them (Type 1/2/3); then the 127.2 and 161.8 extensions of A -> B (D) are levels, one way only (toward D: a bearish A -> B gives longs at
             D), until two closes in a row through them, a close back beyond A, or `fibLife` bars
Confirmations at each closed candle (spec 2.1; tol = tol x ATR):
  Type 1  wick reaches the level, closes back on the approach side      Type 2  pierces, closes ON the level
  Type 3  the previous candle closed past the level, this one closes back across
  zones: a failure anywhere in the zone counts (edge or inside).
A setup = a double confirmation (or a single, if `single` is on): two confirmations the same way from independent waves,
on this candle, the previous candle (not broken / completed), or an H4 candle that closed within the last 4 hours.
Filters: with the H4 structure (`macro`), no H4 confirmation the other way, no herd candle (range > herd x ATR) in the last 3
candles. Entry: the next candle's open. Stop: beyond the setup candles' wick (setup break) + buf x ATR.
Target: the next significant level on the clear side (>= 0.5 ATR away, reward >= minRR x risk), else no trade.
Management: fixed (stop / target) and context (at the target: a close beyond it -> stop to it, next level becomes the target;
a close back -> exit; a lower low (long) / higher high (short) on H1 -> exit all; the opposite confirmation -> exit).
Costs: spread + slip (pips) each trade, in R.
Probe trades (`probe` x the normal size, its R scaled): an unconfirmed trend line in the setup, against / weak structure
(`macro` = probe; with = skip those, any = ignore the structure), or a major level (higher timeframe or an unbroken significant
swing) within 1 ATR against the entry. Minimum reward 2 R to the trade move potential (`minRR`: the risk module's starting rule; the FAQ's rule of thumb is 3).
Stats: drawdown in R and in % of the account at 1 % risk a full trade; the longest losing streak and its odds."""
import bisect
import lzma
import math
import struct
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta, timezone

import store
from util import BadRequest, iso, now_ny

PAIRS = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD"]
SPREAD = {"EURUSD": 0.8, "GBPUSD": 1.2, "USDJPY": 0.9, "AUDUSD": 1.0, "USDCAD": 1.5, "USDCHF": 1.5, "NZDUSD": 1.6}
FROM = "2016-01"
FETCH = None                                   # tests: function(pair, y, m) -> [[t, o, h, l, c, v]]
LAST_ERR = ""                                  # why the last Dukascopy download failed
DEFAULT = {"pairs": ",".join(PAIRS), "start": "2016-01-01", "split": "2022-01-01", "zz": 2.0, "tol": 0.1, "single": False,
           "macro": "probe", "herd": 3.0, "buf": 0.1, "minRR": 2.0, "slip": 0.3, "swingKeep": 8, "majorLife": 1500,
           "sdMove": 2.5, "sdMax": 1.2, "sdLife": 600, "rzMax": 0.6, "rzErr": 1.1, "rzLife": 800, "noRzSwing": True,
           "maxHold": 240, "families": "swing,darvas,sd,rz,ema", "tfs": "W1,D1,H4,H1", "work": "H1", "structTf": "H4",
           "veto": True, "tgtHigher": True, "fib": True, "fibLife": 400, "trend": True, "tlLife": 600, "tlSteep": 0.25, "probe": 0.5, "stopMode": "setup", "acct": 10000.0, "riskPct": 1.0, "zzMacro": 5.0, "far": 8.0}


def pip(pair):
    return 0.01 if pair.endswith("JPY") else 0.0001


def pip_value(pair, rate):
    """USD per pip for one standard lot (100,000 of the base): quote USD -> pip x 100,000 ($10); base USD -> pip / rate x
    100,000 (USDJPY at 136.06: $7.35); crosses: approximated as quote-currency value / rate (no cross rate fetched)."""
    p_ = pip(pair)
    if pair.endswith("USD"):
        return p_ * 100000
    return p_ / rate * 100000 if rate else None


def lots(pair, rate, stop_pips, acct, risk_pct):
    """Position size (standard lots) = money at risk / stop pips / USD per pip per lot (the hard stop's distance)."""
    pv = pip_value(pair, rate)
    if not pv or stop_pips <= 0:
        return None
    return round(acct * risk_pct / 100 / stop_pips / pv, 2)


# ---------------------------------------------------------------- data

def _fetch(pair, y, m, tries=4, timeout=40):
    """[[t (unix s), o, h, l, c, v]] of one month of H1 BID candles; [] for none; None on failure."""
    if FETCH:
        return FETCH(pair, y, m)
    global LAST_ERR
    u = f"https://datafeed.dukascopy.com/datafeed/{pair}/{y}/{m - 1:02d}/BID_candles_hour_1.bi5"
    for k in range(tries):
        try:
            b = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)", "Accept": "*/*"}), timeout=timeout).read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            LAST_ERR = f"HTTP {e.code}"
            time.sleep(1 + 2 * k)
        except Exception as e:
            LAST_ERR = f"{type(e).__name__}: {str(e)[:80]}"
            time.sleep(1 + 2 * k)
    else:
        return None
    if not b:
        return []
    raw = lzma.decompress(b)
    div = 1e3 if pair.endswith("JPY") else 1e5
    t0 = int(datetime(y, m, 1, tzinfo=timezone.utc).timestamp())
    out = []
    for i in range(0, len(raw) - 23, 24):
        t, o, c, lo, hi, v = struct.unpack(">iiiiif", raw[i:i + 24])
        if v > 0:
            out.append([t0 + t, o / div, hi / div, lo / div, c / div, round(v, 2)])
    return out


def _months(through=None):
    t = through or now_ny().date()
    y, m = int(FROM[:4]), int(FROM[5:7])
    out = []
    while (y, m) <= (t.year, t.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def update(pairs, prog, deadline):
    """Download what's missing (past months once; the current month every run). True when complete."""
    today = now_ny().date()
    jobs = []
    for p in pairs:
        have = store.get_json(f"duomo/h1/{p}/_have") or []
        for (y, m) in _months():
            cur = (y, m) == (today.year, today.month)
            if cur or f"{y:04d}-{m:02d}" not in have:
                jobs.append((p, y, m, cur))
    if not jobs:
        return True
    prog(f"Downloading {len(jobs)} months of H1 candles…")
    done = {}
    for k in range(0, len(jobs), 16):
        if time.time() > deadline:
            break
        part = jobs[k:k + 16]
        with ThreadPoolExecutor(8) as ex:
            got = list(ex.map(lambda j: (j, _fetch(j[0], j[1], j[2])), part))
        for (p, y, m, cur), rows in got:
            if rows is None:
                continue
            store.put_json(f"duomo/h1/{p}/{y:04d}-{m:02d}", rows)
            if not cur:
                done.setdefault(p, []).append(f"{y:04d}-{m:02d}")
        prog(f"Downloaded {min(k + 16, len(jobs))} / {len(jobs)} months…")
    for p, ms in done.items():
        have = store.get_json(f"duomo/h1/{p}/_have") or []
        store.put_json(f"duomo/h1/{p}/_have", sorted(set(have) | set(ms)))
    return time.time() <= deadline


_CACHE = {}


def bars(pair, start="2016-01-01"):
    ms = [f"{y:04d}-{m:02d}" for (y, m) in _months() if f"{y:04d}-{m:02d}" >= start[:7]]
    key = (pair, start, ms[-1] if ms else "", int(time.time() // 300))
    if key in _CACHE:
        return _CACHE[key]
    with ThreadPoolExecutor(8) as ex:
        parts = list(ex.map(lambda k: store.get_json(f"duomo/h1/{pair}/{k}") or [], ms))
    out = sorted((r for p in parts for r in p if r[1] > 0), key=lambda r: r[0])
    _CACHE.clear()
    _CACHE[key] = out
    return out


FETCH1 = None                                  # tests: function(pair, day) -> [[t, o, h, l, c, v]] 1-minute rows


def _fetch_m1(pair, day):
    """One day of Dukascopy 1-minute BID candles (the day file starts 00:00 UTC). [] for none, None on failure."""
    if FETCH1:
        return FETCH1(pair, day)
    u = f"https://datafeed.dukascopy.com/datafeed/{pair}/{day.year}/{day.month - 1:02d}/{day.day:02d}/BID_candles_min_1.bi5"
    for k in range(4):
        try:
            b = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=40).read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            time.sleep(1 + 2 * k)
        except Exception:
            time.sleep(1 + 2 * k)
    else:
        return None
    if not b:
        return []
    raw = lzma.decompress(b)
    div = 1e3 if pair.endswith("JPY") else 1e5
    t0 = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())
    out = []
    for i in range(0, len(raw) - 23, 24):
        t, o, c, lo, hi, v = struct.unpack(">iiiiif", raw[i:i + 24])
        if v > 0:
            out.append([t0 + t, o / div, hi / div, lo / div, c / div, round(v, 2)])
    return out


def _m15_of(rows):
    out = []
    for r in rows:
        k = r[0] - r[0] % 900
        if out and out[-1][0] == k:
            o = out[-1]
            o[2] = max(o[2], r[2]); o[3] = min(o[3], r[3]); o[4] = r[4]; o[5] = round(o[5] + r[5], 2)
        else:
            out.append([k, r[1], r[2], r[3], r[4], r[5]])
    return out


def update15(pair, months, prog, deadline):
    """15-minute candles for the months asked (built from the minute files, one month a stored file). True when done."""
    have = set(store.get_json(f"duomo/m15/{pair}/_have") or [])
    today = now_ny().date()
    cur = f"{today.year:04d}-{today.month:02d}"
    todo = [m for m in months if m not in have and m <= cur]
    for ym in todo:
        if time.time() > deadline:
            return False
        y, m = int(ym[:4]), int(ym[5:7])
        d, days = date(y, m, 1), []
        while d.month == m and d <= today:
            if d.weekday() != 5:                           # no Saturday session
                days.append(d)
            d += timedelta(days=1)
        with ThreadPoolExecutor(12) as ex:
            got = list(ex.map(lambda x: _fetch_m1(pair, x), days))
        if any(g is None for g in got):
            continue                                       # try again next run
        rows = _m15_of([r for g in got for r in g])
        store.put_json(f"duomo/m15/{pair}/{ym}", rows)
        if ym != cur:
            have.add(ym)
            store.put_json(f"duomo/m15/{pair}/_have", sorted(have))
        prog(f"{pair}: 15-minute candles {ym}…")
    return True


def bars15(pair, months):
    with ThreadPoolExecutor(8) as ex:
        parts = list(ex.map(lambda k: store.get_json(f"duomo/m15/{pair}/{k}") or [], months))
    return sorted((r for p_ in parts for r in p_ if r[1] > 0), key=lambda r: r[0])


def _ny_hour(t):
    """Hours since the forex day began (17:00 New York) — DST approximated by the US rule."""
    d = datetime.fromtimestamp(t, timezone.utc)
    y = d.year
    dst0 = datetime(y, 3, 8 + (6 - datetime(y, 3, 8).weekday()) % 7, 7, tzinfo=timezone.utc)
    dst1 = datetime(y, 11, 1 + (6 - datetime(y, 11, 1).weekday()) % 7, 6, tzinfo=timezone.utc)
    off = 4 if dst0 <= d < dst1 else 5
    return (d.hour - off - 17) % 24


# ---------------------------------------------------------------- indicators

def atr(b, n=14):
    out, a = [None] * len(b), None
    for i in range(len(b)):
        tr = b[i][2] - b[i][3] if i == 0 else max(b[i][2] - b[i][3], abs(b[i][2] - b[i - 1][4]), abs(b[i][3] - b[i - 1][4]))
        a = tr if a is None else a + (tr - a) / n
        out[i] = a
    return out


def ema(b, n=13):
    out, e, k = [None] * len(b), None, 2 / (n + 1)
    for i, r in enumerate(b):
        e = r[4] if e is None else e + k * (r[4] - e)
        out[i] = e
    return out


def zigzag(b, A, k):
    """Confirmed pivots: {i (extreme candle), c (confirmation candle), t 'H'/'L', px (wick), lvl (anchor), iv (body edge..wick),
    size (ATR), id}. A pivot is known only from candle c on (price has turned by k x ATR)."""
    piv = []
    if not b:
        return piv
    d, hi, hi_i, lo, lo_i = 0, b[0][2], 0, b[0][3], 0
    for i in range(1, len(b)):
        h, l = b[i][2], b[i][3]
        thr = k * (A[i] or (h - l) or 1e-9)
        if d >= 0 and h > hi:
            hi, hi_i = h, i
        if d <= 0 and l < lo:
            lo, lo_i = l, i
        if d >= 0 and hi - l >= thr and hi_i < i:
            piv.append(_piv(b, A, hi_i, i, "H", piv))
            d, lo, lo_i = -1, l, i
        elif d <= 0 and h - lo >= thr and lo_i < i:
            piv.append(_piv(b, A, lo_i, i, "L", piv))
            d, hi, hi_i = 1, h, i
    return piv


def _piv(b, A, i, c, t, prev):
    o, h, l, cl = b[i][1], b[i][2], b[i][3], b[i][4]
    rng = (h - l) or 1e-9
    body_hi, body_lo = max(o, cl), min(o, cl)
    doji = (body_hi - body_lo) <= 0.15 * rng
    if t == "H":
        wick = h - body_hi
        lvl = h if doji or wick >= 0.6 * rng else body_hi
        iv = (body_hi, h)
        px = h
    else:
        wick = body_lo - l
        lvl = l if doji or wick >= 0.6 * rng else body_lo
        iv = (l, body_lo)
        px = l
    size = abs(px - prev[-1]["px"]) / (A[i] or rng) if prev else 0.0
    return {"i": i, "c": c, "t": t, "px": px, "lvl": lvl, "iv": iv, "size": round(size, 2), "id": len(prev)}


def structure_series(piv, n):
    """bull / bear / mixed at each candle, from the last two confirmed highs and lows known then."""
    out, H, L, k = ["mixed"] * n, [], [], 0
    srt = sorted(piv, key=lambda p: p["c"])
    cur = "mixed"
    for i in range(n):
        while k < len(srt) and srt[k]["c"] <= i:
            (H if srt[k]["t"] == "H" else L).append(srt[k]["px"])
            k += 1
            if len(H) >= 2 and len(L) >= 2:
                cur = "bull" if H[-1] > H[-2] and L[-1] > L[-2] else "bear" if H[-1] < H[-2] and L[-1] < L[-2] else "mixed"
        out[i] = cur
    return out


# ---------------------------------------------------------------- levels

def darvas(b, A):
    """Boxes [start, end, top, bottom, id, top candle, bottom candle] on bodies (spec 1.7)."""
    boxes = []
    if not b:
        return boxes
    top, bot, st = max(b[0][1], b[0][4]), min(b[0][1], b[0][4]), 0
    ti = bi = 0
    out_n, out_side, ext, ext_i = 0, 0, None, None
    for i in range(1, len(b)):
        c = b[i][4]
        bh, bl = max(b[i][1], c), min(b[i][1], c)
        if bot <= c <= top:
            if out_n:                                     # back inside within the window: extend to the furthest body
                if out_side > 0:
                    top, ti = ext, ext_i
                else:
                    bot, bi = ext, ext_i
            out_n, ext, ext_i = 0, None, None
            continue
        side = 1 if c > top else -1
        if out_n and side != out_side:
            out_n, ext, ext_i = 0, None, None
        out_side = side
        out_n += 1
        if ext is None or (side > 0 and bh > ext) or (side < 0 and bl < ext):
            ext, ext_i = (bh if side > 0 else bl), i
        if out_n >= 3:                                    # 3 closes outside: a new box (broken side + the new extreme)
            boxes.append([st, i - 3, top, bot, len(boxes), ti, bi])
            if side > 0:
                bot, bi, top, ti = top, ti, ext, ext_i
            else:
                top, ti, bot, bi = bot, bi, ext, ext_i
            st, out_n, ext, ext_i = i - 2, 0, None, None
    boxes.append([st, len(b) - 1, top, bot, len(boxes), ti, bi])
    return boxes


def sd_zones(b, A, piv, P):
    """Supply / demand zones (spec 1.8b): {i (base), from (usable from), lo, hi, dir (+1 demand / -1 supply), id}."""
    out = []
    pc = [p["c"] for p in piv]
    lastH, lastL = {}, {}
    hH = hL = None
    k = 0
    for i in range(len(b)):                               # the last confirmed high / low known at each candle
        while k < len(piv) and piv[k]["c"] <= i:
            if piv[k]["t"] == "H":
                hH = piv[k]["px"]
            else:
                hL = piv[k]["px"]
            k += 1
        lastH[i], lastL[i] = hH, hL
    for i in range(1, len(b) - 3):
        a = A[i] or 1e-9
        for d in (1, -1):
            # the burst: the next 3 candles move >= sdMove ATR from the base close
            far = max(r[2] for r in b[i + 1:i + 4]) if d > 0 else min(r[3] for r in b[i + 1:i + 4])
            if (far - b[i][4]) * d < P["sdMove"] * a:
                continue
            col = b[i][4] - b[i][1]
            if col * d > 0:                               # the base must be the opposite colour (or a small rest candle)
                if abs(col) > 0.3 * (b[i][2] - b[i][3]):
                    continue
            # structure break: the last confirmed pivot the other way, known at the base
            last = lastH[i] if d > 0 else lastL[i]
            if last is None:
                continue
            closes = [r[4] for r in b[i + 1:i + 4]]
            if not any((c - last) * d > 0 for c in closes):
                continue
            lo, hi = b[i][3], b[i][2]
            if hi - lo > P["sdMax"] * a:
                continue
            out.append({"i": i, "from": i + 4, "lo": lo, "hi": hi, "dir": d, "id": len(out)})
    return out


def rev_zones(b, A, piv, P):
    """Reversal zones (spec 1.8): built at each pivot confirmation from the recent pivots."""
    out = []
    wick_share = [((r[2] - r[3]) - abs(r[4] - r[1])) / ((r[2] - r[3]) or 1e-9) for r in b]
    base = sum(wick_share) / max(1, len(wick_share))
    for k, p in enumerate(piv):
        a = A[p["c"]] or 1e-9
        recent = piv[max(0, k - 40):k + 1]
        near = [q for q in recent if min(abs(q["iv"][0] - p["lvl"]), abs(q["iv"][1] - p["lvl"]), 0 if q["iv"][0] <= p["lvl"] <= q["iv"][1] else 9e9) <= P["rzMax"] * a]
        if len(near) < 3:
            continue
        lo_b = min(q["iv"][1] for q in near)              # the tightest band touching every [body edge, wick]
        hi_b = max(q["iv"][0] for q in near)
        if hi_b <= lo_b:
            continue                                      # one line touches them all: a swing explains it
        if hi_b - lo_b > P["rzMax"] * a:
            continue
        lo, hi = lo_b, hi_b
        inside = [wick_share[j] for j in range(max(0, p["c"] - 400), p["c"] + 1) if b[j][3] <= hi and b[j][2] >= lo]
        if len(inside) < 5 or (sum(inside) / len(inside)) < P["rzErr"] * base:
            continue
        ids = {q["id"] for q in near}
        dup = next((z for z in out if z["lo"] <= hi and lo <= z["hi"] and z["to"] >= p["c"]), None)
        if dup:
            dup["src"] |= ids
            dup["lo"], dup["hi"] = min(dup["lo"], lo) if hi - min(dup["lo"], lo) <= P["rzMax"] * a else dup["lo"], max(dup["hi"], hi) if max(dup["hi"], hi) - lo <= P["rzMax"] * a else dup["hi"]
            dup["to"] = p["c"] + int(P["rzLife"])
            continue
        out.append({"from": p["c"], "to": p["c"] + int(P["rzLife"]), "lo": lo, "hi": hi, "src": ids, "n": len(near), "id": len(out)})
    return out


FIB_RET = (0.382, 0.5, 0.618, 0.786)


def fib_levels(b, A, piv, min_size, P):
    """ABCD (see the module doc). The retracements of A -> B (38.2 / 50 / 61.8 / 78.6) are one-way levels against the
    B -> C move from B's confirmation until C is confirmed (or a close beyond A); C counts only if it was confirmed there
    (a Type 1 / 2 / 3 close against B -> C on a retracement within C's turn); then the 127.2 / 161.8 extensions are levels
    toward D."""
    out, n = [], len(b)
    for k in range(1, len(piv)):
        a, b_ = piv[k - 1], piv[k]
        ab = b_["px"] - a["px"]
        if not ab or b_["size"] < min_size:
            continue
        d = 1 if ab < 0 else -1                              # A high -> B low: D below, longs at D; shorts at C
        c = piv[k + 1] if k + 1 < len(piv) else None
        stop = min(c["c"] if c else n - 1, b_["c"] + int(P["fibLife"]))
        for j in range(b_["c"] + 1, min(stop, n - 1) + 1):
            if (d > 0 and b[j][4] > a["px"]) or (d < 0 and b[j][4] < a["px"]):
                stop = j
                break
        rets = [{"lo": a["px"] + ab * (1 - r), "hi": a["px"] + ab * (1 - r), "r": r} for r in FIB_RET]
        for x in rets:
            out.append({"from": b_["c"], "to": stop, "lvl": x["lo"], "r": x["r"], "dir": -d, "src": (a["id"], b_["id"]), "kind": "ret"})
        if not c:
            continue
        retr = (c["px"] - b_["px"]) / -ab
        if not 0.3 <= retr <= 0.9:
            continue
        ok = False
        for j in range(max(2, c["i"] - 1), min(n, c["c"] + 1)):
            tol = P["tol"] * (A[j] or 0)
            if any(x[0] == -d for x in confirmations(b, j, rets, tol)):
                ok = True
                break
        if not ok:
            continue
        for r in (1.272, 1.618):
            lvl = a["px"] + ab * r
            j, out_n, end = c["c"] + 1, 0, min(n - 1, c["c"] + int(P["fibLife"]))
            while j <= end:
                cl = b[j][4]
                if (d > 0 and cl > a["px"]) or (d < 0 and cl < a["px"]):
                    break                                    # back beyond A: the pattern failed
                tol = P["tol"] * (A[j] or 0)
                out_n = out_n + 1 if (d > 0 and cl < lvl - tol) or (d < 0 and cl > lvl + tol) else 0
                if out_n >= 2:
                    break
                j += 1
            out.append({"from": c["c"], "to": j, "lvl": lvl, "r": r, "dir": d, "src": (a["id"], b_["id"], c["id"]), "kind": "ext"})
    out.sort(key=lambda f: f["from"])
    for x, f in enumerate(out):
        f["id"] = x
    return out


TL_TYPES = ("baseline", "standard", "micro")


def trend_lines(b, A, P, piv_std, piv_macro, piv_micro):
    """Trend lines (spec 1.6 / the trend-line module).
    Anchors: two zig zag pivots of the same kind (tops -> a line over the highs, bottoms -> a line under the lows), each at
    the candle body or the wick; tried body-body first, then wick-body, body-wick, wick-wick; valid when no BODY closes
    through the line between the first anchor and the second pivot's confirmation. Touches around one anchor are the same
    price move: they count once. Among the valid lines the one with the most anchors, then body anchors, then the longest.
    Types: baseline = the macro waves, mapping the outline (no wick beyond it between the anchors either) - the strongest;
    standard = the working waves; micro = the small fluctuations inside one working wave - the weakest (adds to a double,
    never a setup on its own).
    Unconfirmed with 2 anchors; confirmed at the 3rd anchor: a later wave turning at the line, or a setup completion there
    (a touch, then price 1 ATR away before closing through).
    Anchors: the pivot candle's wick, or the most extreme body end among the candles around the pivot (±2). A line that is
    practically flat over its anchors (within the touch tolerance, 0.15 ATR) is left to the horizontal tools. Breaks: 2 closes in a row through
    flip it; crossed again with no reaction from the flipped side -> it ends (no reference left). (it works from the other side; a baseline is downgraded to standard): a
    broken line stays significant while its touches keep giving the reaction expected. Ends after 2 touches in a row
    without a reaction, or `tlLife` candles without a new anchor (a micro: `tlLife` / 4)."""
    n = len(b)
    if n < 10:
        return []
    o = [x[1] for x in b]; c = [x[4] for x in b]
    hi = [x[2] for x in b]; lo = [x[3] for x in b]
    bt = [max(x, y) for x, y in zip(o, c)]; bb = [min(x, y) for x, y in zip(o, c)]
    Aa = [a or 0.0 for a in A]
    At = [a * P["tol"] for a in Aa]
    out = []

    def anc(p, w):
        """(candle, price) of a pivot's anchor: the wick of the pivot candle, or the most extreme BODY end among the candles
        around it (the top of a wave is often a candle body next to the longest wick)."""
        if w == "w":
            return p["i"], p["px"]
        ks = range(max(0, p["i"] - 2), min(n, p["i"] + 3))
        if p["t"] == "H":
            k = max(ks, key=lambda k: (bt[k], -abs(k - p["i"])))
            return k, bt[k]
        k = min(ks, key=lambda k: (bb[k], abs(k - p["i"])))
        return k, bb[k]

    def val(p, w):
        return anc(p, w)[1]

    for typ, piv in (("baseline", piv_macro), ("standard", piv_std), ("micro", piv_micro)):
        if typ == "micro":
            std_c = [q["c"] for q in piv_std]
        for k_, p in enumerate(piv):
            d = 1 if p["t"] == "L" else -1                   # +1: under the lows (support), -1: over the highs (resistance)
            same = [q for q in piv[max(0, k_ - 12):k_] if q["t"] == p["t"]][-4:]
            if typ == "micro":
                # inside one working wave: both anchors after the last working pivot known at p's confirmation
                w0 = std_c[bisect.bisect_left(std_c, p["c"]) - 1] if bisect.bisect_left(std_c, p["c"]) else -1
                w_i = max((q["i"] for q in piv_std if q["c"] == w0), default=-1)
                same = [q for q in same if q["i"] > w_i]
            best = None
            for q in same:
                if p["i"] - q["i"] < 3:
                    continue
                for pref, (wq, wp) in enumerate((("b", "b"), ("w", "b"), ("b", "w"), ("w", "w"))):
                    (i1_, v1), (i2_, v2) = anc(q, wq), anc(p, wp)
                    if i2_ - i1_ < 3:
                        continue
                    s_ = (v2 - v1) / (i2_ - i1_)
                    # a line that is practically flat over its anchors is a horizontal level (the swing tool), not a trend line
                    if abs(v2 - v1) <= 1.5 * At[i2_]:
                        continue
                    body, ext = (bb, lo) if d > 0 else (bt, hi)
                    bad = False
                    for j in range(i1_, p["c"] + 1):
                        y = v1 + s_ * (j - i1_)
                        if (body[j] - y) * d < -At[j] or (typ == "baseline" and (ext[j] - y) * d < -2 * At[j]):
                            bad = True
                            break
                    if bad:
                        continue
                    # kissing points: candles between the anchors whose wick or body edge sits on the line (any variation
                    # of bodies / wicks is fine if it adds kissing points; bodies are favoured on a tie)
                    kiss, last_k = 0, -99
                    for j in range(i1_ + 1, i2_):
                        y = v1 + s_ * (j - i1_)
                        if j - last_k > 2 and (abs(ext[j] - y) <= At[j] * 1.5 or abs(body[j] - y) <= At[j] * 1.5):
                            kiss, last_k = kiss + 1, j
                    # anchors between: same-kind pivots of this scale whose extreme comes within tol of the line
                    mid = [r for r in piv[max(0, k_ - 12):k_] if r["t"] == p["t"] and q["i"] < r["i"] < p["i"]]
                    # anchors between (a 3rd kissing point confirms): same-kind pivots of this scale whose wick or nearby body
                    # end sits on the line
                    def on_(r):
                        for w_ in ("w", "b"):
                            k_r, v_r = anc(r, w_)
                            if abs(v_r - (v1 + s_ * (k_r - i1_))) <= At[k_r] * 1.5:
                                return k_r
                        return None
                    mids = [k_r for k_r in (on_(r) for r in mid) if k_r is not None]
                    na = 2 + len(mids)
                    sc = (na, kiss, -pref, i2_ - i1_)
                    if best is None or sc > best[0]:
                        best = (sc, q, v1, s_, na, wq + wp, i1_, i2_, mids)
            if not best:
                continue
            _, q, v1, s_, na, how, I1, I2, mids = best
            line = {"typ": typ, "d": d, "i1": I1, "v1": v1, "s": s_, "i2": I2, "born": p["c"], "anchors": sorted([I1] + mids + [I2]),
                    "na": na, "conf": p["c"] if na >= 3 else None, "src": [q["id"], p["id"]], "how": how, "down": None}
            # forward, candle by candle:
            #   anchor = a touch (wick to the line from the side price is on), then 1 ATR away before closing through;
            #     touches around one anchor count once (price must have been 1 ATR away since the last anchor);
            #   break = 2 closes in a row through: the line flips and works from the other side (a baseline downgraded to
            #     standard) - a broken line stays significant while its touches keep giving the reaction expected;
            #   failure = a touch that closes through instead of reacting; 2 failures in a row (no reaction) -> it ends;
            #   it also ends after `tlLife` candles without an anchor (a micro: `tlLife` / 4)
            life = P["tlLife"] // (4 if typ == "micro" else 1)
            last_a, touch, away_since, outn, j, dd, rev = I2, None, True, 0, p["c"] + 1, d, []
            fails, line["fails"], misses, flip_at = 0, 0, 0, -1
            rv_at = {r["c"]: r for r in piv[k_ + 1:k_ + 60]}          # later reversals of this scale, known at their confirmation
            while j < n:
                y = v1 + s_ * (j - I1)
                a = Aa[j] or 1e-9
                if (c[j] - y) * dd < -At[j]:
                    outn += 1
                    if outn >= 2:
                        if touch is not None:
                            fails += 1
                            line["fails"] += 1
                        # crossed again with no reaction from the side it flipped to: no reference left -> it ends
                        if line["down"] is not None and last_a < flip_at:
                            break
                        flip_at = j
                        if line["down"] is None:
                            line["down"] = j
                        dd, outn, touch, away_since = -dd, 0, None, False
                        if fails >= 2:
                            break
                else:
                    outn = 0
                ext = lo[j] if dd > 0 else hi[j]
                if abs(ext - y) <= At[j] * 1.5 and (c[j] - y) * dd >= -At[j]:
                    if away_since and touch is None:
                        touch = j
                if touch is not None and ((c[j] - y) * dd >= a or (hi[j] - y if dd > 0 else y - lo[j]) >= a):
                    line["anchors"].append(touch)
                    line["na"] += 1
                    if line["na"] >= 3 and line["conf"] is None:
                        line["conf"] = j
                    last_a, touch, away_since, fails, misses = touch, None, False, 0, 0
                if not away_since and (lo[j] - y if dd > 0 else y - hi[j]) >= a:
                    away_since = True
                r_ = rv_at.get(j)
                if r_ is not None and (r_["t"] == "L") == (dd > 0):
                    # a reversal of this scale on the line's side: at the line (an anchor, counted above) or near it but not at
                    # it - no attraction; 2 near-misses in a row and the line is no longer relevant
                    gap = (r_["px"] - (v1 + s_ * (r_["i"] - I1))) * dd
                    if At[r_["i"]] * 1.5 < gap <= 1.5 * (Aa[r_["i"]] or 1e-9):
                        misses += 1
                        if misses >= 2:
                            break
                    elif gap <= At[r_["i"]] * 1.5:
                        misses = 0
                if j - last_a > life:
                    break
                j += 1
            for k in line["anchors"]:                        # the reversal each anchor caused: furthest move away within 40 candles
                yk0 = v1 + s_ * (k - I1)
                up = c[k] >= yk0
                mv = max((hi[m] - (v1 + s_ * (m - I1))) if up else ((v1 + s_ * (m - I1)) - lo[m]) for m in range(k, min(n, k + 40)))
                rev.append(round(mv / (Aa[k] or 1e-9), 1))
            line["rev"] = rev
            line["end"] = j
            if line["end"] > line["born"] + 1:
                out.append(line)
    out.sort(key=lambda L: L["born"])
    # the lines that matter now: per type and side, at most 2 at a time - a newer line retires the weakest older one
    # (unconfirmed before confirmed, then fewer anchors, then older); the same anchor pair is never mapped twice
    act = {}
    keep = []
    for L in out:
        key = (L["typ"], L["d"])
        cur = [x for x in act.get(key, []) if x["end"] > L["born"]]
        if any(x["anchors"][:2] == L["anchors"][:2] for x in cur):
            continue
        # several lines in the same area on the same waves (a shared anchor pivot, within 0.5 ATR now): keep the one with
        # the most kissing points, then the tighter (body) one
        k0 = L["born"]
        same = [x for x in cur if set(x["src"]) & set(L["src"]) and abs((x["v1"] + x["s"] * (k0 - x["i1"])) - (L["v1"] + L["s"] * (k0 - L["i1"]))) <= 0.5 * (Aa[k0] or 1e-9)]
        if same:
            rank = lambda x: (x["na"], x["how"].count("b"))
            if all(rank(L) <= rank(x) for x in same):
                continue
            for x in same:
                x["end"] = min(x["end"], k0)
                cur.remove(x)
        cur.append(L)
        while len(cur) > 2:
            w = min(cur[:-1], key=lambda x: (x["conf"] is not None and x["conf"] <= L["born"], x["na"], x["born"]))
            w["end"] = min(w["end"], L["born"])
            cur.remove(w)
        act[key] = cur
        keep.append(L)
    out = [L for L in keep if L["end"] > L["born"] + 1]
    for x, L in enumerate(out):
        L["id"] = x
        L["v1"], L["s"] = float(L["v1"]), float(L["s"])
    return out


def tl_strength(t, typ, cf, i):
    """Trend line strength: the type (baseline > standard > micro), the size of the reversals it caused (ATR), the anchors
    (dependability: 2 = unconfirmed, least dependable, though still strong after big reversals)."""
    revs = [r for k, r in zip(t["anchors"], t["rev"]) if k < i - 1]
    # the reversals it caused, the recent ones weighing more (shrinking reversals = weakening)
    big = (sum(revs) + sum(revs[-2:])) / (len(revs) + len(revs[-2:])) if revs else 0
    na = sum(1 for k in t["anchors"] if k < i)
    span = (i - t["i1"]) / 200.0                               # the time horizon of the waves it maps
    return round({"baseline": 3, "standard": 2, "micro": 1}[typ] + min(big, 10) / 5 + min(na - 2, 3) * 0.5 - 0.5 * t.get("fails", 0)
                 + (0.5 if cf else 0) + min(span, 1.0), 2)


class Levels:
    """All levels of one timeframe, queryable at a candle."""

    def __init__(self, b, A, P, fam, tag="h1"):
        self.b, self.A, self.P, self.fam, self.tag = b, A, P, fam, tag
        self.piv = zigzag(b, A, P["zz"])
        sizes = sorted(p["size"] for p in self.piv if p["size"])
        self.major = sizes[len(sizes) // 2] * 2 if sizes else 9e9
        self.boxes = darvas(b, A) if "darvas" in fam else []
        self.box_end = [x[1] for x in self.boxes]
        self.sd = sd_zones(b, A, self.piv, P) if "sd" in fam else []
        self.rz = rev_zones(b, A, self.piv, P) if "rz" in fam else []
        self.ema = ema(b) if "ema" in fam else None
        self.pc = [p["c"] for p in self.piv]
        self.sd_touch = {}
        self.sd_from = [z["from"] for z in self.sd]
        self.rz_from = [z["from"] for z in self.rz]
        # revivals: candles at which a later pivot came back to a pivot's level (for the major swings' life)
        self.rev = {}
        for k, p in enumerate(self.piv):
            for q in self.piv[k + 1:k + 200]:
                if abs(q["lvl"] - p["lvl"]) <= P["tol"] * (A[q["c"]] or 1e-9):
                    self.rev.setdefault(p["id"], []).append(q["c"])
        for v in self.rev.values():
            v.sort()
        # after this candle a pivot can no longer be a live major by age (its last revival + majorLife)
        self.dead = {p["id"]: max([p["i"]] + self.rev.get(p["id"], [])) + P["majorLife"] for p in self.piv}
        # a swing is significant if the wave into it or the wave away from it is major (the away wave known from the next
        # pivot's confirmation on)
        self.nxt = {p["id"]: q for p, q in zip(self.piv, self.piv[1:])}
        self.sig_from = {}
        for p in self.piv:
            q = self.nxt.get(p["id"])
            self.sig_from[p["id"]] = 0 if p["size"] >= self.major else (q["c"] + 1 if q and q["size"] >= self.major else 1 << 60)
        # unbroken majors: a significant swing stays in force until a close through it (spec: an active level stays on)
        self.brk = {}
        n = len(b)
        for p in self.piv:
            if not self.sig(p, n + 1):
                continue
            j = p["c"]
            if p["t"] == "H":
                while j < n and b[j][4] <= p["lvl"] + P["tol"] * (A[j] or 0):
                    j += 1
            else:
                while j < n and b[j][4] >= p["lvl"] - P["tol"] * (A[j] or 0):
                    j += 1
            self.brk[p["id"]] = j
        self.lasting = sorted((p for p in self.piv if self.brk.get(p["id"], 0) - p["i"] > P["majorLife"]), key=lambda p: p["c"])
        self.lasting_c = [p["c"] for p in self.lasting]
        self._swc = {}
        self.fibs = fib_levels(b, A, self.piv, self.major / 2, P) if "fib" in fam else []
        self.fib_from = [f["from"] for f in self.fibs]
        self.tl, self.tl_bk = [], {}
        if "trend" in fam:
            self.tl = trend_lines(b, A, P, self.piv, zigzag(b, A, P.get("zzMacro", 5)), zigzag(b, A, max(1.0, P["zz"] / 2)))
            for L_ in self.tl:                              # bucketed by 256 candles for the lookup
                for k_ in range(L_["born"] >> 8, (L_["end"] >> 8) + 1):
                    self.tl_bk.setdefault(k_, []).append(L_)
        self.by_c = {}
        prev_same = {}
        for p in self.piv:
            p["prev"] = prev_same.get(p["t"])
            prev_same[p["t"]] = p["px"]
            self.by_c.setdefault(p["c"], []).append(p)

    def sig(self, p, i):
        return i >= self.sig_from[p["id"]]

    def at(self, i):
        """[{fam, kind 'line'|'zone', lo, hi, src (frozenset), strength, name}] usable at the close of candle i (built from
        information known before candle i)."""
        P, A, b = self.P, self.A, self.b
        out = []
        n_known = bisect.bisect_left(self.pc, i)
        if "swing" in self.fam and n_known:
            kk = int(P["swingKeep"])
            keep = self.piv[max(0, n_known - kk):n_known]
            w0 = bisect.bisect_left(self.pc, i - 4 * P["majorLife"])
            majors = []
            sf = self.sig_from
            dead = self.dead
            for p in self.piv[w0:max(0, n_known - kk)]:
                if i < sf[p["id"]] or i > dead[p["id"]]:
                    continue
                rv = self.rev.get(p["id"])
                last = p["i"]                              # a later pivot at it revives it
                if rv:
                    k_ = bisect.bisect_left(rv, i)
                    if k_:
                        last = max(last, rv[k_ - 1])
                if i - last <= P["majorLife"]:
                    majors.append(p)
            have = {p["id"] for p in majors + keep}
            unb = [p for p in self.lasting[:bisect.bisect_left(self.lasting_c, i)] if i <= self.brk[p["id"]] and p["id"] not in have and i >= self.sig_from[p["id"]]]
            cache = self._swc
            for p in majors + keep + unb:
                ub = self.brk.get(p["id"], 0) >= i and i >= self.sig_from[p["id"]]
                t_ = cache.get((p["id"], ub))
                if t_ is None:
                    t_ = cache[(p["id"], ub)] = {"fam": "swing", "kind": "line", "lo": p["lvl"], "hi": p["lvl"], "tf": self.tag,
                                                 "src": frozenset([(self.tag, "p", p["id"]), (self.tag, "c", p["i"])]), "strength": p["size"],
                                                 "name": f"swing {p['t']} {p['lvl']:.5g}{' unbroken' if ub else ''}", "_t": 1}
                out.append(dict(t_))
        if self.boxes:
            k = bisect.bisect_left(self.box_end, i - 1)
            for bx in self.boxes[max(0, k - 1):k + 1]:
                if bx[0] > i - 4 or bx[1] < i - 600:
                    continue
                if bx[2] - bx[3] < 0.5 * (A[i] or 1e-9):
                    continue
                for edge, nm, ci in ((bx[2], "top", bx[5]), (bx[3], "bottom", bx[6])):
                    out.append({"fam": "darvas", "kind": "line", "lo": edge, "hi": edge, "src": frozenset([("b", bx[4]), ("c", ci)]),
                                "strength": (bx[2] - bx[3]) / (A[i] or 1e-9), "name": f"darvas {nm} {edge:.5g}"})
        for z in self.sd[bisect.bisect_left(self.sd_from, i - P["sdLife"]):bisect.bisect_right(self.sd_from, i)]:
            if z["from"] <= i <= z["from"] + P["sdLife"] and self.sd_touch.get(z["id"], 0) < 3:
                out.append({"fam": "sd", "kind": "zone", "lo": z["lo"], "hi": z["hi"], "src": frozenset([("s", z["id"]), ("c", z["i"])]),
                            "strength": 1.0, "name": f"{'demand' if z['dir'] > 0 else 'supply'} {z['lo']:.5g}-{z['hi']:.5g}", "sd": z["id"]})
        for z in self.rz[bisect.bisect_left(self.rz_from, i - 5 * P["rzLife"]):bisect.bisect_right(self.rz_from, i)]:
            if z["from"] <= i <= z["to"]:
                out.append({"fam": "rz", "kind": "zone", "lo": z["lo"], "hi": z["hi"], "src": frozenset([("p", x) for x in z["src"]] + [("c", self.piv[x]["i"]) for x in z["src"]]),
                            "strength": z["n"], "name": f"reversal zone {z['lo']:.5g}-{z['hi']:.5g}"})
        for f in self.fibs[bisect.bisect_left(self.fib_from, i - P["fibLife"] - 1):bisect.bisect_left(self.fib_from, i)]:
            if f["from"] < i <= f["to"]:
                out.append({"fam": "fib", "kind": "line", "lo": f["lvl"], "hi": f["lvl"], "dir": f["dir"],
                            "src": frozenset([("p", x) for x in f["src"]] + [("f", f["id"])]), "strength": f["r"],
                            "name": f"fib {f['r']} {'long' if f['dir'] > 0 else 'short'} {f['lvl']:.5g}"})
        for t_ in self.tl_bk.get(i >> 8, ()):
            if t_["born"] < i <= t_["end"]:
                y = t_["v1"] + t_["s"] * (i - t_["i1"])
                fl = t_["down"] is not None and i > t_["down"]
                typ = "standard" if fl and t_["typ"] == "baseline" else t_["typ"]
                cf = t_["conf"] is not None and t_["conf"] < i
                steep = abs(t_["s"]) > P["tlSteep"] * (self.A[i] or 1e9)
                # a steep line: with the trend only (shorts under a steep falling line, longs above a steep rising one)
                dl = (1 if t_["s"] > 0 else -1) if steep else None
                out.append({"fam": "trend", "kind": "line", "lo": y, "hi": y, "tl": t_["id"], "solo": cf and typ != "micro", "dir": dl,
                            "src": frozenset([("p", x) for x in t_["src"]] + [("t", t_["id"])]), "strength": tl_strength(t_, typ, cf, i),
                            "name": f"trend {typ} {'confirmed' if cf else 'unconfirmed'}{' flipped' if fl else ''} #{t_['id']}"})
        if self.ema and i > 0:
            e = self.ema[i - 1]
            out.append({"fam": "ema", "kind": "line", "lo": e, "hi": e, "src": frozenset([("e", 0)]), "strength": 1.0, "name": f"ema13 {e:.5g}"})
        for L in out:
            if L.pop("_t", None):
                continue
            L["src"] = frozenset((self.tag,) + x for x in L["src"])
            L["tf"] = self.tag
        return out


# ---------------------------------------------------------------- confirmations

def confirmations(b, i, levels, tol):
    """[(dir, type, level, edge)] for candle i: Type 1 / 2 / 3 closes on the levels."""
    if i < 2:
        return []
    o, h, l, c = b[i][1], b[i][2], b[i][3], b[i][4]
    pc, ppc = b[i - 1][4], b[i - 2][4]
    out = []
    for L in levels:
        lo, hi = L["lo"], L["hi"]
        dl = L.get("dir")                                      # one-way levels (Fibonacci extensions): only toward D
        # long: approached from above (support)
        if dl != -1 and (pc > hi + tol or (pc < lo - tol and ppc > hi + tol)):
            if pc > hi + tol:
                if lo - tol <= l <= hi + tol and c > hi + tol:
                    out.append((1, 1, L, abs(l - hi) <= tol or abs(l - lo) <= tol))
                elif l < lo - tol and lo - tol <= c <= hi + tol:
                    out.append((1, 2, L, abs(c - hi) <= tol or abs(c - lo) <= tol))
            elif c > hi + tol and l <= hi + tol:               # previous candle closed below, this one trades back across it
                out.append((1, 3, L, True))
        # short: approached from below (resistance)
        if dl != 1 and (pc < lo - tol or (pc > hi + tol and ppc < lo - tol)):
            if pc < lo - tol:
                if lo - tol <= h <= hi + tol and c < lo - tol:
                    out.append((-1, 1, L, abs(h - lo) <= tol or abs(h - hi) <= tol))
                elif h > hi + tol and lo - tol <= c <= hi + tol:
                    out.append((-1, 2, L, abs(c - lo) <= tol or abs(c - hi) <= tol))
            elif c < lo - tol and h >= lo - tol:
                out.append((-1, 3, L, True))
    return out


def _independent(a, b_, P):
    if a["src"] & b_["src"]:
        return False
    if P["noRzSwing"] and {a["fam"], b_["fam"]} == {"rz", "swing"}:
        return False
    return True


# ---------------------------------------------------------------- timeframes (spec 0.8)

TF_SEC = {"M15": 900, "H1": 3600, "H4": 14400, "D1": 86400, "W1": 604800}
TF_ORDER = ["W1", "D1", "H4", "H1", "M15"]                 # high -> low


def fx_bucket(t, tf):
    """Start of the forex candle holding t: days start 17:00 New York, H4 = 17-21-01-05-09-13, weeks Sunday 17:00."""
    if tf in ("M15", "H1"):
        return t - t % TF_SEC[tf]
    nh = _ny_hour(t)
    day0 = t - t % 3600 - nh * 3600
    if tf == "H4":
        return day0 + nh // 4 * 4 * 3600
    if tf == "D1":
        return day0
    wd = datetime.fromtimestamp(day0, timezone.utc).weekday()   # 21-22 UTC: same date as 17:00 New York
    return day0 - ((wd - 6) % 7) * 86400


def agg(rows, tf, base_sec):
    """Candles of `tf` from finer rows: [t, o, h, l, c, v]; ends[k] = the end of its last constituent (when it closes)."""
    out, ends = [], []
    for r in rows:
        k = fx_bucket(r[0], tf)
        if out and out[-1][0] == k:
            o = out[-1]
            o[2] = max(o[2], r[2]); o[3] = min(o[3], r[3]); o[4] = r[4]; o[5] += r[5]
            ends[-1] = r[0] + base_sec
        else:
            out.append([k, r[1], r[2], r[3], r[4], r[5]])
            ends.append(r[0] + base_sec)
    return out, ends


class TF:
    """One timeframe of the ladder: its candles, ATR, levels (built on its own data, spec 5.x), structure, EMA."""

    def __init__(self, name, rows, ends, P, fam):
        self.name, self.b, self.end, self.sec = name, rows, ends, TF_SEC[name]
        self.A = atr(rows)
        self.L = Levels(rows, self.A, P, fam, name)
        self.st = structure_series(self.L.piv, len(rows))
        self.nxt = 0                                       # the next candle to close, during the run


def ladder(P):
    tfs = [x.strip().upper() for x in str(P["tfs"]).split(",") if x.strip()]
    work = str(P["work"]).upper()
    if work not in TF_SEC or any(x not in TF_SEC for x in tfs):
        raise BadRequest("Timeframes: W1, D1, H4, H1, M15.")
    if work not in tfs:
        tfs.append(work)
    tfs = sorted(set(tfs), key=TF_ORDER.index)
    higher = [x for x in tfs if TF_ORDER.index(x) < TF_ORDER.index(work)]
    return tfs, work, higher


def build(P, h1, m15=None, short_from=None):
    """The ladder's TF objects. Hourly and up from H1 rows (long history), M15 from its own rows. `short_from`: H4 / H1
    built only from then (their levels don't need years; the daily / weekly ones do)."""
    tfs, work, higher = ladder(P)
    h1s = [r for r in h1 if r[0] >= short_from] if short_from else h1
    fam = set(x.strip() for x in str(P["families"]).split(",") if x.strip())
    if P.get("fib"):
        fam.add("fib")
    if P.get("trend"):
        fam.add("trend")
    out = {}
    for name in higher + [work]:
        if name == "M15":
            rows = m15 or []
            ends = [r[0] + 900 for r in rows]
        elif name == "H1":
            rows, ends = [list(r) for r in h1s], [r[0] + 3600 for r in h1s]
        elif name == "H4":
            rows, ends = agg(h1s, name, 3600)
        else:
            rows, ends = agg(h1, name, 3600)
        out[name] = TF(name, rows, ends, P, fam)
    return out, work, higher


def _conf_item(d, t, L, e, tfo, k):
    """A confirmation waiting for its partner: pending until broken (a close past its setup candle's wick), completed
    (price ran 1 ATR of its timeframe its way) or past the end of its timeframe's next candle (spec 1.9-1.10)."""
    r = tfo.b[k]
    return {"d": d, "type": t, "L": L, "edge": e, "tf": tfo.name, "k": k, "hi": r[2], "lo": r[3], "close": r[4],
            "atr": tfo.A[k] or 1e-9, "t": r[0], "exp": tfo.end[k] + tfo.sec, "state": "pending"}


def _update_pending(items, c, h, l, e_end):
    for x in items:
        if x["state"] != "pending":
            continue
        if (x["d"] > 0 and c < x["lo"]) or (x["d"] < 0 and c > x["hi"]):
            x["state"] = "broken"
        elif (x["d"] > 0 and h >= x["close"] + x["atr"]) or (x["d"] < 0 and l <= x["close"] - x["atr"]):
            x["state"] = "completed"
        elif e_end > x["exp"]:
            x["state"] = "expired"
    return [x for x in items if x["state"] == "pending"]


def run_pair(pair, h1, P, m15=None, prog=lambda m: None, short_from=None):
    """The Duomo engine on one pair through the timeframe ladder. Entries on the working timeframe's closes; higher
    timeframes close in their own time and dominate: a pending higher confirmation the other way vetoes (0.8), a pending
    one the same way can be a setup's second leg (1.9) and counts toward harmonisation."""
    T_, work, higher = build(P, h1, m15, short_from)
    W_ = T_[work]
    b, A, L1 = W_.b, W_.A, W_.L
    pp = pip(pair)
    cost_px = (SPREAD.get(pair, 1.5) + P["slip"]) * pp
    struct_tf = P.get("structTf") or (higher[-1] if higher else work)
    if struct_tf not in T_:
        struct_tf = higher[-1] if higher else work
    max_hold = max(1, int(P["maxHold"] * 3600 / W_.sec))
    trades, pend, pos = [], [], None
    T = P.get("_trace")
    st_s = P["start"]
    start_i = next((i for i, r in enumerate(b) if datetime.fromtimestamp(r[0], timezone.utc).strftime("%Y-%m-%d") >= st_s), len(b))
    for name in higher:                                    # skip the higher candles that closed before the start
        H = T_[name]
        e0 = W_.end[max(0, start_i - 1)] if b else 0
        while H.nxt < len(H.b) and H.end[H.nxt] <= e0:
            H.nxt += 1
    for i in range(max(30, start_i), len(b)):
        a = A[i] or 1e-9
        tol = P["tol"] * a
        e_i = W_.end[i]
        o_, h_, l_, c_ = b[i][1], b[i][2], b[i][3], b[i][4]
        lv = L1.at(i)
        conf = confirmations(b, i, lv, tol)
        for L in lv:                                       # retests of the working S/D zones
            if L["fam"] == "sd" and l_ <= L["hi"] and h_ >= L["lo"]:
                L1.sd_touch[L["sd"]] = L1.sd_touch.get(L["sd"], 0) + (0 if L1.sd_touch.get(("last", L["sd"])) == i - 1 else 1)
                L1.sd_touch[("last", L["sd"])] = i
        pend = _update_pending(pend, c_, h_, l_, e_i)
        tr = None
        if T and T["i0"] <= i <= T["i1"]:
            tr = T["ev"].setdefault(i, {"conf": [_cj(x) for x in conf], "dec": [], "atr": a, "tf": work})
            T["lv"].setdefault(work, {})[i] = [(L["fam"], L["lo"], L["hi"], L["name"]) for L in lv]
        # the higher timeframes that close with this candle (several can close together: the larger one first)
        htf_lv = {}
        for name in higher:
            H = T_[name]
            while H.nxt < len(H.b) and H.end[H.nxt] <= e_i:
                k = H.nxt
                H.nxt += 1
                if k < 3:
                    continue
                lvk = H.L.at(k)
                for L in lvk:
                    if L["fam"] == "sd" and H.b[k][3] <= L["hi"] and H.b[k][2] >= L["lo"]:
                        H.L.sd_touch[L["sd"]] = H.L.sd_touch.get(L["sd"], 0) + (0 if H.L.sd_touch.get(("last", L["sd"])) == k - 1 else 1)
                        H.L.sd_touch[("last", L["sd"])] = k
                ck = confirmations(H.b, k, lvk, P["tol"] * (H.A[k] or 1e-9))
                pend += [_conf_item(d, t, L, e, H, k) for (d, t, L, e) in ck]
                if T and T.get("tw0", 0) <= H.b[k][0] < T.get("tw1", 0):
                    T["hev"].append({"t": H.b[k][0], "tf": name, "atr": H.A[k], "conf": [_cj(x) for x in ck]})
                    T["lv"].setdefault(name, {})[k] = [(L["fam"], L["lo"], L["hi"], L["name"]) for L in lvk]
            kc = H.nxt                                     # levels of the candle now forming (built on the closed ones)
            htf_lv[name] = H.L.at(min(kc, len(H.b) - 1)) if H.b else []
        # manage the open position first
        if pos:
            done = _manage(pos, b, i, lv, conf, L1, tol, P, max_hold)
            if done:
                trades.append(done)
                pos = None
        mine_now = [_conf_item(d, t, L, e, W_, i) for (d, t, L, e) in conf]
        if pos or i + 1 >= len(b):
            if tr is not None and conf:
                tr["dec"].append({"why": "already in a trade" if pos else "last candle"})
            pend += mine_now
            continue
        live_h = [x for x in pend if x["tf"] != work]
        if tr is not None:
            tr["pend"] = [{"tf": x["tf"], "side": "long" if x["d"] > 0 else "short", "type": x["type"], "name": x["L"]["name"], "t": x["t"]} for x in live_h]
        best = None
        for d in (1, -1):
            mine = [x for x in mine_now if x["d"] == d]
            if not mine:
                continue
            side = "long" if d > 0 else "short"

            def no(why, **kw):
                if tr is not None:
                    tr["dec"].append({"side": side, "why": why, **kw})
            pool = [x for x in mine_now + pend if x["d"] == d]
            pair_ = None
            for x in mine:
                # prefer a higher-timeframe partner (the stronger double), then the working timeframe
                for y in sorted(pool, key=lambda y: TF_ORDER.index(y["tf"])):
                    if y is x:
                        continue
                    if _independent(x["L"], y["L"], P):
                        pair_ = (x, y)
                        break
                if pair_:
                    break
            solo = [x for x in mine if x["L"].get("solo", True)]
            if not pair_ and not (P["single"] and solo):
                no("single confirmation only (no independent second level)" if not P["single"] else
                   "single on an unconfirmed / micro trend line (only adds to a double)")
                continue
            setup = pair_ or (solo[0],)
            sj = [_sj(x) for x in setup]
            against = [x for x in live_h if x["d"] == -d]
            if against and P["veto"]:
                top = min(against, key=lambda x: TF_ORDER.index(x["tf"]))
                no(f"{top['tf']} confirmation the other way is still pending (higher timeframe dominant)", setup=sj)
                continue
            S = T_[struct_tf]
            ks = (S.nxt - 1) if struct_tf != work else i
            st = S.st[ks] if 0 <= ks < len(S.st) else "mixed"
            probe_why = []
            if st != ("bull" if d > 0 else "bear"):
                if P["macro"] == "with":
                    no(f"{struct_tf} structure is {st}", setup=sj)
                    continue
                if P["macro"] == "probe":                  # against / weak structure -> a probe trade
                    probe_why.append(f"{struct_tf} structure {st}")
            if max(b[j][2] - b[j][3] for j in range(i - 2, i + 1)) > P["herd"] * a:
                no("herd candle in the last 3", setup=sj)
                continue
            lows = [x["lo"] for x in setup if x["tf"] == work] + [l_]
            highs = [x["hi"] for x in setup if x["tf"] == work] + [h_]
            stop = (min(lows) - P["buf"] * a) if d > 0 else (max(highs) + P["buf"] * a)
            entry = b[i + 1][1]
            # dynamic stop, past the trade's tipping point (`stopMode`): setup = past the setup break; structure = past the
            # last swing of the working timeframe on the stop side; level = the setup stop, but a significant level just
            # beyond it (within 1 ATR) that may attract price is taken inside the stop
            if P["stopMode"] == "structure":
                sw = [p_ for p_ in W_.L.piv[:bisect.bisect_left(W_.L.pc, i + 1)] if p_["t"] == ("L" if d > 0 else "H")][-1:]
                if sw and (sw[0]["px"] - stop) * d < 0:
                    stop = sw[0]["px"] - d * P["buf"] * a
            elif P["stopMode"] == "soft":
                # soft stop: exit at the close once a candle closes through the setup level; the hard stop (the risk, R)
                # sits past the last swing of the working timeframe so price can fluctuate around the level
                sw = [p_ for p_ in W_.L.piv[:bisect.bisect_left(W_.L.pc, i + 1)] if p_["t"] == ("L" if d > 0 else "H")][-1:]
                if sw and (sw[0]["px"] - stop) * d < 0:
                    stop = sw[0]["px"] - d * P["buf"] * a
            elif P["stopMode"] == "level":
                beyond = [(L["lo"] if d > 0 else L["hi"]) for L in lv if 0 < (stop - (L["lo"] if d > 0 else L["hi"])) * d <= a]
                if beyond:
                    stop = (min(beyond) - P["buf"] * a) if d > 0 else (max(beyond) + P["buf"] * a)
            risk = (entry - stop) * d
            if risk <= 0.2 * a:
                no("stop too close (< 0.2 ATR)", setup=sj, stop=stop, entry=entry)
                continue
            tl = list(lv)
            if P["tgtHigher"]:
                for name in higher:
                    tl += htf_lv.get(name, [])
            tgt, tgt_tf = _next_level2(tl, entry, d, 0.5 * a)
            if tgt is None or (tgt - entry) * d < P["minRR"] * risk:
                no("no target" if tgt is None else f"reward {((tgt - entry) * d / risk):.2f} R < {P['minRR']}", setup=sj, stop=stop, entry=entry, tgt=tgt)
                continue
            harm = sorted({x["tf"] for x in live_h if x["d"] == d}, key=TF_ORDER.index)
            if any(x["L"]["fam"] == "trend" and "unconfirmed" in x["L"]["name"] for x in setup):
                probe_why.append("unconfirmed trend line")
            # a major level just against the entry (a higher-timeframe level or an unbroken significant swing within 1 ATR
            # on the stop side) may drag price to it before the reversal -> a probe trade
            own = {id(x["L"]) for x in setup}
            def major_(L):
                nm = L.get("name", "")
                return ("unbroken" in nm or "baseline" in nm
                        or (L.get("tf") in ("W1", "D1") and L["fam"] in ("swing", "rz", "darvas", "sd")))
            near = [L for L in tl if id(L) not in own and major_(L) and 0 < (entry - (L["hi"] if d > 0 else L["lo"])) * d <= a]
            if near:
                probe_why.append(f"major level near the entry ({near[0].get('tf', '')} {near[0]['name']})")
            best = {"d": d, "setup": setup, "stop": stop, "entry": entry, "risk": risk, "tgt": tgt, "st": st, "harm": harm, "tgt_tf": tgt_tf,
                    "probe": probe_why,
                    "soft": (min(x["L"]["lo"] for x in setup) if d > 0 else max(x["L"]["hi"] for x in setup)) if P["stopMode"] == "soft" else None}
            if tr is not None:
                tr["dec"].append({"side": side, "why": "TAKEN", "setup": sj, "stop": stop, "entry": entry, "tgt": tgt, "st": f"{struct_tf} {st}",
                                  "harm": harm, "tgtTf": tgt_tf, "probe": probe_why})
            break
        pend += mine_now
        if best:
            d = best["d"]
            setup = best["setup"]
            pend = [x for x in pend if x not in setup]     # a confirmation is used once
            pos = {"pair": pair, "d": d, "i": i + 1, "entry": best["entry"], "stop": best["stop"], "stop0": best["stop"], "risk": best["risk"],
                   "tgt": best["tgt"], "tgt0": best["tgt"], "cost": cost_px / best["risk"], "fams": "+".join(sorted({x["L"]["fam"] for x in setup})),
                   "types": "+".join(str(x["type"]) for x in setup), "legs": "+".join(x["tf"] for x in setup),
                   "harm": len(best["harm"]), "harmTfs": ",".join(best["harm"]), "tgtTf": best["tgt_tf"],
                   "edge": all(x["edge"] for x in setup), "st": best["st"], "levels": [f"{x['tf']} {x['L']['name']}" for x in setup],
                   "mode": P.get("_mode", "fixed"), "scaled": 0.0, "work": work,
                   # probe trade (reduced size): an unconfirmed trend line, against / weak structure, a major level near the entry
                   "size": P["probe"] if best["probe"] else 1.0, "probeWhy": best["probe"], "soft": best["soft"]}
            # position size for `acct` at `riskPct` (x the probe size), on the hard stop's distance in pips
            sp = best["risk"] / pp
            pos["pips"] = round(sp, 1)
            pos["lots"] = lots(pair, best["entry"], sp, P["acct"], P["riskPct"] * pos["size"])
    if pos:
        r = (b[-1][4] - pos["entry"]) * pos["d"] / pos["risk"]
        trades.append(_close(pos, b, len(b) - 1, b[-1][4], "open", r))
    return trades, T_, work, higher


def _cj(x):
    d, t, L, e = x[:4]
    return {"side": "long" if d > 0 else "short", "type": t, "fam": L["fam"], "lo": L["lo"], "hi": L["hi"], "name": L["name"], "edge": bool(e)}


def _sj(x):
    """A setup leg for the inspector: which confirmation, on which timeframe's candle."""
    return {"side": "long" if x["d"] > 0 else "short", "type": x["type"], "fam": x["L"]["fam"], "name": x["L"]["name"], "lo": x["L"]["lo"],
            "hi": x["L"]["hi"], "t": x["t"], "tf": x["tf"], "wickHi": x["hi"], "wickLo": x["lo"]}


def _next_level(lv, px, d, gap):
    return _next_level2(lv, px, d, gap)[0]


def _next_level2(lv, px, d, gap):
    best, tf = None, None
    for L in lv:
        edge = L["lo"] if d > 0 else L["hi"]
        if (edge - px) * d >= gap and (best is None or (edge - best) * d < 0):
            best, tf = edge, L.get("tf") or next((s[0] for s in L["src"] if isinstance(s, tuple)), None)
    return best, tf


def _close(pos, b, i, px, why, r=None):
    d = pos["d"]
    if r is None:
        r = (px - pos["entry"]) * d / pos["risk"]
    r_total = (pos["scaled"] * pos.get("scaled_r", 0) + (1 - pos["scaled"]) * r - pos["cost"]) * pos.get("size", 1.0)
    t0 = datetime.fromtimestamp(b[pos["i"]][0], timezone.utc)
    return {"pair": pos["pair"], "side": "long" if d > 0 else "short", "entry": t0.strftime("%Y-%m-%d %H:%M"),
            "exit": datetime.fromtimestamp(b[i][0], timezone.utc).strftime("%Y-%m-%d %H:%M"), "px": round(pos["entry"], 5), "xp": round(px, 5),
            "stop": round(pos["stop0"], 5), "tgt": round(pos["tgt0"], 5), "R": round(r_total, 3), "why": why, "bars": i - pos["i"],
            "fams": pos["fams"], "types": pos["types"], "legs": pos["legs"], "harm": pos["harm"], "harmTfs": pos["harmTfs"], "tgtTf": pos["tgtTf"],
            "edge": pos["edge"], "st": pos["st"], "levels": pos["levels"], "work": pos["work"], "probe": pos.get("size", 1.0) < 1,
            "probeWhy": pos.get("probeWhy", []), "pips": pos.get("pips"), "lots": pos.get("lots")}


def _manage(pos, b, i, lv, conf, L1, tol, P, max_hold):
    """One candle of the open trade (from its entry candle on). Returns the closed trade or None."""
    if i < pos["i"]:
        return None
    d, o, h, l, c = pos["d"], b[i][1], b[i][2], b[i][3], b[i][4]
    if (d > 0 and l <= pos["stop"]) or (d < 0 and h >= pos["stop"]):          # stop first (conservative)
        px = min(o, pos["stop"]) if d > 0 else max(o, pos["stop"])
        return _close(pos, b, i, px, "stop")
    if pos.get("soft") is not None and i > pos["i"] and (c - pos["soft"]) * d < -tol:
        return _close(pos, b, i, c, "soft stop (closed through the setup level)")
    if pos["mode"] == "fixed":
        if (d > 0 and h >= pos["tgt"]) or (d < 0 and l <= pos["tgt"]):
            return _close(pos, b, i, pos["tgt"], "target")
    else:
        reached = (d > 0 and h >= pos["tgt"]) or (d < 0 and l <= pos["tgt"])
        if reached:                                        # a close beyond it -> stop to it, next level; a close back -> exit
            if (c - pos["tgt"]) * d > tol:
                nxt = _next_level(lv, c, d, 0.5 * (L1.A[i] or 1e-9))
                pos["stop"] = pos["tgt"] - d * P["buf"] * (L1.A[i] or 1e-9)
                if nxt is None:
                    return _close(pos, b, i, c, "target (no next level)")
                pos["tgt"] = nxt
            else:
                return _close(pos, b, i, c, "reversed at level")
        if any(x[0] == -d for x in conf):
            return _close(pos, b, i, c, "opposite confirmation")
        for p in L1.by_c.get(i, []):                       # structure change on the working timeframe
            prev = p.get("prev")
            if prev is None or i - pos["i"] < 2:
                continue
            if d > 0 and p["t"] == "L" and p["px"] < prev:
                return _close(pos, b, i, c, "lower low")
            if d < 0 and p["t"] == "H" and p["px"] > prev:
                return _close(pos, b, i, c, "higher high")
            if not pos["scaled"] and ((d > 0 and p["t"] == "H" and p["px"] < prev) or (d < 0 and p["t"] == "L" and p["px"] > prev)):
                pos["scaled"], pos["scaled_r"] = 0.5, (c - pos["entry"]) * d / pos["risk"]     # weakness: scale out half
    if i - pos["i"] >= max_hold:
        return _close(pos, b, i, c, "time")
    return None


# ---------------------------------------------------------------- stats

def stats(ts):
    if not ts:
        return {"n": 0}
    R = [t["R"] for t in ts]
    eq = pk = dd = 0.0
    for r in R:
        eq += r
        pk = max(pk, eq)
        dd = min(dd, eq - pk)
    pos_, neg = sum(r for r in R if r > 0), -sum(r for r in R if r < 0)
    m = sum(R) / len(R)
    sd = math.sqrt(sum((r - m) ** 2 for r in R) / (len(R) - 1)) if len(R) > 1 else 0
    # drawdown as % of the account at 1 % risk a full trade, compounded (peak to trough; the method's line: 10 %, 15 % at
    # tricky times), the longest losing streak and how likely a streak that long is over this many trades
    bal = pkb = 1.0
    ddp = 0.0
    run = streak = 0
    for r in R:
        bal *= 1 + 0.01 * r
        pkb = max(pkb, bal)
        ddp = max(ddp, (pkb - bal) / pkb)
        run = run + 1 if r < 0 else 0
        streak = max(streak, run)
    q = sum(1 for r in R if r < 0) / len(R)
    return {"n": len(R), "win": round(sum(1 for r in R if r > 0) / len(R), 3), "avgR": round(m, 3), "sumR": round(sum(R), 1),
            "pf": round(pos_ / neg, 2) if neg else None, "ddR": round(dd, 1), "t": round(m / sd * math.sqrt(len(R)), 2) if sd else None,
            "ddPct": round(ddp * 100, 1), "streak": streak, "streakP": round(_streak_p(len(R), streak, q), 3) if streak else None,
            "probes": sum(1 for t in ts if t.get("probe"))}


def _streak_p(n, k, q):
    """P(at least one run of k losses in n trades, each lost with probability q)."""
    if k <= 0:
        return 1.0
    st = [0.0] * k                                          # st[j]: no run of k yet, current run j
    st[0] = 1.0
    hit = 0.0
    for _ in range(n):
        nx = [0.0] * k
        for j, v in enumerate(st):
            if not v:
                continue
            nx[0] += v * (1 - q)
            if j + 1 == k:
                hit += v * q
            else:
                nx[j + 1] += v * q
        st = nx
    return hit


def group(ts, key):
    g = {}
    for t in ts:
        g.setdefault(key(t), []).append(t)
    return [{"key": k, **stats(v)} for k, v in sorted(g.items(), key=lambda kv: str(kv[0]))]


def summarize(ts, split):
    closed = [t for t in ts if t["why"] != "open"]
    return {"all": stats(closed), "train": stats([t for t in closed if t["entry"] < split]), "test": stats([t for t in closed if t["entry"] >= split]),
            "pair": group(closed, lambda t: t["pair"]), "year": group(closed, lambda t: t["entry"][:4]), "fams": group(closed, lambda t: t["fams"]),
            "types": group(closed, lambda t: t["types"]), "side": group(closed, lambda t: t["side"]), "why": group(closed, lambda t: t["why"]),
            "legs": group(closed, lambda t: t.get("legs", "")),
            "harm": group(closed, lambda t: f"{t.get('harm', 0)} higher timeframe(s) the same way" + (f" ({t['harmTfs']})" if t.get("harmTfs") else "")),
            "tgtTf": group(closed, lambda t: f"target on {t.get('tgtTf') or '?'}"),
            "edge": group(closed, lambda t: "at the edge" if t["edge"] else "inside a zone"),
            "probe": group(closed, lambda t: "probe: " + ", ".join(w.split(" (")[0] for w in t.get("probeWhy", [])) if t.get("probe") else "full size")}


# ---------------------------------------------------------------- job + API

def clean(cfg):
    P = dict(DEFAULT)
    for k, v in (cfg or {}).items():
        if k not in DEFAULT:
            continue
        if isinstance(DEFAULT[k], bool):
            P[k] = v in (True, "true", "1", 1, "on")
        elif isinstance(DEFAULT[k], (int, float)):
            try:
                P[k] = float(v)
            except (TypeError, ValueError):
                raise BadRequest(f"{k} must be a number.")
        else:
            P[k] = str(v)
    pairs = [x.strip().upper() for x in P["pairs"].split(",") if x.strip()]
    if not pairs or any(len(x) != 6 or not x.isalpha() for x in pairs):
        raise BadRequest("Pairs: comma-separated, e.g. EURUSD,GBPUSD.")
    P["pairs"] = ",".join(pairs)
    if P["stopMode"] not in ("setup", "structure", "level", "soft"):
        P["stopMode"] = "setup"
    if P["macro"] not in ("with", "any", "probe"):
        P["macro"] = "probe"
    tfs, work, higher = ladder(P)
    P["tfs"], P["work"] = ",".join(tfs), work
    if P["structTf"] not in higher + [work]:
        P["structTf"] = higher[-1] if higher else work
    return P


def _k(sub, what):
    return f"duomo/u/{sub}/{what}"


def start(sub, cfg):
    import jobs
    P = clean(cfg)
    store.put_json(_k(sub, "cfg"), P)
    store.put_json(_k(sub, "partial"), {"P": P, "done": {}})
    return jobs.start(sub, "duomo", "duomorun", {})


def run_job(sub, prog, deadline):
    st = store.get_json(_k(sub, "partial")) or {}
    P = st.get("P") or clean({})
    pairs = P["pairs"].split(",")
    if not update(pairs, prog, deadline - 120):
        return False
    done = st.get("done") or {}
    for p in pairs:
        if p in done:
            continue
        if time.time() > deadline - 100:
            store.put_json(_k(sub, "partial"), {"P": P, "done": done})
            return False
        m15 = None
        if P["work"] == "M15":
            ms = _mlist((date.fromisoformat(P["start"]) - timedelta(days=45)).isoformat(), now_ny().date().isoformat())
            if not update15(p, ms, prog, deadline - 150):
                store.put_json(_k(sub, "partial"), {"P": P, "done": done})
                return False
            m15 = bars15(p, ms)
        prog(f"Backtesting {p}…")
        b = bars(p, "2015-10-01")
        if len(b) < 500 or (m15 is not None and len(m15) < 2000):
            done[p] = {"fixed": [], "context": [], "error": "no data"}
            continue
        out = {}
        for mode in ("fixed", "context"):
            ts, _, _, _ = run_pair(p, b, dict(P, _mode=mode), m15)
            out[mode] = ts
        done[p] = out
        store.put_json(_k(sub, "partial"), {"P": P, "done": done})
    res = {"P": P, "at": iso(now_ny()), "modes": {}}
    for mode in ("fixed", "context"):
        ts = sorted([t for p in pairs for t in (done.get(p) or {}).get(mode, [])], key=lambda t: t["entry"])
        res["modes"][mode] = {"sum": summarize(ts, P["split"]), "list": ts[-3000:]}
    res["errors"] = {p: v.get("error") for p, v in done.items() if v.get("error")}
    store.put_json(_k(sub, "res"), res)
    return True


def view(sub):
    import jobs
    return {"cfg": store.get_json(_k(sub, "cfg")) or DEFAULT, "res": store.get_json(_k(sub, "res")), "job": jobs.status(sub, "duomo"),
            "tests": TESTS, "defaults": DEFAULT}


# the spec's test cases with readable prices (pair, tf, date, expected price or band)
TESTS = [
    {"id": "RZ5", "pair": "AUDUSD", "tf": "H1", "date": "2020-11-30", "kind": "zone", "lo": 0.7322, "hi": 0.7335, "note": "reversal zone capping the 9 / 17-18 / 23 Nov highs"},
    {"id": "RZ5b", "pair": "AUDUSD", "tf": "H1", "date": "2020-11-30", "kind": "zone", "lo": 0.7365, "hi": 0.7370, "note": "narrow zone above"},
    {"id": "SD1", "pair": "AUDUSD", "tf": "H1", "date": "2021-03-03", "kind": "zone", "lo": 0.7822, "hi": 0.7842, "note": "supply zone, last up candle before the drop"},
    {"id": "S2a", "pair": "EURUSD", "tf": "D1", "date": "2017-05-19", "kind": "line", "lo": 1.0865, "hi": 1.0865, "note": "daily swing at the March 2017 peak bodies"},
    {"id": "S2b", "pair": "EURUSD", "tf": "D1", "date": "2017-05-19", "kind": "line", "lo": 1.0389, "hi": 1.0389, "note": "daily swing at the Dec 2016 low bodies"},
    {"id": "S3a", "pair": "EURUSD", "tf": "H1", "date": "2017-05-19", "kind": "line", "lo": 1.1164, "hi": 1.1164, "note": "H1 swing, mid-May peak"},
    {"id": "S3b", "pair": "EURUSD", "tf": "H1", "date": "2017-05-19", "kind": "line", "lo": 1.1086, "hi": 1.1086, "note": "H1 swing, 18 May trough"},
    {"id": "B1", "pair": "EURUSD", "tf": "D1", "date": "2022-07-29", "kind": "zone", "lo": 1.000, "hi": 1.041, "note": "last Darvas box of the 2022 staircase"},
]


def levels_at(sub, pair, tf, day):
    """The levels the engine has for a pair / timeframe at the end of a day — to compare with the course's charts."""
    P = clean(store.get_json(_k(sub, "cfg")) or {})
    tf = {"H1": "H1", "H4": "H4", "D1": "D1", "W1": "W1", "M15": "M15"}.get(tf, tf)
    d = date.fromisoformat(day)
    b = bars(pair, "2015-10-01")
    if not b:
        raise BadRequest(f"No {pair} candles yet: run the backtest once (it downloads them).")
    m15 = None
    if tf == "M15":
        ms = _mlist((d - timedelta(days=40)).isoformat(), day)
        update15(pair, ms, lambda m: None, time.time() + 20)
        m15 = bars15(pair, ms)
    T_, _, _ = build(dict(P, tfs=tf, work=tf), b, m15)
    X = T_[tf]
    t_end = int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) + 86400
    i = bisect.bisect_right(X.end, t_end) - 1
    if i < 50:
        raise BadRequest(f"No {pair} {tf} candles before {day} yet.")
    lv = X.L.at(i + 1)
    px = X.b[i][4]
    out = sorted(({"fam": x["fam"], "lo": round(x["lo"], 5), "hi": round(x["hi"], 5), "name": x["name"], "strength": round(x["strength"], 2),
                   "dist": round((x["lo"] - px) / pip(pair), 1)} for x in lv), key=lambda x: -x["lo"])
    return {"pair": pair, "tf": tf, "date": day, "close": px, "atr": round(X.A[i] / pip(pair), 1), "levels": out,
            "candles": [r[:5] for r in X.b[max(0, i - 150):i + 1]]}


def check(sub):
    """Each spec test case: the nearest engine level (pips away) — a quick way to see if the mapping matches the course."""
    out = []
    for T in TESTS:
        try:
            v = levels_at(sub, T["pair"], T["tf"], T["date"])
        except BadRequest as e:
            out.append({**T, "error": str(e)})
            continue
        pp = pip(T["pair"])
        best = None
        for x in v["levels"]:
            dlo, dhi = abs(x["lo"] - T["lo"]) / pp, abs(x["hi"] - T["hi"]) / pp
            dmid = abs((x["lo"] + x["hi"]) / 2 - (T["lo"] + T["hi"]) / 2) / pp
            score = (dlo + dhi) / 2 if T["kind"] == "zone" else dmid
            if best is None or score < best[0]:
                best = (score, x)
        out.append({**T, "nearest": best[1] if best else None, "pips": round(best[0], 1) if best else None, "atr": v["atr"]})
    return out


# ---------------------------------------------------------------- inspector (Workspace overlay)

def _ensure(pair, months):
    """Download the months not stored yet (the inspector may look before any backtest ran)."""
    have = set(store.get_json(f"duomo/h1/{pair}/_have") or [])
    today = now_ny().date()
    cur = f"{today.year:04d}-{today.month:02d}"
    tried = store.get_json(f"duomo/h1/{pair}/_tried") or {}
    now_ = time.time()
    # a web request: one quick try per month, the current month at most every 2 hours, never more than ~10 s in all
    # (a slow or refusing Dukascopy used to hold the request past API Gateway's 29 s: 500 on every overlay)
    need = [m for m in months if m not in have and m <= cur and now_ - tried.get(m, 0) > (7200 if m == cur else 600)]
    if not need:
        return
    for m in need:
        tried[m] = now_
    store.put_json(f"duomo/h1/{pair}/_tried", tried)
    ex = ThreadPoolExecutor(8)
    futs = {ex.submit(_fetch, pair, int(k[:4]), int(k[5:7]), 1, 8): k for k in need}
    got = []
    try:
        for f in as_completed(futs, timeout=10):
            got.append((futs[f], f.result()))
    except Exception as e:
        print("duomo inline fetch cut short", pair, e)
    ex.shutdown(wait=False, cancel_futures=True)
    done = []
    for k, rows in got:
        if rows is None:
            continue
        store.put_json(f"duomo/h1/{pair}/{k}", rows)
        if k != cur:
            done.append(k)
    if done:
        store.put_json(f"duomo/h1/{pair}/_have", sorted(have | set(done)))


class Pending(Exception):
    """History still downloading in the background (the inspector answers with progress, the page asks again)."""


def _missing(pair, months):
    have = set(store.get_json(f"duomo/h1/{pair}/_have") or [])
    today = now_ny().date()
    cur = f"{today.year:04d}-{today.month:02d}"
    return [m for m in months if m not in have and FROM <= m < cur]      # (no data before FROM: nothing to wait for)


def _ensure_or_queue(sub, pair, months, m15=None):
    """Small gaps: downloaded now. Big ones: a background job downloads them (the web request has ~25 s)."""
    import jobs
    miss = _missing(pair, months)
    h15 = set(store.get_json(f"duomo/m15/{pair}/_have") or [])
    miss15 = [m for m in (m15 or []) if m not in h15 and FROM <= m]
    if len(miss) <= 4 and len(miss15) <= 1:
        _ensure(pair, months)
        if m15:
            update15(pair, m15, lambda m: None, time.time() + 18)
        return
    st = jobs.status(sub, "duomodl")
    if st.get("status") == "error" and str(st.get("msg", "")).startswith("Dukascopy") and st.get("at", "") > iso(now_ny() - timedelta(minutes=10)):
        raise BadRequest(st["msg"])                         # it failed a moment ago: say so instead of starting again
    if st.get("status") != "running":
        store.put_json(_k(sub, "dl"), {"pair": pair, "months": months, "m15": m15 or []})
        jobs.start(sub, "duomodl", "duomodl", {})
        st = jobs.status(sub, "duomodl")
    raise Pending(f"Downloading {pair} history for the engine ({len(miss)} months hourly{f', {len(miss15)} months 15-minute' if miss15 else ''}) — first time only. {st.get('msg') or ''}".strip())


def dl_job(sub, prog, deadline):
    q = store.get_json(_k(sub, "dl")) or {}
    pair, months, m15 = q.get("pair"), q.get("months") or [], q.get("m15") or []
    if not pair:
        return True
    miss = _missing(pair, months)
    total, fails = len(miss), q.get("fails", 0)
    for k in range(0, len(miss), 4):
        if time.time() > deadline:
            q["fails"] = fails
            store.put_json(_k(sub, "dl"), q)
            return False
        part = miss[k:k + 4]
        with ThreadPoolExecutor(2) as ex:
            got = list(ex.map(lambda ym: (ym, _fetch(pair, int(ym[:4]), int(ym[5:7]))), part))
        ok = [ym for ym, rows in got if rows is not None]
        for ym, rows in got:
            if rows is not None:
                store.put_json(f"duomo/h1/{pair}/{ym}", rows)
        if ok:
            have = set(store.get_json(f"duomo/h1/{pair}/_have") or [])
            store.put_json(f"duomo/h1/{pair}/_have", sorted(have | set(ok)))
            fails = 0
        else:
            fails += 1
            if fails >= 3:                                   # Dukascopy refuses: stop and say why
                store.put_json(_k(sub, "dl"), {})
                raise RuntimeError(f"Dukascopy refused the {pair} download ({LAST_ERR or 'no answer'}). Try again later.")
        prog(f"{pair}: {max(0, total - k - len(part))} of {total} months left…")
        time.sleep(0.3)
    if m15 and not update15(pair, m15, lambda m: prog(f"{pair}: 15-minute {m}"), deadline):
        return False
    prog(f"{pair}: history ready.")
    return True


def _mlist(a, b):
    y, m = int(a[:4]), int(a[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= b[:7]:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def inspect(sub, pair, start, end, mode="context", tfs=None, work=None):
    """Everything the engine saw between two dates, candle by candle, on every timeframe of the ladder: the levels each
    timeframe had (built on its own candles), its zig zag pivots, its structure, its EMA, every Type 1 / 2 / 3 close at
    its own closes, every working-timeframe setup with why it was taken or skipped (and which higher-timeframe closes
    were still pending), and the trades."""
    pair = pair.upper()
    if len(pair) != 6 or not pair.isalpha():
        raise BadRequest("Pair: e.g. EURUSD.")
    try:
        d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        raise BadRequest("Dates: YYYY-MM-DD.")
    cfg = dict(store.get_json(_k(sub, "cfg")) or {})
    if tfs:
        cfg["tfs"] = tfs
    if work:
        cfg["work"] = work
    P = clean(cfg)
    span_max = 21 if P["work"] == "M15" else 62
    if d1 < d0 or (d1 - d0).days > span_max:
        raise BadRequest(f"Pick at most {span_max} days on {P['work']}.")
    big = "W1" in P["tfs"] or "D1" in P["tfs"]
    warm_h = d0 - timedelta(days=1100 if "W1" in P["tfs"] else 450 if big else 270)
    warm_w = d0 - timedelta(days=40 if P["work"] == "M15" else 270)
    tail = d1 + timedelta(days=10)
    hm = _mlist(warm_h.isoformat(), tail.isoformat())
    _ensure_or_queue(sub, pair, hm, _mlist(warm_w.isoformat(), tail.isoformat()) if P["work"] == "M15" else None)
    with ThreadPoolExecutor(8) as ex:
        parts = list(ex.map(lambda k: store.get_json(f"duomo/h1/{pair}/{k}") or [], hm))
    t_tail = int(datetime(tail.year, tail.month, tail.day, tzinfo=timezone.utc).timestamp())
    h1 = sorted((r for p_ in parts for r in p_ if r[1] > 0 and r[0] < t_tail), key=lambda r: r[0])
    m15 = None
    if P["work"] == "M15":
        ms = _mlist(warm_w.isoformat(), tail.isoformat())
        m15 = [r for r in bars15(pair, ms) if r[0] < t_tail]
    t0 = int(datetime(d0.year, d0.month, d0.day, tzinfo=timezone.utc).timestamp())
    t1 = int(datetime(d1.year, d1.month, d1.day, tzinfo=timezone.utc).timestamp()) + 86400
    short = int(datetime(warm_w.year, warm_w.month, warm_w.day, tzinfo=timezone.utc).timestamp()) - 40 * 86400
    h1s = [r for r in h1 if r[0] >= short]
    wb = m15 if P["work"] == "M15" else (h1s if P["work"] == "H1" else agg(h1s, P["work"], 3600)[0])
    ts = [r[0] for r in wb]
    i0, i1 = bisect.bisect_left(ts, t0), bisect.bisect_left(ts, t1) - 1
    if i1 < i0 or i0 < 100:
        raise BadRequest(f"Not enough {pair} candles around {start} (data starts {FROM}).")
    T = {"i0": i0, "i1": i1, "ev": {}, "lv": {}, "hev": [], "tw0": 0, "tw1": t1}       # every higher close since the warm-up start
    trades, T_, wk, higher = run_pair(pair, h1, dict(P, _mode=mode if mode in ("fixed", "context") else "context", _trace=T, start=warm_w.isoformat()), m15,
                                      short_from=short)
    out_tf = {}
    show0 = {name: (t0 if name == wk else t0 - max(8 * 86400, 30 * X.sec)) for name, X in T_.items()}   # higher charts: some context before
    for name, X in T_.items():
        k0 = bisect.bisect_left([r[0] for r in X.b], show0[name])
        k1 = bisect.bisect_left([r[0] for r in X.b], t1) - 1
        spans = {}
        for k in sorted(T["lv"].get(name, {})):
            if not (k0 - 2 <= k <= k1 + 1):
                continue
            for fam, lo, hi, nm in T["lv"][name][k]:
                if fam in ("ema", "trend"):
                    continue
                key = (fam, round(lo, 6), round(hi, 6))
                sp = spans.get(key)
                if sp and sp["k1"] >= k - 1:
                    sp["k1"] = k
                    sp["seg"][-1][1] = k
                elif sp:
                    sp["k1"] = k
                    sp["seg"].append([k, k])
                else:
                    spans[key] = {"fam": fam, "lo": lo, "hi": hi, "name": nm, "k1": k, "seg": [[k, k]]}
        pv_at = {}
        for p_ in X.L.piv:
            pv_at[(p_["t"], round(p_["lvl"], 6))] = p_["i"]
        lv = []
        for sp in spans.values():
            for n_, (a_, z_) in enumerate(sp["seg"]):
                t0_ = X.b[a_][0]
                if sp["fam"] == "swing" and n_ == 0:
                    pi_ = pv_at.get((sp["name"].split()[1], round(sp["lo"], 6)))
                    if pi_ is not None and pi_ < a_:
                        t0_ = X.b[pi_][0]
                lv.append({"tf": name, "fam": sp["fam"], "lo": round(sp["lo"], 6), "hi": round(sp["hi"], 6), "name": sp["name"], "t0": t0_,
                           "t1": X.end[z_], "key": "unbroken" in sp["name"] or sp["fam"] == "fib"})
        piv = [{"tf": name, "t": X.b[p_["i"]][0], "tc": X.end[p_["c"]], "type": p_["t"], "px": p_["px"], "lvl": p_["lvl"], "size": p_["size"]}
               for p_ in X.L.piv if X.b[p_["i"]][0] >= t0 - 40 * X.sec and X.b[p_["i"]][0] < t1]
        struct_ = [[X.b[k][0], X.st[k]] for k in range(max(0, k0 - 2), min(len(X.b), k1 + 1))]
        ema_ = [[X.b[k][0], round(X.L.ema[k - 1], 6)] for k in range(max(1, k0 - 2), min(len(X.b), k1 + 1))] if X.L.ema else []
        # trend lines: drawn from the first anchor to the end (or the view's end), dashed until confirmed
        tls = []
        for L_ in X.L.tl:
            if L_["born"] > k1 + 1 or L_["end"] < k0 - 2:
                continue
            e_ = min(L_["end"], len(X.b) - 1, k1 + 1)
            yv = lambda k: round(L_["v1"] + L_["s"] * (k - L_["i1"]), 6)
            tls.append({"tf": name, "id": L_["id"], "typ": L_["typ"], "d": L_["d"], "t1": X.b[L_["i1"]][0], "p1": yv(L_["i1"]),
                        "t2": X.end[e_], "p2": yv(e_ + 1), "born": X.end[L_["born"]], "conf": X.end[L_["conf"]] if L_["conf"] is not None else None,
                        "down": X.end[L_["down"]] if L_["down"] is not None else None, "na": L_["na"], "how": L_["how"], "rev": L_["rev"], "fails": L_.get("fails", 0),
                        "anchors": [[X.b[k][0], yv(k)] for k in L_["anchors"]]})
        out_tf[name] = {"levels": lv, "pivots": piv, "struct": struct_, "ema": ema_, "sec": X.sec, "tl": tls}
    ev = []
    for i in range(i0, i1 + 1):
        e = T["ev"].get(i)
        if e and (e["conf"] or e["dec"]):
            ev.append({"t": wb[i][0], "tf": wk, "atr": round(e["atr"], 6), "conf": e["conf"], "dec": e["dec"], "pend": e.get("pend", [])})
    for e in T["hev"]:
        if e["conf"] and e["t"] >= show0.get(e["tf"], t0):
            ev.append({"t": e["t"], "tf": e["tf"], "atr": round(e["atr"], 6), "conf": e["conf"], "dec": [], "pend": []})
    ev.sort(key=lambda e: (e["t"], TF_ORDER.index(e["tf"])))
    tr = []
    for t in trades:
        te = int(datetime.strptime(t["entry"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp())
        tx = int(datetime.strptime(t["exit"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp())
        if tx >= t0 and te < t1:
            tr.append({**t, "te": te, "tx": tx})
    return {"pair": pair, "from": start, "to": end, "mode": mode, "P": P, "work": wk, "higher": higher, "tfs": out_tf, "events": ev, "trades": tr,
            "notes": [f"{wk} levels from {warm_w.isoformat()}, higher timeframes from {warm_h.isoformat()}; each timeframe on its own candles."]}
