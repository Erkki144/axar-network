"""What a supplier owes back, and the credit note that settles it.

Two things are owed, and both are written down already: goods sent back (``supplier_returns``) and goods an
invoice charged but the receiving check did not find (``receiving_checks`` of a posted invoice). A delivery note
charges nothing, and its invoice is accepted for the received quantity only, so a note's own check owes nothing.

A credit note names the things it settles, each with its own amount. Each thing is settled by one live credit note.
That moves neither stock nor cost: the goods left with the return, or never came. Where the credit differs from what
was owed, both amounts are kept and shown; the difference is not named a cost (owner gate 18.12).

A credit note may also put down the price of goods of a posted invoice (``discount:<invoice>`` for all of it,
``discount:<invoice>:<item>`` for one of its goods). That does change the cost, by the rule of a late invoice
(ADR-0011): the part of the goods still here goes off the stock value, the part of the sold goods off the cost of
sales, and what cannot be followed for certain stays an open difference. Taking the note back puts it back the same way."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import inventory
from .inventory import Conflict, DuplicateDocument, InvalidInventory, NotFound, muldiv
from .models import (Item, PriceVariance, StockMovement, Supplier, SupplierCredit, SupplierCreditLine, SupplierDocument,
                     SupplierReturn)
from .money import allocate_half_up

MAX_LINES = 200


def _live(s: Session, tenant_id: str) -> set[str]:
    L = SupplierCreditLine
    return set(s.scalars(select(L.source).where(L.tenant_id == tenant_id, L.active.is_(True))))


def _discounts(s: Session, tenant_id: str, document_ids) -> dict[tuple[str, int], int]:
    """(invoice, item) -> what live credit notes have put its price down by."""
    L = SupplierCreditLine
    return {(d, i): int(c) for d, i, c in s.execute(select(L.document_id, L.item_id, func.sum(L.net_cents)).where(
        L.tenant_id == tenant_id, L.active.is_(True), L.source.like("discount:%"), L.document_id.in_(set(document_ids)))
        .group_by(L.document_id, L.item_id))}


def _bought(s: Session, d: SupplierDocument) -> dict[int, int]:
    """item -> what the invoice charged for what came, in the order of its lines."""
    out: dict[int, int] = {}
    for x in inventory.received_lines(s, d):
        if x.qty_micro:
            out[x.item_id] = out.get(x.item_id, 0) + x.net_cents
    return {i: c for i, c in out.items() if c > 0}


def discountable(s: Session, tenant_id: str, *, supplier_id: int, warehouse_ids: set[int] | None = None, limit: int = 100) -> list[dict]:
    """The supplier's posted invoices, newest first, and what is left of the price of each of their goods."""
    D = SupplierDocument
    here = [] if warehouse_ids is None else [D.warehouse_id.in_(warehouse_ids),
                                             D.id.not_in(inventory._with_a_note_elsewhere(tenant_id, warehouse_ids))]
    docs = list(s.scalars(select(D).where(D.tenant_id == tenant_id, D.supplier_id == supplier_id, D.doc_type == "invoice",
                                          D.status == "posted", *here).order_by(D.doc_date.desc(), D.id).limit(limit)))
    gone = _discounts(s, tenant_id, [d.id for d in docs])
    bought = {d.id: _bought(s, d) for d in docs}
    items = {i.id: i for i in s.scalars(select(Item).where(Item.tenant_id == tenant_id,
                                                           Item.id.in_({i for b in bought.values() for i in b})))}
    out = []
    for d in docs:
        lines = [{"item_id": i, "name": items[i].name, "left_cents": c - gone.get((d.id, i), 0)} for i, c in bought[d.id].items()]
        if any(x["left_cents"] > 0 for x in lines):
            out.append({"document_id": d.id, "doc_no": d.doc_no, "date": d.doc_date.isoformat(), "lines": lines,
                        "left_cents": sum(x["left_cents"] for x in lines)})
    return out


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
    less = _discounts(s, tenant_id, [d.id for _, d in returns] + list(invoices))
    for r, d in returns:
        inv = invoices.get(invoice_of.get(d.id))
        lines = ([x for x in inv.lines if x.note_id in (None, d.id)] if inv is not None else inventory.received_lines(s, d))
        same = [x for x in lines if x.item_id == r.item_id]
        qty, net = sum(x.qty_micro for x in same), sum(x.net_cents for x in same)
        if off := less.get(((inv or d).id, r.item_id)):           # the price was put down meanwhile
            whole = _bought(s, inv or d)[r.item_id]
            net -= allocate_half_up(off, net, whole)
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


