"""What a place or a till was called at a moment (F144).

The office may give both a new name. A receipt printed again must still say what the first one said, so the old
name is read from the log of the change, as ``auth.name_at`` does for people (F112).
"""

from __future__ import annotations

import json
import re
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AuthEvent, Location, Register

_TEXT = r'("(?:[^"\\]|\\.)*")'
# The old name stands at the start of the row. It is read from there and not with json.loads, because rows from
# before F147 were cut at 300 characters and are not whole JSON.
_WAS = {Location: ("location.changed", re.compile(r'\{"location_id": (\d+), "before": ' + _TEXT)),
        Register: ("register.changed", re.compile(r'\{"register_id": (\d+), "before": \{"id": \d+, "code": '
                                                  + _TEXT.replace("(", "(?:", 1) + r', "name": ' + _TEXT))}


def name_at(s: Session, place: Location | Register, at: datetime) -> str:
    event, was = _WAS[type(place)]
    for detail in s.scalars(select(AuthEvent.detail).where(
            AuthEvent.tenant_id == place.tenant_id, AuthEvent.event == event, AuthEvent.at > at)
            .order_by(AuthEvent.id)):
        m = was.match(detail or "")
        if m and int(m[1]) == place.id:
            return json.loads(m[2])
    return place.name


def line_at(register: Register, at: datetime, s: Session) -> str:
    """„Koht · Kassa“ as a receipt of that moment has it."""
    return f"{name_at(s, register.location, at)} · {name_at(s, register, at)}"
