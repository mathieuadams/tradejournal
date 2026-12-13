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
Costs: spread + slip (pips) each trade, in R."""
import bisect
import lzma
import math
import struct
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import store
from util import BadRequest, iso, now_ny

PAIRS = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "USDCAD", "USDCHF", "NZDUSD"]
SPREAD = {"EURUSD": 0.8, "GBPUSD": 1.2, "USDJPY": 0.9, "AUDUSD": 1.0, "USDCAD": 1.5, "USDCHF": 1.5, "NZDUSD": 1.6}
FROM = "2016-01"
FETCH = None                                   # tests: function(pair, y, m) -> [[t, o, h, l, c, v]]
DEFAULT = {"pairs": ",".join(PAIRS), "start": "2016-01-01", "split": "2022-01-01", "zz": 2.0, "tol": 0.1, "single": False,
           "macro": "with", "herd": 3.0, "buf": 0.1, "minRR": 1.0, "slip": 0.3, "swingKeep": 8, "majorLife": 1500,
           "sdMove": 2.5, "sdMax": 1.2, "sdLife": 600, "rzMax": 0.6, "rzErr": 1.1, "rzLife": 800, "noRzSwing": True,
           "maxHold": 240, "families": "swing,darvas,sd,rz,ema"}


def pip(pair):
    return 0.01 if pair.endswith("JPY") else 0.0001


# ---------------------------------------------------------------- data

def _fetch(pair, y, m):
    """[[t (unix s), o, h, l, c, v]] of one month of H1 BID candles; [] for none; None on failure."""
    if FETCH:
        return FETCH(pair, y, m)
    u = f"https://datafeed.dukascopy.com/datafeed/{pair}/{y}/{m - 1:02d}/BID_candles_hour_1.bi5"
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


def _ny_hour(t):
    """Hours since the forex day began (17:00 New York) — DST approximated by the US rule."""
    d = datetime.fromtimestamp(t, timezone.utc)
    y = d.year
    dst0 = datetime(y, 3, 8 + (6 - datetime(y, 3, 8).weekday()) % 7, 7, tzinfo=timezone.utc)
    dst1 = datetime(y, 11, 1 + (6 - datetime(y, 11, 1).weekday()) % 7, 6, tzinfo=timezone.utc)
    off = 4 if dst0 <= d < dst1 else 5
    return (d.hour - off - 17) % 24


def h4(b):
    """H4 candles from H1 (blocks of 4 hours from 17:00 New York); each carries the index of its last H1 candle."""
    out, cur = [], None
    for i, r in enumerate(b):
        blk = (r[0] - _ny_hour(r[0]) % 4 * 3600) // 3600
        if cur and cur[0] == blk and r[0] - cur[7] <= 3 * 3600:
            cur[2], cur[3], cur[4], cur[5], cur[6], cur[7], cur[8] = max(cur[2], r[2]), min(cur[3], r[3]), r[4], cur[5] + r[5], cur[6], r[0], i
        else:
            if cur:
                out.append(cur)
            cur = [blk, r[1], r[2], r[3], r[4], r[5], r[0], r[0], i]       # blk, o, h, l, c, v, t0, tlast, last H1 index
    if cur:
        out.append(cur)
    return [[c[6], c[1], c[2], c[3], c[4], c[5], c[8]] for c in out]   # t, o, h, l, c, v, last H1 index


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
        self.by_c = {}
        prev_same = {}
        for p in self.piv:
            p["prev"] = prev_same.get(p["t"])
            prev_same[p["t"]] = p["px"]
            self.by_c.setdefault(p["c"], []).append(p)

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
            for p in self.piv[w0:max(0, n_known - kk)]:
                if p["size"] < self.major:
                    continue
                revs = [c for c in self.rev.get(p["id"], []) if c < i]
                last = max([p["i"]] + revs)               # a later pivot at it revives it
                if i - last <= P["majorLife"]:
                    majors.append(p)
            for p in majors + keep:
                out.append({"fam": "swing", "kind": "line", "lo": p["lvl"], "hi": p["lvl"], "src": frozenset([("p", p["id"]), ("c", p["i"])]),
                            "strength": p["size"], "name": f"swing {p['t']} {p['lvl']:.5g}"})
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
        if self.ema and i > 0:
            e = self.ema[i - 1]
            out.append({"fam": "ema", "kind": "line", "lo": e, "hi": e, "src": frozenset([("e", 0)]), "strength": 1.0, "name": f"ema13 {e:.5g}"})
        for L in out:
            L["src"] = frozenset((self.tag,) + x for x in L["src"])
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
        # long: approached from above (support)
        if pc > hi + tol or (pc < lo - tol and ppc > hi + tol):
            if pc > hi + tol:
                if lo - tol <= l <= hi + tol and c > hi + tol:
                    out.append((1, 1, L, abs(l - hi) <= tol or abs(l - lo) <= tol))
                elif l < lo - tol and lo - tol <= c <= hi + tol:
                    out.append((1, 2, L, abs(c - hi) <= tol or abs(c - lo) <= tol))
            elif c > hi + tol and l <= hi + tol:               # previous candle closed below, this one trades back across it
                out.append((1, 3, L, True))
        # short: approached from below (resistance)
        if pc < lo - tol or (pc > hi + tol and ppc < lo - tol):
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


# ---------------------------------------------------------------- one pair

def run_pair(pair, b, P, prog=lambda m: None):
    fam = set(x.strip() for x in str(P["families"]).split(",") if x.strip())
    A = atr(b)
    L1 = Levels(b, A, P, fam)
    b4 = h4(b)
    A4 = atr(b4)
    L4 = Levels(b4, A4, P, fam, "h4")
    h4_at = {r[6]: k for k, r in enumerate(b4)}             # H1 index -> the H4 candle closing with it
    h4_last = [r[6] for r in b4]
    st4s = structure_series(L4.piv, len(b4))
    pp = pip(pair)
    cost_px = (SPREAD.get(pair, 1.5) + P["slip"]) * pp
    trades, pending, h4pend = [], [], []
    pos = None
    start_i = next((i for i, r in enumerate(b) if datetime.fromtimestamp(r[0], timezone.utc).strftime("%Y-%m-%d") >= P["start"]), 0)
    T = P.get("_trace")                                   # inspector: {"i0", "i1", "ev": {i: {...}}}
    for i in range(max(30, start_i), len(b)):
        a = A[i] or 1e-9
        tol = P["tol"] * a
        lv = L1.at(i)
        conf = confirmations(b, i, lv, tol)
        tr = None
        if T and T["i0"] <= i <= T["i1"]:
            tr = T["ev"].setdefault(i, {"conf": [_cj(x) for x in conf], "dec": [], "h4": [], "atr": a})
            T["lv"][i] = [(L["fam"], L["lo"], L["hi"], L["name"]) for L in lv]
        # count retests of S/D zones
        for L in lv:
            if L["fam"] == "sd" and b[i][3] <= L["hi"] and b[i][2] >= L["lo"]:
                L1.sd_touch[L["sd"]] = L1.sd_touch.get(L["sd"], 0) + (0 if L1.sd_touch.get(("last", L["sd"])) == i - 1 else 1)
                L1.sd_touch[("last", L["sd"])] = i
        # H4 confirmations at H4 closes
        k4 = h4_at.get(i)
        if k4 is not None and k4 > 2:
            lv4 = L4.at(k4)
            for L in lv4:                                 # retests of the H4 supply / demand zones
                if L["fam"] == "sd" and b4[k4][3] <= L["hi"] and b4[k4][2] >= L["lo"]:
                    L4.sd_touch[L["sd"]] = L4.sd_touch.get(L["sd"], 0) + (0 if L4.sd_touch.get(("last", L["sd"])) == k4 - 1 else 1)
                    L4.sd_touch[("last", L["sd"])] = k4
            if T is not None:
                T.setdefault("lv4", {})[k4] = [(L["fam"], L["lo"], L["hi"], L["name"]) for L in lv4]
            c4 = confirmations(b4, k4, lv4, P["tol"] * (A4[k4] or 1e-9))
            h4pend = [(d, t, L, e, i, b4[k4][2], b4[k4][3]) for (d, t, L, e) in c4] + [x for x in h4pend if i - x[4] < 4]
            if tr is not None:
                tr["h4"] = [_cj(x) for x in c4]
        h4pend = [x for x in h4pend if i - x[4] < 4 and not _broken(x, b[i][4])]
        # manage the open position first
        if pos:
            done = _manage(pos, b, i, lv, conf, L1, tol, P)
            if done:
                trades.append(done)
                pos = None
        if pos or i + 1 >= len(b):
            if tr is not None and conf:
                tr["dec"].append({"why": "already in a trade" if pos else "last candle"})
            pending = [(d, t, L, e, i, b[i][2], b[i][3]) for (d, t, L, e) in conf]
            continue
        # setups: doubles from this candle, the previous one, and H4
        cand = [(d, t, L, e, i, b[i][2], b[i][3]) for (d, t, L, e) in conf]
        pool = cand + [x for x in pending if not _broken(x, b[i][4])] + [x + ("h4",) for x in h4pend]
        best = None
        for d in (1, -1):
            mine = [x for x in cand if x[0] == d]
            if not mine:
                continue
            side = "long" if d > 0 else "short"

            def no(why, **kw):
                if tr is not None:
                    tr["dec"].append({"side": side, "why": why, **kw})
            others = [x for x in pool if x[0] == d]
            pair_ = None
            for x in mine:
                for y in others:
                    if y is x:
                        continue
                    if _independent(x[2], y[2], P):
                        pair_ = (x, y)
                        break
                if pair_:
                    break
            if not pair_ and not P["single"]:
                no("single confirmation only (no independent second level)")
                continue
            setup = pair_ or (mine[0],)
            sj = [_sj(x, b) for x in setup]
            if any(x[0] == -d for x in h4pend):
                no("H4 confirmation the other way", setup=sj)
                continue                                  # the higher timeframe points the other way
            k4n = bisect.bisect_right(h4_last, i) - 1         # the last H4 candle closed by now
            st4 = st4s[k4n] if k4n >= 0 else "mixed"
            if P["macro"] == "with" and st4 != ("bull" if d > 0 else "bear"):
                no(f"H4 structure is {st4}", setup=sj)
                continue
            if max(b[j][2] - b[j][3] for j in range(i - 2, i + 1)) > P["herd"] * a:
                no("herd candle in the last 3", setup=sj)
                continue                                  # herd candle in the last 3
            lows = [x[6] for x in setup if len(x) < 8] + [b[i][3]]
            highs = [x[5] for x in setup if len(x) < 8] + [b[i][2]]
            stop = (min(lows) - P["buf"] * a) if d > 0 else (max(highs) + P["buf"] * a)
            entry = b[i + 1][1]
            risk = (entry - stop) * d
            if risk <= 0.2 * a:
                no("stop too close (< 0.2 ATR)", setup=sj, stop=stop, entry=entry)
                continue
            tgt = _next_level(lv, entry, d, 0.5 * a)
            if tgt is None or (tgt - entry) * d < P["minRR"] * risk:
                no("no target" if tgt is None else f"reward {((tgt - entry) * d / risk):.2f} R < {P['minRR']}", setup=sj, stop=stop, entry=entry, tgt=tgt)
                continue
            best = {"d": d, "setup": setup, "stop": stop, "entry": entry, "risk": risk, "tgt": tgt, "st4": st4}
            if tr is not None:
                tr["dec"].append({"side": side, "why": "TAKEN", "setup": sj, "stop": stop, "entry": entry, "tgt": tgt, "st4": st4})
            break
        pending = [(d, t, L, e, i, b[i][2], b[i][3]) for (d, t, L, e) in conf]
        if best:
            d = best["d"]
            fams = sorted({x[2]["fam"] for x in best["setup"]})
            types = "+".join(str(x[1]) for x in best["setup"])
            pos = {"pair": pair, "d": d, "i": i + 1, "entry": best["entry"], "stop": best["stop"], "stop0": best["stop"], "risk": best["risk"],
                   "tgt": best["tgt"], "tgt0": best["tgt"], "cost": cost_px / best["risk"], "fams": "+".join(fams), "types": types,
                   "h4": any(len(x) == 8 for x in best["setup"]), "edge": all(x[3] for x in best["setup"]), "st4": best["st4"],
                   "levels": [x[2]["name"] for x in best["setup"]], "mode": P.get("_mode", "fixed"), "scaled": 0.0}
    if pos:
        r = (b[-1][4] - pos["entry"]) * pos["d"] / pos["risk"]
        trades.append(_close(pos, b, len(b) - 1, b[-1][4], "open", r))
    return trades, L1, L4, b4


def _cj(x):
    d, t, L, e = x[:4]
    return {"side": "long" if d > 0 else "short", "type": t, "fam": L["fam"], "lo": L["lo"], "hi": L["hi"], "name": L["name"], "edge": bool(e)}


def _sj(x, b):
    """A setup leg for the inspector: which confirmation, on which candle (H1 index, or the H4 candle)."""
    return {"side": "long" if x[0] > 0 else "short", "type": x[1], "fam": x[2]["fam"], "name": x[2]["name"], "lo": x[2]["lo"], "hi": x[2]["hi"],
            "i": x[4], "tf": "H4" if len(x) == 8 else "H1", "wickHi": x[5], "wickLo": x[6]}


def _broken(x, close):
    """A pending confirmation is broken when a candle closes through its setup candle's wick."""
    d, hi, lo = x[0], x[5], x[6]
    return (d > 0 and close < lo) or (d < 0 and close > hi)


