"""Edge finder: search the downloaded unusual-options contracts for combinations of measures that were followed by a
result, honestly.

Rows: every contract of the screen since `from`, one side (calls or puts). Measures of each (known that day):
out of the money (%), distance in standard deviations (the stock's 20-day volatility x sqrt(trading days left)), days to
expiry, average fill, premium, contracts, volume / open interest, ask-side share, sweep share, multi-leg share, share
of the stock's options volume, other flagged contracts of the same stock that day, days to the next earnings, the
stock's return over the 5 and 20 sessions before (in the bet's direction), and SPY's 20-session return.
Outcomes: the stock's return minus SPY's 5 / 10 / 20 sessions after the day's close (sign flipped for puts), or the
option held to expiry (its payoff at expiry from the stock's close, per $1 paid at the average fill).

Search, on the train days only (the first `split` of the days): every measure cut in 5 bins (fifths, cut points from
the train rows), every range of 1-2 bins at the low end, the high end or the middle, alone or as a pair with another
measure. Each rule's result is the average outcome; its t-stat counts each stock-day once (contracts of the same stock
on the same day move together). Kept: rules with >= minN stock-days; the best by train t.
Then the honest checks:
  - the same rules on the test days (never used to choose);
  - the same search on outcomes shuffled between stock-days, `shuffles` times: the best t found there is what chance
    alone produces with this many rules — a rule is interesting only well above it, and only if the test agrees."""
import math
import random
import time
from datetime import date, timedelta

import store
from util import BadRequest, iso, now_ny

DEFAULT = {"side": "call", "outcome": "x10", "from": "2024-01-01", "split": 0.6, "minN": 150, "shuffles": 3, "cap": 20.0}
FEATS = [("otm", "Out of the money"), ("dist", "Std devs to the strike"), ("dte", "Days to expiry"), ("px", "Average fill ($)"),
         ("prem", "Premium ($)"), ("vol", "Contracts"), ("volOi", "Volume ÷ open interest"), ("ask", "Ask-side share"),
         ("sweep", "Sweep share"), ("multi", "Multi-leg share"), ("share", "Share of the stock's options volume"),
         ("same", "Other flagged contracts, same stock & day"), ("erDays", "Days to the next earnings"),
         ("r5", "Stock, 5 sessions before (bet direction)"), ("r20", "Stock, 20 sessions before (bet direction)"),
         ("mkt", "SPY, 20 sessions before")]
OUTS = {"x5": "Stock − SPY, 5 sessions", "x10": "Stock − SPY, 10 sessions", "x20": "Stock − SPY, 20 sessions", "opt": "Option held to expiry (per $1)"}
RANGES = [("bottom fifth", (0, 0)), ("bottom two fifths", (0, 1)), ("middle", (1, 3)), ("top two fifths", (3, 4)), ("top fifth", (4, 4))]


def clean(cfg):
    c = {**DEFAULT, **{k: v for k, v in (cfg or {}).items() if k in DEFAULT}}
    for k, lo, hi in (("split", 0.3, 0.9), ("minN", 30, 100000), ("shuffles", 0, 10), ("cap", 1, 1000)):
        try:
            c[k] = max(lo, min(hi, float(c[k])))
        except (TypeError, ValueError):
            c[k] = DEFAULT[k]
    c["minN"], c["shuffles"] = int(c["minN"]), int(c["shuffles"])
    c["side"] = "put" if c["side"] == "put" else "call"
    c["outcome"] = c["outcome"] if c["outcome"] in OUTS else "x10"
    f = str(c["from"])[:10]
    c["from"] = f if len(f) == 10 else DEFAULT["from"]
    return c


def _ret(cl, ks, pos, d, n):
    i = pos.get(d)
    if i is None or i + n >= len(ks):
        return None
    return cl[ks[i + n]] / cl[ks[i]] - 1


