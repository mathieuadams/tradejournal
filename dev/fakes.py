"""In-memory stand-ins for DynamoDB and KMS (saved to dev/.localdb.json), a local folder for S3, and an optional
fake Databento (synthetic NQ / ES candles and trades) for the dev server and the tests."""
import io
import json
import math
import os
import random
import threading
import urllib.parse
from datetime import datetime, timedelta

import db

PATH = os.path.join(os.path.dirname(__file__), ".localdb.json")
STORE = {}
LOCK = threading.RLock()
PERSIST = True


def _load():
    if PERSIST and os.path.exists(PATH):
        with open(PATH) as f:
            for item in json.load(f):
                STORE[(item["PK"], item["SK"])] = item


def _save():
    if PERSIST:
        with open(PATH, "w") as f:
            json.dump(list(STORE.values()), f)


def _norm(i):
    return db.from_ddb(db.to_ddb(dict(i)))


def q_prefix(pk, prefix, desc=False, limit=None):
    with LOCK:
        items = sorted((v for (p, s), v in STORE.items() if p == pk and s.startswith(prefix)), key=lambda i: i["SK"], reverse=desc)
        items = [_norm(i) for i in items]
    return items[:limit] if limit else items


def get(pk, sk):
    with LOCK:
        i = STORE.get((pk, sk))
        return _norm(i) if i else None


def put(item):
    with LOCK:
        STORE[(item["PK"], item["SK"])] = _norm(item)
        _save()


def delete(pk, sk):
    with LOCK:
        STORE.pop((pk, sk), None)
        _save()


def owners():
    with LOCK:
        return sorted({p[5:] for (p, s) in STORE if p.startswith("USER#") and s == "PROFILE"})


def note_owner(sub):
    pass


class FakeKMS:
    def encrypt(self, KeyId, Plaintext):
        return {"CiphertextBlob": b"local:" + Plaintext}

    def decrypt(self, CiphertextBlob):
        return {"Plaintext": CiphertextBlob[len(b"local:"):]}


# ---------------------------------------------------------------- fake Databento

BASE_PX = {"NQ": 24800.0, "ES": 6740.0}
LAG_MIN = 15                                           # the fake's data ends this many minutes before now


def _ny_off(dt):
    import util
    return util.ny_offset(dt)


