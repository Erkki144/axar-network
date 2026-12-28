"""R3 pilot: untrusted extracted data -> human-reviewed receiving draft payload.

No OCR engine, uploaded file store, network request, learned mapping or stock write
is performed here. The digest is caller-supplied provenance, not proof of an
archived original. Missing/ambiguous values stay missing. Existing receiving
and physical checks remain the only path to a ledger posting.
"""
from datetime import date
from fractions import Fraction
from hashlib import sha256
import json
import re
from typing import Annotated, Literal

from pydantic import Field
from sqlalchemy import select

from . import ai_gateway, receiving, receiving_text, services
from .models import Item, ItemPack, Warehouse

Text = Annotated[str, Field(min_length=1, max_length=200)]
Cents = Annotated[int, Field(strict=True, ge=0, le=100_000_000)]
Id = ai_gateway.Id
Digest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]


class ExtractedLine(ai_gateway.Input):
    source_text: Annotated[str, Field(min_length=1, max_length=500)]
    name: Text | None
    code: Annotated[str, Field(max_length=64)] | None
    barcode: Annotated[str, Field(max_length=32)] | None
    quantity: Annotated[str, Field(max_length=24)] | None
    unit: Annotated[str, Field(max_length=12)] | None
    net_cents: Cents | None
    vat_rate_bp: Annotated[int, Field(strict=True, ge=0, le=10000)] | None


class Extraction(ai_gateway.Input):
    source_sha256: Digest
    supplier_id: Id
    warehouse_id: Id
    doc_type: Literal["delivery_note", "invoice"] | None
    doc_no: Annotated[str, Field(min_length=1, max_length=64)] | None
    doc_date: ai_gateway.Day | None
    paper_net_cents: Cents | None
    freight_cents: Cents | None
    lines: Annotated[list[ExtractedLine], Field(min_length=1, max_length=500)]
    ocr_text: Annotated[str, Field(max_length=128000)] | None = None
    initial_ocr_text: Annotated[str, Field(max_length=128000)] | None = None
    ocr_resolution_note: Annotated[str, Field(max_length=500)] | None = None


class TextInput(ai_gateway.Input):
    text: Annotated[str, Field(min_length=1, max_length=128000)]


def parse_text(who, settings, body):
    ai_gateway.require_owner(who, settings)
    return receiving_text.parse(body.text)


class Choice(ai_gateway.Input):
    line_no: Id
    item_id: Id
    confirmed: bool
    vat_recoverable: bool
    remember_name: bool = False


class Prepare(ai_gateway.Input):
    extraction: Extraction
    preview_hash: Digest
    choices: Annotated[list[Choice], Field(min_length=1, max_length=500)]
    document_confirmed: bool


class InvalidExtraction(services.DomainError):
    status_code = 422
    code = "invalid_receiving_extraction"


def amount(line):
    if not line.quantity or not re.fullmatch(r"[0-9]{1,12}(?:[.,][0-9]{1,6})?", line.quantity):
        return None
    unit = receiving.UNITS.get((line.unit or "").casefold())
    if not unit or unit[0] == "pct":
        return None
    dim, factor = unit
    micro = Fraction(line.quantity.replace(",", ".")) * factor * 1_000_000
    if micro.denominator != 1 or not 1 <= micro <= 10**15:
        return None
    return {"uom": {"mass": "kg", "vol": "l", "count": "pcs"}[dim], "qty_micro": int(micro)}


