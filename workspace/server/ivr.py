"""IV rank history for the charts: symbol "IVR:<TICKER>" served as daily bars.

open = the implied volatility in % (Unusual Whales' 30-day IV), high = low = close = the IV rank over 1 year (0-100).
A script reads it with request.security("IVR:" + syminfo.ticker, "D", close) (rank) / open (IV %).

The Unusual Whales token is the one saved in the journal (Data -> Unusual Whales): DynamoDB SK = DATASOURCE#uw,
KMS-encrypted, read with the aws cli (the instance role) like the Schwab login. History: GET /api/stock/{T}/iv-rank
a year per call (date + timespan=1y), walking back to 2018 at most; cached on disk, refreshed hourly."""
import base64
import json
import os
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
        self.tok, self.tok_at, self.err = None, 0.0, ""
        self.mem, self.lock = {}, threading.Lock()

    def _aws(self, *args):
        r = subprocess.run(["aws", *args, "--region", self.region, "--output", "json"], capture_output=True, text=True, timeout=120)
        if r.returncode:
            raise RuntimeError(r.stderr.strip()[:200])
        return json.loads(r.stdout or "null")

    def token(self):
        if self.tok and time.time() - self.tok_at < 600:
            return self.tok
        items = self._aws("dynamodb", "scan", "--table-name", self.table, "--filter-expression", "SK = :s",
                          "--expression-attribute-values", '{":s":{"S":"DATASOURCE#uw"}}', "--projection-expression", "enc")["Items"]
        for it in items:
            enc = (it.get("enc") or {}).get("S")
            if not enc:
                continue
            path = "/tmp/uw.bin"
            with open(path, "wb") as f:
                f.write(base64.b64decode(enc))
            try:
                plain = self._aws("kms", "decrypt", "--ciphertext-blob", "fileb://" + path)["Plaintext"]
            finally:
                os.remove(path)
            self.tok, self.tok_at = base64.b64decode(plain).decode().strip(), time.time()
            return self.tok
        raise RuntimeError("no Unusual Whales token saved in the journal (Data -> Unusual Whales)")

    def _get(self, path, params):
        url = BASE + path + "?" + urllib.parse.urlencode(params)
        req = urllib.request.Request(url, headers={"Authorization": "Bearer " + self.token(), "Accept": "application/json",
                                                   "User-Agent": "tradejournal-workspace/1.0"})
        for k in range(4):
            try:
                with urllib.request.urlopen(req, timeout=60) as r:
                    return json.loads(r.read() or b"{}")
            except urllib.error.HTTPError as e:
                if e.code in (429, 503) and k < 3:
                    time.sleep(2 + 3 * k)
                    continue
                if e.code in (400, 404, 422):
                    return {}
                raise RuntimeError(f"Unusual Whales error {e.code}")
        return {}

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
            n0 = len(rows)
            r = self._get(f"stock/{sym.replace('.', '/')}/iv-rank", {"date": d.isoformat(), "timespan": "1y"})
            if not r:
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
