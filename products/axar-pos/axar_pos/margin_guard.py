"""The margin guard (owner 27.12): how much of an offer's price its ingredients cost, and which offers cost too much.

One rule: cost of the ingredients > limit x price without VAT. Integers only; nothing is guessed: with a purchase
price missing there is no answer, only the name of the goods.

- **The cost** is that of the recipe page (``inventory.preview_recipe``): the average of the warehouse sales take from.
- **The next cost**: the same with what the goods cost on the last purchase. The average follows a dearer delivery only
  as the old goods are used up; the person should know on the day of the delivery. The dearer of the two is judged.
- **A place** has its own goods and maybe its own price list, so a row is an offer x a price list, with the dearest of
  the places that sell at that price.
- **The limit**: of the offer, else of the nearest group going up, else of everything. No limit = no judgement.

Reads only, except ``set_limit``. Prices are changed where they always are (``catalog.propose_price``, four eyes).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.orm import Session

from . import catalog, inventory
from .catalog import InvalidCatalog, NotFound
from .inventory import muldiv
from .models import (QTY_SCALE, CostLimit, Item, Location, PriceList, PriceVersion, Product, ProductGroup, StockBalance,
                     SupplierDocument, SupplierDocumentLine, Warehouse)
from .money import vat_from_gross
from .services import stock_source, tax_rate_for

STEP = 10                   # a new price is offered in steps of 10 cents
MAX_BP = 100_000            # "leave it as it is" of an offer that costs more than its price
WHY = 3                     # so many goods that got dearer are named


# ------------------------------------------------------------------ limits


def _key(group_id: int | None, product_id: int | None) -> str:
    return f"group:{group_id}" if group_id is not None else f"product:{product_id}" if product_id is not None else "all"


def limits(s: Session, tenant_id: str) -> dict[str, int]:
    return {k: bp for k, bp in s.execute(select(CostLimit.scope, CostLimit.limit_bp).where(
        CostLimit.tenant_id == tenant_id, CostLimit.limit_bp.is_not(None)))}


def set_limit(s: Session, tenant_id: str, *, group_id: int | None, product_id: int | None, limit_bp: int | None,
              actor: str, now: datetime) -> dict:
    """``None`` takes the limit back. One row per thing; the last one to say it is right. Returns the change for the log."""
    if group_id is not None and product_id is not None:
        raise InvalidCatalog("a limit is for a group or for a product, not for both")
    if limit_bp is not None and not 0 < limit_bp <= MAX_BP:
        raise InvalidCatalog("the limit must be above 0 % and at most 1000 %")
    for model, ident, what in ((ProductGroup, group_id, "group"), (Product, product_id, "product")):
        if ident is not None and s.scalar(select(model.id).where(model.tenant_id == tenant_id, model.id == ident)) is None:
            raise NotFound(f"{what} not found")
    scope = _key(group_id, product_id)
    ins = (postgresql.insert if s.get_bind().dialect.name == "postgresql" else sqlite.insert)(CostLimit)
    s.execute(ins.values(tenant_id=tenant_id, scope=scope, limit_bp=None, updated_by=actor, updated_at=now)
              .on_conflict_do_nothing())
    row = s.scalar(select(CostLimit).where(CostLimit.tenant_id == tenant_id, CostLimit.scope == scope)
                   .with_for_update().execution_options(populate_existing=True))
    change = {"for": scope, "before": row.limit_bp, "after": limit_bp}
    row.limit_bp, row.updated_by, row.updated_at = limit_bp, actor, now
    s.flush()
    return change


def _limit_of(p: Product, said: dict[str, int], groups: dict[int, ProductGroup]) -> dict | None:
    if (bp := said.get(_key(None, p.id))) is not None:
        return {"bp": bp, "from": "product", "name": None}
    seen: set[int] = set()
    g = groups.get(p.group_id)
    while g is not None and g.id not in seen:
        seen.add(g.id)
        if (bp := said.get(_key(g.id, None))) is not None:
            return {"bp": bp, "from": "group", "name": g.name}
        g = groups.get(g.parent_id)
    return {"bp": said["all"], "from": "all", "name": None} if "all" in said else None


# -------------------------------------------------------------------- cost


class _Goods:
    """What goods cost in one place now and on the last purchase. Asked once for the whole page."""

    def __init__(self, s: Session, tenant_id: str, day: date, places: set[int] | None):
        self.items = {i: (name, uom) for i, name, uom in s.execute(
            select(Item.id, Item.name, Item.uom).where(Item.tenant_id == tenant_id))}
        rows = s.execute(select(Warehouse.id, Warehouse.location_id, Warehouse.is_default).where(Warehouse.tenant_id == tenant_id)).all()
        self.place_of = {w: loc for w, loc, _ in rows if places is None or loc in places}
        self.sells = {w for w, _, default in rows if default}
        self.stock: dict[int, list[tuple[int, int]]] = {}
        for item, wh, unit in s.execute(select(StockBalance.item_id, StockBalance.warehouse_id, StockBalance.last_unit_cost_micro).where(
                StockBalance.tenant_id == tenant_id, StockBalance.last_unit_cost_micro > 0,
                StockBalance.warehouse_id.in_(self.place_of))):
            self.stock.setdefault(item, []).append((wh, unit))
        self.recipes = {}
        self.later = set()                                  # offers whose own first recipe is still to come
        for r in inventory._recipes_ahead(s, tenant_id, day):
            owner = ("p", r.product_id) if r.product_id is not None else ("i", r.output_item_id)
            if r.valid_from <= day:
                self.recipes[owner] = r
            else:
                self.later.add(owner)
        self.bought = _purchases(s, tenant_id, None if places is None else set(self.place_of))
        self._next: dict[tuple[int, int], int | None] = {}

    def now(self, item: int, place: int) -> int:
        """The warehouse this place sells from; else, as on the recipe page (F71), the dearest a sale takes from
        anywhere, and last a back store. 0 = no price yet."""
        def rank(x):
            return (x[0] in self.sells and self.place_of[x[0]] == place, x[0] in self.sells, x[1])
        return max(self.stock.get(item, ()), key=rank, default=(0, 0))[1]

    def keeps(self, lines: list[tuple[int, int]], place: int) -> bool:
        return any(self.place_of[wh] == place for item, _ in lines for wh, _ in self.stock.get(item, ()))

    def last(self, item: int, place: int) -> list[dict]:
        """The last purchase and the one before it: of this place, or of any when it buys nothing itself."""
        rows = self.bought.get(item, [])
        rows = [x for x in rows if self.place_of.get(x["warehouse_id"]) == place] or rows
        return rows[:1] + [x for x in rows if rows and x["doc"] != rows[0]["doc"]][:1]

    def next(self, item: int, place: int) -> int:
        """The unit cost once what is in stock now is used up. What the kitchen makes follows its ingredients."""
        key = (item, place)
        if key not in self._next:
            self._next[key] = None                          # a recipe that needs itself falls back to the stock
            r = self.recipes.get(("i", item))
            if r is not None:
                units = [(self.next(ln.item_id, place), ln.qty_micro) for ln in r.lines]
                value = muldiv(sum(u * q for u, q in units), 1, r.yield_micro) if units and all(u for u, _ in units) else 0
            else:
                last = self.last(item, place)
                value = last[0]["unit"] if last else 0
            self._next[key] = value
        return self._next[key] or self.now(item, place)

    def leaves(self, lines: list[tuple[int, int]], above=()) -> dict[int, int]:
        """The goods that are bought, with their quantity: what the kitchen makes is opened up."""
        out: dict[int, int] = {}
        for item, qty in lines:
            r = self.recipes.get(("i", item))
            inner = {item: qty} if r is None or item in above else {
                k: muldiv(q, qty, r.yield_micro) for k, q in self.leaves([(ln.item_id, ln.qty_micro) for ln in r.lines], (*above, item)).items()}
            for k, q in inner.items():
                out[k] = out.get(k, 0) + q
        return out

    def dearer(self, lines: list[tuple[int, int]], place: int) -> list[dict]:
        """Which goods cost more on the last purchase than on the one before: what weighs most comes first."""
        out = []
        for item, qty in self.leaves(lines).items():
            got = self.last(item, place)
            if len(got) == 2 and got[0]["unit"] > got[1]["unit"]:
                name, uom = self.items[item]
                out.append((-(got[0]["unit"] - got[1]["unit"]) * qty, name, {
                    "item_id": item, "name": name, "uom": uom, "before_micro": got[1]["unit"], "now_micro": got[0]["unit"],
                    "doc_no": got[0]["doc_no"], "doc_date": got[0]["doc_date"].isoformat()}))
        return [x for _, _, x in sorted(out, key=lambda x: x[:2])[:WHY]]


def _purchases(s: Session, tenant_id: str, warehouse_ids: set[int] | None) -> dict[int, list[dict]]:
    """Per goods the purchases, the newest first, as ``inventory.last_prices_of`` reads them."""
    check, qty, net = inventory._as_received(tenant_id)
    D, L = SupplierDocument, SupplierDocumentLine
    out: dict[int, list[dict]] = {}
    for r in s.execute(
            select(L.item_id, D.id, D.warehouse_id, D.doc_no, D.doc_date, net.label("net"), qty.label("qty"))
            .join(L, L.document_id == D.id).outerjoin(*check)
            .where(D.tenant_id == tenant_id, L.tenant_id == tenant_id, D.status == "posted", net > 0, qty > 0,
                   *inventory._bought_for(tenant_id, warehouse_ids))
            .order_by(D.doc_date.desc(), D.posted_at.desc(), D.id.desc(), L.line_no.desc())):
        out.setdefault(r.item_id, []).append({"doc": r.id, "warehouse_id": r.warehouse_id, "doc_no": r.doc_no, "doc_date": r.doc_date,
                                              "unit": inventory._unit_cost_micro(r.net, r.qty)})
    return out


def _sum(lines: list[tuple[int, int]], units: list[int], made: int) -> int:
    """As on the recipe page: every line to the cent, then one portion of the batch."""
    return muldiv(sum(muldiv(u, q, QTY_SCALE * QTY_SCALE) for u, (_, q) in zip(units, lines)), QTY_SCALE, made)


# -------------------------------------------------------------------- page


def _net(gross: int, rate: int) -> int:
    return gross - vat_from_gross(gross, rate)


def _too_dear(cost: int, gross: int, rate: int, bp: int) -> bool:
    return cost * 10_000 > bp * _net(gross, rate)


def needed_price(cost: int, rate: int, bp: int) -> int:
    """The lowest price with VAT, in steps of 10 cents, at which the ingredients stay within the limit."""
    net = -(-cost * 10_000 // bp)
    gross = -(-net * (10_000 + rate) // (10_000 * STEP)) * STEP
    while gross > STEP and not _too_dear(cost, gross - STEP, rate, bp):
        gross -= STEP
    while _too_dear(cost, gross, rate, bp):
        gross += STEP
    return gross


def page(s: Session, tenant_id: str, *, now: datetime, day: date, places: set[int] | None, only: int | None = None) -> dict:
    """``only``: just this product and its variants, for the product card."""
    said = limits(s, tenant_id)
    groups = catalog.groups_by_id(s, tenant_id)
    lists = {x.id: x.name for x in s.scalars(select(PriceList).where(PriceList.tenant_id == tenant_id))}
    outlets = [x for x in s.scalars(select(Location).where(Location.tenant_id == tenant_id).order_by(Location.name, Location.id))
               if places is None or x.id in places]
    prices = {i: catalog.current_prices(s, tenant_id, now, i) for i in {None, *(x.price_list_id for x in outlets)}}
    products = [p for p in s.scalars(select(Product).where(Product.tenant_id == tenant_id, Product.active.is_(True), Product.kind == "standard",
                                                              *([] if only is None else [(Product.id == only) | (Product.variant_of_id == only)]))
                                     .order_by(Product.name, Product.id)) if not p.hidden_at_till]
    goods = _Goods(s, tenant_id, day, places)
    ahead = _prices_ahead(s, tenant_id, now)
    rates: dict[str, int] = {}

    def price_at(p: Product, x: Location) -> tuple[int | None, int | None]:
        """(price list the price stands in or None = base, price or None = not sold here)"""
        if x.price_list_id is not None and p.id in prices[x.price_list_id]:
            return x.price_list_id, prices[x.price_list_id][p.id]
        return None, prices[None].get(p.id)

    chooser = {(p.variant_of_id, x.id) for p in products if p.variant_of_id is not None for x in outlets if price_at(p, x)[1] is not None}
    rows, no_recipe = [], []
    for p in products:
        sold: dict[int | None, list[Location]] = {}
        for x in outlets:
            where, cents = price_at(p, x)
            if cents is not None and (p.id, x.id) not in chooser:
                sold.setdefault(where, []).append(x)
        if not sold:
            continue
        lines, made = _takes(s, tenant_id, p, goods, day)
        if not lines:
            no_recipe.append(p.name)
            continue
        if p.tax_category not in rates:
            rates[p.tax_category] = tax_rate_for(s, p.tax_category, day)
        rate, limit = rates[p.tax_category], _limit_of(p, said, groups)
        for where, at in sorted(sold.items(), key=lambda kv: (kv[0] is not None, lists.get(kv[0]) or "")):
            rows.append(_row(p, where, at, lines, made, prices[where][p.id], rate, limit, goods, lists, ahead, len(outlets)))
    shown_in = {p.id: _path(groups[p.group_id], groups) if p.group_id in groups else catalog.shown_group({}, p) for p in products}
    for r in rows:
        r["group"] = shown_in[r["product_id"]]
    rows.sort(key=lambda r: (not r["over"], r["cost_bp"] is None, -(max(r["cost_bp"] or 0, r["next_bp"] or 0)), r["name"].lower(), r["price_list"] or ""))
    return {"limit_bp": said.get("all"),
            "groups": [{"id": g.id, "name": _path(g, groups), "limit_bp": said.get(_key(g.id, None))}
                       for g in sorted(groups.values(), key=lambda g: _path(g, groups).lower()) if g.active],
            "rows": rows, "no_recipe": no_recipe, "can_change": places is None}


def over(s: Session, tenant_id: str, *, now: datetime, day: date) -> list[str]:
    """For the first page: the offers over their limit that nobody has given a price that is enough."""
    if not limits(s, tenant_id):
        return []
    done = lambda r: any(x and x["enough"] for x in (r["pending"], r["coming"]))  # noqa: E731
    return list(dict.fromkeys(r["name"] for r in page(s, tenant_id, now=now, day=day, places=None)["rows"] if r["over"] and not done(r)))


def _path(g: ProductGroup, groups: dict[int, ProductGroup]) -> str:
    names, seen = [], set()
    while g is not None and g.id not in seen:
        seen.add(g.id)
        names.append(g.name)
        g = groups.get(g.parent_id)
    return " › ".join(reversed(names))


def _prices_ahead(s: Session, tenant_id: str, now: datetime) -> dict[tuple, dict]:
    """(product, list) -> the proposal that waits ("draft", the last one) and the next price already approved."""
    out: dict[tuple, dict] = {}
    for v in s.scalars(select(PriceVersion).where(PriceVersion.tenant_id == tenant_id, PriceVersion.price_cents.is_not(None),
                                                  (PriceVersion.status == "draft") | ((PriceVersion.status == "approved") & (PriceVersion.valid_from > now)))
                       .order_by(PriceVersion.valid_from.desc(), PriceVersion.created_at, PriceVersion.id)):
        mine = out.setdefault((v.product_id, v.price_list_id), {})
        if v.status == "approved":
            mine["coming"] = v
        elif "pending" not in mine or mine["pending"].created_at <= v.created_at:
            mine["pending"] = v
    return out


def _takes(s: Session, tenant_id: str, p: Product, goods: _Goods, day: date) -> tuple[list[tuple[int, int]], int]:
    """What one sale takes from stock today, as ``inventory.source_on``: ([(goods, quantity)], batch size)."""
    p = stock_source(s, tenant_id, p)
    item, r = p.stock_item_id if p.stock_mode == "item" else None, goods.recipes.get(("p", p.id)) if p.stock_mode == "recipe" else None
    if p.stock_mode == "recipe" and r is None and p.variant_of_id is not None and ("p", p.id) in goods.later:
        item, r = inventory.source_on(s, tenant_id, p, day)              # until its own first recipe a variant follows its base
    if item is not None:
        return [(item, QTY_SCALE)], QTY_SCALE
    return ([(ln.item_id, ln.qty_micro) for ln in r.lines], r.yield_micro) if r is not None else ([], QTY_SCALE)


def _row(p: Product, where: int | None, at: list[Location], lines, made: int, price: int, rate: int, limit: dict | None,
         goods: _Goods, lists: dict[int, str], ahead: dict, places: int) -> dict:
    def cost(x: Location) -> tuple[int | None, int | None, Location]:
        units = [goods.now(i, x.id) for i, _ in lines]
        if not all(units):
            return None, None, x
        return _sum(lines, units, made), _sum(lines, [goods.next(i, x.id) for i, _ in lines], made), x

    # A place that keeps none of these goods (not opened yet, sells nothing) says nothing about what they cost.
    known = [cost(x) for x in [x for x in at if goods.keeps(lines, x.id)] or at]
    dearest = max((c for c in known if c[0] is not None), key=lambda c: max(c[0], c[1]), default=(None, None, at[0]))
    blind = next((c[2] for c in known if c[0] is None), None)
    now_, next_, x = dearest if blind is None else (None, None, blind)   # one place without a price: no answer for this price
    next_ = next_ if now_ is not None and next_ > now_ else None
    judged = next_ if next_ is not None else now_
    net = _net(price, rate)
    share = lambda c: muldiv(c, 10_000, net) if c is not None and net > 0 else None  # noqa: E731
    too_dear = bool(limit and judged is not None and net > 0 and _too_dear(judged, price, rate, limit["bp"]))
    found = ahead.get((p.id, where), {})

    def later(v: PriceVersion | None) -> dict | None:
        return v and {"price_cents": v.price_cents, "valid_from": v.valid_from.isoformat(),
                      "enough": bool(limit and judged is not None and not _too_dear(judged, v.price_cents, rate, limit["bp"]))}

    return {"product_id": p.id, "name": p.name, "price_list_id": where, "price_list": lists.get(where),
            "place": x.name if places > 1 else None, "price_cents": price, "price_net_cents": net,
            "cost_cents": now_, "cost_bp": share(now_), "next_cost_cents": next_, "next_bp": share(next_),
            "no_price": sorted({goods.items[i][0] for i, _ in lines if not goods.now(i, x.id)}),
            "why": goods.dearer(lines, x.id) if now_ is not None else [],
            "limit": limit, "over": too_dear, "needed_cents": needed_price(judged, rate, limit["bp"]) if too_dear else None,
            "pending": later(found.get("pending")), "coming": later(found.get("coming"))}
