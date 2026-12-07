"""Swing -> Gotobi (USDJPY Tokyo fix): the gotobi-lab study (Ito & Yamada 2017) run in the journal, plus the ramp into the fix.

Rule: on gotobi days (the 5th, 10th, 15th, 20th, 25th, 30th and the last day of February; on a weekend or a Japanese holiday
the business day before) sell USDJPY at the open of the `entry` UTC minute (00:55 = 09:55 Tokyo, the fix), stop `stop` pips
above (checked on the ask = bid high + spread), buy back at the open of the `exit` minute (01:30 = 10:30 Tokyo).
Costs: the median spread at the exit minute (Dukascopy ASK candles, every 10th day) + `slip` pips; the money part takes
another `commission` pips. Controls: the same trade on every other business day, the calendar shifted by +-1/2 days,
`randoms` random calendars of the same size.
The ramp: from each `ramp` start (UTC; after the entry time = the evening before) to the fix: the move on gotobi vs other days,
how much of it the fix -> exit move gives back (on average, per day, by ramp size), the ramp traded long (start -> fix, net),
and long-ramp + short-fix together.
Data: Dukascopy free 1-minute BID candles (+ ASK every 10th day), kept in the store per month, 22:00-04:00 UTC only (shared)."""
import json
import lzma
import math
import random
import struct
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

import store
from util import BadRequest, iso, now_ny

PAIR = "USDJPY"
FROM = "2016-01-01"
DEFAULT = {"entry": "00:55", "exit": "01:30", "stop": 12.0, "slip": 0.2, "commission": 0.7, "risk": 0.5, "start": "2016-01-01",
           "end": "", "ramp": "23:00,00:00,00:30", "rampStop": 0.0, "randoms": 2000}

HOL = """2016-01-01 2016-01-11 2016-02-11 2016-03-21 2016-04-29 2016-05-03 2016-05-04 2016-05-05 2016-07-18 2016-08-11 2016-09-19 2016-09-22 2016-10-10 2016-11-03 2016-11-23 2016-12-23
2017-01-01 2017-01-02 2017-01-09 2017-02-11 2017-03-20 2017-04-29 2017-05-03 2017-05-04 2017-05-05 2017-07-17 2017-08-11 2017-09-18 2017-09-23 2017-10-09 2017-11-03 2017-11-23 2017-12-23
2018-01-01 2018-01-08 2018-02-11 2018-02-12 2018-03-21 2018-04-29 2018-04-30 2018-05-03 2018-05-04 2018-05-05 2018-07-16 2018-08-11 2018-09-17 2018-09-23 2018-09-24 2018-10-08 2018-11-03 2018-11-23 2018-12-23 2018-12-24
2019-01-01 2019-01-14 2019-02-11 2019-03-21 2019-04-29 2019-04-30 2019-05-01 2019-05-02 2019-05-03 2019-05-04 2019-05-05 2019-05-06 2019-07-15 2019-08-11 2019-08-12 2019-09-16 2019-09-23 2019-10-14 2019-10-22 2019-11-03 2019-11-04 2019-11-23
2020-01-01 2020-01-13 2020-02-11 2020-02-23 2020-02-24 2020-03-20 2020-04-29 2020-05-03 2020-05-04 2020-05-05 2020-05-06 2020-07-23 2020-07-24 2020-08-10 2020-09-21 2020-09-22 2020-11-03 2020-11-23
2021-01-01 2021-01-11 2021-02-11 2021-02-23 2021-03-20 2021-04-29 2021-05-03 2021-05-04 2021-05-05 2021-07-22 2021-07-23 2021-08-08 2021-08-09 2021-09-20 2021-09-23 2021-11-03 2021-11-23
2022-01-01 2022-01-10 2022-02-11 2022-02-23 2022-03-21 2022-04-29 2022-05-03 2022-05-04 2022-05-05 2022-07-18 2022-08-11 2022-09-19 2022-09-23 2022-10-10 2022-11-03 2022-11-23
2023-01-01 2023-01-02 2023-01-09 2023-02-11 2023-02-23 2023-03-21 2023-04-29 2023-05-03 2023-05-04 2023-05-05 2023-07-17 2023-08-11 2023-09-18 2023-09-23 2023-10-09 2023-11-03 2023-11-23
2024-01-01 2024-01-08 2024-02-11 2024-02-12 2024-02-23 2024-03-20 2024-04-29 2024-05-03 2024-05-04 2024-05-05 2024-05-06 2024-07-15 2024-08-11 2024-08-12 2024-09-16 2024-09-22 2024-09-23 2024-10-14 2024-11-03 2024-11-04 2024-11-23
2025-01-01 2025-01-13 2025-02-11 2025-02-23 2025-02-24 2025-03-20 2025-04-29 2025-05-03 2025-05-04 2025-05-05 2025-05-06 2025-07-21 2025-08-11 2025-09-15 2025-09-23 2025-10-13 2025-11-03 2025-11-23 2025-11-24
2026-01-01 2026-01-12 2026-02-11 2026-02-23 2026-03-20 2026-04-29 2026-05-03 2026-05-04 2026-05-05 2026-05-06 2026-07-20 2026-08-11 2026-09-21 2026-09-22 2026-09-23 2026-10-12 2026-11-03 2026-11-23"""
HOLIDAYS = {date.fromisoformat(x) for x in HOL.split()}
for _y in range(2016, 2028):
    HOLIDAYS |= {date(_y, 1, 2), date(_y, 1, 3), date(_y, 12, 31)}
