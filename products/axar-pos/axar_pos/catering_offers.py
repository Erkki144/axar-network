"""The offer a client gets: up to three saved event versions side by side, with who, when, until when and on what terms.

Every version is kept as it was printed. A person marks what happened to it: sent, accepted, declined. What was
accepted is never written over: a later change is a new version with its reason, and needs a new acceptance.
Nothing here sends a message, takes money, reserves a day or moves stock. All sums are worked out here, in cents.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import uuid4
from zoneinfo import ZoneInfo

from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import allergens, catering_drafts, catering_offer, catering_preview, dishes, journal, services
from .catering_drafts import canonical, digest
from .models import CateringDraft, CateringDraftRevision, CateringOfferMark, CateringOfferRevision, Location, Staff, Tenant
from .money import vat_from_gross

Key = Annotated[str, Field(min_length=8, max_length=64, pattern=r"^[a-zA-Z0-9-]+$")]
Uuid = Annotated[str, Field(min_length=36, max_length=36)]
Name = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[^\x00-\x1f\x7f]*\S[^\x00-\x1f\x7f]*$")]
Line = Annotated[str, Field(max_length=200, pattern=r"^[^\x00-\x1f\x7f]*$")]
Text = Annotated[str, Field(max_length=4000, pattern=r"^[^\x00-\x09\x0b-\x1f\x7f]*$")]
Clock = Annotated[str, Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")]
Strict = catering_preview.Strict
SERVICE = ("buffet", "plated", "coffee", "standing", "delivery", "other")


class Option(Strict):
    draft_id: Uuid
    revision: catering_preview.Id


class Client(Strict):
    name: Name
    contact: Line = ""
    email: Line = ""
    phone: Line = ""
    reg_code: Line = ""
    address: Line = ""


class Seller(Strict):
    name: Name
    reg_code: Line = ""
    vat_no: Line = ""
    address: Line = ""
    phone: Line = ""
    email: Line = ""
    bank_account: Line = ""


class Fee(Strict):
    name: Name
    gross_cents: Annotated[int, Field(strict=True, ge=1, le=100_000_000)]
    tax_category: Literal["standard", "reduced", "zero"] = "standard"


class SumsIn(Strict):
    """What the sums of an offer depend on; the rest of the page is words."""
    options: Annotated[list[Option], Field(min_length=1, max_length=3)]
    fees: Annotated[list[Fee], Field(max_length=10)] = Field(default_factory=list)
    advance_bp: Annotated[int, Field(strict=True, ge=0, le=10_000)] = 0


class OfferIn(Strict):
    offer_id: Uuid | None = None
    expected_revision: Annotated[int, Field(strict=True, ge=0, le=2**31 - 2)]
    request_key: Key
    options: Annotated[list[Option], Field(min_length=1, max_length=3)]
    client: Client
    seller: Seller
    valid_until: date
    starts: Clock | None = None
    ends: Clock | None = None
    venue: Line = ""
    service: Literal["buffet", "plated", "coffee", "standing", "delivery", "other"] | None = None
    intro: Text = ""
    terms: Text = ""
    fees: Annotated[list[Fee], Field(max_length=10)] = Field(default_factory=list)
    advance_bp: Annotated[int, Field(strict=True, ge=0, le=10_000)] = 0
    advance_until: date | None = None
    balance_days: Annotated[int, Field(strict=True, ge=0, le=90)] = 7
    change_reason: Line = ""


class MarkIn(Strict):
    revision: catering_preview.Id
    request_key: Key
    kind: Literal["sent", "accepted", "declined"]
    on_date: date
    draft_id: Uuid | None = None                     # the option chosen
    person: Line = ""                                # who confirmed it on the client's side
    note: Line = ""


def _today(now: datetime, timezone: str) -> date:
    return now.astimezone(ZoneInfo(timezone)).date()


def _rows(s: Session, tenant_id: str, offer_id: str) -> list[CateringOfferRevision]:
    R = CateringOfferRevision
    return list(s.scalars(select(R).where(R.tenant_id == tenant_id, R.offer_id == offer_id).order_by(R.revision)))


def _seen(s: Session, who, offer_id: str) -> list[CateringOfferRevision]:
    rows = _rows(s, who.tenant_id, offer_id)
    visible = who.visible_locations()
    if not rows or (visible is not None and rows[0].location_id not in visible):
        raise services.NotFound("catering offer not found")
    return rows


def _payload(r: CateringOfferRevision) -> dict:
    payload = json.loads(r.payload_json)
    if digest(payload) != r.payload_hash:
        raise services.Conflict("catering offer evidence could not be verified")
    return payload


def _marks(s: Session, tenant_id: str, offer_ids) -> dict[str, list[CateringOfferMark]]:
    M, out = CateringOfferMark, {}
    for m in s.scalars(select(M).where(M.tenant_id == tenant_id, M.offer_id.in_(offer_ids)).order_by(M.seq)):
        out.setdefault(m.offer_id, []).append(m)
    return out


def _state(revision: int, marks: list[CateringOfferMark]) -> str:
    """Of this one version: a new version starts as a draft again, whatever was said of the one before."""
    mine = [m.kind for m in marks if m.revision == revision]
    return mine[-1] if mine else "draft"


def _lock(s: Session, tenant_id: str, location_id: int) -> None:
    if s.scalar(select(Location.id).where(Location.tenant_id == tenant_id, Location.id == location_id).with_for_update()) is None:
        raise services.NotFound("location not found")


def _allergens(s: Session, tenant_id: str, estimate: dict, on: date) -> dict[int, dict]:
    ids = {r["product_id"] for r in estimate["menu"]}
    return {p["product_id"]: {"contains": [c["code"] for c in p["contains"]], "known": p["linked"] and not p["unchecked"]}
            for p in allergens.overview(s, tenant_id, on)["products"] if p["product_id"] in ids}


def _sums(s: Session, who, body: OfferIn | SumsIn) -> tuple[dict, dict, int]:
    """The options with every sum, what only we see of them, and the place."""
    if len({o.draft_id for o in body.options}) != len(body.options):
        raise services.Conflict("the same event is twice in the offer")
    found = [catering_drafts.detail(s, who, o.draft_id, o.revision) for o in body.options]
    if len({(d["location_id"], d["event_date"]) for d in found}) != 1:
        raise services.Conflict("the options of one offer are at one place on one day")
    on, location_id = date.fromisoformat(found[0]["event_date"]), found[0]["location_id"]
    fees, fee_net = [], 0
    for f in body.fees:
        rate = services.tax_rate_for(s, f.tax_category, on)
        vat = vat_from_gross(f.gross_cents, rate)
        fee_net += f.gross_cents - vat
        fees.append({"name": f.name.strip(), "gross_cents": f.gross_cents, "vat_rate_bp": rate, "vat_cents": vat,
                     "net_cents": f.gross_cents - vat})
    options, internal = [], []
    for ask, d in zip(body.options, found, strict=True):
        shown = catering_offer.offer(s, who, ask.draft_id, ask.revision)
        known = _allergens(s, who.tenant_id, d["estimate"], on)
        looks = dishes.first_pictures(s, who.tenant_id, {r["product_id"] for r in d["estimate"]["menu"]})
        ids = {}
        for r in d["estimate"]["menu"]:
            ids.setdefault(r.get("section") or "other", []).append(r["product_id"])
        for sec in shown["sections"]:
            for line, pid in zip(sec["lines"], ids[sec["section"]], strict=True):
                line["allergens"] = known.get(pid, {"contains": [], "known": False})
                line["picture"] = looks.get(pid)
        by_rate = {v["vat_rate_bp"]: dict(v) for v in shown["vat"]}
        for f in fees:
            sums = by_rate.setdefault(f["vat_rate_bp"], {"vat_rate_bp": f["vat_rate_bp"], "net_cents": 0, "vat_cents": 0})
            sums["net_cents"] += f["net_cents"]
            sums["vat_cents"] += f["vat_cents"]
        gross = shown["gross_cents"] + sum(f["gross_cents"] for f in fees)
        advance = (gross * body.advance_bp + 5_000) // 10_000
        options.append({"draft_id": ask.draft_id, "title": shown["title"], "guests": shown["guests"], "sections": shown["sections"],
                        "menu_gross_cents": shown["gross_cents"], "menu_gross_per_guest_cents": shown["gross_per_guest_cents"],
                        "vat": [by_rate[k] for k in sorted(by_rate)], "gross_cents": gross,
                        "vat_cents": sum(v["vat_cents"] for v in by_rate.values()),
                        "net_cents": sum(v["net_cents"] for v in by_rate.values()),
                        "advance_cents": advance, "balance_cents": gross - advance})
        left = d["estimate"]["estimated_result_cents"]
        internal.append({"draft_id": ask.draft_id, "revision": ask.revision, "missing_costs": d["estimate"]["missing_costs"],
                         "result_cents": None if left is None else left + fee_net})
    return {"event_date": found[0]["event_date"], "fees": fees, "options": options}, {"options": internal}, location_id


def _sheet(s: Session, who, body: OfferIn) -> tuple[dict, dict, int]:
    """The client's page, what only we see of it, and the place."""
    sums, internal, location_id = _sums(s, who, body)
    given = body.model_dump(mode="json")
    sheet = {k: given[k] for k in ("client", "seller", "valid_until", "starts", "ends", "venue", "service", "intro", "terms",
                                   "advance_bp", "advance_until", "balance_days")}
    sheet |= {"company": s.get(Tenant, who.tenant_id).name, "place": s.get(Location, location_id).name} | sums
    return sheet, internal, location_id


