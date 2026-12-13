#!/usr/bin/env python3
"""Paplu dashboard runner (stdlib only). Serves dashboard.html, holds the cards, runs Paplu workers.

  python runner.py --auth-file F ...       dashboard login (make F with --set-password F); --no-auth for local development
  python runner.py --images DIR            load every image in DIR as a card
  python runner.py --exchange DIR          shared folder: files dropped in DIR/in become cards, sent text lands in DIR/out/<id>.txt
  python runner.py --demo 40               trickle in 40 fake sign images
  python runner.py --sink http://host/hook POST {id,title,text,source,arrived_at,submitted_at} on every submit
  python runner.py --adapter my_adapter    module with load() and read(bytes)->str (default: paplu_adapter)

Other programs add cards with POST /api/cards {"id"?, "title", "image_b64", "mime"} (or a list, or "image_url").
Every submit is also appended to results.jsonl.
"""
from collections import deque
from itertools import islice
import re, getpass, hashlib, hmac, secrets, sys, argparse, base64, importlib, json, mimetypes, os, random, threading, time, urllib.request, uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HERE = Path(__file__).parent
lock = threading.Lock()
cards, active, queue = {}, {}, deque()   # all cards by id; not-yet-sent cards in arrival order; pending ids
S = {"paplu": False, "auto": True, "target": 1, "max": 6, "retries": 3, "stall": 300, "done": [], "n": dict(pending=0, running=0, done=0, error=0)}
A = {"auth": None, "exchange": None, "sink": None, "results": HERE / "results.jsonl", "view": 48}   # view = max cards sent to the browser
SESS = set()   # valid login cookies
ms = lambda: int(time.time() * 1000)


LOGIN = b"""<!DOCTYPE html><meta charset=utf-8><title>Paplu</title><style>*{border-radius:0}body{font:13px Helvetica,Arial,sans-serif;display:grid;place-items:center;height:100vh;margin:0}
form{border:1px solid #000;padding:24px;display:grid;gap:12px;width:280px}h1{font-size:14px;letter-spacing:.12em;margin:0}input,button{padding:10px;border:1px solid #000;font:inherit}button{background:#000;color:#fff;font-weight:700}</style>
<form id=f><h1>PAPLU</h1><input id=p type=password placeholder=Password autofocus><button>Sign in</button><span id=e></span></form>
<script>f.onsubmit=async e=>{e.preventDefault();const r=await fetch("/api/login",{method:"POST",body:JSON.stringify({password:p.value})});r.ok?location.reload():e.textContent="Wrong password"}</script>"""