def rows_for(c, px):
    """Every contract of the side with its measures and outcomes: [(stockday, {feat: value}, outcome)]."""
    import uoa
    ix = uoa._ix()
    days = [d for d in sorted(ix["days"]) if d >= c["from"]]
    sg = 1 if c["side"] == "call" else -1
    spy = px.get("SPY") or {}
    sk = sorted(spy)
    sp = {d: i for i, d in enumerate(sk)}
    idx = {}
    for s, cl in px.items():
        ks = sorted(cl)
        idx[s] = (ks, {d: i for i, d in enumerate(ks)})
    sdc = {}

    def sd20(s, d):
        if (s, d) not in sdc:
            cl = px.get(s) or {}
            ks, pos = idx.get(s, ([], {}))
            i = pos.get(d)
            v = None
            if i is not None and i >= 21:
                r = [math.log(cl[ks[j]] / cl[ks[j - 1]]) for j in range(i - 19, i + 1) if cl[ks[j - 1]] > 0 and cl[ks[j]] > 0]
                m = sum(r) / len(r)
                v = math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1)) if len(r) > 2 else None
            sdc[(s, d)] = v
        return sdc[(s, d)]
    out = []
    for d in days:
        raw = [dict(zip(uoa.FIELDS, r)) for r in store.get_json(f"uoa/d/{d}") or []]
        raw = [x for x in raw if x["type"] == c["side"] and x["S"] and x["K"] and x["exp"] and x["vol"]]
        count = {}
        for x in raw:
            count[x["sym"]] = count.get(x["sym"], 0) + 1
        mkt = _ret(spy, sk, sp, sk[sp[d] - 20], 20) if d in sp and sp[d] >= 20 else None
        for x in raw:
            cl = px.get(x["sym"]) or {}
            ks, pos = idx.get(x["sym"], ([], {}))
            if d not in pos:
                continue
            i = pos[d]
            otm = sg * (x["K"] / x["S"] - 1)
            td = max(1, sum(1 for e in sk[sp[d] + 1:sp[d] + 60] if e <= x["exp"])) if d in sp else None
            sd = sd20(x["sym"], d)
            px_ = x["prem"] / (x["vol"] * 100)
            er = (date.fromisoformat(x["er"]) - date.fromisoformat(d)).days if x["er"] else 400
            f = {"otm": otm, "dist": otm / (sd * math.sqrt(td)) if sd and td else None, "dte": (date.fromisoformat(x["exp"]) - date.fromisoformat(d)).days,
                 "px": px_, "prem": x["prem"], "vol": x["vol"], "volOi": x["vol"] / x["oi"] if x["oi"] else 999.0, "ask": x["ask"] / x["vol"],
                 "sweep": x["sweep"] / x["vol"], "multi": (x["multi"] + x["smulti"]) / x["vol"], "share": x["vol"] / x["tvol"] if x["tvol"] else None,
                 "same": count[x["sym"]] - 1, "erDays": er if er >= 0 else 400,
                 "r5": sg * (cl[d] / cl[ks[i - 5]] - 1) if i >= 5 else None, "r20": sg * (cl[d] / cl[ks[i - 20]] - 1) if i >= 20 else None, "mkt": mkt}
            if c["outcome"] == "opt":
                ends = [e for e in ks[i + 1:i + 80] if e <= x["exp"]]
                if not ends or x["exp"] > ks[-1]:
                    continue
                Sx = cl[ends[-1]]
                pay = max(0.0, Sx - x["K"]) if c["side"] == "call" else max(0.0, x["K"] - Sx)
                y = pay / px_ - 1 if px_ > 0 else None
            else:
                n = int(c["outcome"][1:])
                r, m = _ret(cl, ks, pos, d, n), _ret(spy, sk, sp, d, n)
                y = sg * (r - m) if r is not None and m is not None else None
            if y is None:
                continue
            out.append((f"{x['sym']}|{d}", d, f, y))
    return out, days


def _bins(train, feats):
    cuts = {}
    for k, _ in feats:
        v = sorted(f[k] for _, _, f, _ in train if f.get(k) is not None)
        cuts[k] = [v[int(len(v) * q)] for q in (0.2, 0.4, 0.6, 0.8)] if len(v) >= 50 else None
    return cuts


def _bin(v, cut):
    if v is None or cut is None:
        return None
    b = 0
    while b < 4 and v > cut[b]:
        b += 1
    return b


