"""IV rank source: the year-by-year walk back, the 0-1 scales, the daily bars, the cache."""
import os, sys, tempfile
from datetime import date, timedelta
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import ivr


def test_ivr():
    d = tempfile.mkdtemp()
    s = ivr.IVR("T", "us-east-1", d)
    s.tokens = lambda: ["tok"]
    calls = []

    def fake_get(path, params):
        calls.append(params["date"])
        end = date.fromisoformat(params["date"])
        if end < date(2019, 6, 1):
            return {"data": []}
        out, x = [], end - timedelta(days=364)
        while x <= end:
            if x.weekday() < 5:
                out.append({"date": x.isoformat(), "iv_rank_1y": "0.42", "volatility": "0.31", "close": "100"})
            x += timedelta(days=1)
        return {"data": out}
    s._get = fake_get
    rows = s.series("aapl")
    assert min(rows) < "2019-06-02" and max(rows) == max(r for r in rows), min(rows)
    v = rows[max(rows)]
    assert abs(v[1] - 42) < 1e-9 and abs(v[0] - 31) < 1e-9, v           # 0-1 scales -> 0-100 rank, IV in %
    n = len(calls)
    b, more = s.bars("AAPL", lambda e: e - e % 86400, 100)
    assert len(b) == 100 and not more and b[-1][4] == 42 and b[-1][1] == 31 and len(calls) == n   # cached
    assert os.path.exists(os.path.join(d, "ivr", "AAPL.json"))
    b2, _ = s.bars("AAPL", lambda e: e - e % 86400, 5000, before=b[-1][0])
    assert b2[-1][0] < b[-1][0]
    # tokens: the newest refused (401) -> the older one works and is kept
    import urllib.request as ur, io, json as _j
    s2 = ivr.IVR("T", "us-east-1", tempfile.mkdtemp())
    s2.tokens = lambda: ["new", "old"]
    seen = []

    class R(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_open(req, timeout=60):
        tok = req.headers["Authorization"].split()[1]
        seen.append(tok)
        if tok == "new":
            raise ivr.urllib.error.HTTPError(req.full_url, 401, "no", {}, io.BytesIO(b""))
        return R(_j.dumps({"data": []}).encode())
    o = ivr.urllib.request.urlopen
    ivr.urllib.request.urlopen = fake_open
    try:
        assert s2._get("stock/X/iv-rank", {"date": "2026-01-02"}) == {"data": []} and s2.good == "old" and seen == ["new", "old"]
        s2.tokens = lambda: ["new"]
        s2.good = None
        try:
            s2._get("stock/X/iv-rank", {"date": "2026-01-02"})
            assert False
        except RuntimeError as e:
            assert "refused" in str(e), e
    finally:
        ivr.urllib.request.urlopen = o
    # the plan's history limit: a 403 "earliest date ... is 2024-01-11" ends the walk back, no error
    s3 = ivr.IVR("T", "us-east-1", tempfile.mkdtemp())
    s3.tokens = lambda: ["tok"]
    asked = []

    def open3(req, timeout=60):
        q = dict(x.split("=") for x in req.full_url.split("?")[1].split("&"))
        asked.append(q["date"])
        if q["date"] < "2024-01-11":
            body = _j.dumps({"message": "The earliest date currently available to this token is 2024-01-11, so " + q["date"] + " in query param date will not return historical data."}).encode()
            raise ivr.urllib.error.HTTPError(req.full_url, 403, "no", {}, io.BytesIO(body))
        end = date.fromisoformat(q["date"])
        out, x = [], max(end - timedelta(days=364), date(2024, 1, 11))
        while x <= end:
            out.append({"date": x.isoformat(), "iv_rank_1y": "55", "volatility": "0.4"})
            x += timedelta(days=1)
        return R(_j.dumps({"data": out}).encode())
    ivr.urllib.request.urlopen = open3
    try:
        rows3 = s3.series("CAT")
    finally:
        ivr.urllib.request.urlopen = o
    assert rows3 and min(rows3) == "2024-01-11" and s3.floor == "2024-01-11" and len(asked) <= 5, (min(rows3), asked)
    print("ivr ok", len(rows), "days,", n, "calls")


if __name__ == "__main__":
    test_ivr()