def _next_level(lv, px, d, gap):
    cands = []
    for L in lv:
        edge = L["lo"] if d > 0 else L["hi"]
        if (edge - px) * d >= gap:
            cands.append(edge)
    if not cands:
        return None
    return min(cands) if d > 0 else max(cands)


def _close(pos, b, i, px, why, r=None):
    d = pos["d"]
    if r is None:
        r = (px - pos["entry"]) * d / pos["risk"]
    r_total = pos["scaled"] * pos.get("scaled_r", 0) + (1 - pos["scaled"]) * r - pos["cost"]
    t0 = datetime.fromtimestamp(b[pos["i"]][0], timezone.utc)
    return {"pair": pos["pair"], "side": "long" if d > 0 else "short", "entry": t0.strftime("%Y-%m-%d %H:%M"),
            "exit": datetime.fromtimestamp(b[i][0], timezone.utc).strftime("%Y-%m-%d %H:%M"), "px": round(pos["entry"], 5), "xp": round(px, 5),
            "stop": round(pos["stop0"], 5), "tgt": round(pos["tgt0"], 5), "R": round(r_total, 3), "why": why, "bars": i - pos["i"],
            "fams": pos["fams"], "types": pos["types"], "h4": pos["h4"], "edge": pos["edge"], "st4": pos["st4"], "levels": pos["levels"]}


