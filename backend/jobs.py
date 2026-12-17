"""Background work (its own Lambda, 15 minutes): Databento downloads, studies, validations, the paper simulation and
the scheduled refresh. A long download continues in a new invocation when its time runs out.

Status items (user partition): JOB#data, JOB#strat#<id> -> {status: running | done | error, msg, at}."""
import json
import os
import time
from datetime import date, timedelta
import space

import databento
import db
import futdata
import strategy
from util import iso, now_ny

INVOKE = None               # tests / dev server: a function(payload) instead of the Lambda call


def _invoke(payload):
    if INVOKE:
        return INVOKE(payload)
    import boto3
    if os.environ.get("JOB_QUEUE"):                    # the worker on the workspace server takes it (backend/worker.py)
        boto3.client("sqs").send_message(QueueUrl=os.environ["JOB_QUEUE"], MessageBody=json.dumps(payload))
        return
    fn = os.environ.get("JOB_FUNCTION") or os.environ.get("AWS_LAMBDA_FUNCTION_NAME")
    boto3.client("lambda").invoke(FunctionName=fn, InvocationType="Event", Payload=json.dumps(payload).encode())


def status(sub, name):
    name = space.job(name)
    it = db.get(db.upk(sub), "JOB#" + name) or {}
    out = {k: v for k, v in it.items() if k not in ("PK", "SK")}
    if out.get("status") == "running" and out.get("at", "") < iso(now_ny() - timedelta(minutes=20)):
        out.update(status="error", msg="Stopped: no progress for 20 minutes (the run was cut off). Press Run again.")
    return out


def set_status(sub, name, **kw):
    it = db.get(db.upk(sub), "JOB#" + name) or {"PK": db.upk(sub), "SK": "JOB#" + name}
    it.update(kw, at=iso(now_ny()))
    db.put(it)


def start(sub, name, job, params):
    name = space.job(name)
    cur = status(sub, name)
    if cur.get("status") == "running" and cur.get("at", "") > iso(now_ny() - timedelta(minutes=20)):
        return cur
    set_status(sub, name, status="running", msg="Starting…", job=job)
    _invoke({"sub": sub, "name": name, "job": job, "params": params, "space": space.get()})
    return status(sub, name)


def _deadline(ctx):
    try:
        return time.time() + ctx.get_remaining_time_in_millis() / 1000 - 90
    except Exception:
        return time.time() + 600


