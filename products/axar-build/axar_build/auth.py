"""Control-plane access: bearer tokens mapped to roles. Separate from POS identities.

AXAR_BUILD_TOKENS="name:role:sha256hex,name2:role:sha256hex"  (only SHA-256 hashes are configured)
Roles: viewer (read) < operator (send commands, cancel, run worker) < owner (kill switch, budget, approvals).
AXAR_BUILD_DEV=1 adds three local demo tokens (dev-owner, dev-operator, dev-viewer) - never in production.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass

ROLES = {"viewer": 1, "operator": 2, "owner": 3}
DEV_TOKENS = {"dev-owner": ("owner", "owner"), "dev-operator": ("operator", "operator"),
              "dev-viewer": ("viewer", "viewer")}


@dataclass(frozen=True)
class Who:
    name: str
    role: str

    def at_least(self, role: str) -> bool:
        return ROLES[self.role] >= ROLES[role]


def _configured(env) -> dict[str, tuple[str, str]]:
    out = {}
    for part in filter(None, (env.get("AXAR_BUILD_TOKENS") or "").split(",")):
        name, role, digest = part.strip().split(":")
        if role not in ROLES:
            raise ValueError(f"unknown role {role}")
        out[digest.lower()] = (name, role)
    return out


def resolve(token: str | None, env=os.environ) -> Who | None:
    if not token:
        return None
    if env.get("AXAR_BUILD_DEV") == "1" and token in DEV_TOKENS:
        name, role = DEV_TOKENS[token]
        return Who(name, role)
    digest = hashlib.sha256(token.encode()).hexdigest()
    for d, (name, role) in _configured(env).items():
        if hmac.compare_digest(d, digest):
            return Who(name, role)
    return None
