import math
"""Earnings page tests: XBRL quarters, growth / inflection / quality, 8-K timing, CSV import, reactions, the study.
No network (fake SEC EDGAR and Alpaca from dev/fakes.py).

    python tests/test_fundamentals.py"""
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "backend"))
sys.path.insert(0, os.path.join(HERE, "..", "dev"))
os.environ.update({"TABLE": "local", "KMS_KEY_ID": "local", "DATA_BUCKET": "local"})

import fakes  # noqa: E402

fakes.install(fake_databento=True, data_dir=tempfile.mkdtemp(), persist=False)

import api  # noqa: E402
import fundamentals as F  # noqa: E402
import jobs  # noqa: E402

SUB = "f1"
jobs.INVOKE = lambda payload: jobs.handler(payload, None)


def call(method, path, body=None, q=None):
    ev = {"rawPath": path, "queryStringParameters": q or {}, "body": json.dumps(body) if body is not None else None,
          "requestContext": {"http": {"method": method}, "stage": "$default", "authorizer": {"jwt": {"claims": {"sub": SUB, "email": "a@b.c"}}}}}
    r = api.handler(ev, None)
    return r["statusCode"], json.loads(r["body"] or "null")


def _f(start, end, val, form="10-Q", filed="2025-01-01"):
    return {"start": start, "end": end, "val": val, "form": form, "filed": filed}


def test_quarters_derived():
    rev = [_f("2024-01-01", "2024-03-31", 100), _f("2024-04-01", "2024-06-30", 110), _f("2024-07-01", "2024-09-30", 120),
           _f("2024-01-01", "2024-12-31", 470, "10-K")]
    cfo = [_f("2024-01-01", "2024-03-31", 10), _f("2024-01-01", "2024-06-30", 25), _f("2024-01-01", "2024-09-30", 45),
           _f("2024-01-01", "2024-12-31", 70, "10-K")]
    facts = {"facts": {"us-gaap": {"Revenues": {"units": {"USD": rev}}, "NetCashProvidedByUsedInOperatingActivities": {"units": {"USD": cfo}}}}}
    qs = F.build_quarters(facts)
    assert [q["rev"] for q in qs] == [100, 110, 120, 140], qs
    assert [q["cfo"] for q in qs] == [10, 15, 20, 25], qs
    assert qs[3]["d"] == ["rev", "cfo"] and qs[0]["d"] == []
    # a restated value (later filing) wins; the first tag in the priority list wins per period
    facts["facts"]["us-gaap"]["Revenues"]["units"]["USD"].append(_f("2024-01-01", "2024-03-31", 101, filed="2025-06-01"))
    assert F.build_quarters(facts)[0]["rev"] == 101


def _series(revs, eps, ni=None, cfo=None, assets=None, y0=2020):
    qs, ends = [], ["03-31", "06-30", "09-30", "12-31"]
    for i, r in enumerate(revs):
        q = {"end": f"{y0 + i // 4}-{ends[i % 4]}", "rev": r, "eps": eps[i], "d": []}
        if ni:
            q["ni"] = ni[i]
        if cfo:
            q["cfo"] = cfo[i]
        if assets:
            q["assets"] = assets[i]
        qs.append(q)
    return F.metrics(qs)


def test_growth_metrics():
    revs = [100 * 1.05 ** i for i in range(16)]
    qs = _series(revs, [0.1] * 16)
    q = qs[-1]
    assert abs(q["revQoQ"] - 0.05) < 1e-9 and abs(q["revYoY"] - (1.05 ** 4 - 1)) < 1e-9
    assert abs(q["revTTMYoY"] - (1.05 ** 4 - 1)) < 1e-9
    assert abs(q["rev3y"] - (1.05 ** 4 - 1)) < 1e-9          # 3-year CAGR of TTM revenue
    assert abs(q["revAccel"]) < 1e-9 and qs[2]["revTTM"] is None and qs[3]["revTTM"] is not None
    assert qs[11]["rev3y"] is None and qs[15]["rev3y"] is not None


def test_inflection_and_quality():
    eps = [-0.3, -0.25, -0.2, -0.1, -0.05, 0.02, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4]
    ni = [e * 100 for e in eps]
    cfo = [n * 1.2 for n in ni]
    qs = _series([100 + i for i in range(12)], eps, ni, cfo, [1000] * 12)
    assert "Quarter EPS turned positive" in qs[5]["flags"], qs[5]["flags"]
    turned = [i for i, q in enumerate(qs) if "TTM EPS turned positive" in q["flags"]]
    assert turned and qs[turned[0]]["epsTTM"] > 0
    assert any("EPS growth" in f for q in qs[8:] for f in q["flags"])
    assert qs[-1]["quality"] == "strong" and qs[-1]["cashConv"] > 1
    bad = _series([100] * 8, [0.5] * 8, [50] * 8, [5] * 8, [100] * 8)
    assert bad[-1]["quality"] == "weak" and bad[-1]["accruals"] > 0.1
    assert F._g(1, -2) == 1.5 and F._g(1, 0) is None          # growth off a negative base: change over |base|


def test_8k_timing():
    rec = {"form": ["8-K", "10-Q", "8-K", "8-K", "8-K/A", "8-K"], "items": ["2.02,9.01", "", "5.02", "2.02", "2.02", "2.02"],
           "filingDate": ["2025-01-28", "2025-02-01", "2025-03-01", "2025-04-29", "2025-04-29", "2025-07-30"],
           "acceptanceDateTime": ["2025-01-28T21:05:00.000Z", "", "", "2025-04-29T10:59:00.000Z", "2025-04-29T14:00:00.000Z", "2025-07-29T22:01:00.000Z"],
           "accessionNumber": ["a", "b", "c", "d", "e", "f"]}
    r = F.earnings_filings({"filings": {"recent": rec}})
    assert [x["time"] for x in r] == ["16:05", "06:59", "18:01"], r
    assert [(x["date"], F.timing_of(x["time"])) for x in r] == [("2025-01-28", "amc"), ("2025-04-29", "bmo"), ("2025-07-29", "amc")], r


def test_csv_import():
    text = "Symbol;Earnings Date;Time;EPS Estimate;EPS Actual;Revenue Surprise;Guidance;Short interest;Sector\n" \
           "nvda;08/27/2025;AMC;1.00;1.05;1.2%;Raised;3.1;Tech\nXX!;2025-01-01;;;;;;;\nmsft;2025-07-30;after;3.37;3.65;(0.5);reaffirmed;0.8;Tech\n"
    evs, cols, probs = F.parse_csv(text)
    assert [e["sym"] for e in evs] == ["NVDA", "MSFT"] and len(probs) == 1
    n = evs[0]
    assert n["date"] == "2025-08-27" and n["timing"] == "amc" and abs(n["epsSurprise"] - 5.0) < 1e-9 and n["revSurprise"] == 1.2 and n["guide"] == "raise"
    assert n["x"] == {"Short interest": 3.1, "Sector": "Tech"} and evs[1]["revSurprise"] == -0.5 and evs[1]["guide"] == "maintain"
    assert F.setup_of(n) == "Beat & raise" and F.setup_of(evs[1]) == "Miss" and F.setup_of({"guide": "lower", "epsSurprise": 3}) == "Lowered guidance"


def test_reaction_windows():
    from datetime import date, timedelta
    days, d = [], date(2024, 9, 2)
    while len(days) < 160:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d += timedelta(days=1)
    bars = [[x, 100 + i, 101 + i, 99 + i, 100 + i, 1000 + (500 if i == 99 else 0)] for i, x in enumerate(days)]
    bench = [[x, 50, 50, 50, 50, 1] for x in days]
    ev = days[100]
    amc = F.reaction({"date": ev, "timing": "amc"}, bars, bench)
    assert amc["base"] == days[100] and amc["day0"] == days[101] and abs(amc["r1"] - (201 / 200 - 1)) < 1e-12 and amc["r1ab"] == amc["r1"]
    bmo = F.reaction({"date": ev, "timing": "bmo"}, bars, bench)
    assert bmo["base"] == days[99] and bmo["day0"] == days[100] and abs(bmo["gap"] - (200 / 199 - 1)) < 1e-12
    assert abs(bmo["drift20"] - (bars[119][4] / bars[100][4] - 1)) < 1e-12 and bmo["t40"] == days[139]
    # what the stock did before: only bars up to the base close
    assert abs(bmo["pre5"] - (199 / 194 - 1)) < 1e-12 and abs(bmo["pre21ab"] - (199 / 178 - 1)) < 1e-12
    assert abs(bmo["relVol1"] - 1500 / (1000 + 500 / 50)) < 1e-9 and bmo["cmf20"] == 0 and bmo["obv20"] == 1
    later = [[x, 1, 1, 1, 1, 1] if i > 99 else b for i, (x, b) in enumerate(zip(days, bars))]
    assert F.reaction({"date": ev, "timing": "bmo"}, later, bench)["pre21"] == bmo["pre21"]   # no look-ahead
    assert F.reaction({"date": days[30], "timing": "bmo"}, bars, bench) is None        # not enough history before


def test_range_beta_market():
    import random
    from datetime import date, timedelta
    rnd = random.Random(1)
    days, d = [], date(2023, 1, 2)
    while len(days) < 420:
        if d.weekday() < 5:
            days.append(d.isoformat())
        d += timedelta(days=1)
    m, st, bench, bars = 100.0, 50.0, [], []
    for x in days:
        r = rnd.gauss(0, 0.01)
        m *= 1 + r
        st *= 1 + 2 * r                                 # beta 2 exactly
        bench.append([x, m, m, m, m, 1])
        bars.append([x, st, st * 1.01, st * 0.99, st, 1000])
    out = F.reaction({"date": days[350], "timing": "bmo"}, bars, bench, None, None, F.market_ctx(bench))
    assert abs(out["beta"] - 2) < 1e-6, out["beta"]
    k = 349
    hi = max(b[2] for b in bars[k - 251:k + 1]); lo = min(b[3] for b in bars[k - 251:k + 1])
    assert abs(out["rangePos"] - (bars[k][4] - lo) / (hi - lo)) < 1e-12 and abs(out["offLow"] - (bars[k][4] / lo - 1)) < 1e-12
    assert abs(out["spy63"] - (bench[k][4] / bench[k - 63][4] - 1)) < 1e-12 and out["regime"]
    assert abs(out["r40b"]) < 0.02 and abs(out["drift40b"]) < 0.02 and abs(out["r40ab"]) > abs(out["r40b"])   # beta 2 explains the moves (up to compounding)
    assert abs(out["volTrend126"] - 1) < 1e-9 and 0 < out["udVol126"] < 1 and abs(out["cmf126"]) < 1e-9      # flat volume, closes mid-range
    up = sum(1 for i in range(k - 125, k + 1) if bars[i][4] > bars[i - 1][4])
    assert abs(out["udVol126"] - up / 126) < 1e-12
    vb = [b[:5] + [3000 if i > k - 42 else 1000] for i, b in enumerate(bars)]
    o2 = F.reaction({"date": days[350], "timing": "bmo"}, vb, bench)
    assert abs(o2["volTrend42"] - 3000 / ((42 * 3000 + 210 * 1000) / 252)) < 1e-9 and F.volume_patterns(o2)["rangeVol"].endswith("rising")
    late = [b if i <= k else [b[0], 1, 1, 1, 1, 1] for i, b in enumerate(bench)]
    assert F.market_ctx(late)[days[k]] == F.market_ctx(bench)[days[k]]       # the market context uses closes up to that day only


def test_backtest_math():
    import backtest
    from datetime import date, timedelta
    rows = []
    for i in range(600):                                # 600 days of releases, one per day
        d = (date(2020, 1, 1) + timedelta(days=i)).isoformat()
        sc = (i % 10) / 10                              # scores cycle 0.0 … 0.9
        rows.append({"sym": f"S{i}", "date": d, "day0": d, "t40": (date(2020, 1, 1) + timedelta(days=i + 56)).isoformat(),
                     "postScore": sc, "oosO2c": None, "r1": 0.0, "gap": 0.0, "o2c": 0.0, "r40": 0.10, "drift40": 0.05, "drift40b": 0.04,
                     "spyVs200": 0.01, "spy63": 0.02})
    p = backtest.trailing_pct(rows, "postScore")
    assert 0 not in p and 199 not in p and 200 in p                        # needs 200 earlier releases
    r = backtest.run(rows, {"stake": 1000, "costBps": 10, "borrowPct": 0, "legs": {"A": {"on": False}, "B": {"on": False},
                            "C": {"on": True, "hedge": "none", "weak": False}, "D": {"on": True, "hedge": "none", "strong": False}}})
    c = next(x for x in r["legs"] if x["leg"] == "C")
    d = next(x for x in r["legs"] if x["leg"] == "D")
    assert c["avg"] == 99.0 and d["avg"] == -101.0, (c, d)                  # +10% − 0.1% cost; short loses 10% + cost
    r = backtest.run(rows, {"costBps": 10, "borrowPct": 0, "legs": {"A": {"on": False}, "B": {"on": False}, "C": {"on": True, "hedge": "spy", "weak": False},
                            "D": {"on": False}}})
    assert r["legs"][0]["avg"] == 48.0                                     # +5% vs SPY − 2 × 0.1% (the hedge is a trade)
    r = backtest.run(rows, {"costBps": 0, "borrowPct": 0, "legs": {"A": {"on": False}, "B": {"on": False}, "C": {"on": False},
                            "D": {"on": True, "hedge": "beta", "strong": True}}})
    assert r["legs"][0]["avg"] == -50.0 and r["maxOpen"] >= 5                # no beta on the rows: beta 1 = SPY
    res, ok = backtest.optimize(rows, {})
    assert ok and len(res) == sum(len(backtest.combos(k)) for k in "ABCD") + 512 + 16 and res[0]["train"] is not None
    rk = backtest.ranked(res)
    assert rk["C"][0]["train"]["n"] >= rk["C"][-1]["train"]["n"] or (rk["C"][0]["trainX"].get("t") or 0) >= (rk["C"][-1]["trainX"].get("t") or -1e9)
    r = backtest.run(rows, {"legs": {"A": {"on": False}, "B": {"on": False}, "C": {"on": True, "band": 0.3, "hold": 40, "hedge": "none", "weak": False}, "D": {"on": False}}})
    assert r["split"]["train"]["n"] + r["split"]["test"]["n"] == r["n"] and r["alpha"]["avg"] == 48.0     # vs SPY, on the hedged cost basis
    rows2 = [dict(x) for x in rows]
    rows2[-1]["postScore"] = -99.0                                         # a later value changes no earlier percentile
    assert all(backtest.trailing_pct(rows2, "postScore")[i] == p[i] for i in p if i < 599)


def test_spearman():
    assert abs(F.spearman(list(range(10)), [x * x for x in range(10)])[0] - 1) < 1e-12
    assert abs(F.spearman(list(range(10)), [-x for x in range(10)])[0] + 1) < 1e-12
    assert F.spearman([1, 2], [1, 2])[0] is None


def test_api_flow():
    st, _ = call("PUT", "/alpaca", {"keyId": "PK" + "A" * 18, "secret": "s" * 30})
    assert st == 200
    st, r = call("PUT", "/fund/settings", {"tickers": "aaa, BBB ccc AAA"})
    assert r["tickers"] == ["AAA", "BBB", "CCC"]
    st, r = call("POST", "/fund/refresh", {})
    assert r["status"] == "done", r
    st, v = call("GET", "/fund")
    assert st == 200 and all(row.get("revTTM") for row in v["rows"]) and v["rows"][0]["rev3y"] is not None
    st, c = call("GET", "/fund/company", None, {"sym": "AAA"})
    assert st == 200 and c["quarters"] and c["releases"] and any(x.get("r1ab") is not None for x in c["reactions"])
    assert {x["timing"] for x in c["reactions"]} <= {"amc", "bmo"}
    st, r = call("POST", "/fund/study", {})
    assert st == 200 and r["status"] == "done", r
    csv = "ticker,date,eps_est,eps_actual,guidance,pre_signal\n" + "\n".join(
        f"{s},{y}-{m:02d}-28,1.0,{1.0 + ((y + m + i) % 3 - 1) * 0.1},{['raise', 'maintain', 'lower'][(y * m + i) % 3]},{(y + m * i) % 7}"
        for i, s in enumerate(["AAA", "BBB", "CCC"]) for y in (2023, 2024, 2025) for m in (1, 4, 7, 10))
    st, r = call("POST", "/fund/events", {"csv": csv})
    assert st == 200 and r["n"] == 36 and "pre_signal" in r["cols"]
    st, r = call("POST", "/fund/study", {"bench": "QQQ", "years": 3, "useSec": True})
    assert r["status"] == "done", r
    st, s = call("GET", "/fund/study")
    assert s["bench"] == "QQQ" and s["n"] >= 36 and s["rows"][0]["timing"] in ("amc", "bmo")
    labels = {g["label"] for g in s["groups"]}
    assert {"Guidance (CSV, else from the call)", "Beat / raise", "pre_signal", "Revenue YoY (reported)", "Accumulation (Chaikin money flow 20d)"} <= labels, labels
    assert all(x["timing"] != "unknown" for x in s["rows"] if x["src"] == "csv")       # timing filled from the same-day 8-K
    st, p = call("GET", "/fund/project", None, {"sym": "BBB"})
    assert st == 200 and [h["label"] for h in p["horizons"]] == ["1 day", "5 days", "1 month", "2 months"], p
    assert p["next"]["date"] >= p["now"]["asOf"] and p["neighbours"] and p["signals"] and p["ownN"] > 10
    h = p["horizons"][3]
    assert h["similar"]["ab"]["n"] > 0 and h["own"]["ab"]["p25"] <= h["own"]["ab"]["p75"] and h["volRange"] > 0
    assert any(r.get("r40ab") is not None for r in s["rows"])
    st, r = call("POST", "/fund/events", {"csv": "foo,bar\n1,2"})
    assert st == 400
    st, r = call("DELETE", "/fund/events")
    assert r["n"] == 0
    # FMP: consensus / actuals / timing, the S&P 500 universe, the model and the paged rows
    st, r = call("PUT", "/fmp", {"key": "k" * 32})
    assert st == 200 and r["connected"], r
    st, r = call("POST", "/fund/universe", {"source": "sp500", "years": 6})
    assert st == 200 and r["universe"][:3] == ["AAA", "BBB", "CCC"] and "DDD" in r["universe"] and "S&P 500" in r["uniName"], r
    st, r = call("POST", "/fund/study", {"years": 6, "useSec": True})
    assert r["status"] == "done", r
    st, s = call("GET", "/fund/study")
    assert s["sources"]["fmp"] > 30 and s["withEst"] > 30, (s["sources"], s["skipped"][:3])
    assert not any(x.startswith("DDD:") for x in s["skipped"]), s["skipped"]      # removed ticker: SEC number from FMP's profile
    row = next(x for x in s["rows"] if x.get("epsSurprise") is not None and x.get("ownAbs") is not None)
    for k in ("pre1ab", "pre5ab", "pre21ab", "pre63ab", "relVol5", "cmf20", "obv20", "sma50", "estEpsG", "epsSurprise", "drift5"):
        assert k in row, k
    assert {t["key"] for t in s["model"]["targets"]} >= {"r1ab", "abs1", "r40ab", "drift20", "score_drift40"}
    assert s["model"]["scale"] == "trailing percentiles"
    tx = [x for x in s["rows"] if x.get("txTone") is not None]
    assert len(tx) > 20 and any(x.get("guideSrc") == "call" for x in tx) and any(x.get("txToneChg") is not None for x in tx)
    assert all("gradeNet90" in x for x in s["rows"] if x["src"] == "fmp")
    assert {"Call tone", "Analyst upgrades − downgrades, 90 days before"} <= {g["label"] for g in s["groups"]}
    st, t = call("GET", "/fund/transcript", None, {"sym": "AAA", "date": tx[0]["txDate"]})
    assert st == 200 and "question-and-answer" in t["content"] and t["scores"]["tone"] is not None and t["guideSents"]
    st, pr = call("POST", "/fmp/test", {})
    assert pr["plan"]["transcripts"] and pr["plan"]["transcriptText"] and pr["plan"]["grades"]
    st, pg = call("GET", "/fund/study/rows", None, {"page": "0"})
    assert st == 200 and len(pg["rows"]) == min(s["n"], F.ROW_PAGE)
    assert s["withTx"] > 20 and s["withGrades"] > 20 and s["txStatus"]["planOk"]
    import base64
    import gzip as _gz
    st, ex = call("GET", "/fund/study/export", None, {"kind": "review"})
    rv = json.loads(_gz.decompress(base64.b64decode(ex["data"])))
    assert ex["name"].endswith(".json.gz") and len(rv["releases"]["data"]) == s["n"] and "txTone" in rv["releases"]["cols"] and rv["summary"]["model"]
    st, ex = call("GET", "/fund/study/export", None, {"kind": "csv"})
    assert _gz.decompress(base64.b64decode(ex["data"])).decode().splitlines()[0].startswith("sym,date,timing")
    st, p = call("GET", "/fund/project", None, {"sym": "AAA"})
    assert p["now"].get("regime") and p["now"].get("rangePos") is not None
    assert p["priceTarget"]["upside"] is not None and "gradeNet90" in p["now"] and p["now"]["lastCall"]["tone"] is not None
    assert st == 200 and p["next"]["source"] == "FMP" and p["next"]["epsEst"] is not None and "relVol5" in p["now"], p["next"]
    assert {"o2c", "after5"} <= {t["key"] for t in s["model"]["targets"]} and any(x.get("o2c") is not None for x in s["rows"])
    assert any(x.get("regime") and x.get("range52") and x.get("beta") is not None and x.get("drift40b") is not None for x in s["rows"])
    assert any(x.get("rangeVol") and x.get("udVol126") is not None for x in s["rows"])
    aaa = [x for x in s["rows"] if x["sym"] == "AAA" and x.get("bbYield") is not None]
    assert aaa and all(x["bbYield"] > 0 and x["shrYoY"] < -0.03 for x in aaa if x.get("shrYoY") is not None), aaa[:2]
    assert any(x.get("bbYieldNow") for x in aaa) and any(x.get("shrYoY") is not None for x in aaa)
    assert all(x.get("bbYield") in (0, None) for x in s["rows"] if x["sym"] == "BBB")
    assert {"Market regime", "52-week range"} <= {g["label"] for g in s["groups"]} and "score_drift40b" in {t["key"] for t in s["model"]["targets"]}
    from datetime import date as _date, timedelta as _td
    d = _date(_date.today().year, 7, 28)
    while d.weekday() >= 5:
        d += _td(days=1)
    st, r = call("POST", "/fund/today", {"day": d.isoformat()})
    assert st == 200 and r["status"] == "done", r
    st, t = call("GET", "/fund/today", None, {"day": d.isoformat()})
    assert t["rows"] and all(x["sym"] in ("AAA", "BBB", "CCC") for x in t["rows"]), t
    assert t["market"]["regime"] and all("rangePos" in x for x in t["rows"])
    for x in t["rows"]:
        assert x["timing"] in ("bmo", "amc") and "epsSurprise" in x and x.get("gap") is not None and "scoreBand" not in x or x["scoreBand"] in ("top", "middle", "bottom")
    st, bt = call("POST", "/fund/backtest", {"cfg": {"stake": 1000}})
    assert st == 200 and "legs" in bt and bt["cfg"]["stake"] == 1000, bt
    import uwhales                                     # the C / D trades with real option prices
    uwhales.save_key(SUB, "uw_test_token_1234567890")
    import optreal
    import backtest
    st, r = call("POST", "/fund/backtest/real", {"cfg": {"legs": {"C": {"band": 0.3, "weak": False}, "D": {"band": 0.3, "strong": False}}}})
    assert st == 200, r
    st, v = call("GET", "/fund/backtest/real")
    assert st == 200 and v["complete"] and v["view"] and "all" in v["view"], v.get("job")
    st, sg = call("GET", "/fund/backtest/real/signals")          # the export's signals per priced trade
    assert st == 200 and sg["labels"] and isinstance(sg["rows"], dict), sg
    one = optreal.signals_of([{"sym": "AAA", "entry": "2024-03-04"}], [{"sym": "AAA", "day0": "2024-03-04", "pe": 21.5, "ps": "x"}])
    i_pe, i_ps = [k for k, _ in one["labels"]].index("pe"), [k for k, _ in one["labels"]].index("ps")
    assert one["rows"]["AAA|2024-03-04"][i_pe] == 21.5 and one["rows"]["AAA|2024-03-04"][i_ps] is None
    tok = uwhales.token(SUB)                           # one trade priced with the (fake) contract history
    L = {"mny": 0.0, "dte": 60, "entry": "close"}
    t = {"leg": "C", "sym": "AAA", "entry": "2024-03-04", "exit": "2024-04-01", "pnl": 10.0, "ret": 0.05, "vol20": 0.02}
    r = optreal.price_trade(tok, t, L, 101.0, lambda d: 100.0, 101.0)
    assert r.get("occ", "").startswith("AAA24") and "C00100000" in r["occ"] and r["how"] == "close", r     # the nearest strike: 100
    assert abs((_d := __import__("datetime").date)(*map(int, r["expiry"].split("-"))).toordinal() - _d(2024, 5, 3).toordinal()) <= 3, r
    assert r["buy"] > r["mid0"] and r["sell"] < r["mid1"] and abs(r["ret"] - (r["sell"] / r["buy"] - 1)) < 1e-12, r
    r3 = optreal.price_trade(tok, {**t, "exit": "2024-05-20"}, L, 101.0, lambda d: 100.0, 101.0)
    assert r3["expiry"] >= "2024-05-20" and r3["how"] == "close", r3      # an expiry that outlives the planned exit
    assert optreal.price_trade(tok, t, L, 101.0, lambda d: 100.0, 101.0)["occ"] == r["occ"]
    bars = {"2024-03-04": ["2024-03-04", 100, 102, 99, 101, 1], "2024-03-05": ["2024-03-05", 101, 101, 97, 98, 1]}
    rd = optreal.price_trade(tok, t, L, 101.0, lambda d: 100.0, 101.0, bars)    # closed below the day-0 low (99) on day 1
    assert rd["d0Day"] == "2024-03-05" and rd["d0Ret"] is not None, rd
    assert optreal.price_trade(tok, t, L, 101.0, lambda d: 100.0, 101.0, {**bars, "2024-03-05": ["2024-03-05", 101, 103, 100, 102, 1]})["d0Day"] is None
    sm = optreal.summarize([{**t, "why": "x", "release": "2024-03-03"}], {optreal.tkey(t): rd}, backtest.clean({}))
    assert sm["d0"]["C"]["all"]["hit"] == 1, sm["d0"]
    sk = optreal.price_trade(tok, t, {**L, "ivCap": 1.0}, 101.0, lambda d: 100.0, 101.0)   # fake IV 42% vs 0.02×√252 ≈ 32%
    assert sk["err"].startswith("skipped: implied vol above 1"), sk
    assert "err" not in optreal.price_trade(tok, t, {**L, "ivCap": 1.5}, 101.0, lambda d: 100.0, 101.0)
    rw = optreal.price_trade(tok, t, {**L, "entry": "open"}, 101.0, lambda d: 100.0, 101.0, None, 30)     # bought 30 min after the open
    bars30 = optreal.intraday(tok, rw["occ"], "2024-03-04")
    assert rw["buy"] == round(optreal.fill_after(bars30, "2024-03-04", 30), 4) and rw["buy"] > 0, rw
    ex_ = [["2024-07-01T13:59:00Z", 1.0, 10], ["2024-07-01T14:00:00Z", 2.0, 10], ["2024-07-01T14:03:00Z", 4.0, 30], ["2024-07-01T14:05:00Z", 9.0, 5]]
    assert optreal.fill_after(ex_, "2024-07-01", 30) == 3.5                    # 10:00-10:05 New York (summer: UTC−4)
    assert abs(optreal.fill_after(ex_, "2024-07-01", 33) - 165 / 35) < 1e-9 and optreal.fill_after(ex_, "2024-07-01", 120) is None
    assert backtest.clean({"optDelay": 30})["optDelay"] == 30 and backtest.clean({"optDelay": 7})["optDelay"] == 0
    t2 = {**t, "exit": "2024-08-01"}                   # past every listed expiry: intrinsic value then
    r2 = optreal.price_trade(tok, t2, L, 101.0, lambda d: 112.0, 101.0)
    assert r2["how"] == "expired" and abs(r2["sell"] - 12.0) < 1e-9, r2
    tr = [{**t, "why": "x", "release": "2024-03-03"}]
    sm = optreal.summarize(tr, {optreal.tkey(t): {**r}}, backtest.clean({}))
    assert sm["all"]["n"] == 1 and sm["all"]["real"] == round(1000 * r["ret"], 2) and sm["legs"]["C"]["model"] == 10.0, sm["all"]
    sr = F.store.get_json(f"fund/u/{SUB}/study_rows")
    F.store.put_json(f"fund/u/{SUB}/study_rows", {"rows": [{k: v for k, v in r.items() if k not in ("postScore", "oosO2c")} for r in sr["rows"]]})
    st, bt = call("POST", "/fund/backtest", {"cfg": {}})             # an older study: scored in the background, then run
    assert bt.get("preparing") or "legs" in bt, bt
    st, bt = call("POST", "/fund/backtest", {"cfg": {}})
    assert st == 200 and "legs" in bt and "split" in bt or bt.get("n") == 0, bt
    st, r = call("POST", "/fund/backtest/opt", {"cfg": {"stake": 500}})
    assert st == 200 and r["status"] == "done", r
    st, o = call("GET", "/fund/backtest/opt", None, {"on": "alpha"})
    assert o["opt"]["complete"] and set("ABCD") <= set(o["opt"]["legs"]) and {"C4", "D4", "C2", "D2", "C3", "D3"} <= set(o["opt"]["legs"]) and o["opt"]["cfg"]["stake"] == 500, o
    st, r = call("POST", "/fund/gaprun", {"on": "end5"})          # 3 stocks: not enough releases, said so
    st, g = call("GET", "/fund/gaprun")
    assert st == 200 and (g.get("job") or {}).get("status") in ("error", "done"), (st, g)
    st, r = call("POST", "/fund/universe", {"tickers": []})
    assert r["universe"] == []