def look(s: Session, who, body: SumsIn) -> dict:
    """The same sums as the saved offer will have, while it is being written. Nothing is kept."""
    return _sums(s, who, body)[0]


def _out(s: Session, who, r: CateringOfferRevision, rows, marks) -> dict:
    p = _payload(r)
    names = dict(s.execute(select(Staff.id, Staff.display_name).where(Staff.tenant_id == who.tenant_id)).all())
    changed, newer, on = [], [], date.fromisoformat(p["sheet"]["event_date"])
    for o, mine in zip(p["sheet"]["options"], p["internal"]["options"], strict=True):
        latest = catering_drafts.detail(s, who, mine["draft_id"], None)
        if latest["revision"] != mine["revision"]:
            newer.append({"draft_id": mine["draft_id"], "revision": latest["revision"]})
        then = {ln["name"]: ln["allergens"] for sec in o["sections"] for ln in sec["lines"]}
        d = catering_drafts.detail(s, who, mine["draft_id"], mine["revision"])
        now = _allergens(s, who.tenant_id, d["estimate"], on)
        changed += [row["name"] for row in d["estimate"]["menu"]
                    if now.get(row["product_id"], {"contains": [], "known": False}) != then[row["name"]]]
    return {"offer_id": r.offer_id, "number": r.number, "revision": r.revision, "latest_revision": rows[-1].revision,
            "location_id": r.location_id, "created_at": r.created_at.isoformat(), "state": _state(r.revision, marks),
            "sheet": p["sheet"], "request": p["request"], "internal": {**p["internal"], "newer": newer,
                                                                       "allergens_changed": sorted(set(changed))},
            "versions": [{"revision": x.revision, "created_at": x.created_at.isoformat(), "by": names.get(x.created_by, x.created_by),
                          "state": _state(x.revision, marks), "change_reason": x.change_reason} for x in reversed(rows)],
            "marks": [{"revision": m.revision, "kind": m.kind, "on_date": m.on_date.isoformat(), "draft_id": m.draft_id,
                       "person": m.person, "note": m.note, "by": names.get(m.created_by, m.created_by),
                       "created_at": m.created_at.isoformat()} for m in reversed(marks)]}


