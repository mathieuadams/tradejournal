"""Swing -> Std-dev channel: how stocks behave when they touch the lower lines of a long standard-deviation channel.

Universe: US-listed companies over `minCap` ($50B) market cap with over `minVol` (5M) shares traded a day on average
(FMP screener + profile averageVolume; today's list applied to the past: survivorship bias, the big winners are in it).
Prices: FMP dividend-adjusted daily bars from 2008.

The channel is the TradingView "Standard Deviation Channel" (linear regression of the close over `length` bars, lines at
k x the standard deviation of the residuals, divisor length-1), computed POINT IN TIME: each day fits only the bars up
to that day (the indicator itself refits on the last bar, so on a chart its past looks better than it was).

Study: a touch = the first day the low reaches the -2 (or -3) line. After it: how often the close gets back above the
line (5/10/20 days), how often the high reaches -1, 0 and +1 (each day's own lines) within `horizon` days and how fast,
how often it goes on to the next lower line first, the forward returns - for all touches, with a bullish FVG active,
with the inertia green, and both.

Strategy (one position per symbol, entry at a daily close):
  entry  "touch": the touch day; "reclaim": the first close back above the touched line within `win` days;
         "fvg": the first new bullish FVG within `win` days of the touch.
  filters at the entry: fvg = off / active (a bullish FVG is active, TOS memory) / new (one formed in the last `fvgK` days);
         inertia = off / green (70/40/20-day inertia all rising) / notRed.
  exit   the high reaches the `target` line (filled at it, or at the open above it); stop = none / lower (a close below the
         next lower line) / pct (`stopPct`% under the entry); else after `maxHold` sessions at the close.
Optimizer: random search over the settings ticked, ranked on the train period (before `split`), the test period beside it."""
import math
import random
import time
from datetime import timedelta

import store
from util import BadRequest, iso, now_ny

FROM = "2008-01-01"
DEFAULT = {"minCap": 50.0, "minVol": 5.0, "extra": "", "length": 1000, "horizon": 120, "line": -2, "entry": "reclaim", "win": 10,
           "fvg": "off", "fvgK": 10, "inertia": "off", "target": 0, "stop": "lower", "stopPct": 10.0, "maxHold": 120,
           "from": "2012-01-01", "split": "2021-01-01", "cost": 0.05}
SPACE = {"length": [500, 750, 1000, 1250, 1500], "line": [-2, -3], "entry": ["touch", "reclaim", "fvg"], "win": [3, 5, 10, 20],
         "fvg": ["off", "active", "new"], "fvgK": [5, 10, 20], "inertia": ["off", "green", "notRed"], "target": [-1, 0, 1, 2],
         "stop": ["none", "lower", "pct"], "stopPct": [5.0, 8.0, 12.0, 20.0], "maxHold": [20, 40, 60, 120, 250]}
CHOICES = {"line": (-2, -3), "entry": ("touch", "reclaim", "fvg"), "fvg": ("off", "active", "new"), "inertia": ("off", "green", "notRed"),
           "target": (-1, 0, 1, 2), "stop": ("none", "lower", "pct")}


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
    out["cost"] = max(0.0, min(2.0, out["cost"]))
    for k in ("from", "split"):
        out[k] = str(out[k])[:10]
    out["extra"] = ",".join(s.strip().upper() for s in str(out["extra"]).replace(" ", ",").split(",") if s.strip() and "/" not in s)[:400]
    return out


def _k(sub, what):
    return f"sdc/u/{sub}/{what}"


# ---------------------------------------------------------------- data

def universe(sub, c, refresh=False):
    key = _k(sub, "universe")
    hit = store.get_json(key) or {}
    if not refresh and hit.get("rows") and hit.get("at", "") >= iso(now_ny() - timedelta(days=7)) \
            and hit.get("minCap") == c["minCap"] and hit.get("minVol") == c["minVol"]:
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
                         "avgVol": round(av / 1e6, 2), "sector": r.get("sector") or p.get("sector") or ""})
    rows.sort(key=lambda x: -x["cap"])
    hit = {"rows": rows, "at": iso(now_ny()), "minCap": c["minCap"], "minVol": c["minVol"]}
    store.put_json(key, hit)
    return hit


def prices(sub, sym):
    key = f"sdc/px/{sym}"
    hit = store.get_json(key) or {}
    if hit.get("b") and hit.get("at", "") >= iso(now_ny() - timedelta(hours=18)):
        return hit["b"]
    import fmp
    try:
        raw = fmp._get(fmp._key(sub), "historical-price-eod/dividend-adjusted", {"symbol": fmp._sym(sym), "from": FROM}) or []
    except Exception:
        return hit.get("b")
    raw = raw if isinstance(raw, list) else (raw.get("historical") or [])
    b = sorted([str(r["date"])[:10], float(r.get("adjOpen") or r.get("open")), float(r.get("adjHigh") or r.get("high")),
                float(r.get("adjLow") or r.get("low")), float(r.get("adjClose") or r.get("close"))]
               for r in raw if r.get("date") and (r.get("adjClose") or r.get("close")) and (r.get("adjLow") or r.get("low")))
    b = [x for x in b if x[1] > 0 and x[2] >= x[3] > 0]
    store.put_json(key, {"b": b, "at": iso(now_ny())})
    return b


