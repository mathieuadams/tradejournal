"""Gap & run: which earnings gap a lot (up or down), and how far the move runs after the day-0 open — to grade the trade.

Every release of the earnings study (10 years), from its daily path after day 0 (the backtest's price files):
  - the gap's size against the stock's own past: gapX = |gap| ÷ the median |gap| of its previous releases (4 to 8 of
    them). A big gap: gapX >= BIG (1.5). Classes: big up, big down, small;
  - the run, in the gap's direction, from the day-0 OPEN (the entry after the IV crush), NET OF THE BENCHMARK (SPY /
    QQQ over the same span, from its own day-0 open): run0 = open -> close of day 0, end5 / end20 = the close 5 / 20
    sessions after day 0; raw5 / raw20 the same without the benchmark; mfe0 / mfe5 / mfe20 = the best price reached
    (stock alone: what a target would see), mae5 / mae20 = the worst against the gap (what a stop would see).
  - t values are counted per DATE, not per release: releases on the same day move together (the market), so each
    day's average is one observation. Market signals (the benchmark's moves, volatility, regime) are shown but never
    picked for the grade: they time the market, not the stock.

Three tables:
  1. Before the release (what's known the evening before): each signal split in thirds -> the share of big up gaps, big
     down gaps and the average |gap| per third. Only signals known before the release (no surprise, guidance, call).
  2. After the open, up gaps and down gaps separately: each signal (now including the surprise, guidance, call tone,
     the gap itself and gapX) in thirds -> the average run (day 0, 5 and 20 sessions), High − Low with its t, and the
     same on the first and second half of the period (by date): a sign that holds in both is more than luck.
  3. The grade: per side, the SIGS strongest signals of table 2 that hold in both halves, picked and cut (thirds) on the
     FIRST half only; each release scores +1 per signal in its favorable third, −1 in its unfavorable one. A = score >= 2,
     B = 1, C = 0, D < 0. The second half (test) shows whether the grades hold out of sample."""
import math
import time

import space
import store
from util import BadRequest, iso, now_ny

BIG = 1.5
MIN_PRIOR = 4
SIGS = 4
AFTER = {"epsSurprise", "revSurprise", "revYoY", "revAccel", "revQoQ", "epsYoY", "epsAccel", "accruals", "cashConv",
         "txTone", "txToneQA", "txToneChg", "txUncert", "txGuide", "bbYieldNow", "bbQNow"}
OUTCOMES = {"gap", "r1", "r1ab", "z1", "r5", "r5ab", "r20", "r20ab", "r40", "r1b", "r20b", "r40b", "postScore", "oosO2c", "vol0"}
RUNS = ["run0", "mfe0", "end5", "mfe5", "mae5", "end20", "mfe20", "mae20", "raw5", "raw20"]
MARKET = {"spy21", "spy63", "spyVs200", "spyVol20", "regime"}


def _key(sub):
    return f"{space.pre(sub)}/gaprun"


def _job():
    return "gaprun" if space.get() == "spy" else f"gaprun-{space.get()}"


