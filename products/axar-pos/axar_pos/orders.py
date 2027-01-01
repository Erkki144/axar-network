"""Server-side table orders and kitchen tickets (slice 4).

Invariants:
- one open order per table (partial unique index);
- every mutation of an open order is a compare-and-swap on ``version``, so two
  devices editing the same bill cannot silently overwrite each other (the
  loser gets 409 ``order_changed`` and must reload);
- quantities already sent to the kitchen cannot be reduced;
- "send to kitchen" is idempotent per key and only sends unsent quantities;
- paying an order creates the sale AND marks the order paid in ONE
  transaction (CAS ``status='open' AND version=?``), so the same bill can be
  paid at most once, from any number of devices.
"""

from __future__ import annotations

import dataclasses
from collections import Counter
import hashlib
import json
import uuid
from datetime import date, datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import discounts, events, extras, services
from .config import Settings
from .models import (DiningTable, Kitchen, KitchenLineDelivery, KitchenLineMove, KitchenRoute, KitchenTicket, KitchenTicketLine, Order, OrderLine, OrderLineMove, OrderVoid, Payment, Product,
                     Refund, Register, Sale, SaleLine)
from .services import Conflict, DomainError, IdempotencyConflict, NotFound


class OrderChanged(Conflict):
    code = "order_changed"


class OrderNotOpen(Conflict):
    code = "order_not_open"


class NothingToSend(Conflict):
    code = "nothing_to_send"


class InvalidOrder(DomainError):
    status_code = 422
    code = "invalid_order"


# ---------------------------------------------------------------- read models


def list_tables(s: Session, tenant_id: str) -> list[DiningTable]:
    """Real tables only; the hidden express table of each register is not a table in the room."""
    return list(s.scalars(select(DiningTable).where(
        DiningTable.tenant_id == tenant_id, DiningTable.active.is_(True), DiningTable.kind == "table")
        .order_by(DiningTable.code)))


def express_table(s: Session, tenant_id: str, register) -> DiningTable:
    """Get-or-create the register's hidden express table (day simulation S1)."""
    q = select(DiningTable).where(DiningTable.tenant_id == tenant_id, DiningTable.kind == "express",
                                  DiningTable.register_id == register.id)
    t = s.scalar(q)
    if t is not None:
        return t
    t = DiningTable(tenant_id=tenant_id, location_id=register.location_id, code=f"EXPRESS-{register.id}",
                    name=f"Kiirmüük · {register.name}", kind="express", register_id=register.id)
    s.add(t)
    try:
        s.commit()
    except IntegrityError:  # the same till asked twice at once
        s.rollback()
        t = s.scalar(q)
        if t is None:
            raise
    return t


def get_table(s: Session, tenant_id: str, table_id: int, lock: bool = False) -> DiningTable:
    """An active table. ``lock``: hold a SHARE lock on its row until commit, so the office cannot
    switch it off while this transaction puts a bill on it (``set_table_active`` takes FOR UPDATE)."""
    q = select(DiningTable).where(DiningTable.id == table_id, DiningTable.tenant_id == tenant_id,
                                  DiningTable.active.is_(True))
    t = s.scalar(q.with_for_update(read=True) if lock else q)
    if t is None:
        raise NotFound("table not found")
    return t


LIVE = ("open", "partially_paid")


def open_order_for_table(s: Session, tenant_id: str, table_id: int) -> Order | None:
    return s.scalar(select(Order).where(Order.tenant_id == tenant_id, Order.table_id == table_id,
                                        Order.status.in_(LIVE), Order.part_of.is_(None)))


def bills_at(s: Session, tenant_id: str, table_ids: list[int]) -> dict[int, list[Order]]:
    """{table: its unpaid bills}, the table's own bill first, then its guests' in the order they were made."""
    out: dict[int, list[Order]] = {}
    for o in s.scalars(select(Order).where(Order.tenant_id == tenant_id, Order.table_id.in_(table_ids), Order.status.in_(LIVE))
                       .order_by(Order.part_of.is_not(None), Order.created_at, Order.id)):
        out.setdefault(o.table_id, []).append(o)
    return out


def lock_parts(s: Session, tenant_id: str, order_id: str) -> None:
    """The unpaid parts of a bill whose row this transaction already holds. A payment takes them BEFORE the drawer and
    the receipt counter: a part paid at the same moment holds its own row and waits for that counter.
    ``key_share`` on every bill lock: bills exclude each other all the same, but a part that closes can still check
    that the bill it points at exists (its foreign key); a full lock there made two tills wait for each other."""
    s.execute(select(Order.id).where(Order.tenant_id == tenant_id, Order.part_of == order_id, Order.status.in_(LIVE))
              .order_by(Order.created_at, Order.id).with_for_update(key_share=True)).all()


def hand_over(s: Session, tenant_id: str, closed_id: str, now: datetime, to_id: str | None = None) -> None:
    """The bill ``closed_id`` just stopped being a table's unpaid bill (paid, merged away, released): its unpaid
    parts never lose their table. The oldest becomes the table's bill and the others its parts; with ``to_id``
    (their table's goods joined that bill) they all go with it. Same transaction as the close; that bill's row
    is already locked, so no new part can appear meanwhile (a part is made under the same version check)."""
    parts = list(s.scalars(select(Order).where(Order.tenant_id == tenant_id, Order.part_of == closed_id, Order.status.in_(LIVE))
                           .order_by(Order.created_at, Order.id).with_for_update(key_share=True).execution_options(populate_existing=True)))
    if not parts:
        return
    heir = next((p for p in parts if p.id == to_id), None) or (parts[0] if to_id is None else get_order(s, tenant_id, to_id))
    if heir.part_of == closed_id:
        heir.part_of = None
        if heir.guests is None:              # as many sit there as before; the kitchen and the till go on saying it
            heir.guests = s.scalar(select(Order.guests).where(Order.id == closed_id, Order.tenant_id == tenant_id))
        s.flush()
    root, moved = heir.part_of or heir.id, set()
    for p in parts:
        if p.id == heir.id:
            continue
        p.part_of = root
        if p.table_id != heir.table_id:
            p.table_id, p.version, p.updated_at = heir.table_id, p.version + 1, now
            _order_event(s, p, "order.changed", now, version=p.version)
            moved |= {t.id for _ln, t, _at in _lines_at(s, tenant_id, [p.id])}
    s.flush()
    _tickets_moved(s, tenant_id, moved, now)


def floor_states(s: Session, tenant_id: str, orders_: list[Order]) -> dict[str, dict]:
    """Owner 09.12 (saalikaart): what a waiter needs to see on a table at a glance.

    Kitchen and payment are separate signals (AION review 10.12: a part payment must never hide
    food that is ready). ``state`` is the kitchen's: ``ready`` = something is ready to take to
    the table (a ready ticket, or one kitchen's part of a ticket that another kitchen is still
    making, e.g. the bar's drink); ``kitchen`` = something is being made; ``open`` = nothing in
    the kitchen. ``cooking`` = something is still being made (also next to ``ready``);
    ``partly_paid`` = money was already taken. Void tickets never count.
    """
    ids = [o.id for o in orders_]
    if not ids:
        return {}
    ready_to_take: set[str] = set()
    cooking: set[str] = set()
    for ln, t, at in _lines_at(s, tenant_id, ids, KitchenTicket.kind != "void",
                               KitchenTicket.status.in_(("new", "in_progress", "ready"))):
        (ready_to_take if t.status == "ready" or ln.ready_at is not None else cooking).update(at)
    return {o.id: {"state": "ready" if o.id in ready_to_take else "kitchen" if o.id in cooking else "open",
                   "cooking": o.id in cooking, "partly_paid": o.status == "partially_paid"} for o in orders_}


def set_table_active(s: Session, tenant_id: str, table_id: int, active: bool) -> DiningTable:
    """Switch a table on / off under FOR UPDATE on its row: a concurrent ``open_order`` (SHARE lock)
    either commits its bill first, and then this refuses, or waits and finds the table off. So a
    switched-off table never has an open bill. The caller commits."""
    t = s.scalar(select(DiningTable).where(DiningTable.id == table_id, DiningTable.tenant_id == tenant_id,
                                           DiningTable.kind == "table").with_for_update())
    if t is None:
        raise NotFound("table not found")
    if not active and t.active and open_order_for_table(s, tenant_id, t.id) is not None:
        s.rollback()
        raise TableBusy("the table has an open bill: pay, move or merge it first")
    t.active = active
    return t


def get_order(s: Session, tenant_id: str, order_id: str) -> Order:
    o = s.scalar(select(Order).where(Order.id == order_id, Order.tenant_id == tenant_id)
                 .execution_options(populate_existing=True))
    if o is None:
        raise NotFound("order not found")
    return o


# ---------------------------------------------------------------- mutations


def _order_event(s: Session, o: Order, type_: str, now: datetime, version: int | None = None) -> None:
    events.emit(s, tenant_id=o.tenant_id, type=type_, payload={
        "order_id": o.id, "table_id": o.table_id, "status": "paid" if type_ == "order.closed" else o.status,
        "version": version or o.version}, aggregate_type="order", aggregate_id=o.id,
        aggregate_version=version or o.version, now=now, location_id=o.location_id)


def _ticket_event(s: Session, t: KitchenTicket, type_: str, now: datetime, version: int) -> None:
    events.emit(s, tenant_id=t.tenant_id, type=type_, payload={
        "ticket_id": t.id, "ticket_no": t.ticket_no, "order_id": t.order_id, "status": t.status},
        aggregate_type="kitchen_ticket", aggregate_id=t.id, aggregate_version=version, now=now,
        location_id=t.location_id)


# ------------------------------------------------ the kitchen follows the bill
# F66: a merge or a split moves units the kitchen is making. The ticket never changes; append-only
# ``kitchen_line_moves`` say which bill holds its units now, so the floor map and the kitchen
# screen show the table the food goes to. Both bills' versions are locked while rows are added.


def _placed(s: Session, tenant_id: str, lines: list[tuple[int, str | None, int]],
            waiting: bool = False) -> dict[int, dict[str | None, int]]:
    """(line id, its ticket's bill, quantity) -> {line id: {bill: units it holds now}}.
    ``waiting``: without the units already taken to the table (F67)."""
    at: dict[int, dict[str | None, int]] = {lid: {bill: q} for lid, bill, q in lines}
    if at:
        for m in s.execute(select(KitchenLineMove.ticket_line_id, KitchenLineMove.from_order_id,
                                  KitchenLineMove.to_order_id, KitchenLineMove.quantity)
                           .where(KitchenLineMove.tenant_id == tenant_id, KitchenLineMove.ticket_line_id.in_(at))
                           .order_by(KitchenLineMove.id)):
            here = at[m.ticket_line_id]
            here[m.from_order_id] = here.get(m.from_order_id, 0) - m.quantity
            here[m.to_order_id] = here.get(m.to_order_id, 0) + m.quantity
    if at and waiting:
        for d in s.execute(select(KitchenLineDelivery.ticket_line_id, KitchenLineDelivery.order_id, KitchenLineDelivery.quantity)
                           .where(KitchenLineDelivery.tenant_id == tenant_id, KitchenLineDelivery.ticket_line_id.in_(at))):
            at[d.ticket_line_id][d.order_id] = at[d.ticket_line_id].get(d.order_id, 0) - d.quantity
    return {lid: {bill: q for bill, q in here.items() if q > 0} for lid, here in at.items()}


def _lines_at(s: Session, tenant_id: str, order_ids: list[str], *where) -> list[tuple[KitchenTicketLine, KitchenTicket, dict]]:
    """(line, ticket, {bill: units}) of every ticket line these bills still wait for, newest ticket first."""
    came = select(KitchenLineMove.ticket_line_id).where(KitchenLineMove.tenant_id == tenant_id,
                                                        KitchenLineMove.to_order_id.in_(order_ids))
    found: dict[int, tuple] = {}
    for here in (KitchenTicket.order_id.in_(order_ids), KitchenTicketLine.id.in_(came)):
        for ln, t in s.execute(select(KitchenTicketLine, KitchenTicket)
                               .join(KitchenTicket, KitchenTicket.id == KitchenTicketLine.ticket_id)
                               .where(KitchenTicket.tenant_id == tenant_id, here, *where)
                               .execution_options(populate_existing=True)):
            found[ln.id] = (ln, t)
    at = _placed(s, tenant_id, [(ln.id, t.order_id, ln.quantity) for ln, t in found.values()], waiting=True)
    return [(ln, t, at[ln.id]) for ln, t in sorted(found.values(), key=lambda x: (-x[1].ticket_no, x[0].id))
            if any(o in at[ln.id] for o in order_ids)]


