"""One trade "campaign" on an underlying: every fill you count as part of it (the long call, the calls sold against it and
bought back, the stock…), added up as money in and out.

  money in / out   the cash each fill moved, fees included (buy = paid out, sell = received)
  net cash         the sum: negative = money still in the trade (what you'd lose if the open legs went to zero)
  open value       the open legs at their mark now (shorts count negative)
  P&L now          net cash + open value
  at risk          max(0, -net cash): what the open legs must still bring back for you to get your money out
  risk-free        net cash >= 0: you've taken out at least what you put in, whatever happens to the open legs
  realized         per contract, FIFO: what the closed lots made
  at expiry        P&L against the underlying's price at the first open expiry (every open leg at its intrinsic value
                   then; a later-expiring leg is worth at least that) and the break-even prices"""
from collections import defaultdict


def _intrinsic(leg, s):
    if leg["asset"] == "stock":
        return s
    return max(0.0, s - leg["strike"]) if leg["cp"] == "C" else max(0.0, leg["strike"] - s)


def campaign(fills, positions, spot, include=None):
    fs = [f for f in fills if include is None or f["id"] in include]
    fs.sort(key=lambda f: f["t"] or "")
    marks = {p["symbol"]: p for p in positions or []}
    legs = {}
    for f in fs:
        L = legs.setdefault(f["symbol"], {"symbol": f["symbol"], "asset": f["asset"], "cp": f.get("cp"), "strike": f.get("strike"), "exp": f.get("exp"),
                                          "mult": f["mult"], "qty": 0.0, "cash": 0.0, "fees": 0.0, "realized": 0.0, "lots": [], "fills": []})
        L["cash"] += f["cash"]
        L["fees"] += f.get("fees", 0.0)
        L["fills"].append(f["id"])
        q, unit = f["qty"], (-f["cash"] / f["qty"]) if f["qty"] else 0.0      # dollars per unit, fees in: paid (buy) or received (sell)
        lots = L["lots"]
        while q and lots and (lots[0][0] > 0) != (q > 0):                   # closes the oldest opposite lots first (FIFO)
            lq, lu = lots[0]
            k = min(abs(q), abs(lq))
            L["realized"] += k * ((unit - lu) if lq > 0 else (lu - unit))      # long lot sold / short lot bought back
            lq += k if lq < 0 else -k
            q += -k if q > 0 else k
            if abs(lq) < 1e-9:
                lots.pop(0)
            else:
                lots[0] = (lq, lu)
        if q:
            lots.append((q, unit))
        L["qty"] = sum(x[0] for x in lots)
    out_legs, open_value, open_legs = [], 0.0, []
    for L in legs.values():
        p = marks.get(L["symbol"])
        mark = p["mark"] if p else (spot if L["asset"] == "stock" else None)
        val = L["qty"] * mark * L["mult"] if mark is not None and L["qty"] else 0.0
        if L["qty"]:
            open_value += val
            open_legs.append(L)
        basis = sum(-x[0] * x[1] for x in L["lots"])                       # cash still in the open lots (negative = paid)
        out_legs.append({"symbol": L["symbol"], "asset": L["asset"], "cp": L["cp"], "strike": L["strike"], "exp": L["exp"], "qty": L["qty"],
                         "cash": round(L["cash"], 2), "fees": round(L["fees"], 2), "realized": round(L["realized"], 2), "mark": mark,
                         "value": round(val, 2), "openBasis": round(basis, 2), "unrealized": round(val + basis, 2) if L["qty"] and mark is not None else 0.0,
                         "status": "open" if L["qty"] else "closed", "fills": L["fills"]})
    net = sum(f["cash"] for f in fs)
    paid = -sum(f["cash"] for f in fs if f["cash"] < 0)
    got = sum(f["cash"] for f in fs if f["cash"] > 0)
    res = {"fills": len(fs), "paid": round(paid, 2), "received": round(got, 2), "net": round(net, 2), "openValue": round(open_value, 2),
           "pnl": round(net + open_value, 2), "atRisk": round(max(0.0, -net), 2), "riskFree": net >= 0, "lockedIn": round(max(0.0, net), 2),
           "realized": round(sum(x["realized"] for x in out_legs), 2), "fees": round(sum(x["fees"] for x in out_legs), 2),
           "legs": sorted(out_legs, key=lambda x: (x["status"] != "open", x["exp"] or "", x["strike"] or 0)), "spot": spot}
    # at the first open expiry
    if open_legs and spot:
        exps = sorted({L["exp"] for L in open_legs if L["exp"]})
        res["expiry"] = exps[0] if exps else None
        lo, hi = spot * 0.5, spot * 1.5
        ks = [L["strike"] for L in open_legs if L["strike"]]
        if ks:
            lo, hi = min(lo, min(ks) * 0.8), max(hi, max(ks) * 1.2)
        pts = []
        for i in range(121):
            s = lo + (hi - lo) * i / 120
            pts.append([round(s, 2), round(net + sum(L["qty"] * L["mult"] * _intrinsic(L, s) for L in open_legs), 2)])
        res["payoff"] = pts
        be = []
        for (s0, v0), (s1, v1) in zip(pts, pts[1:]):
            if (v0 < 0 <= v1) or (v0 >= 0 > v1):
                be.append(round(s0 + (s1 - s0) * (0 - v0) / ((v1 - v0) or 1), 2))
        res["breakevens"] = be
        res["maxLoss"] = min(v for _, v in pts)
        res["maxGain"] = max(v for _, v in pts)
        res["unboundedUp"] = sum(L["qty"] * L["mult"] for L in open_legs if L["asset"] == "stock" or L["cp"] == "C") > 0
    return res


def groups(fills, positions):
    """The underlyings you traded, with their open legs (to pick a campaign)."""
    g = defaultdict(lambda: {"fills": 0, "open": 0, "last": None, "first": None})
    for f in fills:
        x = g[f["underlying"]]
        x["fills"] += 1
        x["last"] = max(x["last"] or "", f["t"] or "")
        x["first"] = min(x["first"] or "9", f["t"] or "9")
    for p in positions or []:
        g[p["underlying"]]["open"] += 1
    return sorted(({"underlying": k, **v} for k, v in g.items()), key=lambda x: (x["open"] > 0, x["last"] or ""), reverse=True)


def default_include(fills, positions, underlying):
    """The fills of this underlying since the first opening fill of a contract still open (or all of them if none is)."""
    mine = [f for f in fills if f["underlying"] == underlying]
    open_syms = {p["symbol"] for p in positions or [] if p["underlying"] == underlying}
    starts = [f["t"] for f in mine if f["symbol"] in open_syms]
    t0 = min(starts) if starts else None
    return [f["id"] for f in mine if t0 is None or (f["t"] or "") >= t0]
