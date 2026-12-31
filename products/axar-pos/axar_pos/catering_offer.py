"""What the client may see of one exact saved event estimate.

Built field by field from the saved snapshot: a cost, a margin, an ingredient, a stock figure or a
staff name is not here unless somebody adds it by name (test_catering_offer checks the whole answer).
It is a draft to print: nothing is sent, reserved or accepted.
"""
from __future__ import annotations

from sqlalchemy.orm import Session

from . import catering_drafts, services
from .catering_preview import SECTIONS
from .models import Location, Tenant


def offer(s: Session, who, ident: str, revision: int | None) -> dict:
    d = catering_drafts.detail(s, who, ident, revision)
    e = d["estimate"]
    if e["gross_cents"] is None:
        raise services.Conflict("a price is missing; the client offer needs a price on every line")
    by_rate: dict[int, dict] = {}
    for row in e["menu"]:
        sums = by_rate.setdefault(row["vat_rate_bp"], {"vat_rate_bp": row["vat_rate_bp"], "net_cents": 0, "vat_cents": 0})
        sums["net_cents"] += row["net_cents"]
        sums["vat_cents"] += row["vat_cents"]
    # An estimate saved before the courses has none: its lines stand under "Muu".
    sections = [{"section": key, "lines": [
        {"name": r["name"], "count": r["count"], "basis": r["basis"], "quantity": r["quantity"],
         "unit_gross_cents": r["unit_gross_cents"], "gross_cents": r["gross_cents"]}
        for r in e["menu"] if (r.get("section") or "other") == key]} for key in SECTIONS]
    return {"company": s.get(Tenant, who.tenant_id).name, "place": s.get(Location, d["location_id"]).name,
            "title": d["title"], "event_date": d["event_date"], "guests": d["guests"], "revision": d["revision"],
            "saved_at": d["created_at"], "status": "offer_draft",
            "sections": [x for x in sections if x["lines"]],
            "vat": [by_rate[k] for k in sorted(by_rate)],
            "net_cents": e["net_cents"], "vat_cents": e["vat_cents"], "gross_cents": e["gross_cents"],
            "gross_per_guest_cents": e["gross_per_guest_cents"]}