def _says_the_same(c: SupplierCredit, credit_date: date, lines: list[tuple[str, int]]) -> bool:
    """The same paper sent again: the same day and the same amounts of the same things. An invoice put down as a
    whole is kept by its goods, and the same goods may be put down again by another note (the count at the end)."""
    kept: dict[str, int] = defaultdict(int)
    for x in c.lines:
        kept[x.source] += x.net_cents
        if x.source.startswith("discount:"):
            kept[x.source.rsplit(":", 1)[0]] += x.net_cents
            kept[f"discount:{x.document_id}"] += x.net_cents
    return (c.credit_date == credit_date and sum(x.net_cents for x in c.lines) == sum(v for _, v in lines)
            and all(kept.get(x) == v for x, v in lines))


def _spelled_out(s: Session, tenant_id: str, supplier_id: int, lines: list[tuple[str, int]]) -> tuple[list[tuple[str, int]], dict[str, dict]]:
    """The discounts, one line for each of the goods: a discount of a whole invoice falls on them by what is left of
    their price. Returns the lines and what is known of the discounted ones. The supplier is locked by now, so no
    other credit note changes what is left."""
    D, L = SupplierDocument, SupplierCreditLine
    docs: dict[str, SupplierDocument] = {}
    asked, out, known = set(), [], {}
    for source, cents in lines:
        if not source.startswith("discount:"):
            out.append((source, cents))
            continue
        _, doc_id, *item = source.split(":")
        d = docs.get(doc_id) or s.scalar(select(D).where(D.id == doc_id, D.tenant_id == tenant_id, D.supplier_id == supplier_id,
                                                         D.doc_type == "invoice", D.status == "posted"))
        if d is None or len(item) > 1:
            raise InvalidInventory("a discount is of a posted invoice of this supplier")
        docs[doc_id] = d
        gone = _discounts(s, tenant_id, [doc_id])
        left = {i: c - gone.get((doc_id, i), 0) for i, c in _bought(s, d).items() if not item or str(i) == item[0]}
        if not left:
            raise InvalidInventory("these goods are not on the invoice")
        if cents > sum(left.values()):
            raise InvalidInventory("a discount is not more than the goods cost")
        for i, part in zip(left, inventory._split(cents, list(left.values())), strict=True):
            if not part:
                continue
            x = f"discount:{doc_id}:{i}"
            if x in asked:
                raise InvalidInventory("name each thing the credit note settles once")
            asked.add(x)
            n = s.scalar(select(func.count()).select_from(L).where(L.tenant_id == tenant_id, L.source.startswith(f"{x}:"))) or 0
            out.append((f"{x}:{n + 1}", part))
            known[out[-1][0]] = {"document_id": d.id, "item_id": i, "qty_micro": 0, "net_cents": part,
                                 "stock_cents": _cost_of(s, d, i, part)}
    return out, known


def _cost_of(s: Session, d: SupplierDocument, item_id: int, net: int) -> int:
    """What a discount takes off the cost: also its VAT, where the VAT of the goods is a cost (``_line_costs``)."""
    lines = [x for x in inventory.received_lines(s, d) if x.item_id == item_id]
    return net + sum(muldiv(part, x.vat_rate_bp, 10000)
                     for x, part in zip(lines, inventory._split(net, [x.net_cents for x in lines]), strict=True) if not x.vat_recoverable)


