"""Market data for the workspace: history at any timeframe and live 1-minute bars.

Providers
  FakeMarket    synthetic, deterministic per symbol, ticks 4x a second (DATA=fake, the default without Alpaca keys)
  AlpacaMarket  Alpaca REST history + the Alpaca WebSocket stream for live trades / minute bars (stocks and crypto)

Both expose: search(q), bars(symbol, tf, limit, before) -> (bars, more), quotes(symbols), subscribe(symbols), last(symbol)
and call on_bar(symbol, bar1m) for every live update of the current minute bar. Bars are [t, o, h, l, c, v] with t in
epoch seconds (start of the bar). Timeframes: 1m 5m 22m 1h 4h 1D 2D 1W 1M ... (any multiple).
"""
import bisect
import hashlib
import json
import math
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo
    NY = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover
    NY = timezone(timedelta(hours=-5))

UNIT_SEC = {"s": 1, "m": 60, "h": 3600, "D": 86400, "W": 604800, "M": 2592000}


def parse_tf(tf):
    m = re.fullmatch(r"\s*(\d*)\s*([smhDWM])\s*", str(tf))
    if not m:
        raise ValueError(f"Unknown timeframe '{tf}'. Use e.g. 1m, 5m, 22m, 1h, 4h, 1D, 1W, 1M.")
    n = int(m.group(1) or 1)
    if n <= 0 or n > 1000:
        raise ValueError("Timeframe multiplier out of range")
    return n, m.group(2)