def outcome(P, off, gap):
    """The run in the gap's direction from the day-0 open (fractions), net of the benchmark where it says so; None
    without the day-0 bars or the benchmark's day-0 open."""
    import backtest as B
    W, M = B.W, B.MISSING
    if P[off + 1] == M or P[off + 5] == M or not gap:
        return None
    s = 1 if gap > 0 else -1
    o = 1 + P[off + 1] / 1e4
    bo = 1 + P[off + 5] / 1e4                         # the benchmark's day-0 open, vs its day-0 close
    bench = lambda j: (1.0 if j == 0 else 1 + P[off + j * W + 5] / 1e4) / bo - 1
    fav = lambda j: ((1 + P[off + j * W + 2] / 1e4) / o - 1) if s > 0 else (1 - (1 + P[off + j * W + 3] / 1e4) / o)
    adv = lambda j: (1 - (1 + P[off + j * W + 3] / 1e4) / o) if s > 0 else ((1 + P[off + j * W + 2] / 1e4) / o - 1)
    raw = lambda j: s * ((1 + P[off + j * W + 4] / 1e4) / o - 1)
    net = lambda j: s * ((1 + P[off + j * W + 4] / 1e4) / o - 1 - bench(j))
    out = {"run0": net(0), "mfe0": fav(0)}
    best, worst = out["mfe0"], adv(0)
    for j in range(1, 21):
        if P[off + j * W + 4] == M:
            break
        best, worst = max(best, fav(j)), max(worst, adv(j))
        ok = P[off + j * W + 5] != M
        if j == 5:
            out.update(end5=net(5) if ok else None, raw5=raw(5), mfe5=best, mae5=worst)
        if j == 20:
            out.update(end20=net(20) if ok else None, raw20=raw(20), mfe20=best, mae20=worst)
    if "mae5" not in out:
        out["mae5"] = worst
    return out


