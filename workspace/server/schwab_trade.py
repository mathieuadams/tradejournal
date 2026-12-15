"""Live trading in the user's Charles Schwab accounts (Trader API, https://api.schwabapi.com/trader/v1), with the journal's
Schwab login (the same one schwab_md uses for market data). The Schwab app must have the "Accounts and Trading
Production" API product as well as "Market Data Production".

  accounts()                 every account: number (masked), type, equity (liquidation value), cash, buying power, day P&L,
                             positions (stocks and options, with average price, mark and P&L)
  fills(days)                filled trades from /transactions?types=TRADE: one row per leg, with the cash it moved (fees in)
  orders(days)               working and recent orders
  place(acct, order)         one order (stock or single option leg): market, limit, stop, stop-limit; DAY or GTC
  cancel(acct, order_id)

FakeTrade is an in-memory broker with the same interface (dev server and tests), seeded with a WDC call trade."""
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

TRADER = "https://api.schwabapi.com/trader/v1/"
OCC = re.compile(r"^([A-Z.]{1,6})\s*(\d{6})([CP])(\d{8})$")


class TradeError(Exception):
    pass


def occ_parse(sym):
    """'WDC   260116C00350000' or 'WDC260116C00350000' -> (root, 'YYYY-MM-DD', 'C'|'P', strike) or None."""
    m = OCC.match((sym or "").upper().strip())
    if not m:
        return None
    d = m.group(2)
    return m.group(1), f"20{d[:2]}-{d[2:4]}-{d[4:]}", m.group(3), int(m.group(4)) / 1000


def to_schwab(occ):
    p = occ_parse(occ)
    if not p:
        return occ
    root, exp, cp, k = p
    return f"{root:<6}{exp[2:4]}{exp[5:7]}{exp[8:]}{cp}{int(round(k * 1000)):08d}"


def to_occ(sym):
    p = occ_parse(sym)
    if not p:
        return sym
    root, exp, cp, k = p
    return f"{root}{exp[2:4]}{exp[5:7]}{exp[8:]}{cp}{int(round(k * 1000)):08d}"


