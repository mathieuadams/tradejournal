"""Duomo Lab: validate one tool at a time on one timeframe (15-minute forex candles).

For each object the tool creates (a support / resistance swing, a trend line, a reversal zone, a supply / demand zone, a
Darvas box edge) the lab follows its whole life, candle by candle, with no look-ahead for the life itself:
  born        when the engine could know it (a swing once its zig zag pivot is confirmed, a trend line once its second
              anchor is, a zone once its last reversal / its burst is)
  interacts   every candle that reaches it (within tol x ATR), classified from the side price came from:
                T1   wick reaches it, closes back on the approach side            (hold)
                T1*  wick pierces through, closes back on the approach side       (hold — "failure anywhere", zones)
                T2   pierces, closes ON it (within tol; inside, for a zone)       (hold)
                T3   the previous candle closed beyond it, this one trades back
                     and closes clearly back across                               (hold; the previous break becomes "false break")
                B    closes beyond it                                               (break — the level flips side, 1.4b)
              each hold is then scored by what price did next (outcome, measured after the fact): `respected` (setup
              completion) if price moves `react` ATR away from the level within `look` candles before a close past the
              setup candle's wick (setup break, 1.10).
  dies        exhausted — `maxFails` interactions in a row without a respected reaction (price trades through / around it)
              expired   — no respected reaction for `life` candles (a respected reaction revives it, 1.6)
              (trend lines) diverged — price more than `far` x ATR away for `life` / 2 candles
The random baseline: each object gets a twin born at the same candle, shifted by a random 1–3 ATR, run through the same
life. If the tool finds real levels, its respect rate beats its twins'."""
import bisect
import math
import random
import time
from datetime import date, datetime, timedelta, timezone

import store
import duomo as D
from util import BadRequest

TOOLS = {"swing": "Support / resistance (swing highs / lows)", "trend": "Trend lines (baseline + micro)", "rz": "Reversal zones",
         "sd": "Supply / demand (liquidity) zones", "darvas": "Darvas box edges"}
DEFAULT = {"zz": 2.0, "zzMacro": 5.0, "tol": 0.1, "react": 2.0, "look": 16, "maxFails": 2, "life": 1500, "far": 8.0, "sdMove": 2.5, "sdMax": 1.2,
           "rzMax": 0.6, "rzErr": 1.1, "rzLife": 800}


def clean(q):
    P = dict(DEFAULT)
    for k in DEFAULT:
        if q.get(k) not in (None, ""):
            try:
                P[k] = float(q[k])
            except (TypeError, ValueError):
                raise BadRequest(f"{k} must be a number.")
    P["look"], P["maxFails"], P["life"] = int(P["look"]), max(1, int(P["maxFails"])), int(P["life"])
    return P


# ---------------------------------------------------------------- the objects each tool creates

def swings(b, A, P):
    piv = D.zigzag(b, A, P["zz"])
    return [{"kind": "swing", "tag": "high" if p["t"] == "H" else "low", "born": p["c"], "i1": p["i"], "p1": p["lvl"], "i2": None, "p2": None,
             "lo": p["lvl"], "hi": p["lvl"], "why": f"zig zag {P['zz']:g} ATR {'peak' if p['t'] == 'H' else 'trough'} ({'wick' if p['lvl'] == p['px'] else 'body'}), wave {p['size']:.1f} ATR"}
            for p in piv]


def _line_ok(b, A, i1, p1, i2, p2, d, tol_k, upto):
    """No candle BODY closes through the line between its first anchor and `upto` (bodies first, 1.6)."""
    s = (p2 - p1) / (i2 - i1)
    touches = 0
    for j in range(i1 + 1, upto + 1):
        y, a = p1 + s * (j - i1), (A[j] or 1e-9) * tol_k
        body = min(b[j][1], b[j][4]) if d > 0 else max(b[j][1], b[j][4])
        if (body - y) * d < -a:
            return None
        ext = b[j][3] if d > 0 else b[j][2]
        if j not in (i1, i2) and abs(ext - y) <= a:
            touches += 1
    return touches


