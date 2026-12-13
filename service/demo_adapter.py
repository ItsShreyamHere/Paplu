"""Fake model for development and tests: python runner.py --adapter demo_adapter
It 'reads' the <text> of SVG files. DEMO_SLEEP=seconds per image, DEMO_FLAKY=0..1 failure chance, DEMO_HANG=1 hangs one call."""
import os, random, re, threading, time

_cap = threading.Semaphore(3)   # fake 3-core machine so the autoscaler has a plateau to find
_hung = [False]


def load():
    pass


def read(img: bytes) -> str:
    if os.environ.get("DEMO_HANG") and not _hung[0]:
        _hung[0] = True; time.sleep(3600)
    if random.random() < float(os.environ.get("DEMO_FLAKY", 0)):
        raise RuntimeError("flaky demo failure")
    with _cap:
        time.sleep(float(os.environ.get("DEMO_SLEEP", 1)) * random.uniform(0.8, 1.2))
    m = re.search(rb"<text[^>]*>([^<]*)</text>", img)
    return m.group(1).decode() if m else "(no text found)"