def channel(b, L):
    """Point-in-time regression channel: (base, std) per day (None before `L` bars)."""
    n = len(b)
    base, sd = [None] * n, [None] * n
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
            sd[t] = math.sqrt(max(0.0, sse) / (L - 1))
    return base, sd


class Sym:
    """One symbol's bars and the indicator series (channels cached per length)."""

    def __init__(self, sym, b):
        import diag
        self.sym, self.b = sym, b
        self.d = [x[0] for x in b]
        self.ch = {}
        fv = diag.fvg(b)
        self.bullA = [x[2] is not None for x in fv]
        self.bullNew = [x[4] for x in fv]
        rg = diag.regime(b)
        self.green = [x[0] for x in rg]
        self.red = [x[1] for x in rg]
        self.touch = {}

    def chan(self, L):
        if L not in self.ch:
            self.ch[L] = channel(self.b, L)
        return self.ch[L]

    def line(self, L, t, m):
        base, sd = self.chan(L)
        return None if base[t] is None else base[t] + m * sd[t]

    def touches(self, L, m):
        k = (L, m)
        if k not in self.touch:
            out, prev = [], False
            base, sd = self.chan(L)
            for t in range(len(self.b)):
                if base[t] is None:
                    continue
                on = self.b[t][3] <= base[t] + m * sd[t]
                if on and not prev:
                    out.append(t)
                prev = on
            self.touch[k] = out
        return self.touch[k]


def load(sub, c, prog=lambda m: None, deadline=None):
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
    L, H = c["length"], c["horizon"]
    res = {}
    for m in (-2, -3):
        groups = {"all": [], "fvg": [], "green": [], "both": [], "fvgAfter": []}
        for S in syms:
            b = S.b
            for t in S.touches(L, m):
                if S.d[t] < c["from"]:
                    continue
                e = _event(S, L, t, m, H)
                groups["all"].append(e)
                if S.bullA[t]:
                    groups["fvg"].append(e)
                if S.green[t]:
                    groups["green"].append(e)
                if S.bullA[t] and S.green[t]:
                    groups["both"].append(e)
                if any(S.bullNew[j] for j in range(t, min(len(b), t + c["win"] + 1))):
                    groups["fvgAfter"].append(e)
        res[str(m)] = {g: _agg(v) for g, v in groups.items()}
    return res


def _event(S, L, t, m, H):
    b = S.b
    n = len(b)
    e = {"reclaim": None, "hit": {}, "lowerFirst": False}
    c0 = b[t][4]
    lo = b[t][3]
    for j in range(t, min(n, t + H + 1)):
        if e["reclaim"] is None and b[j][4] > S.line(L, j, m):
            e["reclaim"] = j - t
        for k in (-1, 0, 1) + ((-2,) if m == -3 else ()):
            if k not in e["hit"] and j > t and b[j][2] >= S.line(L, j, k):
                e["hit"][k] = j - t
        if j > t and "low" not in e["hit"] and b[j][3] <= S.line(L, j, m - 1):
            e["hit"]["low"] = j - t
            if -1 not in e["hit"]:
                e["lowerFirst"] = True
        lo = min(lo, b[j][3])
    e["dd"] = lo / c0 - 1
    e["fwd"] = {h: (b[t + h][4] / c0 - 1) if t + h < n else None for h in (20, 60, 120)}
    return e