def preview(s, who, settings, body):
    ai_gateway.require_owner(who, settings)
    if s.scalar(select(Warehouse.id).where(Warehouse.id == body.warehouse_id,
                                           Warehouse.tenant_id == who.tenant_id)) is None:
        raise services.NotFound("warehouse not found")
    matches = receiving.match_lines(s, who.tenant_id, body.supplier_id,
                                    [{"name": ln.name, "code": ln.code, "barcode": ln.barcode}
                                     for ln in body.lines])
    # Resolve candidate labels in batches, never fetch other companies' goods.
    # A known base-unit item may be prefilled, but every row remains unchecked.
    targets=[([{"item_id":m["item_id"],"pack_id":m["pack_id"],"relation":"known","differs":[]}]
              if m["status"]=="matched" else m["candidates"]) for m in matches]
    ids={c["item_id"] for group in targets for c in group}
    packs={c["pack_id"] for group in targets for c in group if c["pack_id"] is not None}
    items={i.id:i for i in s.scalars(select(Item).where(Item.tenant_id==who.tenant_id,
        Item.id.in_(ids),Item.active.is_(True)))} if ids else {}
    pack_rows={p.id:p for p in s.scalars(select(ItemPack).where(ItemPack.tenant_id==who.tenant_id,
        ItemPack.id.in_(packs),ItemPack.active.is_(True)))} if packs else {}
    rows = []
    issues = []
    ocr=receiving_text.parse(body.ocr_text) if body.ocr_text is not None else None
    if ocr and (ocr["unparsed_lines"] or len(ocr["lines"]) != len(body.lines)) and not (body.ocr_resolution_note or "").strip():
        issues.append("unparsed_text_needs_resolution")

    if not body.doc_type or not body.doc_no or not body.doc_no.strip() or not body.doc_date:
        issues.append("document_header_missing")
    elif body.doc_date:
        try:
            date.fromisoformat(body.doc_date)
        except ValueError:
            issues.append("document_date_invalid")
    if body.doc_type == "invoice":
        issues.append("invoice_requires_existing_receipt_reconciliation")
    if body.paper_net_cents is None or body.freight_cents is None or any(x.net_cents is None for x in body.lines):
        issues.append("amount_missing")
    elif body.paper_net_cents != sum(x.net_cents for x in body.lines) + body.freight_cents:
        issues.append("total_mismatch")
    for n, (line, match,candidates) in enumerate(zip(body.lines, matches,targets), 1):
        problems = []
        qty = amount(line)
        if qty is None:
            problems.append("quantity_or_base_unit_unresolved")
        if not (line.name or line.code or line.barcode):
            problems.append("identity_missing")
        if line.vat_rate_bp is None or line.net_cents is None:
            problems.append("amount_or_tax_missing")
        resolved=[]
        for c in candidates:
            it=items.get(c["item_id"])
            pack=pack_rows.get(c["pack_id"])
            if it is None or (c["pack_id"] is not None and (pack is None or pack.item_id!=it.id)):
                continue
            resolved.append({"item_id":it.id,"name":it.name,"sku":it.sku,"uom":it.uom,
                "relation":c["relation"],"differs":c["differs"],"compatible_base_unit":qty is not None and it.uom==qty["uom"],
                "pack":None if pack is None else {"id":pack.id,"name":pack.name,"qty_micro":pack.qty_micro}})
        prefill=resolved[0]["item_id"] if match["status"]=="matched" and len(resolved)==1 and resolved[0]["compatible_base_unit"] and resolved[0]["pack"] is None else None
        rows.append({"line_no": n, "source": line.model_dump(), "base_quantity": qty,
                     "match": match, "suggestions":resolved,"prefill_item_id":prefill, "issues": problems, "confirmed": False})
    result = {"extraction": body.model_dump(), "rows": rows, "issues": issues,
              "status": "review_required", "original_archived": False}
    digest = sha256(json.dumps(result, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":")).encode()).hexdigest()
    return {**result, "preview_hash": digest}


def prepare(s, who, settings, body):
    p = preview(s, who, settings, body.extraction)
    if p["preview_hash"] != body.preview_hash:
        raise InvalidExtraction("preview changed; inspect it again")
    if not body.document_confirmed or not all(c.confirmed for c in body.choices):
        raise InvalidExtraction("explicit human confirmation required")
    if p["issues"] or any(row["issues"] for row in p["rows"]):
        raise InvalidExtraction("unresolved extraction fields")
    choices = {c.line_no: c for c in body.choices}
    if len(choices) != len(body.choices) or set(choices) != set(range(1, len(p["rows"]) + 1)):
        raise InvalidExtraction("confirm every single line exactly once")
    items = {i.id: i for i in s.scalars(select(Item).where(
        Item.tenant_id == who.tenant_id, Item.active.is_(True),
        Item.id.in_([c.item_id for c in choices.values()])))}
    result = []
    selection = []
    for row in p["rows"]:
        c = choices[row["line_no"]]
        item = items.get(c.item_id)
        q = row["base_quantity"]
        if item is None or item.uom != q["uom"]:
            raise InvalidExtraction("selected item's base unit or availability differs")
        ln = row["source"]
        if c.remember_name and not receiving.name_key(ln["name"]):
            raise InvalidExtraction("a remembered supplier name is required")
        selection.append({"line_no":row["line_no"],"item_id":item.id,"sku":item.sku,"name":item.name,
                          "uom":item.uom,"qty_micro":q["qty_micro"]})
        result.append({"item_id": item.id, "qty_micro": q["qty_micro"],
                       "net_cents": ln["net_cents"], "vat_rate_bp": ln["vat_rate_bp"],
                       "vat_recoverable": c.vat_recoverable, "supplier_name": ln["name"],
                       "supplier_code": ln["code"], "remember_name": c.remember_name})
    e = body.extraction
    selection_hash = sha256(json.dumps(selection, sort_keys=True, ensure_ascii=False, separators=(",",":")).encode()).hexdigest()
    return {"status": "draft_payload_only", "original_archived": False,
            "selection":selection,"selection_hash":selection_hash,
            "source_sha256": e.source_sha256, "preview_hash": body.preview_hash,
            "draft": {"supplier_id": e.supplier_id, "warehouse_id": e.warehouse_id,
                      "doc_type": e.doc_type, "doc_no": e.doc_no, "doc_date": e.doc_date,
                      "paper_net_cents": e.paper_net_cents, "freight_cents": e.freight_cents,
                      "review": True, "lines": result}}