def _made_for(ln: OrderLine) -> tuple:
    """The kitchen's ticket lines of this bill line: same product, note and course (both are locked
    once sent, and no two lines of a bill share all three unless their typed price differs)."""
    return (KitchenTicketLine.product_id == ln.product_id, KitchenTicketLine.note.is_not_distinct_from(ln.note),
            KitchenTicketLine.course.is_not_distinct_from(ln.course),
            KitchenTicketLine.extras.is_not_distinct_from(extras.on_line(ln.extras)), KitchenTicket.kind != "void")


def _move_units(s: Session, tenant_id: str, from_id: str, to_id: str, now: datetime,
                line: OrderLine | None = None, quantity: int | None = None) -> set[str]:
    """Units the kitchen has go to another bill: all of them (a merge), or ``quantity`` of one
    bill line (a split; the newest tickets first). Returns the tickets that changed."""
    touched = set()
    where = () if line is None else _made_for(line)
    for ln, _t, at in _lines_at(s, tenant_id, [from_id], *where):
        take = at[from_id] if quantity is None else min(quantity, at[from_id])
        if take <= 0:
            break
        if quantity is not None:
            quantity -= take
        s.add(KitchenLineMove(tenant_id=tenant_id, ticket_line_id=ln.id, from_order_id=from_id, to_order_id=to_id,
                              quantity=take, created_at=now))
        touched.add(ln.ticket_id)
    return touched


def _tickets_moved(s: Session, tenant_id: str, ticket_ids: set[str], now: datetime) -> None:
    """Tell the kitchen screens that these unfinished tickets now belong to another table."""
    for t in s.scalars(select(KitchenTicket).where(
            KitchenTicket.tenant_id == tenant_id, KitchenTicket.id.in_(ticket_ids),
            KitchenTicket.status != "served").order_by(KitchenTicket.ticket_no)):
        _ticket_event(s, t, "kitchen.ticket.moved", now, version=_ticket_version(s, t) + 1)


def deliver_order(s: Session, tenant_id: str, order_id: str, actor: str, now: datetime) -> int:
    """F67 ("toit on lauda viidud"): everything ready for this bill is at its table now; what is
    still being made stays. Returns the units; tapping again finds nothing and changes nothing.
    A ticket whose food has all been taken is ``served``."""
    # The bill first (a second waiter, a move or a merge waits here), then its tickets.
    status = s.scalar(select(Order.status).where(Order.id == order_id, Order.tenant_id == tenant_id).with_for_update(key_share=True))
    if status not in ("open", "partially_paid"):
        s.rollback()
        raise OrderNotOpen(f"order is {status}")
    mine = (KitchenTicket.kind != "void", KitchenTicket.status.in_(("new", "in_progress", "ready")))
    ids = {t.id for _ln, t, _at in _lines_at(s, tenant_id, [order_id], *mine)}
    s.execute(select(KitchenTicket.id).where(KitchenTicket.tenant_id == tenant_id, KitchenTicket.id.in_(ids))
              .order_by(KitchenTicket.id).with_for_update()).all()
    units, touched = 0, {}
    for ln, t, at in _lines_at(s, tenant_id, [order_id], *mine):
        if t.status != "ready" and ln.ready_at is None:
            continue
        s.add(KitchenLineDelivery(tenant_id=tenant_id, ticket_line_id=ln.id, order_id=order_id,
                                  quantity=at[order_id], delivered_by=actor, created_at=now))
        units += at[order_id]
        touched[t.id] = t
    s.flush()
    for t in touched.values():
        left = any(_placed(s, tenant_id, [(ln.id, t.order_id, ln.quantity) for ln in t.lines], waiting=True).values())
        if not left:
            t.status = "served"
            _ticket_event(s, t, "kitchen.ticket.served", now, version=_ticket_version(s, t) + 1)
        else:
            _ticket_event(s, t, "kitchen.ticket.partly_served", now, version=_ticket_version(s, t) + 1)
    s.commit()
    return units


def ticket_places(s: Session, tenant_id: str, tickets: list[KitchenTicket]) -> dict[int, list[tuple[str, int]]]:
    """{ticket line id: [(table name now, units)]} for table tickets; a counter ticket has none."""
    at = _placed(s, tenant_id, [(ln.id, t.order_id, ln.quantity) for t in tickets if t.order_id for ln in t.lines])
    names = dict(s.execute(select(Order.id, DiningTable.name).join(DiningTable, DiningTable.id == Order.table_id)
                           .where(Order.tenant_id == tenant_id, Order.id.in_({o for x in at.values() for o in x})))
                 .all()) if at else {}
    return {lid: [(names[o], q) for o, q in here.items()] for lid, here in at.items()}


def open_order(s: Session, tenant_id: str, table_id: int, cashier_id: str, now: datetime) -> Order:
    """Get-or-create the open order of a table (safe to call from many devices)."""
    table = get_table(s, tenant_id, table_id, lock=True)
    existing = open_order_for_table(s, tenant_id, table_id)
    if existing is not None:
        return existing
    o = Order(id=str(uuid.uuid4()), tenant_id=tenant_id, location_id=table.location_id, table_id=table.id,
              status="open", version=1, opened_by=cashier_id, created_at=now, updated_at=now)
    s.add(o)
    _order_event(s, o, "order.opened", now)
    try:
        s.commit()
    except IntegrityError:  # another device opened it first
        s.rollback()
        existing = open_order_for_table(s, tenant_id, table_id)
        if existing is None:
            raise
        return existing
    return o


def _bump(s: Session, tenant_id: str, order_id: str, expected_version: int, now: datetime) -> None:
    """CAS on the order header; raises if the order changed or is not open."""
    res = s.execute(update(Order).where(
        Order.id == order_id, Order.tenant_id == tenant_id, Order.status == "open",
        Order.version == expected_version,
    ).values(version=Order.version + 1, updated_at=now).execution_options(synchronize_session=False))
    if res.rowcount != 1:
        s.rollback()
        current = get_order(s, tenant_id, order_id)
        if current.status != "open":
            raise OrderNotOpen(f"order is {current.status}")
        raise OrderChanged(f"order changed on another device (version {current.version})")


def _line(s: Session, order: Order, expected_version: int, product_id: int, line_id: int | None) -> OrderLine | None:
    """The bill line a request means: by ``line_id``, or by its product alone (a till that does not
    know line ids) while that names exactly one line. Never a guess between two."""
    mine = [ln for ln in order.lines if ln.product_id == product_id and line_id in (None, ln.id)]
    if len(mine) == 1:
        return mine[0]
    if (mine or line_id is not None) and order.version != expected_version:
        version = order.version
        s.rollback()
        raise OrderChanged(f"order changed on another device (version {version})")
    if mine:
        raise InvalidOrder("this item is on the bill on several lines: say which line")
    return None


@dataclasses.dataclass
class _Want:
    """One line of the bill as the till wants it; ``line`` None = a new line."""
    product_id: int
    quantity: int
    unit_price_cents: int | None = None
    note: str | None = None
    course: int | None = None
    line_id: int | None = None
    extras: tuple[int, ...] | None = None      # None = the till says nothing about them: the line keeps its own
    combo: tuple[int, int] | int | None = None  # (combo id, its number here); 0 = none, an ended one; None = as it was
    line: OrderLine | None = None
    held: tuple = (None, None)                  # (cents, since when) the product has on this line
    priced: list = dataclasses.field(default_factory=list)    # its extras with theirs

    @property
    def cost(self) -> tuple:
        return self.held[0], tuple(x.held_price_cents for x in self.priced)


class _Prices:
    """What goes on a bill at which price. A line keeps its own (F62). More of a product comes at the price it already has
    on the bill, but a time price is only for what is put on while it holds (owner 30.12). A counter basket is always
    at the prices of now."""

    def __init__(self, s: Session, tenant_id: str, order: Order, kept: dict, now: datetime, express: bool):
        self.s, self.tenant_id, self.place, self.now, self.express = s, tenant_id, order.location_id, now, express
        self.fresh: dict[tuple[int, bool], tuple] = {}
        self.on_bill: dict[int, tuple] = {}             # product -> (cents, since when) on lines that stay, the last one
        # Units taken off a line in this same change. A unit that only gets another note, extra or line was ordered then.
        self.off = [] if express else [[ln, n] for ln in order.lines if (n := ln.quantity - (kept[ln.id].quantity if ln.id in kept else 0)) > 0]
        rows = [] if express else [y for ln in order.lines if ln.id in kept for y in (ln, *extras.load(ln.extras))]
        for x in sorted(rows, key=lambda x: (x.priced_at is not None, x.priced_at)):
            if not self.timed(x.product_id, x.held_price_cents, x.priced_at):
                self.on_bill[x.product_id] = (x.held_price_cents, x.priced_at)

    def timed(self, product_id: int, cents: int | None, at: datetime | None) -> bool:
        from . import catalog

        return cents is not None and catalog.at_time_price(self.s, self.tenant_id, product_id, self.place, at, cents)

    def new(self, p: Product, *, typed: bool = False) -> tuple:
        """The price one more of it gets now."""
        from . import catalog

        if (p.id, typed) not in self.fresh:
            cents, source, _ = (None, "typed", None) if typed else catalog.resolve(self.s, self.tenant_id, p, self.place, self.now)
            self.fresh[p.id, typed] = (cents, self.now) if source == "time" or p.id not in self.on_bill else self.on_bill[p.id]
        return self.fresh[p.id, typed]

    def extra_price(self, product_id: int) -> extras.Extra:
        from . import catalog

        p = self.s.scalar(select(Product).where(Product.id == product_id, Product.tenant_id == self.tenant_id, Product.active.is_(True)))
        if p is None:
            raise NotFound(f"product {product_id} not found")
        cents, since = self.new(p)
        if cents is None and since == self.now:
            raise catalog.NotSoldHere(f"product {p.sku} is not sold here (no approved price)")
        return extras.Extra(product_id, p.name, cents, since)

    def put_on(self, w: _Want, p: Product) -> None:
        own = None if self.express else w.line or (None if w.unit_price_cents is not None else self.moved_from(w, p))
        w.held = self.new(p, typed=w.unit_price_cents is not None) if own is None else (own.held_price_cents, own.priced_at)
        has = {x.product_id: x for x in extras.load(own.extras)} if own is not None else {}
        w.priced = [has.get(x) or self.extra_price(x) for x in w.extras]

    def moved_from(self, w: _Want, p: Product) -> OrderLine | None:
        """The line these units come from, when the clock has given the product another price since."""
        like = [x for x in self.off if x[0].product_id == p.id and x[1] >= w.quantity and x[0].unit_price_cents is None]
        if not like:
            return None
        row = max(like, key=lambda x: (extras.ids(x[0].extras) == w.extras, x[0].note == w.note))
        ln, (cents, since) = row[0], self.new(p)
        had = {x.product_id: x for x in extras.load(ln.extras)}
        if not (cents != ln.held_price_cents and (self.timed(p.id, ln.held_price_cents, ln.priced_at) or self.timed(p.id, cents, since))
                or any(self.timed(x.product_id, x.held_price_cents, x.priced_at) or self.timed(x.product_id, *self.extra_now(x.product_id))
                       for x in had.values() if x.product_id in w.extras)):
            return None
        row[1] -= w.quantity
        return ln

    def extra_now(self, product_id: int) -> tuple:
        x = self.extra_price(product_id)
        return x.held_price_cents, x.priced_at

    def moved(self, w: _Want, more: _Want) -> bool:
        """Does one more of this line cost something else because of the clock?"""
        return any(a.held_price_cents != b.held_price_cents and (self.timed(a.product_id, a.held_price_cents, a.priced_at)
                                                                 or self.timed(b.product_id, b.held_price_cents, b.priced_at))
                   for a, b in zip(_priced(w), _priced(more)))