LAST_YEAR = 2026


def is_business(d):
    return d.weekday() < 5 and d not in HOLIDAYS


def gotobi_days(start, end, shift=0):
    g = set()
    d = start - timedelta(days=10)
    while d <= end + timedelta(days=10):
        dd = d - timedelta(days=shift)
        last = ((dd.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)).day
        if dd.day in (5, 10, 15, 20, 25, 30) or (dd.day == last and last < 30):
            x = d
            while not is_business(x):
                x -= timedelta(days=1)
            g.add(x)
        d += timedelta(days=1)
    return {x for x in g if start <= x <= end}


def _hm(s, default):
    try:
        h, m = str(s).split(":")
        return max(0, min(23, int(h))) * 60 + max(0, min(59, int(m)))
    except (ValueError, TypeError):
        return _hm(default, "00:00")


def clean(c):
    c = dict(c or {})
    out = {}
    for k, v in DEFAULT.items():
        x = c.get(k, v)
        try:
            out[k] = x if isinstance(v, str) else type(v)(x)
        except (TypeError, ValueError):
            out[k] = v
    out["entry"] = "%02d:%02d" % divmod(_hm(out["entry"], "00:55"), 60)
    out["exit"] = "%02d:%02d" % divmod(_hm(out["exit"], "01:30"), 60)
    if _hm(out["exit"], "01:30") <= _hm(out["entry"], "00:55") or _hm(out["exit"], "01:30") > 240:
        out["exit"] = DEFAULT["exit"]
    out["stop"] = max(0.5, min(200.0, out["stop"]))
    out["slip"] = max(0.0, min(10.0, out["slip"]))
    out["commission"] = max(0.0, min(10.0, out["commission"]))
    out["risk"] = max(0.05, min(10.0, out["risk"]))
    out["rampStop"] = max(0.0, min(200.0, out["rampStop"]))
    out["randoms"] = max(100, min(10000, out["randoms"]))
    out["ramp"] = ",".join("%02d:%02d" % divmod(_hm(x.strip(), "00:00"), 60) for x in str(out["ramp"]).split(",") if x.strip())[:60] or DEFAULT["ramp"]
    for k in ("start", "end"):
        out[k] = str(out[k] or "")[:10]
    if out["start"] < FROM:
        out["start"] = FROM
    return out


def _k(sub, what):
    return f"gotobi/u/{sub}/{what}"


# ---------------------------------------------------------------- data (Dukascopy, shared)

KEEP = lambda m: m < 240 or m >= 1320              # 00:00-04:00 and 22:00-24:00 UTC


def _fetch(day, side):
    """[[minute, o, h, l, c]] of one UTC day (bid or ask), only the kept minutes; [] for no data; None on failure."""
    u = f"http://datafeed.dukascopy.com/datafeed/{PAIR}/{day.year}/{day.month - 1:02d}/{day.day:02d}/{side}_candles_min_1.bi5"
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
    out = []
    for i in range(0, len(raw) - 23, 24):
        t, o, c, lo, hi, v = struct.unpack(">iiiiif", raw[i:i + 24])
        m = t // 60
        if v > 0 and KEEP(m):
            out.append([m, o / 1e3, hi / 1e3, lo / 1e3, c / 1e3])
    return out


def _month_key(y, m):
    return f"gotobi/px/{PAIR}/{y:04d}-{m:02d}"