def _num(v, d=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def _mask(n):
    n = str(n or "")
    return "••" + n[-3:] if n else ""


def _pos(p):
    ins = p.get("instrument") or {}
    qty = _num(p.get("longQuantity")) - _num(p.get("shortQuantity"))
    opt = ins.get("assetType") == "OPTION"
    mult = 100 if opt else 1
    mv = _num(p.get("marketValue"))
    sym = to_occ(ins.get("symbol")) if opt else ins.get("symbol")
    po = occ_parse(sym) if opt else None
    avg = _num(p.get("averagePrice")) or _num(p.get("averageLongPrice")) or _num(p.get("averageShortPrice"))
    return {"symbol": sym, "asset": "option" if opt else "stock" if ins.get("assetType") in ("EQUITY", "ETF", "COLLECTIVE_INVESTMENT") else (ins.get("assetType") or "").lower(),
            "underlying": (ins.get("underlyingSymbol") or (po[0] if po else ins.get("symbol"))), "qty": qty, "avg": avg,
            "mark": abs(mv / (qty * mult)) if qty else 0.0, "value": mv, "mult": mult,
            "pnl": _num(p.get("longOpenProfitLoss")) + _num(p.get("shortOpenProfitLoss")), "day": _num(p.get("currentDayProfitLoss")),
            "exp": po[1] if po else None, "cp": po[2] if po else None, "strike": po[3] if po else None, "desc": ins.get("description")}


def _fill_rows(tx):
    """One Schwab TRADE transaction -> one row per traded leg (fees and the cash split by leg cost)."""
    items = tx.get("transferItems") or []
    legs = [x for x in items if (x.get("instrument") or {}).get("assetType") not in ("CURRENCY", None) and not x.get("feeType")]
    fees = sum(abs(_num(x.get("cost"))) for x in items if x.get("feeType"))
    tot = sum(abs(_num(x.get("cost"))) for x in legs) or 1.0
    out = []
    for k, x in enumerate(legs):
        ins = x["instrument"]
        opt = ins.get("assetType") == "OPTION"
        sym = to_occ(ins.get("symbol")) if opt else ins.get("symbol")
        po = occ_parse(sym) if opt else None
        qty = _num(x.get("amount"))
        cost = _num(x.get("cost"))                       # negative = paid
        fee = fees * abs(cost) / tot
        out.append({"id": f"{tx.get('activityId')}:{k}", "t": tx.get("time") or tx.get("tradeDate"), "symbol": sym, "asset": "option" if opt else "stock",
                    "underlying": ins.get("underlyingSymbol") or (po[0] if po else sym), "qty": qty, "price": _num(x.get("price")),
                    "cash": round(cost - fee, 2), "fees": round(fee, 2), "effect": (x.get("positionEffect") or "").lower() or None,
                    "orderId": tx.get("orderId"), "mult": 100 if opt else 1, "exp": po[1] if po else None, "cp": po[2] if po else None,
                    "strike": po[3] if po else None})
    return out


def order_body(o):
    """A Schwab order from {symbol, asset, instruction, qty, type, price, stop, duration, session}."""
    asset = "OPTION" if o.get("asset") == "option" else "EQUITY"
    ins = str(o.get("instruction") or "").upper()
    ok = ("BUY", "SELL", "SELL_SHORT", "BUY_TO_COVER") if asset == "EQUITY" else ("BUY_TO_OPEN", "BUY_TO_CLOSE", "SELL_TO_OPEN", "SELL_TO_CLOSE")
    if ins not in ok:
        raise TradeError(f"instruction: {', '.join(ok)}")
    qty = int(_num(o.get("qty")))
    if qty < 1:
        raise TradeError("Quantity must be at least 1.")
    typ = str(o.get("type") or "MARKET").upper()
    if typ not in ("MARKET", "LIMIT", "STOP", "STOP_LIMIT"):
        raise TradeError("type: MARKET, LIMIT, STOP or STOP_LIMIT")
    sym = to_schwab(o["symbol"]) if asset == "OPTION" else str(o.get("symbol") or "").upper()
    if not sym or (asset == "OPTION" and not occ_parse(sym)):
        raise TradeError("Bad symbol.")
    body = {"orderType": typ, "session": str(o.get("session") or "NORMAL").upper(), "duration": str(o.get("duration") or "DAY").upper(),
            "orderStrategyType": "SINGLE", "orderLegCollection": [{"instruction": ins, "quantity": qty, "instrument": {"symbol": sym, "assetType": asset}}]}
    dig = 2
    if typ in ("LIMIT", "STOP_LIMIT"):
        p = _num(o.get("price"))
        if p <= 0:
            raise TradeError("Limit price required.")
        body["price"] = f"{p:.{dig}f}"
    if typ in ("STOP", "STOP_LIMIT"):
        s = _num(o.get("stop"))
        if s <= 0:
            raise TradeError("Stop price required.")
        body["stopPrice"] = f"{s:.{dig}f}"
    if asset == "OPTION" and typ == "MARKET":
        body["session"] = "NORMAL"
    return body


def _fill_px(o):
    q = px = 0.0
    for act in o.get("orderActivityCollection") or []:
        for ex in act.get("executionLegs") or []:
            q += _num(ex.get("quantity"))
            px += _num(ex.get("quantity")) * _num(ex.get("price"))
    return round(px / q, 4) if q else None


def _order_row(o, acct):
    leg = (o.get("orderLegCollection") or [{}])[0]
    ins = leg.get("instrument") or {}
    opt = ins.get("assetType") == "OPTION"
    return {"id": str(o.get("orderId")), "account": acct, "symbol": to_occ(ins.get("symbol")) if opt else ins.get("symbol"), "asset": "option" if opt else "stock",
            "underlying": ins.get("underlyingSymbol") or (occ_parse(ins.get("symbol") or "") or [ins.get("symbol")])[0],
            "instruction": leg.get("instruction"), "qty": _num(o.get("quantity")), "filled": _num(o.get("filledQuantity")), "type": o.get("orderType"),
            "price": _num(o.get("price")) or None, "stop": _num(o.get("stopPrice")) or None, "status": o.get("status"), "at": o.get("enteredTime"),
            "cancelable": bool(o.get("cancelable")), "fillPrice": _fill_px(o), "why": o.get("statusDescription"), "duration": o.get("duration")}


class SchwabTrade:
    def __init__(self, sch):
        self.sch = sch                                     # schwab_md.Schwab: the login and its access token
        self.hashes, self.hash_at, self.cache = {}, 0.0, {}
        self.lock = threading.Lock()

    def configured(self):
        return self.sch is not None

    def call(self, method, path, params=None, body=None, what=None):
        try:
            try:
                return self._call(method, path, params, body)
            except TradeError:
                # maybe a newer login in the journal (e.g. made after adding "Accounts and Trading"): load it, try once more
                if method == "GET" and self.sch is not None and time.time() - getattr(self, "reloaded", 0) > 60:
                    self.reloaded = time.time()
                    self.sch.reload_now()
                    return self._call(method, path, params, body)
                raise
        except TradeError as e:
            raise TradeError(f"{what or path.split('/')[-1] or path}: {e}")

    def _call(self, method, path, params=None, body=None):
        if not self.sch or not self.sch.ready():
            raise TradeError((self.sch.err if self.sch else "") or "No Schwab login: log in in the journal (Data -> Charles Schwab).")
        url = TRADER + path + ("?" + urllib.parse.urlencode(params) if params else "")
        for attempt in range(2):
            hdr = {"Authorization": f"Bearer {self.sch._token()}", "Accept": "application/json"}
            if body is not None:
                hdr["Content-Type"] = "application/json"        # only with a body (Schwab's gateway can fail on GET + Content-Type)
            req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None, headers=hdr)
            try:
                with urllib.request.urlopen(req, timeout=25) as r:
                    raw = r.read()
                    return (json.loads(raw) if raw else None), dict(r.headers)
            except urllib.error.HTTPError as e:
                if e.code == 401 and attempt == 0:
                    self.sch.exp = 0
                    continue
                detail = e.read().decode(errors="replace")[:300]
                if e.code in (401, 403):
                    raise TradeError(f"Schwab refused ({e.code}): {detail}. Does your Schwab app have the 'Accounts and Trading Production' API product?")
                raise TradeError(f"Schwab error {e.code}: {detail}")
            except urllib.error.URLError as e:
                raise TradeError(f"Schwab couldn't be reached: {e.reason}")

    def _hash(self, acct):
        if time.time() - self.hash_at > 3600 or acct not in self.hashes:
            rows, _ = self.call("GET", "accounts/accountNumbers", what="account numbers")
            self.hashes = {str(r["accountNumber"]): r["hashValue"] for r in rows or []}
            self.hash_at = time.time()
        if acct not in self.hashes:
            raise TradeError("Unknown account.")
        return self.hashes[acct]

    def _cached(self, key, ttl, fn):
        with self.lock:
            hit = self.cache.get(key)
            if hit and time.time() - hit[0] < ttl:
                return hit[1]
        v = fn()
        with self.lock:
            self.cache[key] = (time.time(), v)
        return v

    def _acct_rows(self):
        """Every account with positions. Schwab sometimes fails one way and not another: the combined call, then one
        account at a time, then without positions (the error of each try is kept for the check)."""
        self.tries = []
        try:
            rows, _ = self.call("GET", "accounts", {"fields": "positions"}, what="accounts with positions")
            return rows or []
        except TradeError as e:
            self.tries.append(str(e))
        rows, _ = self.call("GET", "accounts/accountNumbers", what="account numbers")
        self.hashes = {str(r["accountNumber"]): r["hashValue"] for r in rows or []}
        self.hash_at = time.time()
        out = []
        for num, h in self.hashes.items():
            try:
                r, _ = self.call("GET", f"accounts/{h}", {"fields": "positions"}, what=f"account {_mask(num)} with positions")
            except TradeError as e:
                self.tries.append(str(e))
                r, _ = self.call("GET", f"accounts/{h}", what=f"account {_mask(num)}")
            out.append(r)
        return out

    def accounts(self, fresh=False):
        def get():
            out = []
            for r in self._acct_rows():
                a = r.get("securitiesAccount") or {}
                cb, ib = a.get("currentBalances") or {}, a.get("initialBalances") or {}
                ps = [_pos(p) for p in a.get("positions") or []]
                eq = _num(cb.get("liquidationValue")) or _num((r.get("aggregatedBalance") or {}).get("liquidationValue")) or _num(ib.get("liquidationValue"))
                out.append({"id": str(a.get("accountNumber")), "label": f"{(a.get('type') or '').title()} {_mask(a.get('accountNumber'))}", "type": a.get("type"),
                            "equity": eq, "cash": _num(cb.get("cashBalance")) or _num(cb.get("availableFunds")), "buyingPower": _num(cb.get("buyingPower")),
                            "start": _num(ib.get("liquidationValue")) or _num(ib.get("accountValue")), "day": round(sum(p["day"] for p in ps), 2), "positions": ps,
                            "warn": "; ".join(getattr(self, "tries", []))[:300] or None})
            return out
        if fresh:
            self.cache.pop("acc", None)
        return self._cached("acc", 15, get)

    def _fills_from_orders(self, acct, days):
        """Fills rebuilt from the filled orders' executions (when /transactions fails): price and time of each execution."""
        h = self._hash(acct)
        end = datetime.now(timezone.utc)
        rows, _ = self.call("GET", f"accounts/{h}/orders", {"fromEnteredTime": (end - timedelta(days=min(days, 59))).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                                                           "toEnteredTime": end.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "status": "FILLED"}, what="filled orders")
        out = []
        for o in rows or []:
            legs = {l.get("legId"): l for l in o.get("orderLegCollection") or []}
            for act in o.get("orderActivityCollection") or []:
                for k, ex in enumerate(act.get("executionLegs") or []):
                    leg = legs.get(ex.get("legId")) or (o.get("orderLegCollection") or [{}])[0]
                    ins = leg.get("instrument") or {}
                    opt = ins.get("assetType") == "OPTION"
                    sym = to_occ(ins.get("symbol")) if opt else ins.get("symbol")
                    po = occ_parse(sym) if opt else None
                    q = _num(ex.get("quantity")) * (1 if str(leg.get("instruction", "")).startswith("BUY") else -1)
                    mult = 100 if opt else 1
                    out.append({"id": f"o{o.get('orderId')}:{act.get('activityId')}:{k}", "t": ex.get("time"), "symbol": sym, "asset": "option" if opt else "stock",
                                "underlying": ins.get("underlyingSymbol") or (po[0] if po else sym), "qty": q, "price": _num(ex.get("price")),
                                "cash": round(-q * _num(ex.get("price")) * mult, 2), "fees": 0.0,
                                "effect": "closing" if "CLOSE" in str(leg.get("instruction")) else "opening" if opt else None,
                                "orderId": o.get("orderId"), "mult": mult, "exp": po[1] if po else None, "cp": po[2] if po else None, "strike": po[3] if po else None,
                                "fromOrders": True})
        return out

    def fills(self, acct, days=120):
        def get():
            h = self._hash(acct)
            end = datetime.now(timezone.utc)
            out, errs, stop = [], [], end
            start_all = end - timedelta(days=min(days, 365))
            while stop > start_all:                          # 60 days per call, newest first; a failing piece is skipped
                start = max(start_all, stop - timedelta(days=60))
                try:
                    rows, _ = self.call("GET", f"accounts/{h}/transactions", {"startDate": start.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                                                                               "endDate": stop.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "types": "TRADE"}, what="transactions")
                    for tx in rows or []:
                        out += _fill_rows(tx)
                except TradeError as e:
                    errs.append(f"{start:%Y-%m-%d}…{stop:%Y-%m-%d}: {e}")
                stop = start
            if errs and not out:                             # transactions unusable: the filled orders instead (last ~2 months)
                try:
                    out = self._fills_from_orders(acct, days)
                    errs.append("using the filled orders' executions instead (fees not included)")
                except TradeError as e:
                    errs.append(str(e))
            self.fill_errs = errs
            out.sort(key=lambda f: f["t"] or "")
            return out
        return self._cached(("fills", acct, days), 30, get)

    def orders(self, acct, days=60):                       # 60 days: GTC orders placed weeks ago still working
        h = self._hash(acct)
        end = datetime.now(timezone.utc)
        rows, _ = self.call("GET", f"accounts/{h}/orders", {"fromEnteredTime": (end - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
                                                           "toEnteredTime": end.strftime("%Y-%m-%dT%H:%M:%S.000Z")}, what="orders")
        return [_order_row(o, acct) for o in rows or []]

    def check(self):
        """Every read the workspace makes, one by one, with its result — to see which one Schwab refuses."""
        out = []
        if self.sch is not None:
            self.sch.reload_now()                          # always the journal's newest login, with a fresh token
            sec = self.sch.sec or {}
            out.append({"name": "journal login", "ok": bool(sec), "ms": 0,
                        "info": f"login made {str(getattr(self.sch, 'login_at', '') or '?')[:16].replace('T', ' ')} (New York), loaded now" if sec else (self.sch.err or "no login found")})

        def t(name, fn):
            t0 = time.time()
            try:
                r = fn()
                out.append({"name": name, "ok": True, "ms": int((time.time() - t0) * 1000), "info": r})
                return True
            except Exception as e:
                out.append({"name": name, "ok": False, "ms": int((time.time() - t0) * 1000), "info": str(e)[:400]})
                return False
        t("login (token)", lambda: "access token ok" if self.sch._token() else "")

        def raw(path, accept="application/json"):
            req = urllib.request.Request(TRADER + path, headers={"Authorization": f"Bearer {self.sch._token()}", **({"Accept": accept} if accept else {})})
            try:
                with urllib.request.urlopen(req, timeout=20) as r:
                    return f"HTTP {r.status}: {r.read().decode(errors='replace')[:160]}"
            except urllib.error.HTTPError as e:
                raise TradeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}")
        t("user preferences (trader API)", lambda: raw("userPreference"))
        t("account numbers (no Accept header)", lambda: raw("accounts/accountNumbers", None))
        nums = {}

        def an():
            rows, _ = self._call("GET", "accounts/accountNumbers")
            nums.update({str(r["accountNumber"]): r["hashValue"] for r in rows or []})
            return f"{len(nums)} account(s): " + ", ".join(_mask(n) for n in nums)
        t("account numbers", an)
        t("accounts with positions", lambda: f"{len(self._call('GET', 'accounts', {'fields': 'positions'})[0] or [])} account(s)")
        t("accounts (no positions)", lambda: f"{len(self._call('GET', 'accounts')[0] or [])} account(s)")
        end = datetime.now(timezone.utc)
        for num, h in list(nums.items())[:3]:
            m = _mask(num)
            t(f"{m} with positions", lambda h=h: f"{len((self._call('GET', f'accounts/{h}', {'fields': 'positions'})[0] or {}).get('securitiesAccount', {}).get('positions') or [])} position(s)")
            for d in (7, 60):
                t(f"{m} transactions {d} days", lambda h=h, d=d: f"{len(self._call('GET', f'accounts/{h}/transactions', {'startDate': (end - timedelta(days=d)).strftime('%Y-%m-%dT%H:%M:%S.000Z'), 'endDate': end.strftime('%Y-%m-%dT%H:%M:%S.000Z'), 'types': 'TRADE'})[0] or [])} trade(s)")
            t(f"{m} orders 7 days", lambda h=h: f"{len(self._call('GET', f'accounts/{h}/orders', {'fromEnteredTime': (end - timedelta(days=7)).strftime('%Y-%m-%dT%H:%M:%S.000Z'), 'toEnteredTime': end.strftime('%Y-%m-%dT%H:%M:%S.000Z')})[0] or [])} order(s)")
        return out

    def order(self, acct, oid):
        o, _ = self.call("GET", f"accounts/{self._hash(acct)}/orders/{int(oid)}", what="order status")
        row = _order_row(o or {}, acct)
        if row["status"] in ("FILLED", "CANCELED", "REJECTED", "EXPIRED"):
            self.cache.clear()                              # positions / fills changed: next reads go to Schwab
        return row

    def place(self, acct, o):
        body = order_body(o)
        _, hdr = self.call("POST", f"accounts/{self._hash(acct)}/orders", body=body, what="place order")
        loc = hdr.get("Location") or hdr.get("location") or ""
        self.cache.clear()
        return {"id": loc.rstrip("/").split("/")[-1] if loc else None, "sent": body}

    def cancel(self, acct, oid):
        self.call("DELETE", f"accounts/{self._hash(acct)}/orders/{int(oid)}", what="cancel order")
        self.cache.clear()
        return {"id": str(oid), "status": "CANCELED"}