def _manage(pos, b, i, lv, conf, L1, tol, P):
    """One candle of the open trade (from its entry candle on). Returns the closed trade or None."""
    if i < pos["i"]:
        return None
    d, o, h, l, c = pos["d"], b[i][1], b[i][2], b[i][3], b[i][4]
    # stop first (conservative)
    if (d > 0 and l <= pos["stop"]) or (d < 0 and h >= pos["stop"]):
        px = min(o, pos["stop"]) if d > 0 else max(o, pos["stop"])
        return _close(pos, b, i, px, "stop")
    if pos["mode"] == "fixed":
        if (d > 0 and h >= pos["tgt"]) or (d < 0 and l <= pos["tgt"]):
            return _close(pos, b, i, pos["tgt"], "target")
    else:
        # context: at the target, a close beyond it -> stop to it, next level; a close back -> exit
        reached = (d > 0 and h >= pos["tgt"]) or (d < 0 and l <= pos["tgt"])
        if reached:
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
        # structure change on H1: a new pivot against the trade
        for p in L1.by_c.get(i, []):
            prev = p.get("prev")
            if prev is None or i - pos["i"] < 2:
                continue
            if d > 0 and p["t"] == "L" and p["px"] < prev:
                return _close(pos, b, i, c, "lower low")
            if d < 0 and p["t"] == "H" and p["px"] > prev:
                return _close(pos, b, i, c, "higher high")
            if not pos["scaled"] and ((d > 0 and p["t"] == "H" and p["px"] < prev) or (d < 0 and p["t"] == "L" and p["px"] > prev)):
                pos["scaled"], pos["scaled_r"] = 0.5, (c - pos["entry"]) * d / pos["risk"]     # weakness: scale out half
    if i - pos["i"] >= P["maxHold"]:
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
    return {"n": len(R), "win": round(sum(1 for r in R if r > 0) / len(R), 3), "avgR": round(m, 3), "sumR": round(sum(R), 1),
            "pf": round(pos_ / neg, 2) if neg else None, "ddR": round(dd, 1), "t": round(m / sd * math.sqrt(len(R)), 2) if sd else None}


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
            "h4": group(closed, lambda t: "with an H4 confirmation" if t["h4"] else "H1 only"),
            "edge": group(closed, lambda t: "at the edge" if t["edge"] else "inside a zone")}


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
    if P["macro"] not in ("with", "any"):
        P["macro"] = "with"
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
        prog(f"Backtesting {p}…")
        b = bars(p, "2015-10-01")
        if len(b) < 500:
            done[p] = {"fixed": [], "context": [], "error": "no data"}
            continue
        out = {}
        for mode in ("fixed", "context"):
            ts, _, _, _ = run_pair(p, b, dict(P, _mode=mode))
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


