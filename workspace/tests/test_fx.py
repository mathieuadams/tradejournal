"""Forex in the workspace: Dukascopy hourly candles (decoding, the disk cache), 4h / daily candles from 17:00 New York.

    python workspace/tests/test_fx.py"""
import lzma
import os
import struct
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "server"))
import market  # noqa: E402

# 4h candles start at 17:00 New York (22:00 UTC in winter): 21:00 UTC belongs to the 13:00 NY bucket, 22:00 opens a new one
t = int(datetime(2025, 1, 14, 21, tzinfo=timezone.utc).timestamp())
assert market.fx_bucket(t, 4, "h") == int(datetime(2025, 1, 14, 18, tzinfo=timezone.utc).timestamp())
assert market.fx_bucket(t + 3600, 4, "h") == t + 3600
assert market.fx_bucket(t + 3600, 1, "D") == t + 3600 and market.fx_bucket(t, 1, "D") == t + 3600 - 86400
# weeks open Sunday 17:00 New York: Wed 15 Jan 2025 -> Sun 12 Jan 22:00 UTC
assert market.fx_bucket(int(datetime(2025, 1, 15, 12, tzinfo=timezone.utc).timestamp()), 1, "W") == int(datetime(2025, 1, 12, 22, tzinfo=timezone.utc).timestamp())

# a month of 48 hourly candles from a fake Dukascopy
rows = b"".join(struct.pack(">iiiiif", h * 3600, 110000 + h, 110000 + h + 5, 109990 + h, 110010 + h, 10.0) for h in range(48))
calls = []
class R:
    def __init__(self, url): calls.append(url)
    def read(self): return lzma.compress(rows, format=lzma.FORMAT_ALONE)
real = urllib.request.urlopen
urllib.request.urlopen = lambda req, timeout=0: R(req.full_url)
try:
    fx = market.FxData(tempfile.mkdtemp())
    got = fx._get("EURUSD", "2025-01")
    assert len(got) == 48 and got[0][1] == 1.1 and "EURUSD/2025/00/BID_candles_hour_1.bi5" in calls[0], (got[0], calls)
    fx.mem.clear()
    assert fx._get("EURUSD", "2025-01") == got and len(calls) == 1          # past months come from the disk the second time
    try:
        fx.bars("EURUSD", "7m")
        raise AssertionError("7m should be refused")
    except ValueError as e:
        assert "1m, 5m, 15m" in str(e)
    # minutes: a day file of 1-minute candles -> 15m candles
    mins = b"".join(struct.pack(">iiiiif", m * 60, 110000 + m, 110000 + m + 2, 110000 + m - 2, 110000 + m + 1, 1.0) for m in range(120))
    rows, R.read = rows, (lambda self: lzma.compress(mins, format=lzma.FORMAT_ALONE))
    from datetime import date as _date
    d15, _ = fx.bars("EURUSD", "15m", 8, before=int(datetime(2025, 1, 15, tzinfo=timezone.utc).timestamp()))
    assert len(d15) == 8 and d15[0][0] == int(datetime(2025, 1, 14, tzinfo=timezone.utc).timestamp()) and d15[0][2] == (110000 + 14 + 1) / 1e5 and d15[0][4] == (110000 + 14 + 2) / 1e5, d15[:2]
    R.read = lambda self: lzma.compress(rows, format=lzma.FORMAT_ALONE)
    fx._get = lambda p, ym: got if ym == "2025-01" else []
    b4, _ = fx.bars("EURUSD", "4h", 100, before=int(datetime(2025, 2, 1, tzinfo=timezone.utc).timestamp()))
    assert b4[0][0] == int(datetime(2024, 12, 31, 22, tzinfo=timezone.utc).timestamp()) and b4[0][2] == max(r[2] for r in got[:2]), b4[:2]
    assert sum(1 for _ in b4) == 13                                          # 00-01 UTC, then 4h blocks from 02 UTC
finally:
    urllib.request.urlopen = real
w = market.WithFutures(market.FakeMarket(), market.FuturesData(), market.FxData(tempfile.mkdtemp()))
assert any(r["symbol"] == "EURUSD" and r["type"] == "forex" for r in w.search("eur"))
assert w.is_fut("USDJPY") and not w.is_fut("AAPL")
print("fx ok")