def handler(event, ctx=None):
    if event.get("job") == "scheduled":
        return scheduled(ctx, live=bool(event.get("live")))
    sub, name, job, p = event["sub"], event.get("name") or "data", event["job"], event.get("params") or {}
    space.set(event.get("space"))
    try:                                                # nothing runs on while the app isn't used: long downloads and
        idle = time.time() - db.last_seen(sub)          # "until stopped" optimizers end ACTIVE_MIN minutes after the
    except Exception:                                   # last page was closed or paused
        idle = 0
    if idle > ACTIVE_MIN * 60:
        set_status(sub, name, status="done", msg=f"Stopped: the app wasn't used for {int(idle // 60)} minutes. Press Run again to go on.")
        return {"stopped": "idle"}
    prog = lambda m: set_status(sub, name, status="running", msg=m)
    dl = _deadline(ctx)
    try:
        if job == "candles":
            syms, start0 = list(p["syms"]), p.get("from0") or p["from"]
            while syms:
                rest = futdata.download_candles(sub, syms[0], p["from"], p["to"], prog, dl)
                if rest:                               # out of time: the rest in a new invocation
                    _invoke({**event, "params": {**p, "syms": syms, "from": rest, "from0": start0}})
                    return {"continued": rest}
                syms.pop(0)
                p = {**p, "from": start0}
            set_status(sub, name, status="done", msg=f"Candles {start0} → {p['to']} downloaded.")
        elif job == "footprint":
            todo = [(s, d) for s in p["syms"] for d in p["days"]]
            done = list(p.get("done") or [])
            for k, (s, d) in enumerate(todo):
                if f"{s}{d}" in done:
                    continue
                if time.time() > dl:
                    _invoke({**event, "params": {**p, "done": done}})
                    return {"continued": True}
                prog(f"{s}: trades of {d} ({len(done) + 1}/{len(todo)})")
                futdata.download_footprint(sub, s, d, force=bool(p.get("force")))
                done.append(f"{s}{d}")
            set_status(sub, name, status="done", msg=f"Footprint of {len(p['days'])} day(s) downloaded.")
        elif job == "book":
            todo = [(s_, d) for s_ in p["syms"] for d in p["days"]]
            done = list(p.get("done") or [])
            for s_, d in todo:
                if f"{s_}{d}" in done:
                    continue
                if time.time() > dl - 240:                 # a day of the book can take a few minutes: start it fresh
                    _invoke({**event, "params": {**p, "done": done}})
                    return {"continued": True}
                prog(f"{s_}: order book of {d} ({len(done) + 1}/{len(todo)})")
                futdata.download_book(sub, s_, d, p.get("window") or "rth", force=bool(p.get("force")))
                done.append(f"{s_}{d}")
            set_status(sub, name, status="done", msg=f"Order book of {len(p['days'])} day(s) downloaded.")
        elif job == "mmbackfill":                       # rebuild past days of the market maker data (Unusual Whales)
            import uwhales
            todo = [(s_, d) for s_ in p["syms"] for d in p["days"]]
            done = list(p.get("done") or [])
            for s_, d in todo:
                if f"{s_}{d}" in done:
                    continue
                if time.time() > dl - 300:
                    _invoke({**event, "params": {**p, "done": done}})
                    return {"continued": True}
                prog(f"MM backfill {s_} {d} ({len(done) + 1}/{len(todo)})")
                try:
                    uwhales.backfill_day(sub, s_, d, prog)
                except Exception as e:                 # a holiday or a day without data: note it, go on
                    print("mm backfill", s_, d, e)
                done.append(f"{s_}{d}")
            set_status(sub, name, status="done", msg=f"MM data rebuilt for {len(p['days'])} day(s).")
        elif job == "opt0dte":                          # a strategy's trades on 0DTE options: download the option minutes
            import opt0dte
            ts = strategy.trades(sub, p["id"], "study")
            if not opt0dte.job(sub, ts, prog, dl, _invoke, event, int(p.get("dte") or 0), p.get("und") or "etf"):
                return {"continued": True}
            set_status(sub, name, status="done", msg=f"{int(p.get('dte') or 0)}DTE option prices downloaded.")
        elif job == "fundrefresh":                      # SEC EDGAR fundamentals of the screen's tickers
            import fundamentals
            syms, done, bad = list(p["syms"]), list(p.get("done") or []), list(p.get("bad") or [])
            for s_ in syms:
                if s_ in done:
                    continue
                if time.time() > dl:
                    _invoke({**event, "params": {**p, "done": done, "bad": bad}})
                    return {"continued": True}
                prog(f"SEC EDGAR {len(done) + 1}/{len(syms)}: {s_}")
                try:
                    fundamentals.company(sub, s_, force=True)
                except Exception as e:                 # an unknown ticker or a foreign filer: note it, go on
                    print("fund refresh", s_, e)
                    bad.append(f"{s_}: {str(e)[:120]}")
                done.append(s_)
            set_status(sub, name, status="error" if bad and len(bad) == len(syms) else "done",
                       msg=f"Fundamentals updated for {len(syms) - len(bad)} of {len(syms)} ticker(s)." + (" Skipped: " + "; ".join(bad[:6]) if bad else ""))
        elif job == "fundtoday":                        # releases reacting at a day's open
            import fundamentals
            r = fundamentals.today_list(sub, p["day"], prog, dl)
            flagged = sum(1 for x in r["rows"] if x.get("flag"))
            set_status(sub, name, status="done", msg=f"{p['day']}: {len(r['rows'])} release(s), {flagged} flagged.")
        elif job == "fundprep":                         # score an older study for the backtest
            import backtest
            backtest.prepare(sub, prog)
            set_status(sub, name, status="done", msg="Study ready for the backtest (scores and daily paths).")
        elif job == "fundreal":                         # the C / D option trades with real prices (Unusual Whales)
            import optreal
            if not optreal.run_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Real option prices: done.")
        elif job == "imdata":                           # SPY 1-minute bars (Alpaca) + VIX (FMP) for Beat the Market
            import intramom
            if not intramom.download(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="SPY 1-minute bars and VIX ready.")
        elif job == "imopt":
            import intramom
            if not intramom.opt_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Optimizer done (ranked on the years before the test period).")
        elif job == "alldl":                            # the whole US market's daily bars (swing scans)
            import allstocks
            if not allstocks.download(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Whole market downloaded.")
        elif job == "uoamine":                          # unusual options: the edge finder
            import uoamine
            if not uoamine.run_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Edge finder done.")
        elif job == "earnflow":                         # options flow before each earnings release
            import earnflow
            if not earnflow.run_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Options before the releases: done (now signals of the backtest and real-option tables).")
        elif job == "gaprun":                           # gap & run: which releases gap a lot, how far the move runs
            import gaprun
            gaprun.run_job(sub, prog, dl, p.get("on") or "end5")
            set_status(sub, name, status="done", msg="Gap & run done.")
        elif job == "gotobirun":                        # Gotobi (USDJPY fix): download what's missing, then the study
            import gotobi
            if not gotobi.run_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Gotobi: done.")
        elif job == "ivstudyrun":                       # IVR vs price
            import ivstudy
            if not ivstudy.run_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="IVR vs price: done.")
        elif job == "duomodl":                          # the inspector's history download (Workspace overlay)
            import duomo
            if not duomo.dl_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="History ready.")
        elif job == "duomorun":                         # Duomo Method v1 on the forex majors
            import duomo
            if not duomo.run_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Duomo: done.")
        elif job == "papersrun":                        # Papers: read, backtest, verdict — every waiting paper
            import papers
            if not papers.run_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Papers: done.")
        elif job == "trsirun":                          # Triple RSI on the Nasdaq-100 / QQQ
            import trsi
            if not trsi.run_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Triple RSI: done.")
        elif job == "sdcrun":                           # Std-dev channel: study + backtest
            import sdc
            if not sdc.run_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Std-dev channel: done.")
        elif job == "sdcopt":                           # Std-dev channel: the optimizer, until stopped
            import sdc
            if not sdc.opt_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Optimizer stopped.")
        elif job == "diagrun":                          # Confidence diagonal: the watchlist backtest
            import diag
            diag.run_job(sub, prog, dl)
            set_status(sub, name, status="done", msg="Confidence diagonal: done.")
        elif job == "qqqirun":                          # QQQ income: one run
            import qqqi
            qqqi.run_job(sub, prog, dl)
            set_status(sub, name, status="done", msg="QQQ income: done.")
        elif job == "qqqiopt":                          # QQQ income: the optimizer, until stopped
            import qqqi
            if not qqqi.opt_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Optimizer stopped.")
        elif job == "uoarev":                           # before the jumps: the option chains the day before
            import uoarev
            if not uoarev.run_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Before-the-jumps study done.")
        elif job == "uoadata":                          # unusual options: the screener, one day per request
            import uoa
            nxt = uoa.download(sub, p, prog, dl)
            if nxt is not None:
                event["params"] = nxt
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Unusual options data ready.")
        elif job == "uoarun":                           # unusual options: the study
            import uoa
            if not uoa.run_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Unusual options study done.")
        elif job == "ivcdata":                          # S&P 500 IV rank history (Unusual Whales) for IV crush
            import ivcrush
            nxt = ivcrush.download(sub, p, prog, dl)
            if nxt is not None:
                event["params"] = nxt
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="S&P 500 IV rank history ready.")
        elif job == "ivcrun":                           # the IV crush backtest over the S&P 500
            import ivcrush
            r = ivcrush.run_job(sub, prog, dl)
            if not r:
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="IV crush backtest stopped." if r == "stopped" else "IV crush backtest done.")
        elif job == "ivcopt":                           # the IV crush optimizer
            import ivcrush
            if not ivcrush.opt_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="IV crush optimizer stopped.")
        elif job == "futdaily":                         # futures daily bars (Databento), back-adjusted
            import futdaily
            nxt = futdaily.download(sub, prog, dl, p.get("cont"))
            if nxt is not None:
                event["params"] = {**p, "cont": nxt}
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Futures daily bars downloaded.")
        elif job == "swingrun":                         # Turtle / Qullamaggie backtest over the universe
            import swing
            swing.run_job(sub, p["kind"], prog)
            set_status(sub, name, status="done", msg="Backtest done.")
        elif job == "swingopt":
            import swing
            if not swing.opt_job(sub, p["kind"], prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Optimizer: every setting on every symbol (train / test).")
        elif job == "etfopt":                           # the ETF pairs optimizer
            import etfpairs
            if not etfpairs.opt_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="ETF pairs optimizer: every setting tested (train / test).")
        elif job == "fundopt":                          # the earnings strategy optimizer
            import backtest
            if not backtest.opt_job(sub, prog, dl):
                _invoke(event)
                return {"continued": True}
            set_status(sub, name, status="done", msg="Optimizer: every setting of every leg tested (train / test).")
        elif job == "fundexport":                       # the study's downloads (review file + CSV)
            import fundamentals
            prog("Writing the export files…")
            fundamentals.build_exports(sub)
            set_status(sub, name, status="done", msg="Export files ready.")
        elif job == "fundstudy":                        # the earnings event study
            import fundamentals
            try:
                r = fundamentals.run_study(sub, p, prog, dl)
            except TimeoutError:                        # fundamentals and prices are cached as they come: go on in a new run
                if int(p.get("round") or 0) >= 40:
                    raise RuntimeError("The study ran out of time 40 times: fewer tickers or years.")
                _invoke({**event, "params": {**p, "round": int(p.get("round") or 0) + 1}})
                return {"continued": True}
            set_status(sub, name, status="done", msg=f"Event study: {r['n']} releases, {r['tickers']} tickers vs {r['bench']}.")
        elif job == "study":
            strategy.study(sub, p["id"], prog)
            set_status(sub, name, status="done", msg="Study finished.")
        elif job == "search":
            import search
            return search.job(sub, p["id"], event, _invoke)
        elif job == "optimize":
            if not strategy.optimize(sub, p["id"], prog, dl):
                _invoke(event)                         # out of time: the next settings in a new run
                return {"continued": True}
            set_status(sub, name, status="done", msg="Optimization finished.")
        elif job == "validate":
            strategy.validate(sub, p["id"])
            set_status(sub, name, status="done", msg="Validation finished.")
        elif job == "paper":
            n = strategy.paper_tick(sub)
            set_status(sub, name, status="done", msg=f"{n} paper strateg{'y' if n == 1 else 'ies'} updated.")
        else:
            raise ValueError(f"unknown job {job}")
    except Exception as e:
        import traceback
        traceback.print_exc()
        set_status(sub, name, status="error", msg=str(e)[:300])
    return {"ok": True}