def _agg(rows):
    """Per stock-day average outcome (one vote each), then mean, t, win."""
    by = {}
    for sd, y in rows:
        a = by.setdefault(sd, [0.0, 0])
        a[0] += y
        a[1] += 1
    v = [a[0] / a[1] for a in by.values()]
    n = len(v)
    if n < 2:
        return {"n": n, "contracts": len(rows)}
    m = sum(v) / n
    s = math.sqrt(sum((x - m) ** 2 for x in v) / (n - 1))
    return {"n": n, "contracts": len(rows), "avg": round(m, 5), "t": round(m / (s / math.sqrt(n)), 2) if s else None,
            "win": round(sum(1 for x in v if x > 0) / n, 3), "med": round(sorted(v)[n // 2], 5)}


def search(rows, B, c, keep=40):
    """Singles and pairs of bin ranges -> the best rules by t (>= minN stock-days), the t of beating the average
    contract of the same rows (outcomes minus their mean), not of being positive."""
    ys0 = [min(y, c["cap"]) for _, _, _, y in rows]
    mu = sum(ys0) / len(ys0) if ys0 else 0
    ys = [(sd, y - mu) for (sd, _, _, _), y in zip(rows, ys0)]
    feats = [k for k, _ in FEATS if B[0].get(k) is not None]
    masks = {}
    for k in feats:
        for lab, (lo, hi) in RANGES:
            masks[(k, lab)] = [i for i, (_, _, f, _) in enumerate(rows) if B[1][i].get(k) is not None and lo <= B[1][i][k] <= hi]
    sets = {key: set(v) for key, v in masks.items()}
    res = []

    def score(idx, rule):
        sds = {ys[i][0] for i in idx}
        if len(sds) < c["minN"]:
            return
        a = _agg([ys[i] for i in idx])
        if a.get("t") is not None:
            res.append((a["t"], rule, a))
    keys = list(masks)
    for key in keys:
        score(masks[key], [key])
    for i, k1 in enumerate(keys):
        s1 = sets[k1]
        if len(s1) < c["minN"]:
            continue
        for k2 in keys[i + 1:]:
            if k2[0] == k1[0]:
                continue
            both = s1 & sets[k2]
            if len(both) >= c["minN"]:
                score(both, [k1, k2])
    res.sort(key=lambda r: -r[0])
    return res[:keep], len(res)


def run_job(sub, prog, deadline):
    import uoa
    key = f"uoa/mine/run/{sub}"
    st = store.get_json(key) or {}
    c = clean(st.get("cfg"))
    ix = uoa._ix()
    if not ix["days"]:
        raise BadRequest("No unusual options data yet: download it first.")
    days = sorted(ix["days"])
    syms = set()
    for d in days:
        if d >= c["from"]:
            syms |= {r[0] for r in store.get_json(f"uoa/d/{d}") or [] if r[1] == c["side"]}
    px = uoa._prices(sub, sorted(syms), days[-1], prog, deadline)
    if px is None:
        return False
    prog("Edge finder: measures and outcomes…")
    rows, days = rows_for(c, px)
    if len(rows) < c["minN"] * 4:
        raise BadRequest(f"Only {len(rows)} contracts with an outcome: download more days or lower the minimum.")
    split = sorted({r[1] for r in rows})[int(len({r[1] for r in rows}) * c["split"])]
    train = [r for r in rows if r[1] < split]
    test = [r for r in rows if r[1] >= split]
    cuts = _bins(train, FEATS)
    tb = [{k: _bin(f.get(k), cuts[k]) for k, _ in FEATS} for _, _, f, _ in train]
    sb = [{k: _bin(f.get(k), cuts[k]) for k, _ in FEATS} for _, _, f, _ in test]
    prog(f"Edge finder: searching {len(train):,} train contracts…")
    best, tried = search(train, (cuts, tb), c)
    # test the same rules on the test days
    out = []
    mu_te = sum(min(r[3], c["cap"]) for r in test) / len(test) if test else 0
    for t, rule, a in best:
        hit = lambda b: all(b.get(k) is not None and RANGES_D[lab][0] <= b[k] <= RANGES_D[lab][1] for k, lab in rule)
        itr = [i for i in range(len(train)) if hit(tb[i])]
        ite = [i for i in range(len(test)) if hit(sb[i])]
        out.append({"rule": [[k, lab] for k, lab in rule], "tVsAll": t,
                    "train": _agg([(train[i][0], min(train[i][3], c["cap"])) for i in itr]),
                    "test": _agg([(test[i][0], min(test[i][3], c["cap"])) for i in ite]),
                    "testVsAll": _agg([(test[i][0], min(test[i][3], c["cap"]) - mu_te) for i in ite]).get("t")})
    # chance: the same search on outcomes shuffled between stock-days
    chance = []
    rnd = random.Random(7)
    sds = sorted({r[0] for r in train})
    for k in range(c["shuffles"]):
        if time.time() > deadline:
            break
        prog(f"Edge finder: chance check {k + 1} / {c['shuffles']}…")
        perm = sds[:]
        rnd.shuffle(perm)
        mp = dict(zip(sds, perm))
        avg = {}
        for sd, _, _, y in train:
            a = avg.setdefault(sd, [0.0, 0])
            a[0] += y
            a[1] += 1
        sh = [(sd, d, f, avg[mp[sd]][0] / avg[mp[sd]][1]) for sd, d, f, _ in train]
        b2, _ = search(sh, (cuts, tb), c, keep=1)
        chance.append(b2[0][0] if b2 else None)
    base = {"train": _agg([(r[0], min(r[3], c["cap"])) for r in train]), "test": _agg([(r[0], min(r[3], c["cap"])) for r in test])}
    res = {"cfg": c, "at": iso(now_ny()), "split": split, "from": rows[0][1] if rows else None, "to": rows[-1][1] if rows else None,
           "contracts": len(rows), "trainN": len(train), "testN": len(test), "rulesTried": tried, "base": base, "rules": out,
           "chance": chance, "cuts": {k: cuts[k] for k, _ in FEATS}, "labels": dict(FEATS), "outLabel": OUTS[c["outcome"]]}
    store.put_json(f"uoa/mine/res/{sub}", res)
    store.put_json(key, {"cfg": c})
    return True


RANGES_D = dict(RANGES)


def view(sub):
    import jobs
    st = store.get_json(f"uoa/mine/run/{sub}") or {}
    j = jobs.status(sub, "uoamine")
    if j.get("status") == "running" and j.get("at", "") < iso(now_ny() - timedelta(minutes=20)):
        j["stale"] = True
    return {"cfg": clean(st.get("cfg")), "res": store.get_json(f"uoa/mine/res/{sub}"), "job": j}


def start(sub, cfg):
    import jobs
    store.put_json(f"uoa/mine/run/{sub}", {"cfg": clean(cfg)})
    return jobs.start(sub, "uoamine", "uoamine", {})
