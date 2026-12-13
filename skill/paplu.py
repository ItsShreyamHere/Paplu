#!/usr/bin/env python3
"""paplu.py send FILE...   -> prints one id per file
   paplu.py watch [ID...] -> prints one JSON line {"id","text"} as each result becomes ready (no ids: every result, forever)
   paplu.py get [--wait] ID...  -> prints the text, or PENDING"""
import os, shutil, sys, time
from pathlib import Path

DEFAULT_DIR = "/Users/Shared/paplu-exchange"  # set by install.sh
ROOT = Path(os.environ.get("PAPLU_DIR", DEFAULT_DIR))
args = sys.argv[1:]
if not args or args[0] not in ("send", "get", "watch"):
    sys.exit(__doc__)
cmd, rest = args[0], args[1:]
wait = "--wait" in rest
rest = [a for a in rest if a != "--wait"]

if cmd == "send":
    for f in map(Path, rest):
        i = f.stem
        if any(True for d in ("in", "queue", "out") for _ in (ROOT / d).glob(i + ".*")):
            sys.exit(f"id already used: {i}")
        tmp = ROOT / "in" / f".{f.name}.tmp"
        shutil.copyfile(f, tmp); os.replace(tmp, ROOT / "in" / f.name)
        print(i)
elif cmd == "watch":
    import json
    todo, seen = set(rest), set()
    while True:
        for p in sorted([*(ROOT / "out").glob("*.txt"), *(ROOT / "out").glob("*.err")], key=lambda p: p.stat().st_mtime):
            i = p.stem
            if i in seen or (todo and i not in todo): continue
            seen.add(i); print(json.dumps({"id": i, "text": p.read_text()} if p.suffix == ".txt" else {"id": i, "error": p.read_text()}), flush=True)
        if todo and todo <= seen: break
        time.sleep(0.3)
else:
    for i in rest:
        p, e = ROOT / "out" / f"{i}.txt", ROOT / "out" / f"{i}.err"
        while wait and not (p.exists() or e.exists()): time.sleep(1)
        print(p.read_text() if p.exists() else "ERROR: " + e.read_text() if e.exists() else "PENDING")