def update(prog=lambda m: None, deadline=None, through=None):
    """Download the missing days (month files). Returns True when everything up to `through` is in."""
    through = through or (now_ny().date() - timedelta(days=1))
    d0 = date.fromisoformat(FROM)
    months = []
    y, m = d0.year, d0.month
    while (y, m) <= (through.year, through.month):
        months.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    for (y, m) in months:
        if deadline and time.time() > deadline:
            return False
        key = _month_key(y, m)
        mf = store.get_json(key) or {"bid": {}, "ask": {}}
        need = []
        d = date(y, m, 1)
        while d.month == m and d <= through:
            if d.weekday() != 5:
                if d.isoformat() not in mf["bid"]:
                    need.append((d, "BID"))
                if (d - d0).days % 10 == 0 and d.isoformat() not in mf["ask"]:
                    need.append((d, "ASK"))
            d += timedelta(days=1)
        if not need:
            continue
        prog(f"Downloading USDJPY {y}-{m:02d}…")
        with ThreadPoolExecutor(8) as ex:
            got = list(ex.map(lambda j: (j, _fetch(*j)), need))
        for (d, side), rows in got:
            if rows is None:
                continue                                # failed: tried again next run
            mf["bid" if side == "BID" else "ask"][d.isoformat()] = rows if side == "BID" else [[r[0], r[1]] for r in rows]
        store.put_json(key, mf)
    return True


def load(start, end):
    """{date: {minute (-120..239, from 00:00 UTC of that day): (o, h, l, c)}} and the ask opens {date: {minute: o}}."""
    bid, ask = {}, {}
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        mf = store.get_json(_month_key(y, m)) or {}
        for d, rows in (mf.get("bid") or {}).items():
            bid[d] = rows
        for d, rows in (mf.get("ask") or {}).items():
            ask[d] = rows
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    out = {}
    d = start
    while d <= end:
        today = bid.get(d.isoformat()) or []
        prev = bid.get((d - timedelta(days=1)).isoformat()) or []
        w = {r[0] - 1440: tuple(r[1:]) for r in prev if r[0] >= 1320}
        w.update({r[0]: tuple(r[1:]) for r in today if r[0] < 240})
        if w:
            out[d] = w
        d += timedelta(days=1)
    return out, ask, bid


# ---------------------------------------------------------------- the study

def _mean(x):
    x = [v for v in x if v is not None]
    return sum(x) / len(x) if x else None


def _t(x):
    x = [v for v in x if v is not None]
    if len(x) < 3:
        return None
    m = sum(x) / len(x)
    sd = math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1))
    return round(m / sd * math.sqrt(len(x)), 2) if sd > 0 else None


def _r(x, k=2):
    return None if x is None else round(x, k)


def _open_at(w, m):
    for k in (m, m + 1, m + 2):
        if k in w:
            return w[k][0]
    return None