def rth_bar(t, sec):
    """True when the bar starting at t (seconds) is inside the regular session, 09:30-16:00 New York."""
    d = datetime.fromtimestamp(t, NY)
    m = d.hour * 60 + d.minute
    return d.weekday() < 5 and 570 <= m and m + max(1, sec // 60) <= 960


def tf_seconds(tf):
    n, u = parse_tf(tf)
    return n * UNIT_SEC[u]


def ny_date(t):
    return datetime.fromtimestamp(t, NY).date()


def bucket_start(t, n, unit):
    """Start (epoch seconds) of the bar containing t."""
    if unit in ("s", "m", "h"):
        sec = n * UNIT_SEC[unit]
        return t - (t % sec)
    d = datetime.fromtimestamp(t, NY)
    if unit == "D":
        day0 = datetime(d.year, d.month, d.day, tzinfo=NY)
        if n > 1:
            k = (day0.toordinal() - 1) // n * n + 1
            day0 = datetime.fromordinal(k).replace(tzinfo=NY)
        return int(day0.timestamp())
    if unit == "W":
        day0 = datetime(d.year, d.month, d.day, tzinfo=NY) - timedelta(days=d.weekday())
        if n > 1:
            wk = day0.toordinal() // 7
            day0 = datetime.fromordinal((wk - wk % n) * 7 + 1).replace(tzinfo=NY)
            day0 -= timedelta(days=day0.weekday())
        return int(day0.timestamp())
    months = d.year * 12 + d.month - 1
    months -= months % n
    return int(datetime(months // 12, months % 12 + 1, 1, tzinfo=NY).timestamp())


def aggregate(bars, n, unit):
    out = []
    for b in bars:
        k = bucket_start(b[0], n, unit)
        if out and out[-1][0] == k:
            o = out[-1]
            o[2] = max(o[2], b[2]); o[3] = min(o[3], b[3]); o[4] = b[4]; o[5] += b[5]
        else:
            out.append([k, b[1], b[2], b[3], b[4], b[5]])
    return out


def _seed(sym):
    return int(hashlib.sha256(sym.encode()).hexdigest()[:12], 16)


CATALOG = [
    ("AAPL", "Apple Inc.", 352.0), ("MSFT", "Microsoft Corporation", 515.0), ("NVDA", "NVIDIA Corporation", 157.0),
    ("AMZN", "Amazon.com Inc.", 258.0), ("META", "Meta Platforms Inc.", 620.0), ("GOOG", "Alphabet Inc. Class C", 280.0),
    ("TSLA", "Tesla Inc.", 380.0), ("AMD", "Advanced Micro Devices", 508.0), ("PLTR", "Palantir Technologies Inc.", 160.0),
    ("NFLX", "Netflix Inc.", 1150.0), ("AVGO", "Broadcom Inc.", 340.0), ("COIN", "Coinbase Global", 310.0),
    ("SMCI", "Super Micro Computer", 45.0), ("MSTR", "Strategy Inc.", 280.0), ("HOOD", "Robinhood Markets", 130.0),
    ("SPY", "SPDR S&P 500 ETF", 680.0), ("QQQ", "Invesco QQQ Trust", 610.0), ("IWM", "iShares Russell 2000 ETF", 245.0),
    ("DIA", "SPDR Dow Jones ETF", 470.0), ("TLT", "iShares 20+ Year Treasury", 90.0), ("GLD", "SPDR Gold Shares", 375.0),
    ("JPM", "JPMorgan Chase", 310.0), ("BAC", "Bank of America", 52.0), ("XOM", "Exxon Mobil", 115.0), ("UNH", "UnitedHealth", 330.0),
    ("BTC/USD", "Bitcoin", 95000.0), ("ETH/USD", "Ethereum", 3400.0), ("SOL/USD", "Solana", 160.0), ("DOGE/USD", "Dogecoin", 0.18),
]
NAMES = {s: n for s, n, _ in CATALOG}


def is_crypto(sym):
    return "/" in sym


# ---------------------------------------------------------------------------------------------------- base
class Market:
    def __init__(self):
        self.on_bar = None
        self.subs = set()
        self.cur = {}  # symbol -> current 1m bar [t,o,h,l,c,v]
        self.lock = threading.RLock()

    def last(self, sym):
        b = self.cur.get(sym)
        return b[4] if b else None

    def search(self, q):
        q = (q or "").strip().upper()
        res = [{"symbol": s, "name": n, "type": "crypto" if is_crypto(s) else "stock"} for s, n, _ in CATALOG
               if not q or q in s or q in n.upper()]
        return res[:30]

    def stream_status(self):
        """{"feed", "up", "err", "age" (seconds since the last live trade)} for the stock stream."""
        if not hasattr(self, "st"):                      # the simulated market: always "up"
            return {"feed": "simulated", "up": True, "err": "", "age": 0}
        x = self.st["stocks"]
        return {"feed": self.feed, "up": x["up"], "err": x["err"], "age": round(time.time() - x["tick"], 1) if x["tick"] else None}

    def subscribe(self, symbols):
        self.subs = set(symbols)

    def emit(self, sym, bar):
        if self.on_bar:
            self.on_bar(sym, list(bar))


# ---------------------------------------------------------------------------------------------------- fake
class FakeMarket(Market):
    name = "fake"
    DAYS_1M = 75

    def __init__(self, tick=0.25):
        super().__init__()
        self.tick = tick
        self.m1 = {}     # symbol -> list of 1m bars
        self.daily = {}  # symbol -> daily bars before the 1m window
        self.rng = {}
        threading.Thread(target=self._loop, daemon=True).start()

    def _profile(self, sym):
        base = next((p for s, _, p in CATALOG if s == sym), None)
        r = random.Random(_seed(sym))
        if base is None:
            base = round(r.uniform(20, 400), 2)
        vol = 0.9 if is_crypto(sym) else r.uniform(0.25, 0.7)
        return base, vol

    def _ensure(self, sym):
        with self.lock:
            if sym in self.m1:
                return
            base, vol = self._profile(sym)
            r = random.Random(_seed(sym) + 1)
            now = int(time.time()) // 60 * 60
            n = self.DAYS_1M * 1440
            sig = vol / math.sqrt(365 * 1440)
            # walk backward from the base price so the current price sits near the catalog price
            closes = [base]
            drift_cycle = r.uniform(0.6, 1.4)
            for k in range(n - 1):
                trend = 0.00002 * math.sin(k / (1440 * 9 * drift_cycle))
                closes.append(closes[-1] / math.exp(r.gauss(trend, sig)))
            closes.reverse()
            bars = []
            prev = closes[0]
            t0 = now - (n - 1) * 60
            for k, c in enumerate(closes):
                t = t0 + k * 60
                lt = datetime.fromtimestamp(t, NY)
                mins = lt.hour * 60 + lt.minute
                if not is_crypto(sym) and lt.weekday() >= 5:
                    prev = c
                    continue
                rth = 570 <= mins < 960 and lt.weekday() < 5
                act = (1.0 if is_crypto(sym) else (1.0 if rth else 0.18)) * (1.6 if mins in range(570, 600) or mins in range(930, 960) else 1)
                o = prev
                spread = abs(r.gauss(0, sig * 0.8)) * c
                h, l = max(o, c) + spread * r.random(), min(o, c) - spread * r.random()
                v = int(max(1, r.lognormvariate(math.log(4000 * act), 0.6)))
                bars.append([t, round(o, 4), round(h, 4), round(l, 4), round(c, 4), v])
                prev = c
            self.m1[sym] = bars
            # daily history before the 1m window
            d, p, out = 1600, bars[0][1], []
            day0 = bucket_start(bars[0][0], 1, "D")
            sig_d = vol / math.sqrt(252)
            for k in range(d):
                c = p
                o = c / math.exp(r.gauss(0.0003, sig_d * 0.6))
                h, l = max(o, c) * (1 + abs(r.gauss(0, sig_d * 0.4))), min(o, c) * (1 - abs(r.gauss(0, sig_d * 0.4)))
                t = day0 - (k + 1) * 86400
                if not is_crypto(sym) and datetime.fromtimestamp(t + 43200, NY).weekday() >= 5:
                    p = o
                    continue
                out.append([bucket_start(t + 43200, 1, "D"), round(o, 4), round(h, 4), round(l, 4), round(c, 4), int(r.lognormvariate(math.log(3e6), 0.5))])
                p = o
            out.reverse()
            self.daily[sym] = out
            self.cur[sym] = bars[-1]
            self.rng[sym] = random.Random(_seed(sym) + 2)

    def bars(self, sym, tf, limit=1500, before=None, feed=None, rth=False):
        n, unit = parse_tf(tf)
        if unit == "s":
            raise ValueError("Second timeframes are not available")
        self._ensure(sym)
        with self.lock:
            m1 = self.m1[sym]
            if unit in ("s", "m", "h"):
                need = limit * n * (UNIT_SEC[unit] // 60 or 1) + n * UNIT_SEC[unit] // 60
                end = len(m1) if before is None else bisect.bisect_left(m1, [before])
                start = max(0, end - need)
                agg = aggregate(m1[start:end], n, unit)
                if before is not None:
                    agg = [b for b in agg if b[0] < before]
                if start > 0 and agg:
                    agg = agg[1:]  # first bucket may be partial
                return agg[-limit:], start > 0
            days = self.daily[sym] + aggregate(m1, 1, "D")
            if before is not None:
                days = [b for b in days if b[0] < before]
            agg = aggregate(days, n, unit) if (n, unit) != (1, "D") else days
            return [list(b) for b in agg[-limit:]], len(agg) > limit

    def quotes(self, symbols):
        out = {}
        for s in symbols:
            self._ensure(s)
            m1 = self.m1[s]
            last = m1[-1]
            day0 = bucket_start(last[0], 1, "D")
            i = bisect.bisect_left(m1, [day0])
            today = m1[i:] or [last]
            prev = m1[i - 1][4] if i > 0 else today[0][1]
            out[s] = {"last": last[4], "prev": prev, "open": today[0][1], "high": max(b[2] for b in today), "low": min(b[3] for b in today),
                      "volume": sum(b[5] for b in today), "name": NAMES.get(s, s)}
        return out

    def subscribe(self, symbols):
        for s in symbols:
            self._ensure(s)
        self.subs = set(symbols)

    def _loop(self):
        while True:
            time.sleep(self.tick)
            for sym in list(self.subs):
                try:
                    self._step(sym)
                except Exception as e:  # pragma: no cover
                    print("fake tick failed", sym, e)

    def _step(self, sym):
        with self.lock:
            m1, r = self.m1[sym], self.rng[sym]
            _, vol = self._profile(sym)
            now = int(time.time())
            t = now - now % 60
            last = m1[-1]
            px = last[4] * math.exp(r.gauss(0, vol / math.sqrt(365 * 1440 * 240)))
            px = round(px, 4 if px < 5 else 2)
            size = int(r.lognormvariate(math.log(60), 0.8))
            if t > last[0]:
                while last[0] + 60 < t:  # fill gaps (e.g. after the laptop slept)
                    last = [last[0] + 60, last[4], last[4], last[4], last[4], 0]
                    m1.append(last)
                bar = [t, last[4], max(last[4], px), min(last[4], px), px, size]
                m1.append(bar)
            else:
                bar = last
                bar[2] = max(bar[2], px); bar[3] = min(bar[3], px); bar[4] = px; bar[5] += size
            self.cur[sym] = bar
        self.emit(sym, bar)


# ---------------------------------------------------------------------------------------------------- alpaca
class AlpacaError(Exception):
    pass


class AlpacaMarket(Market):
    name = "alpaca"
    DATA = "https://data.alpaca.markets"
    STREAM = "wss://stream.data.alpaca.markets"

    def __init__(self, key, secret, feed="iex"):
        super().__init__()
        self.key, self.secret, self.feed = key, secret, feed
        self.assets = None
        self.pending = {}
        self.ws = {}
        self.want = {"stocks": set(), "crypto": set()}
        self.st = {k: {"up": False, "err": "", "tick": 0.0} for k in ("stocks", "crypto")}   # stream health, shown in the top bar
        threading.Thread(target=self._flush_loop, daemon=True).start()
        for kind in ("stocks", "crypto"):
            threading.Thread(target=self._stream_loop, args=(kind,), daemon=True).start()

    def _get(self, path, params):
        url = self.DATA + path + "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
        req = urllib.request.Request(url, headers={"APCA-API-KEY-ID": self.key, "APCA-API-SECRET-KEY": self.secret, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            try:
                msg = json.loads(e.read() or b"{}").get("message", "")
            except Exception:
                msg = ""
            raise AlpacaError(f"Alpaca {e.code}: {msg or e.reason}")
        except urllib.error.URLError as e:
            raise AlpacaError(f"Alpaca unreachable: {e.reason}")

    def search(self, q):
        if self.assets is None:
            try:
                req = urllib.request.Request("https://paper-api.alpaca.markets/v2/assets?status=active&asset_class=us_equity",
                                             headers={"APCA-API-KEY-ID": self.key, "APCA-API-SECRET-KEY": self.secret})
                with urllib.request.urlopen(req, timeout=30) as r:
                    self.assets = [(a["symbol"], a.get("name") or a["symbol"]) for a in json.loads(r.read()) if a.get("tradable")]
            except Exception:
                self.assets = []
        q = (q or "").strip().upper()
        if not q:
            return super().search(q)
        exact = [{"symbol": s, "name": n, "type": "stock"} for s, n in self.assets if s == q]
        starts = [{"symbol": s, "name": n, "type": "stock"} for s, n in self.assets if s.startswith(q) and s != q]
        names = [{"symbol": s, "name": n, "type": "stock"} for s, n in self.assets if q in n.upper() and not s.startswith(q)]
        crypto = [x for x in super().search(q) if x["type"] == "crypto"]
        return (exact + starts + crypto + names)[:30] or super().search(q)

    @staticmethod
    def _plan(n, unit):
        """Alpaca timeframe to request and the aggregation to apply on top of it."""
        if unit == "m":
            if n <= 59:
                return f"{n}Min", None
            if n % 60 == 0 and n // 60 <= 23:
                return f"{n // 60}Hour", None
            base = max(d for d in (1, 5, 15, 30) if n % d == 0)
            return f"{base}Min", (n, "m")
        if unit == "h":
            return (f"{n}Hour", None) if n <= 23 else ("1Hour", (n, "h"))
        if unit == "D":
            return "1Day", (None if n == 1 else (n, "D"))
        if unit == "W":
            return "1Week", (None if n == 1 else (n, "W"))
        if unit == "M":
            return (f"{n}Month", None) if n in (1, 2, 3, 4, 6, 12) else ("1Month", (n, "M"))
        return "1Min", (n, unit)

    def _min_months(self, sym, start, end, feed, rth=False):
        """1-minute bars from start to end, fetched month by month; a month that is over is saved on disk
        (DATA_DIR/min/SYM/feed/YYYY-MM.json) and read from there next time."""
        import os
        root = os.path.join(os.environ.get("DATA_DIR", "data"), "min", re.sub(r"[^A-Z0-9.]", "_", sym.upper()), feed)
        os.makedirs(root, exist_ok=True)
        y, m = start.year, start.month
        now = datetime.now(timezone.utc)
        rows = []
        while (y, m) <= (end.year, end.month):
            ym = f"{y:04d}-{m:02d}"
            ny_ = (y + (m == 12), m % 12 + 1)
            m0, m1 = datetime(y, m, 1, tzinfo=timezone.utc), datetime(ny_[0], ny_[1], 1, tzinfo=timezone.utc)
            path = os.path.join(root, ym + ".json")
            chunk = None
            if os.path.exists(path):
                try:
                    with open(path) as f:
                        chunk = json.load(f)
                except (OSError, ValueError):
                    chunk = None
            if chunk is None:
                chunk, token, pages = [], None, 0
                stop = min(m1, now - timedelta(minutes=16))
                while True:
                    d = self._get(f"/v2/stocks/{urllib.parse.quote(sym)}/bars", {"timeframe": "1Min", "start": m0.isoformat().replace("+00:00", "Z"),
                                  "end": stop.isoformat().replace("+00:00", "Z"), "limit": 10000, "sort": "asc", "adjustment": "split", "feed": feed, "page_token": token})
                    chunk += d.get("bars") or []
                    token, pages = d.get("next_page_token"), pages + 1
                    if not token or pages > 60:
                        break
                chunk = [[int(datetime.fromisoformat(b["t"].replace("Z", "+00:00")).timestamp()), b["o"], b["h"], b["l"], b["c"], b.get("v", 0)] for b in chunk]
                if m1 <= now - timedelta(days=1):
                    try:
                        with open(path, "w") as f:
                            json.dump(chunk, f, separators=(",", ":"))
                    except OSError:
                        pass
            t0, t1 = start.timestamp(), end.timestamp()
            # compact rows [t, o, h, l, c, v]; regular hours only when asked (keeps the memory small for years of minutes)
            rows += [b for b in chunk if t0 <= b[0] < t1 and (not rth or rth_bar(b[0], 60))]
            y, m = ny_
        return rows

    def bars(self, sym, tf, limit=1500, before=None, feed=None, rth=False):
        """feed='sip' (research): every exchange, complete pre / post market; on the free plan SIP stops 15 minutes ago."""
        n, unit = parse_tf(tf)
        if feed is None and self.feed == "iex" and not is_crypto(sym):
            # history from SIP (every exchange, so the volume is the real consolidated volume — IEX alone is ~2-3 % of
            # it: NVDA showed ~6M a day instead of ~200M); the free plan's SIP stops 15 minutes ago, so the last minutes
            # come from IEX (prices), and Schwab, when connected, replaces the recent bars anyway
            try:
                old, more = self.bars(sym, tf, limit, min(before or 1e18, int(time.time()) - 16 * 60), feed="sip", rth=rth)
            except Exception:
                old, more = None, False
            if old is not None:
                if before and before <= int(time.time()) - 16 * 60:
                    return old, more
                sec_ = n * UNIT_SEC[unit]
                recent, _ = self.bars(sym, tf, max(4, int(20 * 60 / sec_) + 2) if sec_ < 86400 else 2, before, feed="iex", rth=rth)
                last = old[-1][0] if old else 0
                if unit in ("D", "W", "M") and recent and old and recent[-1][0] == last:
                    o = old[-1]; r = recent[-1]; o[2] = max(o[2], r[2]); o[3] = min(o[3], r[3]); o[4] = r[4]   # keep SIP's volume
                    recent = []
                return (old + [b for b in recent if b[0] > last])[-limit:], more
        tfa, agg = self._plan(n, unit)
        feed = feed if feed in ("iex", "sip") else self.feed
        if feed == "sip" and not before:
            before = int(time.time()) - 16 * 60
        sec = n * UNIT_SEC[unit]
        crypto = is_crypto(sym)
        factor = 1.15 if crypto else (3.2 if sec < 86400 else 1.6)
        end = datetime.fromtimestamp(before, timezone.utc) if before else datetime.now(timezone.utc)
        start = end - timedelta(seconds=sec * limit * factor + 4 * 86400)
        params = {"timeframe": tfa, "start": start.isoformat().replace("+00:00", "Z"), "end": (end - timedelta(seconds=1)).isoformat().replace("+00:00", "Z") if before else None,
                  "limit": 10000, "sort": "asc"}
        rows, token, pages = [], None, 0
        compact = None
        if not crypto and tfa == "1Min" and limit > 50000:
            # long 1-minute history (research): whole months, kept on disk once they are complete
            compact = self._min_months(sym, start, end, feed, rth)
        while compact is None:
            if crypto:
                d = self._get("/v1beta3/crypto/us/bars", {**params, "symbols": sym, "page_token": token})
                chunk = (d.get("bars") or {}).get(sym) or []
            else:
                d = self._get(f"/v2/stocks/{urllib.parse.quote(sym)}/bars", {**params, "adjustment": "split", "feed": feed, "page_token": token})
                chunk = d.get("bars") or []
            rows += chunk
            token, pages = d.get("next_page_token"), pages + 1
            if not token or pages > max(80, min(400, limit // 10000 + 10)):
                break
        out = compact if compact is not None else []
        for b in (rows if compact is None else []):
            t = int(datetime.fromisoformat(b["t"].replace("Z", "+00:00")).timestamp())
            out.append([t, b["o"], b["h"], b["l"], b["c"], b.get("v", 0)])
        if unit in ("D", "W", "M"):
            for b in out:
                b[0] = bucket_start(b[0] + 43200, 1, "D") if unit == "D" else bucket_start(b[0] + 43200, 1, unit)
        if agg:
            out = aggregate(out, *agg)
        if before:
            out = [b for b in out if b[0] < before]
        # merge the live minute into the newest bar
        cur = self.cur.get(sym)
        if cur and not before and out:
            k = bucket_start(cur[0], n, unit)
            if out[-1][0] == k:
                o = out[-1]; o[2] = max(o[2], cur[2]); o[3] = min(o[3], cur[3]); o[4] = cur[4]
            elif out[-1][0] < k:
                out.append([k, cur[1], cur[2], cur[3], cur[4], cur[5]])
        return out[-limit:], len(out) > 0

    def quotes(self, symbols):
        out = {}
        st = [s for s in symbols if not is_crypto(s)]
        cr = [s for s in symbols if is_crypto(s)]
        if st:
            d = self._get("/v2/stocks/snapshots", {"symbols": ",".join(st), "feed": self.feed})
            for s, q in d.items():
                if not q:
                    continue
                db, pb, lt = q.get("dailyBar") or {}, q.get("prevDailyBar") or {}, q.get("latestTrade") or {}
                out[s] = {"last": lt.get("p") or db.get("c"), "prev": pb.get("c"), "open": db.get("o"), "high": db.get("h"), "low": db.get("l"), "volume": db.get("v"), "name": NAMES.get(s, s)}
        if cr:
            d = self._get("/v1beta3/crypto/us/snapshots", {"symbols": ",".join(cr)}).get("snapshots", {})
            for s, q in d.items():
                db, pb, lt = q.get("dailyBar") or {}, q.get("prevDailyBar") or {}, q.get("latestTrade") or {}
                out[s] = {"last": lt.get("p") or db.get("c"), "prev": pb.get("c"), "open": db.get("o"), "high": db.get("h"), "low": db.get("l"), "volume": db.get("v"), "name": NAMES.get(s, s)}
        return out

    def subscribe(self, symbols):
        self.subs = set(symbols)
        self.want = {"stocks": {s for s in symbols if not is_crypto(s)}, "crypto": {s for s in symbols if is_crypto(s)}}
        for s in symbols:
            if s not in self.cur:
                threading.Thread(target=self._seed_cur, args=(s,), daemon=True).start()

    def _seed_cur(self, s):
        try:
            b, _ = self.bars(s, "1m", 2)
            if b and s not in self.cur:
                self.cur[s] = list(b[-1])
        except Exception:
            pass

    # live: trades build the current minute bar, the official minute bar replaces it when it closes
    def _trade(self, sym, price, size, ts):
        t = int(ts) - int(ts) % 60
        with self.lock:
            bar = self.cur.get(sym)
            if not bar or t > bar[0]:
                bar = [t, price, price, price, price, size]
            elif t == bar[0]:
                bar[2] = max(bar[2], price); bar[3] = min(bar[3], price); bar[4] = price; bar[5] += size
            else:
                return
            self.cur[sym] = bar
            self.pending[sym] = bar

    def _minute(self, sym, b):
        t = int(datetime.fromisoformat(b["t"].replace("Z", "+00:00")).timestamp())
        with self.lock:
            bar = [t, b["o"], b["h"], b["l"], b["c"], b.get("v", 0)]
            cur = self.cur.get(sym)
            if not cur or cur[0] <= t:
                self.cur[sym] = bar if (not cur or cur[0] == t) else cur
            self.pending[sym + "#" + str(t)] = bar

    def _flush_loop(self):
        while True:
            time.sleep(0.25)
            with self.lock:
                p, self.pending = self.pending, {}
            for k, bar in p.items():
                self.emit(k.split("#")[0], bar)

    def _stream_loop(self, kind):
        from wsclient import WebSocket, WSClosed
        url = f"{self.STREAM}/v2/{self.feed}" if kind == "stocks" else f"{self.STREAM}/v1beta3/crypto/us"
        backoff = 2
        while True:
            if not self.want[kind]:
                time.sleep(1)
                continue
            ws = None
            try:
                ws = WebSocket(url)
                ws.send(json.dumps({"action": "auth", "key": self.key, "secret": self.secret}))
                have = set()
                ws.sock.settimeout(1.0)
                while True:
                    want = self.want[kind]
                    if want != have:
                        add, rem = sorted(want - have), sorted(have - want)
                        if add:
                            ws.send(json.dumps({"action": "subscribe", "trades": add, "bars": add, "updatedBars": add}))
                        if rem:
                            ws.send(json.dumps({"action": "unsubscribe", "trades": rem, "bars": rem, "updatedBars": rem}))
                        have = set(want)
                    try:
                        msg = ws.recv()
                    except (TimeoutError, OSError) as e:
                        if isinstance(e, WSClosed):
                            raise
                        if "timed out" in str(e):
                            continue
                        raise
                    for m in json.loads(msg):
                        typ = m.get("T")
                        if typ == "success" and m.get("msg") == "authenticated":
                            self.st[kind].update(up=True, err="")
                        if typ == "t":
                            self.st[kind]["tick"] = time.time()
                            ts = datetime.fromisoformat(m["t"][:26].rstrip("Z") + "+00:00").timestamp()
                            self._trade(m["S"], m["p"], m.get("s", 0), ts)
                        elif typ in ("b", "u"):
                            self._minute(m["S"], m)
                        elif typ == "error":
                            print("alpaca stream error:", m)
                            self.st[kind].update(up=False, err=f"{m.get('code')} {m.get('msg')}")
                            if m.get("code") in (402, 404, 409):
                                time.sleep(30)
                backoff = 2
            except Exception as e:
                print(f"alpaca {kind} stream: {e}; reconnecting in {backoff}s")
                self.st[kind].update(up=False, err=self.st[kind]["err"] or str(e)[:80])
                time.sleep(backoff)
                backoff = min(60, backoff * 2)
            finally:
                if ws:
                    ws.close()


# ---------------------------------------------------------------------------------------------------- futures
FUTURES = {"NQ": "E-mini Nasdaq-100 futures (Databento)", "ES": "E-mini S&P 500 futures (Databento)"}


class FuturesData:
    """NQ / ES from the journal's Databento candle store: 1-minute bars in month files "<SYM>/1m/<YYYY-MM>.json.gz",
    each {"b": [["YYYY-MM-DDTHH:MM" (New York), o, h, l, c, v], ...]}. Read from S3 (FUT_BUCKET, through the aws cli)
    or a folder (FUT_DIR). The journal refreshes them every 5 minutes, so the newest bar lags a few minutes."""
    MONTH_CACHE = 8

    def __init__(self, bucket="", folder=""):
        self.bucket, self.folder = bucket, folder
        self.raw = {}          # (sym, ym) -> (loaded at, bars in epoch seconds)
        self.aggc = {}         # (sym, tf, ym) -> (loaded at, aggregated bars)
        self.lock = threading.RLock()
        self._off = {}

    def available(self):
        return bool(self.bucket or self.folder)

    def _read(self, key):
        import gzip
        import os
        import subprocess
        try:
            if self.folder:
                path = os.path.join(self.folder, key + ".json.gz")
                if not os.path.isfile(path):
                    return None
                with open(path, "rb") as f:
                    data = f.read()
            else:
                r = subprocess.run(["aws", "s3", "cp", f"s3://{self.bucket}/{key}.json.gz", "-", "--only-show-errors"], capture_output=True, timeout=60)
                if r.returncode != 0 or not r.stdout:
                    return None
                data = r.stdout
            return json.loads(gzip.decompress(data))
        except Exception as e:  # pragma: no cover
            print("futures read failed", key, e)
            return None

    def _epoch(self, s):
        """'YYYY-MM-DDTHH:MM' in New York -> epoch seconds (the UTC offset looked up once per day)."""
        d = s[:10]
        off = self._off.get(d)
        if off is None:
            noon = datetime(int(d[:4]), int(d[5:7]), int(d[8:10]), 12, tzinfo=NY)
            off = self._off[d] = int(noon.utcoffset().total_seconds())
        naive = datetime(int(d[:4]), int(d[5:7]), int(d[8:10]), tzinfo=timezone.utc).timestamp()
        return int(naive) + int(s[11:13]) * 3600 + int(s[14:16]) * 60 - off

    def month(self, sym, ym, fresh=False):
        cur = datetime.now(NY).strftime("%Y-%m")
        ttl = 50 if ym >= cur else 6 * 3600
        with self.lock:
            hit = self.raw.get((sym, ym))
            if hit and (time.time() - hit[0] < ttl) and not fresh:
                return hit[1]
        j = self._read(f"{sym}/1m/{ym}") or {}
        bars = [[self._epoch(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), float(b[5] or 0)] for b in j.get("b") or []]
        with self.lock:
            self.raw[(sym, ym)] = (time.time(), bars)
            while len(self.raw) > self.MONTH_CACHE:
                self.raw.pop(min(self.raw, key=lambda k: self.raw[k][0]))
        return bars

    def _month_agg(self, sym, tf, ym):
        n, unit = parse_tf(tf)
        cur = datetime.now(NY).strftime("%Y-%m")
        with self.lock:
            hit = self.aggc.get((sym, tf, ym))
            if hit and (ym < cur or time.time() - hit[0] < 50):
                return hit[1]
        raw = self.month(sym, ym)
        out = raw if (n, unit) == (1, "m") else aggregate(raw, n, unit)
        with self.lock:
            self.aggc[(sym, tf, ym)] = (time.time(), out)
            if len(self.aggc) > 400:
                self.aggc.pop(min(self.aggc, key=lambda k: self.aggc[k][0]))
        return out

    @staticmethod
    def _prev_ym(ym):
        y, m = int(ym[:4]), int(ym[5:7]) - 1
        return f"{y - 1}-12" if m == 0 else f"{y}-{m:02d}"

    def bars(self, sym, tf, limit=1500, before=None):
        n, unit = parse_tf(tf)
        ym = datetime.fromtimestamp(before or time.time(), NY).strftime("%Y-%m")
        chunks, count, empty = [], 0, 0
        for _ in range(40):                                  # at most 40 months back
            xs = self._month_agg(sym, tf, ym)
            if before:
                xs = [b for b in xs if b[0] < before]
            if xs:
                chunks.append(xs)
                count += len(xs)
                empty = 0
            else:
                empty += 1
                if empty >= 2 and chunks or empty >= 3:
                    break
            if count >= limit:
                break
            ym = self._prev_ym(ym)
        out = []
        for xs in reversed(chunks):
            out.extend(list(b) for b in xs)
        if unit in ("D", "W", "M") or (n, unit) != (1, "m"):
            out = aggregate(out, n, unit)                    # (buckets across the month boundaries)
        return out[-limit:], count > limit

    def latest(self, sym):
        ym = datetime.now(NY).strftime("%Y-%m")
        xs = self.month(sym, ym)
        return xs[-1] if xs else None


FOREX = {"EURUSD": "Euro / US dollar (Dukascopy, hourly)", "GBPUSD": "British pound / US dollar (Dukascopy, hourly)",
         "USDJPY": "US dollar / Japanese yen (Dukascopy, hourly)", "AUDUSD": "Australian dollar / US dollar (Dukascopy, hourly)",
         "USDCAD": "US dollar / Canadian dollar (Dukascopy, hourly)", "USDCHF": "US dollar / Swiss franc (Dukascopy, hourly)",
         "NZDUSD": "New Zealand dollar / US dollar (Dukascopy, hourly)"}
FX_FROM = "2016-01"


def fx_bucket(t, n, unit):
    """Forex candles start at the forex day, 17:00 New York (as in the journal's Duomo engine): 4h = 17-21-01-05-09-13."""
    if unit == "h" or unit == "D":
        d = datetime.fromtimestamp(t, NY)
        day0 = datetime(d.year, d.month, d.day, 17, tzinfo=NY)
        if d.hour < 17:
            day0 -= timedelta(days=1)
            day0 = datetime(day0.year, day0.month, day0.day, 17, tzinfo=NY)
        s0 = int(day0.timestamp())
        if unit == "D":
            return s0
        sec = n * 3600
        return s0 + (t - s0) // sec * sec
    if unit == "W":                                       # the forex week opens Sunday 17:00 New York
        s0 = fx_bucket(t, 1, "D")
        d0 = datetime.fromtimestamp(s0, NY)
        back = (d0.weekday() - 6) % 7
        return int((d0 - timedelta(days=back)).timestamp()) if back else s0
    return bucket_start(t, n, unit)


class FxData:
    """The forex majors from Dukascopy's free hourly bid candles (the source of the journal's Duomo backtest), one file a
    month, cached on disk (past months for good, the current month for 10 minutes). Hourly and up only."""

    def __init__(self, folder):
        import os
        self.dir = os.path.join(folder, "fx")
        os.makedirs(self.dir, exist_ok=True)
        self.mem, self.lock = {}, threading.RLock()

    def _get(self, pair, ym):
        import lzma
        import os
        import struct
        cur = datetime.now(timezone.utc).strftime("%Y-%m")
        path = os.path.join(self.dir, f"{pair}_{ym}.json")
        with self.lock:
            hit = self.mem.get((pair, ym))
            if hit and (ym < cur or time.time() - hit[0] < 600):
                return hit[1]
        if ym < cur and os.path.isfile(path):
            with open(path) as f:
                rows = json.load(f)
        else:
            y, m = int(ym[:4]), int(ym[5:7])
            url = f"https://datafeed.dukascopy.com/datafeed/{pair}/{y}/{m - 1:02d}/BID_candles_hour_1.bi5"
            rows, why = None, ""
            for k in range(5):
                try:
                    raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux x86_64)", "Accept": "*/*"}), timeout=40).read()
                    raw = lzma.decompress(raw) if raw else b""
                    div = 1e3 if pair.endswith("JPY") else 1e5
                    t0 = int(datetime(y, m, 1, tzinfo=timezone.utc).timestamp())
                    rows = []
                    for i in range(0, len(raw) - 23, 24):
                        t, o, c, lo, hi, v = struct.unpack(">iiiiif", raw[i:i + 24])
                        if v > 0:
                            rows.append([t0 + t, o / div, hi / div, lo / div, c / div, round(v, 2)])
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 404:
                        rows = []
                        break
                    why = f"HTTP {e.code}"
                    time.sleep(1.5 * (k + 1))
                except Exception as e:
                    why = f"{type(e).__name__}: {str(e)[:80]}"
                    time.sleep(1.5 * (k + 1))
            if rows is None:
                raise ValueError(f"Could not download {pair} {ym} from Dukascopy ({why}).")
            if ym < cur:
                with open(path, "w") as f:
                    json.dump(rows, f)
        with self.lock:
            self.mem[(pair, ym)] = (time.time(), rows)
            while len(self.mem) > 200:
                self.mem.pop(min(self.mem, key=lambda k: self.mem[k][0]))
        return rows

    def _day(self, pair, day):
        """One day of 1-minute candles (Dukascopy day file, 00:00 UTC), cached on disk once the day is over."""
        import lzma
        import os
        import struct
        today = datetime.now(timezone.utc).date()
        path = os.path.join(self.dir, f"{pair}_{day.isoformat()}_m1.json")
        with self.lock:
            hit = self.mem.get((pair, day))
            if hit and (day < today or time.time() - hit[0] < 120):
                return hit[1]
        if day < today and os.path.isfile(path):
            with open(path) as f:
                rows = json.load(f)
        else:
            url = f"https://datafeed.dukascopy.com/datafeed/{pair}/{day.year}/{day.month - 1:02d}/{day.day:02d}/BID_candles_min_1.bi5"
            rows = None
            for k in range(3):
                try:
                    raw = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read()
                    raw = lzma.decompress(raw) if raw else b""
                    div = 1e3 if pair.endswith("JPY") else 1e5
                    t0 = int(datetime(day.year, day.month, day.day, tzinfo=timezone.utc).timestamp())
                    rows = []
                    for i in range(0, len(raw) - 23, 24):
                        t, o, c, lo, hi, v = struct.unpack(">iiiiif", raw[i:i + 24])
                        if v > 0:
                            rows.append([t0 + t, o / div, hi / div, lo / div, c / div, round(v, 2)])
                    break
                except urllib.error.HTTPError as e:
                    if e.code == 404:
                        rows = []
                        break
                    time.sleep(1 + k)
                except Exception:
                    time.sleep(1 + k)
            if rows is None:
                raise ValueError(f"Could not download {pair} {day} minutes from Dukascopy. Try again.")
            if day < today:
                with open(path, "w") as f:
                    json.dump(rows, f)
        with self.lock:
            self.mem[(pair, day)] = (time.time(), rows)
            while len(self.mem) > 400:
                self.mem.pop(min(self.mem, key=lambda k: self.mem[k][0]))
        return rows

    def _minutes(self, pair, tf, limit, before):
        n, unit = parse_tf(tf)
        sec = n * UNIT_SEC[unit]
        if sec < 60 or sec >= 3600 or 3600 % sec:
            raise ValueError(f"{pair}: forex intraday timeframes are 1m, 5m, 15m, 30m (and 1h and up).")
        days = max(2, min(130, int(limit * sec / 86400 * 7 / 5) + 2))
        end = datetime.fromtimestamp(before or time.time(), timezone.utc).date()
        from datetime import date as _date
        want = [end - timedelta(days=k) for k in range(days)]
        want = [d for d in want if d.weekday() != 5 and d >= _date(int(FX_FROM[:4]), int(FX_FROM[5:7]), 1)]
        from concurrent.futures import ThreadPoolExecutor
        errs = []

        def one(d):
            try:
                return self._day(pair, d)
            except ValueError as e:
                errs.append(str(e))
                return []
        with ThreadPoolExecutor(4) as ex:
            parts = list(ex.map(one, sorted(want)))
        if errs and not any(parts):
            raise ValueError(errs[0])
        rows = [list(r) for p in parts for r in p]
        if before:
            rows = [r for r in rows if r[0] < before]
        if sec > 60:
            rows = aggregate(rows, n, unit)
        return rows[-limit:], bool(rows) and min(want) > _date(int(FX_FROM[:4]), int(FX_FROM[5:7]), 1)

    def bars(self, pair, tf, limit=1500, before=None):
        n, unit = parse_tf(tf)
        if unit == "s":
            raise ValueError(f"{pair}: no seconds data for forex.")
        if unit == "m":
            return self._minutes(pair, tf, min(limit, 12000), before)
        sec = n * UNIT_SEC[unit]
        need = limit * sec // 3600 * 5 // 7 + 48             # hours of H1 to cover `limit` bars (weekends closed)
        end = datetime.fromtimestamp(before or time.time(), timezone.utc)
        ym, months = end.strftime("%Y-%m"), []
        got = 0
        while ym >= FX_FROM and got < need + 24 * 31 and len(months) < 400:      # one month extra: the first may be partial
            months.append(ym)
            got += 24 * 22
            y, m = int(ym[:4]), int(ym[5:7]) - 1
            ym = f"{y - 1}-12" if m == 0 else f"{y}-{m:02d}"
        from concurrent.futures import ThreadPoolExecutor
        errs = []

        def one(k):
            try:
                return self._get(pair, k)
            except ValueError as e:                          # a month Dukascopy won't give: a gap, not an empty chart
                errs.append(str(e))
                return []
        with ThreadPoolExecutor(3) as ex:
            parts = list(ex.map(one, reversed(months)))
        if errs and not any(parts):
            raise ValueError(errs[0])
        self.warn = errs[0] if errs else ""
        out = [list(r) for p in parts for r in p]
        if before:
            out = [r for r in out if r[0] < before]
        if (n, unit) != (1, "h"):
            agg = []
            for b in out:
                k = fx_bucket(b[0], n, unit)
                if agg and agg[-1][0] == k:
                    o = agg[-1]
                    o[2] = max(o[2], b[2]); o[3] = min(o[3], b[3]); o[4] = b[4]; o[5] += b[5]
                else:
                    agg.append([k, b[1], b[2], b[3], b[4], b[5]])
            out = agg
        more = bool(out) and months[-1] > FX_FROM and len(out) >= limit
        return out[-limit:], more

    def latest(self, pair):
        try:
            xs = self._day(pair, datetime.now(timezone.utc).date())
        except ValueError:
            xs = []
        if not xs:
            xs = self._get(pair, datetime.now(timezone.utc).strftime("%Y-%m"))
        return xs[-1] if xs else None


class WithFutures(Market):
    """A market plus NQ / ES from the journal's futures data. Everything else goes to the base market."""

    def __init__(self, base, fut, fx=None):
        super().__init__()
        self.base, self.fut, self.name, self.fx = base, fut, base.name, fx
        self.cur = base.cur
        self.fsubs, self.sent = set(), {}
        self._cb = None
        threading.Thread(target=self._poll, daemon=True).start()

    @property
    def on_bar(self):
        return self._cb

    @on_bar.setter
    def on_bar(self, f):
        self._cb = f
        if hasattr(self, "base"):
            self.base.on_bar = f

    def is_fut(self, sym):
        return sym in FUTURES or (self.fx is not None and sym in FOREX)

    def _src(self, sym):
        return self.fx if sym in FOREX and self.fx is not None else self.fut

    def stream_status(self):
        f = getattr(self.base, "stream_status", None)
        return f() if f else None

    def last(self, sym):
        if self.is_fut(sym):
            b = self._src(sym).latest(sym)
            return b[4] if b else None
        return self.base.last(sym)

    def search(self, q):
        qq = (q or "").strip().upper()
        fut = [{"symbol": s, "name": n, "type": "futures"} for s, n in FUTURES.items() if (not qq or qq in s or qq in n.upper()) and self.fut.available()]
        if self.fx is not None:
            fut += [{"symbol": s, "name": n, "type": "forex"} for s, n in FOREX.items() if not qq or qq in s or qq in n.upper()]
        return (fut + self.base.search(q))[:30]

    def bars(self, sym, tf, limit=1500, before=None, feed=None, rth=False):
        if self.is_fut(sym):
            return self._src(sym).bars(sym, tf, limit, before)
        return self.base.bars(sym, tf, limit, before, feed=feed, **({"rth": True} if rth else {}))

    def quotes(self, symbols):
        out = self.base.quotes([s for s in symbols if not self.is_fut(s)]) if any(not self.is_fut(s) for s in symbols) else {}
        for s in symbols:
            if self.is_fut(s):
                try:
                    xs = self._src(s).bars(s, "1D", 2)[0]
                except Exception:
                    xs = []
                if xs:
                    d, prev = xs[-1], (xs[-2][4] if len(xs) > 1 else xs[-1][1])
                    out[s] = {"last": d[4], "prev": prev, "open": d[1], "high": d[2], "low": d[3], "volume": d[5], "name": FUTURES.get(s) or FOREX.get(s)}
        return out

    def subscribe(self, symbols):
        self.fsubs = {s for s in symbols if self.is_fut(s)}
        self.subs = set(symbols)
        self.base.subscribe([s for s in symbols if not self.is_fut(s)])

    def _poll(self):
        while True:
            time.sleep(30)
            for s in list(self.fsubs):
                try:
                    b = self._src(s).latest(s)
                    if b and self.sent.get(s) != (b[0], b[4], b[5]):
                        self.sent[s] = (b[0], b[4], b[5])
                        self.cur[s] = list(b)
                        if self._cb:
                            self._cb(s, list(b))
                except Exception as e:  # pragma: no cover
                    print("futures poll failed", s, e)