def trend_lines(b, A, P):
    """Rising lines under troughs (support) and falling lines over peaks (resistance), anchored on two zig zag pivots of
    the same wave scale (body edges, wick for a doji / long wick); valid when no body closes through the line between the
    first anchor and the second pivot's confirmation. Baseline = macro waves (zzMacro), micro = the working waves (zz).
    Among valid anchors: the one with the most kissing points, then the longest."""
    out = []
    for tag, k in (("baseline", P["zzMacro"]), ("micro", P["zz"])):
        piv = D.zigzag(b, A, k)
        for n, p in enumerate(piv):
            d = 1 if p["t"] == "L" else -1
            prev = [q for q in piv[:n] if q["t"] == p["t"]][-5:]
            best = None
            for q in prev:
                if (p["lvl"] - q["lvl"]) * d <= 0:           # rising lows / falling highs only
                    continue
                t = _line_ok(b, A, q["i"], q["lvl"], p["i"], p["lvl"], d, P["tol"], p["c"])
                if t is None:
                    continue
                score = (t, p["i"] - q["i"])
                if best is None or score > best[0]:
                    best = (score, q)
            if not best:
                continue
            q = best[1]
            dup = any(o["tag"] == tag and o["d"] == d and o["i2"] == p["i"] for o in out)
            if dup:
                continue
            out.append({"kind": "trend", "tag": tag, "d": d, "born": p["c"], "i1": q["i"], "p1": q["lvl"], "i2": p["i"], "p2": p["lvl"],
                        "why": f"{tag} {'rising support (troughs)' if d > 0 else 'falling resistance (peaks)'} · {best[0][0]} kissing point(s) between the anchors"})
    return out


def rzones(b, A, P):
    piv = D.zigzag(b, A, P["zz"])
    zs = D.rev_zones(b, A, piv, dict(P, rzLife=P["rzLife"]))
    return [{"kind": "rz", "tag": f"{z['n']} reversals", "born": z["from"], "lo": z["lo"], "hi": z["hi"], "i1": z["from"], "p1": z["lo"], "i2": None, "p2": None,
             "why": f"{z['n']} pivots within {(z['hi'] - z['lo']) / (A[z['from']] or 1e-9):.2f} ATR, erratic candles inside"} for z in zs]


def sdzones(b, A, P):
    piv = D.zigzag(b, A, P["zz"])
    zs = D.sd_zones(b, A, piv, P)
    return [{"kind": "sd", "tag": "demand" if z["dir"] > 0 else "supply", "born": z["from"], "lo": z["lo"], "hi": z["hi"], "i1": z["i"], "p1": z["lo"], "i2": None, "p2": None,
             "why": f"{'demand' if z['dir'] > 0 else 'supply'}: base candle wick to wick, then a {P['sdMove']:g}+ ATR burst through the last {'high' if z['dir'] > 0 else 'low'}"} for z in zs]


def darvas_edges(b, A, P):
    out = []
    for bx in D.darvas(b, A):
        st, en, top, bot = bx[0], bx[1], bx[2], bx[3]
        if top - bot < 0.5 * (A[min(en + 1, len(A) - 1)] or 1e-9):
            continue
        born = min(en + 4, len(b) - 1)                     # known once the box is closed (3 closes outside)
        for nm, v in (("top", top), ("bottom", bot)):
            out.append({"kind": "darvas", "tag": nm, "born": born, "lo": v, "hi": v, "i1": st, "p1": v, "i2": None, "p2": None,
                        "why": f"box {nm} (bodies), box {top - bot:.5f} tall"})
    return out


BUILD = {"swing": swings, "trend": trend_lines, "rz": rzones, "sd": sdzones, "darvas": darvas_edges}


# ---------------------------------------------------------------- the life of one object

