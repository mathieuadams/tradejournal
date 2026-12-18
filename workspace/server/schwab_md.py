"""Charles Schwab market data for the workspace's stocks: real prices from every exchange instead of Alpaca IEX.

The login is the one made in the journal (Data -> Charles Schwab), stored KMS-encrypted in DynamoDB under
SK = DATASOURCE#schwab. It is read here with the aws cli (the instance role), every 10 minutes (a new login is picked
up), and the 30-minute access token is refreshed in memory (Schwab keeps the same refresh token: the journal's login
stays valid). attach(alpaca_market) swaps, for stocks only:
  - quotes: GET /marketdata/v1/quotes
  - live: the subscribed stocks' quotes polled every 2 s, each new trade feeding the current minute bar
    (instead of Alpaca's IEX trade stream)
  - bars: the recent part of each chart from GET /marketdata/v1/pricehistory (1-minute bars ~48 days back, daily bars
    20 years); older history and research (feed='sip') stay on Alpaca.
Crypto and everything else stay on Alpaca. When Schwab fails (no login, expired), Alpaca is used as before."""
import base64
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from market import aggregate, bucket_start, is_crypto, parse_tf, rth_bar, UNIT_SEC, NAMES

TOKEN = "https://api.schwabapi.com/v1/oauth/token"
MD = "https://api.schwabapi.com/marketdata/v1/"
MIN_DAYS = 45                       # how far back Schwab's minute bars are asked for


