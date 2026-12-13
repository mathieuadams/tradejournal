"""python -I workspace/tests/test_live.py — Schwab live trading: symbols, order bodies, transactions -> fills, the trade
campaign math (money in / out, at risk, risk-free, realized, break-even), the fake broker and the /api/live routes."""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "server"))
os.environ.update(DATA="fake", DATA_DIR=tempfile.mkdtemp(), LIVE_FAKE="1")
os.environ.pop("ANTHROPIC_API_KEY", None)

import schwab_trade as T  # noqa: E402
import campaign as C  # noqa: E402

# symbols
assert T.to_schwab("WDC260116C00350000") == "WDC   260116C00350000"
assert T.to_occ("WDC   260116C00350000") == "WDC260116C00350000"
assert T.occ_parse("SPY   261218P00600500") == ("SPY", "2026-12-18", "P", 600.5)

# order bodies
b = T.order_body({"symbol": "aapl", "asset": "stock", "instruction": "BUY", "qty": 10, "type": "LIMIT", "price": 250.123})
assert b["price"] == "250.12" and b["orderLegCollection"][0] == {"instruction": "BUY", "quantity": 10, "instrument": {"symbol": "AAPL", "assetType": "EQUITY"}}, b
b = T.order_body({"symbol": "WDC260116C00350000", "asset": "option", "instruction": "SELL_TO_CLOSE", "qty": 2, "type": "STOP", "stop": 9})
assert b["stopPrice"] == "9.00" and b["orderLegCollection"][0]["instrument"]["symbol"] == "WDC   260116C00350000"
for bad in ({"symbol": "AAPL", "asset": "stock", "instruction": "BUY_TO_OPEN", "qty": 1}, {"symbol": "AAPL", "asset": "stock", "instruction": "BUY", "qty": 0},
            {"symbol": "AAPL", "asset": "stock", "instruction": "BUY", "qty": 1, "type": "LIMIT"}):
    try:
        T.order_body(bad)
        raise AssertionError(bad)
    except T.TradeError:
        pass

# a Schwab TRADE transaction -> one row per leg, fees spread by cost
tx = {"activityId": 9, "time": "2026-11-02T15:00:00+0000", "orderId": 77, "transferItems": [
    {"instrument": {"assetType": "OPTION", "symbol": "WDC   261218C00350000", "underlyingSymbol": "WDC"}, "amount": 2, "price": 15.0, "cost": -3000.0, "positionEffect": "OPENING"},
    {"instrument": {"assetType": "OPTION", "symbol": "WDC   261218C00380000", "underlyingSymbol": "WDC"}, "amount": -2, "price": 5.0, "cost": 1000.0, "positionEffect": "OPENING"},
    {"instrument": {"assetType": "CURRENCY", "symbol": "CURRENCY_USD"}, "feeType": "COMMISSION", "cost": -2.6}]}
rows = T._fill_rows(tx)
assert [r["qty"] for r in rows] == [2, -2] and rows[0]["cash"] == round(-3000 - 2.6 * 0.75, 2) and rows[1]["cash"] == round(1000 - 2.6 * 0.25, 2), rows
assert rows[0]["strike"] == 350 and rows[0]["cp"] == "C" and rows[0]["underlying"] == "WDC" and rows[0]["effect"] == "opening"

# the campaign: long the 350 call for $3,000, sold the 380 for $500, bought it back for $200 (no fees here)
def F(i, sym, q, px, eff, t):
    p = T.occ_parse(sym)
    return {"id": str(i), "t": t, "symbol": sym, "asset": "option", "underlying": "WDC", "qty": q, "price": px, "cash": -q * px * 100, "fees": 0.0,
            "effect": eff, "mult": 100, "exp": p[1], "cp": p[2], "strike": p[3]}
fills = [F(1, "WDC261218C00350000", 2, 15.0, "opening", "2026-11-01"), F(2, "WDC261218C00380000", -2, 2.5, "opening", "2026-11-05"),
         F(3, "WDC261218C00380000", 2, 1.0, "closing", "2026-11-10")]