def band(o, i):
    if o["kind"] == "trend":
        y = o["p1"] + (o["p2"] - o["p1"]) * (i - o["i1"]) / (o["i2"] - o["i1"])
        return y, y
    return o["lo"], o["hi"]


def life(o, b, A, P, i_max, shift=0.0):
    """Follow one object from its birth: interactions, reactions, death. `shift` (in price) moves it (random twin)."""
    tol_k, look, react = P["tol"], P["look"], P["react"]
    ev, fails, last_ok, pending_break = [], 0, o["born"], None
    end, reason, last_side = None, None, 0
    for i in range(o["born"] + 1, min(len(b), i_max + 1)):
        lo, hi = band(o, i)
        lo, hi = lo + shift, hi + shift
        lp, hp = band(o, i - 1)
        if b[i - 1][4] > hp + shift + tol_k * (A[i - 1] or 1e-9):
            last_side = 1
        elif b[i - 1][4] < lp + shift - tol_k * (A[i - 1] or 1e-9):
            last_side = -1
        a = A[i] or 1e-9
        tol = tol_k * a
        op, h, l, c = b[i][1], b[i][2], b[i][3], b[i][4]
        pc = b[i - 1][4]
        kind = None
        if pending_break is not None:                     # T3: a close beyond, then straight back across
            d = pending_break["d"]
            if (d > 0 and c > hi + tol and l <= hi + tol) or (d < 0 and c < lo - tol and h >= lo - tol):
                pending_break["type"] = "false break"
                kind, side = "T3", d
            pending_break = None
        if kind is None and lo - tol <= pc <= hi + tol and last_side:
            # the previous candle closed on the level (a T2, or inside a zone): only a close through the far side is new
            if (last_side > 0 and c < lo - tol) or (last_side < 0 and c > hi + tol):
                kind, side = "B", last_side
        if kind is None:
            if pc > hi + tol and l <= hi + tol:            # from above: support
                side = 1
                kind = ("T1" if l >= lo - tol else "T1*") if c > hi + tol else "T2" if c >= lo - tol else "B"
            elif pc < lo - tol and h >= lo - tol:          # from below: resistance
                side = -1
                kind = ("T1" if h <= hi + tol else "T1*") if c < lo - tol else "T2" if c <= hi + tol else "B"
        if kind:
            e = {"i": i, "type": kind, "side": "support" if side > 0 else "resistance"}
            if kind == "B":
                e["d"] = side
                ext = 0.0                                  # follow-through beyond, for information
                for j in range(i + 1, min(len(b), i + 1 + look)):
                    ext = max(ext, ((lo - b[j][3]) if side > 0 else (b[j][2] - hi)) / a)
                e["thru"] = round(ext, 2)
                e["ok"] = False
                pending_break = e
                fails += 1
            else:
                mfe, broke = 0.0, False
                wick = min(l, b[i - 1][3]) if kind == "T3" else l          # the setup candle(s) wick: its break ends the setup (1.10)
                wick = wick if side > 0 else (max(h, b[i - 1][2]) if kind == "T3" else h)
                for j in range(i + 1, min(len(b), i + 1 + look)):
                    mfe = max(mfe, ((b[j][2] - hi) if side > 0 else (lo - b[j][3])) / a)
                    if mfe >= react:
                        break                                              # completed
                    if (side > 0 and b[j][4] < wick) or (side < 0 and b[j][4] > wick):
                        broke = True                                       # setup break
                        break
                e["react"] = round(mfe, 2)
                e["ok"] = mfe >= react
                e["brokeAfter"] = broke
                if e["ok"]:
                    fails, last_ok = 0, i
                else:
                    fails += 1
            ev.append(e)
            if kind == "T3" and len(ev) >= 2 and ev[-2]["type"] == "false break":
                fails = max(0, fails - 1)                  # the false break doesn't count against it
            if fails >= P["maxFails"]:
                end, reason = i, f"exhausted: {fails} interactions in a row without a reaction of {react:g} ATR"
                break
        if i - last_ok > P["life"]:
            end, reason = i, f"expired: no reaction for {P['life']} candles"
            break
        if o["kind"] == "trend" and abs(c - (lo + hi) / 2) > P["far"] * a and i - (ev[-1]["i"] if ev else o["born"]) > P["life"] // 2:
            end, reason = i, f"diverged: price over {P['far']:g} ATR away for {P['life'] // 2} candles"
            break
    return ev, end, reason


