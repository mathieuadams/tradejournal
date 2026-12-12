"""Anthropic API (Claude), with the user's own API key (KMS-encrypted): reads research papers for the Papers lab.

POST https://api.anthropic.com/v1/messages — PDFs go in as a document block (Claude reads the text, tables and charts)."""
import base64
import json
import os
import re
import urllib.error
import urllib.request

import db
from util import BadRequest, Unavailable, iso, now_ny

SK = "DATASOURCE#anthropic"
URL = "https://api.anthropic.com/v1/messages"
MODELS = ("claude-sonnet-5-5", "claude-opus-5-5", "claude-haiku-5-5")
CALL = None                 # tests: a function(key, body) -> response dict instead of the HTTP call


def _kms():
    import boto3
    return boto3.client("kms")


def call(key, body, timeout=600):
    if CALL:
        return CALL(key, body)
    req = urllib.request.Request(URL, data=json.dumps(body).encode(), method="POST",
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            msg = ((json.loads(e.read() or b"{}") or {}).get("error") or {}).get("message") or ""
        except Exception:
            msg = ""
        if e.code in (401, 403):
            raise BadRequest(f"Anthropic refused the API key ({e.code}){': ' + msg if msg else ''}.")
        if e.code in (429, 529, 503):
            raise Unavailable(f"Anthropic is busy ({e.code}). Try again in a minute.")
        raise BadRequest(f"Anthropic error {e.code}: {msg[:300]}")
    except urllib.error.URLError as e:
        raise Unavailable(f"Anthropic couldn't be reached: {e.reason}")


def ask(key, model, content, system=None, max_tokens=8000):
    """One message; the text of the answer."""
    body = {"model": model if model in MODELS else MODELS[0], "max_tokens": max_tokens, "messages": [{"role": "user", "content": content}]}
    if system:
        body["system"] = system
    r = call(key, body)
    return "".join(b.get("text", "") for b in r.get("content") or [] if b.get("type") == "text")


def _close(raw):
    """A cut-off JSON object made whole: cut back to the last complete value, then close what is open."""
    stack, ins, esc, cuts = [], False, False, []
    for i, ch in enumerate(raw):
        if ins:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                ins = False
                cuts.append((i + 1, list(stack)))
            continue
        if ch == '"':
            ins = True
        elif ch in "{[":
            stack.append("}" if ch == "{" else "]")
        elif ch in "}]":
            if stack:
                stack.pop()
            cuts.append((i + 1, list(stack)))
        elif ch == ",":
            cuts.append((i, list(stack)))
        elif ch.isdigit() or ch in "el":                    # the end of a number / true / false / null
            cuts.append((i + 1, list(stack)))
    if ins:                                                 # cut inside a string: close it where it stopped
        try:
            return json.loads(raw + '"' + "".join(reversed(stack)))
        except ValueError:
            pass
    for end, st in reversed(cuts[-400:]):
        head = raw[:end].rstrip().rstrip(",")
        if head.endswith(":"):
            continue
        try:
            return json.loads(head + "".join(reversed(st)))
        except ValueError:
            continue
    return None


def as_json(text):
    """The JSON object in an answer (fenced or bare); an answer cut off at the token limit is closed at its last complete value."""
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"): text.rfind("}") + 1]
    try:
        return json.loads(raw)
    except ValueError:
        pass
    start = text.find("{")
    fixed = _close(text[start:].rstrip("`").rstrip()) if start >= 0 else None
    if isinstance(fixed, dict):
        fixed["_truncated"] = True
        return fixed
    raise BadRequest("Claude's answer wasn't valid JSON: " + text[:200])


# ---------------------------------------------------------------- key storage

def save_key(sub, k):
    k = (k or "").strip()
    if not k.startswith("sk-ant-") or any(ch.isspace() for ch in k):
        raise BadRequest("Paste the Anthropic API key (sk-ant-…, console.anthropic.com → API keys).")
    ask(k, MODELS[2], "Reply with OK.", max_tokens=5)          # a refused key stops here
    blob = _kms().encrypt(KeyId=os.environ.get("KMS_KEY_ID", ""), Plaintext=k.encode())["CiphertextBlob"]
    db.put({"PK": db.upk(sub), "SK": SK, "enc": base64.b64encode(blob).decode(), "last4": k[-4:],
            "savedAt": iso(now_ny()), "testedAt": iso(now_ny())})
    return status(sub)


def key(sub):
    it = db.get(db.upk(sub), SK)
    if not it or not it.get("enc"):
        raise BadRequest("Connect the Anthropic API first (Data → Anthropic).")
    return _kms().decrypt(CiphertextBlob=base64.b64decode(it["enc"]))["Plaintext"].decode()


def status(sub):
    it = db.get(db.upk(sub), SK) or {}
    return {"connected": bool(it.get("enc")), "last4": it.get("last4"), "savedAt": it.get("savedAt"), "testedAt": it.get("testedAt")}


def delete_key(sub):
    db.delete(db.upk(sub), SK)
    return status(sub)