def detail(s: Session, who, offer_id: str, revision: int | None = None) -> dict:
    rows = _seen(s, who, offer_id)
    r = rows[-1] if revision is None else next((x for x in rows if x.revision == revision), None)
    if r is None:
        raise services.NotFound("catering offer not found")
    return _out(s, who, r, rows, _marks(s, who.tenant_id, [offer_id]).get(offer_id, []))


def _replay(s: Session, who, model, key: str, asked: str):
    row = s.scalar(select(model).where(model.tenant_id == who.tenant_id, model.request_key == key))
    if row is None:
        return None
    if row.request_hash != asked or row.created_by != who.staff_id:
        raise services.Conflict("catering offer request key already used")
    return row


def save(s: Session, who, body: OfferIn, now: datetime, timezone: str) -> tuple[dict, bool]:
    asked = digest(body.model_dump(mode="json", exclude={"request_key"}))
    sheet, internal, location_id = _sheet(s, who, body)
    _lock(s, who.tenant_id, location_id)
    old = _replay(s, who, CateringOfferRevision, body.request_key, asked)
    if old is not None:
        return detail(s, who, old.offer_id, old.revision), False
    today, event = _today(now, timezone), date.fromisoformat(sheet["event_date"])
    if event < today:
        raise services.Conflict("the event of this offer is over")
    if not today <= body.valid_until <= event:
        raise services.Conflict("an offer is valid from today until the event at the latest")
    if body.advance_bp and (body.advance_until is None or not today <= body.advance_until <= event):
        raise services.Conflict("give the day of the advance, from today until the event")
    if body.offer_id:
        rows = _seen(s, who, body.offer_id)
        last = rows[-1]
        if last.location_id != location_id:
            raise services.Conflict("the options of one offer are at one place on one day")
        if last.revision != body.expected_revision:
            raise services.Conflict("somebody changed this offer meanwhile")
        marks = _marks(s, who.tenant_id, [body.offer_id]).get(body.offer_id, [])
        if any(m.kind == "accepted" for m in marks) and not body.change_reason.strip():
            raise services.Conflict("an accepted offer is changed with a reason")
        offer_id, number, revision = last.offer_id, last.number, last.revision + 1
    else:
        if body.expected_revision != 0:
            raise services.Conflict("somebody changed this offer meanwhile")
        offer_id, revision = str(uuid4()), 1
        number = f"P{today.year}-{journal._counter(s, who.tenant_id, f'catering_offer:{today.year}', 1):04d}"
    payload = {"request": body.model_dump(mode="json", exclude={"request_key", "offer_id", "expected_revision", "change_reason"}),
               "sheet": sheet, "internal": internal}
    s.add(CateringOfferRevision(id=str(uuid4()), tenant_id=who.tenant_id, offer_id=offer_id, revision=revision, number=number,
                                location_id=location_id, valid_until=body.valid_until, change_reason=body.change_reason.strip(),
                                payload_json=canonical(payload), payload_hash=digest(payload), request_key=body.request_key,
                                request_hash=asked, created_by=who.staff_id, created_at=now))
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        raise services.Conflict("somebody changed this offer meanwhile") from None
    return detail(s, who, offer_id), True