def refresh(sub, footprint_today=True, ctx=None):
    """The latest candles, the footprint after the close, then the paper strategies; the outcome is recorded (JOB#refresh)
    so the pages can show when the candles were last updated and any error."""
    try:
        out = _refresh(sub, footprint_today, ctx)
        rng = {}
        try:
            rng = databento.dataset_range(databento.key(sub), "ohlcv-1m")
            databento.note_range(sub, rng)
        except Exception as e:
            print("range check failed", e)
        set_status(sub, "refresh", status="done" if out == "ok" else "skipped", msg=out,
                   last={s: futdata.last_bar_time(s) for s in futdata.SYMS}, avail=rng.get("end"), schemas=rng.get("schemas"))
        return out
    except Exception as e:
        set_status(sub, "refresh", status="error", msg=str(e)[:300], last={s: futdata.last_bar_time(s) for s in futdata.SYMS})
        raise


def _refresh(sub, footprint_today=True, ctx=None):
    st = databento.status(sub)
    if not st["connected"]:
        return "not connected"
    today = now_ny().strftime("%Y-%m-%d")
    if st["auto"]:
        for s in futdata.SYMS:
            last = futdata.last_bar_time(s)
            if not last:
                continue                               # nothing downloaded yet: the user starts with a backfill
            futdata.download_candles(sub, s, last[:10], today, None, _deadline(ctx))
    if st["autoFp"] and footprint_today and now_ny().strftime("%H:%M") >= "16:20" and date.fromisoformat(today).weekday() < 5:
        for s in futdata.SYMS:
            if futdata.last_bar_time(s):
                futdata.download_footprint(sub, s, today)
    strategy.paper_tick(sub)
    return "ok"


