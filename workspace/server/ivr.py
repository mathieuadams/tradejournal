"""IV rank history for the charts: symbol "IVR:<TICKER>" served as daily bars.

open = the implied volatility in % (Unusual Whales' 30-day IV), high = low = close = the IV rank over 1 year (0-100).
A script reads it with request.security("IVR:" + syminfo.ticker, "D", close) (rank) / open (IV %).

The Unusual Whales token is the one saved in the journal (Data -> Unusual Whales): DynamoDB SK = DATASOURCE#uw,
KMS-encrypted, read with the aws cli (the instance role) like the Schwab login. History: GET /api/stock/{T}/iv-rank
a year per call (date + timespan=1y), walking back to 2018 at most; cached on disk, refreshed hourly."""
import base64
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

BASE = "https://api.unusualwhales.com/api/"
START = "2018-01-01"
FRESH = 3600


class IVR:
    def __init__(self, table, region, cache_dir):
        self.table, self.region, self.dir = table, region, os.path.join(cache_dir, "ivr")
        os.makedirs(self.dir, exist_ok=True)
        self.toks, self.good, self.tok_at, self.err, self.why = None, None, 0.0, "", ""
        self.floor = None                                   # the earliest date the token's plan serves (from its 403)
        self.mem, self.lock = {}, threading.Lock()

    def _aws(self, *args):
        r = subprocess.run(["aws", *args, "--region", self.region, "--output", "json"], capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise RuntimeError(r.stderr.strip()[:200])
        return json.loads(r.stdout or "null")

    def tokens(self):
        """Every Unusual Whales token saved in the table, newest first (the scan may find old / other accounts' ones)."""
        if self.toks and time.time() - self.tok_at < 600:
            return self.toks
        items = self._aws("dynamodb", "scan", "--table-name", self.table, "--filter-expression", "SK = :s",
                          "--expression-attribute-values", '{":s":{"S":"DATASOURCE#uw"}}', "--projection-expression", "enc, savedAt")["Items"]
        items.sort(key=lambda it: (it.get("savedAt") or {}).get("S") or "", reverse=True)
        out = []
        for it in items:
            enc = (it.get("enc") or {}).get("S")
            if not enc:
                continue
            path = "/tmp/uw.bin"
            with open(path, "wb") as f:
                f.write(base64.b64decode(enc))
            try:
                plain = self._aws("kms", "decrypt", "--ciphertext-blob", "fileb://" + path)["Plaintext"]
                out.append(base64.b64decode(plain).decode().strip())
            except Exception as e:
                self.err = str(e)[:160]
            finally:
                os.remove(path)
        if not out:
            raise RuntimeError("no Unusual Whales token saved in the journal (Data -> Unusual Whales)")
        self.toks, self.tok_at = out, time.time()
        if self.good not in out:
            self.good = None
        return out

    def _get(self, path, params):
        url = BASE + path + "?" + urllib.parse.urlencode(params)
        toks = self.tokens()
        order = ([self.good] if self.good else []) + [t for t in toks if t != self.good]
        last = None
        for tok in order:                                   # the newest token first; a refused one (401/403): the next
            req = urllib.request.Request(url, headers={"Authorization": "Bearer " + tok, "Accept": "application/json",
                                                       "UW-CLIENT-API-ID": "100001", "User-Agent": "tradejournal-futures/1.0"})
            for k in range(4):
                try:
                    with urllib.request.urlopen(req, timeout=60) as r:
                        self.good = tok
                        return json.loads(r.read() or b"{}")
                except urllib.error.HTTPError as e:
                    if e.code in (429, 503) and k < 3:
                        time.sleep(2 + 3 * k)
                        continue
                    if e.code in (400, 404, 422):
                        self.good = tok
                        return {}
                    last = e.code
                    try:                                    # Unusual Whales' own reason, for the error message
                        msg = json.loads(e.read() or b"{}")
                        self.why = str(msg.get("message") or msg.get("msg") or msg.get("error") or "")[:300]
                    except Exception:
                        self.why = ""
                    m = re.search(r"earliest date[^0-9]*(\d{4}-\d{2}-\d{2})", self.why, re.I)
                    if e.code == 403 and m:                 # the plan's history limit (API Basic / Advance): not a refusal
                        self.floor = m.group(1)
                        self.good = tok
                        return {}
                    break
            if last not in (401, 403):
                break
        if last in (401, 403):
            self.toks = None                                # re-read the table next time (a new token may be saved)
            raise RuntimeError(f"Unusual Whales refused the saved token{'s' if len(order) > 1 else ''} ({last}{': ' + self.why if self.why else ''})")
        raise RuntimeError(f"Unusual Whales error {last}{': ' + self.why if self.why else ''}")

    def fetch(self, sym):
        """{date: [IV %, rank]} from START to today."""
        rows = {}

        def take(r):
            for x in (r.get("data") if isinstance(r, dict) else r) or []:
                if not isinstance(x, dict):
                    continue
                d = str(x.get("date") or "")[:10]
                rk = _n(x.get("iv_rank_1y") if x.get("iv_rank_1y") is not None else x.get("iv_rank"))
                iv = _n(x.get("volatility") or x.get("iv") or x.get("implied_volatility"))
                if d and rk is not None:
                    rows[d] = [iv, rk]
        d = date.today()
        miss = 0
        for _ in range(12):
            if self.floor and d.isoformat() < self.floor:
                break                                       # the plan's history starts there
            n0 = len(rows)
            r = self._get(f"stock/{sym.replace('.', '/')}/iv-rank", {"date": d.isoformat(), "timespan": "1y"})
            if not r:
                if self.floor and d.isoformat() < self.floor:
                    break
                miss += 1
                if miss > 4:
                    break
                d -= timedelta(days=1)
                continue
            take(r)
            if len(rows) == n0 or (rows and min(rows) <= START):
                break
            d = date.fromisoformat(min(rows)) - timedelta(days=1)
        if rows and max(v[1] for v in rows.values()) <= 1.5:      # a 0-1 scale
            for v in rows.values():
                v[1] = v[1] * 100
        if rows and max((v[0] or 0) for v in rows.values()) <= 5:  # IV as a fraction: in %
            for v in rows.values():
                v[0] = v[0] * 100 if v[0] is not None else None
        return rows

    def contract(self, occ):
        """{date: {bid, ask, last, open, high, low, iv, und, vol, oi}} one contract's daily history (Unusual Whales
        option-contract/<OCC>/historic); cached on disk: an expired contract for good, a live one 6 hours."""
        path = os.path.join(self.dir, "c_" + occ + ".json")
        exp = "20" + occ[-15:-13] + "-" + occ[-13:-11] + "-" + occ[-11:-9]
        hit = None
        if os.path.exists(path):
            try:
                with open(path) as f:
                    hit = json.load(f)
            except Exception:
                hit = None
        if hit and (exp < date.fromtimestamp(hit["at"]).isoformat() or time.time() - hit["at"] < 6 * 3600):
            return hit["rows"]
        r = self._get(f"option-contract/{occ}/historic", {})
        rows = {}
        for x in (r.get("chains") or r.get("data") or []) if isinstance(r, dict) else []:
            d = str(x.get("date") or "")[:10]
            if not d:
                continue
            g = lambda k: _n(x.get(k))
            rows[d] = {"bid": g("nbbo_bid"), "ask": g("nbbo_ask"), "last": g("last_price"), "open": g("open_price"), "high": g("high_price"),
                       "low": g("low_price"), "iv": g("implied_volatility"), "und": g("underlying_close"), "vol": g("volume"), "oi": g("open_interest")}
        with open(path, "w") as f:
            json.dump({"rows": rows, "at": time.time()}, f)
        return rows

    def series(self, sym):
        sym = sym.upper()
        path = os.path.join(self.dir, sym.replace("/", "_") + ".json")
        with self.lock:
            hit = self.mem.get(sym)
        if not hit and os.path.exists(path):
            try:
                with open(path) as f:
                    hit = json.load(f)
            except Exception:
                hit = None
        if hit and time.time() - hit.get("at", 0) < FRESH:
            return hit["rows"]
        try:
            rows = self.fetch(sym)
            self.err = ""
        except Exception as e:
            self.err = str(e)[:160]
            if hit:
                return hit["rows"]
            raise
        hit = {"rows": rows, "at": time.time()}
        with self.lock:
            self.mem[sym] = hit
        with open(path, "w") as f:
            json.dump(hit, f)
        return rows

    def bars(self, sym, bucket, limit=1500, before=None):
        """Daily bars [t, IV %, rank, rank, rank, 0]; `bucket(epoch)` gives the day's bar time like the other daily bars."""
        rows = self.series(sym)
        out = []
        for d in sorted(rows):
            iv, rk = rows[d]
            t = bucket(int(datetime.fromisoformat(d).replace(hour=12, tzinfo=timezone.utc).timestamp()))
            if before and t >= before:
                continue
            out.append([t, round(iv, 2) if iv is not None else round(rk, 2), round(rk, 2), round(rk, 2), round(rk, 2), 0])
        return out[-limit:], False                             # the whole history at once


def _n(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None
