"""Price alerts and conditional closes, checked on the server (they work with every browser closed).

A rule watches one stock: "NVDA at or above 140" / "at or below 120". When the price gets there:
  - alert: the open Workspace pages get a notification (sound + toast + browser notification);
  - close: the option (or stock) positions listed in the rule are closed in the Schwab account, as Interactive Brokers'
    conditional orders do (thinkorswim can't condition an option order on its stock). Market orders by default, or a
    limit at the bid / ask. Closes are sent in the regular session only (09:30-16:00 New York); outside it the rule waits.
Each rule fires once. Saved in DATA_DIR/rules.json.
"""
import json
import os
import threading
import time
import uuid

import market


class Rules:
    def __init__(self, path, live, notify, quotes=None):
        self.path, self.live, self.notify, self.quotes = path, live, notify, quotes   # live: SchwabTrade (or None)
        self.lock = threading.Lock()
        self.s = {"items": {}}
        try:
            with open(path) as f:
                self.s = json.load(f)
        except (OSError, ValueError):
            pass

    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.s, f)
        os.replace(tmp, self.path)

    def list(self):
        return sorted(self.s["items"].values(), key=lambda r: r["created"], reverse=True)

    def symbols(self):
        return {r["sym"] for r in self.s["items"].values() if r["status"] == "on"}

    def add(self, r):
        sym = str(r.get("sym") or "").upper().strip()
        price = float(r.get("price") or 0)
        op = r.get("op") if r.get("op") in (">=", "<=") else None
        kind = "close" if r.get("kind") == "close" else "alert"
        if not sym or price <= 0 or not op:
            raise ValueError("sym, price and op (>= or <=) are required")
        legs = []
        if kind == "close":
            if self.live is None:
                raise ValueError("No Schwab login on the server: a close needs your live account.")
            if r.get("confirm") != "LIVE":
                raise ValueError("A conditional close sends a real order: confirm = LIVE is required.")
            for leg in r.get("legs") or []:
                q = float(leg.get("qty") or 0)
                if q and leg.get("symbol"):
                    legs.append({"symbol": str(leg["symbol"]).replace(" ", "").upper(), "qty": q, "asset": "option" if leg.get("asset") == "option" else "stock"})
            if not legs or not r.get("account"):
                raise ValueError("Pick the position(s) to close and the account.")
        rid = uuid.uuid4().hex[:10]
        item = {"id": rid, "sym": sym, "op": op, "price": round(price, 4), "kind": kind, "legs": legs, "account": str(r.get("account") or ""),
                "otype": "LIMIT" if r.get("otype") == "LIMIT" else "MARKET", "note": str(r.get("note") or "")[:200],
                "status": "on", "created": time.time(), "fired": None, "result": None}
        with self.lock:
            self.s["items"][rid] = item
            self._save()
        return item

    def update(self, rid, price=None, status=None):
        with self.lock:
            r = self.s["items"].get(rid)
            if not r:
                raise KeyError(rid)
            if price is not None and r["status"] == "on":
                r["price"] = round(float(price), 4)
            if status in ("on", "off") and r["status"] in ("on", "off"):
                r["status"] = status
            self._save()
            return r

    def delete(self, rid):
        with self.lock:
            self.s["items"].pop(rid, None)
            self._save()

    def on_price(self, sym, px, t=None):
        """Every live price of a watched stock (the Workspace's stream, every ~2 s)."""
        due = []
        with self.lock:
            for r in self.s["items"].values():
                if r["status"] != "on" or r["sym"] != sym:
                    continue
                if not ((r["op"] == ">=" and px >= r["price"]) or (r["op"] == "<=" and px <= r["price"])):
                    continue
                if r["kind"] == "close" and not market.rth_bar(int(t or time.time()) // 60 * 60, 60):
                    continue                                 # orders: the regular session only
                r["status"], r["fired"], r["firedPx"] = "firing", time.time(), px
                due.append(dict(r))
            if due:
                self._save()
        for r in due:
            threading.Thread(target=self._fire, args=(r,), daemon=True).start()

    def _fire(self, r):
        out = []
        if r["kind"] == "close":
            for leg in r["legs"]:
                try:
                    held = self._held(r["account"], leg["symbol"])
                    qty = min(abs(leg["qty"]), abs(held)) if held else 0
                    if not qty:
                        out.append(f"{leg['symbol']}: no position left")
                        continue
                    opt = leg["asset"] == "option"
                    ins = ("SELL_TO_CLOSE" if held > 0 else "BUY_TO_CLOSE") if opt else ("SELL" if held > 0 else "BUY_TO_COVER")
                    o = {"symbol": leg["symbol"], "asset": leg["asset"], "instruction": ins, "qty": qty, "type": "MARKET", "duration": "DAY"}
                    if r["otype"] == "LIMIT":
                        px = self._limit(leg["symbol"], held > 0)
                        if px:
                            o.update(type="LIMIT", price=px)
                    res = self.live.place(r["account"], o)
                    out.append(f"{ins.replace('_', ' ').lower()} {qty:g} {leg['symbol']} {o['type'].lower()}{' ' + str(o.get('price')) if o.get('price') else ''}: sent #{res.get('id') or '?'}")
                except Exception as e:
                    out.append(f"{leg['symbol']}: {e}")
        with self.lock:
            x = self.s["items"].get(r["id"])
            if x:
                x["status"], x["result"] = "fired", "; ".join(out) or "alert"
                self._save()
                r = dict(x)
        self.notify(r)

    def _held(self, acct, sym):
        for a in self.live.accounts(fresh=True):
            if a["id"] == acct:
                return sum(p["qty"] for p in a["positions"] if str(p["symbol"]).replace(" ", "") == sym)
        return 0

    def _limit(self, occ, selling):
        """A limit at the bid (selling) / ask (buying back), from the Schwab quote; None = market."""
        try:
            q = (self.quotes([occ]) or {}).get(occ) if self.quotes else None
            v = q and (q.get("bid") if selling else q.get("ask"))
            return round(float(v), 2) if v else None
        except Exception:
            return None
