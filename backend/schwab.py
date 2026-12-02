"""Charles Schwab market data (https://api.schwabapi.com/marketdata/v1), with the user's own Schwab developer app.

The app key / secret / callback URL and the OAuth tokens are stored KMS-encrypted under DATASOURCE#schwab.
Connect: Data -> Charles Schwab -> app key + secret + the app's callback URL -> "Log in to Schwab" -> Schwab sends the
browser back to the callback with ?code=… (the journal's /schwab page posts it here; for any other callback, paste the
URL you land on). Access tokens last 30 minutes and are refreshed here; the refresh token lasts 7 days (Schwab's rule):
then log in again."""
import base64
import json
import os
import secrets
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

import db
from util import BadRequest, Unavailable, iso, now_ny

SK = "DATASOURCE#schwab"
AUTH = "https://api.schwabapi.com/v1/oauth/authorize"
TOKEN = "https://api.schwabapi.com/v1/oauth/token"
MD = "https://api.schwabapi.com/marketdata/v1/"


class Expired(BadRequest):
    pass


def _kms():
    import boto3
    return boto3.client("kms")


def _enc(obj):
    return base64.b64encode(_kms().encrypt(KeyId=os.environ.get("KMS_KEY_ID", ""), Plaintext=json.dumps(obj).encode())["CiphertextBlob"]).decode()


def _dec(s):
    return json.loads(_kms().decrypt(CiphertextBlob=base64.b64decode(s))["Plaintext"].decode())


def _http(method, url, headers=None, data=None):
    req = urllib.request.Request(url, method=method, data=data, headers={"Accept": "application/json", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            b = r.read()
            return json.loads(b) if b else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:300]
        if "oauth/token" in url and e.code in (400, 401):
            raise Expired(f"Schwab refused the login ({e.code}): {detail}. Log in to Schwab again.")
        if e.code in (401, 403):
            raise BadRequest(f"Schwab refused the request ({e.code}): {detail}. Is 'Market Data Production' approved on your Schwab app?")
        raise Unavailable(f"Schwab error {e.code}: {detail}")
    except urllib.error.URLError as e:
        raise Unavailable(f"Schwab couldn't be reached: {e.reason}")


def _item(sub):
    return db.get(db.upk(sub), SK) or {}


def _secret(sub):
    it = _item(sub)
    if not it.get("enc"):
        raise BadRequest("Add your Schwab app first (Data -> Charles Schwab).")
    return it, _dec(it["enc"])


def _save(it, sec):
    it["enc"] = _enc(sec)
    db.put(it)


def _token(sec, form):
    basic = base64.b64encode(f"{sec['appKey']}:{sec['appSecret']}".encode()).decode()
    return _http("POST", TOKEN, {"Authorization": f"Basic {basic}", "Content-Type": "application/x-www-form-urlencoded"},
                 urllib.parse.urlencode(form).encode())


# ---------------------------------------------------------------- connect

def save_app(sub, app_key, app_secret, callback):
    app_key, app_secret, callback = (app_key or "").strip(), (app_secret or "").strip(), (callback or "").strip()
    if not (16 <= len(app_key) <= 80) or not (8 <= len(app_secret) <= 80):
        raise BadRequest("Paste the App Key and the Secret from your Schwab app (developer.schwab.com -> Dashboard -> View Details).")
    if not callback.startswith("https://"):
        raise BadRequest("The callback URL must be the one registered on your Schwab app (https://…), exactly.")
    it = {"PK": db.upk(sub), "SK": SK, "last4": app_key[-4:], "callback": callback, "savedAt": iso(now_ny())}
    _save(it, {"appKey": app_key, "appSecret": app_secret})
    return status(sub)


def authorize_url(sub):
    it, sec = _secret(sub)
    it["state"] = secrets.token_urlsafe(16)
    db.put(it)
    return {"url": AUTH + "?" + urllib.parse.urlencode({"client_id": sec["appKey"], "redirect_uri": it["callback"], "state": it["state"]})}


def callback(sub, code=None, state=None, url=None):
    """The code Schwab sent back: as fields, or the whole URL the browser landed on (pasted)."""
    if url:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(url.strip()).query)
        code, state = (q.get("code") or [None])[0], (q.get("state") or [state])[0]
    if not code:
        raise BadRequest("No code in that address: log in to Schwab again and paste the full address you land on.")
    it, sec = _secret(sub)
    if state and it.get("state") and state != it["state"]:
        raise BadRequest("That Schwab login doesn't match the last one started here. Click 'Log in to Schwab' again.")
    t = _token(sec, {"grant_type": "authorization_code", "code": code, "redirect_uri": it["callback"]})
    _store(it, sec, t, new_login=True)
    return status(sub)


