"""A SCOUT target: which web application, on whose authority, how far SCOUT may go.

A target is a JSON file (``targets/*.json``). SCOUT refuses to run when the target does
not say who authorised the analysis or when it points at a production environment.
Credentials are never in the file: a value ``"${ENV:NAME}"`` is read from the environment
at run time and redacted from every record SCOUT writes.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

ALLOWED_ENVIRONMENTS = {"local", "demo", "test", "staging"}
MODES = {"read_only", "demo_writes"}
STEP_KINDS = {"goto", "click", "fill", "select", "check", "press", "expect", "screenshot", "wait"}
# Never pressed while exploring (they can end the session or change data). Flows may still press
# them explicitly in a demo_writes target. Lower-case substrings of the accessible name.
DEFAULT_SKIP = ["logi välja", "log out", "logout", "sign out", "lukusta", "lock", "kustuta", "delete",
                "remove", "eemalda", "tühista", "void", "cancel", "refund", "tagasta", "maksa", "pay",
                "kinnita", "confirm", "salvesta", "save", "submit", "saada", "send", "sulge päev", "close day"]
ENV_RE = re.compile(r"\$\{ENV:([A-Z0-9_]+)\}")


class TargetError(ValueError):
    """The target file is unsafe or incomplete; SCOUT does not start."""


@dataclass
class Target:
    id: str
    name: str
    base_url: str
    authorization: dict
    allowed_origins: list[str]
    entry: list[str]
    mode: str = "read_only"
    limits: dict = field(default_factory=dict)
    viewport: dict = field(default_factory=lambda: {"width": 1280, "height": 800})
    nav_selectors: list[str] = field(default_factory=list)
    skip_names: list[str] = field(default_factory=list)
    login: list[dict] = field(default_factory=list)
    login_allows_writes: bool = False
    flows: list[dict] = field(default_factory=list)
    notes: str = ""
    # The repository is public. Screenshots and accessibility snapshots show the analysed system's
    # content, so they go to the knowledge store only for our own systems (publish true); otherwise
    # they stay in the git-ignored private folder and only structure (names, counts) is committed.
    publish: dict = field(default_factory=lambda: {"screenshots": False, "aria": False})

    @property
    def limit(self) -> dict:
        return {"max_states": 40, "max_depth": 3, "delay_ms": 100, "max_controls_per_state": 40,
                "settle_ms": 250, "step_timeout_ms": 8000, "max_seconds": 600, **self.limits}

    def skips(self, name: str) -> bool:
        n = (name or "").strip().lower()
        return any(s in n for s in DEFAULT_SKIP + [x.lower() for x in self.skip_names])

    def url(self, path: str) -> str:
        return path if re.match(r"^https?://", path) else self.base_url.rstrip("/") + "/" + path.lstrip("/")

    def origin_allowed(self, url: str) -> bool:
        if url.startswith(("data:", "blob:", "about:")):
            return True
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.netloc}" in self.allowed_origins

    def secrets(self) -> list[str]:
        """Values that came from the environment: never written anywhere."""
        out = []
        for name in sorted(set(ENV_RE.findall(json.dumps([self.login, self.flows])))):
            v = os.environ.get(name)
            if v:
                out.append(v)
        return out


def _origin(url: str) -> str:
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.netloc:
        raise TargetError(f"base_url must be http(s)://host[:port], got {url!r}")
    return f"{p.scheme}://{p.netloc}"


def resolve_env(value: str) -> str:
    def sub(m):
        if m.group(1) not in os.environ:
            raise TargetError(f"environment variable {m.group(1)} is not set (credentials are never stored in targets)")
        return os.environ[m.group(1)]
    return ENV_RE.sub(sub, value)


def _check_steps(steps, where):
    if not isinstance(steps, list):
        raise TargetError(f"{where}: steps must be a list")
    for i, s in enumerate(steps):
        if not isinstance(s, dict) or s.get("do") not in STEP_KINDS:
            raise TargetError(f"{where}[{i}]: 'do' must be one of {sorted(STEP_KINDS)}")


def load(path: str | Path, base_url: str | None = None) -> Target:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return from_dict(data, base_url)


def from_dict(data: dict, base_url: str | None = None) -> Target:
    for k in ("id", "name", "base_url", "authorization", "entry"):
        if k not in data:
            raise TargetError(f"target is missing '{k}'")
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,60}", data["id"]):
        raise TargetError("id: lower-case letters, digits and '-' only")
    auth = data["authorization"]
    if not isinstance(auth, dict) or not all(str(auth.get(k, "")).strip() for k in ("basis", "granted_by", "environment")):
        raise TargetError("authorization needs basis, granted_by and environment: SCOUT analyses only systems "
                          "it is allowed to (own system, vendor demo, written permission)")
    if auth["environment"] not in ALLOWED_ENVIRONMENTS:
        raise TargetError(f"environment {auth['environment']!r} refused: only {sorted(ALLOWED_ENVIRONMENTS)}; "
                          "SCOUT never analyses production")
    url = base_url or resolve_env(data["base_url"])
    origins = data.get("allowed_origins") or [_origin(url)]
    if _origin(url) not in origins:
        raise TargetError("base_url origin must be in allowed_origins")
    mode = data.get("mode", "read_only")
    if mode not in MODES:
        raise TargetError(f"mode must be one of {sorted(MODES)}")
    if mode == "demo_writes" and auth["environment"] == "staging":
        raise TargetError("demo_writes only in local/demo/test environments")
    _check_steps(data.get("login", []), "login")
    for f in data.get("flows", []):
        if not f.get("id"):
            raise TargetError("every flow needs an id")
        _check_steps(f.get("steps"), f"flow {f['id']}")
    return Target(id=data["id"], name=data["name"], base_url=url, authorization=auth,
                  allowed_origins=origins, entry=list(data["entry"]), mode=mode,
                  limits=data.get("limits", {}), viewport=data.get("viewport", {"width": 1280, "height": 800}),
                  nav_selectors=data.get("nav_selectors", []), skip_names=data.get("skip_names", []),
                  login=data.get("login", []), login_allows_writes=bool(data.get("login_allows_writes")),
                  flows=data.get("flows", []), notes=data.get("notes", ""), publish=_publish(data, auth))


def _publish(data: dict, auth: dict) -> dict:
    p = {"screenshots": False, "aria": False, **data.get("publish", {})}
    if (p["screenshots"] or p["aria"]) and auth.get("basis") != "own":
        raise TargetError("publish screenshots/aria only for our own systems (authorization.basis 'own'): "
                          "the knowledge store is in a public repository")
    return p