def _price(sym, dt):
    """A smooth random-walk-ish price for a UTC minute (the same for the same minute every time)."""
    k = int(dt.timestamp() // 60)
    b = BASE_PX[sym]
    return round((b * (1 + 0.06 * math.sin(k / 9000) + 0.015 * math.sin(k / 700) + 0.004 * math.sin(k / 37) + 0.0015 * math.sin(k * 1.7))) * 4) / 4


def _open_minute(dt):
    et = dt + timedelta(hours=_ny_off(dt))
    wd, hm = et.weekday(), et.strftime("%H:%M")
    if wd == 5 or (wd == 6 and hm < "18:00") or (wd == 4 and hm >= "17:00"):
        return False
    return not ("17:00" <= hm < "18:00")


def _end_avail():
    return datetime.utcnow().replace(second=0, microsecond=0) - timedelta(minutes=LAG_MIN)


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def fake_open(key, method, path, params, timeout=60):
    import databento
    from util import BadRequest
    if not key.startswith("db-"):
        raise BadRequest("Databento refused the API key (401).")
    p = dict(params or {})
    if path == "metadata.list_datasets":
        return _Resp(json.dumps(["GLBX.MDP3", "XNAS.ITCH"]).encode())
    if path == "metadata.get_dataset_range":
        return _Resp(json.dumps({"start": "2017-05-21T00:00:00.000000000Z", "end": _end_avail().strftime("%Y-%m-%dT%H:%M:%S.000000000Z")}).encode())
    if path in ("metadata.get_cost", "timeseries.get_range") and p.get("end", "")[:19] > _end_avail().strftime("%Y-%m-%dT%H:%M:%S"):
        raise BadRequest("Databento: The end time must be before the available end of the dataset (422).")
    if path == "metadata.get_cost":
        s, e = datetime.fromisoformat(p["start"][:19]), datetime.fromisoformat(p["end"][:19])
        days = max(0.0, (e - s).total_seconds() / 86400)
        per = 0.00002 if p["schema"] == "ohlcv-1d" else 0.002 if p["schema"].startswith("ohlcv") else 0.6
        return _Resp(json.dumps(round(days * per * len(p["symbols"].split(",")), 4)).encode())
    if path == "timeseries.get_range" and p["schema"] == "ohlcv-1d" and p.get("stype_in") == "parent":
        root = p["symbols"].split(".FUT")[0]
        s_, e = datetime.fromisoformat(p["start"][:19]), min(datetime.fromisoformat(p["end"][:19]), _end_avail())
        rnd = random.Random(sum(map(ord, root)))
        out = io.StringIO()
        out.write("ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol\n")
        t, px, k = s_, 100.0, 0
        while t < e:
            if t.weekday() < 5:
                k += 1
                px *= 1 + rnd.gauss(0.0004 if (k // 250) % 2 == 0 else -0.0004, 0.012)
                q = k // 63                                # the front: a new quarter every 63 sessions; volume moves 50 sessions in
                for j, rank in ((q, 0), (q + 1, 1), (q + 2, 2)):
                    yy, mm = 2010 + (j * 3 + 5) // 12, (j * 3 + 5) % 12 + 1
                    sym = f"{root}{'FGHJKMNQUVXZ'[mm - 1]}{yy % 10}"
                    c = px + 1.5 * j
                    o = c * (1 + rnd.gauss(0, 0.004))
                    h, l = max(o, c) * 1.004, min(o, c) * 0.996
                    vol = (90000 if k % 63 < 50 else 20000) if rank == 0 else (30000 if k % 63 < 50 else 95000) if rank == 1 else 500
                    out.write(f"{t.strftime('%Y-%m-%dT00:00:00')}.000000000Z,35,1,{5000 + j},{o:.4f},{h:.4f},{l:.4f},{c:.4f},{vol},{sym}\n")
                out.write(f"{t.strftime('%Y-%m-%dT00:00:00')}.000000000Z,35,1,9999,0.5,0.6,0.4,0.5,99999,{root}Z6-{root}H7\n")    # a spread
            t += timedelta(days=1)
        return _Resp(out.getvalue().encode())
    if path == "timeseries.get_range" and p["schema"] == "ohlcv-1d":
        root, rank = p["symbols"].split(".v.")
        rank = int(rank)
        s, e = datetime.fromisoformat(p["start"][:19]), min(datetime.fromisoformat(p["end"][:19]), _end_avail())
        rnd = random.Random(sum(map(ord, root)))
        out = io.StringIO()
        out.write("ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume\n")
        t, px, k = datetime(2010, 6, 7), 100.0, 0           # the same series whatever window is asked
        while t < e:
            if t.weekday() < 5:
                k += 1
                px *= 1 + rnd.gauss(0.0004 if (k // 250) % 2 == 0 else -0.0004, 0.012)
                q = k // 63 + rank                         # the contract: rolls every quarter; v.1 is the next one
                carry = 1.5 * q                            # each later contract 1.5 points higher (contango)
                c = px + carry
                o = c * (1 + rnd.gauss(0, 0.004))
                h, l = max(o, c) * (1 + abs(rnd.gauss(0, 0.005))), min(o, c) * (1 - abs(rnd.gauss(0, 0.005)))
                vol = rnd.randint(1000, 90000)
                if t >= s:
                    out.write(f"{t.strftime('%Y-%m-%dT00:00:00')}.000000000Z,35,1,{1000 + q},{o:.4f},{h:.4f},{l:.4f},{c:.4f},{vol}\n")
            t += timedelta(days=1)
        return _Resp(out.getvalue().encode())
    if path == "timeseries.get_range":
        sym = next(k for k, v in databento.CONT.items() if v == p["symbols"])
        s, e = datetime.fromisoformat(p["start"][:19]), min(datetime.fromisoformat(p["end"][:19]), _end_avail())
        out = io.StringIO()
        if p["schema"] == "ohlcv-1m":
            out.write("ts_event,rtype,publisher_id,instrument_id,open,high,low,close,volume,symbol\n")
            t = s
            while t < e:
                if _open_minute(t):
                    o, c = _price(sym, t), _price(sym, t + timedelta(minutes=1))
                    rnd = random.Random(int(t.timestamp()))
                    h, l = max(o, c) + 0.25 * rnd.randint(0, 8), min(o, c) - 0.25 * rnd.randint(0, 8)
                    out.write(f"{t.strftime('%Y-%m-%dT%H:%M:%S')}.000000000Z,33,1,42,{o:.2f},{h:.2f},{l:.2f},{c:.2f},{rnd.randint(200, 4000)},{p['symbols']}\n")
                t += timedelta(minutes=1)
        elif p["schema"] == "trades":
            out.write("ts_recv,ts_event,rtype,publisher_id,instrument_id,action,side,depth,price,size,flags,ts_in_delta,sequence,symbol\n")
            t = s
            while t < e:
                if _open_minute(t):
                    rnd = random.Random(int(t.timestamp()) + 7)
                    o, c = _price(sym, t), _price(sym, t + timedelta(minutes=1))
                    for j in range(12):
                        px = round((o + (c - o) * j / 11 + 0.25 * rnd.randint(-3, 3)) * 4) / 4
                        ts = (t + timedelta(seconds=j * 5)).strftime("%Y-%m-%dT%H:%M:%S") + ".000000000Z"
                        side = "B" if rnd.random() < (0.6 if c >= o else 0.4) else "A"
                        sz = rnd.choice([1, 1, 2, 3, 5, 8, 25, 60])
                        out.write(f"{ts},{ts},0,1,42,T,{side},0,{px:.2f},{sz},0,0,0,{p['symbols']}\n")
                t += timedelta(minutes=1)
        elif p["schema"] == "mbp-10" and p.get("encoding") == "dbn":
            import dbn
            buf = io.BytesIO()
            buf.write(dbn.header())
            t = s
            while t < e:
                if _open_minute(t):
                    rnd = random.Random(int(t.timestamp()) + 11)
                    o, c = _price(sym, t), _price(sym, t + timedelta(minutes=1))
                    for j in range(40):
                        mid = round((o + (c - o) * j / 39) * 4) / 4
                        ts = int((t - datetime(1970, 1, 1)).total_seconds() * 1e9) + j * 1_500_000_000
                        bids = [(mid - 0.25 * (k + 1), rnd.randint(2, 60) + (120 if k == 6 else 0)) for k in range(10)]
                        asks = [(mid + 0.25 * k, rnd.randint(2, 60) + (150 if k == 4 else 0)) for k in range(10)]
                        if j % 3 == 0:
                            side = "B" if rnd.random() < (0.6 if c >= o else 0.4) else "A"
                            buf.write(dbn.pack_mbp10(ts, asks[0][0] if side == "B" else bids[0][0], rnd.choice([1, 2, 3, 5, 25, 60]), "T", side, bids, asks))
                        else:
                            buf.write(dbn.pack_mbp10(ts, mid, 1, "A", "B", bids, asks))
                t += timedelta(minutes=1)
            return _Resp(buf.getvalue())
        else:
            raise BadRequest(f"Databento: schema {p['schema']} not in the fake (422).")
        return _Resp(out.getvalue().encode())
    raise BadRequest(f"unknown path {path}")


# ---------------------------------------------------------------- fake Alpaca

ALP_PX = {"QQQ": 660.0, "SPY": 680.0}


UW_BS = False                                          # True: option history priced with Black-Scholes on _ivc_series (IV crush test)


def _ivc_series(sym):
    """{date: (close, IV)} since 2021: a random walk and an IV swinging between 15% and 55% (period ~ 8 months)."""
    rnd = random.Random("ivc" + sym)
    out, d, px, k = {}, datetime(2021, 1, 4).date(), 100.0, 0
    end = datetime.utcnow().date()
    while d < end:
        if d.weekday() < 5:
            k += 1
            px *= 1 + rnd.gauss(0.0003, 0.012)
            out[d.isoformat()] = (round(px, 2), round(0.35 + 0.20 * math.sin(k / 40 + len(sym)), 4))
        d += timedelta(days=1)
    return out


def _fake_rev_chain(sym, params):
    """A dated chain of one type with volumes, out to max_dte days, priced off the fake FMP closes. The day before a
    close-to-close jump of >= 3% (the fake FMP series), far out-of-the-money cheap calls trade in size at the ask —
    the pattern the study must find; other days, a little of it at random."""
    day = params["date"]
    typ = "C" if str(params.get("option_type", "call")).lower() == "call" else "P"
    bars = sorted(fake_fmp_get("k", "historical-price-eod/full", {"symbol": sym, "from": "2022-01-01"}), key=lambda r: r["date"])
    cl = {r["date"]: r["close"] for r in bars}
    ds = [r["date"] for r in bars]
    if day not in cl:
        return []
    i = ds.index(day)
    S = cl[day]
    nxt = cl[ds[i + 1]] / S - 1 if i + 1 < len(ds) else 0
    tip = typ == "C" and nxt >= 0.03
    rnd = random.Random(f"rev{sym}{day}{typ}")
    d0 = datetime.strptime(day, "%Y-%m-%d").date()
    out = []
    for n in range(1, int(params.get("max_dte") or 10) + 1):
        ex = d0 + timedelta(days=n)
        if ex.weekday() != 4:
            continue
        for m in (0.9, 0.95, 0.98, 1.0, 1.02, 1.05, 1.08, 1.12, 1.16, 1.2):
            K = round(S * m, 0)
            otm = (K / S - 1) if typ == "C" else (1 - K / S)
            px = max(0.02, round(S * 0.012 * math.sqrt(n) * math.exp(-max(0.0, otm) * 40) + max(0.0, -otm) * S, 2))
            vol = rnd.randint(50, 800)
            oi = rnd.randint(200, 3000)
            ask = vol * rnd.uniform(0.3, 0.6)
            if otm >= 0.08 and px <= 0.5 and (tip or rnd.random() < 0.03):
                vol = rnd.randint(8000, 30000)
                ask = vol * 0.8
            out.append({"option_symbol": f"{sym}{ex.strftime('%y%m%d')}{typ}{int(K * 1000):08d}", "volume": vol, "open_interest": oi,
                        "ask_volume": int(ask), "avg_price": str(px), "sweep_volume": int(vol * 0.1)})
    lim, page = int(params.get("limit") or 500), int(params.get("page") or 0)
    return out[page * lim:(page + 1) * lim]


def fake_alpaca_get(creds, path, params, timeout=60):
    """Synthetic stock bars (UTC, every minute of the day at the asked timeframe); any key ID starting with PK works."""
    from util import BadRequest
    if not str(creds[0]).startswith("PK"):
        raise BadRequest("Alpaca refused the request (401): forbidden.")
    if path == "stocks/bars":                           # several symbols: {"bars": {sym: [...]}}, paged over all of them
        allb = []
        for s in params["symbols"].split(","):
            if s.startswith("QQ"):
                raise BadRequest(f"Alpaca: invalid symbol: {s} (400).")
            if s.startswith("ZZ"):
                continue                                # unknown to Alpaca
            for b in fake_alpaca_get(creds, f"stocks/{s}/bars", {**params, "limit": 10 ** 9, "page_token": None})["bars"]:
                allb.append((s, b))
        lim, at = int(params.get("limit") or 10000), int(params.get("page_token") or 0)
        out = {}
        for s, b in allb[at:at + lim]:
            out.setdefault(s, []).append(b)
        return {"bars": out, "next_page_token": str(at + lim) if at + lim < len(allb) else None}
    sym = path.split("/")[1]
    tf = params.get("timeframe", "15Min")
    step = 1440 if tf == "1Day" else int(tf.replace("Min", ""))
    t0 = datetime.strptime(params["start"], "%Y-%m-%dT%H:%M:%SZ")
    t1 = datetime.strptime(params["end"], "%Y-%m-%dT%H:%M:%SZ")
    t0 = t0.replace(second=0, minute=t0.minute - t0.minute % step if step < 60 else 0)
    rnd = random.Random(sym)
    px, out, t = ALP_PX.get(sym, 100.0), [], t0
    while t < t1:
        if t.weekday() < 5:
            o = px
            px = max(1.0, px * (1 + rnd.gauss(0, 0.0015) + 0.0004 * math.sin(t.timestamp() / 9000)))
            hi, lo = max(o, px) * (1 + abs(rnd.gauss(0, 0.0005))), min(o, px) * (1 - abs(rnd.gauss(0, 0.0005)))
            out.append({"t": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "o": round(o, 2), "h": round(hi, 2), "l": round(lo, 2),
                        "c": round(px, 2), "v": rnd.randint(1000, 90000)})
        t += timedelta(minutes=step)
    lim, at = int(params.get("limit") or 10000), int(params.get("page_token") or 0)      # paged like Alpaca
    nxt = str(at + lim) if at + lim < len(out) else None
    return {"bars": out[at:at + lim], "symbol": sym, "next_page_token": nxt}


# ---------------------------------------------------------------- fake Unusual Whales

UW_PX = {"QQQ": 656.10, "SPY": 682.40}


def _uw_profile(sym):
    px = UW_PX.get(sym, 100.0)
    try:                                   # follow the fake Alpaca price, so the dev chart and the gamma agree
        import alpaca
        from datetime import datetime, timedelta
        b = fake_alpaca_get(("PKx", "s"), f"stocks/{sym}/bars", {"timeframe": "15Min", "start": (datetime.utcnow() - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ"), "end": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%SZ")})["bars"]
        px = round(b[-1]["c"], 2) if b else px
    except Exception:
        pass
    rnd = random.Random("uw" + sym)
    rows = []
    for k in range(int(px * 0.85), int(px * 1.15) + 1):
        d = (k - px) / px
        call = 4e9 * math.exp(-((d - 0.02) / 0.015) ** 2) * (1 + 0.3 * rnd.random())
        put = -2.5e9 * math.exp(-((d + 0.03) / 0.02) ** 2) * (1 + 0.3 * rnd.random()) + 1.2e9 * math.exp(-((d + 0.015) / 0.006) ** 2)
        rows.append({"strike": str(k), "price": str(px), "time": "2026-11-06T20:59:00Z",
                     "call_gamma_oi": f"{call:.2f}", "put_gamma_oi": f"{put:.2f}",
                     "call_gamma_vol": f"{call * 0.6:.2f}", "put_gamma_vol": f"{put * 0.6:.2f}"})
    return px, rows


def fake_uw_get(token, path, params=None, timeout=60):
    """Unusual Whales stand-in: any token starting with "uw_" works."""
    from util import BadRequest
    import uwhales
    if not str(token).startswith("uw_"):
        raise BadRequest("Unusual Whales refused the token (401).")
    params = params or {}
    if path == "option-trades/flow-alerts":              # flow alerts of one ticker inside [newer_than, older_than)
        t0 = datetime.fromisoformat(str(params["newer_than"]).replace("Z", "+00:00"))
        t1 = datetime.fromisoformat(str(params["older_than"]).replace("Z", "+00:00"))
        day = t0.date()
        if day.weekday() >= 5:
            return {"data": []}
        rnd, out = random.Random(f"fa{params.get('ticker_symbol')}{day}"), []
        open_ = datetime(day.year, day.month, day.day, 14, 30, tzinfo=t0.tzinfo)
        for i in range(700):                                # more than one page: paged back by time
            t = open_ + timedelta(seconds=rnd.randint(0, 23399))
            if not (t0 <= t < t1):
                continue
            prem = int(25000 * math.exp(rnd.random() * 4))
            ask = prem * rnd.uniform(0.2, 1.0)
            out.append({"created_at": t.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "type": rnd.choice(("call", "put")), "total_premium": str(prem),
                        "total_ask_side_prem": f"{ask:.0f}", "total_bid_side_prem": f"{prem - ask:.0f}", "strike": "600",
                        "expiry": (day + timedelta(days=7)).isoformat() + "T00:00:00.000Z", "underlying_price": "600.5",
                        "has_sweep": rnd.random() < 0.3, "option_chain": f"QQQ{i}"})
        out.sort(key=lambda x: x["created_at"], reverse=True)
        return {"data": out[:int(params.get("limit") or 50)]}
    if path == "option-activity/unusual":                # the unusual screener: a few names a day, history from 2024
        day = str(params.get("date") or "")[:10]
        if day < "2024-01-01":
            raise BadRequest("Unusual Whales refused the token (403): historic_data_access_missing.")
        rnd, out = random.Random("uoa" + day), []
        d0 = datetime.strptime(day, "%Y-%m-%d").date()
        for sym in ("AAA", "BBB", "CCC", "EEE", "FFF", "GGG"):
            spike = rnd.random() < 0.06
            for _ in range(rnd.randint(0 if not spike else 2, 2 if not spike else 5)):
                typ = rnd.choice(("call", "call", "put"))
                S = 100.0
                K = round(S * (1 + (0.05 if typ == "call" else -0.05) * rnd.random()), 0)
                exp = d0 + timedelta(days=rnd.randint(7, 55))
                vol = rnd.randint(200, 20000 if spike else 3000)
                prem = vol * 100 * rnd.uniform(0.5, 4) * (5 if spike else 1)
                occ = f"{sym:<6}{exp.strftime('%y%m%d')}{typ[0].upper()}{int(K * 1000):08d}"
                out.append({"option_symbol": occ, "option_type": typ, "expiry": exp.isoformat(), "strike": str(K), "stock_price": str(S),
                            "ticker_vol": vol * rnd.randint(2, 10), "volume": vol, "open_interest": rnd.randint(0, vol), "premium": f"{prem:.2f}",
                            "ask_side_volume": int(vol * rnd.uniform(0.5, 0.95)), "sweep_volume": int(vol * rnd.random() * 0.5),
                            "multileg_volume": int(vol * rnd.random() * (0.6 if rnd.random() < 0.2 else 0.1)), "stock_multi_leg_volume": 0,
                            "next_earnings_date": (d0 + timedelta(days=rnd.randint(1, 90))).isoformat()})
        out.sort(key=lambda x: -float(x["premium"]))
        return {"data": out[:int(params.get("limit") or 100)]}
    sym = path.split("/")[1]
    px, rows = _uw_profile(sym)
    if path.startswith("option-contract/") and path.endswith("/intraday"):
        osym = path.split("/")[1]
        typ, k = osym[-9], int(osym[-8:]) / 1000
        day = params.get("date")
        rnd2 = random.Random(osym + str(day))
        out = []
        root = osym[:len(osym) - 15]                    # SPXW / NDXP: the index (SPY x 10, QQQ x 41)
        base_px = {"SPXW": UW_PX["SPY"] * 10.03, "SPX": UW_PX["SPY"] * 10.03, "NDXP": UW_PX["QQQ"] * 41.0, "NDX": UW_PX["QQQ"] * 41.0}.get(root, UW_PX.get(root, 100.0))
        for mm in range(0, 390, 3):
            from util import ny_to_utc
            t = ny_to_utc(datetime.strptime(day, "%Y-%m-%d").replace(hour=9, minute=30)) + timedelta(minutes=mm)   # 09:30 ET (DST-aware)
            under = base_px * (1 + 0.004 * math.sin(mm / 60))
            intr = max(0.0, under - k) if typ == "C" else max(0.0, k - under)
            c = round(intr + 2.0 * math.exp(-((k - under) / (base_px * 0.012)) ** 2) * (1 - mm / 500) + 0.02, 2)
            out.append({"start_time": t.strftime("%Y-%m-%dT%H:%M:%S.000Z"), "close": str(c), "volume_bid_side": rnd2.randint(0, 40),
                        "volume_ask_side": rnd2.randint(0, 40), "volume_mid_side": 0, "volume_no_side": 0})
        return {"data": out}
    if path.endswith("/option-chains"):
        day = params.get("date")
        d0 = datetime.strptime(day, "%Y-%m-%d").date()
        exps = [d0 + timedelta(days=i) for i in (0, 1, 2, 7) if (d0 + timedelta(days=i)).weekday() < 5]
        rows = []
        for ex in exps[:2]:
            for k in range(int(px * 0.96), int(px * 1.04) + 1):
                for typ in "CP":
                    oi = int(15000 * math.exp(-((k - px * (1.01 if typ == "C" else 0.985)) / (px * 0.01)) ** 2)) + 30
                    rows.append({"option_symbol": f"{sym}{ex.strftime('%y%m%d')}{typ}{k * 1000:08d}", "strike": k, "expires": ex.isoformat(),
                                 "option_type": "call" if typ == "C" else "put", "open_interest": oi,
                                 "gamma": round(0.05 / (1 + abs(k - px) / 3), 5)})
        lim, page = int(params.get("limit") or 500), int(params.get("page") or 0)
        return {"data": rows[page * lim:(page + 1) * lim]}
    if path.endswith("/expiry-breakdown"):
        d0 = datetime.now().date()
        days = [d0 + timedelta(days=i) for i in range(0, 20) if (d0 + timedelta(days=i)).weekday() < 5][:6]
        return {"data": [{"expires": d.isoformat() + "T00:00:00.000Z", "open_interest": 100000 - i * 9000, "volume": 50000, "chains": 400} for i, d in enumerate(days)]}
    if path.endswith("/iv-rank"):
        ser = sorted(_ivc_series(sym.replace(".", "")).items())
        end = str(params.get("date") or ser[-1][0])[:10]
        ts = str(params.get("timespan") or "1m")
        lo = ts if len(ts) == 10 else (datetime.strptime(end, "%Y-%m-%d") - timedelta(days={"1y": 365, "6m": 182, "3m": 91, "1m": 30, "1w": 7}.get(ts, 30))).strftime("%Y-%m-%d")
        out = []
        for i, (d, (c, v)) in enumerate(ser):
            w = [x[1][1] for x in ser[max(0, i - 251):i + 1]]
            if max(lo, "2022-01-01") <= d <= end:
                out.append({"date": d, "close": str(c), "iv_rank_1y": f"{(v - min(w)) / ((max(w) - min(w)) or 1):.4f}", "volatility": str(v)})
        return {"data": out}
    if UW_BS and path.startswith("option-contract/") and path.endswith("/historic"):
        import ivcrush
        osym = path.split("/")[1]
        root, exp, k = osym[:-15], datetime.strptime("20" + osym[-15:-9], "%Y%m%d").date(), int(osym[-8:]) / 1000
        out = []
        for d, (c, v) in sorted(_ivc_series(root).items()):
            dd = datetime.strptime(d, "%Y-%m-%d").date()
            if not (exp - timedelta(days=120) <= dd <= exp):
                continue
            iv = v * (1 + 0.3 * (1 - k / c))
            mid = ivcrush.bs(c, k, (exp - dd).days / 365, iv, ivcrush.rate(d), False)
            if mid < 0.01:
                continue
            out.append({"date": d, "last_price": f"{mid:.2f}", "nbbo_bid": f"{max(0.01, mid * 0.97 - 0.01):.2f}", "nbbo_ask": f"{mid * 1.03 + 0.01:.2f}",
                        "implied_volatility": f"{iv:.4f}", "underlying_close": str(c), "volume": 50, "open_interest": 500})
        return {"chains": out}
    if path.startswith("option-contract/") and path.endswith("/historic"):
        osym = path.split("/")[1]
        exp = datetime.strptime("20" + osym[-15:-9], "%Y%m%d").date()
        k = int(osym[-8:]) / 1000
        rnd2 = random.Random(osym)
        out, d = [], exp - timedelta(days=150)
        while d <= exp:
            if d.weekday() < 5:
                left = (exp - d).days
                mid = round(0.5 + 0.04 * left + 0.3 * math.sin(d.toordinal() / 5) + 0.1 * rnd2.random(), 2)
                out.append({"date": d.isoformat() + "T00:00:00.000Z", "open_price": str(mid), "last_price": str(mid),
                            "nbbo_bid": f"{max(0.01, mid - 0.05):.2f}", "nbbo_ask": f"{mid + 0.05:.2f}", "implied_volatility": "0.42",
                            "volume": 100, "open_interest": 1000})
            d += timedelta(days=1)
        return {"chains": out}
    if path.endswith("/options-volume"):                # daily options volume history (500 days, newest first)
        bars = sorted(fake_fmp_get("k", "historical-price-eod/full", {"symbol": sym, "from": "2022-01-01"}), key=lambda r: r["date"], reverse=True)
        out = []
        for r in bars[:int(params.get("limit") or 1)]:
            rnd = random.Random(f"ov{sym}{r['date']}")
            cv, pv = rnd.randint(2000, 9000), rnd.randint(1500, 7000)
            out.append({"date": r["date"], "call_volume": cv, "put_volume": pv, "call_volume_ask_side": int(cv * 0.5), "put_volume_ask_side": int(pv * 0.5),
                        "call_premium": str(cv * 60), "put_premium": str(pv * 60)})
        return {"data": out}
    if path.endswith("/option-contracts") and params.get("date") and "min_dte" not in params:     # before-the-jumps chains
        return {"data": _fake_rev_chain(sym, params)}
    if path.endswith("/option-contracts") and params.get("date"):
        d0 = datetime.strptime(params["date"], "%Y-%m-%d").date()
        lo, hi = int(params.get("min_dte") or 0), int(params.get("max_dte") or 400)
        typ = "C" if str(params.get("option_type", "call")).lower() == "call" else "P"
        out = []
        for i in range(lo, hi + 1):
            ex = d0 + timedelta(days=i)
            if ex.weekday() != 4:
                continue
            for k in range(5, 1005, 5):
                out.append({"option_symbol": f"{sym.replace('.', '')}{ex.strftime('%y%m%d')}{typ}{k * 1000:08d}", "open_interest": 100 + k % 7})
        lim, page = int(params.get("limit") or 500), int(params.get("page") or 0)
        return {"data": out[page * lim:(page + 1) * lim]}
    if path.endswith("/option-contracts"):
        ex = str(params.get("expiry"))[:10]
        out = []
        for k in range(int(px * 0.94), int(px * 1.06) + 1):
            for typ in "CP":
                intr = max(0.0, px - k) if typ == "C" else max(0.0, k - px)
                tv = 2.2 * math.exp(-((k - px) / (px * 0.012)) ** 2) + 0.03
                mid = intr + tv
                oi = int(20000 * math.exp(-((k - px * (1.01 if typ == "C" else 0.985)) / (px * 0.01)) ** 2)) + 50
                out.append({"option_symbol": f"{sym}{ex[2:4]}{ex[5:7]}{ex[8:10]}{typ}{k * 1000:08d}", "open_interest": oi, "volume": oi // 3,
                            "nbbo_bid": f"{max(0.01, mid - 0.03):.2f}", "nbbo_ask": f"{mid + 0.03:.2f}", "last_price": f"{mid:.2f}"})
        lim, page = int(params.get("limit") or 500), int(params.get("page") or 0)
        return {"data": out[page * lim:(page + 1) * lim]}
    if path.endswith("/oi-per-strike"):
        px0 = px
        return {"data": [{"strike": r["strike"], "call_oi": str(int(30000 * math.exp(-((float(r["strike"]) - px0 * 1.02) / (px0 * 0.02)) ** 2)) + 100),
                          "put_oi": str(int(40000 * math.exp(-((float(r["strike"]) - px0 * 0.97) / (px0 * 0.025)) ** 2)) + 100)} for r in rows]}
    if path.endswith("/gex-levels"):
        src = params.get("source") or "vol"
        prof = sorted(({"strike": float(r["strike"]), "net": float(r[f"call_gamma_{src}"]) + float(r[f"put_gamma_{src}"])} for r in rows), key=lambda r: r["strike"])
        w = uwhales.walls(prof, px)
        return {"data": {"call_wall": str(w["call_wall"]), "put_wall": str(w["put_wall"]), "gamma_magnet": str(w["gamma_magnet"]),
                         "gamma_flip": str(w["gamma_flip"]), "nearby_flips": [str(x) for x in w["nearby_flips"]],
                         "source": src, "date": "2026-11-06T00:00:00.000Z", "time": "2026-11-06T20:59:00Z"}}
    lo, hi = float(params.get("min_strike") or 0), float(params.get("max_strike") or 1e9)
    sel = [r for r in rows if lo <= float(r["strike"]) <= hi]
    lim, page = int(params.get("limit") or 500), int(params.get("page") or 0)
    return {"data": sel[page * lim:(page + 1) * lim]}


class FakeAlpacaBroker:
    """paper-api orders / account and v1beta1 option snapshots, in memory."""
    def __init__(self, spot=600.0):
        self.spot, self.orders, self.n = spot, {}, 0

    def __call__(self, creds, method, url, body=None, timeout=30):
        import alpaca
        if "paper-api.alpaca.markets" not in url and "/v1beta1/" not in url:
            raise AssertionError("not the paper endpoint: " + url)
        path = url.split("/v2/")[-1] if "/v2/" in url else url.split("/v1beta1/")[-1]
        if path == "account":
            return {"account_number": "PA1TEST", "status": "ACTIVE", "cash": "100000", "options_buying_power": "100000", "options_trading_level": 3}
        if path.startswith("options/snapshots/"):
            q = dict(urllib.parse.parse_qsl(path.split("?", 1)[1]))
            und, call = path.split("?")[0].split("/")[-1], q["type"] == "call"
            exp = q["expiration_date"][2:].replace("-", "")
            out = {}
            for k in range(int(self.spot) - 10, int(self.spot) + 11):
                m = (self.spot - k) if call else (k - self.spot)
                d = 1 / (1 + math.exp(-m / 2.5))
                px = max(0.05, round(max(0, m) + 1.2 * d * (1 - d) * 4, 2))
                out[f"{und}{exp}{'C' if call else 'P'}{k * 1000:08d}"] = {"greeks": {"delta": d if call else -d}, "latestQuote": {"bp": px - 0.02, "ap": px + 0.02}}
            return {"snapshots": out}
        if path == "orders" and method == "POST":
            self.n += 1
            oid = f"o{self.n}"
            k = int(body["symbol"][-8:]) / 1000
            call = body["symbol"][-9] == "C"
            m = (self.spot - k) if call else (k - self.spot)
            px = round(max(0.05, max(0, m) + 1.0), 2)
            self.orders[oid] = {"id": oid, "status": "filled", "filled_avg_price": str(px), "filled_at": "2026-11-12T15:00:00Z", **body}
            return {"id": oid, "status": "accepted"}
        if path.startswith("orders/"):
            oid = path.split("/")[1]
            if method == "DELETE":
                self.orders[oid]["status"] = "canceled"
                return {}
            return self.orders[oid]
        raise AssertionError("unexpected " + method + " " + url)


# ---------------------------------------------------------------- fake SEC EDGAR (Earnings page)

SEC_COS = {"AAA": (1001, "Alpha Growth Inc.", 400e6, 0.25, 0.80), "BBB": (1002, "Beta Steady Corp.", 2e9, 0.06, 1.50),
           "CCC": (1003, "Gamma Turnaround Co.", 150e6, 0.15, -0.30)}


def _sec_facts(sym):
    from datetime import date as _dt
    cik, name, rev0, g, eps0 = SEC_COS[sym]
    rnd = random.Random(sym)
    rev, eps, ni, cfo, assets, bb, shs = [], [], [], [], [], [], []
    y0 = _dt.today().year - 6
    nsh = 100e6
    qrev, qeps = rev0 / 4, eps0 / 4
    for y in range(y0, _dt.today().year):
        ytd = {"rev": 0, "eps": 0, "ni": 0, "cfo": 0, "bb": 0}
        starts = [_dt(y, 1, 1), _dt(y, 4, 1), _dt(y, 7, 1), _dt(y, 10, 1)]
        ends = [_dt(y, 3, 31), _dt(y, 6, 30), _dt(y, 9, 30), _dt(y, 12, 31)]
        for k in range(4):
            qrev *= 1 + g / 4 + rnd.gauss(0, 0.01) + (0.01 if sym == "AAA" and y >= y0 + 4 else 0)
            qeps = qeps + abs(eps0) * 0.04 + rnd.gauss(0, 0.01) if sym == "CCC" else qeps * (1 + g / 4 + rnd.gauss(0, 0.02))
            qni = qeps * 100e6
            qcfo = qni * (1.1 if sym != "CCC" else 0.5) + rnd.gauss(0, 1e6)
            qbb = qni * 0.5 if sym == "AAA" else 0          # AAA buys back half its earnings: its share count shrinks
            nsh *= 0.99 if sym == "AAA" else 1.0
            ytd = {"rev": ytd["rev"] + qrev, "eps": ytd["eps"] + qeps, "ni": ytd["ni"] + qni, "cfo": ytd["cfo"] + qcfo, "bb": ytd["bb"] + qbb}
            filed = (ends[k] + timedelta(days=35)).isoformat()
            form = "10-K" if k == 3 else "10-Q"
            s0, e0 = starts[k].isoformat(), ends[k].isoformat()
            fy0 = starts[0].isoformat()
            if k < 3:                                  # 10-Q: the quarter and the year to date; 10-K: the year only
                rev.append({"start": s0, "end": e0, "val": round(qrev), "form": form, "filed": filed})
                eps.append({"start": s0, "end": e0, "val": round(qeps, 2), "form": form, "filed": filed})
                ni.append({"start": s0, "end": e0, "val": round(qni), "form": form, "filed": filed})
            shs.append({"start": s0, "end": e0, "val": round(nsh), "form": form, "filed": filed})
            if sym == "AAA":
                bb.append({"start": fy0, "end": e0, "val": round(ytd["bb"]), "form": form, "filed": filed})
            for arr, kk in ((rev, "rev"), (ni, "ni"), (cfo, "cfo")):
                if k > 0 or kk == "cfo":
                    arr.append({"start": fy0, "end": e0, "val": round(ytd[kk]), "form": form, "filed": filed})
            if k == 3:
                eps.append({"start": fy0, "end": e0, "val": round(ytd["eps"], 2), "form": form, "filed": filed})
            assets.append({"end": e0, "val": round(qrev * 6), "form": form, "filed": filed})
    U = lambda rows, u="USD": {"units": {u: rows}}
    return {"cik": cik, "entityName": name, "facts": {"us-gaap": {
        "RevenueFromContractWithCustomerExcludingAssessedTax": U(rev), "EarningsPerShareDiluted": U(eps, "USD/shares"),
        "NetIncomeLoss": U(ni), "NetCashProvidedByUsedInOperatingActivities": U(cfo), "Assets": U(assets),
        "PaymentsForRepurchaseOfCommonStock": U(bb), "WeightedAverageNumberOfDilutedSharesOutstanding": U(shs, "shares")}}}


def _sec_subs(sym):
    from datetime import date as _dt
    cik, name, *_ = SEC_COS[sym]
    rec = {k: [] for k in ("accessionNumber", "filingDate", "acceptanceDateTime", "form", "items")}
    y0 = _dt.today().year - 6
    n = 0
    for y in range(y0, _dt.today().year + 1):
        for m in (1, 4, 7, 10):
            d = _dt(y, m, 28)
            while d.weekday() >= 5:
                d += timedelta(days=1)
            if d >= _dt.today():
                continue
            n += 1
            t = "21:05:12" if (n + len(sym)) % 2 else "12:01:44"
            for form, items in (("8-K", "2.02,9.01"), ("4", "")):
                rec["accessionNumber"].append(f"0000{cik}-{y % 100:02d}-{n:06d}")
                rec["filingDate"].append(d.isoformat())
                rec["acceptanceDateTime"].append(f"{d.isoformat()}T{t}.000Z")
                rec["form"].append(form)
                rec["items"].append(items)
    return {"cik": str(cik), "name": name, "fiscalYearEnd": "1231", "filings": {"recent": rec, "files": []}}


def fake_sec_http(url, ua, timeout=40):
    if "company_tickers" in url:
        return {str(i): {"cik_str": v[0], "ticker": k, "title": v[1]} for i, (k, v) in enumerate(SEC_COS.items())}
    cik = int(url.rsplit("CIK", 1)[1][:10]) if "CIK" in url else None
    sym = next((k for k, v in SEC_COS.items() if v[0] == cik), None)
    if not sym:
        return None
    return _sec_facts(sym) if "companyfacts" in url else _sec_subs(sym)


# ---------------------------------------------------------------- fake Financial Modeling Prep (Earnings page)

def fake_fmp_get(key, path, params, timeout=40):
    from datetime import date as _dt
    if path == "company-screener" and params.get("marketCapMoreThan"):          # the large caps (std-dev channel universe)
        return [{"symbol": s, "companyName": s + " Inc.", "marketCap": cap * 1e9, "sector": "Technology", "volume": 9e6, "isEtf": False, "isFund": False,
                 "price": 7.5 if s == "CHEAP" else 150.0}
                for s, cap in (("AAPL", 3500), ("MSFT", 3200), ("NVDA", 3000), ("JPM", 600), ("XOM", 450), ("THIN", 80), ("SMALL", 20), ("CHEAP", 90))]
    if path == "company-screener":
        return [{"symbol": s, "isEtf": False, "isFund": False, "exchange": "NASDAQ"} for s in ("MOMO", "RUNR", "SLOW", "ZZNO", "QQBAD", "AKO-A", "XYZ-PA", "ABC-WS")] + [{"symbol": "ETFX", "isEtf": True}]
    if path == "historical-market-capitalization":           # point-in-time universe (std-dev channel)
        caps = {"AAPL": 3500, "MSFT": 3200, "NVDA": 3000, "JPM": 600, "XOM": 450, "THIN": 80, "SMALL": 20, "CHEAP": 90, "GONE": 200, "OLDY": 5}
        sy = params.get("symbol")
        if sy not in caps:
            return []
        out, d, end = [], _dt.fromisoformat(params.get("from") or "2008-01-01"), _dt.fromisoformat(params.get("to") or _dt.today().isoformat())
        while d <= end:
            if d.weekday() < 5:
                cp = 120 if sy == "SMALL" and d.year < 2019 else caps[sy]
                out.append({"symbol": sy, "date": d.isoformat(), "marketCap": cp * 1e9})
            d += timedelta(days=1)
        return out[::-1][:int(params.get("limit") or 5000)]
    if path == "splits":
        return [{"symbol": "NVDA", "date": "2024-06-10", "numerator": 10, "denominator": 1}] if params.get("symbol") == "NVDA" else []
    if path == "delisted-companies":
        return [{"symbol": "GONE", "exchange": "NYSE", "delistedDate": "2022-06-30"}, {"symbol": "OLDY", "exchange": "NYSE", "delistedDate": "2012-01-01"}] if int(params.get("page") or 0) == 0 else []
    if path == "historical-price-eod/full" and params.get("symbol") == "^VIX":
        rnd, out, d, v = random.Random(7), [], _dt(2015, 11, 2), 16.0
        while d <= _dt.today():
            if d.weekday() < 5:
                v = max(9.0, min(80.0, v * (1 + rnd.gauss(0, 0.06)) + 0.05 * (17 - v)))
                out.append({"symbol": "^VIX", "date": d.isoformat(), "open": round(v, 2), "close": round(v * (1 + rnd.gauss(0, 0.03)), 2)})
            d += timedelta(days=1)
        return out[::-1]
    if path == "historical-price-eod/full":                     # a stock's daily bars with consolidated volume
        rnd, out, d = random.Random("vol" + str(params.get("symbol"))), [], _dt.fromisoformat(params.get("from") or "2022-01-01")
        px = 100.0
        while d <= _dt.today() - timedelta(days=1):
            if d.weekday() < 5:
                px *= 1 + rnd.gauss(0.0003, 0.015)
                out.append({"symbol": params.get("symbol"), "date": d.isoformat(), "close": round(px, 2), "volume": rnd.randint(1000, 90000),
                            "high": round(px * (1 + abs(rnd.gauss(0, 0.012))), 2), "low": round(px * (1 - abs(rnd.gauss(0, 0.012))), 2)})
            d += timedelta(days=1)
        return out[::-1]
    if path == "historical-price-eod/dividend-adjusted":       # daily ETF bars (holiday study): NYSE holidays left out
        import holistudy
        rnd, out, d, px = random.Random(str(params.get("symbol"))), [], _dt(2005, 1, 3), 100.0
        while d <= _dt.today() - timedelta(days=1):
            if d.weekday() < 5 and holistudy.holiday_name(d) == "Special closure" and not (d.month == 1 and d.day == 1):
                o = px
                px *= 1 + rnd.gauss(0.0003, 0.011)
                k = 0.02 if params.get("symbol") == "CHEAP" else 1.0
                out.append({"symbol": params.get("symbol"), "date": d.isoformat(), "adjOpen": round(o * k, 4), "adjHigh": round(max(o, px) * 1.003 * k, 4),
                            "adjLow": round(min(o, px) * 0.997 * k, 4), "adjClose": round(px * k, 4),
                            "volume": 1.2e6 if params.get("symbol") == "THIN" else 2.5e7})
            d += timedelta(days=1)
        return out[::-1]
    if path == "sp500-constituent":
        return [{"symbol": k, "name": v[1]} for k, v in SEC_COS.items()]
    if path == "ratios":
        out, d = [], datetime(2016, 3, 31).date()
        rnd = random.Random(str(params.get("symbol")))
        while d.year < 2027:
            out.append({"date": d.isoformat(), "priceToEarningsRatio": round(rnd.uniform(-20, 80), 2), "priceToSalesRatio": round(rnd.uniform(0.5, 15), 2),
                        "priceToBookRatio": round(rnd.uniform(1, 20), 2), "priceToFreeCashFlowRatio": round(rnd.uniform(5, 60), 2),
                        "priceToEarningsGrowthRatio": round(rnd.uniform(-3, 5), 2), "netProfitMargin": round(rnd.uniform(-0.1, 0.3), 3),
                        "grossProfitMargin": round(rnd.uniform(0.2, 0.8), 3), "debtToEquityRatio": round(rnd.uniform(0, 2), 2)})
            m = d.month + 3
            d = (datetime(d.year + (m > 12), (m - 1) % 12 + 1, 28) + timedelta(days=4)).date().replace(day=1) - timedelta(days=1)
        return list(reversed(out))
    if path == "nasdaq-constituent":
        return [{"symbol": k, "name": v[1]} for k, v in list(SEC_COS.items())[:2]]
    if path == "historical-nasdaq-constituent":
        return []
    if path == "historical-sp500-constituent":
        return [{"date": (_dt.today() - timedelta(days=400)).isoformat(), "removedTicker": "DDD", "symbol": "XYZ"}]
    sym = params.get("symbol")
    if sym == "AAPL":                                  # the plan probe asks about AAPL
        sym = "AAA"
    if path == "earnings-calendar":
        out = []
        for k in SEC_COS:
            for r in fake_fmp_get(key, "earnings", {"symbol": k}):
                if params["from"] <= r["date"] <= params["to"]:
                    out.append({kk: v for kk, v in r.items() if kk != "time"})
        return out
    if path == "profile":
        if params.get("symbol") == "DDD":
            return [{"symbol": params.get("symbol"), "cik": "0000001002", "companyName": "Delta Removed Co."}]
        av = {"averageVolume": 1.2e6 if params.get("symbol") == "THIN" else 2.5e7} if params.get("symbol") in ("AAPL", "MSFT", "NVDA", "JPM", "XOM", "THIN", "CHEAP") else {}
        if params.get("symbol") in SEC_COS:              # listing dates (IV crush's newer-stock filter): the last one is recent
            return [{"symbol": params.get("symbol"), "ipoDate": "2023-06-15" if params.get("symbol") == sorted(SEC_COS)[-1] else "1995-03-01", **av}]
        return [{"symbol": params.get("symbol"), **av}] if av else []
    if path == "grades":
        if sym not in SEC_COS:
            return []
        rnd = random.Random("gr" + sym)
        out = []
        for k in range(120):
            d = _dt.today() - timedelta(days=k * 17 + rnd.randint(0, 9))
            a = rnd.choice(["upgrade", "downgrade", "maintain", "maintain"])
            out.append({"symbol": sym, "date": d.isoformat(), "gradingCompany": rnd.choice(["Firm A", "Firm B", "Firm C"]), "previousGrade": "Hold",
                        "newGrade": {"upgrade": "Buy", "downgrade": "Sell"}.get(a, "Hold"), "action": a})
        return out
    if path == "price-target-consensus":
        return [{"symbol": sym, "targetHigh": 150, "targetLow": 90, "targetConsensus": 125, "targetMedian": 124}] if sym in SEC_COS else []
    if path in ("earning-call-transcript-dates", "earning-call-transcript"):
        if sym not in SEC_COS:
            return []
        dates = []
        for y in range(_dt.today().year - 6, _dt.today().year + 1):
            for qn, m in enumerate((1, 4, 7, 10), start=1):
                d = _dt(y, m, 28)
                while d.weekday() >= 5:
                    d += timedelta(days=1)
                if d < _dt.today():
                    dates.append({"quarter": qn, "fiscalYear": y, "date": d.isoformat()})
        if path == "earning-call-transcript-dates":
            return dates[::-1]
        d = next((x for x in dates if x["fiscalYear"] == int(params["year"]) and x["quarter"] == int(params["quarter"])), None)
        if not d:
            return []
        rnd = random.Random(sym + d["date"])
        mood = rnd.choice(["strong", "weak", "steady"])
        g = {"strong": "We are raising our full-year guidance and now expect revenue at the upper end of the range.",
             "weak": "Given softer demand we are lowering our outlook for the full year and expect headwinds to persist.",
             "steady": "We reaffirm our full-year guidance."}[mood]
        body = {"strong": "Demand was strong and we delivered record growth with robust margins and great momentum. ",
                "weak": "Results were weak, with declining orders, pricing pressure and a difficult environment. ",
                "steady": "The quarter was solid, and results were consistent with expectations. "}[mood]
        content = ("Operator: Good afternoon and welcome.\nCEO: " + body * 3 + g + "\nCFO: " + body + g +
                   "\nOperator: We will now begin the question-and-answer session. Our first question comes from Analyst.\n"
                   "Analyst: Could you discuss the uncertainty around margins?\nCEO: It may vary, but we believe trends are " + ("good." if mood != "weak" else "challenging and uncertain."))
        return [{"symbol": sym, "period": "Q%d" % d["quarter"], "year": d["fiscalYear"], "date": d["date"], "content": content}]
    if path != "earnings":
        return []
    if sym not in SEC_COS:
        return []
    rnd = random.Random("fmp" + sym)
    out, n = [], 0
    for y in range(_dt.today().year - 6, _dt.today().year + 2):
        for m in (1, 4, 7, 10):
            d = _dt(y, m, 28)
            while d.weekday() >= 5:
                d += timedelta(days=1)
            n += 1
            est = round(0.5 + 0.02 * n, 2)
            past = d < _dt.today()
            if not past and d > _dt.today() + timedelta(days=120):
                continue
            out.append({"symbol": sym, "date": d.isoformat(), "epsEstimated": est, "epsActual": round(est * (1 + rnd.gauss(0.03, 0.06)), 2) if past else None,
                        "revenueEstimated": 1e9 + n * 1e7, "revenueActual": round((1e9 + n * 1e7) * (1 + rnd.gauss(0.01, 0.02))) if past else None,
                        "time": "amc" if (n + len(sym)) % 2 else "bmo"})
    return out[::-1]


FAKE_PAPER = {"title": "Short-term mean reversion in index ETFs", "authors": "A. Author", "year": 2016, "venue": "SSRN", "kind": "strategy",
              "summary": "Buying SPY after a 2-day RSI below 10 in an uptrend earns most of the index's return with a fraction of the time in the market.",
              "timeframe": "daily", "holding": "2-5 days", "markets": ["etf"], "style": "mean_reversion",
              "edge": {"claim": "Short-term oversold pullbacks in an uptrend revert.", "mechanism": "Liquidity provision", "persistence": "Behavioural",
                       "conditions": "Strongest in high volatility", "evidence": "Sharpe 1.1", "sample": "SPY 1993-2015"},
              "rules": ["Buy at the close when RSI(2) < 10 and the close > SMA(200)", "Sell when the close > SMA(5)"],
              "paper_stats": {"cagr": 0.08, "sharpe": 1.1, "win": 0.75, "avg_trade": 0.007, "mdd": -0.2, "alpha": None},
              "caveats": ["Costs"], "testable": True, "untestable_reason": None, "approx": None,
              "spec": {"mode": "signal", "universe": {"type": "list", "symbols": ["SPY", "QQQ"]}, "side": "long", "from": "2008-01-01", "cost_bps": 2,
                       "entry": {"all": [{"a": {"f": "rsi", "n": 2}, "cmp": "<", "b": 10}, {"a": "close", "cmp": ">", "b": {"f": "sma", "n": 200}}]},
                       "exit": {"a": "close", "cmp": ">", "b": {"f": "sma", "n": 5}}, "fill": "close", "max_hold": 10, "max_positions": 2},
              "variants": [{"name": "Momentum rotation", "spec": {"mode": "rotation", "universe": {"type": "list", "symbols": ["SPY", "QQQ", "AAPL"]}, "side": "long",
                                                                  "rotation": {"score": {"f": "roc", "n": 126}, "n": 1, "rebalance": "month",
                                                                               "filter": {"a": {"f": "close", "sym": "SPY"}, "cmp": ">", "b": {"f": "sma", "n": 200, "sym": "SPY"}}}}}]}


def fake_claude(key, body):
    """Canned Claude: a reading for a paper, a verdict for the comparison, OK for the key check."""
    msg = body["messages"][0]["content"]
    text = msg if isinstance(msg, str) else " ".join(b.get("text", "") for b in msg if b.get("type") == "text")
    if "trader's playbook" in text:
        out = {"headline": "Few edges survive publication.", "principles": [{"rule": "Trade dips only in uptrends", "why": "Regime splits", "papers": [], "confidence": "medium"}],
               "by_style": [{"style": "mean_reversion", "works": "Uptrends", "fails": "Bear markets", "papers": []}], "by_timeframe": [{"timeframe": "daily", "summary": "Thin"}],
               "regimes": "Trend matters", "filters": ["SPY above its 200-day"], "red_flags": ["Filters chosen after the fact"], "gaps": ["Intraday"], "next_papers": ["Seasonality"]}
    elif "OUR BACKTEST" in text:
        out = {"verdict": "weak", "score": 40, "edge_found": "Small positive edge.", "works_when": "Uptrends", "fails_when": "Bear markets",
               "vs_paper": "Weaker", "lesson": "Buy dips only in uptrends.", "use_it": "As a filter", "next_tests": ["Add a stop"]}
    elif "Read this research paper" in text:
        out = FAKE_PAPER
    else:
        return {"content": [{"type": "text", "text": "OK"}]}
    return {"content": [{"type": "text", "text": "```json\n" + json.dumps(out) + "\n```"}]}


def fake_duomo(pair, y, m):
    """Made-up H1 forex candles for a month (mean-reverting, so levels hold); only 2024 on, to keep the dev runs short."""
    import random
    from datetime import datetime as _dt, timezone as _tz
    if y < 2024:
        return []
    rr = random.Random(f"{pair}{y}{m}")
    t0 = int(_dt(y, m, 1, tzinfo=_tz.utc).timestamp())
    base = 150.0 if pair.endswith("JPY") else 1.10
    out, px = [], base * (1 + 0.02 * ((y * 12 + m) % 5))
    for h in range(24 * 28):
        t = t0 + h * 3600
        if _dt.fromtimestamp(t, _tz.utc).weekday() >= 5:
            continue
        o = px
        c = o + rr.gauss(0, 0.0011 * base) + (base * 1.02 - o) * 0.01
        out.append([t, round(o, 5), round(max(o, c) + abs(rr.gauss(0, 0.0006 * base)), 5), round(min(o, c) - abs(rr.gauss(0, 0.0006 * base)), 5), round(c, 5), 50.0])
        px = c
    return out


def fake_duomo_m1(pair, day):
    """Made-up 1-minute candles that add up to fake_duomo's hours (each hour: open -> high -> low -> close)."""
    from datetime import datetime as _dt, timezone as _tz
    t0 = int(_dt(day.year, day.month, day.day, tzinfo=_tz.utc).timestamp())
    out = []
    for r in fake_duomo(pair, day.year, day.month):
        if not (t0 <= r[0] < t0 + 86400):
            continue
        t, o, h, l, c = r[0], r[1], r[2], r[3], r[4]
        path = [o, h, l, c] if c >= o else [o, l, h, c]
        for m in range(60):
            seg, f = divmod(m, 20)
            a, b = path[min(seg, 3)], path[min(seg + 1, 3)]
            p0, p1 = a + (b - a) * f / 20, a + (b - a) * (f + 1) / 20
            out.append([t + m * 60, round(p0, 5), round(max(p0, p1), 5), round(min(p0, p1), 5), round(p1, 5), 1.0])
    return out


def install(fake_databento=False, data_dir=None, persist=True):
    global PERSIST
    PERSIST = persist
    _load()
    for name, fn in dict(q_prefix=q_prefix, get=get, put=put, delete=delete, owners=owners, note_owner=note_owner).items():
        setattr(db, name, fn)
    import databento
    import store
    databento._kms = lambda: FakeKMS()
    store.LOCAL = data_dir or os.path.join(os.path.dirname(__file__), ".localdata")
    import alpaca
    import uwhales
    alpaca._kms = lambda: FakeKMS()
    uwhales._kms = lambda: FakeKMS()
    import fmp
    fmp._kms = lambda: FakeKMS()
    import schwab
    schwab._kms = lambda: FakeKMS()
    import claudeapi
    claudeapi._kms = lambda: FakeKMS()
    if fake_databento:
        claudeapi.CALL = fake_claude
        import duomo
        duomo.FETCH = fake_duomo
        duomo.FETCH1 = fake_duomo_m1
        databento._open = fake_open
        alpaca._get = fake_alpaca_get
        uwhales._get = fake_uw_get
        import fundamentals
        fundamentals._http = fake_sec_http
        import fmp
        fmp._get = fake_fmp_get
    _ = urllib.parse
