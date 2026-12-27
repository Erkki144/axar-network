"""What a supplier owes back, and the credit note that settles it.

Two things are owed, and both are written down already: goods sent back (``supplier_returns``) and goods an
invoice charged but the receiving check did not find (``receiving_checks`` of a posted invoice). A delivery note
charges nothing, and its invoice is accepted for the received quantity only, so a note's own check owes nothing.

A credit note names the things it settles, each with its own amount. Each thing is settled by one live credit note.
Stock and cost do not move here: the goods left with the return, or never came. Where the credit differs from what
was owed, both amounts are kept and shown; the difference is not named a cost (owner gate 18.12)."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import inventory
from .inventory import Conflict, DuplicateDocument, InvalidInventory, NotFound
from .models import Item, Supplier, SupplierCredit, SupplierCreditLine, SupplierDocument, SupplierReturn
from .money import allocate_half_up

MAX_LINES = 200


def _live(s: Session, tenant_id: str) -> set[str]:
    L = SupplierCreditLine
    return set(s.scalars(select(L.source).where(L.tenant_id == tenant_id, L.active.is_(True))))


def owed(s: Session, tenant_id: str, *, supplier_id: int | None = None, warehouse_ids: set[int] | None = None,
         settled: bool = False) -> list[dict]:
    """Everything the suppliers owe back and no live credit note covers, oldest first. ``settled``: those too.
    ``source`` names a thing for good: ``return:<id>`` or ``claim:<document>:<line>``."""
    D = SupplierDocument
    here = [D.tenant_id == tenant_id, D.status == "posted", *([] if supplier_id is None else [D.supplier_id == supplier_id]),
            *([] if warehouse_ids is None else [D.warehouse_id.in_(warehouse_ids)])]
    out = []
    returns = s.execute(select(SupplierReturn, D).join(D, D.id == SupplierReturn.document_id).where(
        SupplierReturn.tenant_id == tenant_id, *here)).all()
    invoice_of = dict(inventory.invoices_of(s, tenant_id, {d.id for _, d in returns if d.doc_type == "delivery_note"}))
    invoices = {i.id: i for i in s.scalars(select(D).where(D.tenant_id == tenant_id, D.id.in_(set(invoice_of.values())),
                                                           D.status == "posted"))}
    for r, d in returns:
        inv = invoices.get(invoice_of.get(d.id))
        lines = ([x for x in inv.lines if x.note_id in (None, d.id)] if inv is not None else inventory.received_lines(s, d))
        same = [x for x in lines if x.item_id == r.item_id]
        qty, net = sum(x.qty_micro for x in same), sum(x.net_cents for x in same)
        out.append({"source": f"return:{r.id}", "kind": "return", "document": d, "item_id": r.item_id, "qty_micro": r.qty_micro,
                    "net_cents": allocate_half_up(net, r.qty_micro, qty) if qty else 0,    # at the price it was bought for
                    "stock_cents": r.value_cents, "paper": r.return_no, "date": r.business_date})
    reviewed = list(s.scalars(select(D).where(*here, D.doc_type == "invoice", D.review.is_(True))))
    checks = inventory.latest_checks(s, tenant_id, [d.id for d in reviewed])
    for d in reviewed:
        for ln in d.lines:
            c = checks.get(d.id, {}).get(ln.line_no)
            if c is not None and c.received_net_cents < ln.net_cents:
                out.append({"source": f"claim:{d.id}:{ln.line_no}", "kind": "claim", "document": d, "item_id": ln.item_id,
                            "qty_micro": max(ln.qty_micro - c.received_qty_micro, 0), "net_cents": ln.net_cents - c.received_net_cents,
                            "stock_cents": None, "paper": d.doc_no, "date": d.doc_date})
    if not settled:
        gone = _live(s, tenant_id)
        out = [x for x in out if x["source"] not in gone]
    items = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id, Item.id.in_({x["item_id"] for x in out})))}
    for x in out:
        d = x.pop("document")
        x.update(document_id=d.id, doc_no=d.doc_no, supplier_id=d.supplier_id, warehouse_id=d.warehouse_id,
                 name=items[x["item_id"]].name, uom=items[x["item_id"]].uom)
    return sorted(out, key=lambda x: (x["date"], x["doc_no"], x["source"]))


def _says(credit_no: str, credit_date: date, lines) -> tuple:
    return credit_no, credit_date, sorted(lines)


def create(s: Session, tenant_id: str, *, supplier_id: int, credit_no: str, credit_date: date, lines: list[tuple[str, int]],
           actor: str, now: datetime) -> tuple[SupplierCredit, bool]:
    """``lines``: (source, credited net). The same note once more, word for word, is the same note (False)."""
    credit_no = credit_no.strip()
    if not credit_no:
        raise InvalidInventory("credit note number is required")
    if not 1 <= len(lines) <= MAX_LINES or len({x for x, _ in lines}) != len(lines):
        raise InvalidInventory("name each thing the credit note settles once")
    if any(cents <= 0 for _, cents in lines):
        raise InvalidInventory("a credited amount is above zero")
    if s.scalar(select(Supplier.id).where(Supplier.id == supplier_id, Supplier.tenant_id == tenant_id)) is None:
        raise NotFound("supplier not found")

    def same() -> SupplierCredit | None:
        c = s.scalar(select(SupplierCredit).where(
            SupplierCredit.tenant_id == tenant_id, SupplierCredit.supplier_id == supplier_id,
            SupplierCredit.credit_no == credit_no, SupplierCredit.cancelled_at.is_(None)))
        if c is not None and _says(c.credit_no, c.credit_date, [(x.source, x.net_cents) for x in c.lines]) != _says(
                credit_no, credit_date, lines):
            raise DuplicateDocument("this credit note number of the supplier is already in use")
        return c

    if (c := same()) is not None:
        return c, False
    all_of = {x["source"]: x for x in owed(s, tenant_id, supplier_id=supplier_id, settled=True)}
    if any(x not in all_of for x, _ in lines):
        raise InvalidInventory("the supplier does not owe this")
    if _live(s, tenant_id) & {x for x, _ in lines}:
        if (c := same()) is not None:      # this very note, written a moment ago by the other press
            return c, False
        raise Conflict("a credit note has already settled this")
    c = SupplierCredit(tenant_id=tenant_id, supplier_id=supplier_id, credit_no=credit_no, credit_date=credit_date,
                       created_by=actor, created_at=now)
    c.lines = [SupplierCreditLine(tenant_id=tenant_id, line_no=i, source=x, document_id=all_of[x]["document_id"],
                                  item_id=all_of[x]["item_id"], qty_micro=all_of[x]["qty_micro"],
                                  owed_cents=all_of[x]["net_cents"], stock_cents=all_of[x]["stock_cents"], net_cents=cents)
               for i, (x, cents) in enumerate(lines, 1)]
    s.add(c)
    try:
        s.flush()
    except IntegrityError:                 # the same moment from another screen: the first one stands
        s.rollback()
        if (c := same()) is not None:
            return c, False
        raise Conflict("a credit note has already settled this") from None
    return c, True


def cancel(s: Session, tenant_id: str, credit_id: int, *, actor: str, now: datetime) -> SupplierCredit:
    """Written down wrong: what it settled is owed again. The note itself stays readable."""
    C = SupplierCredit
    done = s.execute(update(C).where(C.id == credit_id, C.tenant_id == tenant_id, C.cancelled_at.is_(None))
                     .values(cancelled_at=now, cancelled_by=actor).execution_options(synchronize_session=False)).rowcount
    if not done:
        raise Conflict("this credit note was already taken back")
    s.execute(update(SupplierCreditLine).where(SupplierCreditLine.credit_id == credit_id, SupplierCreditLine.tenant_id == tenant_id)
              .values(active=False).execution_options(synchronize_session=False))
    return s.scalar(select(C).where(C.id == credit_id).execution_options(populate_existing=True))


def listed(s: Session, tenant_id: str, *, warehouse_ids: set[int] | None = None, credit_id: int | None = None,
           limit: int = 200) -> list[dict]:
    """Newest first. A place sees a credit note only when all of it is of its own warehouses."""
    C, D = SupplierCredit, SupplierDocument
    q = select(C).where(C.tenant_id == tenant_id)
    if credit_id is not None:
        q = q.where(C.id == credit_id)
    if warehouse_ids is not None:
        q = q.where(C.id.not_in(select(SupplierCreditLine.credit_id).join(D, D.id == SupplierCreditLine.document_id).where(
            SupplierCreditLine.tenant_id == tenant_id, D.warehouse_id.not_in(warehouse_ids))))
    rows = list(s.scalars(q.order_by(C.id.desc()).limit(limit)))
    lines = [x for c in rows for x in c.lines]
    items = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id, Item.id.in_({x.item_id for x in lines})))}
    papers = dict(s.execute(select(D.id, D.doc_no).where(D.tenant_id == tenant_id, D.id.in_({x.document_id for x in lines}))).tuples().all())
    sums: dict[int, list[int]] = defaultdict(lambda: [0, 0])
    for x in lines:
        sums[x.credit_id][0] += x.net_cents
        sums[x.credit_id][1] += x.owed_cents
    return [{"id": c.id, "supplier_id": c.supplier_id, "credit_no": c.credit_no, "credit_date": c.credit_date.isoformat(),
             "net_cents": sums[c.id][0], "owed_cents": sums[c.id][1], "cancelled": c.cancelled_at is not None,
             "lines": [{"source": x.source, "kind": x.source.split(":")[0], "doc_no": papers.get(x.document_id), "item_id": x.item_id,
                        "name": items[x.item_id].name, "uom": items[x.item_id].uom, "qty_micro": x.qty_micro,
                        "owed_cents": x.owed_cents, "stock_cents": x.stock_cents, "net_cents": x.net_cents} for x in c.lines]}
            for c in rows]