def _priced(w: _Want) -> list:
    return [extras.Extra(w.product_id, "", *w.held), *w.priced]


def _new_units(want: list[_Want], parts: list, prices: _Prices, goods: dict[int, Product]) -> tuple[list[_Want], list]:
    """More of a line whose price the clock has changed: the new units go on a line of their own, or on the one that
    already has the price of now. A combo has its own price and stays whole."""
    out, their = list(want), list(parts)
    for w, part in zip(want, parts):
        if w.line is None or part is not None or w.unit_price_cents is not None or w.quantity <= w.line.quantity:
            continue
        more = _Want(w.product_id, w.quantity - w.line.quantity, note=w.note, course=w.course, extras=w.extras)
        prices.put_on(more, goods[w.product_id])
        if not prices.moved(w, more):
            continue
        w.quantity = w.line.quantity
        like = next((x for x, p in zip(out, their) if x is not w and p is None and (x.line is None or x.line.combo_no is None)
                     and (x.product_id, x.note, x.course, x.unit_price_cents, x.extras, x.cost)
                     == (more.product_id, more.note, more.course, None, more.extras, more.cost)), None)
        if like is None:
            out.append(more)
            their.append(None)
        elif like.quantity + more.quantity > 999:
            raise InvalidOrder("at most 999 of an item on one line")
        else:
            like.quantity += more.quantity
    return out, their


def _combo_parts(order: Order, want: list[_Want], express: bool) -> list:
    """What each wanted line is of a combo. A line on the bill keeps its combo or leaves it, and never joins one; a
    counter basket is worked out anew each time."""
    from . import combos

    was = {ln.combo_no: [x.id for x in order.lines if x.combo_no == ln.combo_no] for ln in order.lines if ln.combo_version_id}
    # The till's number only says which new lines go together: an ended combo keeps its own, and the till does not see it.
    top, fresh = max((ln.combo_no or 0 for ln in order.lines), default=0), {}
    out = []
    for w in want:
        mine = combos.of_line(w.line) if w.line else None
        if w.combo is None:
            part = mine if not express else None
        elif not w.combo:
            part = None
        elif w.line is None or express:
            if not express and w.combo[1] in was:
                raise InvalidOrder("this number is another combo on the bill")
            part = combos.Part(w.combo[1] if express else fresh.setdefault(w.combo[1], top + len(fresh) + 1), w.combo[0])
        elif mine is None or mine.no != w.combo[1]:
            raise InvalidOrder("a line on the bill does not join a combo")
        else:
            part = mine
        if part is not None and w.line is not None and w.line.discount_pct and not express:
            raise InvalidOrder("a part of a combo takes no other discount")
        out.append(part)
    if not express:
        for no, ids in was.items():
            left = [w.line.id for w, part in zip(want, out) if part is not None and part.no == no]
            if left and sorted(left) != sorted(ids):
                raise InvalidOrder("the lines of a combo go together: end the combo first")
    return out


def _put_combo(ln: OrderLine, part) -> None:
    """An ended combo leaves its number, which keeps the line apart from a plain one of the same product."""
    ln.combo_version_id, ln.combo_name, ln.combo_off_cents = (part.version_id, part.name, part.off_cents) if part else (None,) * 3
    if part is not None:
        ln.combo_no = part.no


def set_lines(s: Session, tenant_id: str, order_id: str, expected_version: int,
              lines: list[tuple], now: datetime, away: bool | None = None, day: date | None = None) -> Order:
    """Replace the order's lines with ``[(product_id, quantity[, unit_price_cents[, note[, course[, line_id[, extras[, combo]]]]]])]``.

    The third element is the typed amount of an open-price product ("vaba
    summa"), the fourth a kitchen note ("ilma sibulata"). A product marked sold
    out at this place may not be ADDED or increased; a line already on the bill
    stays payable. The note of a line the kitchen already has is locked: the
    kitchen would never see the change.

    A product may be on several lines ("one without onion, one plain"), each different in note,
    course or typed amount. ``line_id`` keeps an existing line. A row without it is the product's
    only line, or a new line when the product is not on the bill yet or another row of the request
    already names one of its lines.

    F62: a product keeps the price it had when it was put on the bill, also when more of it is
    added, on whichever line; taken off and put on again it gets the price of that moment. What is
    added after a time price began or ended is a line of its own at the price of now (``_Prices``). A
    counter basket is written anew before it is paid, so it always takes the price of now
    and no discount: one given to an abandoned basket never reaches the next customer.

    ``combo``: new lines with one number are the parts of one combo, in the order of its parts. Its lines stay
    together and have the same quantity; 0 on each of them ends it, and what is left costs its own price again.

    ``away``: the customer takes it along. Only the counter's hidden bill says so."""
    from . import availability, catalog, combos

    order = get_order(s, tenant_id, order_id)
    if away and order.table.kind != "express":
        raise InvalidOrder("only a counter sale is taken along")
    want = [_Want(*item) for item in lines]
    named = {w.product_id for w in want if w.line_id is not None}
    for w in want:
        w.note = (w.note or "").strip() or None
        if w.line_id is not None or (w.product_id not in named and not w.combo):      # a new combo is always new lines
            w.line = _line(s, order, expected_version, w.product_id, w.line_id)
            if w.line is None and w.line_id is not None:
                raise InvalidOrder("this line is not on the bill")
        w.extras = tuple(sorted(w.extras)) if w.extras is not None else extras.ids(w.line.extras) if w.line else ()
    express = order.table.kind == "express"
    parts = _combo_parts(order, want, express)
    kept = {w.line.id: w for w in want if w.line is not None}
    twice = InvalidOrder("the same item is listed twice: raise its quantity, or give the lines different notes")
    if len(kept) != sum(w.line is not None for w in want):
        raise twice
    goods: dict[int, Product] = {}
    for w in want:
        goods[w.product_id] = p = s.scalar(select(Product).where(
            Product.id == w.product_id, Product.tenant_id == tenant_id, Product.active.is_(True)))
        if p is None:
            raise NotFound(f"product {w.product_id} not found")
        availability.check_open_price(s, tenant_id, p, w.unit_price_cents)
    now_on: Counter[int] = Counter()
    wanted: Counter[int] = Counter()
    for count, rows in ((now_on, [(ln.product_id, ln.quantity, extras.ids(ln.extras)) for ln in order.lines]),
                        (wanted, [(w.product_id, w.quantity, w.extras) for w in want])):
        for pid, quantity, with_it in rows:
            for x in (pid, *with_it):
                count[x] += quantity
    more = [pid for pid in wanted if wanted[pid] > now_on[pid]]
    extras.require_offered(s, tenant_id, [(w.product_id, w.quantity, w.extras) for w in want
                                          if w.line is None or w.extras != extras.ids(w.line.extras)])
    availability.require_available(s, tenant_id, order.location_id, more, now)
    prices = _Prices(s, tenant_id, order, kept, now, express)
    for w in sorted(want, key=lambda w: w.line is not None):
        prices.put_on(w, goods[w.product_id])
    if not express:
        want, parts = _new_units(want, parts, prices, goods)
    if len({(w.product_id, w.note, w.course, w.unit_price_cents, w.extras, w.cost,
             (parts[i].no, i) if parts[i] else w.line.combo_no if w.line and not express else None)
            for i, w in enumerate(want)}) != len(want):                       # "2 kohvi + kook": a combo may have a product twice
        raise twice
    if any(parts):
        parts = combos.work_out(s, tenant_id, [(part, w.product_id, w.unit_price_cents or w.held[0] or 0, w.quantity)
                                               for part, w in zip(parts, want)], location_id=order.location_id, day=day or now.date())
    _bump(s, tenant_id, order_id, expected_version, now)
    if express:
        order.away = bool(away)
    for ln in order.lines:
        w = kept.get(ln.id)
        if (w.quantity if w else 0) < ln.sent_quantity:
            s.rollback()
            raise InvalidOrder(f"cannot go below {ln.sent_quantity} already sent to the kitchen")
        if w and ln.sent_quantity and w.note != ln.note:
            s.rollback()
            raise NoteLocked("the kitchen already has this item; its note can no longer change")
        if w and ln.sent_quantity and w.extras != extras.ids(ln.extras):
            s.rollback()
            raise NoteLocked("the kitchen already has this item; its extras can no longer change")
        if w and ln.sent_quantity and w.course != ln.course:
            s.rollback()
            raise CourseLocked("the kitchen already has this item; its course can no longer change")
    for ln in list(order.lines):
        if ln.id not in kept:
            s.delete(ln)
    limits = discounts.Limits(s, tenant_id, order.location_id) if any(ln.discount_pct for ln in order.lines) else None
    for w, part in zip(want, parts):
        ln = w.line
        if ln is None:
            ln = OrderLine(order_id=order_id, tenant_id=tenant_id, product_id=w.product_id, sent_quantity=0)
            s.add(ln)
        ln.quantity, ln.unit_price_cents, ln.note, ln.course = w.quantity, w.unit_price_cents, w.note, w.course
        ln.held_price_cents, ln.priced_at = w.held
        if order.table.kind == "express":
            _put_discount(ln)
            ln.combo_no = None
        _put_combo(ln, part)
        ln.extras = extras.dump(discounts.with_shares(limits, w.priced, ln.discount_pct)
                                if ln.discount_pct and w.extras else [dataclasses.replace(x, pct=None) for x in w.priced])
    _order_event(s, order, "order.changed", now, version=expected_version + 1)
    s.commit()
    return get_order(s, tenant_id, order_id)


