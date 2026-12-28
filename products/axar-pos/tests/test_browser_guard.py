"""F78: every answer tells the browser to run only the till's own code, and the pages keep to that."""

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "axar_pos" / "static"
PAGES = ["/one/", "/office/", "/setup/", "/classic"]


def policy(response) -> dict[str, str]:
    return dict(rule.split(" ", 1) for rule in response.headers["content-security-policy"].split("; "))


@pytest.mark.parametrize("path", [*PAGES, "/one/app.mjs", "/health", "/api/v1/products", "/no-such-page"])
def test_every_answer_carries_the_guard(client, path):
    r = client.get(path)
    p = policy(r)
    assert (p["default-src"], p["frame-ancestors"], p["base-uri"]) == ("'none'", "'none'", "'none'")
    assert p["connect-src"] == p["img-src"] == p["form-action"] == "'self'"
    assert r.headers["x-frame-options"] == "DENY"
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["referrer-policy"] == "no-referrer"
    assert "unsafe" not in r.headers["content-security-policy"] and "http" not in r.headers["content-security-policy"]


def test_only_the_old_demo_page_may_hold_its_own_script(client):
    for path in PAGES[:3]:
        assert policy(client.get(path))["script-src"] == policy(client.get(path))["style-src"] == "'self'"
    old = policy(client.get("/classic"))
    assert re.fullmatch(r"'self' 'sha256-[\w+/]{43}='", old["script-src"])
    assert re.fullmatch(r"'self' 'sha256-[\w+/]{43}='", old["style-src"])


def test_no_page_of_the_server_loads_code_from_another_site(client):
    for path in ("/docs", "/redoc"):
        assert client.get(path).status_code == 404


def test_the_pages_hold_nothing_the_browser_would_refuse():
    """The refusal is silent for the cashier (a button does nothing), so it must be caught here."""
    bad = []
    for f in sorted(STATIC.rglob("*")):
        if f.suffix not in {".html", ".mjs", ".js", ".css"}:
            continue
        text = f.read_text(encoding="utf-8")
        rules = [r"\beval\(", r"new Function\(", r"setAttribute\(\s*['\"](?:style|on\w+)['\"]", r"createElement\(\s*['\"]style['\"]",
                 r"\b(?:inner|outer)HTML\b", r"insertAdjacentHTML", r"document\.write", r"url\(\s*['\"]?(?:data:|https?:|//)",
                 r"@import"]
        if f.suffix == ".html":
            rules += [r"<[^>]+\sstyle=", r"<[^>]+\son\w+=", r"(?:src|href)=['\"](?:https?:|data:|//)"]
            if f != STATIC / "index.html":
                rules += [r"<script(?![^>]*\ssrc=)", r"<style"]
        bad += [f"{f.relative_to(STATIC)}: {m.group(0)}" for rule in rules for m in re.finditer(rule, text)]
    assert bad == []


def test_local_ocr_wasm_permission_is_only_on_exact_worker(client):
    normal=policy(client.get("/office/"))
    assert normal["script-src"]=="'self'" and normal["img-src"]=="'self'"
    outer=policy(client.get("/office/ocr-browser-worker.js"))
    assert outer["script-src"]=="'self'" and outer["worker-src"]=="'self'" and outer["connect-src"]=="'self'"
    inner=policy(client.get("/ocr-local/worker.min.js"))
    assert inner["script-src"]=="'self' 'wasm-unsafe-eval'" and inner["worker-src"]=="'none'" and inner["connect-src"]=="'self'"
    for path in ("/office/office-receiving-source.mjs","/one/","/ocr-local/manifest.json","/ocr-local/not-a-worker.js"):
        assert "wasm-unsafe-eval" not in client.get(path).headers["content-security-policy"]
