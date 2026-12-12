"""Swing -> Papers: research papers in, strategies and edges out.

1. A paper comes in as a PDF (uploaded in chunks), a link (arXiv / SSRN / any PDF or web page) or pasted text.
2. Claude reads it and returns: what it is (strategy / edge / other), time frame, markets, style, the edge (claim,
   mechanism, why it should persist), the paper's own numbers, and — when it can run on daily bars — a strategy spec
   in this module's rule language.
3. The spec is backtested here on FMP dividend-adjusted daily bars (2008 on). Out of sample = after the paper came out
   (the test that matters: published anomalies lose about a third of their return, McLean & Pontiff 2016).
4. Results are broken down by year, by market regime (SPY above / below its 200-day average, calm / normal / stressed
   volatility), weekday and month; then Claude compares the paper's claim with what the test shows and writes the
   verdict and the lesson. Every paper lands in the library, filed by kind / time frame / market / style.

Store: papers/{sub}/index (the library), papers/{sub}/p/{id} (the reading), papers/{sub}/r/{id} (the backtest),
papers/{sub}/src/{id}.{i} (the uploaded PDF in parts)."""
import base64
import json
import math
import re
import time
import urllib.error
import urllib.request
import uuid

import store
from util import BadRequest, NotFound, iso, now_ny

KINDS = ("strategy", "edge", "other")
TIMEFRAMES = ("intraday", "daily", "weekly", "monthly", "multi")
STYLES = ("momentum", "mean_reversion", "trend", "seasonality", "carry", "volatility", "value", "quality", "event", "flow",
          "pairs", "macro", "sentiment", "microstructure", "other")
MARKETS = ("us_equities", "etf", "index_futures", "commodities", "fx", "rates", "crypto", "options", "intl_equities")
VERDICTS = ("works", "decayed", "weak", "fails", "untested")
ETFS = ["SPY", "QQQ", "IWM", "DIA", "EFA", "EEM", "TLT", "IEF", "SHY", "LQD", "HYG", "GLD", "SLV", "USO", "DBC", "VNQ",
        "XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY"]
MAX_SRC = 32 * 1024 * 1024
ID = re.compile(r"^[a-f0-9]{10}$")
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"


def _k(sub, what):
    return f"papers/{sub}/{what}"


def _index(sub):
    return store.get_json(_k(sub, "index")) or []


def _save_index(sub, ix):
    store.put_json(_k(sub, "index"), ix)


def _upd(sub, pid, **kw):
    ix = _index(sub)
    for it in ix:
        if it["id"] == pid:
            it.update(kw)
    _save_index(sub, ix)


def _item(sub, pid):
    it = next((x for x in _index(sub) if x["id"] == pid), None)
    if not it:
        raise NotFound("No such paper.")
    return it


# ---------------------------------------------------------------- intake

def upload(sub, body):
    """One part of a PDF (base64), parts numbered from 0."""
    pid, i, data = str(body.get("id") or ""), int(body.get("i") or 0), body.get("data") or ""
    if not ID.match(pid) or not 0 <= i < 20:
        raise BadRequest("Bad upload id / part.")
    raw = base64.b64decode(data)
    if len(raw) > 6 * 1024 * 1024:
        raise BadRequest("Upload part too big.")
    store.put_raw(_k(sub, f"src/{pid}.{i}"), raw, "application/pdf")
    return {"ok": True}


def add(sub, body):
    """A new paper: {id + parts + name} uploaded, {url} or {text}. Queues the reading."""
    url, text, name = (body.get("url") or "").strip(), (body.get("text") or "").strip(), (body.get("name") or "").strip()[:200]
    pid = str(body.get("id") or "")
    if pid:
        if not ID.match(pid):
            raise BadRequest("Bad id.")
        src = {"type": "pdf", "parts": max(1, min(20, int(body.get("parts") or 1))), "name": name}
    elif url:
        if not re.match(r"^https?://", url):
            raise BadRequest("The link must start with http(s)://")
        pid, src = uuid.uuid4().hex[:10], {"type": "url", "url": url[:1000]}
    elif text:
        if len(text) < 200:
            raise BadRequest("Paste more of the paper (the abstract at least).")
        pid, src = uuid.uuid4().hex[:10], {"type": "text", "name": name}
        store.put_json(_k(sub, f"txt/{pid}"), {"text": text[:400000]})
    else:
        raise BadRequest("Give a PDF, a link or the text.")
    model = body.get("model") if body.get("model") in __import__("claudeapi").MODELS else "claude-sonnet-5-5"
    ix = [x for x in _index(sub) if x["id"] != pid]
    ix.insert(0, {"id": pid, "title": name or src.get("url") or "Pasted text", "status": "queued", "msg": "Waiting…", "src": src,
                  "model": model, "addedAt": iso(now_ny())})
    _save_index(sub, ix)
    return start(sub)


def start(sub):
    import jobs
    return jobs.start(sub, "papers", "papersrun", {})


def rerun(sub, pid, spec=None, verdict_only=False):
    it = _item(sub, pid)
    p = store.get_json(_k(sub, f"p/{pid}"))
    if not p:
        raise BadRequest("Read the paper first.")
    if spec is not None:
        if not isinstance(spec, dict):
            raise BadRequest("The spec must be a JSON object.")
        check_spec(spec)
        p["spec"], p["testable"] = spec, True
        p.setdefault("specHistory", []).append({"at": iso(now_ny()), "spec": spec})
        store.put_json(_k(sub, f"p/{pid}"), p)
    _upd(sub, pid, status="verdict" if verdict_only else "rerun", msg="Waiting…")
    return start(sub)


def reread(sub, pid):
    _item(sub, pid)
    _upd(sub, pid, status="queued", msg="Waiting…")
    return start(sub)


def delete(sub, pid):
    it = _item(sub, pid)
    _save_index(sub, [x for x in _index(sub) if x["id"] != pid])
    for k in (f"p/{pid}", f"r/{pid}", f"txt/{pid}"):
        try:
            store.delete(_k(sub, k))
        except Exception:
            pass
    return view(sub)


def note(sub, pid, text):
    _item(sub, pid)
    _upd(sub, pid, note=str(text or "")[:4000])
    return {"ok": True}


def view(sub):
    import claudeapi
    import jobs
    return {"items": _index(sub), "job": jobs.status(sub, "papers"), "claude": claudeapi.status(sub), "synth": store.get_json(_k(sub, "synth")),
            "lists": {"kinds": KINDS, "timeframes": TIMEFRAMES, "styles": STYLES, "markets": MARKETS, "verdicts": VERDICTS}}


def detail(sub, pid):
    it = _item(sub, pid)
    return {"item": it, "paper": store.get_json(_k(sub, f"p/{pid}")), "res": store.get_json(_k(sub, f"r/{pid}"))}


# ---------------------------------------------------------------- fetching a link