def study(c, W, ask, bid):
    em, xm = _hm(c["entry"], "00:55"), _hm(c["exit"], "01:30")
    hold = xm - em
    spr = []
    for d, rows in ask.items():
        a = {r[0]: r[1] for r in rows}
        b = {r[0]: r[1] for r in (bid.get(d) or [])}
        if xm in a and xm in b and a[xm] > b[xm]:
            spr.append((a[xm] - b[xm]) * 100)
    spr.sort()
    SP = spr[len(spr) // 2] if spr else 0.5
    rows = []
    for d in sorted(W):
        if not is_business(d) or d.isoformat() < c["start"] or (c["end"] and d.isoformat() > c["end"]):
            continue
        w = W[d]
        if em not in w:
            continue
        seg = [w[k] for k in range(em, xm) if k in w]
        if len(seg) < 0.6 * hold:
            continue
        ex = _open_at(w, xm)
        if ex is None:
            continue
        e = w[em][0]
        stopped = any(s[1] + SP / 100 >= e + c["stop"] / 100 for s in seg)
        pips = -(c["stop"] + 2 * c["slip"]) if stopped else (e - ex) * 100 - SP - c["slip"]
        p9 = _open_at(w, 0)
        rows.append({"day": d, "net": pips, "stopped": stopped, "into": (e - p9) * 100 if p9 is not None else None, "after": (ex - e) * 100, "year": d.year})
    if not rows:
        raise BadRequest("No USDJPY data in that window yet.")
    first, last = rows[0]["day"], rows[-1]["day"]
    G = gotobi_days(first, last)
    for r in rows:
        r["gotobi"] = r["day"] in G
    g = [r for r in rows if r["gotobi"]]
    n = [r for r in rows if not r["gotobi"]]
    out = {"spread": round(SP, 2), "spreadDays": len(spr), "days": len(rows), "from": first.isoformat(), "to": last.isoformat(),
           "holidayWarning": last.year > LAST_YEAR}

    def summ(xs):
        v = [r["net"] for r in xs]
        return {"n": len(v), "pips": _r(_mean(v)), "t": _t(v), "win": _r(sum(1 for x in v if x > 0) / len(v), 3) if v else None,
                "stopped": _r(sum(1 for r in xs if r["stopped"]) / len(xs), 3) if xs else None}
    out["gotobi"], out["other"] = summ(g), summ(n)
    out["afterPaper"] = summ([r for r in g if r["year"] >= 2018])
    out["netCommission"] = _r(out["gotobi"]["pips"] - c["commission"]) if out["gotobi"]["pips"] is not None else None
    yrs = sorted({r["year"] for r in rows})
    out["years"] = [{"year": y, "gotobi": summ([r for r in g if r["year"] == y]), "other": summ([r for r in n if r["year"] == y])} for y in yrs]
    out["path"] = {"into": [_r(_mean([r["into"] for r in g])), _r(_mean([r["into"] for r in n]))],
                   "after": [_r(_mean([r["after"] for r in g])), _r(_mean([r["after"] for r in n]))]}
    # placebos
    out["shift"] = {}
    for k in (-2, -1, 1, 2):
        S = gotobi_days(first, last, shift=k)
        out["shift"][str(k)] = _r(_mean([r["net"] for r in rows if r["day"] in S]))
    rng = random.Random(7)
    v = [r["net"] for r in rows]
    gm = out["gotobi"]["pips"]
    rand = sorted(sum(rng.sample(v, len(g))) / len(g) for _ in range(c["randoms"])) if len(g) and len(v) > len(g) else []
    out["random"] = {"n": len(rand), "best": _r(rand[-1]) if rand else None, "median": _r(rand[len(rand) // 2]) if rand else None,
                     "reached": sum(1 for x in rand if gm is not None and x >= gm)}
    # money: fixed % risk on the stop, compounding, after commission
    eq, peak, mdd, curve, by = 1.0, 1.0, 0.0, [], {}
    for r in g:
        rr = (r["net"] - c["commission"]) / (c["stop"] + 2 * c["slip"]) * c["risk"] / 100
        eq *= 1 + rr
        peak = max(peak, eq)
        mdd = min(mdd, eq / peak - 1)
        curve.append([r["day"].isoformat(), round(eq, 5)])
        by[r["year"]] = by.get(r["year"], 1.0) * (1 + rr)
    yrs_n = max(0.1, (last - first).days / 365.25)
    out["money"] = {"x": round(eq, 3), "cagr": round(eq ** (1 / yrs_n) - 1, 4), "mdd": round(mdd, 4), "years": round(yrs_n, 1),
                    "byYear": {str(y): round(v - 1, 4) for y, v in sorted(by.items())}, "curve": curve}
    # average path 00:00 UTC -> exit, gotobi vs other
    avg = {}
    for lab, xs in (("gotobi", g), ("other", n)):
        acc = [[0.0, 0] for _ in range(xm + 1)]
        for r in xs:
            w = W[r["day"]]
            p0 = _open_at(w, 0)
            if p0 is None:
                continue
            for k in range(xm + 1):
                if k in w:
                    acc[k][0] += (w[k][0] - p0) * 100
                    acc[k][1] += 1
        avg[lab] = [round(s / q, 2) if q else None for s, q in acc]
    out["avgPath"] = avg
    out["ramp"] = ramp(c, W, rows, SP, em)
    out["trades"] = [{"day": r["day"].isoformat(), "gotobi": r["gotobi"], "net": round(r["net"], 2), "stopped": r["stopped"],
                      "into": _r(r["into"]), "after": _r(r["after"])} for r in rows]
    return out


def ramp(c, W, rows, SP, em):
    res = []
    for hhmm in c["ramp"].split(","):
        m0 = _hm(hhmm, "00:00")
        m0 = m0 - 1440 if m0 > em else m0
        if m0 < -120:
            continue
        X = []
        for r in rows:
            w = W[r["day"]]
            p0, pe = _open_at(w, m0), w.get(em, (None,))[0]
            if p0 is None or pe is None:
                continue
            rp = (pe - p0) * 100
            stopped = c["rampStop"] > 0 and any(w[k][2] <= p0 - c["rampStop"] / 100 for k in range(m0, em) if k in w)
            ln = -(c["rampStop"] + 2 * c["slip"]) if stopped else rp - SP - c["slip"]
            X.append({"g": r["gotobi"], "ramp": rp, "after": r["after"], "fix": r["net"], "long": ln, "year": r["year"]})
        gx = [x for x in X if x["g"]]
        nx = [x for x in X if not x["g"]]
        if len(gx) < 10:
            continue
        gr, ga = _mean([x["ramp"] for x in gx]), _mean([x["after"] for x in gx])
        up = [x for x in gx if x["ramp"] > 0]
        mr = _mean([x["ramp"] for x in gx])
        cov = sum((x["ramp"] - mr) * (x["after"] - ga) for x in gx)
        vr = sum((x["ramp"] - mr) ** 2 for x in gx)
        va = sum((x["after"] - ga) ** 2 for x in gx)
        srt = sorted(gx, key=lambda x: x["ramp"])
        k3 = len(srt) // 3
        terc = []
        for lab, part in (("small / down", srt[:k3]), ("middle", srt[k3:2 * k3]), ("big up", srt[2 * k3:])):
            terc.append({"label": lab, "days": len(part), "ramp": _r(_mean([x["ramp"] for x in part])), "after": _r(_mean([x["after"] for x in part])),
                         "fix": _r(_mean([x["fix"] for x in part])), "fixT": _t([x["fix"] for x in part])})
        both = [x["long"] + x["fix"] for x in gx]
        years = {}
        for x in gx:
            years.setdefault(x["year"], []).append(x)
        res.append({"start": hhmm, "tokyo": "%02d:%s" % ((int(hhmm[:2]) + 9) % 24, hhmm[3:]),
                    "ramp": [_r(gr), _r(_mean([x["ramp"] for x in nx]))], "rampT": _t([x["ramp"] for x in gx]),
                    "upShare": _r(sum(1 for x in gx if x["ramp"] > 0) / len(gx), 3),
                    "after": [_r(ga), _r(_mean([x["after"] for x in nx]))],
                    "giveBack": _r(-ga / gr, 3) if gr and gr > 0 else None,
                    "upDays": len(up), "allBack": _r(sum(1 for x in up if x["after"] <= -x["ramp"]) / len(up), 3) if up else None,
                    "halfBack": _r(sum(1 for x in up if x["after"] <= -x["ramp"] / 2) / len(up), 3) if up else None,
                    "keptRising": _r(sum(1 for x in up if x["after"] > 0) / len(up), 3) if up else None,
                    "slope": _r(cov / vr, 3) if vr else None, "corr": _r(cov / math.sqrt(vr * va), 3) if vr and va else None,
                    "terciles": terc,
                    "long": {"gotobi": _r(_mean([x["long"] for x in gx])), "t": _t([x["long"] for x in gx]),
                             "win": _r(sum(1 for x in gx if x["long"] > 0) / len(gx), 3), "other": _r(_mean([x["long"] for x in nx]))},
                    "both": {"pips": _r(_mean(both)), "t": _t(both)},
                    "byYear": [{"year": y, "ramp": _r(_mean([x["ramp"] for x in v]), 1), "long": _r(_mean([x["long"] for x in v]), 1),
                                "after": _r(_mean([x["after"] for x in v]), 1)} for y, v in sorted(years.items())]})
    return res


# ---------------------------------------------------------------- jobs

def run_job(sub, prog, deadline):
    st = store.get_json(_k(sub, "run")) or {}
    c = clean(st.get("cfg"))
    if not update(prog, deadline - 60):
        return False                                    # still downloading: go on in the next run
    prog("Computing…")
    end = date.fromisoformat(c["end"]) if c["end"] else now_ny().date()
    W, ask, bid = load(date.fromisoformat(FROM), end)
    res = study(c, W, ask, bid)
    res.update(cfg=c, at=iso(now_ny()))
    store.put_json(_k(sub, "res"), res)
    return True


def run_start(sub, cfg):
    import jobs
    store.put_json(_k(sub, "run"), {"cfg": clean(cfg), "at": iso(now_ny())})
    return jobs.start(sub, "gotobi", "gotobirun", {})


def view(sub):
    import jobs
    st = store.get_json(_k(sub, "run")) or {}
    return {"cfg": clean(st.get("cfg")), "res": store.get_json(_k(sub, "res")), "job": jobs.status(sub, "gotobi"), "default": DEFAULT}