def label(rows, paths):
    """The rows that have a gap, a path and enough previous releases: [(row, {gapX, cls, side, run…})]."""
    import backtest as B
    idx, P = paths
    by = {}
    for r in rows:
        if r.get("day0") and isinstance(r.get("gap"), (int, float)):
            by.setdefault(r["sym"], []).append(r)
    out = []
    for sym, rs in by.items():
        rs.sort(key=lambda r: r["day0"])
        for i, r in enumerate(rs):
            prev = sorted(abs(p["gap"]) for p in rs[max(0, i - 8):i])
            if len(prev) < MIN_PRIOR or not prev[len(prev) // 2]:
                continue
            off = idx.get(B.path_key(r))
            o = outcome(P, off, r["gap"]) if off is not None else None
            if not o:
                continue
            gx = abs(r["gap"]) / prev[len(prev) // 2]
            o["gapX"] = gx
            o["side"] = "up" if r["gap"] > 0 else "down"
            o["cls"] = ("bigUp" if r["gap"] > 0 else "bigDn") if gx >= BIG else "small"
            out.append((r, o))
    out.sort(key=lambda x: x[0]["day0"])
    return out


def _mean(a):
    return sum(a) / len(a) if a else None


def _t(a, b):
    if len(a) < 10 or len(b) < 10:
        return None
    ma, mb = _mean(a), _mean(b)
    va = sum((x - ma) ** 2 for x in a) / (len(a) - 1)
    vb = sum((x - mb) ** 2 for x in b) / (len(b) - 1)
    se = math.sqrt(va / len(a) + vb / len(b))
    return round((mb - ma) / se, 2) if se else None


def _t_days(lo, hi, on):
    """t of high − low, each date's average as one observation. lo / hi: [(row, outcome)]."""
    def days(part):
        by = {}
        for r, o in part:
            if o.get(on) is not None:
                by.setdefault(r["day0"], []).append(o[on])
        return [sum(v) / len(v) for v in by.values()]
    return _t(days(lo), days(hi))


def _val(r, o, k):
    v = o.get(k) if k in ("gapX",) else (abs(r["gap"]) if k == "absGap" else r.get(k))
    return v if isinstance(v, (int, float)) and v == v and not isinstance(v, bool) else None


def _thirds(pairs):
    """pairs: [(value, item)] -> (cut1, cut2, [low, mid, high] items)."""
    pairs = sorted(pairs, key=lambda p: p[0])
    n = len(pairs)
    a, b = n // 3, 2 * n // 3
    return pairs[a][0], pairs[b][0], [[x for _, x in pairs[:a]], [x for _, x in pairs[a:b]], [x for _, x in pairs[b:]]]


def signals(rows):
    import fundamentals as F
    ks = [(k, l) for k, l in F.NUM_SIGNALS if k not in OUTCOMES]
    ks += [("x:" + k, k) for k in sorted({k for r in rows for k, v in (r.get("x") or {}).items() if isinstance(v, (int, float))})]
    return ks


def _get(r, o, k):
    if k.startswith("x:"):
        v = (r.get("x") or {}).get(k[2:])
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) and v == v else None
    return _val(r, o, k)


def before_table(lab, sigs, mid):
    """Table 1: per pre-release signal, by thirds: share of big up / big down gaps, average |gap|."""
    out = []
    base_up = _mean([1.0 if o["cls"] == "bigUp" else 0.0 for _, o in lab])
    base_dn = _mean([1.0 if o["cls"] == "bigDn" else 0.0 for _, o in lab])
    for k, l in sigs:
        if k in AFTER:
            continue
        pr = [(_get(r, o, k), (r, o)) for r, o in lab if _get(r, o, k) is not None]
        if len(pr) < 150:
            continue
        c1, c2, th = _thirds(pr)
        row = {"key": k, "label": l, "n": len(pr), "cuts": [c1, c2], "th": []}
        for part in th:
            row["th"].append({"n": len(part), "up": _mean([1.0 if o["cls"] == "bigUp" else 0.0 for _, o in part]),
                              "dn": _mean([1.0 if o["cls"] == "bigDn" else 0.0 for _, o in part]),
                              "size": _mean([abs(r["gap"]) for r, _ in part]), "gx": _mean([o["gapX"] for _, o in part])})
        # halves: does the high third's big-gap rate (up + down) beat the low third's in both?
        hv = []
        for half in (True, False):
            pp = [(v, (r, o)) for v, (r, o) in pr if (r["day0"] < mid) == half]
            if len(pp) < 90:
                hv.append(None)
                continue
            _, _, t3 = _thirds(pp)
            big = lambda part: _mean([1.0 if o["cls"] != "small" else 0.0 for _, o in part])
            hv.append(big(t3[2]) - big(t3[0]))
        lo, hi = row["th"][0], row["th"][2]
        row["bigSpread"] = (hi["up"] + hi["dn"]) - (lo["up"] + lo["dn"])
        row["upSpread"], row["dnSpread"] = hi["up"] - lo["up"], hi["dn"] - lo["dn"]
        row["h1"], row["h2"] = hv
        row["ok"] = hv[0] is not None and hv[1] is not None and (hv[0] > 0) == (hv[1] > 0) and (hv[0] > 0) == (row["bigSpread"] > 0)
        row["market"] = k in MARKET
        out.append(row)
    out.sort(key=lambda r: (not r["ok"], -abs(r["bigSpread"])))
    return {"baseUp": base_up, "baseDn": base_dn, "rows": out}


def run_table(lab, sigs, mid, side, on="end5"):
    """Table 2: for one side, per signal (all of them + the gap), by thirds: the average runs; High − Low of `on` with t."""
    xs = [(r, o) for r, o in lab if o["side"] == side]
    out = []
    for k, l in sigs + [("absGap", "Gap size |gap|"), ("gapX", "Gap vs the stock's usual gap (×)")]:
        pr = [(_get(r, o, k), (r, o)) for r, o in xs if _get(r, o, k) is not None and o.get(on) is not None]
        if len(pr) < 120:
            continue
        c1, c2, th = _thirds(pr)
        row = {"key": k, "label": l, "n": len(pr), "cuts": [c1, c2], "th": []}
        for part in th:
            row["th"].append({"n": len(part), **{m: _mean([o[m] for _, o in part if o.get(m) is not None]) for m in RUNS},
                              "pos": _mean([1.0 if o[on] > 0 else 0.0 for _, o in part])})
        row["spread"] = row["th"][2][on] - row["th"][0][on]
        row["t"] = _t_days(th[0], th[2], on)
        row["market"] = k in MARKET
        hv = []
        for half in (True, False):
            pp = [(v, (r, o)) for v, (r, o) in pr if (r["day0"] < mid) == half]
            if len(pp) < 60:
                hv.append(None)
                continue
            _, _, t3 = _thirds(pp)
            hv.append(_mean([o[on] for _, o in t3[2]]) - _mean([o[on] for _, o in t3[0]]))
        row["h1"], row["h2"] = hv
        row["ok"] = None not in hv and (hv[0] > 0) == (hv[1] > 0) == (row["spread"] > 0)
        out.append(row)
    out.sort(key=lambda r: (not r["ok"], -abs(r["t"] or 0)))
    return out


def grade(lab, sigs, mid, side, on="end5"):
    """Table 3: the grade, picked and cut on the first half (train) only, shown on both halves."""
    train = [(r, o) for r, o in lab if r["day0"] < mid]
    tbl = run_table(train, sigs, "9999", side, on)            # train only: halves not used here
    pick = []
    for row in sorted((x for x in tbl if x["t"] is not None and abs(x["t"]) >= 2 and not x["market"]), key=lambda x: -abs(x["t"])):
        if len(pick) >= SIGS:
            break
        pick.append({"key": row["key"], "label": row["label"], "cuts": row["cuts"], "dir": 1 if row["spread"] > 0 else -1, "t": row["t"]})
    if not pick:
        return {"pick": [], "grades": None}

    def score(r, o):
        s = 0
        for p in pick:
            v = _get(r, o, p["key"])
            if v is None:
                continue
            if v >= p["cuts"][1]:
                s += p["dir"]
            elif v < p["cuts"][0]:
                s -= p["dir"]
        return s
    g = lambda s: "A" if s >= 2 else "B" if s == 1 else "C" if s == 0 else "D"
    res = {}
    for name, part in (("train", train), ("test", [(r, o) for r, o in lab if r["day0"] >= mid])):
        xs = [(g(score(r, o)), o) for r, o in part if o["side"] == side]
        res[name] = {G: {"n": len(v), **{m: _mean([o[m] for o in v if o.get(m) is not None]) for m in RUNS},
                         "pos": _mean([1.0 if (o.get(on) or 0) > 0 else 0.0 for o in v if o.get(on) is not None])}
                     for G in "ABCD" for v in [[o for gg, o in xs if gg == G]]}
    return {"pick": pick, "grades": res, "scoreOf": score}


def classes(lab):
    out = {}
    for c in ("bigUp", "small", "bigDn"):
        v = [o for _, o in lab if o["cls"] == c]
        out[c] = {"n": len(v), **{m: _mean([o[m] for o in v if o.get(m) is not None]) for m in RUNS},
                  "cont5": _mean([1.0 if o["end5"] > 0 else 0.0 for o in v if o.get("end5") is not None]),
                  "cont20": _mean([1.0 if o["end20"] > 0 else 0.0 for o in v if o.get("end20") is not None])}
    return out


def _r(x):
    if isinstance(x, float):
        return round(x, 5)
    if isinstance(x, dict):
        return {k: _r(v) for k, v in x.items() if not callable(v)}
    if isinstance(x, list):
        return [_r(v) for v in x]
    return x


def run_job(sub, prog, deadline, on="end5"):
    import backtest as B
    rows = B.prepare(sub, prog, paths=True)
    paths = B.load_paths(sub)
    if not paths:
        raise BadRequest("No daily paths: run the event study first.")
    prog("Gap & run: the runs after the open…")
    lab = label(rows, paths)
    if len(lab) < 300:
        raise BadRequest(f"Only {len(lab)} releases with a path and {MIN_PRIOR} previous releases: not enough.")
    mid = lab[len(lab) // 2][0]["day0"]
    sigs = signals(rows)
    prog("Gap & run: before the release…")
    before = before_table(lab, sigs, mid)
    prog("Gap & run: after the open, up gaps…")
    up = run_table(lab, sigs, mid, "up", on)
    prog("Gap & run: after the open, down gaps…")
    dn = run_table(lab, sigs, mid, "down", on)
    gu, gd = grade(lab, sigs, mid, "up", on), grade(lab, sigs, mid, "down", on)
    rel = []
    for r, o in lab:
        gr = gu if o["side"] == "up" else gd
        s = gr["scoreOf"](r, o) if gr.get("scoreOf") else None
        rel.append([r["sym"], r["day0"], r.get("timing"), r["gap"], o["gapX"], o["cls"], s] + [o.get(m) for m in RUNS])
    res = {"at": iso(now_ny()), "on": on, "net": True, "big": BIG, "n": len(lab), "mid": mid, "first": lab[0][0]["day0"], "last": lab[-1][0]["day0"],
           "classes": classes(lab), "before": before, "up": up[:40], "down": dn[:40],
           "gradeUp": {k: v for k, v in gu.items() if k != "scoreOf"}, "gradeDown": {k: v for k, v in gd.items() if k != "scoreOf"}}
    store.put_json(_key(sub), _r(res))
    picks = store.get_json(_key(sub) + "_picks") or {}           # the grade of each horizon ranked on, for the live list
    picks[on] = _r({"at": res["at"], "up": res["gradeUp"], "down": res["gradeDown"]})
    store.put_json(_key(sub) + "_picks", picks)
    relj = {"cols": ["sym", "day0", "timing", "gap", "gapX", "class", "score"] + RUNS, "rows": _r(rel), "at": res["at"], "on": on}
    store.put_json(_key(sub) + "_rel", relj)
    store.put_json(_key(sub) + "_rel_" + on, relj)              # per horizon ranked on: the recent check uses its grades
    return True


HORIZONS = {"run0": "open → close", "end5": "5 sessions", "end20": "20 sessions", "mfe5": "best, 5 sessions", "mfe20": "best, 20 sessions"}


def score_of(pick, row):
    """(score, [[label, +1 / −1 / 0, value]]): +dir per signal in its good third, −dir in its bad third (train cuts)."""
    s, why = 0, []
    for p in pick:
        v = _get(row, row, p["key"]) if p["key"] != "gapX" else row.get("gapX")
        if v is None:
            why.append([p["label"], None, None])
            continue
        d = p["dir"] if v >= p["cuts"][1] else -p["dir"] if v < p["cuts"][0] else 0
        s += d
        why.append([p["label"], d, v])
    return s, why


def apply(sub, rows, study_rows=None):
    """Today's releases (after the open: the gap is known): the grade of each horizon the Gap & run study was ranked on,
    with what that grade did in the test half (out of sample). Adds row["gr"] = {horizon: {...}} and row["grBest"]."""
    picks = store.get_json(_key(sub) + "_picks") or {}
    if not picks:
        return rows
    prev = {}
    for r in study_rows or (store.get_json(f"{space.pre(sub)}/study_rows") or {}).get("rows") or []:
        if r.get("day0") and isinstance(r.get("gap"), (int, float)):
            prev.setdefault(r["sym"], []).append((r["day0"], abs(r["gap"])))
    for r in rows:
        g = r.get("gap")
        if not isinstance(g, (int, float)) or not g:
            continue
        past = sorted(x for x in prev.get(r["sym"], []) if x[0] < (r.get("day0") or "9999"))[-8:]
        med = sorted(v for _, v in past)[len(past) // 2] if len(past) >= MIN_PRIOR else None
        if med:
            r["gapX"] = abs(g) / med
            r["gapClass"] = ("bigUp" if g > 0 else "bigDn") if r["gapX"] >= BIG else "small"
        side = "up" if g > 0 else "down"
        out = {}
        for on, pk in picks.items():
            gd = pk.get(side) or {}
            if not gd.get("pick"):
                continue
            sc, why = score_of(gd["pick"], {**r, "gapX": r.get("gapX"), "absGap": abs(g)})
            G = "A" if sc >= 2 else "B" if sc == 1 else "C" if sc == 0 else "D"
            te = ((gd.get("grades") or {}).get("test") or {}).get(G) or {}
            out[on] = {"grade": G, "score": sc, "why": why, "test": {k: te.get(k) for k in ("n", "run0", "end5", "end20", "mfe5", "mae5", "mfe20", "mae20", "pos")},
                       "label": HORIZONS.get(on, on)}
        if out:
            r["gr"] = out
            r["grSide"] = "long" if side == "up" else "short"
            r["grBest"] = min(v["grade"] for v in out.values())
    return rows


def recent(sub, on="end20", grades="ABC", months=3, side="both"):
    """How the chosen grades (of the run ranked on `on`) did over the last `months` months: every release graded with
    the picks of that run (cut on the train half: the recent months are out of sample), the runs net of the benchmark.
    {"from", "to", "on", "all": stats, "bySide", "byGrade", "byMonth", "trades"}."""
    from datetime import date, timedelta
    rel = store.get_json(_key(sub) + "_rel_" + on) or (lambda x: x if x and x.get("on") == on else None)(store.get_json(_key(sub) + "_rel"))
    if not rel or not rel.get("rows"):
        raise BadRequest(f"Run Gap & run ranked on {HORIZONS.get(on, on)} first.")
    cols = rel["cols"]
    ix = {c: i for i, c in enumerate(cols)}
    last = max(r[ix["day0"]] for r in rel["rows"])
    frm = (date.fromisoformat(last) - timedelta(days=int(round(months * 30.44)))).isoformat()
    G = lambda sc: None if sc is None else "A" if sc >= 2 else "B" if sc == 1 else "C" if sc == 0 else "D"
    want = set(grades.upper())
    trades = []
    for r in rel["rows"]:
        if r[ix["day0"]] <= frm:
            continue
        g = G(r[ix["score"]])
        sd = "long" if r[ix["gap"]] > 0 else "short"
        if g not in want or (side != "both" and sd != side):
            continue
        trades.append({"sym": r[ix["sym"]], "day0": r[ix["day0"]], "timing": r[ix["timing"]], "side": sd, "grade": g, "gap": r[ix["gap"]],
                       "gapX": r[ix["gapX"]], "class": r[ix["class"]], **{m: r[ix[m]] for m in RUNS if m in ix}})
    trades.sort(key=lambda t: t["day0"], reverse=True)

    def st(ts):
        o = {"n": len(ts)}
        for m in RUNS:
            v = [t[m] for t in ts if t.get(m) is not None]
            o[m] = sum(v) / len(v) if v else None
            if m in ("run0", "end5", "end20"):
                o[m + "N"] = len(v)
                o[m + "Pos"] = sum(1 for x in v if x > 0) / len(v) if v else None
                o[m + "Sum"] = sum(v) if v else None
        return o
    by_month = {}
    for t in trades:
        by_month.setdefault(t["day0"][:7], []).append(t)
    return _r({"on": on, "label": HORIZONS.get(on, on), "grades": "".join(sorted(want)), "months": months, "side": side, "from": frm, "to": last,
               "at": rel.get("at"), "all": st(trades), "bySide": {k: st([t for t in trades if t["side"] == k]) for k in ("long", "short")},
               "byGrade": {g: st([t for t in trades if t["grade"] == g]) for g in sorted(want)},
               "byMonth": [{"month": k, **st(v)} for k, v in sorted(by_month.items(), reverse=True)], "trades": trades[:500]})


def view(sub, rel=False):
    import jobs
    if rel:
        return store.get_json(_key(sub) + "_rel") or {"cols": [], "rows": []}
    return {"res": store.get_json(_key(sub)), "job": jobs.status(sub, _job())}


def start(sub, on="end5"):
    import jobs
    on = on if on in ("run0", "end5", "end20", "mfe5", "mfe20") else "end5"
    return jobs.start(sub, _job(), "gaprun", {"on": on})