def _hash(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


class InvalidRoute(DomainError):
    status_code = 422
    code = "invalid_route"


class Router:
    """Owner 08.12: which kitchen makes a line, as set in the office.

    A route of the selling register wins; else the location default (register NULL);
    else None (unrouted: every kitchen screen of the place shows the line, as before)."""

    def __init__(self, s: Session, tenant_id: str, location_id: int, register_id: int | None):
        self.s, self.tenant_id, self.location_id, self.register_id = s, tenant_id, location_id, register_id
        self._cache: dict[str, int | None] = {}

    def __call__(self, station: str | None) -> int | None:
        if not station:
            return None
        if station not in self._cache:
            q = (select(KitchenRoute.kitchen_id).join(Kitchen, Kitchen.id == KitchenRoute.kitchen_id)
                 .where(KitchenRoute.tenant_id == self.tenant_id, KitchenRoute.location_id == self.location_id,
                        KitchenRoute.station == station, Kitchen.active.is_(True)))
            k = None
            if self.register_id is not None:
                k = self.s.scalar(q.where(KitchenRoute.register_id == self.register_id))
            if k is None:
                k = self.s.scalar(q.where(KitchenRoute.register_id.is_(None)))
            self._cache[station] = k
        return self._cache[station]


def held(order: Order, ln: OrderLine) -> bool:
    """Owner 08.12 (käigud): a line of a course not yet called waits ("HOIA")."""
    return ln.course is not None and ln.course > order.fired_course


def send_to_kitchen(s: Session, tenant_id: str, order_id: str, expected_version: int,
                    idempotency_key: str, now: datetime,
                    register_id: int | None = None, course: int | None = None) -> tuple[KitchenTicket, bool]:
    """Create a ticket with the not-yet-sent quantities. Idempotent per key.

    Courses (owner 08.12): lines of a course not yet called are held. ``course`` calls that
    course ("Saada käik 2"): the bill's ``fired_course`` rises to it and its lines go too."""
    existing = s.scalar(select(KitchenTicket).where(KitchenTicket.tenant_id == tenant_id,
                                                    KitchenTicket.idempotency_key == idempotency_key))
    if existing is not None:
        if existing.order_id != order_id:
            raise IdempotencyConflict("Idempotency-Key was already used for another order")
        return existing, True
    order = get_order(s, tenant_id, order_id)
    stations = dict(s.execute(select(Product.id, Product.prep_station).where(
        Product.tenant_id == tenant_id, Product.id.in_([ln.product_id for ln in order.lines]))).all())
    # Only what is made somewhere goes on a ticket; counter items (bottled water) never do.
    waiting = [ln for ln in order.lines if ln.quantity > ln.sent_quantity and stations.get(ln.product_id)]
    if course is not None:
        if not any(ln.course == course and held(order, ln) for ln in waiting):
            raise NothingToSend(f"course {course} has nothing waiting")
        _bump(s, tenant_id, order_id, expected_version, now)
        order.fired_course = course
    unsent = [ln for ln in waiting if not held(order, ln)]
    if not unsent:
        s.rollback()
        raise NothingToSend("nothing on this order is waiting for the kitchen or the bar"
                            + (" (later courses are held: call them with \"Saada käik\")" if waiting else ""))
    if course is None:
        _bump(s, tenant_id, order_id, expected_version, now)
    no = services.next_number(s, tenant_id, "kitchen_ticket", KitchenTicket, KitchenTicket.ticket_no)
    ticket = KitchenTicket(id=str(uuid.uuid4()), tenant_id=tenant_id, location_id=order.location_id,
                           order_id=order_id, ticket_no=no, table_name=order.table.name, status="new",
                           idempotency_key=idempotency_key, created_at=now)
    s.add(ticket)
    route = Router(s, tenant_id, order.location_id, register_id)
    for ln in unsent:
        name = s.scalar(select(Product.name).where(Product.id == ln.product_id))
        s.add(KitchenTicketLine(ticket_id=ticket.id, tenant_id=tenant_id, product_id=ln.product_id, name=name,
                                quantity=ln.quantity - ln.sent_quantity, station=stations[ln.product_id],
                                note=ln.note, extras=extras.on_line(ln.extras), combo_name=ln.combo_name,
                                kitchen_id=route(stations[ln.product_id]), course=ln.course))
        ln.sent_quantity = ln.quantity
    _order_event(s, order, "order.changed", now, version=expected_version + 1)
    _ticket_event(s, ticket, "kitchen.ticket.created", now, version=1)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        again = s.scalar(select(KitchenTicket).where(KitchenTicket.tenant_id == tenant_id,
                                                     KitchenTicket.idempotency_key == idempotency_key))
        if again is not None and again.order_id == order_id:
            return again, True
        raise Conflict("concurrent kitchen send; reload the order and retry")
    s.refresh(ticket)
    return ticket, False


class NoteLocked(Conflict):
    code = "note_locked"


class CourseLocked(Conflict):
    code = "course_locked"


class TableSale(Conflict):
    code = "table_sale"


class CounterTicketPlan:
    """#60 load test (11.12): what a NEW counter sale's ticket needs that does not depend on
    the sale row - the products' stations, the register and its kitchen routes - read
    BEFORE the sale takes the tenant receipt counter. That counter's row lock is held until
    commit and every till of the tenant queues on it, so inside that window only the
    ticket rows themselves are written. Reading early changes nothing else: the same
    rows are read in the same transaction, just before the drawer and counter locks."""

    def __init__(self, s: Session, tenant_id: str, register_id: int, product_ids: list[int]):
        self.tenant_id = tenant_id
        self.stations: dict[int, str | None] = dict(s.execute(select(Product.id, Product.prep_station).where(
            Product.tenant_id == tenant_id, Product.id.in_(product_ids))).all()) if product_ids else {}
        self.register: Register | None = None
        self.route: Router | None = None
        if any(self.stations.values()):
            self.register = s.scalar(select(Register).where(Register.tenant_id == tenant_id,
                                                            Register.id == register_id))
            if self.register is not None:
                self.route = Router(s, tenant_id, self.register.location_id, self.register.id)
                for station in {x for x in self.stations.values() if x}:
                    self.route(station)                       # warm the cache now, not under the lock

    def write(self, s: Session, sale: Sale, now: datetime) -> KitchenTicket | None:
        """``before_commit`` of the new sale: add its ticket (no commit)."""
        return counter_ticket_in_tx(s, self.tenant_id, sale.id, now, plan=self, sale=sale)


def counter_ticket_in_tx(s: Session, tenant_id: str, sale_id: str, now: datetime, *,
                         plan: CounterTicketPlan | None = None, sale: Sale | None = None) -> KitchenTicket | None:
    """Add the kitchen / bar ticket of a counter sale to the CURRENT transaction (no commit).

    #68 P0: called just before the sale commits, so money and the ticket are one atomic
    write: a browser closed right after the payment can no longer leave a paid order that
    the kitchen never sees. Returns None when nothing on the sale is made at a station or
    when the ticket already exists (key ``sale:<id>``).

    With ``plan`` (a sale created in this transaction) nothing is read here: the sale id is
    new, so no ticket can exist yet (``uq_ticket_idempotency`` still guards it), and the
    stations and routes were read before the receipt counter was taken."""
    key = f"sale:{sale_id}"
    if plan is not None and sale is not None and (plan.register is not None or not any(plan.stations.values())):
        stations, route, reg = plan.stations, plan.route, plan.register
        lines = sale.lines
        made = [ln for ln in lines if stations.get(ln.product_id) and not ln.extra_of]
        if not made:
            return None
    else:
        if s.scalar(select(KitchenTicket.id).where(KitchenTicket.tenant_id == tenant_id,
                                                   KitchenTicket.idempotency_key == key)) is not None:
            return None
        s.flush()
        sale = s.scalar(select(Sale).where(Sale.id == sale_id, Sale.tenant_id == tenant_id))
        lines = list(s.scalars(select(SaleLine).where(SaleLine.sale_id == sale_id).order_by(SaleLine.line_no)))
        stations = dict(s.execute(select(Product.id, Product.prep_station).where(
            Product.tenant_id == tenant_id, Product.id.in_([ln.product_id for ln in lines]))).all())
        made = [ln for ln in lines if stations.get(ln.product_id) and not ln.extra_of]
        if not made:
            return None
        reg = s.scalar(select(Register).where(Register.id == sale.register_id))
        route = Router(s, tenant_id, reg.location_id, reg.id)
    no = services.next_number(s, tenant_id, "kitchen_ticket", KitchenTicket, KitchenTicket.ticket_no)
    ticket = KitchenTicket(id=str(uuid.uuid4()), tenant_id=tenant_id, location_id=reg.location_id,
                           order_id=None, sale_id=sale_id, kind="counter", ticket_no=no,
                           table_name=f"Leti tellimus · {reg.name}", status="new", idempotency_key=key,
                           created_at=now, away=sale.away)
    s.add(ticket)
    for ln in made:
        s.add(KitchenTicketLine(ticket_id=ticket.id, tenant_id=tenant_id, product_id=ln.product_id, name=ln.name,
                                quantity=ln.quantity, station=stations[ln.product_id], note=ln.note, combo_name=ln.combo_name,
                                extras=extras.words([x.name for x in lines if x.extra_of == ln.line_no
                                                     for _ in range(x.quantity // ln.quantity)]),
                                kitchen_id=route(stations[ln.product_id])))
    _ticket_event(s, ticket, "kitchen.ticket.created", now, version=1)
    return ticket


def send_sale_to_kitchen(s: Session, tenant_id: str, sale_id: str, now: datetime) -> tuple[KitchenTicket, bool]:
    """Counter (express) sale: the customer pays first, then what is made goes to the kitchen or bar
    (quick-service pattern). Exactly one ticket per sale: the sale id is the idempotency key. Since
    #68 the ticket is normally written WITH the sale, so this call replays it (the till shows the
    number); for an older sale without one it creates it. A table bill is never sent from its
    receipt: its items went to the kitchen from the open bill."""
    sale = s.scalar(select(Sale).where(Sale.id == sale_id, Sale.tenant_id == tenant_id))
    if sale is None:
        raise NotFound("sale not found")
    key = f"sale:{sale.id}"
    existing = s.scalar(select(KitchenTicket).where(KitchenTicket.tenant_id == tenant_id,
                                                    KitchenTicket.idempotency_key == key))
    if existing is not None:
        return existing, True
    order = s.scalar(select(Order).where(Order.tenant_id == tenant_id, Order.sale_id == sale.id))
    if order is not None and order.table.kind != "express":
        raise TableSale("a table bill goes to the kitchen from the open bill, not from its receipt")
    ticket = counter_ticket_in_tx(s, tenant_id, sale.id, now)
    if ticket is None:
        raise NothingToSend("nothing on this sale is made in the kitchen or at the bar")
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        again = s.scalar(select(KitchenTicket).where(KitchenTicket.tenant_id == tenant_id,
                                                     KitchenTicket.idempotency_key == key))
        if again is not None:
            return again, True
        raise Conflict("concurrent kitchen send; retry")
    s.refresh(ticket)
    return ticket, False


OPEN_TICKET_CAP = 500     # a kitchen queue longer than this is an incident, not a screen
READY_HISTORY = 20       # recently finished tickets shown for "kutsu tagasi" / handing out


TICKET_DONE = ("ready", "served")   # served = handed to the customer (owner 08.12)


def list_tickets(s: Session, tenant_id: str, location_id: int | None = None,
                 kitchen_id: int | None = None) -> list[KitchenTicket]:
    """The kitchen screen of ONE place (AION #127): every unfinished ticket of that place plus its
    last finished ones. The place filter is applied in the query BEFORE any limit, so a busy
    kitchen elsewhere can never push an unfinished ticket off this screen. None = whole tenant
    (demo identity / an owner without a place).

    ``kitchen_id`` (owner 08.12): only tickets with a line for THAT kitchen (or an unrouted
    line); "unfinished" means that kitchen's lines are not done yet, whatever other kitchens do."""
    base = select(KitchenTicket).where(KitchenTicket.tenant_id == tenant_id)
    if location_id is not None:
        base = base.where(KitchenTicket.location_id == location_id)
    if kitchen_id is None:
        unfinished = base.where(KitchenTicket.status.not_in(TICKET_DONE))
        finished = base.where(KitchenTicket.status.in_(TICKET_DONE))
    else:
        mine = (KitchenTicketLine.kitchen_id == kitchen_id) | KitchenTicketLine.kitchen_id.is_(None)
        waiting = select(KitchenTicketLine.ticket_id).where(KitchenTicketLine.tenant_id == tenant_id, mine,
                                                            KitchenTicketLine.ready_at.is_(None))
        touches = select(KitchenTicketLine.ticket_id).where(KitchenTicketLine.tenant_id == tenant_id,
                                                            KitchenTicketLine.kitchen_id == kitchen_id)
        unfinished = base.where(KitchenTicket.id.in_(waiting), KitchenTicket.status.not_in(TICKET_DONE))
        finished = base.where(KitchenTicket.id.in_(touches), KitchenTicket.id.not_in(waiting))
    # Both parts in ONE statement (F198): read one after the other, a ticket finished in between came twice and one
    # taken back in between did not come at all.
    part = [q.with_only_columns(KitchenTicket.id).order_by(KitchenTicket.ticket_no.desc()).limit(n).subquery()
            for q, n in ((unfinished, OPEN_TICKET_CAP), (finished, READY_HISTORY))]
    return list(s.scalars(base.where(or_(*(KitchenTicket.id.in_(select(x.c.id)) for x in part)))
                          .order_by(KitchenTicket.ticket_no.desc())))


def get_ticket(s: Session, tenant_id: str, ticket_id: str) -> KitchenTicket:
    t = s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id, KitchenTicket.tenant_id == tenant_id))
    if t is None:
        raise NotFound("ticket not found")
    return t


def _makes(ln: KitchenTicketLine, kitchen_id: int | None, station: str | None) -> bool:
    """Does this screen (its kitchen and/or its station view) show the line? A line without a
    kitchen is on every kitchen's screen; one without a station is the kitchen's."""
    return ((kitchen_id is None or ln.kitchen_id in (kitchen_id, None))
            and (station is None or (ln.station or "kitchen") == station))


def _own_lines(stmt, kitchen_id: int | None, station: str | None):
    """The same rule as ``_makes`` for a bulk update."""
    if kitchen_id is not None:
        stmt = stmt.where((KitchenTicketLine.kitchen_id == kitchen_id) | KitchenTicketLine.kitchen_id.is_(None))
    if station is not None:
        stmt = stmt.where(func.coalesce(KitchenTicketLine.station, "kitchen") == station)
    return stmt


def mark_ready(s: Session, tenant_id: str, ticket_id: str, now: datetime,
               kitchen_id: int | None = None, station: str | None = None) -> KitchenTicket:
    """A kitchen finished its part. With ``kitchen_id`` only that kitchen's lines (and unrouted
    ones) are marked; the ticket is READY only when every line is done (#68: the bar does not
    finish the kitchen's food); ``station`` does the same for a "Köök" / "Baar" view of a place
    without named kitchens. Without either, the whole ticket (one-screen places, as before).
    Idempotent; exactly one "ready" event per ticket even if two screens tap at once."""
    t = s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id, KitchenTicket.tenant_id == tenant_id))
    if t is None:
        raise NotFound("ticket not found")
    if not any(_makes(ln, kitchen_id, station) for ln in t.lines):
        raise NotFound("this ticket has nothing for this kitchen")
    if t.status in TICKET_DONE:
        return t
    lines = update(KitchenTicketLine).where(KitchenTicketLine.ticket_id == t.id,
                                            KitchenTicketLine.ready_at.is_(None))
    lines = _own_lines(lines, kitchen_id, station)
    s.execute(lines.values(ready_at=now).execution_options(synchronize_session=False))
    left = s.scalar(select(func.count()).select_from(KitchenTicketLine).where(
        KitchenTicketLine.ticket_id == t.id, KitchenTicketLine.ready_at.is_(None)))
    if not left:
        res = s.execute(update(KitchenTicket).where(KitchenTicket.id == t.id, KitchenTicket.status != "ready")
                        .values(status="ready", ready_at=now).execution_options(synchronize_session=False))
        if res.rowcount == 1:
            t = s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id)
                         .execution_options(populate_existing=True))
            _ticket_event(s, t, "kitchen.ticket.ready", now, version=_ticket_version(s, t) + 1)
    s.commit()
    s.expire_all()   # lines were updated in bulk: re-read them
    return s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id))