pos = [{"symbol": "WDC261218C00350000", "underlying": "WDC", "mark": 18.0, "qty": 2}]
r = C.campaign(fills, pos, 362.0)
assert r["paid"] == 3200 and r["received"] == 500 and r["net"] == -2700 and r["atRisk"] == 2700 and not r["riskFree"], r
assert r["realized"] == 300 and r["openValue"] == 3600 and r["pnl"] == 900, r
assert r["breakevens"] == [363.5], r["breakevens"]                      # 350 + 2,700 / 200
assert r["maxLoss"] == -2700 and r["unboundedUp"]
closed = next(l for l in r["legs"] if l["strike"] == 380)
assert closed["status"] == "closed" and closed["realized"] == 300 and closed["cash"] == 300
# untick the 380 legs: just the long call
r2 = C.campaign(fills, pos, 362.0, {"1"})
assert r2["net"] == -3000 and r2["realized"] == 0
# sell 1 of the 2 calls at 30: $3,000 back in -> risk-free, $300 locked in, realized FIFO on the sold one
fills.append(F(4, "WDC261218C00350000", -1, 30.0, "closing", "2026-11-20"))
r3 = C.campaign(fills, [{**pos[0], "qty": 1}], 380.0)
assert r3["net"] == 300 and r3["riskFree"] and r3["lockedIn"] == 300 and r3["atRisk"] == 0, r3
assert r3["realized"] == 300 + 1500, r3["realized"]                       # 380 legs +300, one 350 call bought 1,500 sold 3,000
assert next(l for l in r3["legs"] if l["strike"] == 350)["qty"] == 1
# a short lot bought back for less: realized = credit - debit
r4 = C.campaign([F(1, "WDC261218P00300000", -1, 4.0, "opening", "1"), F(2, "WDC261218P00300000", 1, 1.5, "closing", "2")], [], 350.0)
assert r4["realized"] == 250 and r4["net"] == 250 and r4["riskFree"]
# default fills: since the first open leg was bought
fs = [F(0, "WDC261120C00300000", 1, 5.0, "opening", "2026-10-01"), F(5, "WDC261120C00300000", -1, 6.0, "closing", "2026-10-15")] + fills
assert C.default_include(fs, [{**pos[0], "underlying": "WDC"}], "WDC") == ["1", "2", "3", "4"]
g = C.groups(fs, [{**pos[0], "underlying": "WDC"}])
assert g[0]["underlying"] == "WDC" and g[0]["open"] == 1

# Schwab failing some calls (as seen live: 400 wrapping a 500): accounts fall back to one at a time, fills to the orders
class Flaky(T.SchwabTrade):
    def __init__(self):
        super().__init__(None)
        self.seen = []

    def _call(self, method, path, params=None, body=None):
        self.seen.append((path, tuple(sorted((params or {}).keys()))))
        if path == "accounts" or "transactions" in path:
            raise T.TradeError('Schwab error 400: {"errors":[{"status":500,"title":"Internal Server Error"}]}')
        if path == "accounts/accountNumbers":
            return [{"accountNumber": "11112222", "hashValue": "H1"}], {}
        if path == "accounts/H1":
            return {"securitiesAccount": {"accountNumber": "11112222", "type": "MARGIN", "currentBalances": {"liquidationValue": 1000.0},
                                          "positions": [{"longQuantity": 2, "averagePrice": 15, "marketValue": 3600,
                                                         "instrument": {"assetType": "OPTION", "symbol": "WDC   261218C00350000", "underlyingSymbol": "WDC"}}]}}, {}
        if path == "accounts/H1/orders":
            return [{"orderId": 5, "orderLegCollection": [{"legId": 1, "instruction": "BUY_TO_OPEN", "instrument": {"assetType": "OPTION", "symbol": "WDC   261218C00350000", "underlyingSymbol": "WDC"}}],
                     "orderActivityCollection": [{"activityId": 9, "executionLegs": [{"legId": 1, "quantity": 2, "price": 15.0, "time": "2026-12-01T15:00:00+0000"}]}]}], {}
        raise T.TradeError("unexpected " + path)