def _daily(b):
    """D1 candles (forex day from 17:00 New York) from H1."""
    out, cur = [], None
    for i, r in enumerate(b):
        day = (r[0] - _ny_hour(r[0]) * 3600) // 86400
        if cur and cur[0] == day:
            cur[2], cur[3], cur[4], cur[5], cur[7] = max(cur[2], r[2]), min(cur[3], r[3]), r[4], cur[5] + r[5], i
        else:
            if cur:
                out.append(cur)
            cur = [day, r[1], r[2], r[3], r[4], r[5], r[0], i]
    if cur:
        out.append(cur)
    return [[c[6], c[1], c[2], c[3], c[4], c[5], c[7]] for c in out]


def levels_at(sub, pair, tf, day):
    """The levels the engine has for a pair / timeframe at the end of a day — to compare with the course's charts."""
    P = store.get_json(_k(sub, "cfg")) or DEFAULT
    P = clean(P)
    b = bars(pair, "2015-10-01")
    if not b:
        raise BadRequest(f"No {pair} candles yet: run the backtest once (it downloads them).")
    bb = b if tf == "H1" else h4(b) if tf == "H4" else _daily(b)
    A = atr(bb)
    fam = set(P["families"].split(","))
    L = Levels(bb, A, P, fam)
    t_end = int(datetime.fromisoformat(day + "T23:59:00+00:00").timestamp())
    i = bisect.bisect_right([r[0] for r in bb], t_end) - 1
    if i < 50:
        raise BadRequest(f"No {pair} {tf} candles before {day} yet.")
    lv = L.at(i)
    px = bb[i][4]
    out = sorted(({"fam": x["fam"], "lo": round(x["lo"], 5), "hi": round(x["hi"], 5), "name": x["name"], "strength": round(x["strength"], 2),
                   "dist": round((x["lo"] - px) / pip(pair), 1)} for x in lv), key=lambda x: -x["lo"])
    return {"pair": pair, "tf": tf, "date": day, "close": px, "atr": round(A[i] / pip(pair), 1), "levels": out,
            "candles": [[r[0], r[1], r[2], r[3], r[4]] for r in bb[max(0, i - 150):i + 1]]}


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
    need = [m for m in months if m not in have and m <= cur]
    if not need:
        return
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(lambda k: (k, _fetch(pair, int(k[:4]), int(k[5:7]))), need))
    done = []
    for k, rows in got:
        if rows is None:
            continue
        store.put_json(f"duomo/h1/{pair}/{k}", rows)
        if k != cur:
            done.append(k)
    if done:
        store.put_json(f"duomo/h1/{pair}/_have", sorted(have | set(done)))