class TicketDone(Conflict):
    code = "ticket_done"


def start_ticket(s: Session, tenant_id: str, ticket_id: str, now: datetime,
                 kitchen_id: int | None = None, station: str | None = None) -> KitchenTicket:
    """Owner 08.12 ("töös"): a cook started the ticket. Its (this kitchen's) open lines get
    ``started_at``; a new ticket becomes ``in_progress`` with ONE started event, so the waiter
    and the pickup screen see that the kitchen is on it. Idempotent. A finished, handed-over
    or void ticket is not started (409)."""
    t = s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id, KitchenTicket.tenant_id == tenant_id))
    if t is None:
        raise NotFound("ticket not found")
    if not any(_makes(ln, kitchen_id, station) for ln in t.lines):
        raise NotFound("this ticket has nothing for this kitchen")
    if t.kind == "void":
        raise TicketDone("a void ticket is not cooked")
    if t.status in TICKET_DONE:
        raise TicketDone("the ticket is already done")
    lines = update(KitchenTicketLine).where(KitchenTicketLine.ticket_id == t.id,
                                            KitchenTicketLine.ready_at.is_(None),
                                            KitchenTicketLine.started_at.is_(None))
    lines = _own_lines(lines, kitchen_id, station)
    s.execute(lines.values(started_at=now).execution_options(synchronize_session=False))
    res = s.execute(update(KitchenTicket).where(KitchenTicket.id == t.id, KitchenTicket.status == "new")
                    .values(status="in_progress").execution_options(synchronize_session=False))
    if res.rowcount == 1:
        t = s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id)
                     .execution_options(populate_existing=True))
        _ticket_event(s, t, "kitchen.ticket.started", now, version=_ticket_version(s, t) + 1)
    s.commit()
    s.expire_all()
    return s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id))


def cross_off(s: Session, tenant_id: str, ticket_id: str, line_id: int, now: datetime, *, done: bool = True,
              kitchen_id: int | None = None, station: str | None = None) -> KitchenTicket:
    """One item of a ticket is made (``done``) or is not after all. The first one starts the ticket; the last one
    of this screen's part is the same as "Märgi valmis", and only then is the waiter told."""
    # two cooks may cross the last two items at the same moment: one after the other, so one of them sees it whole
    t = s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id, KitchenTicket.tenant_id == tenant_id)
                 .with_for_update(key_share=True).execution_options(populate_existing=True))
    if t is None:
        raise NotFound("ticket not found")
    own = list(s.scalars(select(KitchenTicketLine).where(KitchenTicketLine.ticket_id == t.id)
                         .execution_options(populate_existing=True)))
    own = [ln for ln in own if _makes(ln, kitchen_id, station)]
    line = next((ln for ln in own if ln.id == line_id), None)
    if line is None:
        raise NotFound("this ticket has nothing for this kitchen")
    if t.kind == "void":
        raise TicketDone("a void ticket is not cooked")
    if line.ready_at is not None or t.status in TICKET_DONE:
        if done:
            return t                                             # a repeated tap
        raise TicketDone("the ticket is already done")
    if (line.crossed_at is not None) == done:
        return t
    s.execute(update(KitchenTicketLine).where(KitchenTicketLine.id == line.id)
              .values(crossed_at=now if done else None).execution_options(synchronize_session=False))
    if done and t.status == "new":
        s.execute(update(KitchenTicket).where(KitchenTicket.id == t.id).values(status="in_progress")
                  .execution_options(synchronize_session=False))
        s.refresh(t)
        _ticket_event(s, t, "kitchen.ticket.started", now, version=_ticket_version(s, t) + 1)
    if done and all(ln.id == line.id or ln.crossed_at or ln.ready_at for ln in own):
        return mark_ready(s, tenant_id, ticket_id, now, kitchen_id=kitchen_id, station=station)
    _ticket_event(s, t, "kitchen.ticket.crossed", now, version=_ticket_version(s, t) + 1)
    s.commit()
    s.expire_all()
    return s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id))


def _ticket_version(s: Session, t: KitchenTicket) -> int:
    """Events so far for this ticket (created, ready, recalled, ready …): the next one is +1."""
    from .models import OutboxEvent
    return s.scalar(select(func.count()).select_from(OutboxEvent).where(
        OutboxEvent.tenant_id == t.tenant_id, OutboxEvent.aggregate_type == "kitchen_ticket",
        OutboxEvent.aggregate_id == t.id)) or 1


def recall_ticket(s: Session, tenant_id: str, ticket_id: str, now: datetime,
                  kitchen_id: int | None = None, station: str | None = None) -> KitchenTicket:
    """Owner 08.12 ("kutsu tagasi"): a cook tapped "valmis" by mistake. The kitchen's lines are
    open again and a finished ticket goes back on the screen ("new": the cook starts it again),
    with one recalled event.
    With ``kitchen_id`` only that kitchen's (and unrouted) lines: the bar cannot reopen the
    grill's work. Idempotent: recalling an unfinished ticket changes nothing."""
    t = s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id, KitchenTicket.tenant_id == tenant_id))
    if t is None:
        raise NotFound("ticket not found")
    if not any(_makes(ln, kitchen_id, station) for ln in t.lines):
        raise NotFound("this ticket has nothing for this kitchen")
    if t.status == "served":
        raise TicketServed("the order was already handed over; it is not recalled")
    lines = update(KitchenTicketLine).where(KitchenTicketLine.ticket_id == t.id,
                                            KitchenTicketLine.ready_at.is_not(None))
    # F67: food already at a table is not cooked again.
    taken = set(s.scalars(select(KitchenLineDelivery.ticket_line_id).where(
        KitchenLineDelivery.tenant_id == tenant_id, KitchenLineDelivery.ticket_line_id.in_([ln.id for ln in t.lines]))))
    if all(ln.id in taken for ln in t.lines if _makes(ln, kitchen_id, station)):
        raise TicketServed("this food was already taken to the table; it is not recalled")
    lines = _own_lines(lines.where(KitchenTicketLine.id.not_in(taken)), kitchen_id, station)
    reopened = s.execute(lines.values(ready_at=None, started_at=None, crossed_at=None).execution_options(synchronize_session=False)).rowcount
    if reopened or (kitchen_id is None and station is None):
        res = s.execute(update(KitchenTicket).where(KitchenTicket.id == t.id, KitchenTicket.status == "ready")
                        .values(status="new", ready_at=None).execution_options(synchronize_session=False))
        if res.rowcount == 1:
            t = s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id)
                         .execution_options(populate_existing=True))
            _ticket_event(s, t, "kitchen.ticket.recalled", now, version=_ticket_version(s, t) + 1)
    s.commit()
    s.expire_all()
    return s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id))


class TicketServed(Conflict):
    code = "ticket_served"


class TicketNotReady(Conflict):
    code = "ticket_not_ready"


def mark_served(s: Session, tenant_id: str, ticket_id: str, now: datetime) -> KitchenTicket:
    """Owner 08.12 ("välja antud"): the ready order was handed to the customer, so its number
    leaves the pickup screen. Only a READY ticket; idempotent; one served event."""
    t = s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id, KitchenTicket.tenant_id == tenant_id))
    if t is None:
        raise NotFound("ticket not found")
    if t.status == "served":
        return t
    if t.status != "ready" or t.kind == "void":
        raise TicketNotReady("only a ready order is handed over")
    res = s.execute(update(KitchenTicket).where(KitchenTicket.id == t.id, KitchenTicket.status == "ready")
                    .values(status="served").execution_options(synchronize_session=False))
    if res.rowcount == 1:
        t = s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id)
                     .execution_options(populate_existing=True))
        _ticket_event(s, t, "kitchen.ticket.served", now, version=_ticket_version(s, t) + 1)
    s.commit()
    return s.scalar(select(KitchenTicket).where(KitchenTicket.id == ticket_id).execution_options(populate_existing=True))


PICKUP_WINDOW_H = 4
PICKUP_MAX = 30


def pickup_board(s: Session, tenant_id: str, location_id: int | None, now: datetime) -> dict:
    """The customer display at the counter (owner 08.12): order numbers being made and ready
    to collect, of THIS place, from the last few hours. Numbers only – no names or items."""
    from datetime import timedelta
    q = select(KitchenTicket.ticket_no, KitchenTicket.status, KitchenTicket.ready_at).where(
        KitchenTicket.tenant_id == tenant_id, KitchenTicket.kind == "counter",
        KitchenTicket.created_at >= now - timedelta(hours=PICKUP_WINDOW_H),
        KitchenTicket.status.in_(("new", "in_progress", "ready")))
    if location_id is not None:
        q = q.where(KitchenTicket.location_id == location_id)
    rows = s.execute(q.order_by(KitchenTicket.ticket_no)).all()      # one reading, so a number is in one list (F198)
    ready = sorted((r for r in rows if r.status == "ready"), key=lambda r: (r.ready_at or now, r.ticket_no), reverse=True)
    return {"preparing": [r.ticket_no for r in rows if r.status != "ready"][:PICKUP_MAX],
            "ready": [r.ticket_no for r in ready[:PICKUP_MAX]]}


def pay_order_cash(s: Session, *, tenant_id: str, order_id: str, expected_version: int, register_id: int,
                   cashier_id: str, tendered_cents: int, idempotency_key: str, settings: Settings,
                   now: datetime, actor_device_id: str | None = None,
                   actor_session_id: str | None = None) -> tuple[Sale, bool]:
    """Sale for the order's current lines + order -> paid, in ONE transaction."""
    # A replay with the same key returns the original sale even though the
    # order is already paid (lines of a paid order are immutable).
    order = get_order(s, tenant_id, order_id)
    if not order.lines:
        raise InvalidOrder("order is empty")
    # Lock order (C3): bill row first, then the drawer inside the sale — the
    # same order as split payments, so the two paths cannot deadlock.
    s.execute(select(Order.id).where(Order.id == order_id, Order.tenant_id == tenant_id).with_for_update(key_share=True))
    lock_parts(s, tenant_id, order_id)
    require_prices_of_now(s, tenant_id, order, now)                         # a paid bill passes: a repeat gets its sale
    lines = [services.line_request(ln) for ln in order.lines]

    def close_order(sess: Session, sale: Sale) -> None:
        res = sess.execute(update(Order).where(
            Order.id == order_id, Order.tenant_id == tenant_id, Order.status == "open",
            Order.version == expected_version,
        ).values(status="paid", sale_id=sale.id, version=Order.version + 1, updated_at=now)
            .execution_options(synchronize_session=False))
        if res.rowcount != 1:
            raise OrderChanged("order was changed or paid on another device")
        events.emit(sess, tenant_id=tenant_id, type="order.closed", payload={
            "order_id": order_id, "table_id": order.table_id, "status": "paid", "version": expected_version + 1,
            "sale_id": sale.id}, aggregate_type="order", aggregate_id=order_id,
            aggregate_version=expected_version + 1, now=now, location_id=order.location_id)
        hand_over(sess, tenant_id, order_id, now)
        if ticket_plan is not None:                 # #68: a counter sale's ticket is written with it
            ticket_plan.write(sess, sale, now)

    def entry(sale: Sale, sold: list[SaleLine]) -> dict:
        from . import payments
        from .models import Payment
        return payments.bill_entry(s, settings, order, sold, [Payment(
            id=str(uuid.uuid4()), tenant_id=tenant_id, order_id=order_id, method="cash", status="captured",
            amount_cents=sale.total_cents, rounding_cents=sale.cash_rounding_cents, tendered_cents=sale.tendered_cents,
            change_cents=sale.change_cents, drawer_session_id=sale.drawer_session_id, created_by=cashier_id,
            created_at=now)], now)

    counter = order.table.kind == "express"
    ticket_plan = CounterTicketPlan(s, tenant_id, register_id, [ln.product_id for ln in lines]) if counter else None
    return services.create_cash_sale(
        s, tenant_id=tenant_id, register_id=register_id, cashier_id=cashier_id,
        idempotency_key=idempotency_key, lines=lines, tendered_cents=tendered_cents,
        settings=settings, now=now, before_commit=close_order, away=order.away, entry=entry,
        hash_extra={"order_id": order_id, "order_version": expected_version},
        actor_device_id=actor_device_id, actor_session_id=actor_session_id,
    )


