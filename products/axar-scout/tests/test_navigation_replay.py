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


def test_opt_in_root_nav_deduplicates_only_declared_stable_ids(browser, tmp_path):
    """Same reachable screens, including local control sharing a root label."""
    counts = {"root": 0}
    html = """<nav id="root-menu">
<button id="home" aria-current="page" onclick="show('Home')">Home</button>
<button id="settings" onclick="show('Settings')">Settings</button><button id="blocked" disabled>Blocked</button></nav>
<main><h1>Home</h1><nav id="local"></nav></main>
<script>
function show(name) {
 document.querySelector('h1').textContent=name;
 for(const el of document.querySelectorAll('#root-menu button')) {
   el.removeAttribute('aria-current');
   if(el.textContent===name) el.setAttribute('aria-current','page');
 }
 document.querySelector('#local').innerHTML = name==='Settings'
   ? '<button id="local-home">Home</button>' : '';
 const local=document.querySelector('#local-home');
 if(local) local.onclick=()=>{document.querySelector('h1').textContent='Local details';
   local.setAttribute('aria-current','page');};
}
</script>"""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/": counts["root"] += 1
            self.send_response(200)
            self.send_header("Content-Type","text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html.encode() if self.path == "/" else b"")

        def log_message(self,*args): pass

    srv=ThreadingHTTPServer(("127.0.0.1",0),Handler)
    thread=threading.Thread(target=srv.serve_forever,daemon=True)
    thread.start()
    try:
        base={"id":"root-nav-test","name":"Root nav test","base_url":f"http://127.0.0.1:{srv.server_port}",
              "authorization":{"basis":"own","granted_by":"test","environment":"local"},
              "entry":["/"],"limits":{"max_depth":2,"settle_ms":10,"delay_ms":0}}
        baseline=explore(browser,from_dict(base),tmp_path/"base")
        old_count=counts["root"]
        counts["root"]=0
        base["limits"]["root_once_selector"]="#root-menu button[id]"
        optimized=explore(browser,from_dict(base),tmp_path/"fast")
        assert {s["signature"] for s in baseline["states"]}=={s["signature"] for s in optimized["states"]}
        assert any("Local details" in [h["text"] for h in s["headings"]] for s in optimized["states"])
        assert counts["root"]<old_count
        assert optimized["root_navigation_revisits_pruned"]>0
        assert any(n["name"]=="Blocked" and n["disabled"] for n in optimized["states"][0]["nav"])
        assert all("Blocked" not in s["clicks"] for s in optimized["states"])
        assert not optimized["truncated"] and not optimized["page_errors"] and not optimized["blocked_requests"]
    finally:
        srv.shutdown(); srv.server_close(); thread.join(timeout=3)