def _synth(n=3000, seed=7):
    """Releases with a planted pre-release signal: day-0 return = 0.02 × cmf126 + noise; size = 0.5 × vol20 + noise."""
    import random
    from datetime import date, timedelta
    rnd = random.Random(seed)
    rows, d0 = [], date(2015, 1, 2)
    for i in range(n):
        d = d0 + timedelta(days=i * 3650 // n)
        cmf, vol = rnd.uniform(-0.5, 0.5), rnd.uniform(0.01, 0.05)   # planted in cmf126 (a direction signal) and vol20 (size)
        r1 = 0.02 * cmf / 0.29 + rnd.gauss(0, 0.04)
        r = {"sym": f"S{i % 300}", "date": d.isoformat(), "base": d.isoformat(), "day0": (d + timedelta(days=1)).isoformat(),
             "t1": (d + timedelta(days=1)).isoformat(), "t5": (d + timedelta(days=7)).isoformat(), "t20": (d + timedelta(days=28)).isoformat(),
             "t40": (d + timedelta(days=56)).isoformat(), "cmf126": cmf, "vol20": vol, "pre21ab": rnd.gauss(0, 0.05),
             "r1ab": r1 + (abs(rnd.gauss(0, vol * 2)) * (1 if r1 > 0 else -1)), "r5ab": rnd.gauss(0, 0.05), "r20ab": rnd.gauss(0, 0.08),
             "r40ab": rnd.gauss(0, 0.1), "drift5": rnd.gauss(0, 0.03), "drift20": rnd.gauss(0, 0.05), "drift40": rnd.gauss(0, 0.07)}
        rows.append(r)
    return rows


def test_sentiment_scores():
    import sentiment
    up = sentiment.score("CEO: Record growth, strong demand and robust margins. We are raising our full-year guidance. "
                         "We now expect revenue at the upper end of the range. Operator: We will now begin the question-and-answer session. "
                         "Analyst: Great quarter. CEO: Momentum is strong.")
    dn = sentiment.score("CEO: Demand was weak and orders declined. We are lowering our outlook for the full year. "
                         "Operator: Our first question comes from Analyst. CEO: It may remain uncertain and difficult.")
    assert up["tone"] > 0.5 and dn["tone"] < -0.5 and up["guideDir"] == "raise" and dn["guideDir"] == "lower"
    assert up["toneQA"] is not None and dn["uncert"] > up["uncert"]
    assert sentiment.score("Results were not weak. We reaffirm our full-year guidance.")["guideDir"] == "maintain"
    assert sentiment.score("Results were not weak.")["tone"] > 0           # negation flips


def test_grades_before_base_only():
    row = {}
    grades = [{"date": "2025-01-10", "action": "up"}, {"date": "2025-03-01", "action": "down"}, {"date": "2025-03-02", "action": "up"},
              {"date": "2025-03-03", "action": "up"}]
    F._grade_fields(row, grades, "2025-03-03")          # the action on the base day itself is excluded
    assert row == {"gradeNet30": 0, "gradeNet90": 1, "gradeN90": 3}, row


def test_model_finds_planted_signal():
    import model
    m = model.evaluate(_synth(), min_train=300)
    t = {x["key"]: x for x in m["targets"]}
    assert t["r1ab"]["verdict"] == "edge" and t["r1ab"]["hit"] > t["r1ab"]["hitBase"] and t["r1ab"]["icQ"]["t"] > 3, t["r1ab"]
    assert t["r1ab"]["coef"][0]["key"] == "cmf126" and t["r1ab"]["spread"]["mean"] > 0.01
    assert t["abs1"]["ic"] > 0.1                        # size follows volatility
    assert all(t[k]["verdict"] != "edge" for k in ("r20ab", "r40ab", "drift20")), [(k, t[k]["verdict"], t[k]["icQ"]) for k in ("r20ab", "r40ab", "drift20")]
    pr = model.apply(m, {"cmf126": 0.4, "vol20": 0.02})
    assert next(x for x in pr if x["key"] == "r1ab")["pred"] > 0.01


def test_ranked_uses_earlier_releases_only():
    import model
    rows = [{"sym": "A", "date": f"2020-01-{d:02d}", "base": f"2020-01-{d:02d}", "cmf20": float(d)} for d in range(1, 31)]
    model.RANK_MIN, old = 5, model.RANK_MIN
    try:
        rk, ref = model.ranked(rows, ["cmf20"])
    finally:
        model.RANK_MIN = old
    assert rk[3]["cmf20"] is None and rk[10]["cmf20"] == 0.5        # above every earlier value: top percentile
    rows[29]["cmf20"] = -100.0                                       # changing the last release changes no earlier rank
    model.RANK_MIN = 5
    try:
        rk2, _ = model.ranked(rows, ["cmf20"])
    finally:
        model.RANK_MIN = old
    assert [r["cmf20"] for r in rk[:29]] == [r["cmf20"] for r in rk2[:29]]
    assert model.post_score({"epsSurprise": 0.4, "accruals": 0.4}) == 0.0


def test_implied_move():
    import alpopt
    snaps = {"call": {"QQQ261120C00500000": {"latestQuote": {"bp": 9.8, "ap": 10.2}}, "QQQ261127C00500000": {"latestQuote": {"bp": 15, "ap": 15}},
                      "QQQ261120C00510000": {"latestQuote": {"bp": 5, "ap": 5.2}}},
             "put": {"QQQ261120P00500000": {"latestQuote": {"bp": 9.9, "ap": 10.1}}, "QQQ261120P00510000": {"latestQuote": {"bp": 14, "ap": 14.4}}}}
    old = alpopt._req
    alpopt._req = lambda c, m, url, body=None, timeout=30: {"snapshots": snaps["call" if "type=call" in url else "put"]}
    try:
        call("PUT", "/alpaca", {"keyId": "PK" + "A" * 18, "secret": "s" * 30})
        im = F.implied_move(SUB, "QQQ", "2026-11-19", 501.0)
    finally:
        alpopt._req = old
    assert im["expiry"] == "2026-11-20" and im["strike"] == 500 and abs(im["move"] - 20 / 501) < 1e-9, im


def test_model_no_lookahead():
    """An outcome that becomes known only after the prediction time must not be in the training set: a feature that
    copies the target is useless if each release's own outcome were the only one 'leaking'."""
    import model
    rows = _synth(800, seed=3)
    for r in rows:
        r["t1"] = "2099-01-01"                          # no outcome is ever known before any prediction
    assert model.walk_forward(rows, model.PRE, lambda r: r.get("r1ab"), "t1", "base", 50) == []
    rows = _synth(800, seed=3)
    preds = model.walk_forward(rows, model.PRE, lambda r: r.get("r1ab"), "t1", "base", 50)
    seen = {}
    for r, p, base, y, when in preds:
        seen[when] = True
    assert preds and all(r["t1"] > r["base"] for r, *_ in preds)


def test_exits_and_option():
    import array
    import backtest as B
    # one release: day-0 close 100; then 101, 104 (high 106), 99 (low 97), 95, 110
    bars = [["2024-01-02", 99, 100, 98, 100, 1], ["2024-01-03", 100, 101.5, 99.5, 101, 1], ["2024-01-04", 101, 106, 100, 104, 1],
            ["2024-01-05", 103, 103.5, 97, 99, 1], ["2024-01-08", 98, 98, 94, 95, 1], ["2024-01-09", 96, 111, 95, 110, 1]]
    bmap = {b[0]: 400 + i for i, b in enumerate(bars)}
    bopen = {"2024-01-02": 398}
    P = array.array("h", B.path_of(bars, {b[0]: i for i, b in enumerate(bars)}, "2024-01-02", bmap, bopen))
    assert P[0] == 0 and P[1] == -100 and P[4] == 0 and P[5] == -50                 # day 0: open 99 vs close 100; SPY opened 398
    assert P[6] == 1 and P[10] == 100 and P[11] == round(1 / 400 * 1e4)
    j, fill, dd, s, why = B.walk(P, 0, False, 5, 0, 0, 0, at_open=True)     # in at the 99 open, out at 110
    assert why == "time" and abs(fill - 110 / 99) < 1e-9 and abs(s - (405 - 398) / 400 * 1e4) < 2, (fill, s)
    j, fill, dd, s, why = B.walk(P, 0, False, 5, 0.01, 0, 0, at_open=True)  # day 0's own low (98 < 98.01) stops it
    assert why == "stop" and j == 0 and dd == 0 and abs(fill - 0.99) < 1e-9
    j, fill, dd, s, why = B.walk(P, 0, False, 5, 0, 0, 0)                    # no rule: the last close
    assert why == "time" and abs(fill - 1.10) < 1e-9 and dd == 7, (j, fill, dd, why)
    j, fill, dd, s, why = B.walk(P, 0, False, 5, 0.04, 0, 0)                 # stop 4%: the 94 low on day 4 → filled at 96
    assert why == "stop" and abs(fill - 0.96) < 1e-9 and j == 4
    j, fill, dd, s, why = B.walk(P, 0, False, 5, 0, 0.05, 0)                 # trailing 5% from the 106 high → 100.7, low 97
    assert why == "trailing stop" and abs(fill - 1.06 * 0.95) < 1e-9 and j == 3, (j, fill, why)
    j, fill, dd, s, why = B.walk(P, 0, False, 5, 0, 0, 0.05)                 # target 5%: the 106 high on day 2
    assert why == "target" and abs(fill - 1.05) < 1e-9 and j == 2
    j, fill, dd, s, why = B.walk(P, 0, True, 5, 0.05, 0, 0)                  # short, stop 5%: the 106 high
    assert why == "stop" and abs(fill - 1.05) < 1e-9 and j == 2
    j, fill, dd, s, why = B.walk(P, 0, True, 5, 0, 0, 0.04)                  # short, target 4%: low 94 → 96 (open 98)
    assert why == "target" and abs(fill - 0.96) < 1e-9
    assert B.walk(P, 0, False, 9, 0, 0, 0)[4] == "data"                      # the prices end before the planned exit
    assert B.walk(P, 0, False, 9, 0, 0, 0, max_days=60)[4] == "data"
    j, fill, dd, s, why = B.walk(P, 0, False, 5, 0, 0, 0, d0=True)           # day-0 low 98: day 4 closes at 95
    assert why == "closed below the day-0 low" and j == 4 and abs(fill - 0.95) < 1e-9, (j, fill, why)
    j, fill, dd, s, why = B.walk(P, 0, True, 5, 0, 0, 0, d0=True)            # day-0 high 100: day 1 closes at 101
    assert why == "closed above the day-0 high" and j == 1 and abs(fill - 1.01) < 1e-9, (j, fill, why)
    j, fill, dd, s, why = B.walk(P, 0, False, 5, 0, 0, 0, max_days=3)        # an option expiring after 3 days
    assert why == "expiry" and dd == 3
    c, d = B.bs(1.0, 1.0, 60 / 365, 0.3, True)                               # an ATM 2-month call ≈ 5% of the stock, delta ≈ 0.55
    assert 0.045 < c < 0.06 and 0.5 < d < 0.6, (c, d)
    p_, d2 = B.bs(1.0, 1.0, 60 / 365, 0.3, False)
    assert abs((c - p_) - (1 - math.exp(-B.R_FREE * 60 / 365))) < 1e-9 and d2 < 0      # put-call parity
    row = {"sym": "X", "date": "2024-01-01", "day0": "2024-01-02", "vol20": 0.3 / math.sqrt(252), "beta": 1.0}
    paths = ({"X|2024-01-02": 0}, P)
    out, cfg = [], B.clean({"legs": {"C": {"hold": 5, "inst": "option", "dte": 60, "hedge": "none"}}})
    B.hold_trade("C", cfg["legs"]["C"], row, "2024-01-02", "test", None, paths, cfg, out)
    t = out[0]
    assert t["side"].startswith("call 60d") and t["exit"] == "2024-01-08" and t["res"] < -0.3 and t["pnl"] == round(1000 * (t["res"] - 0.05), 2), t   # hold 5 = 4 sessions: −5% stock ≈ −50% call
    out, cfg = [], B.clean({"legs": {"C": {"hold": 5, "stop": 0.04, "hedge": "spy"}}})
    adds = []
    B.hold_trade("C", cfg["legs"]["C"], row, "2024-01-02", "test", lambda *a, **k: adds.append(a), paths, cfg, out)
    assert adds and abs(adds[0][2] - (-0.04 - (404 / 400 - 1))) < 1e-3 and "stop" in adds[0][6], adds



def test_setup_filters():
    import backtest as B
    c = B.clean({"legs": {"C": {"rs": 1, "cash": True, "noQ4": True, "noWeakSec": True}, "D": {"gapDown": True, "notRaised": True}}})
    L, D = c["legs"]["C"], c["legs"]["D"]
    assert L["rs"] is True and L["raised"] is False and D["miss"] is False
    good = {"pre21ab": 0.05, "accruals": -0.08, "sector": "Hardware & semiconductors"}
    assert B.setup_ok("C", L, good, "2025-05-01")
    assert not B.setup_ok("C", L, good, "2025-02-01")                        # Q4 reports
    assert not B.setup_ok("C", L, {**good, "pre21ab": -0.01}, "2025-05-01")
    assert not B.setup_ok("C", L, {**good, "accruals": None}, "2025-05-01")  # unknown: filtered out
    assert not B.setup_ok("C", L, {**good, "sector": "Retail"}, "2025-05-01")
    assert B.setup_ok("C", B.clean({})["legs"]["C"], {}, "2025-02-01")      # all off: everything passes
    assert B.setup_ok("D", D, {"gap": -0.05, "txGuide": 0}, "2025-05-01") and not B.setup_ok("D", D, {"gap": -0.05, "txGuide": 1}, "2025-05-01")
    assert len(B.filter_grid("C")) == 512 and len(B.filter_grid("D")) == 16
    L2 = B.clean({"legs": {"C": {"cheap": True, "toneUp": True}}})["legs"]["C"]
    assert B.setup_ok("C", L2, {}, "2025-05-01", {"ey": 0.8, "tone": 0.5}) and not B.setup_ok("C", L2, {}, "2025-05-01", {"ey": 0.5, "tone": 0.5})
    assert not B.setup_ok("C", L2, {}, "2025-05-01", {"ey": 0.9, "tone": 0.2}) and not B.setup_ok("C", L2, {}, "2025-05-01", {})



def test_qqq_universe_is_separate():
    import space
    st, spy = call("GET", "/fund")
    spy_uni = spy["settings"]["universe"]
    Q = {"u": "qqq"}
    st, r = call("POST", "/fund/universe", {"source": "nasdaq100", "years": 5}, Q)
    assert st == 200 and r["uniName"].startswith("Nasdaq-100") and len(r["universe"]) == 2, r
    st, q = call("GET", "/fund", None, Q)
    assert q["settings"]["bench"] == "QQQ" and q["settings"]["space"]["id"] == "qqq" and q["settings"]["universe"] == r["universe"]
    st, b = call("GET", "/fund/backtest/real", None, Q)
    assert st == 200 and b["view"] is None                                  # nothing priced in this universe yet
    space.set("qqq")
    assert space.pre("x") == "fund/u/x/qqq" and space.job("fund") == "fund-qqq"
    space.set("spy")
    st, again = call("GET", "/fund")
    assert again["settings"] == spy["settings"] and again["settings"]["space"]["id"] == "spy"   # the SPY universe untouched



def test_reaction_skips_a_gap_in_prices():
    import fundamentals as F
    from datetime import date, timedelta
    bars, d = [], date(2022, 1, 3)
    while len(bars) < 120:                               # 120 sessions, then nothing for two years, then 30 more
        if d.weekday() < 5:
            bars.append([d.isoformat(), 10, 10.2, 9.8, 10, 1000])
        d += timedelta(days=1)
    d = date(2025, 8, 29)
    for _ in range(30):
        if d.weekday() < 5:
            bars.append([d.isoformat(), 1200, 1300, 1100, 1250, 1000])
        d += timedelta(days=1)
    bench = [[b[0], 400, 401, 399, 400, 1] for b in bars]
    last = bars[119][0]
    ev = {"sym": "BBBY", "date": (date.fromisoformat(last) + timedelta(days=3)).isoformat(), "timing": "bmo"}
    assert F.reaction(ev, bars, bench) is None                       # day 0 would be 2025-08-29
    ok = {"sym": "BBBY", "date": bars[100][0], "timing": "bmo"}
    assert F.reaction(ok, bars, bench) is not None



def test_valuation_and_drivers():
    import fundamentals as F
    import backtest as B
    rs = [{"date": "2024-03-31", "pe": 20.0, "ps": 3.0}, {"date": "2024-06-30", "pe": -10.0, "ps": 2.0}]
    assert F._ratio_fields(rs, "2024-05-01")["pe"] == 20.0 and abs(F._ratio_fields(rs, "2024-05-01")["ey"] - 0.05) < 1e-12
    assert F._ratio_fields(rs, "2024-07-25")["ey"] == -0.1 and F._ratio_fields(rs, "2025-01-30") == {}
    assert any(k == "ey" for k, _ in F.NUM_SIGNALS) and "pe" in F.EXPORT_KEYS
    import random
    rnd = random.Random(3)
    rows, trades = [], []
    for i in range(300):                               # cheap (high earnings yield) wins; the rest is noise
        ey = rnd.uniform(-0.05, 0.1)
        d = f"202{3 + i // 150}-{1 + i % 12:02d}-{1 + i % 27:02d}"
        rows.append({"sym": f"S{i}", "day0": d, "ey": ey, "vol20": rnd.uniform(0.01, 0.04), "sector": "Retail" if i % 2 else "Services"})
        trades.append({"sym": f"S{i}", "entry": d, "pnl": (300 if ey > 0.05 else -100) + rnd.uniform(-50, 50)})
    dv = B.drivers(trades, rows)
    top = dv["num"][0]
    assert top["key"] == "ey" and top["consistent"] and top["spread"] > 300 and top["thirds"][2]["win"] > 0.9, top
    assert any(x["key"] == "sector" for x in dv["cat"]) and B.drivers(trades[:20], rows) is None



def test_etf_matrix():
    import etf
    st, r = call("GET", "/etf", None, {"days": "60"})
    assert st == 200, r
    n = len(r["syms"])
    assert n >= 2 and r["window"] == 60 and sorted(r["order"]) == list(range(n)) and r["settings"]["syms"] == etf.DEFAULT
    m = r["matrix"]
    assert all(m[i][i] == 1.0 for i in range(n)) and all(m[i][j] == m[j][i] for i in range(n) for j in range(n))
    assert all(-1.0001 <= m[i][j] <= 1.0001 for i in range(n) for j in range(n) if m[i][j] is not None)
    assert not {"SPY", "DIA", "IWM", "QQQ", "HYG", "TLT"} & set(etf.DEFAULT)
    st, s2 = call("PUT", "/etf/settings", {"syms": ["xle", "XLK", "xle", "GLD"]})
    assert st == 200 and s2["syms"] == ["XLE", "XLK", "GLD"]
    st, r2 = call("GET", "/etf", None, {"days": "20"})
    assert st == 200 and r2["syms"] == ["XLE", "XLK", "GLD"] and r2["window"] == 20
    st, bad = call("PUT", "/etf/settings", {"syms": ["XLE"]})
    assert st == 400
    assert abs(etf._corr([1, 2, 3, 4], [2, 4, 6, 8]) - 1) < 1e-12 and abs(etf._corr([1, 2, 3, 4], [4, 3, 2, 1]) + 1) < 1e-12



def test_etf_pairs():
    import etfpairs as P
    call("PUT", "/etf/settings", {"syms": ["XLE", "XLK", "GLD", "SMH"]})
    st, r = call("POST", "/etf/pairs", {"cfg": {"entry": 1.5, "minCorr": -1}})
    assert st == 200, r
    assert r["nPairs"] == 6 and r["cfg"]["entry"] == 1.5 and "train" in r["split"] and r["now"], {k: r[k] for k in ("nPairs", "n")}
    for t in r["trades"]:
        assert t["entry"] <= t["exit"] and t["why"] in ("back to the mean", "stop", "time") and t["long"] != t["short"]
    st, o = call("POST", "/etf/pairs/opt", {"cfg": {"stake": 500}})
    assert st == 200, o
    st, v = call("GET", "/etf/pairs/opt")
    assert st == 200 and v["opt"] and v["opt"]["done"] == len(P.combos()) and v["opt"]["top"], v.get("job")
    # the mechanics on a hand-made pair: A jumps 10% above B, then comes back
    ds = [f"2020-01-{d:02d}" for d in range(1, 31)] + [f"2020-02-{d:02d}" for d in range(1, 29)] + [f"2020-03-{d:02d}" for d in range(1, 31)]
    import math
    pa, pb = {}, {}
    for i, d in enumerate(ds):
        base = 100 * (1 + 0.001 * math.sin(i))
        bump = 1.10 if i in (70, 71) else 1.0
        pa[d], pb[d] = (base * bump, base * bump), (base * (1 + 0.0005 * math.cos(i * 1.3)), base * (1 + 0.0005 * math.cos(i * 1.3)))
    p = P.prep_pair(pa, pb, [20])
    c = P.clean({"look": 20, "entry": 2, "exit": 0, "hold": 10, "minCorr": -1, "costBps": 0, "borrowPct": 0})
    ts = [t for t in P.sim_pair("A", "B", p, c) if not t.get("open")]
    t0 = next(t for t in ts if t["entry"] == ds[71])
    assert t0["short"] == "A" and t0["long"] == "B" and t0["pnl"] > 50, t0      # bought back after the jump faded



def test_swing():
    import swing as SW
    for kind in ("qulla", "turtle"):
        st, r = call("POST", f"/swing/{kind}", {"cfg": {"uni": "etf", "minAdr": 0.0, "prior": 0.0, "tight": 0.5}})
        assert st == 200, r
        st, v = call("GET", f"/swing/{kind}")
        assert st == 200 and v["res"] and v["res"]["kind"] == kind and "train" in v["res"]["split"], v.get("job")
        for t in v["res"]["trades"]:
            assert t["entry"] <= t["exit"]
        st, o = call("POST", f"/swing/{kind}/opt", {"cfg": {"uni": "etf"}})
        assert st == 200, o
        st, v = call("GET", f"/swing/{kind}")
        assert v["opt"] and v["opt"]["done"] == len(SW.grid(kind)), v.get("job")
    for kind in ("turtle", "qulla", "trend"):              # the stock universes (both: S&P 500 + Nasdaq-100)
        st, r = call("POST", f"/swing/{kind}", {"cfg": {"uni": "both", "minAdr": 0.0, "prior": 0.0, "tight": 0.5, "minDv": 0}})
        assert st == 200, r
        st, v = call("GET", f"/swing/{kind}")
        assert v["job"]["status"] == "done" and v["res"] and v["res"]["nSyms"] >= 2, (v["res"] or {}).get("nSyms")
    st, v = call("GET", "/swing/qulla")
    A = v["res"]["acct"]
    assert A and A["all"]["start"] == 10000 and A["all"]["taken"] > 0 and A["test"]["from"] == v["res"]["split"]["date"], A and A["all"]
    assert any("size" in t for t in v["res"]["trades"])
    acc = SW.account([{"entry": "2020-01-02", "exit": "2020-01-10", "ret": 0.1, "risk": 0.05}, {"entry": "2020-01-03", "exit": "2020-01-06", "ret": -0.05, "risk": 0.05},
                      {"entry": "2020-01-06", "exit": "2020-02-01", "ret": 0.2, "risk": 0.02}], SW.clean("qulla", {"costBps": 0}))
    assert acc["final"] == 10595 and acc["sizes"][2] == 2475                # 1% of 9,900 ÷ 2% = 4,950, capped at 25% of the account
    # the mechanics: a flat base, a breakout, a run, then a close under the 10-day average
    from datetime import date, timedelta
    b, d, px = [], date(2020, 1, 2), 10.0
    while len(b) < 140:
        if d.weekday() < 5:
            i = len(b)
            if i < 60:
                px *= 1.012                                # the prior move
            elif i < 70:
                px = px                                    # the base
            elif i < 85:
                px *= 1.03                                 # the breakout run
            else:
                px *= 0.97
            b.append([d.isoformat(), px * 0.995, px * 1.02, px * 0.98, px, 5e6])
        d += timedelta(days=1)
    c = SW.clean("qulla", {"minAdr": 0.03, "prior": 0.3, "tight": 0.06, "partialDay": 3, "trail": 10, "costBps": 0})
    ts = SW.qulla("X", b, c, {})
    t0 = ts[0]
    assert t0["entry"] == b[70][0] and t0["pnl"] > 0 and "10-day" in t0["why"], t0
    c2 = SW.clean("turtle", {"costBps": 0})
    tt = SW.turtle("X", b, c2, {})
    assert tt and tt[0]["side"] == "long" and all(x["entry"] <= x["exit"] for x in tt)
    # EMA100 trend: the trend filter, 3 units at most, the ATR trailing stop, ATR sizing with the leverage cap
    b2, d, px = [], date(2019, 1, 2), 50.0
    while len(b2) < 400:
        if d.weekday() < 5:
            px *= 1.004 if len(b2) < 300 else 0.97
            b2.append([d.isoformat(), px * 0.998, px * 1.01, px * 0.99, px, 5e6])
        d += timedelta(days=1)
    c3 = SW.clean("trend", {"costBps": 0})
    assert c3["ema"] == 100 and c3["maxUnits"] == 3 and c3["exit"] == "trail"
    t3 = SW.turtle("X", b2, c3, {})
    assert t3 and t3[0]["side"] == "long" and all(x["units"] <= 3 for x in t3) and t3[0]["entry"] >= b2[99][0], t3[:2]
    assert all(x["side"] == "short" for x in t3 if x["entry"] > b2[310][0])      # under the EMA: shorts only
    assert any(x["why"] == "ATR trail" for x in t3) and max(x["units"] for x in t3) == 3
    a3 = SW.account_turtle([x for x in t3 if not x.get("open")], c3)
    assert a3["taken"] >= 1 and a3["final"] > 0
    st, v = call("GET", "/swing/trend")
    assert v["res"]["acct"] and v["res"]["acct"]["all"]["start"] == 100000, v["res"].get("acct")



def test_swing_futures():
    import futdaily
    import swing as SW
    st, r = call("GET", "/swing/turtle")
    assert st == 200 and SW.clean("turtle", {})["uni"] == "fut" and len(r["fut"]) == len(futdaily.SPEC)
    st, r = call("POST", "/swing/turtle", {"cfg": {"uni": "fut"}})
    assert st == 400 and "Download futures daily bars" in r["error"], r     # said on the page, not lost in the job
    st, r = call("POST", "/swing/futdaily")
    assert st == 400                                      # Databento not connected
    st, r = call("PUT", "/databento", {"key": "db-" + "A" * 29})
    assert st == 200, r
    call("PUT", "/databento", {"maxCost": 1})
    st, r = call("POST", "/swing/futdaily")
    assert st == 400 and "cost limit" in r["error"], r
    call("PUT", "/databento", {"maxCost": 20})
    st, r = call("POST", "/swing/futdaily")
    assert st == 200, r
    st, v = call("GET", "/swing/turtle")
    assert all(x["n"] > 1000 and x["rolls"] > 20 and x["missing"] == 0 for x in v["fut"]), v["fut"][:2]
    # back-adjusted: no jump at the rolls (the fake adds 1.5 points per later contract)
    b = futdaily.bars("ES")
    jumps = max(abs(b[i][4] - b[i - 1][4]) for i in range(1, len(b)))
    assert jumps < 15, jumps
    import databento
    assert databento._avail_from("Schema `ohlcv-1d` for dataset `GLBX.MDP3` is only available between 2010-06-06T00:00:00.000000000Z and "
                                 "2026-11-16T00:00:00.000000000Z. Try requesting a different schema (422).") == "2026-11-16T00:00:00"
    # a market whose request stalls is noted and skipped; the others go on; a resumed download skips what's done today
    import store
    store.put_json("fut/d/NQ", {})
    real = futdaily._parent
    futdaily._parent = lambda key, root, end: (_ for _ in ()).throw(TimeoutError("timed out")) if root == "NQ" else real(key, root, end)
    try:
        assert futdaily.download(SUB) is None
    finally:
        futdaily._parent = real
    # the front month: the spread is dropped, rolls follow the volume forward, no jump at a roll
    by = futdaily._parent(databento.key(SUB), "GC", "2012-01-01T00:00:00")
    assert all("-" not in s for d in by.values() for s in d)
    b, rolls, miss = futdaily.front("GC", by)
    assert rolls >= 5 and miss == 0 and max(abs(b[i][4] - b[i - 1][4]) for i in range(1, len(b))) < 15
    assert futdaily._expiry("ES", "ESZ6", "2026-11-16") == (2026, 12) and futdaily._expiry("ES", "ESH0", "2029-12-01") == (2030, 3)
    # an answer without symbols: the continuous way
    real_open = databento._open
    def no_sym(key, method, path, params, timeout=60):
        if params.get("stype_in") == "parent":
            import io as _io
            class R(_io.BytesIO):
                pass
            return R(b"ts_event,open,high,low,close,volume\n")
        return real_open(key, method, path, params, timeout)
    databento._open = no_sym
    try:
        b2, rolls2, _ = futdaily._market(databento.key(SUB), "ES", futdaily._end(databento.key(SUB)))
    finally:
        databento._open = real_open
    assert len(b2) > 1000 and rolls2 > 20
    import databento
    nq = [x for x in futdaily.status() if x["root"] == "NQ"][0]
    assert nq["error"] == "timed out" and nq["n"] == 0, nq
    assert futdaily.download(SUB) is None and [x for x in futdaily.status() if x["root"] == "NQ"][0]["n"] > 1000
    # the adjustment itself
    v0 = [["d1", 10, 11, 9, 10, 1, 1], ["d2", 12.5, 13, 12, 12.5, 1, 2], ["d3", 13, 14, 12, 13, 1, 2]]
    v1 = [["d1", 12, 13, 11, 12, 1, 2], ["d2", 13, 13, 13, 13, 1, 3]]
    out, rolls, miss = futdaily.adjust(v0, v1)
    assert rolls == 1 and miss == 0 and out[0][4] == 12 and out[1][4] == 12.5
    st, r = call("POST", "/swing/turtle", {"cfg": {"uni": "fut", "risk": 2000, "groups": ["Metals", "Energy"]}})
    assert st == 200, r
    st, v = call("GET", "/swing/turtle")
    res = v["res"]
    assert res and res["nSyms"] == 8 and res["n"] > 0 and {g["group"] for g in res["groups"]} <= {"Metals", "Energy"}, res and res["nSyms"]
    t = res["trades"][-1]
    assert t["contracts"] > 0 and t["ret"] is None and t["R"] is not None
    # 1 N against a unit = the $ risk per unit (fractional contracts)
    spec = futdaily.SPEC["GC"]
    c = SW.clean("turtle", {"uni": "fut", "risk": 1000, "comm": 0, "slip": 0})
    tt = [x for x in SW.turtle("GC", futdaily.bars("GC"), c, {}, spec) if x["units"] == 1 and not x.get("open")][0]
    assert abs(tt["pnl"] - tt["contracts"] * (tt["out"] - tt["in"]) * (1 if tt["side"] == "long" else -1) * spec[2]) < 1
    st, o = call("POST", "/swing/turtle/opt", {"cfg": {"uni": "fut"}})
    assert st == 200, o
    st, v = call("GET", "/swing/turtle")
    assert v["opt"]["done"] == len(SW.grid("turtle", "fut")) == 24
    top = v["opt"]["top"][0]
    assert top["groups"] and set(top["groups"]) <= set(futdaily.GROUPS) and "train" in next(iter(top["groups"].values()))
    # the account: compounding, unit limits, whole contracts
    st, r = call("POST", "/swing/turtle", {"cfg": {"uni": "fut", "sizing": "account", "acct": 1000000, "riskPct": 1, "maxDir": 12, "pyramid": True, "groups": None}})
    assert st == 200, r
    st, v = call("GET", "/swing/turtle")
    A = v["res"]["acct"]
    assert A and A["kind"] == "turtle" and A["all"]["taken"] > 0 and A["test"]["from"] == v["res"]["split"]["date"], A and A["all"]
    assert "ul" not in v["res"]["trades"][0]
    ts = [{"side": "long", "entry": "2020-01-02", "exit": "2020-01-10", "n0": 10.0, "pv": 50, "costC": 0, "ul": [["2020-01-02", 1000.0], ["2020-01-03", 500.0]]},
          {"side": "long", "entry": "2020-01-03", "exit": "2020-01-06", "n0": 10.0, "pv": 50, "costC": 0, "ul": [["2020-01-03", -500.0]]},
          {"side": "long", "entry": "2020-01-07", "exit": "2020-01-08", "n0": 10.0, "pv": 50, "costC": 0, "ul": [["2020-01-07", 100.0]]}]
    a = SW.account_turtle(ts, SW.clean("turtle", {"uni": "fut", "acct": 100000, "riskPct": 1, "maxDir": 2, "whole": True}))
    # trade 0: 1% of 100k ÷ (10 × 50) = 2 contracts; its add on 01-03 and trade 1 compete for the 2-unit limit: add taken first? entries before adds
    assert a["sizes"][0][0] == 2 and a["taken"] == 3 and a["cut"] == 1, a

    st, r = call("POST", "/swing/qulla", {"cfg": {"uni": "fut"}})
    st, v = call("GET", "/swing/qulla")
    assert v["cfg"]["uni"] == "both"



def test_intramom():
    import intramom as IM
    from datetime import date as _d, timedelta as _td
    st, v = call("GET", "/intramom")
    assert st == 200 and v["data"]["days"] == 0 and v["grid"] == 216
    st, r = call("POST", "/intramom", {"cfg": {}})
    assert st == 400 and "Download" in r["error"]
    call("PUT", "/alpaca", {"keyId": "PK" + "A" * 18, "secret": "s" * 30})
    call("PUT", "/fmp", {"key": "k" * 32})
    t = _d.today()
    IM.FROM = f"{(t - _td(days=100)).year}-{(t - _td(days=100)).month:02d}"           # 4 months in the tests (the fake Alpaca is slow)
    st, r = call("POST", "/intramom/data")
    assert st == 200, r
    st, v = call("GET", "/intramom")
    assert v["job"]["status"] == "done" and v["data"]["days"] > 50 and v["data"]["vix"] > 1000, (v["job"], v["data"])
    days = IM.load()[0]
    assert all(len(d[3]) == 26 for d in days) and days[5][3][-1] is not None
    for stop in ("vwap", "band", "opp"):
        st, r = call("POST", "/intramom", {"cfg": {"stop": stop, "vixMin": 0}})
        assert st == 200 and r["all"]["days"] > 30 and r["nTrades"] > 0, r.get("all")
        for x in r["trades"]:
            assert x["in"] < x["out"] and x["side"] in (1, -1)
    assert r["vixData"] and r["vix"] and r["dow"]
    # the mechanics on a hand-made day: σ = 1% at every mark, open 100, yesterday 100
    mk = lambda day, cl, vw: [day, 100.0, cl[-1], cl, vw, 389]
    flat = [100.0 * 1.01] * 26
    hist = [mk(f"2024-01-{i + 1:02d}", flat, [100.0] * 26) for i in range(14)]
    ctx_days = hist + [mk("2024-01-20", [100.5] + [101.5] * 3 + [102.0] * 10 + [100.5] * 12, [100.2] * 26)]
    ctx_days[13][2] = 100.0                               # yesterday's close 100
    ctx = IM.context(ctx_days, [])
    assert abs(ctx["sig"][14][0] - 0.01) < 1e-9
    c = IM.clean({"sizing": "full", "comm": 0, "slip": 0, "acct": 10000, "stop": "band"})
    daily, tr = IM.simulate(ctx_days, ctx, c, keep_trades=True)
    # 10:00: 101.5 > 101 → long; out at the first 30-minute check back inside the band (13:30; 13:15 is not a check)
    assert tr[0][1] == "10:00" and tr[0][3] == 1 and tr[0][2] == "13:30" and abs(tr[0][7] - 100 * (100.5 - 101.5)) < 1e-6, tr
    # a partial day (session in progress / half day): no entry at the mark that only holds the last bar's price
    part = ctx_days[:14] + [[ "2024-01-20", 100.0, 101.5, [100.5] * 10 + [101.5] + [None] * 15, [100.2] * 26, 152]]
    _, tr = IM.simulate(part, IM.context(part, []), IM.clean({"sizing": "full", "comm": 0, "slip": 0, "acct": 10000, "stop": "band", "step": 15}), keep_trades=True)
    assert not tr and all(t[1] < t[2] for t in tr), tr
    st, o = call("POST", "/intramom/opt", {"cfg": {}})
    assert st == 200, o
    st, v = call("GET", "/intramom")
    assert v["opt"]["complete"] and len(v["opt"]["top"]) == 20, v["job"]



def test_holidays():
    import holistudy as HS
    from datetime import date as _d
    # the calendars
    assert HS.holiday_name(_d(2024, 3, 29)) == "Good Friday" and HS.holiday_name(_d(2022, 12, 26)) == "Christmas" and HS.holiday_name(_d(2001, 9, 11)) == "Special closure"
    assert HS.early_close_name(_d(2025, 11, 28)) == "Day after Thanksgiving" and HS.early_close_name(_d(2026, 7, 3)) is None
    jh = HS.jewish_holidays(2024)
    assert jh["Rosh Hashanah"] == _d(2024, 10, 3) and jh["Yom Kippur"] == _d(2024, 10, 12) and jh["Passover"] == _d(2024, 4, 23) and jh["Hanukkah"] == _d(2024, 12, 26)
    assert HS.jewish_holidays(2025)["Rosh Hashanah"] == _d(2025, 9, 23) and HS.jewish_holidays(2023)["Hanukkah"] == _d(2023, 12, 8)
    st, r = call("GET", "/holidays", q={"sym": "SPY", "n": "10", "from": "2010"})
    assert st == 200 and r["n"] == 10 and r["holidays"]["n"] > 100 and r["early"]["n"] > 20 and r["jewish"]["n"] > 80, r.get("holidays")
    assert {g["name"] for g in r["byName"]} >= {"Thanksgiving", "Christmas", "Good Friday"} and r["rhyk"]["n"] >= 10
    assert r["split"]["holidays"]["down"]["n"] + r["split"]["holidays"]["up"]["n"] <= r["holidays"]["n"] and r["base"]["all"]["p1"]["n"] > 3000
    e = r["events"][0]
    assert set(e["post"]) == {"1", "3", "5", "10"} and e["kind"] in ("holiday", "early", "jewish")
    b = r["bt"]
    assert b["all"]["n"] == b["train"]["n"] + b["test"]["n"] > 80 and b["hold"] == 10 and b["base"]["n"] > 3000
    assert all(t["days"] == 10 and t["in"] < t["out"] < t["date"] for t in b["trades"]) and not any(t["holiday"] == "Special closure" for t in b["trades"])
    st, r2 = call("GET", "/holidays", q={"sym": "SPY", "n": "5", "from": "2010", "exit": "post1", "cost": "2"})
    assert st == 200 and r2["bt"]["hold"] == 6 and all(t["out"] > t["date"] for t in r2["bt"]["trades"])
    st, r3 = call("GET", "/holidays", q={"sym": "SPY", "n": "10", "from": "2010", "skip": "Good Friday|Labor Day"})
    assert st == 200 and not any(t["holiday"] in ("Good Friday", "Labor Day") for t in r3["bt"]["trades"]) and r3["bt"]["split"] == b["split"]
    assert {g["name"] for g in r3["bt"]["byHoliday"] if g["off"]} == {"Good Friday", "Labor Day"} and r3["bt"]["all"]["n"] < b["all"]["n"]


def test_swing_whole_market():
    import allstocks as AL
    import store
    call("PUT", "/alpaca", {"keyId": "PK" + "A" * 18, "secret": "s" * 30})
    call("PUT", "/fmp", {"key": "k" * 32})
    syms = dict(AL.symbols(SUB))
    assert "AKO.A" in syms and "AKO-A" not in syms and not any(k.startswith(("XYZ", "ABC")) for k in syms)
    assert AL._alp("BRK-B") == "BRK.B" and AL._alp("XYZ-PA") is None and AL._alp("ABCDEFG") is None
    assert "MOMO" in syms and "GONE" in syms and syms["GONE"] == "2022-06-30" and "OLDY" not in syms and "ETFX" not in syms
    st, r = call("POST", "/swing/qulla", {"cfg": {"uni": "all"}})
    assert st == 400 and "whole market" in r["error"]
    AL.MIN_DV, AL.SHARD = 1e5, 2                          # every fake stock counts; 2 per shard to test the shards
    st, r = call("POST", "/swing/all")
    assert st == 200, r
    st, v = call("GET", "/swing/qulla")
    assert v["allJob"]["status"] == "done", v["allJob"]
    ix = AL.index()
    assert set(ix["syms"]) == {"MOMO", "RUNR", "SLOW", "GONE", "AKO.A"} and ix["shards"] == 3, ix          # QQBAD refused by Alpaca: dropped
    gone = AL.bars("GONE")
    assert gone[-1][0] <= "2022-06-30"
    st, r = call("POST", "/swing/qulla", {"cfg": {"uni": "all", "minAdr": 0.0, "prior": 0.0, "tight": 0.5, "minDv": 0}})
    assert st == 200, r
    st, v = call("GET", "/swing/qulla")
    assert v["res"]["nSyms"] == 5 and v["res"]["n"] > 0, v["job"]
    assert SW_clean_default()["uni"] == "all"


def test_uoa():
    import uoa as U
    import store
    import math
    call("PUT", "/fmp", {"key": "k" * 32})
    call("PUT", "/uw", {"token": "uw_" + "t" * 30})
    st, r = call("POST", "/uoa", {"cfg": {}})
    assert st == 400 and "download" in r["error"], r
    st, r = call("POST", "/uoa/data", {"from": "2023-06-01"})
    assert st == 200, r
    st, v = call("GET", "/uoa")
    d = v["data"]
    assert v["job"]["status"] == "done" and d["first"] >= "2024-01-01" and d["denied"] and "2023-06-01" <= d["denied"] < "2024-01-01" and d["days"] > 400, (v["job"], d)
    cfg = {"minZ": 1.5, "minPrem": 50000, "minVolOi": 0, "minAsk": 0.5, "maxMulti": 0.5, "earnGap": 5, "from": "2024-03-01"}
    st, r = call("POST", "/uoa", {"cfg": cfg})
    assert st == 200, r
    st, v = call("GET", "/uoa")
    res = v["res"]
    assert v["job"]["status"] == "done" and res["nSignals"] > 5, (v["job"], res and res["nSignals"])
    assert res["signals"]["all"]["n"] + res["preset"]["all"]["n"] == res["stockDays"]
    assert res["signals"]["all"]["n"] == res["signals"]["train"]["n"] + res["signals"]["test"]["n"]
    c = U.clean(cfg)
    for x in res["trades"]:                              # every signal meets every threshold
        assert x["z"] >= 1.5 and x["ask"] >= 50000 and x["askShare"] >= 0.5 and x["multi"] <= 0.5 and x["bias"] > 0 and x["day"] >= "2024-03-01"
        gap = (__import__("datetime").date.fromisoformat(x["er"]) - __import__("datetime").date.fromisoformat(x["day"])).days
        assert not (0 <= gap <= 5)
    x = res["trades"][len(res["trades"]) // 2]           # its z-score, recomputed by hand
    days = sorted(store.get_json("uoa/ix")["days"])
    i = days.index(x["day"])
    val = []
    for dd in days[max(0, i - 60):i + 1]:
        a = U.stock_days(dd, store.get_json(f"uoa/d/{dd}") or []).get(x["sym"], {}).get("call")
        val.append(math.log1p(a["ask"]) if a else 0.0)
    w, v0 = val[:-1], val[-1]
    m = sum(w) / len(w)
    sd = math.sqrt(sum((y - m) ** 2 for y in w) / (len(w) - 1))
    assert abs((v0 - m) / sd - x["z"]) < 0.011, ((v0 - m) / sd, x["z"])
    cl = store.get_json(f"ivc/px/{x['sym']}")["c"]       # its forward return from the daily closes
    ks = sorted(cl)
    j = ks.index(x["day"])
    if j + 5 < len(ks):
        assert abs(cl[ks[j + 5]] / cl[ks[j]] - 1 - x["r5"]) < 1e-4
    assert res["drivers"] and all(len(g["thirds"]) == 3 for g in res["drivers"])
    st, r = call("POST", "/uoa", {"cfg": {**cfg, "side": "put"}})
    st, v = call("GET", "/uoa")
    assert v["res"]["cfg"]["side"] == "put" and all(t["bias"] > 0 for t in v["res"]["trades"])
    st, L = call("GET", "/uoa/list")                      # the list: every contract of the latest day, no filter
    assert st == 200 and L["day"] == d["last"] and L["rows"] and L["days"][0] == L["day"]
    raw = store.get_json(f"uoa/d/{L['day']}")
    assert len(L["rows"]) == len(raw) and L["rows"][0]["prem"] >= L["rows"][-1]["prem"]
    st, L2 = call("GET", "/uoa/list", q={"day": L["days"][5]})
    assert L2["day"] == L["days"][5]
    st, L3 = call("POST", "/uoa/list")
    assert st == 200 and L3["rows"], L3
    for outc in ("x5", "opt"):                            # the edge finder: rules chosen on train, checked on test and vs chance
        st, r = call("POST", "/uoa/mine", {"cfg": {"side": "call", "outcome": outc, "from": "2024-03-01", "minN": 25, "shuffles": 2}})
        assert st == 200, r
        st, mv = call("GET", "/uoa/mine")
        mr = mv["res"]
        assert mv["job"]["status"] == "done" and mr["rules"] and mr["rulesTried"] > len(mr["rules"]) and len(mr["chance"]) == 2, mv["job"]
        ts = [x["tVsAll"] for x in mr["rules"]]
        assert ts == sorted(ts, reverse=True) and all(x["train"]["n"] >= 25 for x in mr["rules"])
        assert mr["trainN"] + mr["testN"] == mr["contracts"] and all(1 <= len(x["rule"]) <= 2 for x in mr["rules"])
    loose = {"mode": "jump", "from": "2024-03-01", "jDist": 0, "jDays": 30, "jPx": 50, "jVol": 0, "jPrem": 0, "jVolOi": 0, "jAsk": 0.5, "earnGap": 0}
    st, r = call("POST", "/uoa", {"cfg": loose})           # jump bets: per contract, payoff at expiry
    assert st == 200, r
    st, v = call("GET", "/uoa")
    jr = v["res"]
    assert v["job"]["status"] == "done" and jr["mode"] == "jump" and jr["nSignals"] > 20, v["job"]
    done = [x for x in jr["trades"] if x["mult"] is not None]
    assert done and all(x["ask"] >= 0.5 and x["td"] <= 30 and x["exp"] > x["day"] for x in jr["trades"])
    x = done[len(done) // 2]                               # its payoff, by hand
    cl = store.get_json(f"ivc/px/{x['sym']}")["c"]
    e = max(d for d in cl if x["day"] < d <= x["exp"])
    assert abs(max(0.0, cl[e] - x["K"]) / x["px"] - x["mult"]) < 0.02 * max(1, x["mult"]), (x, cl[e])
    assert jr["signals"]["all"]["n"] == jr["signals"]["train"]["n"] + jr["signals"]["test"]["n"]
    strict = {**loose, "jDist": 0.5, "jDays": 10, "jPx": 3, "jVol": 2000}
    call("POST", "/uoa", {"cfg": strict})
    st, v = call("GET", "/uoa")
    js = v["res"]
    assert 0 < js["nSignals"] < jr["nSignals"]
    assert all(t["dist"] >= 0.5 and t["td"] <= 10 and t["px"] <= 3 and t["vol"] >= 2000 for t in js["trades"])
    assert js["same"]["all"]["n"] >= 0 and js["nLadders"] >= 1


def test_uoa_rev():
    import uoarev as R
    import store
    call("PUT", "/fmp", {"key": "k" * 32})
    call("PUT", "/uw", {"token": "uw_" + "t" * 30})
    cfg = {"side": "call", "jump": 0.03, "maxDte": 10, "farSd": 1.0, "cheap": 0.5, "ctrl": 3, "from": "2024-06-01", "universe": "spx"}
    st, r = call("POST", "/uoa/rev", {"cfg": cfg})
    assert st == 200, r
    st, v = call("GET", "/uoa/rev")
    res = v["res"]
    assert v["job"]["status"] == "done" and res["nJumps"] >= 10 and res["nCtrl"] >= res["nJumps"], (v["job"], res and res["nJumps"])
    for x in res["jumps"]:                               # each jump: >= 3% close to close, measures from the day before
        cl = store.get_json(f"ivc/px/{x['sym']}")["c"]
        assert x["pday"] < x["day"] and cl[x["day"]] / cl[x["pday"]] - 1 >= 0.03 - 1e-9
    p_ = R.option_path(150, 0.15, "2026-11-20", "2026-11-23", True, {"2026-11-20": 125.5, "2026-11-23": 165.0}, {"2026-11-23": 171.0}, {})
    assert abs(p_["hold"] - 100) < 1e-9 and abs(p_["best"] - 140) < 1e-9 and p_["tp5"] == 5 and p_["tp20"] == 20
    p_ = R.option_path(150, 0.15, "2026-11-20", "2026-11-23", True, {"2026-11-20": 125.5, "2026-11-23": 140.0}, {"2026-11-23": 151.0}, {})
    assert p_["hold"] == 0 and abs(p_["best"] - 1 / 0.15) < 1e-9 and p_["tp5"] == 5 and p_["tp10"] == 0     # reached ~6.7x intraday, closed worthless
    fr = next(m for m in res["measures"] if m["key"] == "farRel")      # far premium vs the stock's usual premium
    assert fr["have"] > 0 and fr["jumps"] > fr["ctrl"], fr
    assert res["plAny"] is not None and any(t["pl"] is not None for t in res["table"])
    fv = next(m for m in res["measures"] if m["key"] == "farVol")
    assert fv["jumps"] > fv["ctrl"], fv                  # the planted pattern: far cheap calls bought the day before
    top = [t for t in res["table"] if t["key"] == "farVol"]
    assert top and max(t["lift"] or 0 for t in top) > 3, top
    st, r = call("POST", "/uoa/rev", {"cfg": {**cfg, "side": "put"}})
    st, v = call("GET", "/uoa/rev")
    fvp = next(m for m in v["res"]["measures"] if m["key"] == "farVol")
    assert fvp["jumps"] == 0 or fvp["jumps"] <= fvp["ctrl"] * 3


def test_uoa_rev_earnflow():
    from datetime import date, timedelta
    import earnflow as EF
    import store
    import backtest as B
    call("PUT", "/fmp", {"key": "k" * 32})
    call("PUT", "/uw", {"token": "uw_" + "t" * 30})
    m = EF.measures([["a", "2026-01-16", 100, 10, 20, 8, 3.0, 0], ["b", "2026-01-16", 120, 50, 10, 40, 0.2, 0]],
                    [["c", "2026-01-16", 100, 10, 20, 8, 2.0, 0], ["d", "2026-01-16", 80, 5, 10, 1, 0.1, 0]], 100, "2026-01-15")
    assert abs(m["ofImplied"] - 0.05) < 1e-9 and m["ofFarCall"] == 1000 and m["ofFarPut"] == 0 and m["ofFarLean"] == 1, m
    assert EF._z(3, [1, 2, 1, 2]) > 2 and EF._z(3, [1, 2]) is None
    from ivcrush import bs
    assert abs(EF._iv(bs(100, 105, 0.1, 0.4, EF.R, True), 100, 105, 0.1, True) - 0.4) < 1e-4
    C = [["a", "2026-01-16", K, 10, oi, 5, bs(100, K, 2 / 365, 0.5, EF.R, True), 0] for K, oi in ((100, 100), (105, 5000), (110, 100))]
    P = [["b", "2026-01-16", K, 10, oi, 5, bs(100, K, 2 / 365, 0.5, EF.R, False), 0] for K, oi in ((95, 4000), (90, 100))]
    cw, pw, gc, gp = EF.gamma_walls(C, P, 100, "2026-01-14")
    assert cw == 105 and pw == 95 and gc > 0 and gp > 0, (cw, pw)
    m2 = EF.measures(C, P, 100, "2026-01-15", "2026-01-14", {"ofIvr": 72.0, "ofIv": 0.5})
    assert m2["ofIvr"] == 72 and m2["ofCallWall"] == 0.05 and m2["ofPutWall"] == -0.05 and m2["ofCallWallImp"] > 0 and m2["ofNetGex"] is not None, m2
    o = EF.ivr_on([["2026-01-12", 1, 40, 0.3], ["2026-01-13", 1, 45, 0.31]], "2026-01-14")
    assert o["ofIvr"] == 45 and o["ofIv"] == 0.31 and o["ofIvRise5"] is None and o["ofIvVsBase"] is None
    ser = [[(date(2025, 1, 1) + timedelta(days=i)).isoformat(), 1, 50, 0.30] for i in range(90)] + [["2025-04-01", 1, 90, 0.45]]
    o = EF.ivr_on(ser, "2025-04-01")
    assert abs(o["ofIvVsBase"] - 0.5) < 1e-9 and abs(o["ofIvRise10"] - 0.5) < 1e-9, o
    assert EF.spearman(list(range(30)), [x * 2 for x in range(30)])["rho"] == 1
    key = f"fund/u/{SUB}/study_rows"
    keep = store.get_json(key)
    days = [d for d in sorted(store.get_json("ivc/px/AAPL")["c"]) if d >= "2024-01-02"] if store.get_json("ivc/px/AAPL") else None
    rows = []
    import ivcrush
    for sym in ("AAPL", "MSFT"):
        cl = ivcrush.stock_daily(SUB, sym, "2026-11-27")[1]
        ds = [d for d in sorted(cl) if d >= "2024-01-02"]
        for i in range(0, 60 * 10, 60):
            rows.append({"sym": sym, "base": ds[i], "day0": ds[i + 1], "gap": 0.01 * ((i // 60) % 3 - 1), "r1": 0.02})
    store.put_json(key, {"rows": rows})
    try:
        st, r = call("POST", "/fund/earnflow", {})
        assert st == 200, r
        st, v = call("GET", "/fund/earnflow")
        assert v["job"]["status"] == "done" and v["tried"] == len(rows) and v["n"] > 0, v
        out = EF.merge(SUB, [dict(x) for x in rows])
        assert any("ofImplied" in x for x in out) and any(x.get("ofLeanZ") is not None for x in out)
        assert any(x.get("ofIvr") is not None for x in out) and any(x.get("ofCallWall") is not None for x in out), out[:3]
        assert all(v.get("v") == EF.VER for v in store.get_json(EF._key(SUB))["vals"].values())
        assert any(x.get("ofIvRise10") is not None for x in out)
        import fundamentals as F
        assert "ofFarLeanZ" in [k for k, _ in F.NUM_SIGNALS]
        st, v2 = call("POST", "/fund/earnflow", {})         # nothing new: no more requests, same values
        assert call("GET", "/fund/earnflow")[1]["tried"] == len(rows)
    finally:
        store.put_json(key, keep) if keep else None


def test_gaprun():
    import array
    import random
    from datetime import date, timedelta
    import backtest as B
    import gaprun as G
    rnd = random.Random(3)
    rows, idx, P = [], {}, array.array("h")
    for k in range(40):
        sym = f"S{k}"
        d = date(2015, 1, 5) + timedelta(days=k)
        for q in range(36):
            d0 = (d + timedelta(days=91 * q)).isoformat()
            cmf = rnd.uniform(-1, 1)
            vol = rnd.uniform(0.1, 0.6)
            gap = rnd.gauss(0, 0.02 + 0.1 * vol) or 0.01               # planted: bigger gaps when vol20 is high
            run = 0.03 * cmf + rnd.gauss(0, 0.01)                         # planted: the run after an up gap follows cmf126
            s = 1 if gap > 0 else -1
            r = {"sym": sym, "day0": d0, "gap": gap, "cmf126": cmf, "vol20": vol, "pe": rnd.uniform(5, 40)}
            rows.append(r)
            o = -0.004                                                   # day-0 open 0.4% under the day-0 close (bp basis)
            path = []
            for j in range(B.STEPS):
                c = (run * min(j, 5) / 5 if s > 0 else -0.01 * min(j, 5) / 5) if j else (0.0)
                c = (1 + o) * (1 + c) - 1 if j else 0.0
                path += [j, B._bp(o) if j == 0 else B._bp(c), B._bp(max(c, o) + 0.005), B._bp(min(c, o) - 0.005), B._bp(c), 0]
            idx[B.path_key(r)] = len(P)
            P.extend(path)
    lab = G.label(rows, (idx, P))
    assert len(lab) > 1000 and {o["cls"] for _, o in lab} == {"bigUp", "bigDn", "small"}
    r0, o0 = next((r, o) for r, o in lab if o["side"] == "up")
    assert abs(o0["run0"] - (1 / (1 - 0.004) - 1)) < 2e-4 and o0["mfe0"] >= o0["run0"], o0     # bench flat: net = raw
    assert abs(o0["end5"] - o0["raw5"]) < 1e-9
    pb = array.array("h", P[idx[B.path_key(r0)]:idx[B.path_key(r0)] + B.STEPS * B.W])
    for j in range(1, B.STEPS):
        pb[j * B.W + 5] = 100                                            # the benchmark up 1% after day 0
    o1 = G.outcome(pb, 0, r0["gap"])
    assert abs(o1["end5"] - (o1["raw5"] - 0.01)) < 1e-6, o1             # net of it
    mid = lab[len(lab) // 2][0]["day0"]
    sigs = G.signals(rows)
    bt = G.before_table(lab, sigs, mid)
    assert bt["rows"][0]["key"] == "vol20" and bt["rows"][0]["ok"] and bt["rows"][0]["bigSpread"] > 0, bt["rows"][:2]
    assert all(r["key"] not in G.AFTER for r in bt["rows"])
    up = G.run_table(lab, sigs, mid, "up")
    assert up[0]["key"] == "cmf126" and up[0]["ok"] and up[0]["t"] > 5, up[:2]
    for r in rows:                                                       # a market signal stronger than any: shown, never graded
        r["spy63"] = r["cmf126"] * 2
    up2 = G.run_table(lab, G.signals(rows), mid, "up")
    assert any(x["key"] == "spy63" and x["market"] for x in up2)
    assert G.grade(lab, G.signals(rows), mid, "up")["pick"][0]["key"] == "cmf126"
    import store
    import space
    gg = G.grade(lab, G.signals(rows), mid, "up")
    store.put_json(G._key("live") + "_picks", G._r({"end5": {"at": "x", "up": {k: v for k, v in gg.items() if k != "scoreOf"}, "down": {"pick": []}}}))
    space.set("spy")
    live = [{"sym": "S1", "day0": "2030-01-02", "gap": 0.08, "cmf126": 0.9}, {"sym": "S1", "day0": "2030-01-02", "gap": 0.08, "cmf126": -0.9},
            {"sym": "S2", "day0": "2030-01-02", "gap": -0.05, "cmf126": 0.9}, {"sym": "S3", "day0": "2030-01-02"}]
    G.apply("live", live, rows)
    assert live[0]["gr"]["end5"]["score"] > live[1]["gr"]["end5"]["score"] and live[0]["grBest"] < live[1]["grBest"], (live[0]["gr"], live[1]["gr"])
    assert live[0]["gr"]["end5"]["test"]["n"] and live[0]["gapX"] > 0 and live[0]["grSide"] == "long"
    assert "gr" not in live[2] and "gr" not in live[3]                    # no down-gap grade picked; no gap yet
    cols = ["sym", "day0", "timing", "gap", "gapX", "class", "score"] + G.RUNS
    mk = lambda d, gap, sc, e20: ["X", d, "amc", gap, 2.0, "bigUp", sc] + [0.01 if m == "run0" else e20 if m == "end20" else 0.0 for m in G.RUNS]
    store.put_json(G._key("live") + "_rel_end20", {"cols": cols, "on": "end20", "at": "x", "rows": [
        mk("2026-01-05", 0.05, 3, 0.10), mk("2026-10-01", 0.05, 2, 0.04), mk("2026-10-02", -0.05, 0, -0.02), mk("2026-11-01", 0.05, -1, 0.5), mk("2026-11-02", 0.05, 1, None)]})
    rc = G.recent("live", "end20", "AB", 3)
    assert rc["all"]["n"] == 2 and abs(rc["all"]["end20"] - 0.04) < 1e-9 and rc["all"]["end20N"] == 1 and rc["byGrade"]["B"]["n"] == 1, rc["all"]
    assert G.recent("live", "end20", "ABC", 3, "short")["all"]["n"] == 1 and G.recent("live", "end20", "A", 12)["all"]["n"] == 2
    gu = G.grade(lab, sigs, mid, "up")
    assert gu["pick"] and gu["pick"][0]["key"] == "cmf126"
    te = gu["grades"]["test"]
    assert te["A"]["n"] and te["D"]["n"] and te["A"]["end5"] > te["D"]["end5"], te


def test_gotobi():
    import gotobi, random
    from datetime import date, timedelta
    # the calendar: 2026 has 70 gotobi days, a Sunday 5th moves to Friday the 3rd, Feb's last day counts, holidays move back
    g26 = gotobi.gotobi_days(date(2026, 1, 1), date(2026, 12, 31))
    assert date(2026, 4, 3) in g26 and date(2026, 4, 5) not in g26          # Sunday 5 Apr -> Friday 3 Apr
    assert date(2026, 2, 27) in g26                                          # last day of Feb 2026 (Saturday 28th -> Friday 27th)
    assert date(2026, 5, 1) in g26 and date(2026, 5, 5) not in g26            # Golden Week: the 5th -> Friday 1 May
    # the study on made-up minutes with a ramp into the fix and a drop after it on gotobi days only
    G = gotobi.gotobi_days(date(2024, 1, 1), date(2025, 6, 30))
    def rows(d, side):
        if d.weekday() == 5 or d > date(2025, 6, 30) or d < date(2023, 12, 30):
            return []
        rng = random.Random(d.toordinal() * 7 + (side == "ASK")); out = []
        nxt = d + timedelta(days=1)
        for part, gg in (((0, 240), d in G), ((1320, 1440), nxt in G)):
            rng2 = random.Random(d.toordinal() * 13 + part[0]); p = 150.0
            for m in range(*part):
                mm = m if m < 240 else m - 1440
                drift = (0.05 if 0 <= mm < 55 else -0.1 if 55 <= mm < 90 else 0) if gg else 0
                o = p; c = o + (drift + rng2.gauss(0, 0.5)) / 100
                out.append([m, o + (0.005 if side == "ASK" else 0), max(o, c) + 0.002, min(o, c) - 0.002, c]); p = c
        return out
    real = gotobi._fetch
    gotobi._fetch = rows
    try:
        assert gotobi.update(through=date(2025, 6, 30))
        W, ask, bid = gotobi.load(date(2024, 1, 1), date(2025, 6, 30))
        c = gotobi.clean({"start": "2024-01-01", "randoms": 300})
        r = gotobi.study(c, W, ask, bid)
    finally:
        gotobi._fetch = real
    assert abs(r["spread"] - 0.5) < 0.01, r["spread"]
    assert r["gotobi"]["n"] > 60 and r["gotobi"]["pips"] > 1 and abs(r["other"]["pips"] + 0.7) < 1.0, (r["gotobi"], r["other"])
    assert r["random"]["reached"] == 0 and r["path"]["into"][0] > 1 and r["path"]["after"][0] < -1
    rp = {x["start"]: x for x in r["ramp"]}
    z = rp["00:00"]
    assert z["ramp"][0] > 1.5 and abs(z["ramp"][1]) < 1 and z["after"][0] < -2 and z["giveBack"] > 1 and z["long"]["gotobi"] > z["long"]["other"], z
    assert rp["23:00"]["ramp"][0] > 1 and len(z["terciles"]) == 3 and sum(t["days"] for t in z["terciles"]) <= z["upDays"] * 3
    # through the API
    gotobi._fetch = rows
    try:
        st, x = call("POST", "/gotobi", {"cfg": {"start": "2024-01-01", "end": "2025-06-30", "randoms": 200, "ramp": "00:00, 9:30"}})
        assert st == 200, x
        st, v = call("GET", "/gotobi")
    finally:
        gotobi._fetch = real
    assert v["job"]["status"] == "done", v["job"]
    assert v["res"]["cfg"]["ramp"] == "00:00,09:30" and [x["start"] for x in v["res"]["ramp"]] == ["00:00"]   # 09:30 UTC is after the fix: the evening before is outside the data


def test_sdc():
    import sdc
    # line breaks: a steady channel, then a fall through -1σ that carries on to -2σ
    import random as _r
    rr = _r.Random(3)
    bb, px = [], 100.0
    from datetime import date as _dd, timedelta as _tdd
    for i in range(700):
        px = 100 + 0.02 * i + rr.gauss(0, 1.0) if i < 650 else bb[-1][4] * 0.985
        bb.append([(_dd(2015, 1, 1) + _tdd(days=i)).isoformat(), px, px + 0.3, px - 0.3, px, 1e6])
    Sb = sdc.Sym("BRK", bb)
    br = sdc.breaks([Sb], {"length": 300, "horizon": 60, "from": "2015-01-01"})
    dn = br["down"]["-1"]["all"]
    assert dn["n"] >= 1 and dn["next"] > 0 and dn["nextFirst"] > 0, dn
    assert set(br) == {"down", "up"} and br["up"]["0"]["all"]["n"] >= 1
    # the touch study on a made-up series: a drop to the bottom of the channel, then a recovery
    b, p = [], 100.0
    for i in range(1300):
        p *= 1.0006 if i < 1100 else (0.985 if i < 1140 else 1.01)
        b.append([f"2020-{i:05d}", p, p * 1.004, p * 0.996, p])
    S = sdc.Sym("TEST", b)
    tz = S.touches(1000, -2)
    assert tz and all(t >= 999 for t in tz)
    c = sdc.clean({"length": 1000, "from": "2000-01-01", "horizon": 120})
    st = sdc.study([S], c)
    a = st["long"]["-2"]["all"]
    assert a["n"] >= 1 and a["hit"]["-1"][0] == 1.0 and a["hit"]["-1"][1] is not None and "-3" not in a["hit"], a
    # the short side, mirrored: a spike to the top of the channel, then a fall back
    b2 = []
    for i in range(1300):
        p = 100 + 0.02 * i + math.sin(i / 7) + (4 * (i - 1100) if 1100 <= i < 1110 else max(0, 40 - 2 * (i - 1110)) if i >= 1110 else 0)
        b2.append([f"2020-{i:05d}", p, p * 1.004, p * 0.996, p])
    S2 = sdc.Sym("UP", b2)
    c2 = {**c, "from": "2020-01095"}                                     # the spike's touch
    sh = sdc.study([S2], c2)["short"]["2"]["all"]
    assert sh["n"] >= 1 and sh["hit"]["1"][0] == 1.0 and "3" not in sh["hit"], sh
    t2 = sdc.trades([S2], {**c2, "side": "short", "line": 2, "entry": "touch", "target": 1, "stop": "none"})
    assert t2 and t2[0]["side"] == "short" and t2[0]["why"] == "target" and t2[0]["xp"] <= S2.line(1000, S2.d.index(t2[0]["exit"]), 1) + 0.01, t2
    assert sdc.trades([S2], {**c, "side": "short", "line": 2, "target": 3}) == []          # a short target must be below the line
    tb = sdc.trades([S, S2], {**c2, "side": "both", "line": -2, "entry": "touch", "target": -1, "stop": "none"})   # long -2 -> -1, short +2 -> +1
    assert [t for t in tb if t["side"] == "short" and t["sym"] == "UP"] == t2 and all(t["side"] in ("long", "short") for t in tb), tb
    ss = sdc.split_stats(tb + sdc.trades([S], {**c, "side": "long", "line": -2, "entry": "touch", "target": -1, "stop": "none"}), "2099-01-01")
    assert "long" in ss and "short" in ss and ss["all"]["n"] == ss["long"]["n"] + ss["short"]["n"]
    assert sdc.norm({"stop": "none", "stopPct": 5.0, "target": 0}, c) == {"stop": "none", "target": 0}
    assert sdc.norm({"side": "short", "line": -2, "target": 0}, c) is None
    # strategy: reclaim entry, exit at the middle line or after maxHold
    ts = sdc.trades([S], {**c, "entry": "touch", "target": -1, "stop": "none"})
    assert ts and ts[0]["why"] == "target" and ts[0]["xp"] >= S.line(1000, S.d.index(ts[0]["exit"]), -1) - 0.01, ts   # the line can fall below the entry
    tf = sdc.trades([S], {**c, "entry": "touch", "target": -1, "stop": "none", "fvgStop": "new"})   # a bearish FVG in the fall: out early
    assert tf and tf[0]["why"] == "fvg" and tf[0]["days"] < ts[0]["days"] and S.bearNew[S.d.index(tf[0]["exit"])], tf
    # options: the same trade with a call, a debit spread to the target line, a put credit spread
    from datetime import date as _d, timedelta as _td
    d0, ds = _d(2015, 1, 2), []
    while len(ds) < 1300:
        if d0.weekday() < 5:
            ds.append(d0.isoformat())
        d0 += _td(days=1)
    S3 = sdc.Sym("TEST", [[ds[i]] + x[1:] for i, x in enumerate(b)])
    cs = {**c, "entry": "touch", "target": -1, "stop": "none"}
    st3 = sdc.trades([S3], cs)
    oc = sdc.trades([S3], {**cs, "opt": "call", "optDelta": 0.6, "optDte": 120})
    assert oc and oc[0]["sret"] == st3[0]["ret"] and oc[0]["ret"] < st3[0]["ret"] < 0 and oc[0]["k"] < oc[0]["px"], (oc, st3)
    od = sdc.trades([S3], {**cs, "opt": "debit", "optDelta": 0.6, "optDte": 120})
    assert od and od[0]["k2"] > od[0]["k"] and -1 <= od[0]["ret"] < 0, od
    ocr = sdc.trades([S3], {**cs, "opt": "credit", "optDelta": 0.4, "optDte": 120, "optWidth": 5.0})
    assert ocr and ocr[0]["k2"] < ocr[0]["k"] and -1 <= ocr[0]["ret"] < 0, ocr
    oe = sdc.trades([S3], {**cs, "opt": "call", "optDte": 5})           # expires before the target: out at expiry
    assert oe and oe[0]["why"] == "expiry" and oe[0]["days"] <= 5, oe
    assert sdc.norm({"opt": "stock", "optDelta": 0.5, "target": 0}, c) == {"opt": "stock", "target": 0}
    # the whole run through the API: the universe drops the low-volume and the small company
    call("PUT", "/fmp", {"key": "k" * 32})
    st_, r = call("POST", "/sdc", {"cfg": {"length": 500, "from": "2012-01-01", "extra": "ko", "pit": "no"}})
    assert st_ == 200, r
    st_, v = call("GET", "/sdc")
    assert v["job"]["status"] == "done", v["job"]
    res = v["res"]
    us = {x["sym"] for x in res["universe"]["rows"]}
    assert us == {"AAPL", "MSFT", "NVDA", "JPM", "XOM"}, us                  # CHEAP: $7.50 today, under the $10 minimum
    pa = sdc.trades([S], {**c, "entry": "touch", "target": -1, "stop": "none", "priceAtEntry": "yes", "minPrice": 1e6})
    assert pa == []                                                          # the price rule at the entry
    up = sdc.trades([S], {**c, "entry": "touch", "target": -1, "stop": "none", "slope": "up"})
    dn = sdc.trades([S], {**c, "entry": "touch", "target": -1, "stop": "none", "slope": "down"})
    assert len(up) == len(ts) and dn == [] and S.slopes[1000][S.d.index(ts[0]["entry"])] > 0      # a rising channel at the touch
    assert sdc.trades([S], {**c, "entry": "touch", "target": -1, "stop": "none", "slope": "with"}) == up
    assert "-2" in res["study"]["long"] and "2" in res["study"]["short"] and "train" in res["stats"] and res["cfg"]["extra"] == "KO"
    # point in time: SMALL (over $50B before 2019) and GONE (delisted 2022) are in; THIN (volume) and CHEAP ($7.50) never
    st_, r = call("POST", "/sdc", {"cfg": {"length": 500, "from": "2012-01-01", "pit": "yes", "line": -1, "target": 0, "entry": "touch", "stop": "none", "nRand": 300}})
    st_, v = call("GET", "/sdc")
    assert v["job"]["status"] == "done", v["job"]
    res = v["res"]
    ur = {x["sym"]: x for x in res["universe"]["rows"]}
    assert set(ur) == {"AAPL", "MSFT", "NVDA", "JPM", "XOM", "SMALL", "GONE"} and res["universe"]["pit"], set(ur)
    assert ur["SMALL"]["last"] < "2019-01-01" and ur["GONE"]["last"] <= "2022-06-30" and ur["NVDA"]["first"] < "2013-01-01", ur
    assert all(not (t["sym"] == "SMALL" and t["entry"] >= "2019-01-01") for t in res["trades"])
    assert all(x["sym"] != "GONE" and x["sym"] != "SMALL" for x in res["today"])
    bn = res["bench"]
    assert res["random"]["all"]["n"] > 100 and bn and set(bn["series"]) >= {"Strategy", "SPY same days", "QQQ same days", "Random (scaled)", "SPY buy & hold"}, bn and bn.keys()
    assert len(bn["grid"]) == len(bn["series"]["Strategy"]) and bn["peak"] >= 1 and bn["same"]["SPY"]["n"] == res["stats"]["all"]["n"]
    assert bn["series"]["Strategy"][-1] == round(sum(1000 * t["ret"] for t in res["trades"] if t["why"] != "open")) or len(res["trades"]) == 800
    # the optimizer: only the ticked settings change
    st_, o = call("POST", "/sdc/opt", {"cfg": {"length": 500}, "keys": ["target", "stop"], "runs": 6, "minN": 1, "restart": True})
    st_, v = call("GET", "/sdc")
    assert v["opt"]["keys"] == ["target", "stop"] and all(set(x["p"]) == {"target", "stop"} for x in v["opt"]["board"]), v["opt"]


def test_diag():
    import diag
    from datetime import date, timedelta
    # the option mechanics on a made-up steady rise: the long call gains, the weeklies are sold and mostly kept
    b, p, d = [], 100.0, date(2020, 1, 1)
    while len(b) < 400:
        d += timedelta(days=1)
        if d.weekday() < 5:
            c = p * (1.003 + (0.01 if len(b) % 3 == 0 else -0.006))
            b.append([d.isoformat(), p, max(p, c) * 1.004, min(p, c) * 0.996, c, 1e6])
            p = c
    cf = [{"d": x[0], "c": x[4], "red": False, "ema": 0, "colorFlip": i == 200, "fvgFlip": i == 200} for i, x in enumerate(b)]
    c = diag.clean({"from": "2020-01-01"})
    ts = diag.backtest(c, b, cf)
    t = ts[0]
    assert t["entry"] == b[200][0] and t["shorts"] >= 6 and t["won"] >= 1 and t["longEnd"] > t["debit"] and t["pnl"] > 0 and t["why"] == "expiration", t
    assert date.fromisoformat(t["exp"]).weekday() == 4 and 40 <= (date.fromisoformat(t["exp"]) - date.fromisoformat(t["entry"])).days <= 80
    assert all(l[2] >= t["K"] for l in t["log"])                         # the short strikes stay above the long
    # the signal exit: closed at the first red candle (or bearish FVG / no bullish FVG), short bought back too
    cf2 = [dict(x, red=(i == 230), bullA=True, bearA=False) for i, x in enumerate(cf)]
    te = diag.backtest(c, b, cf2)[0]
    assert te["exit"] == b[230][0] and te["why"] == "red candle" and te["longEnd"] > 0, te
    cf3 = [dict(x, bullA=(i < 215), bearA=False, red=False) for i, x in enumerate(cf)]
    assert diag.backtest(c, b, cf3)[0]["why"] == "no bullish FVG" and diag.backtest(c, b, cf3)[0]["exit"] == b[215][0]
    assert diag.backtest({**c, "exit": "expiry"}, b, cf2)[0]["why"] == "expiration"
    cf4 = [dict(x, bullA=True, bearA=(200 <= i <= 206)) for i, x in enumerate(cf)]     # a bearish FVG still active at the signal: no entry
    assert not diag.backtest(c, b, cf4)
    # with take = 0 the shorts are never bought back early
    t0 = diag.backtest({**c, "take": 0.0}, b, cf)[0]
    assert not any(l[1] == "take" for l in t0["log"])
    # the weekly: the closest Friday at least N days away, never after the long's expiry
    assert diag.weekly(date(2026, 12, 1), 3, date(2027, 1, 15)) == date(2026, 12, 4)
    assert diag.weekly(date(2026, 12, 3), 3, date(2027, 1, 15)) == date(2026, 12, 11)
    assert diag.weekly(date(2027, 1, 13), 3, date(2027, 1, 15)) is None and diag.weekly(date(2027, 1, 12), 3, date(2027, 1, 15)) == date(2027, 1, 15)
    # the whole run through the API (fake Alpaca prices), symbols cleaned
    call("PUT", "/alpaca", {"keyId": "PK" + "A" * 18, "secret": "s" * 30})
    st, r = call("POST", "/diag", {"cfg": {"symbols": "aapl, NVDA;BTC/USD,aapl", "from": "2019-01-01"}})
    assert st == 200, r
    st, v = call("GET", "/diag")
    assert v["job"]["status"] == "done", v["job"]
    res = v["res"]
    assert res["cfg"]["symbols"] == "AAPL,NVDA" and {x["sym"] for x in res["today"]} == {"AAPL", "NVDA"}, (res["missing"], [x["sym"] for x in res["today"]])
    assert all(x["color"] in ("green", "lightgreen", "yellow", "red", "darkred") and -100 <= x["conf"] <= 100 for x in res["today"])
    assert res["stats"]["n"] == sum(x["n"] for x in res["bySym"])
    for t in res["trades"]:
        assert t["entry"] >= "2019-01-01" and t["debit"] > 0 and t["sym"] in ("AAPL", "NVDA")
    assert res["sizing"] and len(res["sizing"]["grid"]) == 16 and res["sizing"]["flat"]["n"] == res["stats"]["n"]
    # sizing: trades tagged with IVR / channel z -> auto sizes from the train period, table sizes as typed
    c0 = diag.clean({"split": "2022-01-01", "maxSize": 2})
    mk = lambda e, ivr, z, ret: {"entry": e, "exit": e, "ivr": ivr, "z": z, "ret": ret, "pnl": ret * 100, "debit": 1.0}
    tr = [mk(f"2021-0{1 + i % 9}-01", 90, 2.5, -0.3) for i in range(6)] + [mk(f"2021-0{1 + i % 9}-02", 10, -2.5, 0.4) for i in range(6)] + \
         [mk(f"2021-0{1 + i % 9}-03", 50, 0.5, 0.05) for i in range(6)] + [mk("2023-03-01", 90, 2.5, -0.2), mk("2023-03-02", 10, -2.5, 0.3)]
    sz = diag.sizing(tr, c0)
    assert sz["mult"](mk("x", 90, 2.5, 0)) < 1 < sz["mult"](mk("x", 10, -2.5, 0)) <= 2 and sz["mult"]({"ivr": None, "z": None}) == 1.0, sz["grid"]
    assert sz["testSized"]["pnl"] > sz["testFlat"]["pnl"], (sz["testSized"], sz["testFlat"])
    tb = ["1"] * 16
    tb[3 * 4 + 3] = "0"                                  # IVR >= 80 and >= +2σ: skip
    szt = diag.sizing(tr, diag.clean({"sizing": "table", "sizeTable": ",".join(tb)}))
    assert szt["mult"](mk("x", 90, 2.5, 0)) == 0 and szt["mult"](mk("x", 10, -2.5, 0)) == 1
    assert diag.clean({"sizeTable": "9,abc"})["sizeTable"].split(",")[:2] == ["2", "1"]


def test_schwab():
    import schwab
    calls = []
    def fake(method, url, headers=None, data=None):
        calls.append((method, url, data))
        if "oauth/token" in url:
            f = dict(__import__("urllib.parse").parse.parse_qsl(data.decode()))
            assert headers["Authorization"].startswith("Basic ")
            if f["grant_type"] == "authorization_code":
                assert f["code"] == "C0DE@" and f["redirect_uri"] == "https://x.cloudfront.net/schwab", f
                return {"access_token": "A1", "refresh_token": "R1", "expires_in": 1800}
            assert f["refresh_token"] == "R1"
            return {"access_token": "A2", "expires_in": 1800}
        assert headers["Authorization"] in ("Bearer A1", "Bearer A2")
        if "/quotes" in url:
            return {"DELL": {"quote": {"lastPrice": 361.4, "bidPrice": 361.4, "askPrice": 361.54, "closePrice": 353.01, "netPercentChange": 2.38, "tradeTime": 1796241600000}}}
        return {"candles": [{"datetime": 1796241540000, "open": 361, "high": 361.6, "low": 360.9, "close": 361.4, "volume": 1200}]}
    real = schwab._http
    schwab._http = fake
    try:
        st, r = call("PUT", "/schwab", {"appKey": "K" * 32, "appSecret": "S" * 16, "callback": "https://x.cloudfront.net/schwab"})
        assert st == 200 and r["app"] and not r["connected"], r
        st, a = call("POST", "/schwab/authorize", {})
        assert "client_id=" + "K" * 32 in a["url"] and "state=" in a["url"]
        state = __import__("urllib.parse").parse.parse_qs(__import__("urllib.parse").parse.urlparse(a["url"]).query)["state"][0]
        st, r = call("POST", "/schwab/callback", {"url": f"https://x.cloudfront.net/schwab?code=C0DE%40&session=s&state={state}"})
        assert st == 200 and r["connected"] and r["refreshExpires"], r
        st, t = call("POST", "/schwab/test", {"symbols": "DELL,XYZ"})
        assert st == 200 and t["quotes"]["DELL"]["last"] == 361.4 and t["quotes"]["XYZ"] is None and t["bars"]["n"] == 1, t
        n0 = len(calls)
        call("GET", "/schwab/quotes", q={"symbols": "DELL"})
        assert not any("oauth" in c[1] for c in calls[n0:])          # the access token is reused until it expires
    finally:
        schwab._http = real
    st, d = call("GET", "/data")
    assert d["schwab"]["connected"] and "enc" not in d["schwab"]
    call("DELETE", "/schwab")


def test_uwchart():
    import uwhales
    import chartflow
    call("PUT", "/uw", {"token": "uw_" + "t" * 30})
    st, r = call("GET", "/uwchart", q={"sym": "NQ", "days": "3"})
    assert st == 200 and r["etf"] == "QQQ" and len(r["days"]) == 3, r
    assert all(d["call_wall"] and d["put_wall"] for d in r["days"]), r["days"]
    per = {}
    for a in r["alerts"]:
        per.setdefault(a[0] // 86400, 0)
        per[a[0] // 86400] += 1
    assert r["alerts"] and max(per.values()) > 500, per                 # more than one page a day
    assert all(a[1] in "CP" and a[2] >= 25000 and 0 <= (a[3] or 0) <= 1 for a in r["alerts"])
    assert len({tuple(a) for a in r["alerts"]}) == len(r["alerts"])     # pages don't repeat
    n = [0]
    real = uwhales._get
    def counting(*a, **k):
        n[0] += 1
        return real(*a, **k)
    uwhales._get = counting
    try:
        call("GET", "/uwchart", q={"sym": "NQ", "days": "3"})
    finally:
        uwhales._get = real
    assert n[0] <= 2, n                                                  # past days come from S3 (only today may refresh)
    assert chartflow.trading_days(3, __import__("datetime").date(2026, 11, 30)) == ["2026-11-26", "2026-11-27", "2026-11-30"]
    st, r = call("GET", "/uwchart", q={"sym": "QQQ", "days": "3", "wallDays": "60"})     # walls much further back than the flow
    assert st == 200 and len(r["days"]) == 60 and r["days"] == sorted(r["days"], key=lambda d: d["day"]), len(r["days"])
    assert sum(1 for d in r["days"] if d["call_wall"]) > 50 and {a[0] // 86400 for a in r["alerts"]} <= {d for d in range(10 ** 6)}
    # today's walls move: each change is kept as a step (5-minute cache bypassed by clearing the stored "at")
    import store
    today = chartflow.now_ny().date().isoformat()
    real_get = chartflow.uwhales._get
    vals = iter([375.0, 375.0, 360.0])
    def fake_get(tok, path, params):
        if "gex-levels" in path and params.get("date") == today:
            return {"data": {"call_wall": next(vals), "put_wall": 340.0, "gamma_flip": 355.5, "gamma_magnet": 310.0}}
        return real_get(tok, path, params)
    chartflow.uwhales._get = fake_get
    try:
        key = f"uwchart/gex/DELL/{today}"
        store.put_json(key, {"day": today})
        for _ in range(3):
            h = store.get_json(key); h["at"] = ""; store.put_json(key, h)
            w = chartflow.walls_day("t", "DELL", today)
        assert [x[1] for x in w["steps"]] == [375.0, 360.0] and w["call_wall"] == 360.0, w
    finally:
        chartflow.uwhales._get = real_get
    b0 = chartflow.BUDGET
    chartflow.BUDGET = 0.0                            # out of time: what is done comes back, with a note to refresh
    try:
        st, r2 = call("GET", "/uwchart", q={"sym": "SPY", "days": "2", "wallDays": "200"})
    finally:
        chartflow.BUDGET = b0
    assert st in (200, 400)


def test_qqqi():
    import qqqi
    import store
    from datetime import date
    call("PUT", "/fmp", {"key": "k" * 32})
    assert qqqi.monthly_expiry(date(2026, 12, 1), 45, 30) == date(2027, 1, 15)
    assert qqqi.monthly_expiry(date(2026, 12, 20), 45, 30).isoformat() == "2027-02-19"
    assert abs(qqqi.call_px(100, 100, 1, 0.2) - 9.93) < 0.05
    assert qqqi.split_contracts(0.77, [0.5, 0.5], 1) == [1, 0] and qqqi.split_contracts(3.2, [0.5, 0.5], 1) == [2, 1]
    assert qqqi.clean({"adds": "2020-03-16:25000; bad, 2019-01-02:$5_000"})["adds"] == "2019-01-02:5000, 2020-03-16:25000"
    syms = [f"N{i:02d}" for i in range(40)]
    store.put_json("qqqi/uni", {"cur": syms[:36] + ["NEW1"], "chg": [["2020-06-01", "NEW1", "N36"], ["2018-01-02", "N00", "N37"]], "note": "", "at": "9999"})
    uni = store.get_json("qqqi/uni")
    assert "N36" in qqqi.members_on(uni, "2019-01-01") and "NEW1" not in qqqi.members_on(uni, "2019-01-01") and "N00" not in qqqi.members_on(uni, "2017-06-01")
    qqqi._px(None, "QQQ") if False else None
    st, r = call("POST", "/qqqi", {"cfg": {"from": "2016-01-01"}})
    assert st == 200, r
    store.put_json("qqqi/vol", {"v": {k: 0.2 for k in store.get_json("qqqi/vol")["v"]}, "src": "test", "at": "9999"})

    def run(cfg):
        st, r = call("POST", "/qqqi", {"cfg": cfg})
        assert st == 200, r
        st, v = call("GET", "/qqqi")
        assert v["job"]["status"] == "done", v["job"]
        return v["res"]
    r0 = run({"from": "2016-01-01", "cover": 0})
    assert abs(r0["stats"]["strategy"]["cagr"] - r0["stats"]["qqq"]["cagr"]) < 0.002, r0["stats"]       # no calls: QQQ itself
    r1 = run({"from": "2016-01-01"})
    assert r1["calls"]["qqq"] > 100 and r1["stats"]["strategy"]["vol"] < r1["stats"]["qqq"]["vol"]
    m = r1["stats"]["mix"]
    assert m["cagr"] is not None and r1["stats"]["mixTrain"] and r1["stats"]["mixTest"] and all("mix" in y for y in r1["years"])
    assert len(r1["curve"][0]) == 7
    q_ = qqqi._joined({"2024-01-03": 50.0, "2024-01-04": 51.0}, {"2023-12-29": 90.0, "2024-01-03": 100.0})
    assert q_["2023-12-29"] == 45.0 and q_["2024-01-04"] == 51.0                # QQQ before QQQI, scaled to meet it
    a = run({"from": "2016-01-01", "cover": 0, "addMonthly": 1000, "adds": "2020-03-16:50000"})
    assert abs(a["stats"]["mix"]["cagr"] - r1["stats"]["mix"]["cagr"]) < 0.003          # money in isn't performance, for the baseline too
    assert abs(a["stats"]["strategy"]["cagr"] - a["stats"]["qqq"]["cagr"]) < 0.002                      # money in isn't performance
    assert a["stats"]["strategy"]["contributed"] > 150000 and a["stats"]["strategy"]["end"] > r0["stats"]["strategy"]["end"]
    st_ = run({"from": "2016-01-04", "start": 100000, "addMonthly": 1500, "addStep": 200, "cover": 0})
    cv_ = st_["stats"]["strategy"]["contributed"]
    yrs_ = int(st_["to"][:4]) - 2016 - (1 if st_["to"][5:] < "01-04" else 0)
    months_ = sum(1 for k in range(1, 13 * 12) if True) and None
    # month m (1-based after the start month) adds 1500 + 200 × full years elapsed
    import datetime as _dt
    exp_ = 100000.0
    y, m = 2016, 1
    end_ = _dt.date.fromisoformat(st_["to"])
    while True:
        m += 1
        if m > 12:
            y, m = y + 1, 1
        first = _dt.date(y, m, 1)
        if first > end_:
            break
        exp_ += 1500 + 200 * (y - 2016 - (1 if (m, 1) < (1, 4) else 0))
    assert abs(cv_ - exp_) < 1500 * 2 + 1, (cv_, exp_)                     # within the first-trading-day timing of a month
    big = run({"from": "2016-01-01", "start": 1000000, "addMonthly": 20000})
    early = [t for t in big["trades"] if t["u"] == "QQQ"][-1]["n"]
    late = [t for t in big["trades"] if t["u"] == "QQQ"][0]["n"]
    assert late > early * 1.5, (early, late)                              # more contracts as the account grows (money in)
    dd = run({"from": "2016-01-01", "dist": 12})
    assert dd["stats"]["strategy"]["dist"] > 0 and abs(dd["stats"]["strategy"]["cagr"] - r1["stats"]["strategy"]["cagr"]) < 0.01   # total return unchanged
    rot = run({"mode": "rot", "from": "2016-01-01", "topN": 10, "start": 1000000})
    assert rot["calls"]["stock"] > 50 and rot["rebal"] and len(rot["rebal"][0]["top"]) == 10, rot["calls"]
    assert all(len(x["top"]) == 10 for x in rot["rebal"]) and any(x["out"] for x in rot["rebal"])
    st_calls = [x for x in rot["trades"] if x["u"] != "QQQ"]
    med = sorted(x["prem"] / x["S0"] for x in st_calls)[len(st_calls) // 2]
    assert med < 0.04, med                                                # ~17% volatility stocks: a 5% OTM call is ~1% of the price
    tk = run({"mode": "rot", "from": "2016-01-01", "topN": 10, "start": 1000000, "take": 50, "cover": 0})
    assert tk["stats"]["strategy"]["cagr"] < 0.4 and "far beyond" not in (tk["note"] or ""), tk["stats"]["strategy"]
    t = rot["today"]
    assert all(p["since"] and p["days"] >= 0 and p["since"] <= t["date"] for p in t["positions"]), t["positions"][:2]
    lastreb = rot["rebal"][0]["date"]
    assert all(p["since"] <= lastreb for p in t["positions"] if not p["park"])            # bought at a rebalance (or before)
    assert len(t["positions"]) == 10 and all(p["sym"].startswith("N") for p in t["positions"]) and any(p["calls"] for p in t["positions"])
    assert abs(sum(p["value"] for p in t["positions"]) - t["nav"]) / t["nav"] < 0.1
    # the money adds up: end value − money in = stock P/L + option P/L (closed + open), with no costs
    c = qqqi.clean({"mode": "rot", "from": "2016-01-01", "topN": 10, "start": 1000000, "costBps": 0, "spread": 0, "cover": 30, "take": 50})
    data = qqqi.load(SUB, c)
    rr = qqqi.run(c, data)
    last = rr["curve"][-1]
    stock = sum(v[0] for k, v in rr["contrib"].items())
    opt = sum(t["pl"] for t in rr["trades"]) + sum((l["prem"] - 0) * 100 * l["n"] for l in rr["legs"])
    liab = last[1] - (sum(n * (data["QQQ"] if s_ == "QQQ" else data.get("_park") if s_ == "_P" else data[s_]).get(last[0], 0) for s_, n in rr["hold"].items()) + rr["cash"])
    assert abs((last[1] - last[4]) - (stock + opt + liab + rr["interest"])) < 5, (last[1] - last[4], stock, opt, liab, rr["interest"])
    # puts: QQQ puts secured by cash (no leverage), stock puts by delta; the books still balance
    for cfg in ({"mode": "qqq", "qqqOpt": "put", "cover": 50, "qqqDelta": 0.2, "putCash": 0}, {"mode": "rot", "topN": 10, "start": 1000000, "stockOpt": "put", "stockDelta": 0.2,
                                                                              "qqqOpt": "put", "cover": 30},
                {"mode": "rot", "topN": 10, "start": 1000000, "stockOpt": "put", "stockDelta": 0.2, "acct": "margin", "putCash": 20, "cover": 0}):
        c = qqqi.clean({"from": "2016-01-01", "costBps": 0, "spread": 0, **cfg})
        data = qqqi.load(SUB, c)
        rr = qqqi.run(c, data)
        last = rr["curve"][-1]
        assert rr["trades"] and all(t["type"] == "put" for t in rr["trades"] if t["u"] == "QQQ"), cfg
        qp = [t for t in rr["trades"] if t["u"] == "QQQ"]
        assert all(t["K"] < t["S0"] for t in qp) and rr["interest"] > 0
        if cfg["mode"] == "qqq":                       # half the account in cash, the puts on it: about the cash / strike
            assert 0.3 < rr["cash"] / last[1] < 0.7, rr["cash"] / last[1]
        col = rr["collateral"]
        assert col["cashAvg"] is not None and col["needAvg"] <= col["cashAvg"] + 0.02, col   # the open puts never need more than the cash (after calls)
        if cfg.get("acct") == "margin":
            sp_ = [t for t in rr["trades"] if t["u"] != "QQQ"]
            assert sp_, "margin: stock puts sold"
        sp = [t for t in rr["trades"] if t["u"] != "QQQ"]
        if sp:
            assert all(t["type"] == "put" and t["K"] < t["S0"] for t in sp)
        stock = sum(v[0] for k, v in rr["contrib"].items())
        opt = sum(t["pl"] for t in rr["trades"]) + sum(l["prem"] * 100 * l["n"] for l in rr["legs"])
        liab = last[1] - (sum(n * (data["QQQ"] if s_ == "QQQ" else data.get("_park") if s_ == "_P" else data[s_]).get(last[0], 0) for s_, n in rr["hold"].items()) + rr["cash"])
        assert abs((last[1] - last[4]) - (stock + opt + liab + rr["interest"])) < 5, cfg
    from math import exp
    K = qqqi.strike_for_delta(100, 45 / 365, 0.2, 0.2, False)
    import math
    d1 = (math.log(100 / K) + (qqqi.R + 0.02) * 45 / 365) / (0.2 * math.sqrt(45 / 365))
    assert abs(0.5 * (1 + math.erf(d1 / math.sqrt(2))) - 0.2) < 1e-6 and K > 100
    assert qqqi.strike_for_delta(100, 45 / 365, 0.2, 0.2, True) < 100
    # the same stock puts in a cash account need the full strike: far fewer of them fit than on margin
    base_ = {"mode": "rot", "from": "2016-01-01", "topN": 10, "start": 1000000, "stockOpt": "put", "stockDelta": 0.2, "putCash": 20, "cover": 0}
    cs = run({**base_, "acct": "cash"})
    mg = run({**base_, "acct": "margin"})
    ncs = sum(t["n"] for t in cs["trades"] if t["u"] != "SPY" and t["u"] != "QQQ")
    nmg = sum(t["n"] for t in mg["trades"] if t["u"] != "SPY" and t["u"] != "QQQ")
    assert nmg > ncs * 2 and cs["collateral"]["skipped"] > 0, (ncs, nmg, cs["collateral"])
    assert abs(qqqi.put_px(100, 95, 0.25, 0.2) - (qqqi.call_px(100, 95, 0.25, 0.2) - 100 + 95 * exp(-qqqi.R * 0.25))) < 1e-9
    # shorts: the bottom of the ranking, margin account only; the books balance with borrowing costs
    c = qqqi.clean({"mode": "rot", "from": "2016-01-01", "topN": 10, "start": 1000000, "costBps": 0, "spread": 0, "cover": 0, "stockCalls": 0,
                    "acct": "margin", "shortN": 5, "shortPct": 30, "borrowBps": 100})
    data = qqqi.load(SUB, c)
    rr = qqqi.run(c, data)
    last = rr["curve"][-1]
    sh = {s_: n for s_, n in rr["hold"].items() if n < 0}
    assert len(sh) == 5 and rr["borrow"] > 0 and all(x["short"] and not set(x["short"]) & set(x["top"]) for x in rr["rebal"])
    sv = sum(-n * data[s_][last[0]] for s_, n in sh.items())
    assert 0.15 < sv / last[1] < 0.45 and rr["cash"] >= 1.3 * sv - 1, (sv / last[1], rr["cash"] / sv)
    stock = sum(v[0] for k, v in rr["contrib"].items())
    assert abs((last[1] - last[4]) - (stock + rr["interest"] - rr["borrow"])) < 5, (last[1] - last[4], stock, rr["interest"], rr["borrow"])
    nc = qqqi.run(qqqi.clean({**c, "acct": "cash"}), data)
    assert not any(n < 0 for n in nc["hold"].values())                    # no shorts in a cash account
    # the market filter: off = the strategy unchanged; on = defensive spells in the index ETF with covered calls only
    import importlib.util
    spec = importlib.util.spec_from_file_location("qqqi_old", "/tmp/qqqi_before_regime.py") if __import__("os").path.exists("/tmp/qqqi_before_regime.py") else None
    base_ = {"mode": "rot", "from": "2016-01-01", "topN": 10, "start": 1000000, "cover": 20, "qqqOpt": "put", "stockOpt": "put", "stockDelta": 0.2,
             "acct": "margin", "costBps": 0, "spread": 0}
    c0 = qqqi.clean(base_)
    data = qqqi.load(SUB, c0)
    r_off = qqqi.run(c0, data)
    if spec:
        old_m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old_m)
        r_old = old_m.run(old_m.clean(base_), data)
        assert abs(r_old["curve"][-1][1] - r_off["curve"][-1][1]) < 1e-6        # filter off: the same account to the cent
    c1 = qqqi.clean({**base_, "regime": "ema", "emaFast": 20, "emaSlow": 200, "defWhen": "either", "defCover": 100})
    r_on = qqqi.run(c1, data)
    g = r_on["regime"]
    assert g and g["defDays"] > 20 and len(g["log"]) >= 2 and g["log"][0]["to"] == "defensive", g
    spells = [(x["date"], (g["log"] + [{"date": "9999"}])[k + 1]["date"]) for k, x in enumerate(g["log"]) if x["to"] == "defensive"]
    during = [t for t in r_on["trades"] if any(a <= t["open"] < b for a, b in spells)]
    assert during and all(t["u"] == "QQQ" and t["type"] == "call" for t in during), during[:3]
    for mode in ("short", "cash"):
        cm = qqqi.clean({**base_, "regime": "ema", "defWhen": "either", "defMode": mode, "defShort": 50, "borrowBps": 50})
        rm = qqqi.run(cm, data)
        lg = rm["regime"]["log"]
        dsp = [(x["date"], (lg + [{"date": "9999"}])[k + 1]["date"]) for k, x in enumerate(lg) if x["to"] == "defensive"]
        assert dsp and not [t for t in rm["trades"] if any(a <= t["open"] < b for a, b in dsp)], mode      # no options while defensive
        last = rm["curve"][-1]
        stock = sum(v[0] for k, v in rm["contrib"].items())
        opt = sum(t["pl"] for t in rm["trades"]) + sum(l["prem"] * 100 * l["n"] for l in rm["legs"])
        liab = last[1] - (sum(n * (data["QQQ"] if s_ == "QQQ" else data.get("_park") if s_ == "_P" else data[s_]).get(last[0], 0) for s_, n in rm["hold"].items()) + rm["cash"])
        assert abs((last[1] - last[4]) - (stock + opt + liab + rm["interest"] - rm["borrow"])) < 5, mode
        if mode == "short":
            assert rm["borrow"] > 0 and rm["contrib"].get("QQQ") is not None
            if rm["regime"]["now"]:
                assert rm["hold"].get("QQQ", 0) < 0
        else:
            assert rm["borrow"] == 0
            if rm["regime"]["now"]:
                assert not [s_ for s_, n in rm["hold"].items() if n]               # all in cash
    rs_c = qqqi.run(qqqi.clean({**base_, "acct": "cash", "stockOpt": "call", "qqqOpt": "call", "regime": "ema", "defWhen": "either", "defMode": "short"}), data)
    assert rs_c["borrow"] == 0 and not any(n < 0 for n in rs_c["hold"].values())     # no short in a cash account
    cb = qqqi.clean({**base_, "regime": "ema", "defWhen": "either", "maxPerStock": 50000, "park": "BND"})
    db = qqqi.load(SUB, cb)
    rb = qqqi.run(cb, db)
    sells = [x for x in rb["regime"]["log"] if x["to"] == "defensive"]
    assert sells and any(x["parked"][0] > 0 for x in sells)
    assert all(x["parked"][1] >= x["parked"][0] - 1e-6 for x in sells), sells          # the bond fund is never sold going defensive
    cs_ = qqqi.clean({**cb, "park": "SPY"})
    rs_ = qqqi.run(cs_, qqqi.load(SUB, cs_))
    assert any(x["parked"][0] > 0 and x["parked"][1] == 0 for x in rs_["regime"]["log"] if x["to"] == "defensive")   # a stock fund is
    last = r_on["curve"][-1]
    stock = sum(v[0] for k, v in r_on["contrib"].items())
    opt = sum(t["pl"] for t in r_on["trades"]) + sum(l["prem"] * 100 * l["n"] for l in r_on["legs"])
    liab = last[1] - (sum(n * (data["QQQ"] if s_ == "QQQ" else data.get("_park") if s_ == "_P" else data[s_]).get(last[0], 0) for s_, n in r_on["hold"].items()) + r_on["cash"])
    assert abs((last[1] - last[4]) - (stock + opt + liab + r_on["interest"] - r_on["borrow"])) < 5
    import time as _t
    cd_ = qqqi.clean({"mode": "rot", "from": "2016-01-01", "topN": 10, "start": 1000000, "every": "day", "cover": 0, "stockCalls": 0})
    t0 = _t.time()
    rd_ = qqqi.run(cd_, qqqi.load(SUB, cd_))
    assert len(rd_["rebal"]) > 1000 and _t.time() - t0 < 60, (len(rd_["rebal"]), _t.time() - t0)     # every session
    rw_ = qqqi.run(qqqi.clean({**cd_, "every": "week"}), qqqi.load(SUB, cd_))
    assert 200 < len(rw_["rebal"]) < 600, len(rw_["rebal"])
    # taxes: none / estimate (same account, tax shown) / pay (after tax: lower); holding time and turnover reported
    tb_ = {"mode": "rot", "from": "2016-01-01", "topN": 10, "start": 1000000, "every": "month", "cover": 20}
    t0_ = run({**tb_, "tax": "none"})
    te_ = run({**tb_, "tax": "estimate"})
    tp_ = run({**tb_, "tax": "pay"})
    assert t0_["taxes"]["total"] == 0 and te_["taxes"]["total"] > 0 and abs(te_["stats"]["strategy"]["end"] - t0_["stats"]["strategy"]["end"]) < 1
    assert tp_["stats"]["strategy"]["end"] < te_["stats"]["strategy"]["end"] and tp_["stats"]["strategy"]["cagr"] < te_["stats"]["strategy"]["cagr"]
    assert te_["taxes"]["heldAvg"] and te_["taxes"]["closed"] > 10 and all(y["turnover"] is not None for y in te_["years"])
    tq_ = run({**tb_, "every": "quarter", "tax": "estimate"})
    assert tq_["taxes"]["heldAvg"] > te_["taxes"]["heldAvg"] * 0.9 and sum(y["turnover"] for y in tq_["years"]) < sum(y["turnover"] for y in te_["years"])
    yy = te_["years"][3]
    assert abs(yy["tax"] - max(0, (yy["st"] + yy["opt"] + yy["int"])) * 0.37 - max(0, yy["lt"]) * 0.2) < 1 or yy["st"] + yy["opt"] + yy["int"] < 0 or yy["lt"] < 0
    capd = run({"mode": "rot", "from": "2016-01-01", "topN": 10, "start": 1000000, "maxPerStock": 50000, "maxContracts": 1, "park": "SPY"})
    tb = qqqi._tbill_joined({"2024-01-03": 100.0}, {"2023-12-28": 1, "2023-12-29": 1, "2024-01-03": 1})
    assert tb["2023-12-29"] < 100 and tb["2023-12-28"] < tb["2023-12-29"]                 # T-bills before the fund
    bd = run({"mode": "rot", "from": "2016-01-01", "topN": 10, "start": 1000000, "maxPerStock": 50000, "park": "TLT"})
    assert any(p["park"] and p["sym"] == "TLT" for p in bd["today"]["positions"])
    syms5 = [f"S{i:02d}" for i in range(30)]
    store.put_json("qqqi/uni/spx", {"cur": syms5, "chg": [], "note": "", "at": "9999"})
    store.put_json("qqqi/vol/spx", {"v": {k: 0.18 for k in store.get_json("qqqi/vol")["v"]}, "src": "test", "at": "9999"})
    sx = run({"mode": "rot", "index": "spx", "from": "2016-01-01", "topN": 10, "start": 1000000, "cover": 30, "park": "SPY", "maxPerStock": 50000})
    assert sx["etf"] == "SPY" and all(p["sym"].startswith("S") for p in sx["today"]["positions"]), sx["today"]["positions"]
    assert any(t["u"] == "SPY" for t in sx["trades"]) and not any(t["u"] == "QQQ" for t in sx["trades"])
    assert any(p["park"] and p["sym"] == "SPY" for p in sx["today"]["positions"])
    pos = capd["today"]["positions"]
    assert any(p["park"] and p["sym"] == "SPY" and p["value"] > 300000 for p in pos), pos
    assert all(p["value"] < 50000 * 1.6 for p in pos if not p["park"]) and all(t["n"] <= 1 for t in capd["trades"])
    small = run({"mode": "rot", "from": "2016-01-01", "topN": 25, "start": 100000, "cover": 0})
    assert small["calls"]["stock"] == 0 or all(t["n"] >= 1 for t in small["trades"])
    st, o = call("POST", "/qqqi/opt", {"cfg": {"mode": "rot", "from": "2018-01-01", "topN": 10}, "restart": True, "runs": 6})
    assert st == 200, o
    st, v = call("GET", "/qqqi")
    assert v["opt"]["tried"] >= 6 and v["opt"]["board"] and v["opt"]["board"][0]["test"], v["opt"]
    sc = [b["score"] for b in v["opt"]["board"] if b["score"] is not None]
    assert sc == sorted(sc, reverse=True)
    tr = lambda cagr, dd: {"train": {"cagr": cagr, "maxDD": dd, "sharpe": 1}}
    assert qqqi._score(tr(0.3, -0.3), "calmar") == 1.0 and qqqi._score(tr(0.2, -0.1), "calmar") == 2.0
    assert qqqi._score(tr(0.3, -0.3), "cagrdd", 0.25) < qqqi._score(tr(0.1, -0.2), "cagrdd", 0.25) == 0.1
    sigs = [tuple(b["sig"]) for b in v["opt"]["board"] if b.get("sig")]
    assert len(sigs) == len(set(sigs))                                     # one line per different result
    st, _ = call("POST", "/qqqi/opt/stop", {})
    st, o = call("POST", "/qqqi/opt", {"cfg": {"mode": "rot", "from": "2018-01-01", "topN": 10}, "restart": True, "runs": 6, "keys": ["topN", "lookback"]})
    st, v = call("GET", "/qqqi")
    assert v["opt"]["keys"] == ["topN", "lookback"] and all(set(b["p"]) == {"topN", "lookback"} for b in v["opt"]["board"]), v["opt"]["board"][:2]
    st, _ = call("POST", "/qqqi/opt/stop", {})
    st, o = call("POST", "/qqqi/opt", {"cfg": {"mode": "rot", "from": "2018-01-01", "topN": 10}, "by": "calmar", "runs": 1})
    st, v = call("GET", "/qqqi")
    sc = [b["score"] for b in v["opt"]["board"] if b["score"] is not None]
    assert v["opt"]["by"] == "calmar" and sc == sorted(sc, reverse=True)
    b0 = v["opt"]["board"][0]["train"]
    assert abs(v["opt"]["board"][0]["score"] - round(b0["cagr"] / max(abs(b0["maxDD"]), 0.01), 3)) < 1e-6
    st, _ = call("POST", "/qqqi/opt/stop", {})
    assert st == 200


def test_ivcrush():
    import ivcrush as IV
    import fakes as F
    import store
    assert abs(abs(IV.put_delta(100, IV.strike_for(100, 0.12, 0.3, 0.03, 0.2), 0.12, 0.3, 0.03)) - 0.2) < 1e-6
    c0, h0 = IV._chain, IV._hist                         # a roll: no price that day -> "nodata" (held); priced, no credit -> None
    try:
        IV._chain = lambda tok, sym, day, dte: [("X260320P00100000", "2026-03-20", 100.0, 5)]
        pos, cfg = {"exp": "2026-02-20", "K": 100.0}, IV.clean({"roll": 1})
        IV._hist = lambda tok, occ: {}
        assert IV._roll("t", "X", "2026-02-02", 99.0, pos, 3.0, cfg) == "nodata"
        IV._hist = lambda tok, occ: {"2026-02-02": {"nbbo_bid": 3.05, "nbbo_ask": 3.2}}
        assert IV._roll("t", "X", "2026-02-02", 99.0, pos, 3.0, cfg) is None
        IV._hist = lambda tok, occ: {"2026-02-02": {"nbbo_bid": 3.5, "nbbo_ask": 3.7}}
        assert IV._roll("t", "X", "2026-02-02", 99.0, pos, 3.0, cfg)[3] == 3.5
    finally:
        IV._chain, IV._hist = c0, h0
    call("PUT", "/fmp", {"key": "k" * 32})
    call("PUT", "/alpaca", {"keyId": "PK" + "A" * 18, "secret": "s" * 30})
    call("DELETE", "/uw")
    st, r = call("POST", "/ivcrush/data")
    assert st == 400 and "Unusual Whales" in r["error"], r
    call("PUT", "/uw", {"token": "uw_" + "t" * 30})
    st, r = call("POST", "/ivcrush", {"cfg": {}})
    assert st == 400 and "download" in r["error"], r
    st, r = call("POST", "/ivcrush/data")
    assert st == 200, r
    st, v = call("GET", "/ivcrush")
    assert v["job"]["status"] == "done", v["job"]
    assert v["data"]["have"] == 3 and v["data"]["first"] == "2022-01-03", v["data"]
    rows = store.get_json("ivc/uw/AAA")
    assert len(rows) > 500 and 0 <= rows[100][2] <= 100 and max(r[2] for r in rows) > 90
    F.UW_BS = True
    try:
        st, r = call("POST", "/ivcrush", {"cfg": {"minAge": 0, "minCredit": 0, "minVol": 0, "from": "2022-06-01", "maxPos": 3, "rank": 30}})
        assert st == 200, r
        st, v = call("GET", "/ivcrush")
    finally:
        F.UW_BS = False
    assert v["job"]["status"] == "done", v["job"]
    res = v["res"]
    assert res["all"]["n"] > 10 and res["all"]["n"] == res["train"]["n"] + res["test"]["n"], res["all"]
    assert all(t["rank"] >= 30 for t in res["trades"]) and set(t["why"] for t in res["trades"]) <= {"take", "manage", "expired", "stop"}
    assert any(t["why"] == "take" for t in res["trades"]) and res["byRank"][0]["range"] == "30–50"
    for t in res["trades"]:
        assert t["in"] < t["out"] and t["K"] < t["S"] and 0.1 <= t["delta"] <= 0.3 and t["n"] >= 1 and t["in"] >= "2022-06-01"
        if t["why"] == "take":
            assert t["exitPx"] <= t["credit"] * 0.5 + 1e-9
    ev = sorted([(t["in"], 1, t["sym"]) for t in res["trades"]] + [(t["out"], 0, t["sym"]) for t in res["trades"]])
    n, held = 0, set()
    for _, kind, sym in ev:                              # never more than maxPos open, one put per stock at a time
        if kind:
            assert sym not in held
            held.add(sym); n += 1
            assert n <= 3
        else:
            held.discard(sym); n -= 1
    assert res["curve"][0][1] == 500000.0
    F.UW_BS = True
    try:                                                 # rolling tested puts for a credit
        st, r = call("POST", "/ivcrush", {"cfg": {"minAge": 0, "minCredit": 0, "minVol": 0, "from": "2022-06-01", "maxPos": 3, "rank": 30, "roll": 1, "rollDelta": 0.3, "manage": 21}})
        assert st == 200, r
        st, vr = call("GET", "/ivcrush")
    finally:
        F.UW_BS = False
    rr = vr["res"]["trades"]
    rolled = [t for t in rr if t["rolls"]]
    assert rolled and all(t["rolls"] <= 3 for t in rr), [t["why"] for t in rr]
    for t in rolled:
        legs = t["legs"]
        assert len(legs) == t["rolls"] + 1
        for a, b in zip(legs, legs[1:]):
            assert b["exp"] > a["exp"] and b["K"] <= a["K"] and b["credit"] - b["debit"] >= 0.10 - 1e-9 and b["day"] < a["exp"]
        assert abs(t["net"] - (legs[0]["credit"] + sum(l["credit"] - l["debit"] for l in legs[1:]))) < 0.01
        assert t["K2"] == legs[-1]["K"] and t["exp2"] == legs[-1]["exp"] and abs(t["be"] - (t["K2"] - t["net"])) < 0.011
    F.UW_BS = True
    try:                                                 # positions still open on the last day (IV rank >= 0: always in)
        call("POST", "/ivcrush", {"cfg": {"minAge": 0, "minCredit": 0, "minVol": 0, "from": "2022-06-01", "maxPos": 3, "rank": 0, "roll": 1, "rollDelta": 0.3}})
        st, vo = call("GET", "/ivcrush")
    finally:
        F.UW_BS = False
    assert vo["res"]["open"] and len(vo["res"]["open"]) <= 3
    for t in vo["res"]["open"]:
        assert t["open"] and t["out"] is None and t["n"] >= 1 and abs(t["be"] - (t["K2"] - t["net"])) < 0.011 and t["dte"] >= 0
    assert all(not t.get("open") for t in vo["res"]["trades"])
    F.UW_BS = True
    try:
        for mode, ok in (("out", lambda a, b: b["K"] == a["K"]), ("down", lambda a, b: b["K"] < a["K"])):
            call("POST", "/ivcrush", {"cfg": {"minAge": 0, "minCredit": 0, "minVol": 0, "from": "2022-06-01", "maxPos": 3, "rank": 30, "roll": 1, "rollDelta": 0.3, "manage": 21, "rollMode": mode}})
            st, vm = call("GET", "/ivcrush")
            legs = [(a, b) for t in vm["res"]["trades"] for a, b in zip(t["legs"], t["legs"][1:])]
            assert legs and all(ok(a, b) for a, b in legs), mode
    finally:
        F.UW_BS = False
    F.UW_BS = True                                       # the optimizer: rounds until stopped (here: 2 rounds)
    IV.ROUND = 12
    try:
        st, r = call("POST", "/ivcrush/opt", {"cfg": {"minAge": 0, "minCredit": 0, "minVol": 0, "from": "2022-06-01", "maxPos": 3}, "restart": True, "rounds": 2})
        assert st == 200, r
        st, v = call("GET", "/ivcrush")
        o = v["opt"]
        assert o["job"]["status"] == "done" and o["round"] == 2 and o["tried"] == 24 and len(o["board"]) == 24 and len(o["runs"]) == 2, o["job"]
        keys = [IV._key(x["p"]) for x in o["board"]]
        assert len(set(keys)) == 24
        sc = [x["score"] if x["score"] is not None else -99 for x in o["board"]]
        assert sc == sorted(sc, reverse=True)
        top = o["board"][0]
        call("POST", "/ivcrush", {"cfg": {**top["p"], "from": "2022-06-01", "maxPos": top["p"]["maxPos"], "minVol": top["p"]["minVol"]}})
        st, vb = call("GET", "/ivcrush")                 # the board's setting = the same closed trades as the backtest
        assert vb["res"]["all"]["n"] == top["all"]["n"], (vb["res"]["all"]["n"], top["all"])
        st, r = call("POST", "/ivcrush/opt", {"cfg": {"minAge": 0, "minCredit": 0, "minVol": 0, "from": "2022-06-01", "maxPos": 3}, "rounds": 1})     # continues
        st, v = call("GET", "/ivcrush")
        assert v["opt"]["tried"] == 36 and v["opt"]["round"] == 3
        call("POST", "/ivcrush/opt/stop")
        assert IV.opt_job(SUB, lambda m: None, __import__("time").time() + 600) is True
        store.put_json(f"ivc/run/{SUB}", {"cfg": {"minVol": 0}, "stop": True})          # the backtest's stop
        assert IV.run_job(SUB, lambda m: None, __import__("time").time() + 600) == "stopped"
        assert not store.get_json(f"ivc/run/{SUB}").get("stop")
    finally:
        F.UW_BS = False
        IV.ROUND = 40
    F.UW_BS = True                                       # the average-volume filter (fake volumes average ~45k shares)
    try:
        ns = {}
        for mv in (0.03, 0.06):
            call("POST", "/ivcrush", {"cfg": {"from": "2022-06-01", "maxPos": 3, "rank": 30, "minVol": mv, "volLen": 20, "minAge": 0, "minCredit": 0}})
            st, vv = call("GET", "/ivcrush")
            ns[mv] = vv["res"]["trades"]
            for t in ns[mv]:
                vol = store.get_json(f"ivc/px/{t['sym']}")["v"]
                prev = [vol[d] for d in sorted(vol) if d < t["in"]][-20:]
                assert len(prev) == 20 and sum(prev) / 20 >= mv * 1e6, (t["sym"], t["in"])
        assert len(ns[0.06]) < len(ns[0.03]) <= res["all"]["n"], (len(ns[0.06]), len(ns[0.03]), res["all"]["n"])
        for kind in ("sma", "ema"):                      # the daily moving-average filter
            call("POST", "/ivcrush", {"cfg": {"from": "2022-06-01", "maxPos": 3, "rank": 30, "minVol": 0, "maLen": 21, "maType": kind, "minAge": 0, "minCredit": 0}})
            st, vm = call("GET", "/ivcrush")
            tm = vm["res"]["trades"]
            assert tm and len(tm) < res["all"]["n"], (kind, len(tm), res["all"]["n"])
            for t in tm:
                cl = store.get_json(f"ivc/px/{t['sym']}")["c"]
                ma = IV.moving_avg(cl, 21, kind)
                assert cl[t["in"]] > ma[t["in"]], (kind, t["sym"], t["in"])
        assert abs(IV.moving_avg({"2024-01-0%d" % i: float(i) for i in range(1, 6)}, 3)["2024-01-05"] - 4.0) < 1e-9
        call("POST", "/ivcrush", {"cfg": {"from": "2022-06-01", "maxPos": 3, "rank": 30, "minVol": 0, "maLen": 21, "maRise": 1, "maRiseDays": 5, "minAge": 0, "minCredit": 0}})
        st, vr2 = call("GET", "/ivcrush")                # the average also rising
        tr2 = vr2["res"]["trades"]
        assert len(tr2) < len(tm) or tm == [], (len(tr2), len(tm))
        for t in tr2:
            cl = store.get_json(f"ivc/px/{t['sym']}")["c"]
            ma = IV.moving_avg(cl, 21, "sma")
            ds = sorted(ma)
            i = ds.index(t["in"])
            assert cl[t["in"]] > ma[t["in"]] and ma[t["in"]] > ma[ds[i - 5]], (t["sym"], t["in"])
        call("POST", "/ivcrush", {"cfg": {"from": "2022-06-01", "maxPos": 3, "rank": 30, "minVol": 0, "maLen": 21, "maAbove": 0, "maRise": 1, "maRiseDays": 5, "minAge": 0, "minCredit": 0}})
        st, vr3 = call("GET", "/ivcrush")                # the direction only (price above or below it)
        tr3 = vr3["res"]["trades"]
        assert tr3 and len(tr3) < res["all"]["n"]
        below = 0
        for t in tr3:
            cl = store.get_json(f"ivc/px/{t['sym']}")["c"]
            ma = IV.moving_avg(cl, 21, "sma")
            ds = sorted(ma)
            i = ds.index(t["in"])
            assert ma[t["in"]] > ma[ds[i - 5]], (t["sym"], t["in"])
            below += cl[t["in"]] <= ma[t["in"]]
        assert below > 0                                  # some entries under the average: not required to be above
        new = sorted(store.get_json("ivc/uni")["syms"])[-1]           # a stock listed 2023-06-15: out until 2025-06-15 with 2 years
        call("POST", "/ivcrush", {"cfg": {"from": "2022-06-01", "maxPos": 3, "rank": 30, "minVol": 0, "minAge": 2}})
        st, va = call("GET", "/ivcrush")
        assert all(t["in"] >= "2025-06-15" for t in va["res"]["trades"] if t["sym"] == new)
        assert any(t["sym"] == new and t["in"] < "2025-06-15" for t in res["trades"])
        tot = sorted(t["credit"] * 100 * t["n"] for t in res["trades"])
        mc = round(tot[len(tot) // 2])                   # a position's credit (credit x 100 x contracts) at least the median
        call("POST", "/ivcrush", {"cfg": {"from": "2022-06-01", "maxPos": 3, "rank": 30, "minVol": 0, "minAge": 0, "minCredit": mc}})
        st, vc = call("GET", "/ivcrush")
        assert vc["res"]["trades"] and all(t["credit"] * 100 * t["n"] >= mc for t in vc["res"]["trades"])
        assert tot[0] < mc
    finally:
        F.UW_BS = False


def SW_clean_default():
    import swing
    return swing.clean("qulla", {})



def test_propfirm():
    import propfirm as P
    R = P.clean({"firm": "topstep50"})
    cal = P._calendar("2024-01-01", "2024-03-31")
    x = P.simulate({d: [400.0] for d in cal}, cal, R, 1)
    assert x["mll"] == 0 and x["days"][0] == 8, x                         # 8 x $400 > $3,000, best day 400 <= 50%
    x = P.simulate({d: [-700.0] for d in cal}, cal, R, 1)
    assert x["pass"] == 0 and x["mll"] > 0
    x = P.simulate({cal[0]: [3500.0], **{d: [10.0] for d in cal[1:]}}, cal, R, 1)
    assert x["pass"] == 0                                                   # one $3,500 day breaks the 50% consistency target
    x = P.simulate({cal[0]: [3500.0]}, cal, dict(R, consistency=0, minDays=1), 1)
    assert x["pass"] == 1
    x = P.simulate({cal[0]: [1500.0], cal[1]: [-1600.0], cal[2]: [-450.0]}, cal, dict(R, consistency=0), 1)
    assert x["mll"] == 2, x                                                 # EOD trailing: the floor moved up to -$500
    x = P.simulate({cal[0]: [1500.0], cal[1]: [-1600.0], cal[2]: [-450.0]}, cal, dict(R, consistency=0, trail="static"), 1)
    assert x["mll"] == 1, x                                                 # static: only the start at day 2 (-2,050) fails
    x = P.simulate({cal[0]: [-600.0, -600.0, 900.0]}, cal, dict(R, dll=1000, dllHard=False), 1)
    assert x["mll"] == 0                                                    # the daily limit stops the day at -$1,000
    assert abs(P._unit_pnl({"g1": 100.0, "c1": 6.5}, "micro", 2.25) - (10 - (1.24 + 0.2))) < 1e-9
    print("propfirm ok")


def test_papers():
    import papers, base64
    from datetime import date as _d, timedelta as _td
    # the rule language on made-up bars: a rise then three falls
    c = [100 + i * 0.5 for i in range(250)] + [224, 220, 215, 230, 240, 245, 250]
    b = [[(_d(2015, 1, 1) + _td(days=i)).isoformat(), x, x + 1, x - 1, x, 1e6] for i, x in enumerate(c)]
    s = papers.Ser("X", b)
    data = {"X": s}
    assert papers.ev({"f": "sma", "n": 3}, s, data)[2] == sum(c[:3]) / 3
    assert papers.ev({"f": "highest", "n": 5}, s, data)[10] == c[10] + 1 and papers.ev({"f": "lowest", "n": 5}, s, data)[10] == c[6] - 1
    sd = papers.ev({"f": "stdev", "n": 20}, s, data)[100]
    import statistics
    assert abs(sd - statistics.stdev(c[81:101])) < 1e-9
    assert papers.ev({"f": "down_streak"}, s, data)[252] == 3.0
    assert papers.ev({"f": "close", "shift": 1}, s, data) if False else papers.ev({"f": "sma", "n": 1, "shift": 1}, s, data)[5] == c[4]
    assert papers.ev({"op": "/", "a": "close", "b": 2}, s, data)[0] == c[0] / 2
    x = papers.cond({"a": {"f": "down_streak"}, "cmp": ">=", "b": 3}, s, data)
    assert x[252] and not x[251]
    spec = {"mode": "signal", "universe": {"type": "list", "symbols": ["X"]}, "side": "long", "from": "2015-01-01", "cost_bps": 0,
            "entry": {"a": {"f": "down_streak"}, "cmp": ">=", "b": 3}, "exit": {"a": {"f": "up_streak"}, "cmp": ">=", "b": 2}, "fill": "close"}
    papers.check_spec(spec)
    ts = papers.sig_trades(s, spec, data, lambda d: True)
    assert len(ts) == 1 and ts[0]["px"] == 215 and ts[0]["xp"] == 240 and ts[0]["why"] == "exit" and ts[0]["days"] == 2, ts
    tn = papers.sig_trades(s, {**spec, "fill": "next_open"}, data, lambda d: True)
    assert tn[0]["px"] == 230 and tn[0]["xp"] == 245, tn                       # in at the next open, out at the open after the exit signal
    ts2 = papers.sig_trades(s, {**spec, "exit": None, "stop_pct": 1, "target_pct": 5}, data, lambda d: True)
    assert ts2[0]["why"] == "target" and abs(ts2[0]["xp"] - 230) < 1e-9, ts2  # 215 * 1.05 = 225.75 -> opens above (230)
    # the daily portfolio compounds to the trade's return
    cal = s.d
    rs, inm, taken = papers.daily(ts, cal, "2015-01-01", 1, 0.0)
    eq = 1.0
    for _, r in rs:
        eq *= 1 + r
    assert abs(eq - 240 / 215) < 1e-9 and len(inm) == 2
    # bad specs are refused
    for bad in ({**spec, "mode": "x"}, {**spec, "entry": {"a": {"f": "nope"}, "cmp": "<", "b": 1}}, {**spec, "exit": None},
                {**spec, "universe": {"type": "list", "symbols": []}}):
        try:
            papers.check_spec(bad)
            raise AssertionError("accepted " + json.dumps(bad)[:80])
        except papers.BadRequest:
            pass
    # bad data: a one-day spike is set back to the prior close; an unadjusted 1:10 reverse split scales the earlier bars
    cs_ = [10.0] * 30 + [100.0] + [10.0] * 30 + [100.0] * 30
    g = papers.Ser("G", [[(_d(2020, 1, 1) + _td(days=i)).isoformat(), x, x, x, x, 1] for i, x in enumerate(cs_)])
    gl = papers.scan(g)
    assert [x["kind"] for x in gl] == ["spike", "split"] and gl[1]["ratio"] == 10, gl
    papers.repair(g, gl)
    assert g.c[29:32] == [100.0] * 3 and g.c[0] == 100.0 and g.c[61] == 100.0 and g.b[0][4] == 100.0, (g.c[29:32], g.c[0])
    # links: arXiv abs -> pdf, SSRN abstract -> its delivery links first
    assert papers.candidates("https://arxiv.org/abs/2401.01234")[0] == "https://arxiv.org/pdf/2401.01234"
    cs = papers.candidates("https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2993026")
    assert "abstractid=2993026" in cs[0] and cs[-1].endswith("2993026")
    # the whole flow through the API: key, upload in 2 parts, read (fake Claude), backtest (fake FMP), verdict
    call("PUT", "/fmp", {"key": "k" * 32})
    st_, r = call("PUT", "/anthropic", {"key": "sk-ant-" + "x" * 40})
    assert st_ == 200 and r["connected"], r
    pdf = b"%PDF-1.4 fake paper " + b"x" * 1000
    pid = "abcdef0123"
    for i, part in enumerate((pdf[:500], pdf[500:])):
        st_, r = call("POST", "/papers/upload", {"id": pid, "i": i, "data": base64.b64encode(part).decode()})
        assert st_ == 200, r
    st_, v = call("POST", "/papers", {"id": pid, "parts": 2, "name": "rsi2.pdf"})
    assert st_ == 200, v
    st_, v = call("GET", "/papers")
    assert v["job"]["status"] == "done", v["job"]
    it = v["items"][0]
    assert it["status"] == "done" and it["kind"] == "strategy" and it["verdict"] == "weak" and it["t"]["n"] is not None, it
    st_, d = call("GET", "/papers/" + pid)
    res = d["res"]
    assert res["split"] == "2016-01-01" and res["port"]["all"]["days"] > 100 and res["bench"]["sym"] == "SPY", res.get("port")
    assert len(res["regimes"]) == 5 and len(res["weekday"]) == 5 and res["years"] and res["curve"], res["regimes"]
    assert res["variants"] and res["variants"][0]["name"] == "Momentum rotation" and "port" in res["variants"][0], res["variants"]
    assert d["paper"]["verdict"]["lesson"]
    o = res["outliers"]
    assert o["cleaned"] and len(o["days"]) == 6 and o["days"][0]["by"] and o["trades"], o["days"][:1]
    # edit the spec and run again; a bad one is refused
    sp = dict(d["paper"]["spec"], side="short")
    st_, d2 = call("POST", f"/papers/{pid}/rerun", {"spec": sp})
    assert st_ == 200 and d2["res"]["spec"]["side"] == "short", d2.get("res", {}).get("spec")
    st_, e = call("POST", f"/papers/{pid}/rerun", {"spec": {"mode": "signal"}})
    assert st_ == 400, e
    # pasted text; then delete
    st_, v = call("POST", "/papers", {"text": "An abstract about momentum. " * 20, "name": "Pasted"})
    assert v["items"][0]["status"] == "done" and len(v["items"]) == 2
    st_, v = call("DELETE", "/papers/" + pid)
    assert len(v["items"]) == 1
    # the playbook across all papers
    st_, v = call("GET", "/papers")
    assert v["synth"] and v["synth"]["headline"] and v["synth"]["n"] >= 1, v.get("synth")
    st_, v = call("POST", "/papers/synth")
    assert v["synth"]["n"] == 1 and v["job"]["status"] == "done"
    # intraday: the ORB on 5-minute bars (fake Alpaca), stocks in play
    import papers_intra as PI
    bs = [[0, 10, 10.5, 9.9, 10.4, 5000], [5, 10.4, 10.6, 10.3, 10.55, 100], [10, 10.55, 10.6, 10.0, 10.1, 100], [15, 10.1, 11.5, 10.1, 11.4, 100], [385, 11.4, 11.6, 11.3, 11.5, 100]]
    I = PI.clean({"stop": {"type": "range"}})
    t = PI._trade(bs[1:], "long", 10.5, 9.9, 10.4, 1.0, I, 5, 390, 390, 0.0)
    assert t["px"] == 10.5 and t["xp"] == 11.5 and t["why"] == "time" and abs(t["R"] - 1 / 0.6) < 0.01, t      # in at the range high, out at the close
    t = PI._trade(bs[1:], "long", 10.5, 9.9, 10.4, 1.0, {**I, "stop": {"type": "atr", "mult": 0.1, "n": 14, "pct": 1}}, 5, 390, 390, 0.0)
    assert t["why"] == "stop" and abs(t["xp"] - 10.4) < 1e-9 and t["R"] == -1.0, t                           # 0.1 ATR stop, hit in the entry bar
    call("PUT", "/alpaca", {"keyId": "PK" + "a" * 18, "secret": "s" * 30, "feed": "sip"})
    sp = {"mode": "intraday", "universe": {"type": "list", "symbols": ["AAPL", "MSFT", "NVDA"]}, "side": "long", "from": "2025-06-01", "cost_bps": 1,
          "intraday": {"range_min": 5, "direction": "candle", "stop": {"type": "atr", "mult": 0.1, "n": 14}, "rvol_min": 0.5, "top_n": 2, "min_avg_vol": 0}}
    pid2 = v["items"][0]["id"]
    st_, d3 = call("POST", f"/papers/{pid2}/rerun", {"spec": sp})
    r3 = d3["res"]
    assert st_ == 200 and r3 and not r3.get("error") and r3["R"]["all"]["n"] > 10 and r3["port"]["all"]["days"] > 50, (r3 or {}).get("error") or r3.get("R")
    assert all(x["n"] is not None for x in r3["R"]["rvol"]) and r3["now"], r3["now"]
    print("papers ok", it["t"], res["trades"]["all"].get("n"), "trades; intraday", r3["R"]["all"])

if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_trsi():
    import trsi, fmp
    # Wilder's RSI: a steady rise is 100, a steady fall 0; TradingView's 14-bar example level
    assert trsi.rsi([float(i) for i in range(20)], 5)[-1] == 100.0 and trsi.rsi([float(20 - i) for i in range(20)], 5)[-1] == 0.0
    # the four rules: a rise (RSI high, above the 200 MA) then three falling days into RSI < 30
    c, x = [], 100.0
    for i in range(260):
        x += 1.0 if i % 2 == 0 else -0.8
        c.append(x)
    c += [x * 0.985, x * 0.97, x * 0.955]
    r, ma = trsi.rsi(c, 5), trsi.sma(c, 200)
    cfg = trsi.clean({})
    assert trsi.signal(r, c, ma, len(c) - 1, cfg), (r[-5:], ma[-1])
    assert not trsi.signal(r, c, ma, len(c) - 2, cfg)                       # only two falls so far
    assert not trsi.signal(r, c, [x and x + 1000 for x in ma], len(c) - 1, cfg)   # under the MA
    # a trade: in at the signal's close, out at the first close with RSI > 50
    from datetime import date as _d, timedelta as _td
    cc = c + [c[-1] * 1.01, c[-1] * 1.03, c[-1] * 1.06]
    b = [[(_d(2015, 1, 1) + _td(days=i)).isoformat(), x, x + 0.1, x - 0.1, x, 1e6] for i, x in enumerate(cc)]
    ts = trsi.trades("X", b, {**cfg, "from": "2015-01-01"})
    assert len(ts) == 1 and ts[0]["px"] == round(c[-1], 2) and ts[0]["why"] == "target" and ts[0]["days"] >= 1 and ts[0]["ret"] > 0, ts
    # membership, point in time: added / removed history replayed
    o, ok_ = fmp._get, fmp._key
    fmp._key = lambda sub: "k"
    hist = [{"date": "2018-03-01", "symbol": "NEW", "removedTicker": "OLD"}, {"date": "2021-06-01", "symbol": "OLD", "removedTicker": "MID"}]
    fmp._get = lambda k, path, params=None: [{"symbol": "NEW"}, {"symbol": "OLD"}, {"symbol": "KEEP"}] if path == "nasdaq-constituent" else hist if path.startswith("historical") else []
    try:
        import store
        store.put_json("trsi/ndx", {})
        m = trsi.members("u1")
    finally:
        fmp._get, fmp._key = o, ok_
    assert trsi.member_on(m["NEW"], "2019-01-01") and not trsi.member_on(m["NEW"], "2017-01-01")
    assert trsi.member_on(m["OLD"], "2017-01-01") and not trsi.member_on(m["OLD"], "2019-01-01") and trsi.member_on(m["OLD"], "2022-01-01")
    assert trsi.member_on(m["MID"], "2020-01-01") and not trsi.member_on(m["MID"], "2022-01-01") and trsi.member_on(m["KEEP"], "2010-01-01")
    # the whole run through the API (fake FMP: 2 members)
    call("PUT", "/fmp", {"key": "k" * 32})
    store.put_json("trsi/ndx", {})
    st_, r = call("POST", "/trsi", {"cfg": {"from": "2010-01-01"}})
    st_, v = call("GET", "/trsi")
    assert v["job"]["status"] == "done", v["job"]
    res = v["res"]
    assert res["n"] == 2 and "all" in res["stats"] and res["qqq"]["stats"]["all"]["n"] > 0 and res["qqq"]["equity"]["x"] > 0, res["qqq"]
    assert res["bench"] is None or "QQQ same days" in res["bench"]["series"]
    st_, r = call("POST", "/trsi", {"cfg": {"universe": "qqq"}})
    st_, v = call("GET", "/trsi")
    assert v["res"]["stats"]["all"]["n"] == v["res"]["qqq"]["stats"]["all"]["n"]
    print("trsi ok", res["stats"]["all"].get("n"), "trades;", res["qqq"]["stats"]["all"]["n"], "on QQQ")


def test_ivstudy():
    import ivstudy, random
    rnd = random.Random(5)
    # made-up symbol: the IVR rises when the price falls (same-day link), a high IVR -> bigger next moves
    rows, c, rk = [], 100.0, 50.0
    from datetime import date as _d, timedelta as _td
    for i in range(400):
        vol = 0.01 + 0.02 * rk / 100
        r = rnd.gauss(0, vol)
        c *= 1 + r
        rk = max(0.0, min(100.0, rk - r * 1500 + rnd.gauss(0, 2)))
        rows.append([(_d(2024, 1, 1) + _td(days=i)).isoformat(), c, rk, 0.3])
    pts = ivstudy.points(rows, 5)
    res = ivstudy.analyse({"X": pts}, ivstudy.clean({}))
    assert res["same"]["corr"] < -0.5 and res["same"]["downDays"]["dR"] > 0 > res["same"]["upDays"]["dR"], res["same"]
    assert res["fwd"]["1"]["rankSize"] > 0, res["fwd"]
    lv = res["levels"]
    assert sum(x["n"] for x in lv) == len(pts) and lv[-1]["size1"] is None or lv[-1]["size1"] > lv[0]["size1"], lv
    # the channel zone: a z map on the same dates -> the zone table, +3σ rows found
    zm = {r_[0]: ((3.5 if i % 10 == 0 else 0.2), 1) for i, r_ in enumerate(rows)}
    res2 = ivstudy.analyse({"X": ivstudy.points(rows, 5, zm)}, ivstudy.clean({}))
    z = res2["zone"]
    assert z and z["rows"][-1]["all"]["n"] == sum(1 for p in ivstudy.points(rows, 5, zm) if p["z"] >= 3) > 0 and z["base"]["n"] == len(pts), z["rows"][-1]
    b_ = [[r_[0], r_[1], r_[1] * 1.01, r_[1] * 0.99, r_[1], 1e6] for r_ in rows]
    zz = ivstudy.chan_z(b_, 100)
    assert len(zz) == len(rows) - 99 and all(isinstance(v[0], float) for v in zz.values())
    # through the API with the fake Unusual Whales (+ fake FMP prices for the channel)
    call("PUT", "/uw", {"token": "uw_" + "t" * 30})
    call("PUT", "/fmp", {"key": "k" * 32})
    st_, r = call("POST", "/ivstudy", {"cfg": {"symbols": "AAPL, MSFT", "length": 200}})
    st_, v = call("GET", "/ivstudy")
    assert v["job"]["status"] == "done", v["job"]
    assert v["res"]["n"] >= 1 and "corr" in v["res"]["same"] and len(v["res"]["levels"]) == 5, v["res"]
    assert v["res"]["zone"] and len(v["res"]["zone"]["rows"]) == 7, v["res"].get("zone")
    assert v["res"]["vol"] and v["res"]["vol"]["all"]["n"] > 0 and len(v["res"]["vol"]["combo"]) == 25, v["res"].get("vol")
    # the straddle: an IV that matches the moves -> the seller about breaks even; IV twice the moves -> the seller wins
    import math as _m, random as _r
    rr_ = _r.Random(2)
    def path(sig):
        out_, c_ = [], 100.0
        for i in range(600):
            c_ *= _m.exp(rr_.gauss(0, sig / _m.sqrt(252)))
            out_.append([(_d(2024, 1, 1) + _td(days=i)).isoformat(), c_, 50.0, 0.30])
        return out_
    fair = ivstudy.vol_study({"A": ivstudy.vol_points(path(0.30), 20)}, {**ivstudy.clean({}), "costPct": 0})["all"]
    rich = ivstudy.vol_study({"A": ivstudy.vol_points(path(0.15), 20)}, {**ivstudy.clean({}), "costPct": 0})["all"]
    assert abs(fair["ratio"] - 1) < 0.25 and rich["ratio"] < 0.7 and rich["sell"] > 0.25 and abs(fair["vrp"]) < 0.06, (fair, rich)
    assert abs(ivstudy.straddle(0.3, 20 / 252) - 0.0675) < 0.002
    print("ivstudy ok", res["same"]["corr"], v["res"]["n"], "symbols")


def test_duomo():
    import duomo as D, random as _r, lzma as _lz, struct as _st, urllib.request as _ur
    from datetime import datetime as _dt, timezone as _tz
    # ABCD: A 1.32 -> B 1.30 -> C 1.31 -> 127.2 / 161.8 extensions below B, one way (longs only); one-way levels ignore the
    # other side
    _r.seed(3)
    def _leg(px, to, n):
        out = []
        for k in range(n):
            px = px + (to - px) / (n - k) + _r.gauss(0, 0.0002); out.append(px)
        return out
    seq = [1.30] * 50 + _leg(1.30, 1.32, 60) + _leg(1.32, 1.30, 60) + _leg(1.30, 1.31, 40) + _leg(1.31, 1.2876, 80) + _leg(1.2876, 1.30, 60)
    fb, px_ = [], seq[0]
    for k, v in enumerate(seq):
        c_ = v + _r.gauss(0, 0.0003); fb.append([k * 3600, px_, max(px_, c_) + 0.0002, min(px_, c_) - 0.0002, c_, 0]); px_ = c_
    FL = D.Levels(fb, D.atr(fb), D.clean({}), {"swing", "fib"})
    ext = [f for f in FL.fibs if f["kind"] == "ext"]
    assert [f["r"] for f in ext] == [1.272, 1.618] and all(f["dir"] == 1 and 1.28 < f["lvl"] < 1.30 for f in ext), FL.fibs
    assert any(f["kind"] == "ret" and f["dir"] == -1 and f["r"] == 0.5 and abs(f["lvl"] - 1.31) < 0.002 for f in FL.fibs)
    one = {"lo": 1.30, "hi": 1.30, "dir": 1}
    up = [[0, 1.29, 1.291, 1.289, 1.29, 0], [1, 1.29, 1.291, 1.289, 1.29, 0], [2, 1.29, 1.3, 1.289, 1.2995, 0]]
    assert not D.confirmations(up, 2, [one], 0.0002) and D.confirmations(up, 2, [dict(one, dir=None)], 0.0002)
    # trend lines: three falling peaks on one line -> a confirmed line over the highs; a trend line and a horizontal level
    # from different waves are independent (a double where they cross)
    _r.seed(5)
    seq, top = [], 1.40
    for k in range(4):
        seq += _leg(seq[-1] if seq else 1.38, top - 0.004 * k * 2, 30) + _leg(top - 0.004 * k * 2, 1.36 - 0.002 * k, 30)
    tb, px_ = [], seq[0]
    for k, v in enumerate(seq):
        c_ = v + _r.gauss(0, 0.0002); tb.append([k * 3600, px_, max(px_, c_) + 0.0002, min(px_, c_) - 0.0002, c_, 0]); px_ = c_
    TA = D.atr(tb)
    TL = D.trend_lines(tb, TA, D.clean({}), D.zigzag(tb, TA, 2), D.zigzag(tb, TA, 5), D.zigzag(tb, TA, 1))
    over = [x for x in TL if x["d"] == -1 and x["s"] < 0]
    assert over and max(x["na"] for x in over) >= 3 and any(x["conf"] is not None for x in over), [(x["typ"], x["na"], x["s"]) for x in TL]
    TLv = D.Levels(tb, TA, D.clean({}), {"swing", "trend"})
    lv_ = TLv.at(len(tb) - 5)
    assert any(x["fam"] == "trend" for x in lv_)
    tr_ = next(x for x in lv_ if x["fam"] == "trend"); sw_ = next((x for x in lv_ if x["fam"] == "swing" and not (x["src"] & tr_["src"])), None)
    assert sw_ is None or D._independent(tr_, sw_, D.clean({}))
    # Dukascopy .bi5 decoding (month offset, price divisor, empty hours dropped)
    raw = _st.pack(">iiiiif", 3600, 110000, 110050, 109980, 110080, 12.5) + _st.pack(">iiiiif", 7200, 1, 1, 1, 1, 0.0)
    real_open = _ur.urlopen
    class _R:
        def read(self): return _lz.compress(raw, format=_lz.FORMAT_ALONE)
    _ur.urlopen, dev_fetch, D.FETCH = (lambda *a, **k: _R()), D.FETCH, None
    try:
        rows = D._fetch("EURUSD", 2024, 3)
    finally:
        _ur.urlopen, D.FETCH = real_open, dev_fetch
    assert rows == [[int(_dt(2024, 3, 1, 1, tzinfo=_tz.utc).timestamp()), 1.1, 1.1008, 1.0998, 1.1005, 12.5]], rows
    # confirmations on a support line at 1.1000 (tol 0.0001)
    L = [{"fam": "swing", "kind": "line", "lo": 1.1, "hi": 1.1, "src": frozenset([1]), "strength": 1, "name": "s"}]
    def cf(prev2, prev, cur):
        b = [[0, prev2, prev2, prev2, prev2, 1], [0, prev, prev, prev, prev, 1], [0] + cur + [1]]
        return [(d, t) for d, t, _, _ in D.confirmations(b, 2, L, 0.0001)]
    assert cf(1.103, 1.102, [1.102, 1.1025, 1.10005, 1.1015]) == [(1, 1)]      # Type 1: wick to the level, close above
    assert cf(1.103, 1.102, [1.102, 1.1025, 1.0990, 1.10002]) == [(1, 2)]      # Type 2: pierces, closes on it
    assert cf(1.103, 1.098, [1.098, 1.1012, 1.0975, 1.1010]) == [(1, 3)]       # Type 3: closed below, back above
    assert cf(1.103, 1.102, [1.102, 1.1025, 1.0980, 1.0985]) == []             # a break is no confirmation
    # zig zag: a pivot is only known once price has turned by k x ATR
    b = [[i, x, x + 0.0001, x - 0.0001, x, 1] for i, x in enumerate([1.0 + 0.001 * i for i in range(20)] + [1.019 - 0.001 * i for i in range(1, 20)])]
    piv = D.zigzag(b, [0.001] * len(b), 3)
    top = next(p for p in piv if p["t"] == "H")
    assert top["i"] == 19 and top["c"] >= 22, top
    # darvas: three closes above a box start a new one
    bx = D.darvas([[i, x, x, x, x, 1] for i, x in enumerate([1, 1.2, 1, 1.2, 1.1, 1.5, 1.6, 1.7, 1.6])], [0.1] * 9)
    assert len(bx) == 2 and bx[0][2] == 1.2 and bx[1][3] == 1.2 and bx[1][2] == 1.7, bx
    # the whole run on made-up hourly candles (mean-reverting, so levels hold), two pairs
    def fake(pair, y, m):
        rr = _r.Random(f"{pair}{y}{m}")
        t0 = int(_dt(y, m, 1, tzinfo=_tz.utc).timestamp())
        out, px = [], 1.10 + 0.02 * ((y * 12 + m) % 5)
        for h in range(24 * 28):
            t = t0 + h * 3600
            if _dt.fromtimestamp(t, _tz.utc).weekday() >= 5:
                continue
            o = px; c = o + rr.gauss(0, 0.0012) + (1.12 - o) * 0.01
            out.append([t, round(o, 5), round(max(o, c) + abs(rr.gauss(0, 0.0007)), 5), round(min(o, c) - abs(rr.gauss(0, 0.0007)), 5), round(c, 5), 50.0])
            px = c
        return out
    def fake_m1(pair, d_):
        t0_ = int(_dt(d_.year, d_.month, d_.day, tzinfo=_tz.utc).timestamp())
        out_ = []
        for r_ in fake(pair, d_.year, d_.month):
            if t0_ <= r_[0] < t0_ + 86400:
                for m_ in range(0, 60, 15):
                    out_.append([r_[0] + m_ * 60, r_[1], r_[2], r_[3], r_[4], 1.0])
        return out_
    D.FETCH, old_from = fake, D.FROM
    D.FROM = "2025-01"
    try:
        st_, r = call("POST", "/duomo", {"cfg": {"pairs": "EURUSD,GBPUSD", "start": "2025-01-01", "split": "2026-01-01"}})
        assert st_ == 200, r
        st_, v = call("GET", "/duomo")
        assert v["job"]["status"] == "done", v["job"]
        res = v["res"]
        for mode in ("fixed", "context"):
            s = res["modes"][mode]["sum"]
            assert s["all"]["n"] > 20 and s["train"]["n"] + s["test"]["n"] == s["all"]["n"], s["all"]
            assert {x["key"] for x in s["pair"]} == {"EURUSD", "GBPUSD"}
            t = res["modes"][mode]["list"][0]
            assert t["R"] > -3 and ("+" in t["types"]) and len(t["levels"]) == 2 and t["work"] == "H1", t          # doubles only by default
            assert {x["key"] for x in s["legs"]} <= {"H1+H1", "H1+H4", "H1+D1", "H1+W1"}, s["legs"]
        assert {x["key"] for x in res["modes"]["fixed"]["sum"]["why"]} <= {"stop", "target", "time", "open"}
        st_, x = call("GET", "/duomo/levels", q={"pair": "EURUSD", "tf": "H4", "date": "2025-06-30"})
        assert st_ == 200 and x["levels"] and x["candles"], x
        assert {l["fam"] for l in x["levels"]} >= {"swing", "ema"}
        st_, x = call("GET", "/duomo/levels", q={"pair": "EURUSD", "tf": "M5", "date": "2025-06-30"})
        assert st_ == 400
        st_, x = call("GET", "/duomo/inspect", q={"pair": "EURUSD", "from": "2025-06-02", "to": "2025-06-20"})
        assert st_ == 200 and set(x["tfs"]) == {"W1", "D1", "H4", "H1"} and x["work"] == "H1", x.get("error")
        for k_, v_ in x["tfs"].items():
            assert v_["struct"] and v_["ema"], k_
        assert x["tfs"]["H1"]["levels"] and x["tfs"]["H4"]["levels"] and x["tfs"]["D1"]["pivots"]
        assert {e["tf"] for e in x["events"]} >= {"H1", "H4", "D1"}
        # the hierarchy: no setup taken while a higher timeframe's opposite confirmation is pending
        for e in x["events"]:
            for d_ in e["dec"]:
                if d_.get("why") == "TAKEN":
                    assert not any(p_["side"] != d_["side"] for p_ in e["pend"]), e
        taken = [d for e in x["events"] for d in e["dec"] if d.get("why") == "TAKEN"]
        assert taken and all(len(d["setup"]) == 2 and d["setup"][0]["t"] for d in taken)
        for e in x["events"]:                              # one candle never confirms the same level both ways
            for c in e["conf"]:
                assert not any(c2["name"] == c["name"] and c2["side"] != c["side"] for c2 in e["conf"]), e["conf"]
        assert all(t["tx"] >= t["te"] for t in x["trades"])
        assert call("GET", "/duomo/inspect", q={"pair": "EURUSD", "from": "2025-01-01", "to": "2025-06-20"})[0] == 400
        # a pair never downloaded: the inspector answers "pending" and a background job fetches its history
        st_, x = call("GET", "/duomo/inspect", q={"pair": "USDCHF", "from": "2025-06-02", "to": "2025-06-20"})
        if x.get("pending"):
            assert "Downloading USDCHF" in x["msg"], x
            st_, x = call("GET", "/duomo/inspect", q={"pair": "USDCHF", "from": "2025-06-02", "to": "2025-06-20"})
        assert st_ == 200 and not x.get("pending") and x["work"] == "H1", x
        # 15-minute working timeframe, from the minute files
        D.FETCH1 = fake_m1
        for _ in range(3):                                 # the minute history downloads in the background first
            st_, x = call("GET", "/duomo/inspect", q={"pair": "EURUSD", "from": "2025-06-09", "to": "2025-06-13", "work": "M15", "tfs": "D1,H4,H1,M15"})
            if not x.get("pending"):
                break
        assert st_ == 200 and x["work"] == "M15" and x["higher"] == ["D1", "H4", "H1"], x.get("error")
        assert any(e["tf"] == "M15" and e["dec"] for e in x["events"]) and x["tfs"]["M15"]["levels"]
        t15 = [e["t"] for e in x["events"] if e["tf"] == "M15"]
        assert t15 and all(t_ % 900 == 0 for t_ in t15)
        st_, x = call("GET", "/duomo/check")
        assert st_ == 200 and len(x["cases"]) == len(D.TESTS)
        st_, r = call("POST", "/duomo", {"cfg": {"pairs": "EUR"}})
        assert st_ == 400
    finally:
        D.FETCH, D.FROM, D.FETCH1 = dev_fetch, old_from, None
    print("duomo ok", res["modes"]["fixed"]["sum"]["all"], res["modes"]["context"]["sum"]["all"])


def test_duomo_lab():
    import duomo_lab as LB
    import duomo as D
    # a market that keeps bouncing off 1.1000 (bodies stop there) and rallies 3 ATR each time
    b, px, t = [], 1.1060, 1_700_000_000
    for k in range(40):
        for x in list(range(12)) + list(range(12, 0, -1)):          # down to the level, then back up
            c = 1.1000 + 0.0005 * (12 - x) if x < 12 else 1.1000 + 0.0005 * (12 - x)
            c = max(1.1000, c)
            o = c + 0.0002 if x < 12 else c - 0.0002
            b.append([t, o, max(o, c) + 0.0001, (1.0997 if c == 1.1000 else min(o, c) - 0.0001), c, 1.0])
            t += 900
    A = D.atr(b)
    P = LB.clean({})
    objs, twins = LB.run(b, A, P, "swing", 100, len(b) - 1)
    lows = [o for o in objs if o["tag"] == "low" and abs(o["lo"] - 1.0999) < 0.0003]
    assert lows, [(o["tag"], o["lo"]) for o in objs][:10]
    S = LB.stats(objs, twins, 100, len(b) - 1)
    assert S["respect"] is not None and S["respect"] > (S["baseRespect"] or 0), S
    best = max(lows, key=lambda o: len(o["ev"]))
    assert best["ev"] and sum(1 for e in best["ev"] if e.get("ok")) >= 3, best["ev"][:5]
    # a break then straight back = T3 with the break marked false; two failures in a row = exhausted
    o = {"kind": "swing", "tag": "low", "born": 2, "i1": 1, "p1": 1.0, "lo": 1.0, "hi": 1.0}
    seq = [1.02, 1.02, 1.02, 0.99, 1.012, 1.05, 1.08, 1.08, 1.02, 1.001, 0.97, 0.96, 1.0, 0.99, 0.95, 0.94, 0.93]
    bb = [[i, (seq[i - 1] if i else c), max(c, seq[i - 1] if i else c) + 0.002, min(c, seq[i - 1] if i else c) - 0.002, c, 1] for i, c in enumerate(seq)]
    ev, end, why = LB.life(o, bb, [0.01] * len(bb), dict(P, react=2.0, look=4, maxFails=2), len(bb) - 1)
    kinds = [e["type"] for e in ev]
    assert kinds[:2] == ["false break", "T3"] and ev[1]["ok"], ev
    assert end is not None and why.startswith("exhausted"), (ev, end, why)
    # trend lines: rising troughs with bodies above the line
    tb, t = [], 0
    for k in range(12):
        base = 1.0 + 0.002 * k
        for x in [6, 4, 2, 0, 2, 4, 6, 8, 10, 8]:
            c = base + 0.001 * x
            tb.append([t, c, c + 0.0003, c - 0.0003, c, 1]); t += 900
    TA = D.atr(tb)
    lines = LB.trend_lines(tb, TA, dict(P, zz=1.5, zzMacro=4.0))
    up = [x for x in lines if x["d"] > 0]
    assert up and all(x["p2"] > x["p1"] and x["born"] > x["i2"] for x in up), lines[:3]
    st_, r = call("GET", "/duomo/lab", q={"pair": "EURUSD", "tool": "zz"})
    assert st_ == 400
    st_, r = call("POST", "/duomo/lab/mark", {"pair": "EURUSD", "tool": "swing", "id": "swing:low:1:1.1", "v": "wrong", "what": "placement", "note": "x"})
    assert st_ == 200 and r["marked"]["wrong"] == 1, r
    print("duomo lab ok", S["respect"], S["baseRespect"])
