"""Screenshot a page of the local site with headless Edge (or Chrome).

Starts a web server for site/ on localhost, takes one screenshot, and stops the
server again before exiting: nothing is left running.

Usage:
    python scripts/shot.py "links.html?tab=people" out.png [--width 1300] [--height 1500]
"""

from __future__ import annotations

import argparse
import functools
import http.server
import shutil
import subprocess
import sys
import threading
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "msedge", "google-chrome", "chromium", "chrome",
]


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def browser() -> str:
    for b in BROWSERS:
        if Path(b).exists() or shutil.which(b):
            return b
    sys.exit("No Edge or Chrome found.")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("page", help='page and query, e.g. "links.html?tab=people"')
    ap.add_argument("out", help="PNG file to write")
    ap.add_argument("--width", type=int, default=1300)
    ap.add_argument("--height", type=int, default=1500)
    ap.add_argument("--wait", type=int, default=8000, help="ms of page time before the shot")
    a = ap.parse_args()

    handler = functools.partial(Quiet, directory=str(SITE))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)   # free port, localhost only
    threading.Thread(target=server.serve_forever, daemon=True).start()
    out = Path(a.out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    url = f"http://127.0.0.1:{server.server_address[1]}/{a.page.lstrip('/')}"
    try:
        subprocess.run([browser(), "--headless=new", "--disable-gpu", "--hide-scrollbars",
                        f"--window-size={a.width},{a.height}", f"--virtual-time-budget={a.wait}",
                        f"--screenshot={out}", url],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=90)
    finally:
        server.shutdown()
        server.server_close()
    if not out.exists():
        sys.exit(f"No screenshot written for {url}")
    print(f"{url} -> {out}")


if __name__ == "__main__":
    main()