def make_hash(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    return salt, hashlib.scrypt(pw.encode(), salt=salt, n=2**14, r=8, p=1)


def add_card(title, img, mime, cid=None, path=None):
    cid = cid or uuid.uuid4().hex[:8]
    with lock:
        if cid in cards:
            raise ValueError(f"duplicate id {cid}")
        cards[cid] = dict(id=cid, title=title, img=img, mime=mime, text="", status="pending", source=None,
                          error=None, sink=None, arrived_at=ms(), paplu_started_at=None, paplu_done_at=None,
                          submitted_at=None, tries=0, path=path)
        active[cid] = cards[cid]; queue.append(cid); S["n"]["pending"] += 1
    return cid


def submit(cid, text, source):
    with lock:
        c = cards[cid]
        if c["status"] == "done" and source == "paplu":
            return                      # a human already sent this one while Paplu was running
        if c["status"] != "done": S["n"][c["status"]] -= 1; S["n"]["done"] += 1
        active.pop(cid, None)
        c.update(text=text, status="done", source=source, submitted_at=ms(), error=None, img=None)  # free the image
        rec = {k: c[k] for k in ("id", "title", "text", "source", "arrived_at", "submitted_at")}
    err = None
    for attempt in range(3):            # a result must never be dropped: retry the write, else show the card as error
        try:
            with open(A["results"], "a") as f: f.write(json.dumps(rec) + "\n")
            if A["exchange"] and re.fullmatch(r"[\w.-]+", cid):   # hand the text back through the shared folder
                out = A["exchange"] / "out"; tmp = out / f".{cid}.tmp"
                tmp.write_text(text); os.replace(tmp, out / f"{cid}.txt")   # atomic: reader never sees a half-written file
            if c["path"]: Path(c["path"]).unlink(missing_ok=True)       # input leaves the queue only after the result is safe
            err = None; break
        except OSError as e:
            err = e; time.sleep(1)
    if err:
        with lock:
            S["n"]["done"] -= 1; S["n"]["error"] += 1; active[cid] = c
            c.update(status="error", error=f"could not store result: {err} (press Enter to retry)")
        return
    if A["sink"]:  # outside the lock: a slow sink must not stall other cards
        try:
            req = urllib.request.Request(A["sink"], json.dumps(rec).encode(), {"Content-Type": "application/json"})
            urllib.request.urlopen(req, timeout=10).read()
            c["sink"] = "ok"
        except Exception as e:
            c["sink"] = f"error: {e}"


def claim():
    with lock:
        while queue:
            c = cards[queue.popleft()]
            if c["status"] == "pending":   # may have been sent by hand while waiting
                c.update(status="running", paplu_started_at=ms())
                S["n"]["pending"] -= 1; S["n"]["running"] += 1
                return c, c["img"]


def requeue(c, why):
    """Put a running card back in line (front of the queue); after S['retries'] failures show it as error. Never drops it."""
    with lock:
        if c["status"] != "running": return
        c["tries"] += 1; S["n"]["running"] -= 1
        if c["tries"] < S["retries"]:
            c["status"] = "pending"; queue.appendleft(c["id"]); S["n"]["pending"] += 1
        else:
            c.update(status="error", error=why); S["n"]["error"] += 1


def worker(i, adapter):
    # A worker only checks `i >= target` BEFORE claiming, so lowering the target never interrupts a card in flight.
    while True:
        try:
            if not S["paplu"] or i >= S["target"]:
                time.sleep(0.2); continue
            got = claim()
            if not got:
                time.sleep(0.2); continue
            c, img = got
            try:
                text = adapter.read(img)
            except Exception as e:
                requeue(c, str(e)); continue
            with lock:
                c["paplu_done_at"] = ms(); S["done"].append(time.time())
            submit(c["id"], text, "paplu")
        except Exception as e:           # never let a worker thread die
            print("worker", i, repr(e), file=sys.stderr); time.sleep(1)


def reaper():
    """A card stuck 'running' (hung model call) goes back in line. ponytail: the hung thread itself can't be killed."""
    while True:
        time.sleep(10)
        with lock: stuck = [c for c in active.values() if c["status"] == "running" and ms() - c["paplu_started_at"] > S["stall"] * 1000]
        for c in stuck: requeue(c, "stalled")


def rate(window):
    now = time.time()
    with lock:
        S["done"] = [t for t in S["done"] if now - t < 60]
        return sum(1 for t in S["done"] if now - t < window) / window


def autoscale(window):
    """Hill-climb on throughput: add a worker while it gains >=10%; if the last add gained <5%,
    drop it and hold ~6 windows before probing again. ponytail: whole-pool metric, no per-resource model."""
    r, hold = {}, 0
    while True:
        time.sleep(window)
        if S.pop("reset", False): r, hold = {}, 0
        if not S["paplu"] or not S["auto"]:
            continue
        pending = S["n"]["pending"]
        if pending == 0:
            continue                       # idle queue says nothing about capacity
        n = S["target"]; r[n] = rate(window)
        if hold:
            hold -= 1
            if hold == 0: r = {n: r[n]}   # forget old numbers, re-probe upward
        elif n < S["max"] and (n == 1 or r[n] >= r.get(n - 1, 0) * 1.10):
            S["target"] = n + 1
        elif n > 1 and r[n] < r.get(n - 1, 0) * 1.05:
            S["target"] = n - 1; hold = 6


def state():
    with lock:
        cs = [{k: v for k, v in c.items() if k not in ("img", "path")} for c in islice(active.values(), A["view"])]
        n = dict(S["n"])
    return dict(cards=cs, counts=n, paplu=S["paplu"], workers=S["target"], auto=S["auto"], max_workers=S["max"], rate=rate(10))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass

    def send(self, code, body, ctype="application/json", cookie=None):
        b = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", ctype)
        if cookie: self.send_header("Set-Cookie", cookie)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def authed(self):
        m = re.search(r"paplu_s=([0-9a-f]+)", self.headers.get("Cookie", ""))
        return A["auth"] is None or bool(m and m.group(1) in SESS)

    def do_GET(self):
        p = self.path.split("?")[0]
        if not self.authed():
            return self.send(200, LOGIN, "text/html; charset=utf-8") if p == "/" else self.send(401, {"error": "login"})
        if p == "/": return self.send(200, (HERE / "dashboard.html").read_bytes(), "text/html; charset=utf-8")
        if p == "/api/state": return self.send(200, state())
        if p.startswith("/img/") and cards.get(p[5:], {}).get("img"):
            c = cards[p[5:]]; return self.send(200, c["img"], c["mime"])
        self.send(404, {"error": "not found"})

    def do_POST(self):
        p = self.path
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if p == "/api/login":
                salt, h = A["auth"] or (b"", b"")
                if A["auth"] and hmac.compare_digest(make_hash(str(body.get("password", "")), salt)[1], h):
                    tok = secrets.token_hex(16); SESS.add(tok)
                    return self.send(200, {"ok": True}, cookie=f"paplu_s={tok}; HttpOnly; SameSite=Strict; Path=/")
                time.sleep(1)               # slows guessing
                return self.send(401, {"error": "wrong password"})
            if not self.authed(): return self.send(401, {"error": "login"})
            if p == "/api/workers":
                if "auto" in body:
                    S["auto"] = bool(body["auto"]); S["reset"] = True
                if "delta" in body:
                    S["auto"] = False; S["target"] = max(1, min(S["max"], S["target"] + int(body["delta"])))
                return self.send(200, {"workers": S["target"], "auto": S["auto"]})
            if p == "/api/paplu":
                S["paplu"] = bool(body.get("on")); return self.send(200, {"paplu": S["paplu"]})
            if p.startswith("/api/submit/") and p[12:] in cards:
                submit(p[12:], str(body.get("text", "")), "manual"); return self.send(200, {"ok": True})
            if p == "/api/cards":
                ids = []
                for b in body if isinstance(body, list) else [body]:
                    if "image_url" in b:
                        with urllib.request.urlopen(b["image_url"], timeout=15) as r:
                            img, mime = r.read(), r.headers.get_content_type()
                    else:
                        img, mime = base64.b64decode(b["image_b64"]), b.get("mime", "image/png")
                    ids.append(add_card(b.get("title", "Untitled"), img, mime, b.get("id")))
                return self.send(200, {"ids": ids})
            self.send(404, {"error": "not found"})
        except Exception as e:
            self.send(400, {"error": str(e)})


def ingest(f, inbox_file):
    """Move a file from in/ into queue/ (kept there until its result is written) and make a card of it."""
    ex = A["exchange"]; stem = f.stem
    if inbox_file:
        if stem in cards or (ex / "out" / f"{stem}.txt").exists():
            (ex / "out" / f"{stem}.err").write_text("duplicate id: resend under a different file name")
            f.unlink(); return
        f = Path(os.replace(f, ex / "queue" / f.name) or ex / "queue" / f.name)
    m = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
    add_card(stem, f.read_bytes(), m, stem, path=str(f))


def watch_exchange():
    """Files dropped in <exchange>/in become cards (id = file name without extension). Survives restarts: anything
    still in queue/ without a result is re-added on start."""
    ex = A["exchange"]
    for f in sorted((ex / "queue").iterdir()):
        if (ex / "out" / f"{f.stem}.txt").exists(): f.unlink()
        elif f.stem not in cards: ingest(f, False)
    while True:
        for f in sorted((ex / "in").iterdir()):
            if f.name.startswith("."): continue
            try: ingest(f, True)
            except Exception as e: print("ingest", f.name, repr(e), file=sys.stderr)   # file stays in in/ and is retried
        time.sleep(1)


def demo(n):
    places = ["MG ROAD", "CITY CENTER", "AIRPORT EXP", "STATION RD", "PARK ST", "LAKE VIEW", "OLD TOWN"]
    for i in range(n):
        t = random.choice([f"ROUTE {random.randint(1, 99)} - {random.choice(places)}",
                           f"{random.choice(places)} - NO PARKING", f"MH-{random.randint(10, 49)}-AB-{random.randint(1000, 9999)}",
                           f"BUS STOP: {random.choice(places)}"])
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="500" height="200"><rect width="500" height="200" '
               f'fill="hsl({random.randint(0, 360)},35%,{random.randint(20, 40)}%)"/><text x="250" y="112" font-size="30" '
               f'font-family="monospace" font-weight="bold" fill="#fff" text-anchor="middle">{t}</text></svg>')
        kind = "Bus" if "ROUTE" in t or "BUS" in t else "Car" if t.startswith("MH") else "Sidewalk"
        add_card(f"{kind} #{i + 1}", svg.encode(), "image/svg+xml")
        time.sleep(random.uniform(0.2, 0.9))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--set-password", metavar="FILE", help="prompt for the dashboard password and store its hash in FILE")
    ap.add_argument("--auth-file", help="file made by --set-password; required unless --no-auth")
    ap.add_argument("--no-auth", action="store_true", help="development only: no dashboard login")
    ap.add_argument("--port", type=int, default=1212); ap.add_argument("--images"); ap.add_argument("--demo", type=int)
    ap.add_argument("--view", type=int, default=48, help="max cards shown at once");ap.add_argument("--exchange", default=str(Path.home() / "paplu-exchange"), help="shared folder with in/ and out/");ap.add_argument("--sink"); ap.add_argument("--adapter", default="paplu_adapter")
    ap.add_argument("--max-workers", type=int, default=min(8, (os.cpu_count() or 2) * 2))
    ap.add_argument("--stall", type=int, default=300, help="seconds before a card stuck running is re-queued"); ap.add_argument("--window", type=float, default=10, help="autoscaler measurement window, seconds")
    a = ap.parse_args()
    if a.set_password:
        pw = getpass.getpass("Dashboard password: ")
        if pw != getpass.getpass("Again: "): sys.exit("passwords differ")
        s, h = make_hash(pw); fd = os.open(a.set_password, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.write(fd, (s.hex() + "$" + h.hex()).encode()); sys.exit(0)
    if not a.no_auth:
        if not a.auth_file: sys.exit("need --auth-file (see --set-password) or --no-auth")
        s, h = Path(a.auth_file).read_text().strip().split("$"); A["auth"] = (bytes.fromhex(s), bytes.fromhex(h))
    import sys; sys.path.insert(0, str(HERE))
    adapter = importlib.import_module(a.adapter)
    getattr(adapter, "load", lambda: None)()
    A["sink"], S["max"], A["view"], S["stall"] = a.sink, a.max_workers, a.view, a.stall
    for i in range(S["max"]): threading.Thread(target=worker, args=(i, adapter), daemon=True).start()
    threading.Thread(target=autoscale, args=(a.window,), daemon=True).start()
    threading.Thread(target=reaper, daemon=True).start()
    A["exchange"] = Path(a.exchange)
    for d in ("in", "queue", "out"): (A["exchange"] / d).mkdir(parents=True, exist_ok=True)
    threading.Thread(target=watch_exchange, daemon=True).start()
    if a.images:
        for f in sorted(Path(a.images).iterdir()):
            m = mimetypes.guess_type(f.name)[0]
            if m and m.startswith("image/"): add_card(f.stem, f.read_bytes(), m)
    if a.demo: threading.Thread(target=demo, args=(a.demo,), daemon=True).start()
    print(f"Dashboard: http://localhost:{a.port}")
    ThreadingHTTPServer(("127.0.0.1", a.port), H).serve_forever()
