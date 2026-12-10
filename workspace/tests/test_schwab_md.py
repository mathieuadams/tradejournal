"""schwab_md.attach: stocks' quotes, recent bars and live prices from Schwab; crypto, research and failures stay on Alpaca."""
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import schwab_md  # noqa: E402
from market import bucket_start  # noqa: E402

NOW = int(time.time()) // 60 * 60


class Alp:
    def __init__(self):
        self.cur, self.want, self.trades = {}, {"stocks": set(), "crypto": set()}, []

    def quotes(self, syms):
        return {s: {"last": 1.0, "prev": 1.0, "name": s} for s in syms}

    def bars(self, sym, tf, limit=1500, before=None, feed=None, rth=False):
        step = 3600 if tf == "1h" else 86400 if tf == "1D" else 60
        t0 = bucket_start(NOW, 1, "h") if step == 3600 else NOW
        return [[t0 - i * step, 10.0, 11.0, 9.0, 10.0, 5] for i in range(200, -1, -1)], True

    def subscribe(self, syms):
        self.want = {"stocks": {s for s in syms if "/" not in s}, "crypto": {s for s in syms if "/" in s}}

    def stream_status(self):
        return {"feed": "iex", "up": True, "err": "", "age": 1}

    def _trade(self, s, p, size, ts):
        self.trades.append((s, p, size))
        self.cur[s] = [int(ts) // 60 * 60, p, p, p, p, size]


class FakeSchwab(schwab_md.Schwab):
    def __init__(self):
        super().__init__("t", "us-east-1")
        self.sec, self.loaded, self.vol, self.fail = {"refresh": "R"}, time.time(), 1000, False

    def get(self, path, params):
        if self.fail:
            raise RuntimeError("Schwab 401: expired")
        self.ok_at = time.time()
        if path == "quotes":
            self.vol += 100
            return {s: {"quote": {"lastPrice": 360.49, "closePrice": 353.0, "totalVolume": self.vol, "tradeTime": (time.time() - 1) * 1000},
                        "reference": {"description": "DELL TECH"}} for s in params["symbols"].split(",")}
        st, en = params["startDate"] // 1000, params["endDate"] // 1000
        if params["frequencyType"] == "daily":
            return {"candles": [{"datetime": (t - t % 86400 + 5 * 3600) * 1000, "open": 350, "high": 362, "low": 349, "close": 360.49, "volume": 9e6}
                                for t in range(st - st % 86400, en, 86400)][-30:]}
        f = params["frequency"]
        return {"candles": [{"datetime": t * 1000, "open": 360, "high": 361, "low": 359, "close": 360.49, "volume": 100}
                            for t in range(max(st, en - 3 * 86400) // (f * 60) * (f * 60), en, f * 60)]}


a, s = Alp(), FakeSchwab()
schwab_md.attach(a, s)
q = a.quotes(["DELL", "BTC/USD"])
assert q["DELL"]["last"] == 360.49 and q["DELL"]["name"] and q["BTC/USD"]["last"] == 1.0, q
rows, _ = a.bars("DELL", "1h", 100)
assert rows[-1][4] == 360.49 and rows[0][4] == 10.0 and len(rows) == 100, rows[-2:]           # recent from Schwab, older from Alpaca
assert all(rows[i][0] < rows[i + 1][0] for i in range(len(rows) - 1))
assert a.bars("DELL", "1h", 100, feed="sip")[0][-1][4] == 10.0                                    # research stays on Alpaca
assert a.bars("BTC/USD", "1m", 10)[0][-1][4] == 10.0
d, _ = a.bars("DELL", "1D", 60)
assert d[-1][4] == 360.49 and d[0][4] == 10.0 and len({b[0] for b in d}) == len(d), d[-3:]
a.subscribe(["DELL", "BTC/USD"])
assert a.want["stocks"] == set() and a.want["crypto"] == {"BTC/USD"}                              # no IEX trades for stocks
time.sleep(4.5)
assert a.trades and a.trades[-1][1] == 360.49 and a.trades[-1][0] == "DELL", a.trades
assert a.stream_status()["feed"] == "schwab" and a.stream_status()["up"]
s.fail = True                                                                                    # Schwab down: back to Alpaca
time.sleep(2.5)
assert a.want["stocks"] == {"DELL"} and a.quotes(["DELL"])["DELL"]["last"] == 1.0
assert a.bars("DELL", "1h", 50)[0][-1][4] == 10.0
# the login picked from the table: the newest one not past its 7-day refresh limit; all expired -> a clear message
import base64 as _b64, json as _json
L = schwab_md.Schwab("T", "us-east-1")
blob = lambda tag: _b64.b64encode(_json.dumps({"refresh": tag, "appKey": "k", "appSecret": "s"}).encode()).decode()
items = [{"enc": {"S": _b64.b64encode(b"old").decode()}, "loginAt": {"S": "2026-11-01T10:00:00-05:00"}, "refreshExpires": {"S": "2026-11-08T10:00:00-05:00"}},
         {"enc": {"S": _b64.b64encode(b"new").decode()}, "loginAt": {"S": "2099-01-01T10:00:00-05:00"}, "refreshExpires": {"S": "2099-01-08T10:00:00-05:00"}},
         {"enc": {"S": _b64.b64encode(b"mid").decode()}, "loginAt": {"S": "2098-06-01T10:00:00-05:00"}, "refreshExpires": {"S": "2098-06-08T10:00:00-05:00"}}]
plain = {"old": blob("R-old"), "new": blob("R-new"), "mid": blob("R-mid")}
def fake_aws(*args):
    if args[0] == "dynamodb":
        return {"Items": list(items)}
    path = args[-1].replace("fileb://", "")
    return {"Plaintext": plain[open(path, "rb").read().decode()]}
L._aws = fake_aws
assert L.load() and L.sec["refresh"] == "R-new"
items[:] = items[:1]
L.sec = None
try:
    L.load()
    assert False
except RuntimeError as e:
    assert "expired" in str(e), e
print("ok schwab_md")
