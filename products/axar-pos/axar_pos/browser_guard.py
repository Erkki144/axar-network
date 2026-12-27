"""F78: what a browser may do with an answer of this server.

The pages load their own files and talk to their own server, nothing else, so everything else is
refused: foreign or in-page script, pictures and requests to other sites, and showing the till inside
another site. This is the second wall; the first is that the pages write names as text, never as HTML."""

import base64
import hashlib
import re

_PAGE = {"default-src": "'none'", "script-src": "'self'", "style-src": "'self'", "img-src": "'self'",
         "connect-src": "'self'", "base-uri": "'none'", "form-action": "'self'", "frame-ancestors": "'none'"}


def _policy(rules: dict[str, str]) -> str:
    return "; ".join(f"{k} {v}" for k, v in rules.items())


HEADERS = {"Content-Security-Policy": _policy(_PAGE),
           "X-Frame-Options": "DENY",
           "X-Content-Type-Options": "nosniff",
           "Referrer-Policy": "no-referrer"}


def policy_for_inline(html: str) -> str:
    """The policy of a page whose script and style are written in it: allowed by their exact content only."""
    rules = dict(_PAGE)
    for tag in ("script", "style"):
        for body in re.findall(rf"<{tag}>(.*?)</{tag}>", html, re.S):
            digest = base64.b64encode(hashlib.sha256(body.encode()).digest()).decode()
            rules[f"{tag}-src"] += f" 'sha256-{digest}'"
    return _policy(rules)


def ocr_worker_policy(path: str) -> str | None:
    """Only these exact static worker scripts can compile WASM; Office and till
    document policies remain unchanged. No external origins or blob workers."""
    if path == "/office/ocr-browser-worker.js":
        return _policy({"default-src":"'none'","script-src":"'self'","worker-src":"'self'","connect-src":"'self'","base-uri":"'none'"})
    if path == "/ocr-local/worker.min.js":
        return _policy({"default-src":"'none'","script-src":"'self' 'wasm-unsafe-eval'","worker-src":"'none'","connect-src":"'self'","base-uri":"'none'"})
    return None