def _mlist(a, b):
    y, m = int(a[:4]), int(a[5:7])
    out = []
    while f"{y:04d}-{m:02d}" <= b[:7]:
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def inspect(sub, pair, start, end, mode="context"):
    """Everything the engine saw between two dates, candle by candle: the levels (H1 and H4), the zig zag pivots, the H4
    structure, every Type 1 / 2 / 3 close, every setup with why it was taken or skipped, and the trades."""
    pair = pair.upper()
    if len(pair) != 6 or not pair.isalpha():
        raise BadRequest("Pair: e.g. EURUSD.")
    try:
        d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError:
        raise BadRequest("Dates: YYYY-MM-DD.")
    if d1 < d0 or (d1 - d0).days > 62:
        raise BadRequest("Pick at most 2 months.")
    P = clean(store.get_json(_k(sub, "cfg")) or {})
    warm = d0 - timedelta(days=270)                       # 9 months to build the levels the same way as the backtest
    tail = d1 + timedelta(days=15)                        # room for the window's last trades to finish
    months = _mlist(warm.isoformat(), tail.isoformat())
    _ensure(pair, months)
    with ThreadPoolExecutor(8) as ex:
        parts = list(ex.map(lambda k: store.get_json(f"duomo/h1/{pair}/{k}") or [], months))
    b = sorted((r for p_ in parts for r in p_ if r[1] > 0), key=lambda r: r[0])
    t0 = int(datetime(d0.year, d0.month, d0.day, tzinfo=timezone.utc).timestamp())
    t1 = int(datetime(d1.year, d1.month, d1.day, tzinfo=timezone.utc).timestamp()) + 86400
    t_tail = int(datetime(tail.year, tail.month, tail.day, tzinfo=timezone.utc).timestamp())
    b = [r for r in b if r[0] < t_tail]
    ts = [r[0] for r in b]
    i0, i1 = bisect.bisect_left(ts, t0), bisect.bisect_left(ts, t1) - 1
    if i1 < i0 or i0 < 300:
        raise BadRequest(f"Not enough {pair} candles around {start} (data starts {FROM}).")
    T = {"i0": i0, "i1": i1, "ev": {}, "lv": {}}
    trades, L1, L4, b4 = run_pair(pair, b, dict(P, _mode=mode if mode in ("fixed", "context") else "context", _trace=T, start=warm.isoformat()))
    # level spans: one per level, from the first to the last candle it was in use
    spans = {}
    for i in range(i0, i1 + 1):
        for fam, lo, hi, name in T["lv"].get(i, []):
            if fam == "ema":
                continue
            key = ("H1", fam, round(lo, 6), round(hi, 6))
            sp = spans.get(key)
            if sp and sp["i1"] >= i - 1:
                sp["i1"] = i
            else:
                spans[key] = sp = {"tf": "H1", "fam": fam, "lo": lo, "hi": hi, "name": name, "i0": i, "i1": i, "seg": spans.get(key, {}).get("seg", [])}
                sp["seg"].append([i, i])
            sp["seg"][-1][1] = i
    k0 = bisect.bisect_left([r[0] for r in b4], t0)
    k1 = bisect.bisect_left([r[0] for r in b4], t1) - 1
    h4end = lambda k: b4[k][0] + 4 * 3600
    for k in range(k0, k1 + 1):
        for fam_, lo_, hi_, nm_ in T.get("lv4", {}).get(k, []):
            L = {"fam": fam_, "lo": lo_, "hi": hi_, "name": nm_}
            if L["fam"] == "ema":
                continue
            key = ("H4", L["fam"], round(L["lo"], 6), round(L["hi"], 6))
            sp = spans.get(key)
            if sp and sp["i1"] >= k - 1:
                sp["i1"] = k
                sp["seg"][-1][1] = k
            elif sp:
                sp["i1"] = k
                sp["seg"].append([k, k])
            else:
                spans[key] = {"tf": "H4", "fam": L["fam"], "lo": L["lo"], "hi": L["hi"], "name": L["name"], "i0": k, "i1": k, "seg": [[k, k]]}
    lv = []
    for sp in spans.values():
        for a_, z_ in sp["seg"]:
            if sp["tf"] == "H1":
                ta, tz = b[a_][0], b[z_][0] + 3600
            else:
                ta, tz = b4[a_][0], h4end(z_)
            lv.append({"tf": sp["tf"], "fam": sp["fam"], "lo": round(sp["lo"], 6), "hi": round(sp["hi"], 6), "name": sp["name"], "t0": ta, "t1": tz})
    piv = [{"tf": "H1", "t": b[p_["i"]][0], "tc": b[p_["c"]][0], "type": p_["t"], "px": p_["px"], "lvl": p_["lvl"], "size": p_["size"]}
           for p_ in L1.piv if i0 - 200 <= p_["i"] <= i1]
    piv += [{"tf": "H4", "t": b4[p_["i"]][0], "tc": h4end(p_["c"]) - 3600, "type": p_["t"], "px": p_["px"], "lvl": p_["lvl"], "size": p_["size"]}
            for p_ in L4.piv if k0 - 60 <= p_["i"] <= k1]
    st4 = structure_series(L4.piv, len(b4))
    struct = [[b4[k][0], st4[k]] for k in range(max(0, k0), min(len(b4), k1 + 1))]
    ev = []
    for i in range(i0, i1 + 1):
        e = T["ev"].get(i)
        if e and (e["conf"] or e["h4"] or e["dec"]):
            for x in e["dec"]:
                for leg in x.get("setup", []):
                    leg["t"] = b[leg.pop("i")][0]
            ev.append({"t": b[i][0], "atr": round(e["atr"], 6), "conf": e["conf"], "h4": e["h4"], "dec": e["dec"]})
    tr = []
    for t in trades:
        te = int(datetime.strptime(t["entry"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp())
        tx = int(datetime.strptime(t["exit"], "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp())
        if tx >= t0 and te < t1:
            tr.append({**t, "te": te, "tx": tx})
    ema1 = [[b[i][0], round(L1.ema[i - 1], 6)] for i in range(max(1, i0), i1 + 1)] if L1.ema else []
    ema4 = [[b4[k][0], round(L4.ema[k - 1], 6)] for k in range(max(1, k0), k1 + 1)] if L4.ema else []
    return {"pair": pair, "from": start, "to": end, "mode": mode, "P": P, "levels": lv, "ema": {"H1": ema1, "H4": ema4}, "pivots": piv, "struct": struct, "events": ev, "trades": tr,
            "notes": [f"Levels built from {warm.isoformat()} (9 months before the window), as in the backtest."]}
