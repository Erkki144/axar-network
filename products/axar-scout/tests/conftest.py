from __future__ import annotations

import os
import sys
import tempfile
import threading
import time
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
FIXTURE = ROOT.parents[1] / "tools" / "playwright" / "fixture"
sys.path.insert(0, str(ROOT))
# Tests never write into the repository's private folder (also inherited by CLI subprocesses).
os.environ["AXAR_SCOUT_PRIVATE"] = tempfile.mkdtemp(prefix="axar-scout-private-")


class Recorder(SimpleHTTPRequestHandler):
    """Static files + a log of every request; POST answers 200 so a missing guard would be visible."""
    seen: list = []

    def log_message(self, *a):   # quiet
        pass

    def do_GET(self):
        self.seen.append(("GET", self.path))
        if self.path.startswith("/api/slow"):
            time.sleep(0.9)                    # an API that answers late (screen renders after it)
        if self.path.startswith("/api/"):
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.send_header("access-control-allow-origin", "*")
            self.end_headers()
            # /api/count answers how many times this server has been asked for that path
            n = self.seen.count(("GET", self.path)) if self.path.startswith("/api/count") else 0
            self.wfile.write(b'{"n": %d}' % n if n else b"{}")
            return
        super().do_GET()

    def do_POST(self):
        self.seen.append(("POST", self.path))
        self.send_response(200)
        self.send_header("access-control-allow-origin", "*")
        self.end_headers()
        self.wfile.write(b"{}")


def serve(directory: Path, host: str = "127.0.0.1"):
    seen: list = []
    handler = type("H", (Recorder,), {"seen": seen})
    srv = ThreadingHTTPServer((host, 0), partial(handler, directory=str(directory)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://{host}:{srv.server_address[1]}", seen


@pytest.fixture
def demo_site():
    srv, base, seen = serve(FIXTURE)
    yield base, seen
    srv.shutdown()


@pytest.fixture
def pages(tmp_path):
    """A directory for test pages; a second server on another port is 'another origin' (works on every OS)."""
    d = tmp_path / "site"
    d.mkdir()
    srv, base, seen = serve(d)
    other, other_base, other_seen = serve(d)
    yield d, base, seen, other_base, other_seen
    srv.shutdown()
    other.shutdown()


@pytest.fixture(scope="session")
def browser():
    from axar_scout.explore import launch, sync_playwright
    with sync_playwright() as p:
        b = launch(p)
        yield b
        b.close()