def mark(s: Session, who, offer_id: str, body: MarkIn, now: datetime, timezone: str) -> tuple[dict, bool]:
    asked = digest({**body.model_dump(mode="json", exclude={"request_key"}), "offer": offer_id})
    rows = _seen(s, who, offer_id)
    _lock(s, who.tenant_id, rows[0].location_id)
    if _replay(s, who, CateringOfferMark, body.request_key, asked) is not None:
        return detail(s, who, offer_id), False
    rows = _seen(s, who, offer_id)                     # as it is now that nobody else can change it
    last, marks = rows[-1], _marks(s, who.tenant_id, [offer_id]).get(offer_id, [])
    if body.revision != last.revision:
        raise services.Conflict("somebody changed this offer meanwhile")
    state = _state(last.revision, marks)
    if state == body.kind == "accepted" and marks[-1].draft_id == body.draft_id:
        return detail(s, who, offer_id), False          # said twice: there is one acceptance, the first one
    if state in ("accepted", "declined"):
        raise services.Conflict("this version already has its answer; save a new version")
    if body.on_date > _today(now, timezone) or body.on_date < last.created_at.astimezone(ZoneInfo(timezone)).date():
        raise services.Conflict("the day of the answer is between the saving of the offer and today")
    if body.kind == "accepted":
        if body.draft_id not in {o["draft_id"] for o in _payload(last)["sheet"]["options"]}:
            raise services.Conflict("choose which option the client accepted")
        if not body.person.strip():
            raise services.Conflict("write who accepted the offer")
        if body.on_date > last.valid_until:
            raise services.Conflict("this offer is no longer valid; save a new version")
    s.add(CateringOfferMark(id=str(uuid4()), tenant_id=who.tenant_id, offer_id=offer_id, seq=len(marks) + 1, revision=last.revision,
                            kind=body.kind, on_date=body.on_date, draft_id=body.draft_id if body.kind == "accepted" else None,
                            person=body.person.strip(), note=body.note.strip(), request_key=body.request_key, request_hash=asked,
                            created_by=who.staff_id, created_at=now))
    try:
        s.flush()
    except IntegrityError:
        s.rollback()
        raise services.Conflict("somebody changed this offer meanwhile") from None
    return detail(s, who, offer_id), True