def market_open(t=None):
    """CME Globex for NQ / ES: Sunday 18:00 to Friday 17:00 ET, closed 17:00-18:00 each day."""
    t = t or now_ny()
    wd, hm = t.weekday(), t.strftime("%H:%M")
    if wd == 5 or (wd == 6 and hm < "18:00") or (wd == 4 and hm >= "17:00"):
        return False
    return not ("17:00" <= hm < "18:00")


ACTIVE_MIN = int(os.environ.get("ACTIVE_MIN", "30"))


def scheduled(ctx=None, live=False):
    """The 5-minute job (live) runs only while the app is in use (a journal or workspace page open in the last ACTIVE_MIN
    minutes); nothing is lost while away: paper strategies re-run from their start and the candles catch up at the next
    run. The after-close and weekend runs (a few a day) always run."""
    if live and not market_open():
        return {"skipped": "market closed"}
    out = {}
    for sub in db.owners():
        if live:
            try:
                idle = time.time() - db.last_seen(sub)
            except Exception:
                idle = 0
            if idle > ACTIVE_MIN * 60:
                out[sub] = f"skipped: app not used for {int(idle // 60)} min"
                continue
        try:
            out[sub] = refresh(sub, ctx=ctx)
        except Exception as e:
            print("refresh failed", sub, e)
            out[sub] = str(e)[:200]
        if live:                                       # market maker snapshots (Unusual Whales) during the stock session
            try:
                import uwhales
                uwhales.scheduled_snapshots(sub)
            except Exception as e:
                print("mm snapshot failed", sub, e)
    return out