def require_prices_of_now(s: Session, tenant_id: str, order: Order, now: datetime) -> None:
    """A counter sale costs what its goods cost when it is paid (owner 30.12): a basket written before a time price
    began or ended is written again first. Once a part is paid its prices stay, as on a table's bill."""
    from . import catalog

    if order.table.kind != "express" or order.sale_id is not None or s.scalar(select(Payment.id).where(
            Payment.order_id == order.id, Payment.tenant_id == tenant_id, Payment.status != "declined").limit(1)):
        return
    for x in [y for ln in order.lines if not ln.combo_version_id for y in (ln, *extras.load(ln.extras))]:
        if x.held_price_cents is None:
            continue
        cents, source, _ = catalog.resolve(s, tenant_id, s.get(Product, x.product_id), order.location_id, now)
        if cents != x.held_price_cents and (source == "time" or catalog.at_time_price(
                s, tenant_id, x.product_id, order.location_id, x.priced_at, x.held_price_cents)):
            raise services.PriceMoved("a price changed with the clock: write the basket again")


# ---------------------------------------------------------- operation status


def operation_status(s: Session, tenant_id: str, idempotency_key: str) -> dict:
    """Authoritative server answer: was a money operation with this key recorded?"""
    sale = s.scalar(select(Sale).where(Sale.tenant_id == tenant_id, Sale.idempotency_key == idempotency_key))
    if sale is not None:
        return {"status": "recorded", "kind": "sale", "id": sale.id}
    refund = s.scalar(select(Refund).where(Refund.tenant_id == tenant_id, Refund.idempotency_key == idempotency_key))
    if refund is not None:
        return {"status": "recorded", "kind": "refund", "id": refund.id}
    from .models import DrawerCashMovement

    cash = s.scalar(select(DrawerCashMovement).where(DrawerCashMovement.tenant_id == tenant_id,
                                                     DrawerCashMovement.idempotency_key == idempotency_key))
    if cash is not None:
        return {"status": "recorded", "kind": "cash_movement", "id": cash.id}

    pay = s.scalar(select(Payment).where(Payment.tenant_id == tenant_id, Payment.idempotency_key == idempotency_key))
    if pay is not None:
        return {"status": "recorded", "kind": "payment", "id": pay.id}
    return {"status": "not_recorded"}


# ------------------------------------------------------------------ voids
# Owner 07.12 ("tühistus"): an item the kitchen already has can only leave an open
# bill as a void – with a reason, a manager's approval (the API checks it) and a
# void ticket so the kitchen stops making it. Unsent items are simply removed.

VOID_REASONS = ("CUSTOMER_CHANGED", "KITCHEN_ERROR", "WRONG_ITEM", "OTHER")


def void_request_hash(order_id: str, product_id: int, quantity: int, reason_code: str,
                      reason_text: str | None, line_id: int | None = None) -> str:
    """What a manager approves: exactly this item, quantity and reason (not the bill version)."""
    return _hash({"order_id": order_id, "product_id": product_id, "quantity": quantity,
                  "reason_code": reason_code, "reason_text": (reason_text or "").strip() or None,
                  **({} if line_id is None else {"line_id": line_id})})


def _end_combo(s: Session, order: Order, line: OrderLine, quantity: int) -> None:
    """``quantity`` units of one part go away: as many combos end, and their other parts cost their own price again,
    on lines of their own while some of the combos stay."""
    others = [ln for ln in order.lines if ln.combo_no == line.combo_no and ln.combo_version_id and ln is not line]
    if quantity >= line.quantity:
        for ln in (line, *others):
            _put_combo(ln, None)
        return
    no = 1 + max(ln.combo_no or 0 for ln in order.lines)
    for ln in others:
        sent = min(quantity, ln.sent_quantity)
        ln.quantity -= quantity
        ln.sent_quantity -= sent
        order.lines.append(_copy(ln, order.id, quantity, sent, combo_no=no, combo_version_id=None, combo_name=None, combo_off_cents=None))


def _copy(ln: OrderLine, order_id: str, quantity: int, sent: int, **other) -> OrderLine:
    """Units of a line on a line of their own, with everything that is said of them."""
    same = {c.name: getattr(ln, c.name) for c in OrderLine.__table__.columns if c.name not in ("id", "order_id", "quantity", "sent_quantity")}
    return OrderLine(order_id=order_id, quantity=quantity, sent_quantity=sent, **{**same, **other})


def void_sent(s: Session, tenant_id: str, order_id: str, expected_version: int, *, product_id: int,
              quantity: int, reason_code: str, reason_text: str | None, actor: str,
              approved_by: str | None, approval_id: str | None, idempotency_key: str,
              now: datetime, before_commit=None, line_id: int | None = None) -> tuple[OrderVoid, KitchenTicket, bool]:
    """Take ``quantity`` sent units of a bill line off an open bill. Idempotent per key."""
    ticket = s.scalar(select(KitchenTicket).where(KitchenTicket.tenant_id == tenant_id,
                                                  KitchenTicket.idempotency_key == idempotency_key))
    if ticket is not None:
        v = s.scalar(select(OrderVoid).where(OrderVoid.ticket_id == ticket.id))
        if v is None or v.order_id != order_id:
            raise IdempotencyConflict("Idempotency-Key was already used for another request")
        return v, ticket, True
    if reason_code not in VOID_REASONS:
        raise InvalidOrder("unknown void reason")
    text = (reason_text or "").strip() or None
    if reason_code == "OTHER" and (text is None or len(text) < 3):
        raise InvalidOrder("describe the reason (at least 3 characters)")
    order = get_order(s, tenant_id, order_id)
    line = _line(s, order, expected_version, product_id, line_id)
    if line is None or line.sent_quantity <= 0:
        raise InvalidOrder("only an item the kitchen already has is voided; remove an unsent item instead")
    if quantity < 1 or quantity > line.sent_quantity:
        raise InvalidOrder(f"at most {line.sent_quantity} of this item was sent to the kitchen")
    _bump(s, tenant_id, order_id, expected_version, now)       # open bill + version check
    product = s.get(Product, product_id)
    no = services.next_number(s, tenant_id, "kitchen_ticket", KitchenTicket, KitchenTicket.ticket_no)
    ticket = KitchenTicket(id=str(uuid.uuid4()), tenant_id=tenant_id, location_id=order.location_id,
                           order_id=order_id, kind="void", ticket_no=no, table_name=order.table.name,
                           status="new", idempotency_key=idempotency_key, created_at=now)
    s.add(ticket)
    reason_et = {"CUSTOMER_CHANGED": "klient loobus", "KITCHEN_ERROR": "köögi viga",
                 "WRONG_ITEM": "vale toode", "OTHER": text or "muu"}[reason_code]
    # Which one to stop making: the cook has "ilma sibulata" and a plain one side by side.
    stop = f"TÜHISTA ({line.note}) – {reason_et}" if line.note else f"TÜHISTA – {reason_et}"
    # The void goes to the kitchen that got the item (also when it came with a merged bill).
    holders = [order_id, *s.scalars(select(Order.id).where(Order.tenant_id == tenant_id,
                                                          Order.merged_into == order_id)),
               *s.scalars(select(OrderLineMove.from_order_id).where(     # items moved here (owner 08.12)
                   OrderLineMove.tenant_id == tenant_id, OrderLineMove.to_order_id == order_id,
                   OrderLineMove.product_id == product_id, OrderLineMove.sent_quantity > 0))]
    made_at = s.scalar(select(KitchenTicketLine.kitchen_id).join(KitchenTicket, KitchenTicket.id == KitchenTicketLine.ticket_id)
                       .where(KitchenTicket.tenant_id == tenant_id, KitchenTicket.order_id.in_(holders), *_made_for(line))
                       .order_by(KitchenTicket.ticket_no.desc()).limit(1))
    s.add(KitchenTicketLine(ticket_id=ticket.id, tenant_id=tenant_id, product_id=product_id, name=product.name,
                            quantity=quantity, station=product.prep_station, note=stop[:140],
                            extras=extras.on_line(line.extras),
                            kitchen_id=made_at))
    v = OrderVoid(id=str(uuid.uuid4()), tenant_id=tenant_id, order_id=order_id, ticket_id=ticket.id,
                  product_id=product_id, quantity=quantity, reason_code=reason_code,
                  name=" ".join(filter(None, (product.name, extras.on_line(line.extras))))[:200],
                  reason_text=text, voided_by=actor, approved_by=approved_by, approval_id=approval_id,
                  created_at=now)
    s.add(v)
    if line.combo_version_id:
        _end_combo(s, order, line, quantity)
    line.quantity -= quantity
    line.sent_quantity -= quantity
    if line.quantity <= 0:
        s.delete(line)
    _order_event(s, order, "order.changed", now, version=expected_version + 1)
    _ticket_event(s, ticket, "kitchen.ticket.created", now, version=1)
    if before_commit is not None:
        before_commit(s)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        again = s.scalar(select(KitchenTicket).where(KitchenTicket.tenant_id == tenant_id,
                                                     KitchenTicket.idempotency_key == idempotency_key))
        v2 = again and s.scalar(select(OrderVoid).where(OrderVoid.ticket_id == again.id))
        if v2 is not None and v2.order_id == order_id:
            return v2, again, True
        raise Conflict("concurrent change; reload the order and retry")
    s.refresh(ticket)
    return v, ticket, False


# --------------------------------------------------------------- discounts
# Owner 07.12 ("allahindlus"): a percentage off one line of an open bill, with a reason.
# Above the POS limit a different manager approves exactly this discount (the API checks
# it); 100 % puts the item on the house. Removing a discount needs no approval.

def discount_free_pct(s: Session, tenant_id: str) -> int:
    from .models import PosSettings

    row = s.get(PosSettings, tenant_id)
    return row.discount_free_pct if row is not None and row.discount_free_pct is not None else 10


def discount_request_hash(order_id: str, product_id: int, pct: int, reason_code: str | None,
                          reason_text: str | None, line_id: int | None = None, discount_id: int | None = None) -> str:
    """What a manager approves: this line, this percentage, this reason or named discount (not the bill version)."""
    return _hash({"order_id": order_id, "product_id": product_id, "pct": pct, "reason_code": reason_code,
                  "reason_text": (reason_text or "").strip() or None,
                  **({} if line_id is None else {"line_id": line_id}),
                  **({} if discount_id is None else {"discount_id": discount_id})})


def bill_discount_hash(order_id: str, version: int, pct: int, reason_code: str | None, reason_text: str | None,
                       discount_id: int | None = None) -> str:
    """What a manager approves on a whole bill: this bill as it stands (its version), this percentage, this reason."""
    return _hash({"order_id": order_id, "version": version, "whole_bill": True, "pct": pct, "reason_code": reason_code,
                  "reason_text": (reason_text or "").strip() or None,
                  **({} if discount_id is None else {"discount_id": discount_id})})