def _store(it, sec, t, new_login=False):
    now = datetime.now(timezone.utc)
    sec["access"] = t["access_token"]
    sec["accessExp"] = (now + timedelta(seconds=int(t.get("expires_in") or 1800) - 60)).isoformat()
    if t.get("refresh_token"):
        sec["refresh"] = t["refresh_token"]
    if new_login:
        it["loginAt"] = iso(now_ny())
        it["refreshExpires"] = iso(now_ny() + timedelta(days=7))
    it.pop("state", None)
    _save(it, sec)


def access(sub):
    it, sec = _secret(sub)
    if not sec.get("refresh"):
        raise BadRequest("Log in to Schwab first (Data -> Charles Schwab).")
    if sec.get("access") and datetime.fromisoformat(sec["accessExp"]) > datetime.now(timezone.utc):
        return sec["access"]
    _store(it, sec, _token(sec, {"grant_type": "refresh_token", "refresh_token": sec["refresh"]}))
    return sec["access"]


def status(sub):
    it = _item(sub)
    return {"app": bool(it.get("enc")), "last4": it.get("last4"), "callback": it.get("callback"), "connected": bool(it.get("loginAt")),
            "loginAt": it.get("loginAt"), "refreshExpires": it.get("refreshExpires"), "testedAt": it.get("testedAt")}


def delete(sub):
    db.delete(db.upk(sub), SK)
    return status(sub)


# ---------------------------------------------------------------- market data

def _md(sub, path, params):
    return _http("GET", MD + path + "?" + urllib.parse.urlencode(params), {"Authorization": f"Bearer {access(sub)}"})


def quotes(sub, symbols):
    syms = [s.strip().upper() for s in (symbols or "").split(",") if s.strip()][:50]
    if not syms:
        raise BadRequest("Symbols: e.g. DELL,QQQ.")
    d = _md(sub, "quotes", {"symbols": ",".join(syms), "fields": "quote"})
    out = {}
    for s in syms:
        q = (d.get(s) or {}).get("quote") or {}
        if not q:
            out[s] = None
            continue
        tt = q.get("tradeTime") or q.get("quoteTime")
        out[s] = {"last": q.get("lastPrice"), "bid": q.get("bidPrice"), "ask": q.get("askPrice"), "prev": q.get("closePrice"),
                  "chgPct": q.get("netPercentChange"), "volume": q.get("totalVolume"),
                  "at": datetime.fromtimestamp(tt / 1000, timezone.utc).isoformat() if tt else None}
    return out


def minutes(sub, sym):
    now = datetime.now(timezone.utc)
    d = _md(sub, "pricehistory", {"symbol": sym.upper(), "periodType": "day", "frequencyType": "minute", "frequency": 1, "needExtendedHoursData": "true",
                                   "startDate": int((now - timedelta(hours=20)).timestamp() * 1000), "endDate": int(now.timestamp() * 1000)})
    return [[datetime.fromtimestamp(c["datetime"] / 1000, timezone.utc).isoformat(), c["open"], c["high"], c["low"], c["close"], c["volume"]]
            for c in d.get("candles") or []]


def test(sub, symbols="DELL,QQQ,SPY,AAPL"):
    q = quotes(sub, symbols)
    first = symbols.split(",")[0]
    m = minutes(sub, first)
    it = _item(sub)
    it["testedAt"] = iso(now_ny())
    db.put(it)
    return {"quotes": q, "bars": {"sym": first.upper(), "n": len(m), "last": m[-3:]}, "status": status(sub)}
