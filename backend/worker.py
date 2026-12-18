"""The background worker on the workspace server (instead of the job Lambda).

- Jobs: the API puts each job on the SQS queue (JOB_QUEUE); this takes them one by one (at most MAX_JOBS at a time),
  each in its own process, like a Lambda run (a long job goes on in a new queue message after ~10 minutes).
- Schedule: the old Lambda schedules (every 5 min, 17:25 ET Mon-Fri, every 2 h at the weekend).
- Heavy API routes (the Duomo overlay): served on 127.0.0.1:8770 for the workspace server (/ws/api/jx/...).
Started by systemd (tj-worker.service, written by ws-update.sh). Env: TABLE, DATA_BUCKET, KMS_KEY_ID, JOB_QUEUE.
"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
MAX_JOBS = int(os.environ.get("MAX_JOBS", "2"))
PORT = int(os.environ.get("WORKER_PORT", "8770"))
NY = ZoneInfo("America/New_York")
RUNNING = {}                       # Popen -> payload
LOCK = threading.Lock()
STOP = threading.Event()


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def sqs():
    import boto3
    return boto3.client("sqs")


def run(payload):
    """One job (or scheduled run) in its own process: memory is freed when it ends."""
    p = subprocess.Popen([sys.executable, "-c", "import json,sys,jobs; print(jobs.handler(json.loads(sys.argv[1]), None))",
                          json.dumps(payload)], cwd=HERE)
    with LOCK:
        RUNNING[p] = payload
    log("start", payload.get("job"), payload.get("name") or "", p.pid)

    def wait():
        rc = p.wait()
        with LOCK:
            RUNNING.pop(p, None)
        log("end", payload.get("job"), payload.get("name") or "", "rc", rc)
    threading.Thread(target=wait, daemon=True).start()


def busy():
    with LOCK:
        return len(RUNNING)


def small():
    """The night size (t4g.micro, 1 GB): the queued jobs wait for the day size (6 am Pacific)."""
    try:
        with open("/proc/meminfo") as f:
            return int(f.readline().split()[1]) < 2_000_000
    except Exception:
        return False


def queue_loop():
    q = os.environ.get("JOB_QUEUE")
    if not q:
        log("no JOB_QUEUE: jobs not taken")
        return
    c = sqs()
    while not STOP.is_set():
        if busy() >= MAX_JOBS or small():
            time.sleep(2)
            continue
        try:
            r = c.receive_message(QueueUrl=q, MaxNumberOfMessages=1, WaitTimeSeconds=20, VisibilityTimeout=60)
        except Exception as e:
            log("queue", e)
            time.sleep(10)
            continue
        for m in r.get("Messages", []):
            c.delete_message(QueueUrl=q, ReceiptHandle=m["ReceiptHandle"])
            try:
                run(json.loads(m["Body"]))
            except Exception as e:
                log("bad message", e)


def due(t):
    """The schedules due at minute t (New York time)."""
    out = []
    if t.minute % 5 == 2:
        out.append({"job": "scheduled", "live": True})
    if t.weekday() < 5 and (t.hour, t.minute) == (17, 25):
        out.append({"job": "scheduled"})
    if t.weekday() >= 5 and t.hour % 2 == 0 and t.minute == 40:
        out.append({"job": "scheduled"})
    return out


def schedule_loop():
    last = None
    while not STOP.is_set():
        t = datetime.now(NY).replace(second=0, microsecond=0)
        if t != last:
            last = t
            for ev in due(t):
                with LOCK:
                    dup = any(v.get("job") == "scheduled" for v in RUNNING.values())
                if dup:
                    log("scheduled run still going: skipped")
                elif small() and not ev.get("live"):
                    log("night size: catch-up run skipped")
                else:
                    run(ev)
        STOP.wait(5)


class Api(BaseHTTPRequestHandler):
    """POST {method, path, q, body, sub} -> the journal API's answer (the same code as the API Lambda)."""
    def log_message(self, *a):
        pass

    def do_POST(self):
        import api
        n = int(self.headers.get("Content-Length") or 0)
        r = json.loads(self.rfile.read(n) or b"{}")
        ev = {"requestContext": {"http": {"method": r.get("method", "GET")}, "authorizer": {"jwt": {"claims": {"sub": r["sub"]}}}},
              "rawPath": r.get("path", "/"), "queryStringParameters": r.get("q") or {},
              "body": json.dumps(r["body"]) if r.get("body") is not None else None}
        out = api.handler(ev, None)
        body = (out.get("body") or "").encode()
        self.send_response(out.get("statusCode", 200))
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def stop(*_):
    """Service stop / restart (a deploy): the jobs in progress go back on the queue and go on after the restart."""
    STOP.set()
    q = os.environ.get("JOB_QUEUE")
    with LOCK:
        items = list(RUNNING.items())
    for p, payload in items:
        try:
            p.terminate()
        except Exception:
            pass
        if q and payload.get("job") != "scheduled":
            try:
                sqs().send_message(QueueUrl=q, MessageBody=json.dumps(payload))
                log("requeued", payload.get("job"))
            except Exception as e:
                log("requeue failed", e)
    os._exit(0)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    threading.Thread(target=queue_loop, daemon=True).start()
    threading.Thread(target=schedule_loop, daemon=True).start()
    log("worker up: queue", os.environ.get("JOB_QUEUE"), "max", MAX_JOBS, "port", PORT)
    ThreadingHTTPServer(("127.0.0.1", PORT), Api).serve_forever()
