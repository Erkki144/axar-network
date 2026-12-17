"""UX-5c probe: lock the till while the server cannot be reached, then bring the server back.

Run from products/axar-pos (writes PNGs to $UX_OUT, default /tmp):
    PYTHONPATH=tests_e2e python -m pytest docs/ux/2026-12-15-till/ux5c-pin-recovery/probe_pin_down.py -p conftest -s
"""
import os

from test_server_auth import auth_server, login, till  # noqa: F401  (fixtures)

OUT = os.environ.get("UX_OUT", "/tmp")
TAG = os.environ.get("UX_TAG", "now")


def test_probe(till):
    p = till
    login(p, "Kati", "4829")
    p.wait_for_selector("#auth-screen", state="hidden")
    p.route("**/api/**", lambda r: r.abort())
    p.click("#lock-button")
    p.wait_for_timeout(1500)
    p.screenshot(path=f"{OUT}/{TAG}-lock-down.png")
    print("DOWN text:", p.locator("#auth-content").inner_text().replace("\n", " | "))
    print("DOWN buttons:", p.locator("#auth-content button:visible").count())
    p.unroute("**/api/**")
    p.wait_for_timeout(8000)
    p.screenshot(path=f"{OUT}/{TAG}-server-back-8s.png")
    print("BACK 8s keypad:", p.locator("#pin-input").count(), "|", p.locator("#auth-content").inner_text()[:80].replace("\n", " | "))