def set_bill_discount(s: Session, tenant_id: str, order_id: str, expected_version: int, *, ask: discounts.Asked | None,
                      actor: str, approved_by: str | None, now: datetime, before_commit=None) -> Order:
    """The same discount on every line now on the bill, in place of what the line had; None takes all of them away.
    Each line gets what its product takes (``discounts``): one without discounts none, one that a named discount is
    not for keeps what it had. Each line keeps its own cents, so a refund, a split and the report work as with a
    line's own."""
    order = get_order(s, tenant_id, order_id)
    if not order.lines:
        raise InvalidOrder("order is empty")
    giver = discounts.Giver(s, tenant_id, ask, order.location_id) if ask else None
    # A combo has its price: what is taken off the bill passes its parts by.
    shares = {ln.id: giver.share(ln) for ln in order.lines if giver.holds(ln.product_id) and not ln.combo_version_id} if giver else {}
    if giver and not any(shares.values()):
        raise discounts.DiscountRefused("nothing on this bill takes this discount")
    _bump(s, tenant_id, order_id, expected_version, now)       # open bill + version check
    for line in order.lines:
        if giver is None:
            _put_discount(line)
        elif line.id in shares or order.table.kind == "express":        # the counter has one discount at a time, as its till shows
            _put_discount(line, ask, shares.get(line.id, 0), giver, actor, approved_by)
    _order_event(s, order, "order.changed", now, version=expected_version + 1)
    if before_commit is not None:
        before_commit(s)
    s.commit()
    return get_order(s, tenant_id, order_id)


def _put_discount(line: OrderLine, ask: discounts.Asked | None = None, pct: int = 0, giver: discounts.Giver | None = None,
                  actor: str | None = None, approved_by: str | None = None) -> None:
    if not pct:
        ask = actor = approved_by = None
    line.discount_pct, line.discount_reason, line.discount_text, line.discount_name = (
        (pct, ask.reason_code, ask.reason_text, ask.name) if ask else (None,) * 4)
    line.discount_by, line.discount_approved_by = actor, approved_by
    if line.extras:
        xs = extras.load(line.extras)
        line.extras = extras.dump(discounts.with_shares(giver.limits, xs, pct) if ask else [dataclasses.replace(x, pct=None) for x in xs])


def set_discount(s: Session, tenant_id: str, order_id: str, expected_version: int, *, product_id: int,
                 ask: discounts.Asked | None, actor: str, approved_by: str | None, now: datetime, before_commit=None,
                 line_id: int | None = None) -> Order:
    """One line's discount; None takes it away. More than the product takes is refused, never quietly made smaller."""
    order = get_order(s, tenant_id, order_id)
    line = _line(s, order, expected_version, product_id, line_id)
    if line is None:
        raise NotFound("this item is not on the bill")
    if ask and line.combo_version_id:
        raise discounts.DiscountRefused("a part of a combo takes no other discount")
    giver = discounts.Giver(s, tenant_id, ask, order.location_id) if ask else None
    if giver:
        giver.exactly(line)
    _bump(s, tenant_id, order_id, expected_version, now)       # open bill + version check
    _put_discount(line, ask, ask.pct if ask else 0, giver, actor, approved_by)
    _order_event(s, order, "order.changed", now, version=expected_version + 1)
    if before_commit is not None:
        before_commit(s)
    s.commit()
    return get_order(s, tenant_id, order_id)


# ------------------------------------------------------- move and merge bills
# Owner 07.12 ("tõsta lauda", "ühenda arved"): guests change tables; two tables pay together.
# No money moves. Kitchen tickets and voids are history and never rewritten: a merged bill
# keeps its own tickets, and R11 counts them under the bill that now holds the lines.

class TableOccupied(Conflict):
    code = "table_occupied"


class TableBusy(Conflict):
    """Owner 09.12: a table with an open bill is not switched off."""
    code = "table_busy"


class BadMapCell(DomainError):
    status_code = 422
    code = "bad_map_cell"


class LinesConflict(Conflict):
    code = "lines_conflict"


def move_order(s: Session, tenant_id: str, order_id: str, expected_version: int, *, table_id: int,
               now: datetime) -> Order:
    """The whole bill (also a partly paid one) goes to a FREE table of the same place. The table's own bill takes
    its guests' bills along; one guest's bill goes alone and becomes the new table's."""
    order = get_order(s, tenant_id, order_id)
    target = get_table(s, tenant_id, table_id, lock=True)
    if target.location_id != order.location_id:
        raise InvalidOrder("the table is in another place")
    if target.id == order.table_id:
        raise InvalidOrder("the bill is already at this table")
    occ = open_order_for_table(s, tenant_id, target.id)
    if occ is not None:
        # A bill opened by just tapping the table (no lines, no money) does not make it busy:
        # it is closed as merged into the bill that arrives, so the table keeps one bill.
        if occ.status != "open" or occ.lines or len(bills_at(s, tenant_id, [target.id])[target.id]) > 1:
            raise TableOccupied(f"{target.name} already has a bill: merge them instead")
        res = s.execute(update(Order).where(
            Order.id == occ.id, Order.tenant_id == tenant_id, Order.status == "open", Order.version == occ.version,
        ).values(status="merged", merged_into=order_id, version=Order.version + 1, updated_at=now)
            .execution_options(synchronize_session=False))
        if res.rowcount != 1:
            s.rollback()
            raise TableOccupied(f"{target.name} already has a bill: merge them instead")
        events.emit(s, tenant_id=tenant_id, type="order.changed", payload={
            "order_id": occ.id, "table_id": target.id, "status": "merged", "merged_into": order_id,
            "version": occ.version + 1}, aggregate_type="order", aggregate_id=occ.id,
            aggregate_version=occ.version + 1, now=now, location_id=occ.location_id)
    from_table = order.table_id
    res = s.execute(update(Order).where(
        Order.id == order_id, Order.tenant_id == tenant_id, Order.status.in_(("open", "partially_paid")),
        Order.version == expected_version,
    ).values(table_id=target.id, part_of=None, **({"visit_of": None} if order.part_of else {}), version=Order.version + 1, updated_at=now).execution_options(synchronize_session=False))
    if res.rowcount != 1:
        s.rollback()
        current = get_order(s, tenant_id, order_id)
        if current.status not in ("open", "partially_paid"):
            raise OrderNotOpen(f"order is {current.status}")
        raise OrderChanged(f"order changed on another device (version {current.version})")
    events.emit(s, tenant_id=tenant_id, type="order.changed", payload={
        "order_id": order_id, "table_id": target.id, "from_table_id": from_table, "status": order.status,
        "version": expected_version + 1}, aggregate_type="order", aggregate_id=order_id,
        aggregate_version=expected_version + 1, now=now, location_id=order.location_id)
    _tickets_moved(s, tenant_id, {t.id for _ln, t, _at in _lines_at(s, tenant_id, [order_id])}, now)
    s.expire_all()
    hand_over(s, tenant_id, order_id, now, to_id=order_id)      # its parts go to its new table, still its parts
    try:
        s.commit()
    except IntegrityError:   # another device opened a bill at that table at the same moment
        s.rollback()
        raise TableOccupied(f"{target.name} already has a bill: merge them instead")
    return get_order(s, tenant_id, order_id)


def set_guests(s: Session, tenant_id: str, order_id: str, expected_version: int, guests: int | None, now: datetime) -> Order:
    """How many sit at the table; None = not counted. It stands on the table's own bill: a guest's part has none."""
    o = get_order(s, tenant_id, order_id)
    if o.part_of is not None:
        raise InvalidOrder("guests are counted on the table's own bill")
    if o.table.kind == "express":
        raise InvalidOrder("a counter sale has no table to count guests at")
    if o.guests == guests and o.version == expected_version and o.status == "open":
        return o
    _bump(s, tenant_id, order_id, expected_version, now)
    s.execute(update(Order).where(Order.id == order_id, Order.tenant_id == tenant_id)
              .values(guests=guests).execution_options(synchronize_session=False))
    s.expire_all()
    o = get_order(s, tenant_id, order_id)
    _order_event(s, o, "order.changed", now)
    s.commit()
    return get_order(s, tenant_id, order_id)


def guests_of(s: Session, o: Order) -> int | None:
    """The guests of the table this bill is at, also asked from a guest's own bill."""
    for _ in range(20):                                  # a merged bill lives on in the one it joined
        up = o.merged_into if o.status == "merged" else o.part_of
        if up is None:
            break
        o = s.get(Order, up)
    return o.guests


def somebody_left(s: Session, o: Order) -> bool:
    """Has another bill of the same company already been paid?"""
    first = o.visit_of or o.id
    return s.scalar(select(Order.id).where(Order.tenant_id == o.tenant_id, or_(Order.id == first, Order.visit_of == first),
                                           Order.id != o.id, Order.sale_id.is_not(None)).limit(1)) is not None


def bills_of(s: Session, tenant_id: str, tickets: list[KitchenTicket]) -> list[Order]:
    """The bills the tickets came from; while the caller holds them, ``ticket_guests`` asks the database nothing."""
    return list(s.scalars(select(Order).where(Order.tenant_id == tenant_id, Order.id.in_({t.order_id for t in tickets if t.order_id}))))


def ticket_guests(s: Session, t: KitchenTicket) -> int | None:
    bill = s.get(Order, t.order_id) if t.order_id and t.kind != "counter" else None
    return guests_of(s, bill) if bill is not None else None


def release_order(s: Session, tenant_id: str, order_id: str, expected_version: int, now: datetime) -> Order:
    """F63: a bill with nothing on it (a table tapped by mistake, or everything voided) is closed
    as ``voided`` and its table is free again. Its kitchen tickets and void records stay. A bill
    with goods or with money, also money whose answer is still open, is never closed this way."""
    order = get_order(s, tenant_id, order_id)
    _bump(s, tenant_id, order_id, expected_version, now)   # an item added at the same moment wins or loses here
    if s.scalar(select(OrderLine.id).where(OrderLine.order_id == order_id, OrderLine.tenant_id == tenant_id).limit(1)):
        s.rollback()
        raise InvalidOrder("the bill has items: pay, move or merge it")
    if s.scalar(select(Payment.id).where(Payment.order_id == order_id, Payment.tenant_id == tenant_id,
                                         Payment.status != "declined").limit(1)):
        s.rollback()
        raise InvalidOrder("the bill has a payment: finish it first")
    s.execute(update(Order).where(Order.id == order_id, Order.tenant_id == tenant_id)
              .values(status="voided").execution_options(synchronize_session=False))
    events.emit(s, tenant_id=tenant_id, type="order.changed", payload={
        "order_id": order_id, "table_id": order.table_id, "status": "voided", "version": expected_version + 1},
        aggregate_type="order", aggregate_id=order_id, aggregate_version=expected_version + 1, now=now,
        location_id=order.location_id)
    hand_over(s, tenant_id, order_id, now)
    s.commit()
    return get_order(s, tenant_id, order_id)


def _given(ln: OrderLine) -> tuple:
    return ln.discount_pct, ln.discount_reason, ln.discount_name, [(x.product_id, x.pct) for x in extras.load(ln.extras)]


def _partner(ln: OrderLine, there: list[OrderLine]) -> OrderLine | None:
    """The line of the other bill that ``ln`` joins (a merge or a split); None = it stays a line of its own.

    Note and course tell the lines of a product apart, as in ``set_lines``: "one without onion" goes
    beside the plain one, and so does a product at another price: each line keeps the price it has (F62).
    Refused: two lines that only their discount tells apart (``set_lines`` could not write them back), and
    a typed amount on both bills (the till adds the next amount to the line it finds)."""
    same = [x for x in there if x.product_id == ln.product_id]
    if ln.combo_no is not None:                       # its lines stay beside each other, never inside others
        joins = []
    else:
        joins = [x for x in same if x.combo_no is None]
    if same and ln.unit_price_cents is not None:
        raise LinesConflict("both bills have the same item with a typed amount: pay the bills separately")
    def cost(x: OrderLine) -> tuple:
        return x.held_price_cents, [(e.product_id, e.held_price_cents) for e in extras.load(x.extras)]
    other = next((x for x in joins if (x.note, x.course, cost(x)) == (ln.note, ln.course, cost(ln))), None)
    if other is not None and _given(other) != _given(ln):
        raise LinesConflict("the same item has a different discount on the two bills: align them first")
    return other