fl_ = Flaky()
acs = fl_.accounts()
assert acs[0]["equity"] == 1000 and acs[0]["positions"][0]["symbol"] == "WDC261218C00350000" and "accounts with positions" in acs[0]["warn"], acs
fx_ = fl_.fills("11112222", 120)
assert len(fx_) == 1 and fx_[0]["qty"] == 2 and fx_[0]["cash"] == -3000 and fx_[0]["fromOrders"], fx_
assert any("transactions" in e for e in fl_.fill_errs) and "filled orders" in fl_.fill_errs[-1]
assert sum(1 for p_, _ in fl_.seen if "transactions" in p_) == 2       # 120 days = two 60-day pieces, both tried

# the fake broker + the routes
import server  # noqa: E402
srv = server.ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) if hasattr(server, "ThreadingHTTPServer") else None
if srv is None:
    from http.server import ThreadingHTTPServer
    srv = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{srv.server_address[1]}/api/"


def get(p):
    with urllib.request.urlopen(base + p, timeout=20) as r:
        return json.loads(r.read())


def post(p, body):
    req = urllib.request.Request(base + p, data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


j = get("live")
assert j["configured"] and j["fake"] and j["accounts"][0]["equity"] > 0, j
acc = j["accounts"][0]["id"]
wdc = [p for p in j["accounts"][0]["positions"] if p["underlying"] == "WDC"]
assert len(wdc) == 1 and wdc[0]["qty"] == 2, wdc
fl = get(f"live/fills?account={acc}")["fills"]
assert len(fl) == 6 and {f["underlying"] for f in fl} == {"WDC", "AAPL"}
st, c = post("live/campaign", {"account": acc, "underlying": "WDC"})
assert st == 200 and len(c["include"]) == 3 and c["result"]["realized"] > 290 and c["result"]["atRisk"] > 2690, c["result"]
st, c = post("live/campaign", {"account": acc})
assert st == 200 and {g["underlying"] for g in c["groups"] if g["open"]} == {"WDC", "AAPL"}, c
st, e = post("live/order", {"account": acc, "symbol": "AAPL", "asset": "stock", "instruction": "BUY", "qty": 1, "type": "MARKET"})
assert st == 400 and "confirmation" in e["error"], e                    # no confirm -> refused
st, o = post("live/order", {"account": acc, "symbol": "AAPL", "asset": "stock", "instruction": "BUY", "qty": 1, "type": "LIMIT", "price": 200, "confirm": "LIVE"})
assert st == 200 and o["order"]["sent"]["price"] == "200.00", o
oid = o["order"]["id"]
assert get(f"live/order?account={acc}&id={oid}")["order"]["status"] == "WORKING"
time.sleep(2.2)
od = get(f"live/order?account={acc}&id={oid}")["order"]
assert od["status"] == "FILLED" and od["fillPrice"] == 200 and od["filled"] == 1, od      # the watcher sees the fill
assert len(get(f"live/fills?account={acc}")["fills"]) == 7                                # and the new fill is there
st, o = post("live/order", {"account": acc, "symbol": "AAPL", "asset": "stock", "instruction": "BUY", "qty": 1, "type": "LIMIT", "price": 200, "confirm": "LIVE"})
ords = get(f"live/orders?account={acc}")["orders"]
assert ords[0]["status"] == "WORKING" and ords[0]["cancelable"]
st, x = post("live/cancel", {"account": acc, "id": ords[0]["id"]})
assert st == 200 and get(f"live/orders?account={acc}")["orders"][0]["status"] == "CANCELED"
srv.shutdown()
print("live ok")