def of_events(s: Session, who, draft_ids: list[str], today: date) -> dict[str, dict]:
    """The newest offer each event stands in: its number, what became of it, until when it is valid."""
    R = CateringOfferRevision
    top = select(R.offer_id, func.max(R.revision).label("revision")).where(R.tenant_id == who.tenant_id).group_by(R.offer_id).subquery()
    stmt = select(R).join(top, (top.c.offer_id == R.offer_id) & (top.c.revision == R.revision)).where(R.tenant_id == who.tenant_id)
    visible = who.visible_locations()
    if visible is not None:
        stmt = stmt.where(R.location_id.in_(visible))
    rows = list(s.scalars(stmt.order_by(R.created_at, R.id)))
    marks, out = _marks(s, who.tenant_id, [r.offer_id for r in rows]), {}
    for r in rows:
        mine = marks.get(r.offer_id, [])
        state = _state(r.revision, mine)
        for o in _payload(r)["request"]["options"]:
            if o["draft_id"] in draft_ids:
                chosen = mine[-1].draft_id if state == "accepted" else None
                out[o["draft_id"]] = {"offer_id": r.offer_id, "number": r.number, "revision": r.revision, "event_revision": o["revision"], "state": state,
                                      "client": _payload(r)["request"]["client"]["name"],
                                      "valid_until": r.valid_until.isoformat(), "chosen": chosen in (None, o["draft_id"]),
                                      "expired": state in ("draft", "sent") and r.valid_until < today}
    return out


def _clients(s: Session, who) -> list[dict]:
    """Whom offers were made to before, the newest first and each name once: typed one time only."""
    R, out = CateringOfferRevision, {}
    stmt = select(R).where(R.tenant_id == who.tenant_id)
    visible = who.visible_locations()
    if visible is not None:
        stmt = stmt.where(R.location_id.in_(visible))
    for r in s.scalars(stmt.order_by(R.created_at.desc(), R.revision.desc(), R.id.desc()).limit(300)):
        client = _payload(r)["request"]["client"]
        out.setdefault(client["name"].strip().casefold(), client)
    return list(out.values())


def start(s: Session, who, draft_id: str, today: date) -> dict:
    """What a new offer begins with: the seller and the terms of the last offer of this place, so they are typed once."""
    d = catering_drafts.detail(s, who, draft_id, None)
    R = CateringOfferRevision
    last = s.scalar(select(R).where(R.tenant_id == who.tenant_id, R.location_id == d["location_id"]).order_by(R.created_at.desc(), R.id.desc()).limit(1))
    was = _payload(last)["request"] if last else {}
    others = [{"draft_id": x["draft_id"], "revision": x["revision"], "title": x["title"], "guests": x["guests"],
               "gross_per_guest_cents": x["gross_per_guest_cents"]}
              for x in catering_drafts.listing(s, who, None, 200, when="upcoming", today=today)
              if x["location_id"] == d["location_id"] and x["event_date"] == d["event_date"] and x["draft_id"] != draft_id]
    return {"draft": {k: d[k] for k in ("draft_id", "revision", "title", "guests", "event_date", "gross_per_guest_cents")},
            "clients": _clients(s, who), "same_day": others, "offer": of_events(s, who, [draft_id], today).get(draft_id),
            "rates": {k: services.tax_rate_for(s, k, date.fromisoformat(d["event_date"])) for k in ("standard", "reduced", "zero")},
            "seller": was.get("seller") or {"name": s.get(Tenant, who.tenant_id).name},
            "terms": was.get("terms", ""), "intro": was.get("intro", ""), "advance_bp": was.get("advance_bp", 0),
            "balance_days": was.get("balance_days", 7)}