def _med(xs):
    xs = sorted(x for x in xs if x is not None)
    return xs[len(xs) // 2] if xs else None


def _agg(es):
    n = len(es)
    if not n:
        return {"n": 0}
    pct = lambda f: round(sum(1 for e in es if f(e)) / n, 3)
    out = {"n": n, "reclaim5": pct(lambda e: e["reclaim"] is not None and e["reclaim"] <= 5),
           "reclaim10": pct(lambda e: e["reclaim"] is not None and e["reclaim"] <= 10),
           "reclaim20": pct(lambda e: e["reclaim"] is not None and e["reclaim"] <= 20),
           "lower": pct(lambda e: "low" in e["hit"]), "lowerFirst": pct(lambda e: e["lowerFirst"]), "dd": _med(e["dd"] for e in es)}
    for k in (-2, -1, 0, 1):
        hit = [e["hit"][k] for e in es if k in e["hit"]]
        out[f"hit{k}"] = round(len(hit) / n, 3) if any(k in e["hit"] for e in es) or k != -2 else None
        out[f"days{k}"] = _med(hit)
    for h in (20, 60, 120):
        v = [e["fwd"][h] for e in es if e["fwd"][h] is not None]
        out[f"fwd{h}"] = _med(v)
        out[f"up{h}"] = round(sum(1 for x in v if x > 0) / len(v), 3) if v else None
    return out


# ---------------------------------------------------------------- strategy

def trades(syms, c):
    L, m = c["length"], c["line"]
    cost = c["cost"] / 100
    out = []
    for S in syms:
        b, n = S.b, len(S.b)
        busy = -1
        for t in S.touches(L, m):
            if t <= busy or S.d[t] < c["from"]:
                continue
            e = None
            for j in range(t, min(n, t + c["win"] + 1)):
                if c["entry"] == "touch":
                    e = t
                elif c["entry"] == "reclaim":
                    e = j if b[j][4] > S.line(L, j, m) else None
                else:
                    e = j if S.bullNew[j] else None
                if e is not None:
                    if c["fvg"] == "active" and not S.bullA[e]:
                        e = None
                    elif c["fvg"] == "new" and not any(S.bullNew[k] for k in range(max(0, e - c["fvgK"] + 1), e + 1)):
                        e = None
                    elif c["inertia"] == "green" and not S.green[e]:
                        e = None
                    elif c["inertia"] == "notRed" and S.red[e]:
                        e = None
                if e is not None or c["entry"] == "touch":
                    break
            if e is None or e <= busy:
                continue
            px = b[e][4]
            stop_px = px * (1 - c["stopPct"] / 100)
            x, why, xp = None, "time", None
            for j in range(e + 1, min(n, e + c["maxHold"] + 1)):
                o, h, l, cl = b[j][1:5]
                tg = S.line(L, j, c["target"])
                if c["stop"] == "pct" and l <= stop_px:
                    x, why, xp = j, "stop", min(o, stop_px)
                    break
                if h >= tg:
                    x, why, xp = j, "target", max(o, tg)
                    break
                if c["stop"] == "lower" and cl < S.line(L, j, m - 1):
                    x, why, xp = j, "stop", cl
                    break
            if x is None:
                x = min(n - 1, e + c["maxHold"])
                xp = b[x][4]
                why = "time" if x == e + c["maxHold"] else "open"
            busy = x
            out.append({"sym": S.sym, "entry": S.d[e], "exit": S.d[x], "px": round(px, 2), "xp": round(xp, 2), "ret": round(xp / px - 1 - 2 * cost, 4),
                        "days": x - e, "why": why, "touch": S.d[t]})
    out.sort(key=lambda r: r["entry"])
    return out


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
            "stop": round(sum(1 for t in ts if t["why"] == "stop") / len(ts), 3)}


def split_stats(ts, split):
    return {"all": stats(ts), "train": stats([t for t in ts if t["entry"] < split]), "test": stats([t for t in ts if t["entry"] >= split])}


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
    for S in syms:
        t = len(S.b) - 1
        base, sd = S.chan(L)
        if base[t] is None or not sd[t]:
            continue
        z = (S.b[t][4] - base[t]) / sd[t]
        tz = S.touches(L, m)
        last = S.d[tz[-1]] if tz else None
        out.append({"sym": S.sym, "d": S.d[t], "c": S.b[t][4], "z": round(z, 2), "lowZ": round((S.b[t][3] - base[t]) / sd[t], 2),
                    "lines": {k: round(base[t] + k * sd[t], 2) for k in (-3, -2, -1, 0, 1)}, "bullFvg": S.bullA[t], "green": S.green[t],
                    "red": S.red[t], "lastTouch": last, "recent": bool(tz and t - tz[-1] <= c["win"])})
    out.sort(key=lambda x: x["z"])
    return out[:60]


# ---------------------------------------------------------------- jobs

def run_job(sub, prog, deadline):
    st = store.get_json(_k(sub, "run")) or {}
    c = clean(st.get("cfg"))
    try:
        syms, u, miss = load(sub, c, prog, deadline - 90)
    except TimeoutError:
        return False                                    # prices still loading (cached as they come): go on in the next run
    prog("Study…")
    st_ = study(syms, c)
    prog("Backtest…")
    ts = trades(syms, c)
    res = {"cfg": c, "at": iso(now_ny()), "universe": {"n": len(u["rows"]), "rows": u["rows"], "at": u["at"]}, "missing": miss,
           "study": st_, "stats": split_stats(ts, c["split"]), "years": by_year(ts), "trades": ts[-800:], "today": today(syms, c),
           "open": [t for t in ts if t["why"] == "open"]}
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