def _place(s: Session, tenant_id: str, c: SupplierCredit, *, sign: int, now: datetime) -> None:
    """Take the discounts of the note off the cost of the goods (-1), or put them back (+1)."""
    by_doc: dict[str, list[SupplierCreditLine]] = defaultdict(list)
    for x in c.lines:
        if x.source.startswith("discount:"):
            by_doc[x.document_id].append(x)
    for doc_id in sorted(by_doc):
        d = s.scalar(select(SupplierDocument).where(SupplierDocument.id == doc_id, SupplierDocument.tenant_id == tenant_id))
        notes = [n for n in s.scalars(select(SupplierDocument).where(
            SupplierDocument.tenant_id == tenant_id, SupplierDocument.id.in_(d.note_ids or [d.id])).order_by(SupplierDocument.id))]
        came: dict[tuple[str, int], list[int]] = defaultdict(lambda: [0, 0])      # (paper of the receipt, item) -> quantity, price
        for paper, ln in zip(d.lines, inventory.received_lines(s, d), strict=True):
            at = came[(paper.note_id or d.matches_document_id or d.id), ln.item_id]
            at[0] += ln.qty_micro
            at[1] += ln.net_cents
        s.flush()
        ref = (StockMovement.tenant_id == tenant_id, StockMovement.ref_type == "supplier_credit", StockMovement.ref_id == str(c.id))
        seq = (s.scalar(select(func.count()).select_from(StockMovement).where(*ref)) or 0) + (s.scalar(
            select(func.count()).select_from(PriceVariance).where(PriceVariance.tenant_id == tenant_id,
                                                                  PriceVariance.credit_id == c.id)) or 0)
        back: dict[int, int] = defaultdict(int)          # what stayed open goes back as it stood, not to any goods
        if sign > 0:
            for v in list(s.scalars(select(PriceVariance).where(
                    PriceVariance.tenant_id == tenant_id, PriceVariance.credit_id == c.id,
                    PriceVariance.document_id == doc_id).order_by(PriceVariance.id))):
                s.add(PriceVariance(tenant_id=tenant_id, document_id=doc_id, credit_id=c.id, seq=seq, item_id=v.item_id,
                                    at_item_id=v.at_item_id, warehouse_id=v.warehouse_id, amount_cents=-v.amount_cents,
                                    reason=v.reason, business_date=c.credit_date, created_at=now))
                back[v.item_id] -= v.amount_cents
                seq += 1

        def todo(d=d, notes=notes, came=came, mine=tuple(by_doc[doc_id]), back=back):
            for x in sorted(mine, key=lambda x: x.item_id):
                groups = inventory.inflow_groups(s, tenant_id, x.item_id, [n for n in notes if came.get((n.id, x.item_id), (0,))[0]])
                parts = inventory._split(x.stock_cents - back[x.item_id], [sum(came[n, x.item_id][1] for n in ids) for _, ids, _ in groups])
                for (wh_id, ids, ins), part in zip(groups, parts, strict=True):
                    yield x.item_id, wh_id, ins, sum(came[n, x.item_id][0] for n in ids), sign * part

        touched = inventory._book_difference(s, tenant_id, todo, document_id=d.id, credit_id=c.id, seq=seq,
                                             bdate=c.credit_date, now=now)
        for wh_id, item_ids in touched.items():
            inventory._stock_changed(s, tenant_id, wh_id, item_ids, "supplier_credit", str(c.id), now)


def placed(s: Session, tenant_id: str, credit_ids) -> dict[int, dict[str, int]]:
    """Where the discounts of these notes went: off the stock, off the cost of sales, still open."""
    out: dict[int, dict[str, int]] = defaultdict(lambda: {"stock_cents": 0, "cogs_cents": 0, "open_cents": 0})
    ids = set(credit_ids)
    for ref, v, g in s.execute(select(StockMovement.ref_id, func.sum(StockMovement.value_cents), func.sum(StockMovement.cogs_cents)).where(
            StockMovement.tenant_id == tenant_id, StockMovement.ref_type == "supplier_credit",
            StockMovement.ref_id.in_({str(i) for i in ids})).group_by(StockMovement.ref_id)):
        out[int(ref)].update(stock_cents=int(v), cogs_cents=int(g))
    for ref, v in s.execute(select(PriceVariance.credit_id, func.sum(PriceVariance.amount_cents)).where(
            PriceVariance.tenant_id == tenant_id, PriceVariance.credit_id.in_(ids)).group_by(PriceVariance.credit_id)):
        out[ref]["open_cents"] = int(v)
    return out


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
    if s.scalar(select(Supplier.id).where(Supplier.id == supplier_id, Supplier.tenant_id == tenant_id).with_for_update()) is None:
        raise NotFound("supplier not found")

    asked = lines

    def same() -> SupplierCredit | None:
        c = s.scalar(select(SupplierCredit).where(
            SupplierCredit.tenant_id == tenant_id, SupplierCredit.supplier_id == supplier_id,
            SupplierCredit.credit_no == credit_no, SupplierCredit.cancelled_at.is_(None)))
        if c is not None and not _says_the_same(c, credit_date, asked):
            raise DuplicateDocument("this credit note number of the supplier is already in use")
        return c

    if (c := same()) is not None:
        return c, False
    lines, known = _spelled_out(s, tenant_id, supplier_id, lines)
    all_of = {x["source"]: x for x in owed(s, tenant_id, supplier_id=supplier_id, settled=True)} | known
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
    _place(s, tenant_id, c, sign=-1, now=now)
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
    c = s.scalar(select(C).where(C.id == credit_id).execution_options(populate_existing=True))
    _place(s, tenant_id, c, sign=1, now=now)
    return c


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
    went = placed(s, tenant_id, [c.id for c in rows])
    return [{"id": c.id, "placed": went.get(c.id), "supplier_id": c.supplier_id, "credit_no": c.credit_no, "credit_date": c.credit_date.isoformat(),
             "net_cents": sums[c.id][0], "owed_cents": sums[c.id][1], "cancelled": c.cancelled_at is not None,
             "lines": [{"source": x.source, "kind": x.source.split(":")[0], "doc_no": papers.get(x.document_id), "item_id": x.item_id,
                        "name": items[x.item_id].name, "uom": items[x.item_id].uom, "qty_micro": x.qty_micro,
                        "owed_cents": x.owed_cents, "stock_cents": x.stock_cents, "net_cents": x.net_cents} for x in c.lines]}
            for c in rows]
