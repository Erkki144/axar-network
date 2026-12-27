"""First-run setup through the browser (no command line).

A brand-new installation has no company. The person who installed the server
sees a one-time SETUP CODE in the server's own output (or sets it with
``AXAR_POS_SETUP_CODE``). On ``/setup/`` they enter that code, the company
name, the first outlet with its tills, and the owner's office login. The
server then creates, in one go:

* the company (tenant), the outlet (location) with its default warehouse and
  its tills (registers);
* the owner with a password and a TOTP secret (shown once, for an
  authenticator app).

Setup works only while the database has no company at all. After the first
success it is closed for good; everything else is done in the office.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import unicodedata
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import auth
from .models import Location, Register, Tenant, Warehouse
from .services import Conflict, DomainError


class SetupClosed(Conflict):
    code = "setup_closed"


class SetupCodeInvalid(DomainError):
    status_code = 401
    code = "setup_code_invalid"


def setup_needed(s: Session) -> bool:
    return (s.scalar(select(func.count()).select_from(Tenant)) or 0) == 0


def tenant_slug(name: str) -> str:
    """Company id used at the office login: 'Mari Kohvik OÜ' -> 'mari-kohvik-ou'."""
    ascii_ = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_).strip("-")[:40]
    return slug or "firma"


def generated_code(secret_key: str) -> str:
    """The code to print when none was chosen. It comes from the server's own key, so all processes
    of one server print and accept the same one (F81), and nobody without the key can work it out."""
    key = base64.urlsafe_b64decode(secret_key)
    return hmac.new(key, b"axar-pos/first-run-setup", hashlib.sha256).hexdigest()[:8].upper()


def check_code(expected: str | None, given: str) -> None:
    if not expected or not hmac.compare_digest(expected.encode(), given.strip().encode()):
        raise SetupCodeInvalid("the setup code is wrong")


def run_setup(s: Session, *, company_name: str, location_name: str, register_names: list[str],
              owner_name: str, login: str, password: str, box: auth.SecretBox, pepper: bytes | None,
              now: datetime) -> tuple[Tenant, str]:
    """Create company, outlet, warehouse, tills and owner. Returns (tenant, TOTP secret)."""
    auth.check_password(password)
    if not setup_needed(s):
        raise SetupClosed("this installation is already set up; sign in to the office")
    tenant = Tenant(id=tenant_slug(company_name), name=company_name.strip())
    s.add(tenant)
    s.flush()
    loc = Location(tenant_id=tenant.id, code="L1", name=location_name.strip())
    s.add(loc)
    s.flush()
    s.add(Warehouse(tenant_id=tenant.id, location_id=loc.id, code="LADU1", name=f"{loc.name} ladu", is_default=True))
    for i, name in enumerate(register_names, start=1):
        s.add(Register(tenant_id=tenant.id, location_id=loc.id, code=f"K{i}", name=name.strip()))
    s.flush()
    # bootstrap_owner commits the whole unit (company + outlet + tills + owner).
    _, secret = auth.bootstrap_owner(s, tenant_id=tenant.id, tenant_name=tenant.name, owner_name=owner_name.strip(),
                                     login=login, password=password, pin=None, box=box, now=now, pepper=pepper)
    return tenant, secret