def _http(url, timeout=60):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/pdf,text/html;q=0.9,*/*;q=0.8",
                                               "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(MAX_SRC + 1), (r.headers.get("Content-Type") or "").lower(), r.geturl()


def _html_text(raw):
    t = raw.decode("utf-8", "replace")
    t = re.sub(r"(?is)<(script|style|noscript)[^>]*>.*?</\1>", " ", t)
    t = re.sub(r"(?s)<[^>]+>", " ", t)
    t = re.sub(r"&nbsp;", " ", t)
    t = re.sub(r"&amp;", "&", t)
    return re.sub(r"\s+", " ", t).strip()


def candidates(url):
    """The links to try for a paper page, best first: arXiv abs -> pdf; SSRN abstract -> its PDF delivery."""
    out = []
    m = re.search(r"arxiv\.org/(?:abs|pdf)/([0-9]+\.[0-9]+(?:v\d+)?)", url)
    if m:
        out.append(f"https://arxiv.org/pdf/{m.group(1)}")
    m = re.search(r"ssrn\.com/.*?(?:abstract(?:_id)?=|abstract=|/)(\d{5,8})", url) or re.search(r"ssrn\.com/abstract=(\d+)", url)
    if m and "ssrn" in url:
        a = m.group(1)
        out += [f"https://papers.ssrn.com/sol3/Delivery.cfm?abstractid={a}&type=2",
                f"https://papers.ssrn.com/sol3/Delivery.cfm/SSRN_ID{a}.pdf?abstractid={a}&mirid=1",
                f"https://papers.ssrn.com/sol3/papers.cfm?abstract_id={a}"]
    out.append(url)
    return list(dict.fromkeys(out))


def fetch(url):
    """('pdf', bytes) or ('text', str) for a link; a clear error when the site blocks servers (SSRN mostly does)."""
    errs, page_text = [], None
    for u in candidates(url):
        try:
            raw, ct, final = _http(u)
        except urllib.error.HTTPError as e:
            errs.append(f"{u.split('/')[2]}: {e.code}")
            continue
        except Exception as e:
            errs.append(f"{u.split('/')[2]}: {str(e)[:80]}")
            continue
        if len(raw) > MAX_SRC:
            raise BadRequest("The file is over 32 MB.")
        if raw[:5] == b"%PDF-" or "pdf" in ct:
            return "pdf", raw
        txt = _html_text(raw)
        if re.search(r"just a moment|cf-chl|attention required|enable javascript and cookies", txt[:3000], re.I):
            errs.append(f"{u.split('/')[2]}: blocked (Cloudflare check)")
            continue
        if page_text is None and len(txt) > 1500:
            page_text = txt
    if page_text:
        return "text", page_text[:400000]
    ssrn = "ssrn.com" in url
    raise BadRequest(("SSRN blocks downloads from servers (Cloudflare). Open the paper on SSRN, press Download This Paper, "
                      "then drop the PDF here. " if ssrn else "The link couldn't be downloaded. ") + "(" + "; ".join(errs)[:300] + ")")


def _source(sub, it):
    """The Claude content block(s) for the paper."""
    s = it["src"]
    if s["type"] == "pdf":
        raw = b"".join(store.get_raw(_k(sub, f"src/{it['id']}.{i}")) or b"" for i in range(s["parts"]))
        if raw[:5] != b"%PDF-":
            raise BadRequest("The upload isn't a PDF (or a part is missing). Upload it again.")
        return [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(raw).decode()}}]
    if s["type"] == "text":
        t = (store.get_json(_k(sub, f"txt/{it['id']}")) or {}).get("text") or ""
        return [{"type": "text", "text": "THE PAPER (pasted text):\n\n" + t}]
    kind, data = fetch(s["url"])
    if kind == "pdf":
        n = (len(data) + 5 * 1024 * 1024 - 1) // (5 * 1024 * 1024)
        for i in range(n):                                  # keep it: re-reading won't need the site again
            store.put_raw(_k(sub, f"src/{it['id']}.{i}"), data[i * 5 * 1024 * 1024:(i + 1) * 5 * 1024 * 1024], "application/pdf")
        it["src"] = {"type": "pdf", "parts": n, "name": s["url"], "url": s["url"]}
        _upd(sub, it["id"], src=it["src"])
        return [{"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(data).decode()}}]
    store.put_json(_k(sub, f"txt/{it['id']}"), {"text": data})
    it["src"] = {"type": "text", "name": s["url"], "url": s["url"]}
    _upd(sub, it["id"], src=it["src"])
    return [{"type": "text", "text": f"THE PAPER (web page text from {s['url']}):\n\n" + data}]


# ---------------------------------------------------------------- reading (Claude)

SPEC_DOC = """STRATEGY SPEC (JSON) — runs on DAILY bars (dividend-adjusted, US listed, 2008 to today), or for mode "intraday" on
5-MINUTE bars (regular hours, split-adjusted, 2016 to today). Fields:
{
 "mode": "signal" | "rotation" | "intraday",
 "universe": {"type": "list", "symbols": ["SPY", ...]}   (up to 40 tickers; FMP symbols, indexes like "^VIX" allowed only inside "sym" refs)
           | {"type": "nasdaq100"} | {"type": "sp500"}    (point-in-time members, delisted names included)
           | {"type": "etfs"}                              (25 liquid ETFs: SPY QQQ IWM DIA EFA EEM TLT IEF SHY LQD HYG GLD SLV USO DBC VNQ + 9 sector SPDRs),
 "side": "long" | "short",
 "from": "YYYY-MM-DD" (>= 2008-01-01), "cost_bps": 5 (per side), "benchmark": "SPY", "clean_data": true (repair bad prints and unadjusted splits),
 -- mode "signal" (per symbol, one position per symbol at a time):
 "entry": COND, "exit": COND or null, "fill": "close" (trade at the signal bar's close) | "next_open",
 "max_hold": bars (0 = none), "stop_pct": % (0 = none), "target_pct": % (0 = none), "max_positions": portfolio slots (equal weight 1/slots),
 -- mode "rotation" (cross-sectional; hold the top N by score, rebalance on a calendar):
 "rotation": {"score": EXPR, "pick": "top" | "bottom", "n": 10, "rebalance": "month" | "week" | "day", "filter": COND or null},
 -- mode "intraday" (opening-range day trades, flat by exit_time; from >= 2016-01-01; universe list / nasdaq100 / sp500 / etfs):
 "intraday": {"range_min": 5|10|15|30|60 (opening range minutes), "direction": "candle" (the range candle's direction; doji = no trade) | "both" | "long" | "short",
   "entry": "stop" (stop order at the range high for longs / low for shorts) | "close" (at the range's last close),
   "stop": {"type": "atr", "mult": 0.1, "n": 14} | {"type": "range"} | {"type": "pct", "pct": 1}, "target_r": 0 (0 = none),
   "exit_time": "16:00", "last_entry": "15:55",
   "rvol_min": 1.0 (opening-range volume / its average over rvol_n days), "rvol_n": 14, "top_n": 20 (per day, ranked by that relative volume),
   "min_price": 5, "min_atr": 0.5 ($, 14-day), "min_avg_vol": 1000000 (14-day shares), "risk_pct": 1 (% of equity risked a trade), "max_lev": 4,
   "filter": COND on daily bars, checked on yesterday's values, or null}
}
EXPR (a number series): a number | "open" | "high" | "low" | "close" | "volume"
 | {"f": NAME, ...args, "of": EXPR (default "close"), "shift": k (value k bars ago), "sym": "SPY" (evaluate on another ticker, aligned by date)}
   another ticker's price: {"f": "close", "sym": "SPY"} (a bare "close" is always the traded symbol's own)
 | {"op": "+"|"-"|"*"|"/"|"max"|"min", "a": EXPR, "b": EXPR}
 NAME (args): sma(n) ema(n) rsi(n) atr(n) stdev(n) zscore(n) roc(n) = x/x[n]-1  highest(n) lowest(n)  pct_rank(n) (0..1 of x among its last n)
   vol(n) annualised stdev of daily returns  ibs = (close-low)/(high-low)  gap = open/prev close-1  range_pct = (high-low)/close
   dow (0 = Monday .. 4)  month (1..12)  dom (trading day of the month, 1 = first)  dom_end (trading days left in the month, 0 = last day)
   up_streak / down_streak (closes up / down in a row)  days_since_high(n)  bb_up(n,k) bb_lo(n,k)  dist_ma(n) = close/sma(n)-1
   (roc / sma / stdev / highest / lowest / pct_rank / zscore / ema use "of"; highest defaults to "high", lowest to "low")
COND: {"a": EXPR, "cmp": "<"|"<="|">"|">="|"=="|"crosses_above"|"crosses_below", "b": EXPR} | {"all": [COND...]} | {"any": [COND...]} | {"not": COND}
Example (Connors RSI2 on SPY): {"mode":"signal","universe":{"type":"list","symbols":["SPY"]},"side":"long","from":"2008-01-01","cost_bps":2,
 "entry":{"all":[{"a":{"f":"rsi","n":2},"cmp":"<","b":10},{"a":"close","cmp":">","b":{"f":"sma","n":200}}]},
 "exit":{"a":"close","cmp":">","b":{"f":"sma","n":5}},"fill":"close","max_hold":10,"stop_pct":0,"target_pct":0,"max_positions":1}
Example (5-minute ORB on stocks in play): {"mode":"intraday","universe":{"type":"nasdaq100"},"side":"long","from":"2016-01-01","cost_bps":1,
 "intraday":{"range_min":5,"direction":"candle","entry":"stop","stop":{"type":"atr","mult":0.1,"n":14},"target_r":0,"exit_time":"16:00","last_entry":"15:55",
 "rvol_min":1.0,"rvol_n":14,"top_n":20,"min_price":5,"min_atr":0.5,"min_avg_vol":1000000,"risk_pct":1,"max_lev":4,"filter":null}}
Example (12-1 month momentum, top 10 Nasdaq-100 monthly): {"mode":"rotation","universe":{"type":"nasdaq100"},"side":"long","from":"2008-01-01","cost_bps":5,
 "rotation":{"score":{"op":"-","a":{"f":"roc","n":252},"b":{"f":"roc","n":21}},"pick":"top","n":10,"rebalance":"month",
 "filter":{"a":{"f":"close","sym":"SPY"},"cmp":">","b":{"f":"sma","n":200,"sym":"SPY"}}}}"""

READ_SYS = "You are a quantitative trading researcher. You read papers skeptically and turn them into precise, testable rules. Answer with one JSON object only."

READ_PROMPT = """Read this research paper and return ONE JSON object:
{
 "title": str, "authors": str, "year": int or null (first public version), "venue": str or null,
 "kind": "strategy" (it gives tradeable rules) | "edge" (an effect / anomaly / predictor, no full strategy) | "other" (no trading edge: theory, survey…),
 "summary": "3-5 sentences, plain English",
 "timeframe": one of %s (the holding period of the trades),
 "holding": "typical holding period, e.g. '1-5 days', '1 month'",
 "markets": subset of %s,
 "style": one of %s,
 "edge": {"claim": "the effect in one sentence", "mechanism": "why it exists (risk premium, behavioural, structural / flows, microstructure…)",
          "persistence": "why it might last or be arbitraged away", "conditions": "when it is strongest / weakest per the paper",
          "evidence": "the key numbers the paper reports", "sample": "data, universe and period"},
 "rules": ["the trading rules in plain English, numbered order, precise (lookbacks, thresholds, timing, sizing)"],
 "paper_stats": {"cagr": number or null, "sharpe": number or null, "win": 0-1 or null, "avg_trade": fraction or null, "mdd": negative fraction or null, "alpha": annual fraction or null},
 "caveats": ["data snooping, costs, capacity, survivorship, short sample, look-ahead… — what a skeptic should worry about"],
 "testable": true/false — can it be tested with the spec below (daily US bars 2008+, or 5-minute US bars 2016+ for opening-range day trades)? Be pragmatic: approximate (ETF for a futures market, an index proxy) and say so in "approx",
 "untestable_reason": str or null, "approx": "how the spec departs from the paper" or null,
 "spec": the spec (if testable; for an "edge" paper write the simplest strategy that would capture the edge), else null,
 "variants": [up to 3 alternative specs worth testing (other parameters / universes), each {"name": str, "spec": {...}}]
}
%s

Return the JSON object only.""" % (list(TIMEFRAMES), list(MARKETS), list(STYLES), SPEC_DOC)


def read(sub, it):
    import claudeapi
    k = claudeapi.key(sub)
    content = _source(sub, it) + [{"type": "text", "text": READ_PROMPT}]
    p = claudeapi.as_json(claudeapi.ask(k, it.get("model"), content, system=READ_SYS, max_tokens=16000))
    p["kind"] = p.get("kind") if p.get("kind") in KINDS else "other"
    p["timeframe"] = p.get("timeframe") if p.get("timeframe") in TIMEFRAMES else "multi"
    p["style"] = p.get("style") if p.get("style") in STYLES else "other"
    p["markets"] = [m for m in p.get("markets") or [] if m in MARKETS]
    if p.get("spec"):
        try:
            check_spec(p["spec"])
        except BadRequest as e:
            p["specError"], p["testable"] = str(e), False
    else:
        p["testable"] = False
    p["readAt"] = iso(now_ny())
    store.put_json(_k(sub, f"p/{it['id']}"), p)
    return p


VERDICT_PROMPT = """You read a trading paper and we backtested it. Compare the paper's claim with what the test shows and extract the real edge.
THE PAPER (our reading): %s
OUR BACKTEST (daily or 5-minute bars, costs included; "post" = after the paper's year, i.e. truly out of sample; intraday runs add "R": R per trade by relative volume, entry time, side, year): %s
Return ONE JSON object:
{"verdict": one of %s ("works": holds after publication, beats the benchmark risk-adjusted; "decayed": worked before publication, much weaker after;
  "weak": positive but not worth trading after costs / vs buy-and-hold; "fails": no edge; "untested": could not test),
 "score": 0-100 (confidence the edge is real and tradeable today),
 "edge_found": "the edge as it actually shows in our data, one or two sentences, with numbers",
 "works_when": "regimes / years / conditions where it works (from the breakdowns)", "fails_when": "where it fails",
 "vs_paper": "how our numbers compare with the paper's and the likely reasons",
 "lesson": "the one transferable lesson for a discretionary / systematic swing trader",
 "use_it": "how to use it now: as a stand-alone system, a filter for other setups, a regime overlay, or not at all",
 "next_tests": ["up to 3 concrete follow-up tests"]}
JSON only."""


def verdict(sub, it, p, res):
    import claudeapi
    k = claudeapi.key(sub)
    slim = {kk: p.get(kk) for kk in ("title", "year", "kind", "timeframe", "style", "markets", "edge", "rules", "paper_stats", "caveats", "approx")}
    r = None
    if res and not res.get("error"):
        r = {kk: res.get(kk) for kk in ("spec", "universeN", "port", "bench", "trades", "years", "regimes", "weekday", "month", "variants", "split", "R", "dataFrom")}
        o = res.get("outliers") or {}
        r["outliers"] = {"glitches": (o.get("glitches") or [])[:20], "days": (o.get("days") or [])[:3]}
        r["years"] = [{kk: y.get(kk) for kk in ("year", "ret", "bench", "n")} for y in r.get("years") or []]
    else:
        r = {"untested": (res or {}).get("error") or p.get("untestable_reason") or "no spec"}
    v = claudeapi.as_json(claudeapi.ask(k, it.get("model"), VERDICT_PROMPT % (json.dumps(slim)[:20000], json.dumps(r, default=str)[:30000], list(VERDICTS)),
                                        system=READ_SYS, max_tokens=6000))
    v["verdict"] = v.get("verdict") if v.get("verdict") in VERDICTS else "untested"
    try:
        v["score"] = max(0, min(100, int(v.get("score") or 0)))
    except (TypeError, ValueError):
        v["score"] = 0
    v["at"] = iso(now_ny())
    p["verdict"] = v
    store.put_json(_k(sub, f"p/{it['id']}"), p)
    return v


SYNTH_PROMPT = """These are all the research papers we have read and tested (our backtests, after costs; "post" = Sharpe after the paper came out,
"benchPost" = the benchmark's over the same years). Build the trader's playbook from them: what has actually held up, what hasn't, and the
lessons that repeat across papers. Be concrete and cite papers by their id. Don't repeat a paper's own claim unless our test backs it.
PAPERS: %s
Return ONE JSON object:
{"headline": "2-3 sentences: the state of the evidence so far",
 "principles": [{"rule": "a transferable rule", "why": "the evidence", "papers": ["id", ...], "confidence": "high" | "medium" | "low"}],
 "by_style": [{"style": str, "works": "what holds up", "fails": "what doesn't", "papers": ["id", ...]}],
 "by_timeframe": [{"timeframe": str, "summary": str}],
 "regimes": "what the regime breakdowns say across papers (trend / volatility)",
 "filters": ["edges usable as filters or overlays for discretionary swing trades, each with its paper ids"],
 "red_flags": ["patterns that signalled an overfit or decayed paper"],
 "gaps": ["what we haven't tested yet that would most change the picture"],
 "next_papers": ["kinds of papers / topics to look for next"]}
JSON only."""


def synth(sub, model=None):
    import claudeapi
    done = [x for x in _index(sub) if x.get("status") == "done"]
    if not done:
        return None
    rows = [{"id": x["id"], "title": x.get("title"), "year": x.get("year"), "kind": x.get("kind"), "timeframe": x.get("timeframe"), "style": x.get("style"),
             "markets": x.get("markets"), "verdict": x.get("verdict"), "score": x.get("score"), "claim": x.get("claim"), "edge": x.get("edge"),
             "lesson": x.get("lesson"), "use": x.get("use"), "test": x.get("t"), "note": (x.get("note") or "")[:300]} for x in done]
    for r in rows:                                          # the verdict's regime lines
        p = store.get_json(_k(sub, f"p/{r['id']}")) or {}
        v = p.get("verdict") or {}
        r["works_when"], r["fails_when"] = (v.get("works_when") or "")[:300], (v.get("fails_when") or "")[:300]
    out = claudeapi.as_json(claudeapi.ask(claudeapi.key(sub), model or "claude-sonnet-5-5", SYNTH_PROMPT % json.dumps(rows, default=str)[:150000],
                                          system=READ_SYS, max_tokens=20000))
    out.update(at=iso(now_ny()), n=len(done), ids=[x["id"] for x in done])
    store.put_json(_k(sub, "synth"), out)
    return out


def synth_start(sub):
    store.put_json(_k(sub, "synthreq"), {"at": iso(now_ny())})
    return start(sub)


def _synth_due(sub):
    done = [x for x in _index(sub) if x.get("status") == "done"]
    if not done:
        return False
    cur = store.get_json(_k(sub, "synth")) or {}
    if store.get_json(_k(sub, "synthreq")):
        return True
    return set(cur.get("ids") or []) != {x["id"] for x in done} or max(x.get("doneAt") or "" for x in done) > cur.get("at", "")


# ---------------------------------------------------------------- the rule language

FNS = {"sma", "ema", "rsi", "atr", "stdev", "zscore", "roc", "highest", "lowest", "pct_rank", "vol", "ibs", "gap", "range_pct", "dow", "month",
       "dom", "dom_end", "up_streak", "down_streak", "days_since_high", "bb_up", "bb_lo", "dist_ma", "open", "high", "low", "close", "volume"}
FIELDS = {"open", "high", "low", "close", "volume"}
CMPS = {"<", "<=", ">", ">=", "==", "crosses_above", "crosses_below"}
OPS = {"+", "-", "*", "/", "max", "min"}


def _check_expr(e, depth=0):
    if depth > 12:
        raise BadRequest("Spec: expression too deep.")
    if isinstance(e, bool):
        raise BadRequest("Spec: true / false isn't a number.")
    if isinstance(e, (int, float)):
        return
    if isinstance(e, str):
        if e not in FIELDS:
            raise BadRequest(f"Spec: unknown field '{e}'.")
        return
    if not isinstance(e, dict):
        raise BadRequest("Spec: bad expression " + json.dumps(e)[:80])
    if "op" in e:
        if e["op"] not in OPS:
            raise BadRequest(f"Spec: unknown op '{e['op']}'.")
        _check_expr(e.get("a"), depth + 1)
        _check_expr(e.get("b"), depth + 1)
    elif "f" in e:
        if e["f"] not in FNS:
            raise BadRequest(f"Spec: unknown function '{e['f']}'.")
        n = e.get("n", 1)
        if not isinstance(n, (int, float)) or not 1 <= n <= 1000:
            raise BadRequest(f"Spec: {e['f']} n must be 1-1000.")
        if "of" in e:
            _check_expr(e["of"], depth + 1)
    else:
        raise BadRequest("Spec: an expression needs 'f' or 'op': " + json.dumps(e)[:80])
    if "shift" in e and not (isinstance(e["shift"], int) and 0 <= e["shift"] <= 500):
        raise BadRequest("Spec: shift must be 0-500.")
    if "sym" in e and not (isinstance(e["sym"], str) and re.match(r"^\^?[A-Z0-9.\-]{1,10}$", e["sym"])):
        raise BadRequest("Spec: bad sym.")


def _check_cond(c, depth=0):
    if c is None or depth > 12:
        raise BadRequest("Spec: missing condition.")
    if not isinstance(c, dict):
        raise BadRequest("Spec: bad condition " + json.dumps(c)[:80])
    if "all" in c or "any" in c:
        xs = c.get("all", c.get("any"))
        if not isinstance(xs, list) or not xs:
            raise BadRequest("Spec: all / any need a list.")
        for x in xs:
            _check_cond(x, depth + 1)
    elif "not" in c:
        _check_cond(c["not"], depth + 1)
    else:
        if c.get("cmp") not in CMPS:
            raise BadRequest(f"Spec: unknown comparison '{c.get('cmp')}'.")
        _check_expr(c.get("a"))
        _check_expr(c.get("b"))


def check_spec(s):
    if s.get("mode") not in ("signal", "rotation", "intraday"):
        raise BadRequest("Spec: mode must be signal, rotation or intraday.")
    u = s.get("universe") or {}
    if u.get("type") not in ("list", "nasdaq100", "sp500", "etfs"):
        raise BadRequest("Spec: universe.type must be list / nasdaq100 / sp500 / etfs.")
    if u["type"] == "list":
        syms = u.get("symbols") or []
        if not syms or len(syms) > 40 or not all(isinstance(x, str) and re.match(r"^[A-Z0-9.\-]{1,10}$", x) for x in syms):
            raise BadRequest("Spec: 1-40 symbols (US tickers).")
    if s.get("side", "long") not in ("long", "short"):
        raise BadRequest("Spec: side is long or short.")
    if s["mode"] == "intraday":
        import papers_intra
        i = papers_intra.clean(s.get("intraday"))
        if i["filter"] is not None:
            _check_cond(i["filter"])
    elif s["mode"] == "signal":
        _check_cond(s.get("entry"))
        if s.get("exit") is not None:
            _check_cond(s["exit"])
        if not (s.get("exit") or s.get("max_hold") or s.get("stop_pct") or s.get("target_pct")):
            raise BadRequest("Spec: a signal strategy needs an exit (rule, max_hold, stop or target).")
    else:
        r = s.get("rotation") or {}
        _check_expr(r.get("score"))
        if r.get("filter") is not None:
            _check_cond(r["filter"])
        if r.get("rebalance", "month") not in ("month", "week", "day"):
            raise BadRequest("Spec: rebalance is month / week / day.")
    return True


class Ser:
    """One symbol's daily bars and its computed series."""

    def __init__(self, sym, b):
        self.sym, self.b = sym, b
        self.d = [x[0] for x in b]
        self.o, self.h, self.l, self.c, self.v = ([x[i] for x in b] for i in range(1, 6))
        self.n = len(b)
        self.idx = {d: i for i, d in enumerate(self.d)}
        self.memo = {}


def _shift(a, k):
    return [None] * k + a[:len(a) - k] if k else a


def _roll(a, n, fn):
    out = [None] * len(a)
    for i in range(n - 1, len(a)):
        w = a[i - n + 1:i + 1]
        if None not in w:
            out[i] = fn(w)
    return out


def _sma(a, n):
    out, s, cnt = [None] * len(a), 0.0, 0
    for i, x in enumerate(a):
        if x is None:
            s, cnt = 0.0, 0
            continue
        s += x
        cnt += 1
        if cnt > n:
            s -= a[i - n]
            cnt = n
        if cnt == n:
            out[i] = s / n
    return out


def _ema(a, n):
    out, e, k = [None] * len(a), None, 2 / (n + 1)
    for i, x in enumerate(a):
        if x is None:
            continue
        e = x if e is None else e + k * (x - e)
        out[i] = e
    return out


def _std(a, n):
    """Rolling sample stdev (running sums; a None restarts the window)."""
    out, s1, s2, cnt = [None] * len(a), 0.0, 0.0, 0
    for i, x in enumerate(a):
        if x is None:
            s1 = s2 = 0.0
            cnt = 0
            continue
        s1 += x
        s2 += x * x
        cnt += 1
        if cnt > n:
            y = a[i - n]
            s1 -= y
            s2 -= y * y
            cnt = n
        if cnt == n and n > 1:
            out[i] = math.sqrt(max(0.0, (s2 - s1 * s1 / n) / (n - 1)))
    return out


def _ext(a, n, hi):
    """Rolling max / min (monotonic deque)."""
    from collections import deque
    out, q, start = [None] * len(a), deque(), 0
    for i, x in enumerate(a):
        if x is None:
            q.clear()
            start = i + 1
            continue
        while q and ((a[q[-1]] <= x) if hi else (a[q[-1]] >= x)):
            q.pop()
        q.append(i)
        if q[0] <= i - n:
            q.popleft()
        if i - start + 1 >= n:
            out[i] = a[q[0]]
    return out


def _rsi(c, n):
    import trsi
    return trsi.rsi(c, n)


def _num(v):
    return None if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))) else v


def ev(e, s, data):
    """An expression -> a list (one value per bar of s; None = not available)."""
    if isinstance(e, (int, float)):
        return [float(e)] * s.n
    if isinstance(e, str):
        return {"open": s.o, "high": s.h, "low": s.l, "close": s.c, "volume": s.v}[e]
    key = json.dumps(e, sort_keys=True)
    if key in s.memo:
        return s.memo[key]
    if e.get("sym") and e["sym"] != s.sym:
        o = data.get(e["sym"])
        inner = {k: v for k, v in e.items() if k != "sym"}
        if not o:
            out = [None] * s.n
        else:
            src, out, j = ev(inner, o, data), [None] * s.n, -1
            for i, d in enumerate(s.d):                    # the other ticker's latest value on or before the day
                while j + 1 < o.n and o.d[j + 1] <= d:
                    j += 1
                out[i] = src[j] if j >= 0 else None
        s.memo[key] = out
        return out
    if "op" in e:
        a, b, op = ev(e["a"], s, data), ev(e["b"], s, data), e["op"]
        out = []
        for x, y in zip(a, b):
            if x is None or y is None:
                out.append(None)
            elif op == "+":
                out.append(x + y)
            elif op == "-":
                out.append(x - y)
            elif op == "*":
                out.append(x * y)
            elif op == "/":
                out.append(x / y if y else None)
            elif op == "max":
                out.append(max(x, y))
            else:
                out.append(min(x, y))
    else:
        f, n = e["f"], int(e.get("n", 1))
        x = ev(e.get("of", "close"), s, data) if f not in ("highest", "lowest") or "of" in e else (s.h if f == "highest" else s.l)
        if f in FIELDS:
            out = {"open": s.o, "high": s.h, "low": s.l, "close": s.c, "volume": s.v}[f]
        elif f == "sma":
            out = _sma(x, n)
        elif f == "ema":
            out = _ema(x, n)
        elif f == "rsi":
            out = _rsi(x, n) if None not in x else [None] * s.n
        elif f == "stdev":
            out = _std(x, n)
        elif f == "zscore":
            m, sd = _sma(x, n), _std(x, n)
            out = [(v - a) / b if None not in (v, a, b) and b else None for v, a, b in zip(x, m, sd)]
        elif f == "roc":
            p = _shift(x, n)
            out = [v / q - 1 if v is not None and q else None for v, q in zip(x, p)]
        elif f == "highest":
            out = _ext(x, n, True)
        elif f == "lowest":
            out = _ext(x, n, False)
        elif f == "pct_rank":
            out = _roll(x, n, lambda w: sum(1 for q in w[:-1] if q <= w[-1]) / max(1, len(w) - 1))
        elif f == "vol":
            r = [None] + [s.c[i] / s.c[i - 1] - 1 for i in range(1, s.n)]
            out = [v * math.sqrt(252) if v is not None else None for v in _std(r, n)]
        elif f == "atr":
            tr = [s.h[0] - s.l[0]] + [max(s.h[i] - s.l[i], abs(s.h[i] - s.c[i - 1]), abs(s.l[i] - s.c[i - 1])) for i in range(1, s.n)]
            out, a = [None] * s.n, None
            for i, t in enumerate(tr):                     # Wilder
                if i == n - 1:
                    a = sum(tr[:n]) / n
                elif i >= n:
                    a = (a * (n - 1) + t) / n
                out[i] = a
        elif f == "ibs":
            out = [(c - l) / (h - l) if h > l else 0.5 for c, h, l in zip(s.c, s.h, s.l)]
        elif f == "gap":
            out = [None] + [s.o[i] / s.c[i - 1] - 1 for i in range(1, s.n)]
        elif f == "range_pct":
            out = [(h - l) / c for h, l, c in zip(s.h, s.l, s.c)]
        elif f == "dow":
            import datetime
            out = [float(datetime.date.fromisoformat(d).weekday()) for d in s.d]
        elif f == "month":
            out = [float(d[5:7]) for d in s.d]
        elif f in ("dom", "dom_end"):
            out, i = [None] * s.n, 0
            while i < s.n:
                j = i
                while j + 1 < s.n and s.d[j + 1][:7] == s.d[i][:7]:
                    j += 1
                for q in range(i, j + 1):
                    out[q] = float(q - i + 1) if f == "dom" else float(j - q)
                i = j + 1
        elif f in ("up_streak", "down_streak"):
            out, k = [0.0] * s.n, 0
            for i in range(1, s.n):
                up = s.c[i] > s.c[i - 1] if f == "up_streak" else s.c[i] < s.c[i - 1]
                k = k + 1 if up else 0
                out[i] = float(k)
        elif f == "days_since_high":
            out = [None] * s.n
            for i in range(n - 1, s.n):
                w = s.h[i - n + 1:i + 1]
                out[i] = float(n - 1 - w.index(max(w)))
        elif f in ("bb_up", "bb_lo"):
            k = float(e.get("k", 2))
            m, sd = _sma(x, n), _std(x, n)
            out = [a + (k if f == "bb_up" else -k) * b if a is not None and b is not None else None for a, b in zip(m, sd)]
        elif f == "dist_ma":
            m = _sma(x, n)
            out = [v / a - 1 if v is not None and a else None for v, a in zip(x, m)]
        else:
            out = [None] * s.n
    out = [_num(v) for v in out]
    if e.get("shift"):
        out = _shift(out, int(e["shift"]))
    s.memo[key] = out
    return out


def cond(c, s, data):
    """A condition -> a list of bools."""
    if "all" in c:
        xs = [cond(x, s, data) for x in c["all"]]
        return [all(v) for v in zip(*xs)]
    if "any" in c:
        xs = [cond(x, s, data) for x in c["any"]]
        return [any(v) for v in zip(*xs)]
    if "not" in c:
        return [not v for v in cond(c["not"], s, data)]
    a, b, op = ev(c["a"], s, data), ev(c["b"], s, data), c["cmp"]
    out = [False] * s.n
    for i in range(s.n):
        x, y = a[i], b[i]
        if x is None or y is None:
            continue
        if op == "<":
            out[i] = x < y
        elif op == "<=":
            out[i] = x <= y
        elif op == ">":
            out[i] = x > y
        elif op == ">=":
            out[i] = x >= y
        elif op == "==":
            out[i] = abs(x - y) < 1e-9
        elif i > 0 and a[i - 1] is not None and b[i - 1] is not None:
            out[i] = (x > y and a[i - 1] <= b[i - 1]) if op == "crosses_above" else (x < y and a[i - 1] >= b[i - 1])
    return out


def _refs(o, acc):
    if isinstance(o, dict):
        if isinstance(o.get("sym"), str):
            acc.add(o["sym"])
        for v in o.values():
            _refs(v, acc)
    elif isinstance(o, list):
        for v in o:
            _refs(v, acc)
    return acc


# ---------------------------------------------------------------- backtests

def sig_trades(s, spec, data, ok):
    """Signal mode on one symbol. Each trade carries its price path [(date, price)] for the daily portfolio."""
    en = cond(spec["entry"], s, data)
    ex = cond(spec["exit"], s, data) if spec.get("exit") else [False] * s.n
    short = spec.get("side") == "short"
    nxt = spec.get("fill") == "next_open"
    mh, sp, tp = int(spec.get("max_hold") or 0), float(spec.get("stop_pct") or 0) / 100, float(spec.get("target_pct") or 0) / 100
    frm = spec.get("from") or "2008-01-01"
    out, i = [], 0
    while i < s.n:
        if not en[i] or s.d[i] < frm or not ok(s.d[i]) or (nxt and i + 1 >= s.n):
            i += 1
            continue
        e = i + 1 if nxt else i
        px = s.o[e] if nxt else s.c[e]
        stop = px * (1 + sp if short else 1 - sp) if sp else None
        tgt = px * (1 - tp if short else 1 + tp) if tp else None
        path, x, xp, why = [(None, px)], None, None, "open"
        j = e if nxt else e + 1
        while j < s.n:
            lo, hi = s.l[j], s.h[j]
            if stop and ((not short and lo <= stop) or (short and hi >= stop)):
                x, why = j, "stop"
                xp = stop if j == e else (min(s.o[j], stop) if not short else max(s.o[j], stop))
                break
            if tgt and ((not short and hi >= tgt) or (short and lo <= tgt)):
                x, why = j, "target"
                xp = tgt if j == e else (max(s.o[j], tgt) if not short else min(s.o[j], tgt))
                break
            path.append((s.d[j], s.c[j]))
            held = j - e + (1 if nxt else 0)
            if ex[j] or (mh and held >= mh):
                why = "exit" if ex[j] else "time"
                if nxt:
                    if j + 1 < s.n:
                        x, xp = j + 1, s.o[j + 1]
                    else:
                        why = "open"
                else:
                    x, xp = j, s.c[j]
                break
            j += 1
        if x is None:
            x, xp, why = s.n - 1, s.c[-1], "open"
        xd = s.d[x]
        path = [p for p in path if p[0] is None or p[0] < xd] + [(xd, xp)]
        ret = (px / xp - 1) if short else (xp / px - 1)
        out.append({"sym": s.sym, "side": "short" if short else "long", "entry": s.d[e], "exit": xd, "px": round(px, 4), "xp": round(xp, 4),
                    "ret": ret, "days": x - e, "why": why, "path": path})
        i = x if nxt else x + 1
    return out


def rot_trades(sers, spec, data, cal, oks):
    """Rotation mode: hold the top / bottom n by score from each rebalance close to the next."""
    r = spec["rotation"]
    short = spec.get("side") == "short"
    n, pick, every = max(1, min(100, int(r.get("n") or 10))), r.get("pick", "top"), r.get("rebalance", "month")
    import datetime
    per = (lambda d: d[:7]) if every == "month" else (lambda d: datetime.date.fromisoformat(d).isocalendar()[:2]) if every == "week" else (lambda d: d)
    reb = [k for k in range(len(cal)) if k == 0 or per(cal[k]) != per(cal[k - 1])]
    sc = {s.sym: ev(r["score"], s, data) for s in sers}
    fl = {s.sym: cond(r["filter"], s, data) for s in sers} if r.get("filter") else {}
    by = {s.sym: s for s in sers}
    trades, held = [], []
    for q, k in enumerate(reb):
        t = cal[k]
        t2 = cal[reb[q + 1]] if q + 1 < len(reb) else cal[-1]
        el = []
        for s in sers:
            i = s.idx.get(t)
            if i is None or sc[s.sym][i] is None or not oks[s.sym](t) or (fl and not fl[s.sym][i]):
                continue
            el.append((sc[s.sym][i], s.sym))
        el.sort(reverse=(pick != "bottom"))
        held = [x[1] for x in el[:n]]
        if t2 == t:
            break
        for sym in held:
            s = by[sym]
            i = s.idx[t]
            path, j = [(None, s.c[i])], i + 1
            while j < s.n and s.d[j] <= t2:
                path.append((s.d[j], s.c[j]))
                j += 1
            xp = path[-1][1]
            ret = (s.c[i] / xp - 1) if short else (xp / s.c[i] - 1)
            trades.append({"sym": sym, "side": "short" if short else "long", "entry": t, "exit": path[-1][0] or t, "px": round(s.c[i], 4), "xp": round(xp, 4),
                           "ret": ret, "days": len(path) - 1, "why": "open" if q == len(reb) - 1 else "rebal", "path": path, "w": 1 / n})
    return trades, held


def daily(trades, cal, frm, slots, cost, short_flag=None):
    """Equal-weight slots portfolio from the trades' price paths: {date: return}, the days in the market, the trades taken."""
    taken, live = [], []
    for t in sorted(trades, key=lambda t: (t["entry"], t["sym"])):
        if t["entry"] < frm:
            continue
        live = [x for x in live if x > t["entry"]]
        if slots and "w" not in t and len(live) >= slots:
            continue
        taken.append(t)
        live.append(t["exit"])
    r, inmkt = {}, set()
    for t in taken:
        w = t.get("w") or 1 / slots
        sg = -1 if t["side"] == "short" else 1
        prev = t["path"][0][1]
        for d, p in t["path"][1:]:
            r[d] = r.get(d, 0.0) + w * sg * (p / prev - 1)
            inmkt.add(d)
            prev = p
        r[t["entry"]] = r.get(t["entry"], 0.0) - w * cost
        if t["why"] != "open":
            r[t["exit"]] = r.get(t["exit"], 0.0) - w * cost
    return [(d, r.get(d, 0.0)) for d in cal if d >= frm], inmkt, taken


def metrics(rs, inmkt=None):
    if len(rs) < 20:
        return {"days": len(rs)}
    eq, pk, mdd = 1.0, 1.0, 0.0
    for _, x in rs:
        eq *= 1 + x
        pk = max(pk, eq)
        mdd = min(mdd, eq / pk - 1)
    v = [x for _, x in rs]
    m = sum(v) / len(v)
    sd = math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))
    yrs = len(v) / 252
    out = {"days": len(v), "x": round(eq, 3), "cagr": round(eq ** (1 / yrs) - 1, 4) if eq > 0 else -1, "vol": round(sd * math.sqrt(252), 4),
           "sharpe": round(m / sd * math.sqrt(252), 2) if sd > 0 else None, "mdd": round(mdd, 4)}
    neg = [x for x in v if x < 0]
    if neg:
        dd = math.sqrt(sum(x * x for x in neg) / len(v))
        out["sortino"] = round(m / dd * math.sqrt(252), 2) if dd > 0 else None
    if inmkt is not None:
        out["exposure"] = round(sum(1 for d, _ in rs if d in inmkt) / len(v), 3)
    return out


def _bench_rs(b, frm):
    c = [(x[0], x[4]) for x in b if x[0] >= frm]
    return [(c[i][0], c[i][1] / c[i - 1][1] - 1) for i in range(1, len(c))]


def regimes(data, bench="SPY"):
    """{date: (trend label, vol label)} from the benchmark: above / below its 200-day average; 20-day realised vol terciles."""
    s = data.get(bench)
    if not s:
        return {}
    ma = _sma(s.c, 200)
    vol = ev({"f": "vol", "n": 20}, s, data)
    vs = sorted(v for v in vol if v is not None)
    if not vs:
        return {}
    lo, hi = vs[len(vs) // 3], vs[2 * len(vs) // 3]
    out = {}
    for i, d in enumerate(s.d):
        tr = None if ma[i] is None else ("up" if s.c[i] > ma[i] else "down")
        vl = None if vol[i] is None else ("calm" if vol[i] < lo else "stressed" if vol[i] > hi else "normal")
        out[d] = (tr, vl)
    return {"map": out, "volCuts": [round(lo, 3), round(hi, 3)]}


def breakdowns(trades, rs, rg):
    import datetime
    import sdc
    m = rg.get("map", {})
    lab = {"up": "SPY above its 200-day", "down": "SPY below its 200-day", "calm": "Calm vol", "normal": "Normal vol", "stressed": "Stressed vol"}
    reg = []
    for key, pos in (("up", 0), ("down", 0), ("calm", 1), ("normal", 1), ("stressed", 1)):
        ts = [t for t in trades if (m.get(t["entry"]) or (None, None))[pos] == key]
        ds = [(d, x) for d, x in rs if (m.get(d) or (None, None))[pos] == key]
        mm = metrics(ds) if len(ds) >= 20 else {}
        reg.append({"key": key, "label": lab[key], "trades": sdc.stats(ts), "days": len(ds), "ann": round(sum(x for _, x in ds) / len(ds) * 252, 4) if ds else None,
                    "sharpe": mm.get("sharpe")})
    wd = [{"key": k, **sdc.stats([t for t in trades if datetime.date.fromisoformat(t["entry"]).weekday() == i])}
          for i, k in enumerate(("Mon", "Tue", "Wed", "Thu", "Fri"))]
    mo = [{"key": k, **sdc.stats([t for t in trades if int(t["entry"][5:7]) == i + 1])}
          for i, k in enumerate(("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"))]
    return reg, wd, mo


def years(rs, brs, trades):
    out = {}
    for d, x in rs:
        out.setdefault(d[:4], [1.0, 1.0, 0])[0] *= 1 + x
    for d, x in brs:
        if d[:4] in out:
            out[d[:4]][1] *= 1 + x
    for t in trades:
        if t["why"] != "open" and t["exit"][:4] in out:
            out[t["exit"][:4]][2] += 1
    return [{"year": y, "ret": round(a - 1, 4), "bench": round(b - 1, 4), "n": n} for y, (a, b, n) in sorted(out.items())]


def _universe(sub, u):
    import trsi
    if u["type"] == "list":
        return list(dict.fromkeys(u["symbols"])), {}
    if u["type"] == "etfs":
        return list(ETFS), {}
    m = trsi.members(sub, "ndx" if u["type"] == "nasdaq100" else "spx")
    return sorted(m), m


def load(sub, spec_list, deadline, prog):
    """Bars for every symbol the specs need (cached in S3 by sdc.prices). None when out of time (go on in a new run)."""
    import sdc
    need, mem = set(), {}
    for sp in spec_list:
        syms, m = _universe(sub, sp["universe"])
        if sp["mode"] != "intraday":
            need |= set(syms)
        mem.update(m)
        need |= _refs(sp, set())
        need.add(sp.get("benchmark") or "SPY")
    need.add("SPY")
    prog(f"Prices: {len(need)} symbols…")
    got = sdc._pool(lambda s: sdc.prices(sub, s), sorted(need), deadline - 90)
    if len(got) < len(need) and time.time() > deadline - 90:
        return None
    return {s: Ser(s, b) for s, b in got.items() if b and len(b) > 20}, mem


def backtest(spec, data, mem, split, sub=None, prog=lambda m: None, deadline=None):
    """One spec on loaded data -> the result (without the big arrays). Intraday: None when out of time fetching bars."""
    import sdc
    import trsi
    if spec["mode"] == "intraday":
        import papers_intra
        u = spec["universe"]
        syms = u["symbols"] if u["type"] == "list" else ETFS if u["type"] == "etfs" else sorted(mem)
        oks = {s: (lambda d, iv=mem[s]: trsi.member_on(iv, d)) if u["type"] in ("nasdaq100", "sp500") and s in mem else (lambda d: True) for s in syms}
        return papers_intra.backtest(sub, spec, data, mem, split, prog, deadline or time.time() + 600, list(dict.fromkeys(syms)), oks)
    if spec["universe"]["type"] == "list":
        syms = spec["universe"]["symbols"]
    elif spec["universe"]["type"] == "etfs":
        syms = ETFS
    else:
        syms = sorted(s for s in mem if s in data)
    m = mem if spec["universe"]["type"] in ("nasdaq100", "sp500") else {}
    oks = {s: (lambda d, iv=m[s]: trsi.member_on(iv, d)) if s in m else (lambda d: True) for s in syms}
    sers = [data[s] for s in syms if s in data]
    missing = [s for s in syms if s not in data]
    if not sers:
        raise BadRequest("No price data for the universe: " + ", ".join(missing[:10]))
    bsym = spec.get("benchmark") or "SPY"
    bser = data.get(bsym) or data.get("SPY")
    glitches = clean(list(dict.fromkeys(sers + [bser] + [data[x] for x in _refs(spec, set()) if x in data])), spec.get("clean_data", True) is not False)
    frm = max(spec.get("from") or "2008-01-01", "2008-01-01")
    cal = [d for d in bser.d if d >= frm]
    cost = float(spec.get("cost_bps", 5) or 0) / 1e4
    if spec["mode"] == "signal":
        trades = []
        for s in sers:
            trades += sig_trades(s, spec, data, oks[s.sym])
        slots = int(spec.get("max_positions") or (len(sers) if len(sers) <= 10 else 10))
        rs, inm, taken = daily(trades, cal, frm, max(1, slots), cost)
        hold = None
    else:
        trades, hold = rot_trades(sers, spec, data, bser.d, oks)
        trades = [t for t in trades if t["entry"] >= frm]
        rs, inm, taken = daily(trades, cal, frm, 0, cost)
        slots = None
    for t in trades:
        t["ret"] = t["ret"] - 2 * cost
    brs = _bench_rs(bser.b, frm)
    pre, post = [x for x in rs if x[0] < split], [x for x in rs if x[0] >= split]
    bpre, bpost = [x for x in brs if x[0] < split], [x for x in brs if x[0] >= split]
    rg = regimes(data, "SPY")
    reg, wd, mo = breakdowns(taken if spec["mode"] == "signal" else trades, rs, rg)
    eq, beq, curve, bd = 1.0, 1.0, [], dict(brs)
    for k, (d, x) in enumerate(rs):
        eq *= 1 + x
        beq *= 1 + bd.get(d, 0.0)
        if k % 5 == 0 or k == len(rs) - 1:
            curve.append([d, round(eq, 4), round(beq, 4)])
    closed = [t for t in trades if t["why"] != "open"]
    slim = lambda t: {k: (round(v, 4) if isinstance(v, float) else v) for k, v in t.items() if k not in ("path", "w")}
    now = []
    if spec["mode"] == "signal":
        for s in sers:
            if s.d[-1] != bser.d[-1] or not oks[s.sym](s.d[-1]):
                continue
            if cond(spec["entry"], s, data)[-1]:
                now.append({"sym": s.sym, "date": s.d[-1], "close": round(s.c[-1], 2)})
    return {"spec": spec, "universeN": len(sers), "missing": missing[:50], "split": split, "slots": slots,
            "port": {"all": metrics(rs, inm), "pre": metrics(pre, inm), "post": metrics(post, inm)},
            "bench": {"sym": bser.sym, "all": metrics(brs), "pre": metrics(bpre), "post": metrics(bpost)},
            "trades": sdc.split_stats([dict(t, entry=t["entry"]) for t in closed], split) if closed else {"all": {"n": 0}},
            "taken": len(taken), "signals": len(trades),
            "years": years(rs, brs, closed), "regimes": reg, "volCuts": rg.get("volCuts"), "weekday": wd, "month": mo, "curve": curve,
            "open": [slim(t) for t in trades if t["why"] == "open"][-60:], "now": now[:60], "holding": hold,
            "list": [slim(t) for t in sorted(closed, key=lambda t: t["entry"])][-4000:], "at": iso(now_ny()),
            "outliers": {"cleaned": spec.get("clean_data", True) is not False, "glitches": glitches[:200],
                         "days": top_days(rs, taken, slots), "trades": [slim(t) for t in sorted(trades, key=lambda t: -abs(t["ret"]))[:15]]}}


SPLITS = (2, 3, 4, 5, 6, 8, 10, 15, 20, 25, 30, 40, 50, 100)


def scan(s):
    """Suspect daily bars: a one-day spike that comes back the next day (a bad print), a jump the size of a split that
    wasn't adjusted, or any other move beyond +90% / -55% in a day (flagged only)."""
    out, sp = [], -9
    for i in range(1, s.n):
        p, c = s.c[i - 1], s.c[i]
        if not p or not c or i == sp + 1:                  # the day after a spike is just the way back
            continue
        r = c / p
        if 0.45 < r < 1.9:
            continue
        nx = s.c[i + 1] if i + 1 < s.n else None
        back = nx is not None and 0.7 < nx / p < 1.43
        k = r if r >= 1 else 1 / r
        near = min(SPLITS, key=lambda f: abs(k / f - 1))
        split = abs(k / near - 1) < 0.04
        if back:
            sp = i
        out.append({"sym": s.sym, "i": i, "date": s.d[i], "prev": round(p, 4), "close": round(c, 4), "next": round(nx, 4) if nx else None,
                    "move": round(r - 1, 4), "kind": "spike" if back else "split" if split else "jump", "ratio": near if split and not back else None})
    return out


def repair(s, gl):
    """Fix the clear errors in place: a spike bar -> the previous close; an unadjusted split -> the earlier bars scaled."""
    done = []
    for g in sorted(gl, key=lambda g: g["i"]):
        i = g["i"]
        if g["kind"] == "spike":
            p = s.c[i - 1]
            s.o[i] = s.h[i] = s.l[i] = s.c[i] = p
            s.b[i] = [s.b[i][0], p, p, p, p] + list(s.b[i][5:])
        elif g["kind"] == "split":
            f = g["ratio"] if g["move"] > 0 else 1 / g["ratio"]
            for j in range(i):
                s.o[j], s.h[j], s.l[j], s.c[j] = s.o[j] * f, s.h[j] * f, s.l[j] * f, s.c[j] * f
                s.b[j] = [s.b[j][0], s.o[j], s.h[j], s.l[j], s.c[j]] + list(s.b[j][5:])
        else:
            continue
        done.append(g)
    if done:
        s.memo = {}
    return done


def clean(sers, on):
    """Scan (and with `on`, repair) every series once; the list of what was found."""
    out = []
    for s in sers:
        if getattr(s, "scanned", None) is None:
            gl = scan(s)
            fixed = {g["date"] for g in repair(s, gl)} if on else set()
            s.scanned = [dict({k: v for k, v in g.items() if k != "i"}, fixed=g["date"] in fixed) for g in gl]
        out += s.scanned
    return out


def top_days(rs, taken, slots, k=6):
    """The biggest portfolio days and the positions that made them."""
    big = sorted(rs, key=lambda x: -abs(x[1]))[:k]
    want = {d for d, _ in big}
    by = {}
    for t in taken:
        w = t.get("w") or 1 / max(1, slots or 1)
        sg = -1 if t["side"] == "short" else 1
        prev, pd = t["path"][0][1], t["entry"]
        for d, p in t["path"][1:]:
            if d in want:
                by.setdefault(d, []).append({"sym": t["sym"], "from": round(prev, 4), "to": round(p, 4), "move": round(p / prev - 1, 4),
                                             "contrib": round(w * sg * (p / prev - 1), 4), "w": round(w, 3), "entry": t["entry"]})
            prev, pd = p, d
    return [{"date": d, "ret": round(x, 4), "by": sorted(by.get(d, []), key=lambda y: -abs(y["contrib"]))[:5]} for d, x in big]


def _split(p):
    y = p.get("year")
    try:
        y = int(y)
    except (TypeError, ValueError):
        y = None
    return f"{y}-01-01" if y and 2010 <= y <= now_ny().year else "2018-01-01"


def test(sub, it, p, prog, deadline):
    specs = [p["spec"]] + [v["spec"] for v in (p.get("variants") or [])[:3] if isinstance(v, dict) and isinstance(v.get("spec"), dict)]
    good = []
    for sp in specs:
        try:
            check_spec(sp)
            good.append(sp)
        except BadRequest:
            continue
    got = load(sub, good, deadline, prog)
    if got is None:
        return None
    data, mem = got
    prog(f"{it.get('title', '')[:50]}: backtest…")
    split = _split(p)
    res = backtest(good[0], data, mem, split, sub, prog, deadline)
    if res is None:
        return None
    res["variants"] = []
    for k, sp in enumerate(good[1:]):
        name = next((v.get("name") for v in p.get("variants") or [] if v.get("spec") is sp), f"Variant {k + 1}")
        try:
            if time.time() > deadline - 120:
                break
            r = backtest(sp, data, mem, split, sub, prog, deadline)
            if r is None:
                break
            res["variants"].append({"name": name, "spec": sp, "port": r["port"], "bench": r["bench"], "trades": r["trades"].get("all")})
        except Exception as e:
            res["variants"].append({"name": name, "spec": sp, "error": str(e)[:200]})
    return res


# ---------------------------------------------------------------- the job: every waiting paper, oldest first

WAITING = ("queued", "reading", "rerun", "testing", "verdict", "judging")


def _summary(p, res):
    out = {"title": (p.get("title") or "")[:300], "authors": (p.get("authors") or "")[:200], "year": p.get("year"), "kind": p.get("kind"),
           "timeframe": p.get("timeframe"), "style": p.get("style"), "markets": p.get("markets"), "testable": bool(p.get("testable")),
           "claim": ((p.get("edge") or {}).get("claim") or "")[:400], "paperSharpe": (p.get("paper_stats") or {}).get("sharpe")}
    if res and not res.get("error"):
        po, b = res["port"], res["bench"]
        out["t"] = {"all": po["all"].get("sharpe"), "pre": po["pre"].get("sharpe"), "post": po["post"].get("sharpe"),
                    "cagr": po["all"].get("cagr"), "postCagr": po["post"].get("cagr"), "mdd": po["all"].get("mdd"),
                    "bench": b["all"].get("sharpe"), "benchPost": b["post"].get("sharpe"), "n": (res["trades"].get("all") or {}).get("n"),
                    "exposure": po["all"].get("exposure")}
    v = p.get("verdict")
    if v:
        out.update(verdict=v.get("verdict"), score=v.get("score"), edge=(v.get("edge_found") or "")[:500], lesson=(v.get("lesson") or "")[:500],
                   use=(v.get("use_it") or "")[:300], worksWhen=(v.get("works_when") or "")[:300], failsWhen=(v.get("fails_when") or "")[:300])
    return out


def run_job(sub, prog, deadline):
    while True:
        ix = _index(sub)
        todo = next((x for x in reversed(ix) if x.get("status") in WAITING), None)
        if not todo:
            if _synth_due(sub):
                prog("Claude is updating the playbook (lessons across all papers)…")
                try:
                    synth(sub)
                except Exception as e:
                    cur = store.get_json(_k(sub, "synth")) or {}
                    store.put_json(_k(sub, "synth"), dict(cur, error=str(e)[:300], errorAt=iso(now_ny()), ids=cur.get("ids") or [x["id"] for x in ix if x.get("status") == "done"],
                                                          at=cur.get("at") or iso(now_ny())))
                finally:
                    store.delete(_k(sub, "synthreq"))
            return True
        if time.time() > deadline - 150:
            return False
        pid, st = todo["id"], todo["status"]
        tries = int(todo.get("tries") or 0) + 1
        if tries > 4:
            _upd(sub, pid, status="error", msg="Stopped after 4 tries (it kept running out of time).", tries=0)
            continue
        _upd(sub, pid, tries=tries)
        try:
            p = store.get_json(_k(sub, f"p/{pid}"))
            if st in ("queued", "reading"):
                _upd(sub, pid, status="reading", msg="Claude is reading the paper…")
                prog(f"Reading {todo.get('title', '')[:60]}…")
                p = read(sub, todo)
                _upd(sub, pid, **_summary(p, None))
                st = "testing" if p.get("testable") and p.get("spec") else "judging"
                _upd(sub, pid, status=st, msg="Backtest…" if st == "testing" else "Verdict…")
            if st in ("rerun", "testing"):
                _upd(sub, pid, status="testing", msg="Backtest…")
                try:
                    res = test(sub, todo, p, prog, deadline)
                except BadRequest as e:
                    res = {"error": str(e), "at": iso(now_ny())}
                if res is None:
                    return False                            # out of time loading prices: go on in a new run
                store.put_json(_k(sub, f"r/{pid}"), res)
                _upd(sub, pid, **_summary(p, res))
                st = "judging"
                _upd(sub, pid, status=st, msg="Verdict…")
            if st in ("verdict", "judging"):
                _upd(sub, pid, status="judging", msg="Claude is comparing the claim with the test…")
                res = store.get_json(_k(sub, f"r/{pid}"))
                verdict(sub, todo, p, res)
                _upd(sub, pid, status="done", msg="", tries=0, doneAt=iso(now_ny()), **_summary(p, res))
        except Exception as e:
            _upd(sub, pid, status="error", msg=str(e)[:400], tries=0)