def run(b, A, P, tool, i0, i1, seed=7):
    objs = [o for o in BUILD[tool](b, A, P) if o["born"] <= i1]
    rnd = random.Random(seed)
    out, twins = [], []
    for o in objs:
        ev, end, reason = life(o, b, A, P, len(b) - 1)
        if (end if end is not None else len(b) - 1) < i0:
            continue                                       # died before the window
        o.update(ev=ev, end=end, reason=reason)
        out.append(o)
        a = A[o["born"]] or 1e-9
        sh = rnd.choice([-1, 1]) * rnd.uniform(1, 3) * a
        tev, _, _ = life(o, b, A, P, len(b) - 1, shift=sh)
        twins.append(tev)
    return out, twins


def _rates(evs):
    rows = {}
    for e in evs:
        r = rows.setdefault(e["type"], {"n": 0, "ok": 0, "react": 0.0})
        r["n"] += 1
        r["ok"] += 1 if e.get("ok") else 0
        r["react"] += e.get("react", 0.0)
    return rows


def stats(objs, twins, i0, i1):
    """Respect rate by interaction type, the tool vs its random twins; lives and how they ended."""
    ev = [e for o in objs for e in o["ev"] if i0 <= e["i"] <= i1]
    tv = [e for t in twins for e in t if i0 <= e["i"] <= i1]
    mine, base = _rates(ev), _rates(tv)
    rows = []
    for k in ("T1", "T1*", "T2", "T3", "B", "false break"):
        m, r = mine.get(k), base.get(k)
        if not m and not r:
            continue
        rows.append({"type": k, "n": m["n"] if m else 0, "rate": round(m["ok"] / m["n"], 3) if m and k not in ("B", "false break") else None,
                     "react": round(m["react"] / m["n"], 2) if m and k not in ("B", "false break") else None,
                     "baseN": r["n"] if r else 0, "baseRate": round(r["ok"] / r["n"], 3) if r and k not in ("B", "false break") else None})
    holds = [e for e in ev if e["type"] not in ("B", "false break")]
    th = [e for e in tv if e["type"] not in ("B", "false break")]
    lives = sorted(((o["end"] if o["end"] is not None else i1) - o["born"]) for o in objs)
    ends = {}
    for o in objs:
        k = (o["reason"] or "alive").split(":")[0]
        ends[k] = ends.get(k, 0) + 1
    return {"objects": len(objs), "interactions": len(ev), "holds": len(holds),
            "respect": round(sum(1 for e in holds if e["ok"]) / len(holds), 3) if holds else None,
            "baseRespect": round(sum(1 for e in th if e["ok"]) / len(th), 3) if th else None, "baseHolds": len(th),
            "breaks": sum(1 for e in ev if e["type"] in ("B", "false break")), "byType": rows,
            "lifeMedian": lives[len(lives) // 2] if lives else None, "ends": ends}


# ---------------------------------------------------------------- API

def _mk(sub, pair, tool):
    return f"duomo/u/{sub}/lab/{pair}_{tool}"


def oid(o, b):
    return f"{o['kind']}:{o['tag']}:{b[o['born']][0]}:{round(o['p1'], 5)}"


def lab(sub, q):
    pair = str(q.get("pair") or "EURUSD").upper()
    tool = str(q.get("tool") or "swing")
    if tool not in TOOLS:
        raise BadRequest("Tool: " + ", ".join(TOOLS))
    if len(pair) != 6 or not pair.isalpha():
        raise BadRequest("Pair: e.g. EURUSD.")
    try:
        d0, d1 = date.fromisoformat(str(q.get("from"))), date.fromisoformat(str(q.get("to")))
    except ValueError:
        raise BadRequest("Dates: YYYY-MM-DD.")
    if d1 < d0 or (d1 - d0).days > 92:
        raise BadRequest("Pick at most 3 months.")
    P = clean(q)
    warm = d0 - timedelta(days=21)
    months = D._mlist(warm.isoformat(), (d1 + timedelta(days=5)).isoformat())
    if not D.update15(pair, months, lambda m: None, time.time() + 22):
        raise BadRequest("Still downloading the 15-minute candles: try again in a few seconds.")
    t0 = int(datetime(d0.year, d0.month, d0.day, tzinfo=timezone.utc).timestamp())
    t1 = int(datetime(d1.year, d1.month, d1.day, tzinfo=timezone.utc).timestamp()) + 86400
    tw = int(datetime(warm.year, warm.month, warm.day, tzinfo=timezone.utc).timestamp())
    b = [r for r in D.bars15(pair, months) if tw <= r[0] < t1 + 5 * 86400]
    ts = [r[0] for r in b]
    i0, i1 = bisect.bisect_left(ts, t0), bisect.bisect_left(ts, t1) - 1
    if i1 <= i0 or len(b) < 300:
        raise BadRequest(f"No {pair} 15-minute candles for those dates.")
    A = D.atr(b)
    objs, twins = run(b, A, P, tool, i0, i1)
    marks = store.get_json(_mk(sub, pair, tool)) or {}
    T = lambda i: b[min(i, len(b) - 1)][0]
    out = []
    for o in objs:
        k = oid(o, b)
        holds = [e for e in o["ev"] if e["type"] not in ("B", "false break")]
        out.append({"id": k, "kind": o["kind"], "tag": o["tag"], "why": o["why"], "born": T(o["born"]), "end": T(o["end"]) if o["end"] is not None else None,
                    "reason": o["reason"], "lo": o.get("lo"), "hi": o.get("hi"), "t1": T(o["i1"]), "p1": o["p1"],
                    "t2": T(o["i2"]) if o.get("i2") is not None else None, "p2": o.get("p2"),
                    "ev": [{"t": T(e["i"]), "type": e["type"], "side": e["side"], "ok": e.get("ok"), "react": e.get("react"), "thru": e.get("thru"),
                            "price": round(sum(band(o, e["i"])) / 2, 6)} for e in o["ev"]],
                    "respect": round(sum(1 for e in holds if e["ok"]) / len(holds), 2) if holds else None, "mark": marks.get(k)})
    out.sort(key=lambda x: x["born"])
    return {"pair": pair, "tool": tool, "toolName": TOOLS[tool], "from": d0.isoformat(), "to": d1.isoformat(), "P": P, "objects": out,
            "stats": stats(objs, twins, i0, i1), "tools": TOOLS, "defaults": DEFAULT,
            "marked": {v: sum(1 for m in marks.values() if m.get("v") == v) for v in ("ok", "wrong", "unsure")}}


def mark(sub, body):
    pair, tool, k = str(body.get("pair") or "").upper(), str(body.get("tool") or ""), str(body.get("id") or "")
    if tool not in TOOLS or not k or len(pair) != 6:
        raise BadRequest("pair, tool and id are required.")
    v = body.get("v")
    marks = store.get_json(_mk(sub, pair, tool)) or {}
    if v in (None, "", "clear"):
        marks.pop(k, None)
    elif v in ("ok", "wrong", "unsure"):
        marks[k] = {"v": v, "note": str(body.get("note") or "")[:500], "what": str(body.get("what") or "")[:40],
                    "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    else:
        raise BadRequest("v: ok, wrong, unsure or clear.")
    store.put_json(_mk(sub, pair, tool), marks)
    return {"mark": marks.get(k), "marked": {x: sum(1 for m in marks.values() if m.get("v") == x) for x in ("ok", "wrong", "unsure")}}
