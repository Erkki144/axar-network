"""C1b: scoped, immutable internal event estimate revisions. No booking or posting."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Annotated
from uuid import uuid4

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import catering_preview, services
from .models import CateringDraft, CateringDraftRevision, Location, Warehouse


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def digest(obj) -> str:
    return hashlib.sha256(canonical(obj).encode()).hexdigest()


class SaveIn(catering_preview.Strict):
    draft_id: Annotated[str, Field(min_length=36, max_length=36)] | None = None
    expected_revision: Annotated[int, Field(strict=True, ge=0, le=2**31-2)]
    request_key: Annotated[str, Field(min_length=8, max_length=64, pattern=r"^[a-zA-Z0-9-]+$")]
    title: Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[^\x00-\x1f\x7f]*\S[^\x00-\x1f\x7f]*$")]
    preview: catering_preview.PreviewIn
    estimate_hash: Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


def _scope(who, location: int):
    visible = who.visible_locations()
    if visible is not None and location not in visible:
        raise services.NotFound("catering draft not found")


def draft(s: Session, who, ident: str) -> CateringDraft:
    row = s.scalar(select(CateringDraft).where(CateringDraft.tenant_id == who.tenant_id,
                                               CateringDraft.id == ident))
    if row is None:
        raise services.NotFound("catering draft not found")
    _scope(who, row.location_id)
    return row


def _latest(s: Session, d: CateringDraft) -> CateringDraftRevision | None:
    return s.scalar(select(CateringDraftRevision).where(CateringDraftRevision.tenant_id == d.tenant_id,
        CateringDraftRevision.draft_id == d.id).order_by(CateringDraftRevision.revision.desc()).limit(1))


def _verified_payload(r: CateringDraftRevision) -> dict:
    try:
        payload = json.loads(r.payload_json)
        if digest(payload) != r.payload_hash or payload["title"] != r.title or payload["request"]["event_date"] != r.event_date.isoformat():
            raise ValueError("snapshot mismatch")
        if catering_preview.estimate_hash(payload["estimate"]) != payload["estimate"]["estimate_hash"]:
            raise ValueError("estimate mismatch")
        return payload
    except (ValueError, KeyError, TypeError):
        raise services.Conflict("catering draft evidence could not be verified") from None


def result(d: CateringDraft, r: CateringDraftRevision, *, include_payload: bool = True) -> dict:
    payload = _verified_payload(r)
    out = {"draft_id": d.id, "revision_id": r.id, "revision": r.revision,
           "location_id": d.location_id, "warehouse_id": d.warehouse_id, "title": r.title,
           "event_date": r.event_date.isoformat(), "guests": payload["request"]["guests"],
           "status": "estimate_draft", "snapshot_hash": r.payload_hash,
           "created_by": r.created_by, "created_at": r.created_at.isoformat(),
           "net_cents": payload["estimate"]["net_cents"], "gross_cents": payload["estimate"]["gross_cents"],
           "gross_per_guest_cents": payload["estimate"]["gross_per_guest_cents"],
           "missing_costs": payload["estimate"]["missing_costs"],
           "estimated_result_cents": payload["estimate"]["estimated_result_cents"]}
    if include_payload:
        out.update({"request": payload["request"], "estimate": payload["estimate"]})
    return out


def _replay(s, who, body, request_hash):
    row = s.scalar(select(CateringDraftRevision).where(CateringDraftRevision.tenant_id == who.tenant_id,
                                                        CateringDraftRevision.request_key == body.request_key))
    if row is None:
        return None
    d = draft(s, who, row.draft_id)
    if row.request_hash != request_hash or row.created_by != who.staff_id:
        raise services.Conflict("catering draft request key already used")
    return result(d, row)


def save(s: Session, who, body: SaveIn, wh: Warehouse, now: datetime, timezone: str):
    title = body.title.strip()
    if not title or len(title.casefold()) > 500:
        raise services.Conflict("invalid event title")
    if wh.tenant_id != who.tenant_id or wh.id != body.preview.warehouse_id:
        raise services.NotFound("warehouse not found")
    _scope(who, wh.location_id)
    # Serialize edits on the existing mutable location row. Header/revisions are insert-only.
    if s.scalar(select(Location.id).where(Location.tenant_id == who.tenant_id,
            Location.id == wh.location_id).with_for_update()) is None:
        raise services.NotFound("location not found")
    req = digest({**body.model_dump(mode="json", exclude={"request_key"}), "title": title})
    old_answer = _replay(s, who, body, req)
    if old_answer is not None:
        return old_answer, False
    if body.draft_id:
        d = draft(s, who, body.draft_id)
        if (d.location_id, d.warehouse_id) != (wh.location_id, wh.id):
            raise services.Conflict("warehouse of a saved draft cannot be changed; create a new draft")
        current = _latest(s, d)
        if current is None or current.revision != body.expected_revision:
            raise services.Conflict("catering draft changed; refresh")
        revision = current.revision + 1
    else:
        if body.expected_revision != 0:
            raise services.Conflict("new draft must start at revision zero")
        d = CateringDraft(id=str(uuid4()), tenant_id=who.tenant_id, warehouse_id=wh.id,
                          location_id=wh.location_id, created_by=who.staff_id, created_at=now)
        revision = 1
    estimate = catering_preview.preview(s,who.tenant_id,body=body.preview,warehouse=wh,now=now,timezone=timezone)
    if estimate["estimate_hash"] != body.estimate_hash:
        raise services.Conflict("menu estimate changed; calculate again before saving")
    payload = {"title": title, "request": body.preview.model_dump(mode="json"), "estimate": estimate}
    rec = CateringDraftRevision(id=str(uuid4()), tenant_id=who.tenant_id, draft_id=d.id, revision=revision,
        title=title, title_search=title.casefold(), event_date=body.preview.event_date, payload_json=canonical(payload),
        payload_hash=digest(payload), request_key=body.request_key, request_hash=req, created_by=who.staff_id, created_at=now)
    try:
        if revision==1:
            s.add(d); s.flush()
        s.add(rec);s.flush()
    except IntegrityError:
        s.rollback()
        old_answer = _replay(s, who, body, req)
        if old_answer is not None:
            return old_answer, False
        raise services.Conflict("catering draft changed; refresh") from None
    return result(d,rec),True


def listing(s: Session, who, q: str | None, limit: int, *, when: str = "all", today=None):
    R,D=CateringDraftRevision,CateringDraft
    latest=select(R.draft_id,func.max(R.revision).label("revision")).where(
        R.tenant_id==who.tenant_id).group_by(R.draft_id).subquery()
    stmt=(select(D,R).join(R,(R.tenant_id==D.tenant_id)&(R.draft_id==D.id))
        .join(latest,(latest.c.draft_id==D.id)&(latest.c.revision==R.revision))
        .where(D.tenant_id==who.tenant_id))
    visible=who.visible_locations()
    if visible is not None:
        stmt=stmt.where(D.location_id.in_(visible))
    if q and q.strip():
        stmt=stmt.where(R.title_search.contains(q.strip().casefold(),autoescape=True))
    order=(R.created_at.desc(),R.id.desc())
    if when=="upcoming":                       # the nearest event first: it is the one being worked on
        stmt,order=stmt.where(R.event_date>=today),(R.event_date,R.title_search,R.id)
    elif when=="past":
        stmt,order=stmt.where(R.event_date<today),(R.event_date.desc(),R.title_search,R.id)
    return [result(d,r,include_payload=False) for d,r in s.execute(stmt.order_by(*order).limit(limit))]


def used_sections(s: Session, who) -> dict[int, str]:
    """The course each dish stood in the last time an event had it: where it is offered to go the next time."""
    R, D = CateringDraftRevision, CateringDraft
    stmt = select(R).join(D, (D.tenant_id == R.tenant_id) & (D.id == R.draft_id)).where(R.tenant_id == who.tenant_id)
    visible = who.visible_locations()
    if visible is not None:
        stmt = stmt.where(D.location_id.in_(visible))
    out: dict[int, str] = {}
    for r in s.scalars(stmt.order_by(R.created_at.desc(), R.revision.desc(), R.id.desc()).limit(100)):
        for line in json.loads(r.payload_json).get("request", {}).get("lines", []):
            if line.get("section"):
                out.setdefault(line["product_id"], line["section"])
    return out


def detail(s: Session, who, ident: str, revision: int | None):
    d=draft(s,who,ident)
    if revision is None:
        r=_latest(s,d)
    else:
        r=s.scalar(select(CateringDraftRevision).where(CateringDraftRevision.tenant_id==d.tenant_id,
            CateringDraftRevision.draft_id==d.id,CateringDraftRevision.revision==revision))
    if r is None:
        raise services.NotFound("catering revision not found")
    return result(d,r)


def history(s: Session, who, ident: str, limit: int):
    d=draft(s,who,ident)
    return [result(d,r,include_payload=False) for r in s.scalars(select(CateringDraftRevision).where(
        CateringDraftRevision.tenant_id==d.tenant_id,CateringDraftRevision.draft_id==d.id
        ).order_by(CateringDraftRevision.revision.desc()).limit(limit))]