def _new_numbers(coming: list[OrderLine], there: list[OrderLine]) -> dict[int, int]:
    """The combos that come to a bill get numbers that no combo there has."""
    last = max((ln.combo_no or 0 for ln in there), default=0)
    return {no: last + i for i, no in enumerate(sorted({ln.combo_no for ln in coming} - {None}), start=1)}


def _asked(ln: OrderLine, numbers: dict[int, int], quantity: int | None = None) -> services.LineRequest:
    """The line as it is priced on the bill it comes to: two bills may each have a combo of the same number."""
    ask = services.line_request(ln)
    return dataclasses.replace(ask, quantity=ln.quantity if quantity is None else quantity,
                               combo=ask.combo and dataclasses.replace(ask.combo, no=numbers[ask.combo.no]))


def _lock_order(*bills: tuple[Order, int]) -> list[tuple[str, int]]:
    """(id, version) of two bills in the one order everybody locks them: a table's own bill before a guest's (a
    closing bill locks its parts after itself), then by id, so two opposite merges cannot deadlock."""
    return [(o.id, ver) for o, ver in sorted(bills, key=lambda x: (x[0].part_of is not None, x[0].id))]


def merge_orders(s: Session, tenant_id: str, source_id: str, source_version: int, *, target_id: str,
                 target_version: int, now: datetime) -> Order:
    """All lines of the open ``source`` bill join the open ``target`` bill (same place).

    The same product with the same note and course becomes one line (quantities and sent
    quantities add up); with another note or course it stays a line of its own. When only the
    discount differs or a typed amount is on both, nothing is merged
    (409 lines_conflict). Bills with payments are not merged: their money belongs to one bill."""
    if source_id == target_id:
        raise InvalidOrder("a bill cannot be merged into itself")
    src, dst = get_order(s, tenant_id, source_id), get_order(s, tenant_id, target_id)
    if src.location_id != dst.location_id:
        raise InvalidOrder("the bills are in different places")
    for o in (src, dst):
        if o.status == "partially_paid":
            raise OrderNotOpen(f"{o.table.name}: a partly paid bill is not merged")
    partner = {ln.id: _partner(ln, dst.lines) for ln in src.lines}
    # Money invariant (AION #126): the merged bill owes exactly what the two bills owed.
    # A discount is rounded per line, so 2 × (1,99 at 50 %) = 1,98 apart but 1,99 as one
    # line: such a merge would change the customer's debt and is refused, not re-priced.
    def owed(reqs):
        return sum(x.gross_cents for x in services._price_lines(s, tenant_id, reqs, now.date(), None,
                                                                 location_id=dst.location_id, at=now))
    numbers = _new_numbers(src.lines, dst.lines)
    joined = {ln.id: services.line_request(ln) for ln in dst.lines}
    for ln in src.lines:
        other = partner[ln.id]
        if other is None:
            joined[ln.id] = _asked(ln, numbers)
        else:
            joined[other.id] = dataclasses.replace(joined[other.id], quantity=joined[other.id].quantity + ln.quantity)
    before = owed([services.line_request(ln) for ln in src.lines]) + owed([services.line_request(ln) for ln in dst.lines])
    if owed(list(joined.values())) != before:
        raise LinesConflict("merging would change the amount owed (discount rounding): pay the bills separately")
    fired = max(src.fired_course, dst.fired_course)   # a course already called stays called
    # Two tables that sit together are as many as both were; when one was never counted, nobody knows how many.
    if src.part_of == dst.id or dst.part_of == src.id:
        guests = dst.guests or src.guests
    else:
        guests = src.guests + dst.guests if src.guests and dst.guests and dst.part_of is None else None
    for oid, ver in _lock_order((src, source_version), (dst, target_version)):
        _bump(s, tenant_id, oid, ver, now)
    moved = 0
    for ln in list(src.lines):
        other = partner[ln.id]
        moved += ln.quantity
        if other is None:
            ln.order_id = target_id
            ln.combo_no = numbers.get(ln.combo_no)
        else:
            other.quantity += ln.quantity
            other.sent_quantity += ln.sent_quantity
            s.delete(ln)
    _tickets_moved(s, tenant_id, _move_units(s, tenant_id, source_id, target_id, now), now)
    s.execute(update(Order).where(Order.id == source_id, Order.tenant_id == tenant_id)
              .values(status="merged", merged_into=target_id).execution_options(synchronize_session=False))
    s.execute(update(Order).where(Order.id == target_id, Order.tenant_id == tenant_id)
              .values(fired_course=fired, guests=guests).execution_options(synchronize_session=False))
    s.flush()
    s.expire_all()
    hand_over(s, tenant_id, source_id, now, to_id=target_id)
    for o, ver in ((src, source_version + 1), (dst, target_version + 1)):
        events.emit(s, tenant_id=tenant_id, type="order.changed", payload={
            "order_id": o.id, "table_id": o.table_id, "status": "merged" if o is src else "open",
            "version": ver, **({"merged_into": target_id} if o is src else {"merged_from": source_id})},
            aggregate_type="order", aggregate_id=o.id, aggregate_version=ver, now=now, location_id=o.location_id)
    s.commit()
    return get_order(s, tenant_id, target_id)


def split_order(s: Session, tenant_id: str, order_id: str, expected_version: int, *, table_id: int | None,
                lines: list[tuple], actor: str, now: datetime, dry: bool = False) -> tuple[Order, str] | dict:
    """Owner 08.12 ("jaga arve toodete järgi"): some items of an open bill go to another table, or (``table_id``
    None, owner 29.12) onto a bill of their own at the SAME table: a guest pays for what they had.
    Returns (this bill, the id of the bill that got the items); ``dry`` only says what each would owe.

    A free table gets a new bill with them; a table with an open bill gets them added (the
    same rules as merging). Units the kitchen already has move first, so the moved items
    stay "in the kitchen": the kitchen screen names their new table (F66) and an
    ``order_line_moves`` row says where the units went. No money moves: a partly paid
    bill is not split, and the two bills together owe exactly what they owed before.
    Moving every item is "Tõsta" (the whole bill) instead.
    ``lines``: ``[(product_id, quantity[, line_id])]``."""
    if any(item[1] < 1 for item in lines):
        raise InvalidOrder("move at least one of an item")
    if not lines:
        raise InvalidOrder("choose the items to move")
    src = get_order(s, tenant_id, order_id)
    if src.status != "open":
        raise OrderNotOpen("a partly paid or closed bill is not split: move the whole bill instead")
    if table_id is None and src.table.kind != "table":
        raise InvalidOrder("a counter sale has no table: ring it up in parts")
    target = src.table if table_id is None else get_table(s, tenant_id, table_id, lock=True)
    if target.location_id != src.location_id:
        raise InvalidOrder("the table is in another place")
    if table_id is not None and target.id == src.table_id:
        raise InvalidOrder("the items are already at this table")
    have = {ln.id: ln for ln in src.lines}
    want: dict[int, int] = {}                    # line id -> units that go
    for pid, q, *line_id in lines:
        ln = _line(s, src, expected_version, pid, line_id[0] if line_id else None)
        if ln is None:
            raise InvalidOrder("the item is not on this bill")
        want[ln.id] = want.get(ln.id, 0) + q
        if want[ln.id] > ln.quantity:
            raise InvalidOrder(f"at most {ln.quantity} of this item is on the bill")
    if all(want.get(ln.id, 0) == ln.quantity for ln in src.lines):
        raise InvalidOrder("all items chosen: move the whole bill instead" if table_id is not None
                           else "all items chosen: pay the whole bill instead")
    for no in {ln.combo_no for ln in src.lines if ln.combo_version_id}:
        if len({want.get(ln.id, 0) for ln in src.lines if ln.combo_no == no}) != 1:
            raise InvalidOrder("the lines of a combo go together: move the whole combo or end it first")
    dst = open_order_for_table(s, tenant_id, target.id) if table_id is not None else None
    if dst is not None and dst.status != "open":
        raise OrderNotOpen(f"{target.name}: a partly paid bill takes no items")
    there = list(dst.lines) if dst is not None else []
    partner = {lid: _partner(have[lid], there) for lid in want}

    # Money invariant (AION #126): a discount is rounded per line, so splitting a discounted
    # line could change what the table owes in total. Such a split is refused, not re-priced.
    def owed(reqs):
        reqs = [r for r in reqs if r.quantity > 0]
        return sum(x.gross_cents for x in services._price_lines(
            s, tenant_id, reqs, now.date(), None, location_id=src.location_id, at=now)) if reqs else 0
    src_before = [services.line_request(ln) for ln in src.lines]
    dst_before = [services.line_request(ln) for ln in there]
    src_after = [dataclasses.replace(services.line_request(ln), quantity=ln.quantity - want.get(ln.id, 0)) for ln in src.lines]
    came: dict[int, int] = {}
    for lid, q in want.items():
        if partner[lid] is not None:
            came[partner[lid].id] = came.get(partner[lid].id, 0) + q
    dst_after = [dataclasses.replace(services.line_request(ln), quantity=ln.quantity + came.get(ln.id, 0)) for ln in there]
    numbers = _new_numbers([have[lid] for lid in want], there)
    dst_after += [_asked(have[lid], numbers, q)
                  for lid, q in want.items() if partner[lid] is None]
    stays, goes = owed(src_after), owed(dst_after)
    if stays + goes != owed(src_before) + owed(dst_before):
        raise LinesConflict("splitting would change the amount owed (discount rounding): move the whole line or pay together")
    if dry:
        if src.version != expected_version:
            raise OrderChanged(f"order changed on another device (version {src.version})")
        return {"part_cents": goes, "left_cents": stays}

    if dst is not None:
        dst_version = dst.version
        for oid, ver in _lock_order((src, expected_version), (dst, dst_version)):
            _bump(s, tenant_id, oid, ver, now)
    else:
        _bump(s, tenant_id, order_id, expected_version, now)
        dst = Order(id=str(uuid.uuid4()), tenant_id=tenant_id, location_id=target.location_id, table_id=target.id,
                    status="open", version=1, opened_by=actor, created_at=now, updated_at=now, fired_course=src.fired_course,
                    part_of=(src.part_of or src.id) if table_id is None else None,
                    visit_of=(src.visit_of or src.id) if table_id is None else None)
        s.add(dst)
        s.flush()
        dst_version = 0
        _order_event(s, dst, "order.opened", now, version=1)
    touched: set[str] = set()
    for lid, q in sorted(want.items()):
        ln = have[lid]
        moved_sent = min(q, ln.sent_quantity)
        touched |= _move_units(s, tenant_id, order_id, dst.id, now, ln, moved_sent)
        ln.quantity -= q
        ln.sent_quantity -= moved_sent
        other = partner[lid]
        if other is not None:
            other.quantity += q
            other.sent_quantity += moved_sent
        else:
            s.add(_copy(ln, dst.id, q, moved_sent, combo_no=numbers.get(ln.combo_no)))
        if ln.quantity <= 0:
            s.delete(ln)
        s.add(OrderLineMove(tenant_id=tenant_id, from_order_id=order_id, to_order_id=dst.id, product_id=ln.product_id,
                            quantity=q, sent_quantity=moved_sent, moved_by=actor, created_at=now))
    _tickets_moved(s, tenant_id, touched, now)
    new_id = dst.id
    for o, ver, extra in ((src, expected_version + 1, {"split_to": dst.id}),
                          (dst, dst_version + 1, {"split_from": order_id})):
        events.emit(s, tenant_id=tenant_id, type="order.changed", payload={
            "order_id": o.id, "table_id": o.table_id, "status": "open", "version": ver, **extra},
            aggregate_type="order", aggregate_id=o.id, aggregate_version=ver, now=now, location_id=o.location_id)
    try:
        s.commit()
    except IntegrityError:   # another device opened a bill at that table at the same moment
        s.rollback()
        raise TableOccupied(f"{target.name} got a bill meanwhile: choose it again to add the items there")
    return get_order(s, tenant_id, order_id), new_id