def kitchen(s: Session, who, offer_id: str, draft_id: str) -> dict:
    """For the kitchen: what, how much, when and where, what it contains today. No price, no cost, no contract."""
    r, marks = _seen(s, who, offer_id)[-1], _marks(s, who.tenant_id, [offer_id]).get(offer_id, [])
    return _kitchen(s, who, r, draft_id, _state(r.revision, marks) == "accepted" and marks[-1].draft_id == draft_id)


def _kitchen(s: Session, who, r: CateringOfferRevision, draft_id: str, confirmed: bool) -> dict:
    p = _payload(r)
    ask = next((o for o in p["request"]["options"] if o["draft_id"] == draft_id), None)
    if ask is None:
        raise services.NotFound("catering offer not found")
    d = catering_drafts.detail(s, who, ask["draft_id"], ask["revision"])
    e, sheet = d["estimate"], p["sheet"]
    known = _allergens(s, who.tenant_id, e, date.fromisoformat(d["event_date"]))
    return {"number": r.number, "revision": r.revision, "confirmed": confirmed,
            "title": d["title"], "event_date": d["event_date"], "guests": d["guests"], "client": sheet["client"]["name"],
            "contact": sheet["client"]["contact"], "phone": sheet["client"]["phone"],
            **{k: sheet[k] for k in ("place", "starts", "ends", "venue", "service")},
            "sections": [{"section": k, "lines": [{"product_id": x["product_id"], "name": x["name"], "quantity": x["quantity"],
                                                   "allergens": known.get(x["product_id"], {"contains": [], "known": False})}
                                                  for x in e["menu"] if (x.get("section") or "other") == k]}
                         for k in catering_preview.SECTIONS if any((x.get("section") or "other") == k for x in e["menu"])],
            "goods": [{"name": g["name"], "uom": g["uom"], "required_micro": g["required_micro"]} for g in e["goods"]]}


def for_cooks(s: Session, who, today: date) -> list[dict]:
    """The events a client has confirmed, from today on, at this person's place: the dishes and portions.
    What the client confirmed stands until something newer is confirmed: a new version being written only marks it
    ``changing``. The client's name and phone stay in the office."""
    M, D, V = CateringOfferMark, CateringDraft, CateringDraftRevision
    stmt = (select(M.offer_id).join(D, (D.tenant_id == M.tenant_id) & (D.id == M.draft_id))
            .where(M.tenant_id == who.tenant_id, M.kind == "accepted",
                   select(V.id).where(V.tenant_id == M.tenant_id, V.draft_id == M.draft_id, V.event_date >= today).exists()).distinct())
    visible = who.visible_locations()
    if visible is not None:
        stmt = stmt.where(D.location_id.in_(visible))
    out = []
    offers = list(s.scalars(stmt))
    marks = _marks(s, who.tenant_id, offers)
    for offer_id in offers:
        rows, yes = _seen(s, who, offer_id), [m for m in marks[offer_id] if m.kind == "accepted"][-1]
        k = _kitchen(s, who, next(r for r in rows if r.revision == yes.revision), yes.draft_id, True)
        if k["event_date"] >= today.isoformat():
            out.append({"changing": rows[-1].revision != yes.revision} | {f: k[f] for f in ("number", "title", "event_date", "guests", "place", "starts", "ends", "venue", "service", "sections")})
    return sorted(out, key=lambda x: (x["event_date"], x["starts"] or "", x["number"]))