class Schwab:
    def __init__(self, table, region):
        self.table, self.region = table, region
        self.sec, self.loaded, self.access, self.exp = None, 0.0, None, 0.0
        self.err, self.ok_at, self.tick, self.busy = "", 0.0, 0.0, False
        self.lock = threading.Lock()

    # ------------------------------------------------------------------ login
    def _aws(self, *args):
        r = subprocess.run(["aws", *args, "--region", self.region, "--output", "json"], capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise RuntimeError(r.stderr.strip()[:200])
        return json.loads(r.stdout or "null")

    def load(self):
        """The newest Schwab login in the table whose 7-day refresh token hasn't expired (the scan may also find old ones)."""
        items = self._aws("dynamodb", "scan", "--table-name", self.table, "--filter-expression", "SK = :s",
                          "--expression-attribute-values", '{":s":{"S":"DATASOURCE#schwab"}}',
                          "--projection-expression", "enc, loginAt, refreshExpires")["Items"]
        val = lambda it, k: (it.get(k) or {}).get("S") or ""
        items.sort(key=lambda it: val(it, "loginAt"), reverse=True)
        now = datetime.now(timezone.utc).isoformat()
        expired = None
        for it in items:
            enc = val(it, "enc")
            if not enc or not val(it, "loginAt"):
                continue
            ex = val(it, "refreshExpires")
            if ex and _utc(ex) < now:
                expired = expired or ex[:16].replace("T", " ")
                continue
            path = "/tmp/sch.bin"
            with open(path, "wb") as f:
                f.write(base64.b64decode(enc))
            try:
                plain = self._aws("kms", "decrypt", "--ciphertext-blob", "fileb://" + path)["Plaintext"]
            finally:
                os.remove(path)
            sec = json.loads(base64.b64decode(plain))
            if sec.get("refresh"):
                with self.lock:
                    if not self.sec or sec.get("refresh") != self.sec.get("refresh"):
                        self.access, self.exp = sec.get("access"), datetime.fromisoformat(sec["accessExp"]).timestamp() if sec.get("accessExp") else 0
                    self.sec, self.loaded = sec, time.time()
                    self.login_at = val(it, "loginAt")
                return True
        if expired:
            raise RuntimeError(f"Schwab login expired ({expired}; Schwab's 7-day limit): log in again in the journal (Data -> Charles Schwab)")
        raise RuntimeError("no Schwab login saved in the journal (Data -> Charles Schwab)")

    def _reload(self):
        try:
            self.load()
            self.err = ""
        except Exception as e:
            self.err = str(e)[:160]
            self.loaded = time.time()                          # try again later, not on every call
        finally:
            self.busy = False

    def reload_now(self):
        """Read the journal's newest login right away and drop the cached access token (a new login was just made)."""
        try:
            self.load()
            self.err = ""
        except Exception as e:
            self.err = str(e)[:160]
        with self.lock:
            self.access, self.exp = None, 0
        return bool(self.sec)

    def ready(self):
        """True when a login is loaded. The first load waits (once a minute at most); the 10-minute re-read runs behind."""
        age = time.time() - self.loaded
        if not self.sec and age > 60 and not self.busy:
            self.busy = True
            self._reload()
        elif self.sec and age > 600 and not self.busy:
            self.busy = True
            threading.Thread(target=self._reload, daemon=True).start()
        return bool(self.sec)

    def _token(self):
        with self.lock:
            if self.access and self.exp > time.time() + 60:
                return self.access
            s = self.sec
        basic = base64.b64encode(f"{s['appKey']}:{s['appSecret']}".encode()).decode()
        req = urllib.request.Request(TOKEN, method="POST", data=urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": s["refresh"]}).encode(),
                                     headers={"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                t = json.loads(r.read())
        except urllib.error.HTTPError as e:
            self.loaded = 0                                    # maybe a new login in the journal: read it again
            self.sec = None
            raise RuntimeError(f"Schwab login refused ({e.code}): log in again in the journal (Data -> Charles Schwab)")
        with self.lock:
            self.access, self.exp = t["access_token"], time.time() + int(t.get("expires_in") or 1800)
        return self.access

    def get(self, path, params):
        if not self.ready():
            raise RuntimeError(self.err or "Schwab not connected")
        url = MD + path + "?" + urllib.parse.urlencode(params)
        for attempt in range(2):
            req = urllib.request.Request(url, headers={"Authorization": f"Bearer {self._token()}", "Accept": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    self.ok_at = time.time()
                    return json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                if e.code == 401 and attempt == 0:
                    self.exp = 0
                    continue
                self.err = f"Schwab {e.code}: {e.read().decode(errors='replace')[:120]}"
                raise RuntimeError(self.err)

    # ------------------------------------------------------------------ data
    def quotes(self, syms):
        d = {}
        for i in range(0, len(syms), 100):              # a long watchlist: 100 symbols per request
            d.update(self.get("quotes", {"symbols": ",".join(syms[i:i + 100]), "fields": "quote,reference"}) or {})
        out = {}
        for s in syms:
            x = d.get(s) or {}
            q, ref = x.get("quote") or {}, x.get("reference") or {}
            if q.get("lastPrice") is None:
                continue
            last = q["mark"] if overnight() and q.get("mark") else q["lastPrice"]   # overnight: the 24/5 quote
            out[s] = {"last": last, "prev": q.get("closePrice"), "open": q.get("openPrice"), "high": q.get("highPrice"),
                      "low": q.get("lowPrice"), "volume": q.get("totalVolume"), "bid": q.get("bidPrice"), "ask": q.get("askPrice"),
                      "bidSize": q.get("bidSize"), "askSize": q.get("askSize"),
                      "name": NAMES.get(s) or ref.get("description") or s, "t": (q.get("tradeTime") or 0) / 1000,
                      "mark": q.get("mark"), "qt": (q.get("quoteTime") or 0) / 1000}
        return out

    def chain(self, und, exp=None):
        """The live option chain: [{symbol (OCC), exp, k, call, bid, ask, last, vol, oi, iv, delta, gamma, theta, vega}].
        One expiration when `exp` is given (YYYY-MM-DD), else all."""
        p = {"symbol": und, "contractType": "ALL", "strategy": "SINGLE", "includeUnderlyingQuote": "true"}
        if exp:
            p.update(fromDate=exp, toDate=exp)
        d = self.get("chains", p)
        out = []
        for side, call in (("callExpDateMap", True), ("putExpDateMap", False)):
            for ek, strikes in (d.get(side) or {}).items():
                e = ek.split(":")[0]
                for ks, cs in (strikes or {}).items():
                    for c in cs or []:
                        sym = (c.get("symbol") or "").replace(" ", "")
                        def num(v):
                            try:
                                x = float(v)
                                return None if x != x or x in (-999.0, 999.0) else x
                            except (TypeError, ValueError):
                                return None
                        iv = num(c.get("volatility"))
                        out.append({"symbol": sym, "exp": e, "k": float(ks), "call": call, "bid": num(c.get("bid")) or 0.0, "ask": num(c.get("ask")) or 0.0,
                                    "last": num(c.get("last")), "vol": int(c.get("totalVolume") or 0), "oi": int(c.get("openInterest") or 0),
                                    "iv": iv / 100 if iv and iv > 0 else None, "delta": num(c.get("delta")), "gamma": num(c.get("gamma")),
                                    "theta": num(c.get("theta")), "vega": num(c.get("vega")), "etype": c.get("expirationType") or ""})
        return out

    def history(self, sym, start, end, freq):
        """[[t, o, h, l, c, v]]: freq = minutes (1, 5, 10, 15, 30) or "D"."""
        p = {"symbol": sym, "startDate": int(start * 1000), "endDate": int(end * 1000), "needExtendedHoursData": "true"}
        p.update({"periodType": "year", "frequencyType": "daily", "frequency": 1} if freq == "D" else
                 {"periodType": "day", "frequencyType": "minute", "frequency": freq})
        d = self.get("pricehistory", p)
        return [[int(c["datetime"] // 1000), c["open"], c["high"], c["low"], c["close"], c.get("volume", 0)] for c in d.get("candles") or []]


def _utc(s):
    """An ISO time (any offset, or none = UTC) as a comparable UTC ISO string."""
    try:
        d = datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc).isoformat()
    except ValueError:
        return s


NY = ZoneInfo("America/New_York")


def overnight(t=None):
    """Schwab's overnight session: 8 pm - 4 am New York, Sunday night to Friday morning."""
    d = datetime.fromtimestamp(t or time.time(), NY)
    if d.hour >= 20:
        return d.weekday() in (6, 0, 1, 2, 3)
    if d.hour < 4:
        return d.weekday() in (0, 1, 2, 3, 4)
    return False


def attach(m, sch):
    """Route market `m`'s (AlpacaMarket) stock quotes, live prices and recent bars through Schwab."""
    m.schwab = sch
    o_quotes, o_bars, o_sub, o_status = m.quotes, m.bars, m.subscribe, m.stream_status
    live = {"syms": set(), "seen": {}, "vol": {}, "l1": {}}

    def quotes(symbols):
        st = [s for s in symbols if not is_crypto(s)]
        out = {}
        if st and sch.ready():
            try:
                for i in range(0, len(st), 100):
                    out.update(sch.quotes(st[i:i + 100]))
            except Exception as e:
                sch.err = str(e)[:160]
        rest = [s for s in symbols if s not in out]
        if rest:
            out.update(o_quotes(rest))
        return out

    def bars(sym, tf, limit=1500, before=None, feed=None, rth=False):
        rows, more = o_bars(sym, tf, limit, before, feed=feed, rth=rth)
        if is_crypto(sym) or feed == "sip" or not sch.ready():
            return rows, more
        try:
            n, unit = parse_tf(tf)
            sec = n * UNIT_SEC[unit]
            end = before or time.time()
            if unit in ("D", "W", "M"):
                start = rows[0][0] if rows else end - sec * limit * 1.6
                got = sch.history(sym, start, end, "D")
                got = [[bucket_start(b[0] + 43200, 1, "D")] + b[1:] for b in got]
                if (n, unit) != (1, "D"):
                    got = aggregate(got, n, unit)
            else:
                mins = sec // 60 if unit != "s" else 1
                f = max(x for x in (1, 5, 10, 15, 30) if mins % x == 0) if mins >= 1 else 1
                start = max(end - MIN_DAYS * 86400, rows[0][0] if rows else end - sec * limit * 3.2)
                got = sch.history(sym, start, end, f)
                if rth:
                    got = [b for b in got if rth_bar(b[0], f * 60)]
                got = aggregate(got, n, unit) if sec != f * 60 else got
            if before:
                got = [b for b in got if b[0] < before]
            if got:
                k = got[0][0]
                rows = [b for b in rows if b[0] < k] + got        # Schwab replaces Alpaca from its first bar on
                cur = m.cur.get(sym)
                if cur and not before and unit not in ("D", "W", "M") and bucket_start(cur[0], n, unit) == rows[-1][0]:
                    r = rows[-1]; r[2] = max(r[2], cur[2]); r[3] = min(r[3], cur[3]); r[4] = cur[4]
                elif cur and not before and unit in ("D", "W", "M") and rth_bar(cur[0], 60):   # daily = the regular session: no after-hours prices
                    r = rows[-1]; r[2] = max(r[2], cur[4]); r[3] = min(r[3], cur[4]); r[4] = cur[4]
        except Exception as e:
            sch.err = str(e)[:160]
        return rows[-limit:], more

    def subscribe(symbols):
        o_sub(symbols)
        live["syms"] = {s for s in symbols if not is_crypto(s)}
        if sch.sec:
            m.want["stocks"] = set()                      # stocks come from Schwab: no Alpaca IEX trades mixed in

    def poll():
        while True:
            time.sleep(2)
            syms = sorted(live["syms"])
            if not syms or not sch.ready():
                continue
            m.want["stocks"] = set()
            try:
                q = sch.quotes(syms[:200])
            except Exception as e:
                sch.err = str(e)[:160]
                m.want["stocks"] = set(live["syms"])     # Schwab down: back to Alpaca's stream
                continue
            night = overnight()
            now_ = time.time()
            for s, x in q.items():
                live["l1"][s] = (now_, x)                       # the Active Trader ladder: the latest bid / ask (2 s old at most)
                if night and x.get("mark") and x.get("qt"):     # 8 pm - 4 am ET (Schwab 24/5): the overnight quote, as on thinkorswim
                    key = (x["qt"], x["mark"])
                    if live["seen"].get(s) != key:
                        live["seen"][s] = key
                        sch.tick = time.time()
                        m._trade(s, x["mark"], 0, x["qt"] if x["qt"] > time.time() - 120 else time.time())
                    continue
                key = (x["t"], x["last"])
                if live["seen"].get(s) == key or not x["t"]:
                    continue
                live["seen"][s] = key
                v0 = live["vol"].get(s)
                live["vol"][s] = x["volume"] or 0
                size = max(0, (x["volume"] or 0) - v0) if v0 is not None else 0
                sch.tick = time.time()
                m._trade(s, x["last"], size, x["t"] if x["t"] > time.time() - 120 else time.time())

    def stream_status():
        if not sch.sec:
            st = o_status()
            st["schwab"] = sch.err or "not connected"           # why the fallback (shown on the pill)
            if sch.err:
                st["err"] = (st.get("err") or "") + f" · Schwab: {sch.err}"
            return st
        ok = time.time() - sch.ok_at < 30
        return {"feed": "schwab", "up": ok, "err": sch.err if not ok else "", "age": round(time.time() - sch.tick, 1) if sch.tick else None}

    def l1(sym):
        """Level 1 for the ladder: the poll's quote when fresh (no extra Schwab call), else one quote request."""
        got = live["l1"].get(sym)
        if got and time.time() - got[0] < 5:
            return got[1]
        return (quotes([sym]) or {}).get(sym)

    m.quotes, m.bars, m.subscribe, m.stream_status, m.l1 = quotes, bars, subscribe, stream_status, l1
    threading.Thread(target=poll, daemon=True).start()
    threading.Thread(target=sch.ready, daemon=True).start()
    return m
