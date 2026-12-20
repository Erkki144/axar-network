"""Navigation replay must handle a slow or temporarily missing menu without hiding errors."""
from __future__ import annotations

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from axar_scout.explore import explore
from axar_scout.target import from_dict


def run_scan(browser, tmp_path, mode):
    counts = {"page": 0, "writes": 0}

    class Handler(BaseHTTPRequestHandler):
        def send(self, body):
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode())

        def do_GET(self):
            if self.path == "/nav":
                time.sleep(0.65)
                self.send("Settings")
            elif self.path == "/":
                counts["page"] += 1
                if mode == "slow":
                    self.send("""<nav id="menu"></nav><main><h1>Home</h1></main>
<script>fetch('/nav').then(r => r.text()).then(label => {
 const b = document.createElement('button'); b.textContent = label;
 b.onclick = () => { b.setAttribute('aria-current','page');
 document.querySelector('h1').textContent = label; };
 document.querySelector('#menu').append(b);
});</script>""")
                elif counts["page"] == 2:
                    # The first replay has no menu and tries a forbidden write.
                    self.send("""<h1>Home</h1><script>
fetch('/write', {method:'POST'}).catch(() => {});
</script>""")
                else:
                    self.send("""<nav><button onclick="this.setAttribute('aria-current','page');
document.querySelector('h1').textContent='Settings'">Settings</button></nav><h1>Home</h1>""")
            else:
                self.send("")

        def do_POST(self):
            counts["writes"] += 1
            self.send("unexpected")

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{srv.server_port}"
        target = from_dict({"id": "nav-test", "name": "nav test", "base_url": url,
                            "authorization": {"basis": "own", "granted_by": "test", "environment": "local"},
                            "entry": ["/"], "limits": {"max_depth": 1, "settle_ms": 10, "delay_ms": 0}})
        result = explore(browser, target, tmp_path)
        assert ["Settings"] in [s["clicks"] for s in result["states"]]
        assert counts["writes"] == 0
        return result
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=3)


def test_slow_menu_is_present_before_replay_click(browser, tmp_path):
    result = run_scan(browser, tmp_path, "slow")
    assert result["page_errors"] == []
    assert result["blocked_requests"] == []


def test_missing_menu_retries_and_preserves_blocked_request(browser, tmp_path):
    result = run_scan(browser, tmp_path, "missing")
    assert any(r["method"] == "POST" and r["url"].endswith("/write")
               for r in result["blocked_requests"])