class FakeTrade:
    """In-memory broker for the dev server and the tests: one margin account, a WDC call position whose short call was
    sold and bought back, and a few AAPL stock fills."""

    def __init__(self, last=lambda s: None):
        self.last = last
        now = datetime.now(timezone.utc)
        ago = lambda d, h=15: (now - timedelta(days=d)).replace(hour=h, minute=0, second=0, microsecond=0).isoformat()
        exp = (now + timedelta(days=40)).strftime("%y%m%d")
        c350, c380 = f"WDC   {exp}C00320000", f"WDC   {exp}C00340000"
        self.txs = [
            self._tx(1, ago(20), [("OPTION", c350, 2, 15.00, "OPENING")], 1.30),
            self._tx(2, ago(12), [("OPTION", c380, -2, 2.50, "OPENING")], 1.30),
            self._tx(3, ago(5), [("OPTION", c380, 2, 1.00, "CLOSING")], 1.30),
            self._tx(4, ago(9, 14), [("EQUITY", "AAPL", 50, 250.00, None)], 0),
            self._tx(5, ago(3, 16), [("EQUITY", "AAPL", -50, 262.00, None)], 0),
            self._tx(6, ago(2, 15), [("EQUITY", "AAPL", 30, 255.00, None)], 0),
        ]
        self.marks = {to_occ(c350): 18.40}
        self.ord, self.n = [], 100

    @staticmethod
    def _tx(i, t, legs, fee):
        items = [{"instrument": {"assetType": a, "symbol": s, **({"underlyingSymbol": s.split()[0], "putCall": "CALL"} if a == "OPTION" else {})},
                  "amount": q, "price": p, "cost": -q * p * (100 if a == "OPTION" else 1), "positionEffect": e} for a, s, q, p, e in legs]
        if fee:
            items.append({"instrument": {"assetType": "CURRENCY", "symbol": "CURRENCY_USD"}, "feeType": "COMMISSION", "cost": -fee})
        return {"activityId": i, "time": t, "type": "TRADE", "orderId": 1000 + i, "transferItems": items}

    def configured(self):
        return True

    def accounts(self, fresh=False):
        pos = {}
        for f in self.fills("123456789"):
            p = pos.setdefault(f["symbol"], {"qty": 0.0, "cost": 0.0, "f": f})
            p["qty"] += f["qty"]
            p["cost"] += -f["cash"] if f["qty"] > 0 else 0
        out = []
        for s, p in pos.items():
            if abs(p["qty"]) < 1e-9:
                continue
            f = p["f"]
            mark = self.marks.get(s) or self.last(s) or f["price"]
            buys = [x for x in self.fills("123456789") if x["symbol"] == s and x["qty"] > 0]
            avg = sum(x["price"] * x["qty"] for x in buys) / max(1, sum(x["qty"] for x in buys))
            val = p["qty"] * mark * f["mult"]
            out.append({"symbol": s, "asset": f["asset"], "underlying": f["underlying"], "qty": p["qty"], "avg": avg, "mark": mark, "value": val,
                        "mult": f["mult"], "pnl": round(val - p["qty"] * avg * f["mult"], 2), "day": 0.0, "exp": f["exp"], "cp": f["cp"], "strike": f["strike"], "desc": s})
        return [{"id": "123456789", "label": "Margin ••789", "type": "MARGIN", "equity": 52340.55, "cash": 18000.0, "buyingPower": 36000.0, "start": 51900.0,
                 "day": 440.55, "positions": out}]

    def check(self):
        return [{"name": "login (token)", "ok": True, "ms": 1, "info": "demo broker"}, {"name": "account numbers", "ok": True, "ms": 1, "info": "1 account(s): ••789"}]

    def fills(self, acct, days=120):
        out = []
        for tx in self.txs:
            out += _fill_rows(tx)
        return sorted(out, key=lambda f: f["t"])

    def orders(self, acct, days=7):
        return [{k: v for k, v in o.items() if not k.startswith("_")} for o in self.ord]

    def place(self, acct, o):
        body = order_body(o)
        self.n += 1
        leg = body["orderLegCollection"][0]
        self.ord.insert(0, {"id": str(self.n), "account": acct, "symbol": to_occ(leg["instrument"]["symbol"]), "asset": o.get("asset") or "stock",
                            "underlying": (occ_parse(leg["instrument"]["symbol"]) or [leg["instrument"]["symbol"]])[0], "instruction": leg["instruction"],
                            "qty": leg["quantity"], "filled": 0, "type": body["orderType"], "price": _num(body.get("price")) or None,
                            "stop": _num(body.get("stopPrice")) or None, "status": "WORKING", "at": datetime.now(timezone.utc).isoformat(), "cancelable": True, "_t": time.time()})
        return {"id": str(self.n), "sent": body}

    def order(self, acct, oid):
        o = next((x for x in self.ord if x["id"] == str(oid)), None)
        if not o:
            raise TradeError("order status: unknown order")
        if o["status"] == "WORKING" and time.time() - o.get("_t", 0) > 2:
            px = o["price"] or self.last(o["symbol"]) or 1.0
            o.update(status="FILLED", filled=o["qty"], fillPrice=px, cancelable=False)
            asset = "OPTION" if o["asset"] == "option" else "EQUITY"
            q = o["qty"] * (1 if o["instruction"].startswith("BUY") else -1)
            eff = "CLOSING" if "CLOSE" in o["instruction"] or o["instruction"] in ("SELL", "BUY_TO_COVER") else "OPENING"
            self.txs.append(self._tx(9000 + int(o["id"]), datetime.now(timezone.utc).isoformat(), [(asset, to_schwab(o["symbol"]) if asset == "OPTION" else o["symbol"], q, px, eff)], 0.65))
        return {k: v for k, v in o.items() if not k.startswith("_")}

    def cancel(self, acct, oid):
        for o in self.ord:
            if o["id"] == str(oid):
                o["status"], o["cancelable"] = "CANCELED", False
        return {"id": str(oid), "status": "CANCELED"}
