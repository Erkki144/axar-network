"""One press, one piece of work (F116).

The office saved, the answer was lost on the way, the person pressed again: a second warehouse, pack, recipe
version, count or price proposal was made, or the form said "already exists" about the person's own work.

The office sends ``X-Form-Key`` with every write and the SAME key when it repeats a write whose answer it never got.
The key is written in the same transaction as the work: both are there or neither is. When it is already there the
work is not done again; the person gets the answer of the first time.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta

from fastapi import Request
from fastapi.routing import APIRoute
from sqlalchemy import delete, event, insert, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse, Response

from . import services
from .models import FormAnswer

KEEP = timedelta(days=2)
# These give a new secret each time and the old one dies: doing them again is right, keeping the answer is not.
AGAIN = {"/api/v1/admin/staff/{staff_id}/credentials", "/api/v1/admin/staff/{staff_id}/pin/generate",
         "/api/v1/admin/enrollment-codes", "/api/v1/admin/people/portal-invites"}
# Domain-idempotent but state-bound: repeat must recheck the currently published revision.
# Every row commits on its own with its own key: a repeat goes through the rows again and finishes what was left.
ROWS = {"/api/v1/admin/people/work-batch", "/api/v1/admin/people/clock-approve"}
LIVE_CHECK = {"/api/v1/inventory/catering/preview","/api/v1/inventory/catering/drafts","/api/v1/admin/people/access-templates","/api/v1/admin/people/team-clock/review","/api/v1/admin/people/team-clock/approve","/api/v1/admin/staff/{staff_id}/people-access", "/api/v1/admin/people/team-plan", "/api/v1/people/acknowledge", "/api/v1/admin/ai/read",
              "/api/v1/admin/ai/receiving/preview", "/api/v1/admin/ai/receiving/prepare", "/api/v1/admin/ai/receiving/parse-text", "/api/v1/admin/ai/transfers/parse-text", "/api/v1/admin/ai/transfers/preview", "/api/v1/admin/ai/transfers/prepare-intent", "/api/v1/admin/ai/transfers/confirm-intent", "/api/v1/admin/ai/transfers/confirm"}  # fresh evidence, never cached read
# Shown once and never stored: the repeated answer comes without it.
SECRET = {"/api/v1/admin/staff": ("pin",), "/api/v1/admin/staff/{staff_id}/return": ("pin",)}


class AlreadyDone(Exception):
    def __init__(self, status: int, answer):
        self.status, self.answer = status, answer


@dataclass
class Form:
    row: dict
    route: str
    written: bool = False           # in the open transaction
    done: bool = False              # committed


async def form_key(request: Request) -> tuple[str, str] | None:
    """The key and what was asked with it; the body is part of it, so a key never answers for another work."""
    # Archive uses its own source digest/domain idempotency. Do not read the
    # large body before its streaming limit, even with a form key.
    if request.url.path == "/api/v1/admin/ai/receiving/archive":
        return None
    key = request.headers.get("x-form-key", "")
    if not key or request.method == "GET":
        return None
    if not (8 <= len(key) <= 64 and all(ch.isascii() and (ch.isalnum() or ch == "-") for ch in key)):
        raise services.Conflict("the form key is not valid")
    url = f"{request.method} {request.url.path}?{request.url.query}\n".encode()
    return key, hashlib.sha256(url + await request.body()).hexdigest()


def begin(s: Session, request: Request, form: tuple[str, str] | None, *, tenant_id: str, staff_id: str,
          now: datetime) -> None:
    """Claim the key before the work. A second request with it waits here until the first has ended."""
    route = getattr(request.scope.get("route"), "path", "")
    if form is None or route in AGAIN or route in LIVE_CHECK or route in ROWS or not isinstance(request.scope.get("route"), OnceRoute):
        return
    key, asked = form
    f = Form({"tenant_id": tenant_id, "key": key, "staff_id": staff_id, "asked": asked, "created_at": now}, route)
    try:
        s.execute(insert(FormAnswer).values(**f.row))
    except IntegrityError:
        s.rollback()
        old = s.execute(select(FormAnswer.staff_id, FormAnswer.asked, FormAnswer.status, FormAnswer.answer)
                        .where(FormAnswer.tenant_id == tenant_id, FormAnswer.key == key)).one_or_none()
        s.rollback()
        if old is None or (old.staff_id, old.asked) != (staff_id, asked):
            raise services.Conflict("this form key was used for another work") from None
        if old.status is None:                  # the work is there; the server stopped before it kept the answer
            raise services.Conflict("this was already saved, open the page again") from None
        raise AlreadyDone(old.status, None if old.answer is None else json.loads(old.answer)) from None
    f.written = True
    s.info["form"] = f
    request.state.form = (s, f)


@event.listens_for(Session, "before_commit")
def _with_the_work(s: Session) -> None:
    """A service that rolled back and started over has lost the key: it goes with whatever is committed."""
    f = s.info.get("form")
    if f is None or f.done or f.written or s.get_nested_transaction() is not None:
        return
    try:
        s.execute(insert(FormAnswer).values(**f.row))
    except IntegrityError:
        raise services.Conflict("this was already saved, open the page again") from None
    f.written = True


@event.listens_for(Session, "after_commit")
def _is_done(s: Session) -> None:
    f = s.info.get("form")
    if f is not None and f.written:
        f.done = True


@event.listens_for(Session, "after_soft_rollback")
def _is_lost(s: Session, previous_transaction) -> None:
    f = s.info.get("form")
    if f is not None and not f.done and not previous_transaction.nested:
        f.written = False


async def _after(request: Request, response: Response | None) -> None:
    kept = getattr(request.state, "form", None)
    if kept and kept[1].done:
        await run_in_threadpool(_keep, *kept, response)


def _keep(s: Session, f: Form, response: Response | None) -> None:
    mine = (FormAnswer.tenant_id == f.row["tenant_id"], FormAnswer.staff_id == f.row["staff_id"])
    s.rollback()                                # whatever the answer read after its commit
    if response is None or response.status_code >= 300:
        # Refused, though something was committed (a note of the refusal): the next press is a new try.
        try:
            s.execute(delete(FormAnswer).where(*mine, FormAnswer.key == f.row["key"]))
            s.commit()
        finally:
            s.close()
        return
    answer = json.loads(response.body) if response.body else None
    if isinstance(answer, dict):
        answer = {k: None if k in SECRET.get(f.route, ()) else v for k, v in answer.items()}
    try:
        s.execute(update(FormAnswer).where(*mine, FormAnswer.key == f.row["key"]).values(
            status=response.status_code, answer=None if answer is None else json.dumps(answer, ensure_ascii=False)))
        s.execute(delete(FormAnswer).where(*mine, FormAnswer.created_at < f.row["created_at"] - KEEP))
        s.commit()
    finally:
        s.close()


class OnceRoute(APIRoute):
    """Keeps the answer of a write that came with a key."""

    def get_route_handler(self):
        original = super().get_route_handler()

        async def handle(request: Request) -> Response:
            try:
                response = await original(request)
            except AlreadyDone as e:
                return Response(status_code=e.status) if e.answer is None else JSONResponse(e.answer, e.status)
            except Exception:
                await _after(request, None)
                raise
            await _after(request, response)
            return response

        return handle
