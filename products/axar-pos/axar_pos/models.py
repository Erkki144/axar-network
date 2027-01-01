"""Persistence model.

Every business table carries ``tenant_id``. Sale, SaleLine and OutboxEvent are
append-only: an ORM guard refuses UPDATE/DELETE on them (ARCHITECTURE.md #4 —
corrections must be new auditable records, never edits).
"""

from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    event,
    false,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship


class UTCDateTime(TypeDecorator):
    """Timezone-aware UTC timestamps on every backend.

    SQLite drops tzinfo on round-trip; a naive value read back would then be
    interpreted in the *host's* local zone by ``astimezone()``. We store naive
    UTC and always return aware UTC. Naive input is rejected.
    """

    impl = DateTime
    cache_ok = True

    def load_dialect_impl(self, dialect):
        # PostgreSQL: real ``timestamptz``. SQLite: naive UTC text.
        return dialect.type_descriptor(DateTime(timezone=dialect.name == "postgresql"))

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime not allowed; pass an aware UTC datetime")
        value = value.astimezone(timezone.utc)
        return value if dialect.name == "postgresql" else value.replace(tzinfo=None)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: UTCDateTime}


class Tenant(Base):
    __tablename__ = "tenants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))


class TenantCounter(Base):
    """Per-tenant document numbers (receipts, refunds, kitchen tickets).

    Taken with one ``INSERT … ON CONFLICT DO UPDATE … RETURNING`` statement:
    on PostgreSQL the row lock is held until commit, so numbers are unique and
    gap-free (a failed transaction rolls its number back) without ``max()+1``.
    """

    __tablename__ = "tenant_counters"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    name: Mapped[str] = mapped_column(String(32), primary_key=True)
    value: Mapped[int] = mapped_column(Integer)


class Building(Base):
    """Several places of a company under one roof (#32), see ``buildings.py``."""

    __tablename__ = "buildings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    name_key: Mapped[str] = mapped_column(String(240))  # the name without letter case: one building, one name

    __table_args__ = (UniqueConstraint("tenant_id", "name_key", name="uq_building_name"),)


class Location(Base):
    __tablename__ = "locations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    # P1-1a: the outlet's price list. NULL = base prices only (catalog.price_for).
    price_list_id: Mapped[int | None] = mapped_column(ForeignKey("price_lists.id"), nullable=True)
    # Owner 08.12: kitchen screen timer – yellow / red after this many minutes (office sets).
    kds_warn_min: Mapped[int] = mapped_column(Integer, default=8, server_default="8")
    kds_late_min: Mapped[int] = mapped_column(Integer, default=15, server_default="15")
    building_id: Mapped[int | None] = mapped_column(ForeignKey("buildings.id"), nullable=True)

    __table_args__ = (UniqueConstraint("tenant_id", "code"),
                      Index("uq_location_tenant_id", "tenant_id", "id", unique=True))


class Register(Base):
    """A physical till. Each register has its own cash drawer sessions."""

    __tablename__ = "registers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))
    active: Mapped[bool] = mapped_column(default=True)
    # Per-register receipt series (ADR-0012 §3), set by a manager in settings.
    # NULL prefix = labels off (receipts show the tenant number as before);
    # the per-register number is always assigned (offline tills need it).
    receipt_prefix: Mapped[str | None] = mapped_column(String(8), nullable=True)
    receipt_floor: Mapped[int] = mapped_column(Integer, default=1, server_default="1")  # next number >= floor

    location: Mapped[Location] = relationship(lazy="joined")

    __table_args__ = (UniqueConstraint("tenant_id", "code"),)


class TaxRate(Base):
    """Versioned VAT rates (jurisdiction-wide, not tenant data)."""

    __tablename__ = "tax_rates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    category: Mapped[str] = mapped_column(String(32))
    rate_bp: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[date] = mapped_column(Date)
    valid_to: Mapped[date | None] = mapped_column(Date, nullable=True)  # inclusive

    __table_args__ = (UniqueConstraint("category", "valid_from"),)


class Product(Base):
    __tablename__ = "products"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    sku: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    price_cents: Mapped[int] = mapped_column(BigInteger)  # VAT-inclusive
    tax_category: Mapped[str] = mapped_column(String(32), default="standard")
    # Menu grouping for the cashier UI only; no financial meaning.
    category: Mapped[str] = mapped_column(String(64), default="Muud")
    active: Mapped[bool] = mapped_column(default=True)
    # What a sale of this menu offer consumes from stock (#14):
    # none | recipe (ingredients, made to order) | item (finished/resale stock).
    stock_mode: Mapped[str] = mapped_column(String(8), default="none", server_default="none")
    stock_item_id: Mapped[int | None] = mapped_column(ForeignKey("items.id"), nullable=True)
    # When it last went from "none" to consuming stock (R9: earlier sales rightly moved nothing).
    # NULL = not known (set before 15.12 or never).
    stock_since: Mapped[datetime | None] = mapped_column(nullable=True)
    # P1-1a product card (docs/discovery/catalog.md §2). ``price_cents`` above is
    # the LEGACY price: used only while a product has no approved base version.
    group_id: Mapped[int | None] = mapped_column(ForeignKey("product_groups.id"), nullable=True)
    short_name: Mapped[str | None] = mapped_column(String(40), nullable=True)
    kind: Mapped[str] = mapped_column(String(16), default="standard", server_default="standard")
    hidden_at_till: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    description: Mapped[str | None] = mapped_column(String(500), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    # Where it is made (owner 07.12, "kööki infot ei saa saata"): kitchen | bar, or NULL = handed over
    # at the counter (bottled water, a book) and never put on a kitchen ticket. Like a prep-station
    # route in a real restaurant POS.
    prep_station: Mapped[str | None] = mapped_column(String(16), nullable=True, default="kitchen",
                                                     server_default="kitchen")

    # Owner 08.12: a forced choice ("kaerapiim", "medium") is a variant – a product of its own
    # linked to its base product. The till asks which one; the base is not sold while it has any.
    variant_of_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), nullable=True, index=True)
    variant_label: Mapped[str | None] = mapped_column(String(60), nullable=True)

    # The most it may be put down, in per cent (owner 30.12); 0 = no discounts, NULL = as its group says (discounts.py).
    discount_max_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (UniqueConstraint("tenant_id", "sku"),)


class Discount(Base):
    """A discount OFFICE has set up and a till chooses by its name (``discounts.py``). Never deleted, only taken out of use."""

    __tablename__ = "discounts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(40))
    pct: Mapped[int] = mapped_column(Integer)
    up_to: Mapped[bool] = mapped_column(default=False, server_default=text("false"))          # the seller chooses, at most pct
    reason_code: Mapped[str] = mapped_column(String(20))
    needs_manager: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"), nullable=True)   # NULL = every place
    everything: Mapped[bool] = mapped_column(default=True, server_default=text("true"))       # else only what DiscountScope names
    active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))

    __table_args__ = (CheckConstraint("pct BETWEEN 1 AND 100", name="ck_discount_pct"),)


class Combo(Base):
    """Several products sold together at one price (``combos.py``). What it is stands in its versions. Never deleted."""

    __tablename__ = "combos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"), nullable=True)   # NULL = every place
    active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))


class ComboVersion(Base):
    """What a combo is called, costs and holds. Never edited once decided: draft -> approved | rejected | withdrawn."""

    __tablename__ = "combo_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    combo_id: Mapped[int] = mapped_column(ForeignKey("combos.id"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    price_cents: Mapped[int] = mapped_column(BigInteger)
    parts: Mapped[str] = mapped_column(Text)                 # [{"name": "Jook", "products": [3, 8]}]: one of each part's products
    days: Mapped[int] = mapped_column(Integer)               # bit 0 = Monday
    turn: Mapped[int | None] = mapped_column(Integer, nullable=True)     # the approved ones of a combo, 1, 2, 3: the last one holds
    status: Mapped[str] = mapped_column(String(12))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)

    __table_args__ = (CheckConstraint("price_cents > 0", name="ck_combo_version_price"),
                      CheckConstraint("days BETWEEN 1 AND 127", name="ck_combo_version_days"),
                      UniqueConstraint("combo_id", "turn", name="uq_combo_version_turn"))


class TimePrice(Base):
    """An approved price of a product between two times of some days (``time_prices.py``). Never edited once decided: draft
    -> approved | rejected | withdrawn. An approved one holds until ``ended_at``."""

    __tablename__ = "time_prices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"), nullable=True)   # NULL = every place
    price_cents: Mapped[int] = mapped_column(BigInteger)
    days: Mapped[int] = mapped_column(Integer)               # the days it starts on, bit 0 = Monday
    from_minute: Mapped[int] = mapped_column(Integer)        # 660 = 11.00, held
    to_minute: Mapped[int] = mapped_column(Integer)          # 840 = 14.00, not held any more; not after the start = the next day
    first_day: Mapped[date | None] = mapped_column(nullable=True)
    last_day: Mapped[date | None] = mapped_column(nullable=True)
    timezone: Mapped[str] = mapped_column(String(64))        # whose clock: the centre and every till read the same one
    replaces_id: Mapped[str | None] = mapped_column(String(36), nullable=True)     # ends when this one is approved
    status: Mapped[str] = mapped_column(String(12))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)
    ended_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(nullable=True)

    __table_args__ = (CheckConstraint("price_cents > 0", name="ck_time_price_cents"),
                      CheckConstraint("days BETWEEN 1 AND 127", name="ck_time_price_days"),
                      CheckConstraint("from_minute BETWEEN 0 AND 1439 AND to_minute BETWEEN 0 AND 1440 AND from_minute <> to_minute",
                                      name="ck_time_price_window"))


class DiscountScope(Base):
    """A product, or a group with its subgroups, that a named discount is for."""

    __tablename__ = "discount_scopes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    discount_id: Mapped[int] = mapped_column(ForeignKey("discounts.id"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), nullable=True)
    group_id: Mapped[int | None] = mapped_column(ForeignKey("product_groups.id"), nullable=True)

    __table_args__ = (UniqueConstraint("discount_id", "product_id", name="uq_discount_scope_product"),
                      UniqueConstraint("discount_id", "group_id", name="uq_discount_scope_group"),
                      CheckConstraint("(product_id IS NULL) <> (group_id IS NULL)", name="ck_discount_scope_one"))


class ProductExtra(Base):
    """An extra offered with a product, or with every product of a group and its subgroups (``extras.py``)."""

    __tablename__ = "product_extras"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    extra_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), nullable=True)
    group_id: Mapped[int | None] = mapped_column(ForeignKey("product_groups.id"), nullable=True)

    __table_args__ = (UniqueConstraint("tenant_id", "extra_id", "product_id", name="uq_product_extra_product"),
                      UniqueConstraint("tenant_id", "extra_id", "group_id", name="uq_product_extra_group"),
                      CheckConstraint("(product_id IS NULL) <> (group_id IS NULL)", name="ck_product_extra_one_place"))


class ProductAvailability(Base):
    """A product marked sold out ("otsas") at one place. The row exists while
    it is sold out; marking it available again deletes the row. No money."""

    __tablename__ = "product_availability"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    sold_out_at: Mapped[datetime]
    sold_out_by: Mapped[str] = mapped_column(String(64))

    __table_args__ = (UniqueConstraint("tenant_id", "location_id", "product_id", name="uq_product_sold_out"),)


class ProductGroup(Base):
    """Product group tree (P1-1a). ``default_*``: what a NEW product takes from its group (owner 25.12);
    NULL = ask the group above. A change here never changes a product (catalog.group_defaults)."""

    __tablename__ = "product_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("product_groups.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    sort: Mapped[int] = mapped_column(Integer, default=0)
    active: Mapped[bool] = mapped_column(default=True)
    default_tax: Mapped[str | None] = mapped_column(String(32), nullable=True)
    default_station: Mapped[str | None] = mapped_column(String(16), nullable=True)     # kitchen | bar | none
    # Not a default but how the group is served now: 1 = at once, 2-4 = waits for its course; NULL = ask the group above.
    course: Mapped[int | None] = mapped_column(Integer, nullable=True)
    discount_max_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)      # as on a product; NULL = as the group above


class MenuDraft(Base):
    """One editable POS menu workspace per outlet; only its layout is mutable."""

    __tablename__ = "menu_drafts"
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer)
    layout: Mapped[str] = mapped_column(Text)  # canonical, validated presentation-only JSON
    # Explicit optional baseline; a draft is always the operative local layout.
    source_publication_id: Mapped[int | None] = mapped_column(ForeignKey("menu_publications.id"))
    updated_by: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime]
    __table_args__ = (CheckConstraint("version > 0", name="ck_menu_draft_version"),)


class MenuPublication(Base):
    """Append-only menu revision: publication never edits a product, price or sale."""

    __tablename__ = "menu_publications"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    revision: Mapped[int] = mapped_column(Integer)
    layout: Mapped[str] = mapped_column(Text)
    layout_hash: Mapped[str] = mapped_column(String(64))
    published_by: Mapped[str] = mapped_column(String(64))
    published_at: Mapped[datetime]
    __table_args__ = (UniqueConstraint("tenant_id", "location_id", "revision", name="uq_menu_publication_revision"),
                      CheckConstraint("revision > 0", name="ck_menu_publication_revision"))


class MenuDeviceAck(Base):
    """First central receipt of a bound device's durable local publication claim."""

    __tablename__ = "menu_device_acks"
    device_id: Mapped[str] = mapped_column(ForeignKey("devices.id"), primary_key=True)
    publication_id: Mapped[int] = mapped_column(ForeignKey("menu_publications.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    received_at: Mapped[datetime]


class ProductBarcode(Base):
    __tablename__ = "product_barcodes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))

    __table_args__ = (UniqueConstraint("tenant_id", "code", name="uq_barcode_code"),)


class PriceList(Base):
    """An outlet price list; outlets point at it (``Location.price_list_id``)."""

    __tablename__ = "price_lists"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(default=True)

    __table_args__ = (UniqueConstraint("tenant_id", "name", name="uq_price_list_name"),)


class AiProposal(Base):
    """A typed action an AI agent proposes (ADR-0007, CORE P0). Never executed by
    the AI: a person approves the exact payload hash, then the server runs the
    ordinary domain command with that person as the actor.

    pending -> executed | rejected | expired | failed. Payload, hash and agent
    never change after insert; only the decision columns are written once."""

    __tablename__ = "ai_proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    intent: Mapped[str] = mapped_column(String(40))
    payload: Mapped[str] = mapped_column(Text)                 # canonical JSON
    payload_hash: Mapped[str] = mapped_column(String(64))
    observed_hash: Mapped[str] = mapped_column(String(64))     # state the AI saw; stale if it moved
    agent: Mapped[str] = mapped_column(String(64))              # "ai:<name>", never a staff id
    idempotency_key: Mapped[str] = mapped_column(String(80))
    rationale: Mapped[str | None] = mapped_column(String(500), nullable=True)   # data, never instructions
    source_ref: Mapped[str | None] = mapped_column(String(100), nullable=True)  # e.g. model call id
    status: Mapped[str] = mapped_column(String(12), default="pending")
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    result_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)   # id the domain command made

    __table_args__ = (
        UniqueConstraint("tenant_id", "agent", "idempotency_key", name="uq_ai_proposal_key"),
        Index("ix_ai_proposals_status", "tenant_id", "status", "created_at"),
    )


class CostLimit(Base):
    """How much of the price (without VAT) the ingredients may cost (margin_guard.py). ``scope``: all, group:<id> or
    product:<id>. NULL = taken back: the next one up counts. Advice only; no money, no price changes by itself."""

    __tablename__ = "cost_limits"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    scope: Mapped[str] = mapped_column(String(40), primary_key=True)
    limit_bp: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_by: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime]

    __table_args__ = (CheckConstraint("limit_bp IS NULL OR limit_bp > 0", name="ck_cost_limit_positive"),)


class PriceVersion(Base):
    """One proposed or published price (ADR-0016). Never edited once decided:
    draft -> approved | rejected | withdrawn. A new price is a new row.

    ``price_list_id`` NULL = the product's base price (all outlets without an
    override). ``price_cents`` NULL = "not sold" in that price list (only
    allowed on a list, never on the base). Four eyes: ``approved_by`` must
    differ from ``created_by`` (catalog.approve_price)."""

    __tablename__ = "price_versions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    price_list_id: Mapped[int | None] = mapped_column(ForeignKey("price_lists.id"), nullable=True)
    price_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)  # VAT-inclusive
    # On a list only, with no price: the base price again. Without it a list price could never be taken away.
    follows_base: Mapped[bool] = mapped_column(default=False)
    valid_from: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(12), default="draft")
    reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    decided_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(nullable=True)
    decision_note: Mapped[str | None] = mapped_column(String(200), nullable=True)

    __table_args__ = (
        Index("ix_price_versions_lookup", "tenant_id", "product_id", "price_list_id", "status", "valid_from"),
    )


class DrawerSession(Base):
    __tablename__ = "drawer_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    register_id: Mapped[int] = mapped_column(ForeignKey("registers.id"), index=True)
    status: Mapped[str] = mapped_column(String(16), default="open")  # open|closed
    opened_by: Mapped[str] = mapped_column(String(64))
    opened_at: Mapped[datetime]
    opening_float_cents: Mapped[int] = mapped_column(BigInteger)
    # Running totals, changed ONLY by a conditional UPDATE ... WHERE
    # status='open' inside the sale transaction (see services._claim_drawer).
    cash_sales_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    sale_count: Mapped[int] = mapped_column(Integer, default=0)
    cash_refunds_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    cash_in_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    cash_out_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    refund_count: Mapped[int] = mapped_column(Integer, default=0)
    closed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    expected_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    counted_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    variance_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    register: Mapped[Register] = relationship(lazy="joined")

    __table_args__ = (
        # At most one open drawer per register, enforced by the database.
        Index(
            "uq_one_open_drawer_per_register",
            "register_id",
            unique=True,
            sqlite_where=text("status = 'open'"),
            postgresql_where=text("status = 'open'"),
        ),
    )


class DrawerCashMovement(Base):
    """Immutable physical cash custody movement, separate from sales/VAT.

    The row plus drawer running total are inserted/updated atomically. A
    correction is a new movement, never a destructive edit of this row.
    """
    __tablename__ = "drawer_cash_movements"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    register_id: Mapped[int] = mapped_column(ForeignKey("registers.id"), index=True)
    drawer_session_id: Mapped[int] = mapped_column(ForeignKey("drawer_sessions.id"), index=True)
    sequence_no: Mapped[int] = mapped_column(Integer)  # monotonic per tenant; same-time moves order correctly
    direction: Mapped[str] = mapped_column(String(3))  # in | out
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    reason_code: Mapped[str] = mapped_column(String(32))
    reason_text: Mapped[str] = mapped_column(String(300))
    actor: Mapped[str] = mapped_column(String(64))
    approval_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_drawer_cash_move_key"),
        UniqueConstraint("tenant_id", "sequence_no", name="uq_drawer_cash_move_seq"),
    )


class Sale(Base):
    __tablename__ = "sales"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    receipt_no: Mapped[int] = mapped_column(Integer)
    register_id: Mapped[int] = mapped_column(ForeignKey("registers.id"), index=True)
    drawer_session_id: Mapped[int] = mapped_column(ForeignKey("drawer_sessions.id"), index=True)
    cashier_id: Mapped[str] = mapped_column(String(64))
    # Who/what acted (server auth, RFC-0002); NULL for demo-identity records.
    device_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    correlation_id: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime]
    business_date: Mapped[date] = mapped_column(Date, index=True)
    payment_method: Mapped[str] = mapped_column(String(16), default="cash")
    net_cents: Mapped[int] = mapped_column(BigInteger)
    vat_cents: Mapped[int] = mapped_column(BigInteger)
    total_cents: Mapped[int] = mapped_column(BigInteger)  # exact gross of all lines
    cash_rounding_cents: Mapped[int] = mapped_column(BigInteger)  # cash_due - total
    cash_due_cents: Mapped[int] = mapped_column(BigInteger)
    tendered_cents: Mapped[int] = mapped_column(BigInteger)
    change_cents: Mapped[int] = mapped_column(BigInteger)
    # Per-register series (gap-free per register); NULL on sales made before 0005.
    register_receipt_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    receipt_label: Mapped[str | None] = mapped_column(String(24), nullable=True)  # e.g. K1-000123
    # #69: the warehouse the place sold from AT THE MOMENT OF SALE („Müük võtab siit“). Stock is
    # consumed later by the outbox worker; changing the default in between must not move this
    # sale's stock elsewhere. NULL on sales before 0033 or when the place had no sales warehouse.
    stock_warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouses.id"), nullable=True)
    # #69 part 2 (V03): True when the sale fixed WHAT it consumes (sale_consumption_plans) in its own
    # transaction; the stock consumer then applies exactly that plan and resolves nothing again.
    # False on older sales and when the plan could not be resolved at sale time (no recipe yet …):
    # then the consumer resolves as before and blocks visibly until the setup is fixed.
    consumption_planned: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    # Owner 29.12: the customer takes it along. Only a counter sale says so; price and VAT are the same.
    away: Mapped[bool] = mapped_column(default=False, server_default=text("false"))

    lines: Mapped[list["SaleLine"]] = relationship(
        back_populates="sale", order_by="SaleLine.line_no", lazy="selectin"
    )
    register: Mapped[Register] = relationship(lazy="selectin")

    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_sale_idempotency"),
        UniqueConstraint("tenant_id", "receipt_no", name="uq_sale_receipt_no"),
        UniqueConstraint("tenant_id", "register_id", "register_receipt_no", name="uq_sale_register_receipt"),
    )


class SaleLine(Base):
    """Immutable snapshot of product, price and tax at time of sale."""

    __tablename__ = "sale_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    sale_id: Mapped[str] = mapped_column(ForeignKey("sales.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    sku: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    unit_price_cents: Mapped[int] = mapped_column(BigInteger)
    quantity: Mapped[int] = mapped_column(Integer)
    # Kitchen note carried from the basket (counter sale → kitchen ticket); not printed on the receipt.
    note: Mapped[str | None] = mapped_column(String(140), nullable=True)
    # Owner 07.12: gross = unit × qty − discount_cents; discount_cents = half-up(unit × qty × pct / 100).
    discount_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    discount_reason: Mapped[str | None] = mapped_column(String(20), nullable=True)
    discount_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    discount_name: Mapped[str | None] = mapped_column(String(40), nullable=True)      # OFFICE's named discount, as it was called
    gross_cents: Mapped[int] = mapped_column(BigInteger)
    tax_category: Mapped[str] = mapped_column(String(32))
    vat_rate_bp: Mapped[int] = mapped_column(Integer)
    vat_cents: Mapped[int] = mapped_column(BigInteger)
    net_cents: Mapped[int] = mapped_column(BigInteger)

    reporting_group_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    reporting_group_source: Mapped[str | None] = mapped_column(String(8), nullable=True)
    extra_of: Mapped[int | None] = mapped_column(Integer, nullable=True)      # the line_no of the dish it was sold with
    # A part of a combo (combos.py): which one on this bill, its approved words, and what each unit gives up of its price.
    combo_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    combo_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    combo_name: Mapped[str | None] = mapped_column(String(60), nullable=True)
    combo_off_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    sale: Mapped[Sale] = relationship(back_populates="lines")


class SaleGroupReceiptProof(Base):
    """Complete original wire evidence, once per accepted receipt."""

    __tablename__ = "sale_group_receipt_proofs"
    inbox_id: Mapped[int] = mapped_column(ForeignKey("device_inbox.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    wire: Mapped[str] = mapped_column(Text)
    local_receipt_no: Mapped[int] = mapped_column(Integer)
    summary_hash: Mapped[str] = mapped_column(String(64))
    received_at: Mapped[datetime]


class SaleGroupProof(Base):
    """Late analytical evidence, bound to the original accepted device journal.
    Never changes a receipt, financial entry or stock movement."""

    __tablename__ = "sale_group_proofs"
    sale_line_id: Mapped[int] = mapped_column(ForeignKey("sale_lines.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    inbox_id: Mapped[int] = mapped_column(ForeignKey("sale_group_receipt_proofs.inbox_id"))
    path: Mapped[str] = mapped_column(Text)


class RefundAllocation(Base):
    """Mutable per-sale-line refund counter (one row per sale line, created
    with the sale). Changed only by a conditional UPDATE that refuses to go
    above the original quantity — the over-refund guard under concurrency."""

    __tablename__ = "refund_allocations"

    sale_line_id: Mapped[int] = mapped_column(ForeignKey("sale_lines.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    sale_id: Mapped[str] = mapped_column(ForeignKey("sales.id"), index=True)
    original_quantity: Mapped[int] = mapped_column(Integer)
    refunded_quantity: Mapped[int] = mapped_column(Integer, default=0)
    refunded_gross_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    refunded_vat_cents: Mapped[int] = mapped_column(BigInteger, default=0)


class SaleRefundState(Base):
    """Mutable per-sale refund totals (one row per sale, created with it).

    Cash refunds are rounded *cumulatively* per sale:
    ``cash_paid = round_cash(refunded_gross_after) - refunded_cash_before``,
    so after a full refund Σ cash paid == the sale's cash_due regardless of how
    the refund was split. Changed only by compare-and-swap.
    """

    __tablename__ = "sale_refund_state"

    sale_id: Mapped[str] = mapped_column(ForeignKey("sales.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    refunded_gross_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    refunded_cash_cents: Mapped[int] = mapped_column(BigInteger, default=0)


class Refund(Base):
    """Simulated cash refund: a separate, append-only record that references
    the original sale. The original sale is never modified."""

    __tablename__ = "refunds"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    refund_no: Mapped[int] = mapped_column(Integer)
    # The number on the customer's paper: the sale's label and which refund of it this is
    # (K1-000123/T1). NULL = the sale has no label; the paper then shows refund_no.
    refund_label: Mapped[str | None] = mapped_column(String(40), nullable=True)
    original_sale_id: Mapped[str] = mapped_column(ForeignKey("sales.id"), index=True)
    register_id: Mapped[int] = mapped_column(ForeignKey("registers.id"), index=True)
    drawer_session_id: Mapped[int] = mapped_column(ForeignKey("drawer_sessions.id"), index=True)
    cashier_id: Mapped[str] = mapped_column(String(64))
    approved_by: Mapped[str] = mapped_column(String(64))
    approver_role: Mapped[str] = mapped_column(String(32))
    device_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    reason: Mapped[str] = mapped_column(String(500))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    correlation_id: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime]
    business_date: Mapped[date] = mapped_column(Date, index=True)
    payment_method: Mapped[str] = mapped_column(String(16), default="cash")
    # All amounts positive = money going back to the customer.
    total_cents: Mapped[int] = mapped_column(BigInteger)
    vat_cents: Mapped[int] = mapped_column(BigInteger)
    net_cents: Mapped[int] = mapped_column(BigInteger)
    cash_rounding_cents: Mapped[int] = mapped_column(BigInteger)
    cash_paid_cents: Mapped[int] = mapped_column(BigInteger)
    # #48: the part sent back to the card through the terminal (card: = total;
    # mixed: card first, the rest is cash_paid; cash: 0).
    card_refund_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")

    lines: Mapped[list["RefundLine"]] = relationship(
        back_populates="refund", order_by="RefundLine.line_no", lazy="selectin"
    )
    original_sale: Mapped[Sale] = relationship(lazy="selectin")
    register: Mapped[Register] = relationship(lazy="selectin")

    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_refund_idempotency"),
        UniqueConstraint("tenant_id", "refund_no", name="uq_refund_no"),
    )


class RefundLine(Base):
    __tablename__ = "refund_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    refund_id: Mapped[str] = mapped_column(ForeignKey("refunds.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    sale_line_id: Mapped[int] = mapped_column(ForeignKey("sale_lines.id"), index=True)
    sku: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    unit_price_cents: Mapped[int] = mapped_column(BigInteger)
    quantity: Mapped[int] = mapped_column(Integer)
    gross_cents: Mapped[int] = mapped_column(BigInteger)
    vat_rate_bp: Mapped[int] = mapped_column(Integer)  # from the original line
    vat_cents: Mapped[int] = mapped_column(BigInteger)
    net_cents: Mapped[int] = mapped_column(BigInteger)
    # #48 what happens to the returned goods: restock (sealed resale goods
    # only, back into stock at the cost they left with) | waste (written off,
    # reason required) | none (no physical stock movement, e.g. never served)
    disposition: Mapped[str] = mapped_column(String(8), default="none", server_default="none")
    waste_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)

    refund: Mapped[Refund] = relationship(back_populates="lines")


class OutboxEvent(Base):
    """Transactional outbox (ADR-0004); written in the same transaction as the
    state change it describes.

    ``version`` is the PAYLOAD schema version of ``type``. The envelope-v2
    columns (aggregate, sequence, causation, actor, location) are filled for
    every event. ``recorded_seq`` is a gap-free per-tenant sequence assigned
    in the last step before commit (``events.py``), so sequence order equals
    commit order within a tenant: a reader that has seen ``seq = n`` can never
    later find an event ``< n`` appear. It is the SSE / consumer cursor.
    """

    __tablename__ = "outbox_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    type: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(64))
    occurred_at: Mapped[datetime]
    correlation_id: Mapped[str] = mapped_column(String(36))
    payload: Mapped[str] = mapped_column(Text)  # canonical JSON
    payload_hash: Mapped[str] = mapped_column(String(64))
    recorded_seq: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    aggregate_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    aggregate_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    aggregate_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    causation_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    actor: Mapped[str | None] = mapped_column(Text, nullable=True)  # canonical JSON
    location_id: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (UniqueConstraint("tenant_id", "recorded_seq", name="uq_outbox_seq"),)


class EventConsumer(Base):
    """Cursor + lease of one consumer for one tenant (ADR-0004)."""

    __tablename__ = "event_consumers"

    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    cursor: Mapped[int] = mapped_column(BigInteger, default=0)
    lease_owner: Mapped[str | None] = mapped_column(String(64), nullable=True)
    lease_until: Mapped[datetime | None] = mapped_column(nullable=True)
    fencing_token: Mapped[int] = mapped_column(BigInteger, default=0)
    failing_seq: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(500), nullable=True)
    blocked_at: Mapped[datetime | None] = mapped_column(nullable=True)  # block policy: waits for operator
    updated_at: Mapped[datetime | None] = mapped_column(nullable=True)


class InboxEntry(Base):
    """Dedup record: (consumer, event) was applied. Written in the SAME
    transaction as the consumer's effect, so a redelivery is a no-op."""

    __tablename__ = "event_inbox"

    consumer: Mapped[str] = mapped_column(String(64), primary_key=True)
    event_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    recorded_seq: Mapped[int] = mapped_column(BigInteger)
    processed_at: Mapped[datetime]


class ExportQueue(Base):
    """Dedicated outbox for EXTERNAL delivery (e.g. accounting, AXAR CONNECT).

    Filled by the ``books.export`` consumer inside its transaction (no network
    call there). A separate delivery step sends a row, and it is marked
    ``acknowledged`` only with the receiver's verified receipt id.
    """

    __tablename__ = "export_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    destination: Mapped[str] = mapped_column(String(32))
    event_id: Mapped[str] = mapped_column(String(36))
    event_type: Mapped[str] = mapped_column(String(64))
    event_version: Mapped[int] = mapped_column(Integer)
    recorded_seq: Mapped[int] = mapped_column(BigInteger)
    payload: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending|acknowledged|failed
    receipt_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "destination", "event_id", name="uq_export_event"),)


class BooksDelivery(Base):
    """One frozen accounting plan and at most one verified proof per export."""

    __tablename__ = "books_deliveries"

    export_id: Mapped[int] = mapped_column(ForeignKey("export_queue.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    provider: Mapped[str] = mapped_column(String(32))
    company: Mapped[str] = mapped_column(String(128))
    source_hash: Mapped[str] = mapped_column(String(64))
    journal: Mapped[str] = mapped_column(Text)
    receipt_id: Mapped[str | None] = mapped_column(String(128))
    verified_at: Mapped[datetime | None]

    __table_args__ = (
        UniqueConstraint("provider", "company", "receipt_id", name="uq_books_provider_receipt"),
        CheckConstraint("(receipt_id IS NULL) = (verified_at IS NULL)", name="ck_books_receipt_timestamp"),
    )


class DeadLetter(Base):
    """An event a consumer could not apply after bounded retries. Visible to
    operators; replay is an explicit, audited command."""

    __tablename__ = "event_dead_letters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    consumer: Mapped[str] = mapped_column(String(64))
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    event_id: Mapped[str] = mapped_column(String(36))
    recorded_seq: Mapped[int] = mapped_column(BigInteger)
    attempts: Mapped[int] = mapped_column(Integer)
    error: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[datetime]
    resolved_at: Mapped[datetime | None] = mapped_column(nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(32), nullable=True)  # replayed|skipped

    __table_args__ = (UniqueConstraint("consumer", "event_id", name="uq_dead_letter"),)


# ------------------------------------------------------------ restaurant orders
# Server-side state for table service (issue #11 follow-up / slice 4). An open
# order is the bill of one table; it is mutable only through version-checked
# (optimistic) updates and becomes immutable once paid.


class DiningTable(Base):
    __tablename__ = "dining_tables"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(default=True)
    # "table": a real table in the room. "express": one hidden table per register
    # that carries the express sale's card / split payment through the same,
    # already tested bill flow (day simulation S1). Never shown as a table.
    kind: Mapped[str] = mapped_column(String(16), default="table", server_default="table")
    register_id: Mapped[int | None] = mapped_column(ForeignKey("registers.id"), nullable=True)
    # Owner 09.12 (saalikaart): guests it takes and its cell on the floor map (NULL = not placed).
    seats: Mapped[int | None] = mapped_column(Integer, nullable=True)
    map_row: Mapped[int | None] = mapped_column(Integer, nullable=True)
    map_col: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        # One ACTIVE table per square of a place's floor map (migration 0028).
        Index("uq_table_map_cell", "tenant_id", "location_id", "map_row", "map_col", unique=True,
              sqlite_where=text("active AND map_row IS NOT NULL AND map_col IS NOT NULL"),
              postgresql_where=text("active AND map_row IS NOT NULL AND map_col IS NOT NULL")),
    )


class Order(Base):
    __tablename__ = "orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    table_id: Mapped[int] = mapped_column(ForeignKey("dining_tables.id"), index=True)
    # open | partially_paid | paid | invoiced (closed; remainder is a receivable) | voided
    # | merged (owner 07.12: its lines went to ``merged_into``; its tickets/voids stay as history)
    status: Mapped[str] = mapped_column(String(16), default="open")
    version: Mapped[int] = mapped_column(Integer, default=1)
    opened_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]
    sale_id: Mapped[str | None] = mapped_column(ForeignKey("sales.id"), nullable=True, unique=True)
    merged_into: Mapped[str | None] = mapped_column(ForeignKey("orders.id"), nullable=True, index=True)
    # Owner 08.12 (käigud): the highest course already called to the kitchen.
    fired_course: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    away: Mapped[bool] = mapped_column(default=False, server_default=text("false"))     # see Sale.away
    # Owner 29.12 (arve jagamine): a guest's own bill at a table points at the table's bill. NULL = the table's
    # bill itself. While any bill of a table is unpaid, exactly one of them is the table's (``orders.hand_over``).
    part_of: Mapped[str | None] = mapped_column(ForeignKey("orders.id"), nullable=True, index=True)
    # The bill it was split from at the same table. It stays when that bill is paid first (``part_of`` does not), so
    # what one company spent can be added up. NULL = the first bill of its company.
    visit_of: Mapped[str | None] = mapped_column(ForeignKey("orders.id"), nullable=True, index=True)
    # Owner 30.12: how many sit at the table, on the table's own bill; NULL = nobody counted. No sum depends on it.
    guests: Mapped[int | None] = mapped_column(Integer, nullable=True)

    lines: Mapped[list["OrderLine"]] = relationship(
        back_populates="order", order_by="OrderLine.id", lazy="selectin"
    )
    table: Mapped[DiningTable] = relationship(lazy="selectin")

    __table_args__ = (
        # One open (or partially paid) bill per table beside its parts, enforced by the database.
        Index("uq_one_open_order_per_table", "table_id", unique=True,
              sqlite_where=text("status IN ('open', 'partially_paid') AND part_of IS NULL"),
              postgresql_where=text("status IN ('open', 'partially_paid') AND part_of IS NULL")),
    )


class OrderLine(Base):
    __tablename__ = "order_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    sent_quantity: Mapped[int] = mapped_column(Integer, default=0)  # already sent to kitchen
    # Open-price product only ("vaba summa"): the amount the cashier typed,
    # checked against the POS limit by the server. NULL for priced products.
    unit_price_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    # F62: the approved price when the product was put on the bill, and when that was. A later price
    # change never alters an open bill. NULL (a bill from before 0050) = the price of the moment.
    held_price_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    priced_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # Owner 07.12: a note for the kitchen ("ilma sibulata"). Locked once the line was sent.
    note: Mapped[str | None] = mapped_column(String(140), nullable=True)
    # Owner 07.12 ("allahindlus"): percentage off this line with a reason; above the POS
    # limit a different manager approved it (approvals table). 100 % = on the house.
    discount_pct: Mapped[int | None] = mapped_column(Integer, nullable=True)
    discount_reason: Mapped[str | None] = mapped_column(String(20), nullable=True)
    discount_text: Mapped[str | None] = mapped_column(String(140), nullable=True)
    discount_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    discount_name: Mapped[str | None] = mapped_column(String(40), nullable=True)
    discount_approved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    course: Mapped[int | None] = mapped_column(Integer, nullable=True)   # 1–4; NULL = at once
    extras: Mapped[str | None] = mapped_column(Text, nullable=True)      # what it is ordered with, on each unit (extras.dump)
    # A part of a combo (combos.py): which one on this bill, its approved words, and what each unit gives up of its price.
    combo_no: Mapped[int | None] = mapped_column(Integer, nullable=True)
    combo_version_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    combo_name: Mapped[str | None] = mapped_column(String(60), nullable=True)
    combo_off_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    order: Mapped[Order] = relationship(back_populates="lines")

    # 0054: a bill may hold a product on several lines ("one burger without onion, one plain"), so
    # ``id`` is what names a line. SQLite must never give a removed line's id to another line.
    __table_args__ = ({"sqlite_autoincrement": True},)


class KitchenTicket(Base):
    __tablename__ = "kitchen_tickets"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    # A table ticket belongs to its open order; a counter ticket (express sale, paid first like a
    # quick-service POS) belongs to its sale and has no order (owner 07.12).
    order_id: Mapped[str | None] = mapped_column(ForeignKey("orders.id"), index=True, nullable=True)
    sale_id: Mapped[str | None] = mapped_column(ForeignKey("sales.id"), nullable=True, unique=True)
    # table | counter | void (owner 07.12: "stop making this" – a sent item was cancelled)
    kind: Mapped[str] = mapped_column(String(8), default="table", server_default="table")
    ticket_no: Mapped[int] = mapped_column(Integer)
    table_name: Mapped[str] = mapped_column(String(100))
    status: Mapped[str] = mapped_column(String(16), default="new")  # new|in_progress|ready|served
    away: Mapped[bool] = mapped_column(default=False, server_default=text("false"))     # see Sale.away
    idempotency_key: Mapped[str] = mapped_column(String(128))
    created_at: Mapped[datetime]
    ready_at: Mapped[datetime | None] = mapped_column(nullable=True)

    lines: Mapped[list["KitchenTicketLine"]] = relationship(lazy="selectin", order_by="KitchenTicketLine.id")

    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_ticket_idempotency"),
        UniqueConstraint("tenant_id", "ticket_no", name="uq_ticket_no"),
    )


class KitchenTicketLine(Base):
    __tablename__ = "kitchen_ticket_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ticket_id: Mapped[str] = mapped_column(ForeignKey("kitchen_tickets.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    name: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer)
    station: Mapped[str | None] = mapped_column(String(16), nullable=True)   # kitchen | bar
    note: Mapped[str | None] = mapped_column(String(140), nullable=True)     # "ilma sibulata"
    extras: Mapped[str | None] = mapped_column(Text, nullable=True)          # "+ Peekon, + 2 × Juust" on each unit
    combo_name: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # Owner 08.12: the office decides which kitchen (and its printer) makes each line;
    # NULL = not routed (every screen of the place shows it, as before).
    kitchen_id: Mapped[int | None] = mapped_column(ForeignKey("kitchens.id"), nullable=True)
    ready_at: Mapped[datetime | None] = mapped_column(nullable=True)   # this kitchen's part is done
    started_at: Mapped[datetime | None] = mapped_column(nullable=True)  # "töös": the kitchen started it
    # One item made while the rest still cooks. Not ``ready_at``: the waiter is called when the kitchen's part is whole.
    crossed_at: Mapped[datetime | None] = mapped_column(nullable=True)
    course: Mapped[int | None] = mapped_column(Integer, nullable=True)      # "K2" on the kitchen screen


class Kitchen(Base):
    """A place where food or drinks are made (owner 08.12: "Grill", "Jäätis", "Baar"),
    with the printer its tickets print on. Managed in the office, per location."""

    __tablename__ = "kitchens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    name: Mapped[str] = mapped_column(String(60))
    printer_name: Mapped[str | None] = mapped_column(String(60), nullable=True)
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "location_id", "name", name="uq_kitchen_name"),)


class KitchenRoute(Base):
    """Which kitchen makes a station's items sold at a register (owner 08.12).

    register_id NULL = the default of the location (table bills and tills without a
    route of their own). kitchen_id is always set: "no route" is the absence of a row."""

    __tablename__ = "kitchen_routes"
    __table_args__ = (
        Index("uq_kitchen_route_register", "tenant_id", "register_id", "station", unique=True,
              sqlite_where=text("register_id IS NOT NULL"), postgresql_where=text("register_id IS NOT NULL")),
        Index("uq_kitchen_route_default", "tenant_id", "location_id", "station", unique=True,
              sqlite_where=text("register_id IS NULL"), postgresql_where=text("register_id IS NULL")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    register_id: Mapped[int | None] = mapped_column(ForeignKey("registers.id"), nullable=True)
    station: Mapped[str] = mapped_column(String(16))          # kitchen | bar
    kitchen_id: Mapped[int] = mapped_column(ForeignKey("kitchens.id"))


class OrderLineMove(Base):
    """Items moved from one open bill to another (owner 08.12, "jaga arve toodete järgi").

    Append-only. ``sent_quantity`` is how many of the moved units the kitchen already had:
    their tickets stay where they were printed, so reconciliation (R11) and a later void
    follow the units through this record. No money moves."""

    __tablename__ = "order_line_moves"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    from_order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    to_order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    sent_quantity: Mapped[int] = mapped_column(Integer)
    moved_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]


class KitchenLineMove(Base):
    """F66: units on a kitchen ticket line that another bill holds now (a merge or a split).

    Append-only. A ticket line starts at its ticket's bill; these rows say where its units went,
    so the floor map and the kitchen screen show the table the food goes to."""

    __tablename__ = "kitchen_line_moves"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    ticket_line_id: Mapped[int] = mapped_column(ForeignKey("kitchen_ticket_lines.id"), index=True)
    from_order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"))
    to_order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    quantity: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime]

    __table_args__ = (CheckConstraint("quantity > 0", name="ck_kitchen_line_move_quantity"),)


class KitchenLineDelivery(Base):
    """F67: ready units of a kitchen ticket line that a waiter took to this bill's table. Append-only."""

    __tablename__ = "kitchen_line_deliveries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    ticket_line_id: Mapped[int] = mapped_column(ForeignKey("kitchen_ticket_lines.id"), index=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"))
    quantity: Mapped[int] = mapped_column(Integer)
    delivered_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (CheckConstraint("quantity > 0", name="ck_kitchen_line_delivery_quantity"),)


class OrderVoid(Base):
    """A sent item taken off an open bill (owner 07.12, "tühistus").

    Real POS practice: once the kitchen has an item, removing it is a void with a
    reason, approved by a manager, and the kitchen gets a void ticket so it stops
    making it. Append-only; the order line is reduced in the same transaction.
    """

    __tablename__ = "order_voids"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    ticket_id: Mapped[str] = mapped_column(ForeignKey("kitchen_tickets.id"), unique=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    name: Mapped[str] = mapped_column(String(200))
    quantity: Mapped[int] = mapped_column(Integer)
    reason_code: Mapped[str] = mapped_column(String(20))   # CUSTOMER_CHANGED | KITCHEN_ERROR | WRONG_ITEM | OTHER
    reason_text: Mapped[str | None] = mapped_column(String(300), nullable=True)
    voided_by: Mapped[str] = mapped_column(String(64))
    approved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    approval_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    created_at: Mapped[datetime]


# ------------------------------------------------------------ payments (C3, #15)
# A sale (receipt) is NOT a payment. A bill (order) collects payments of any
# tender; when payments + issued invoices cover it, ONE immutable sale is
# issued. A bank transfer is a receivable until a bank line is matched.


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"), index=True)
    sale_id: Mapped[str | None] = mapped_column(ForeignKey("sales.id"), nullable=True, index=True)
    invoice_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    method: Mapped[str] = mapped_column(String(8))           # cash | card | transfer
    # captured | pending (transfer awaiting bank, card awaiting terminal) |
    # unknown (terminal answer lost) | declined
    status: Mapped[str] = mapped_column(String(10))
    amount_cents: Mapped[int] = mapped_column(BigInteger)    # applied to the bill
    rounding_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # cash only, final part
    tendered_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    change_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    register_id: Mapped[int] = mapped_column(ForeignKey("registers.id"))
    drawer_session_id: Mapped[int | None] = mapped_column(ForeignKey("drawer_sessions.id"), nullable=True)
    provider_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "idempotency_key", name="uq_payment_idempotency"),)


class CustomerInvoice(Base):
    """Receivable for the part of a bill paid by bank transfer."""

    __tablename__ = "customer_invoices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    invoice_no: Mapped[int] = mapped_column(Integer)
    reference_no: Mapped[str] = mapped_column(String(20))    # Estonian viitenumber (7-3-1)
    order_id: Mapped[str] = mapped_column(ForeignKey("orders.id"))
    sale_id: Mapped[str | None] = mapped_column(ForeignKey("sales.id"), nullable=True)
    customer_name: Mapped[str] = mapped_column(String(200))
    customer_code: Mapped[str | None] = mapped_column(String(32), nullable=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    paid_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    # #48: part credited by refunds of the sale (credit note, no money moves). amount_cents never changes.
    credited_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(16))          # issued | partially_paid | paid | credited
    due_date: Mapped[date] = mapped_column(Date)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "invoice_no", name="uq_customer_invoice_no"),
                      UniqueConstraint("tenant_id", "reference_no", name="uq_customer_invoice_ref"))


class BankTransaction(Base):
    """Imported bank statement line (append-only); matched by reference."""

    __tablename__ = "bank_transactions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    bank_tx_id: Mapped[str] = mapped_column(String(64))
    booked_date: Mapped[date] = mapped_column(Date)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    reference: Mapped[str] = mapped_column(String(35))
    payer: Mapped[str] = mapped_column(String(200))
    invoice_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    allocated_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    status: Mapped[str] = mapped_column(String(12))          # matched | partial | overpaid | unmatched
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "bank_tx_id", name="uq_bank_tx"),)


class BankLineDecision(Base):
    """What a person did with bank money no invoice took by itself (append-only): put it on an
    invoice, or closed the line with a reason. ``seq`` numbers the decisions of one line, so two
    people deciding at the same moment cannot both spend the same money."""

    __tablename__ = "bank_line_decisions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    bank_transaction_id: Mapped[int] = mapped_column(ForeignKey("bank_transactions.id"))
    seq: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(8))             # invoice | closed
    invoice_id: Mapped[str | None] = mapped_column(ForeignKey("customer_invoices.id"), nullable=True, index=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger)    # put on the invoice; 0 when closed
    note: Mapped[str] = mapped_column(String(200), default="")
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (
        CheckConstraint("(kind = 'invoice' AND invoice_id IS NOT NULL AND amount_cents > 0) OR "
                        "(kind = 'closed' AND invoice_id IS NULL AND amount_cents = 0)",
                        name="ck_bank_line_decision_kind"),
        UniqueConstraint("bank_transaction_id", "seq", name="uq_bank_line_decision_seq"),
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_bank_line_decision_key"),
    )


class MockTerminalTxn(Base):
    """SIMULATED card terminal/provider record (no real card processing).
    Keyed by our payment id: a repeated or reconciled request reads the same
    provider-side outcome, like a real provider's idempotent API."""

    __tablename__ = "mock_terminal_txns"

    payment_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    result: Mapped[str] = mapped_column(String(10))          # approved | declined
    created_at: Mapped[datetime]


class MockTerminalRefund(Base):
    """SIMULATED provider-side refund record (#48 slice 2). Keyed by OUR card
    refund attempt id, so the same refund sent twice refunds once."""

    __tablename__ = "mock_terminal_refunds"

    refund_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    payment_id: Mapped[str] = mapped_column(String(36), index=True)   # the original card attempt
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    result: Mapped[str] = mapped_column(String(10))          # approved | declined
    created_at: Mapped[datetime]


CARD_REFUND_OPEN = ("sending", "unknown", "approved")       # money may be (or is) on its way back


class CardRefundAttempt(Base):
    """One request to send money back to the card (#48 slice 2).

    Written and committed BEFORE the terminal is asked (its id is the provider's
    idempotency key), so the terminal never works while the database is held and
    a lost answer can be asked again without refunding twice. ``refund_id`` is set
    in the same transaction that writes the ``Refund``; until then an approved
    attempt is "approved but not recorded" and blocks other card refunds of the
    sale (one open attempt per sale, enforced by the database)."""

    __tablename__ = "card_refund_attempts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    sale_id: Mapped[str] = mapped_column(ForeignKey("sales.id"), index=True)
    payment_id: Mapped[str] = mapped_column(ForeignKey("payments.id"))
    register_id: Mapped[int] = mapped_column(ForeignKey("registers.id"))
    idempotency_key: Mapped[str] = mapped_column(String(128))
    request_hash: Mapped[str] = mapped_column(String(64))
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(10))          # sending | unknown | approved | declined | done
    refund_id: Mapped[str | None] = mapped_column(ForeignKey("refunds.id"), nullable=True)
    cashier_id: Mapped[str] = mapped_column(String(64))
    approved_by: Mapped[str] = mapped_column(String(64))
    approver_role: Mapped[str] = mapped_column(String(32))
    provider_ref: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime]
    updated_at: Mapped[datetime]

    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_card_refund_idempotency"),
        Index("uq_one_open_card_refund_per_sale", "sale_id", unique=True,
              sqlite_where=text("status IN ('sending', 'unknown', 'approved')"),
              postgresql_where=text("status IN ('sending', 'unknown', 'approved')")),
    )


# ------------------------------------------------------------ inventory (#14)
# Quantities are integers in MICRO base units (1 kg = 1_000_000) — exact, no
# floats. Values are integer euro cents (net, recoverable VAT excluded).
# Stock movements are append-only; balances are a locked running total that
# reconciliation proves equal to the sum of movements.

QTY_SCALE = 1_000_000


class Warehouse(Base):
    __tablename__ = "warehouses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(100))
    is_default: Mapped[bool] = mapped_column(default=False)  # where sales at this location consume

    __table_args__ = (UniqueConstraint("tenant_id", "code"),
                      Index("uq_warehouse_tenant_id", "tenant_id", "id", unique=True))


class Item(Base):
    """Stock-keeping item (ingredient, finished, resale, packaging). NOT a menu
    offer: menu offers are ``products`` and point here via recipe or item."""

    __tablename__ = "items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    sku: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(16))  # ingredient|finished|resale|packaging
    uom: Mapped[str] = mapped_column(String(8))    # kg|l|pcs (base unit)
    active: Mapped[bool] = mapped_column(default=True)
    # G1: where the item sits in the stock classification (NULL = not grouped); master data only
    group_id: Mapped[int | None] = mapped_column(ForeignKey("item_groups.id"), nullable=True, index=True)
    # Codes of allergens.py with commas. NULL = nobody has checked; "" = checked, none.
    allergens: Mapped[str | None] = mapped_column(String(200), nullable=True)

    __table_args__ = (UniqueConstraint("tenant_id", "sku"),)


class ItemGroup(Base):
    """G1: the stock classification tree ("Kuivained > Jahu"). Archived, never deleted."""

    __tablename__ = "item_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("item_groups.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    sort: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    changed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    changed_at: Mapped[datetime | None] = mapped_column(nullable=True)

    __table_args__ = (CheckConstraint("length(trim(name)) > 0", name="ck_item_group_name"),
                      CheckConstraint("parent_id IS NULL OR parent_id <> id", name="ck_item_group_not_own_parent"))


class Supplier(Base):
    __tablename__ = "suppliers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    code: Mapped[str] = mapped_column(String(32))
    name: Mapped[str] = mapped_column(String(200))

    __table_args__ = (UniqueConstraint("tenant_id", "code"),)


class SupplierDocument(Base):
    """Delivery note (saateleht) or purchase invoice. draft -> posted, or draft -> cancelled.
    Unique per (tenant, supplier, type, number): a document cannot be posted twice."""

    __tablename__ = "supplier_documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    doc_type: Mapped[str] = mapped_column(String(16))  # delivery_note|invoice
    doc_no: Mapped[str] = mapped_column(String(64))
    doc_date: Mapped[date] = mapped_column(Date)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    matches_document_id: Mapped[str | None] = mapped_column(String(36), nullable=True)  # invoice -> delivery note
    status: Mapped[str] = mapped_column(String(16), default="draft")  # draft|posted|cancelled
    # Cancelled draft only: what its paper said, kept whole. Its live ``doc_no`` then holds a reserved
    # internal key and its link is NULL, so both unique rules cover living documents only.
    cancelled_doc_no: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cancelled_matches_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    replaced_by_id: Mapped[str | None] = mapped_column(String(36), nullable=True)   # the corrected version
    order_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)   # goods of this purchase order
    freight_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    # PRODUCT CORE S2: received line by line; posting needs a check on every line
    review: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    posted_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(nullable=True)

    lines: Mapped[list["SupplierDocumentLine"]] = relationship(lazy="selectin", order_by="SupplierDocumentLine.line_no")
    note_links: Mapped[list["SupplierInvoiceNote"]] = relationship(
        lazy="selectin", foreign_keys="SupplierInvoiceNote.invoice_id", order_by="SupplierInvoiceNote.note_id", viewonly=True)

    @property
    def note_ids(self) -> list[str]:
        """The delivery notes this invoice is for, also of a cancelled draft. Empty = not an invoice of received goods."""
        one = self.matches_document_id or self.cancelled_matches_id
        return [x.note_id for x in self.note_links] or ([one] if one else [])

    __table_args__ = (
        UniqueConstraint("tenant_id", "supplier_id", "doc_type", "doc_no", name="uq_supplier_document"),
        Index("uq_supplier_document_tenant_id", "tenant_id", "id", unique=True),
        # NULL means a standalone purchase; PostgreSQL and SQLite both allow
        # multiple NULLs in a unique index. A non-NULL delivery note is claimable once.
        Index("uq_supplier_document_note_link", "tenant_id", "matches_document_id", unique=True),
    )


class SupplierInvoiceNote(Base):
    """One invoice for several delivery notes: all of them (``matches_document_id`` holds the first).
    An invoice of one note has no rows here. ``active`` is false once the draft was cancelled."""
    __tablename__ = "supplier_invoice_notes"

    invoice_id: Mapped[str] = mapped_column(ForeignKey("supplier_documents.id"), primary_key=True)
    note_id: Mapped[str] = mapped_column(ForeignKey("supplier_documents.id"), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))

    __table_args__ = (Index("uq_supplier_invoice_note", "tenant_id", "note_id", unique=True,
                            postgresql_where=text("active"), sqlite_where=text("active")),)

class ReceivingSource(Base):
    """Private original bytes and immutable reviewed OCR evidence, one source per draft."""
    __tablename__ = "receiving_sources"
    document_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    source_sha256: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    media_type: Mapped[str] = mapped_column(String(32))
    size_bytes: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    evidence_json: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "document_id"], ["supplier_documents.tenant_id", "supplier_documents.id"],
                             name="fk_receiving_source_document_tenant"),
        UniqueConstraint("tenant_id", "source_sha256", name="uq_receiving_source_hash"),
        CheckConstraint("length(source_sha256) = 64 AND length(request_hash) = 64", name="ck_receiving_source_digest"),
        CheckConstraint("size_bytes BETWEEN 1 AND 8388608 AND length(content) = size_bytes", name="ck_receiving_source_size"),
        CheckConstraint("media_type IN ('image/png','image/jpeg','application/pdf')", name="ck_receiving_source_type"),
    )


class SupplierDocumentLine(Base):
    __tablename__ = "supplier_document_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("supplier_documents.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    line_no: Mapped[int] = mapped_column(Integer)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    qty_micro: Mapped[int] = mapped_column(BigInteger)
    net_cents: Mapped[int] = mapped_column(BigInteger)      # line total net of discounts
    vat_rate_bp: Mapped[int] = mapped_column(Integer)
    vat_recoverable: Mapped[bool] = mapped_column(default=True)
    # P1 (#60 product chain): the line as the supplier wrote it; qty_micro = pack_count x pack size
    pack_id: Mapped[int | None] = mapped_column(ForeignKey("item_packs.id", name="fk_doc_line_pack"), nullable=True)
    pack_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # PRODUCT CORE slice 1: the line as the supplier wrote it (shown beside our item in review)
    supplier_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    supplier_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    note_id: Mapped[str | None] = mapped_column(String(36), nullable=True)   # invoice of several notes: whose goods
    __table_args__ = (CheckConstraint("(pack_id IS NULL AND pack_count IS NULL) OR (pack_id IS NOT NULL AND pack_count IS NOT NULL AND pack_count > 0)",
                                      name="ck_doc_line_pack_pair"),)


class ItemPack(Base):
    """One way a stock item is bought (P1, #60 product chain): a named pack of ``qty_micro`` base
    units, optionally with its barcode and the supplier's own code. The size never changes once
    created (a different size is a new pack), so a document line that used it stays true."""

    __tablename__ = "item_packs"
    __table_args__ = (
        CheckConstraint("qty_micro > 0", name="ck_item_pack_qty_positive"),
        CheckConstraint("supplier_sku IS NULL OR supplier_id IS NOT NULL", name="ck_item_pack_sku_needs_supplier"),
        UniqueConstraint("tenant_id", "barcode", name="uq_item_pack_barcode"),
        UniqueConstraint("tenant_id", "supplier_id", "supplier_sku", name="uq_item_pack_supplier_sku"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    name: Mapped[str] = mapped_column(String(60))
    qty_micro: Mapped[int] = mapped_column(BigInteger)
    barcode: Mapped[str | None] = mapped_column(String(32), nullable=True)
    supplier_id: Mapped[int | None] = mapped_column(ForeignKey("suppliers.id"), nullable=True)
    supplier_sku: Mapped[str | None] = mapped_column(String(64), nullable=True)
    active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ReceivingCheck(Base):
    """One receiving check of one document line (PRODUCT CORE S2). Append-only: the newest row of a
    line counts, older rows are the history. The paper line is never changed."""

    __tablename__ = "receiving_checks"
    __table_args__ = (
        CheckConstraint("status IN ('ok', 'short', 'damaged', 'extra')", name="ck_receiving_check_status"),
        CheckConstraint("received_qty_micro >= 0 AND received_net_cents >= 0", name="ck_receiving_check_nonneg"),
        CheckConstraint("received_qty_micro > 0 OR received_net_cents = 0", name="ck_receiving_check_nothing_free"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("supplier_documents.id"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(8))
    received_qty_micro: Mapped[int] = mapped_column(BigInteger)
    received_net_cents: Mapped[int] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(String(200), nullable=True)
    checked_by: Mapped[str] = mapped_column(String(64))
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SupplierItemName(Base):
    """What one supplier calls one of our items (PRODUCT CORE slice 1). Stored ONLY when a person
    confirms it; a suggestion never lands here. ``name_key`` is the normalised spelling."""

    __tablename__ = "supplier_item_names"
    __table_args__ = (
        CheckConstraint("length(name_key) > 0", name="ck_supplier_name_key_nonempty"),
        UniqueConstraint("tenant_id", "supplier_id", "name_key", name="uq_supplier_item_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    name_key: Mapped[str] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(200))
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    pack_id: Mapped[int | None] = mapped_column(ForeignKey("item_packs.id"), nullable=True)
    confirmed_by: Mapped[str] = mapped_column(String(64))
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    changed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SupplierReturn(Base):
    """Goods sent back to the supplier against a posted receipt document (button audit G8).

    Append-only. The return note number is kept (it was accepted and dropped before) and is
    the idempotency key: the same number, document and item again is the same return, so a
    double click or a retry after a lost answer takes the goods off the stock only once."""

    __tablename__ = "supplier_returns"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("supplier_documents.id"), index=True)
    return_no: Mapped[str] = mapped_column(String(64))
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    qty_micro: Mapped[int] = mapped_column(BigInteger)       # positive: how much went back
    value_cents: Mapped[int] = mapped_column(BigInteger)     # positive: stock value that left
    ref_line: Mapped[int] = mapped_column(Integer)           # the stock movement's ref_line
    business_date: Mapped[date] = mapped_column(Date)
    returned_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "document_id", "return_no", "item_id",
                                       name="uq_supplier_return"),)


class SupplierCredit(Base):
    """A supplier's credit note (supplier_credits.py). Never rewritten: a wrong one is taken back and stays readable."""
    __tablename__ = "supplier_credits"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    credit_no: Mapped[str] = mapped_column(String(64))
    credit_date: Mapped[date] = mapped_column(Date)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    cancelled_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(nullable=True)
    lines: Mapped[list["SupplierCreditLine"]] = relationship(lazy="selectin", order_by="SupplierCreditLine.line_no")

    __table_args__ = (Index("uq_supplier_credit_no", "tenant_id", "supplier_id", "credit_no", unique=True,
                            postgresql_where=text("cancelled_at IS NULL"), sqlite_where=text("cancelled_at IS NULL")),)


class SupplierCreditLine(Base):
    """One thing the credit note settles: ``source`` is return:<id>, claim:<document>:<line> or
    discount:<document>:<item>:<n> (a price put down after the invoice)."""
    __tablename__ = "supplier_credit_lines"

    credit_id: Mapped[int] = mapped_column(ForeignKey("supplier_credits.id"), primary_key=True)
    line_no: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    source: Mapped[str] = mapped_column(String(64))
    document_id: Mapped[str] = mapped_column(ForeignKey("supplier_documents.id"))
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    qty_micro: Mapped[int] = mapped_column(BigInteger)
    owed_cents: Mapped[int] = mapped_column(BigInteger)                      # at the price it was bought for
    stock_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)   # what a return took off the stock, a discount off the cost
    net_cents: Mapped[int] = mapped_column(BigInteger)                       # what the supplier credited
    active: Mapped[bool] = mapped_column(default=True, server_default=text("true"))

    __table_args__ = (CheckConstraint("net_cents > 0", name="ck_supplier_credit_amount"),
                      Index("uq_supplier_credit_source", "tenant_id", "source", unique=True,
                            postgresql_where=text("active"), sqlite_where=text("active")))

class StockOpeningIntent(Base):
    """Immutable reviewed opening balance proposal; a decision is separate."""
    __tablename__ = "stock_opening_intents"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    as_of: Mapped[datetime] = mapped_column(UTCDateTime())
    source: Mapped[str] = mapped_column(String(300))
    lines_json: Mapped[str] = mapped_column(Text)
    total_cents: Mapped[int] = mapped_column(BigInteger)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    __table_args__ = (UniqueConstraint("tenant_id", "request_key", name="uq_stock_opening_request"),
                      UniqueConstraint("tenant_id", "id", "warehouse_id", name="uq_stock_opening_identity"),
                      ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["warehouses.tenant_id", "warehouses.id"], name="fk_stock_opening_warehouse_tenant"),
                      CheckConstraint("total_cents >= 0 AND length(request_hash)=64", name="ck_stock_opening_value"))


class StockOpeningDecision(Base):
    """Append-only posted/cancelled decision; exactly one opening per warehouse."""
    __tablename__ = "stock_opening_decisions"
    intent_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    state: Mapped[str] = mapped_column(String(12))
    decided_by: Mapped[str] = mapped_column(String(64))
    decided_at: Mapped[datetime] = mapped_column(UTCDateTime())
    __table_args__ = (ForeignKeyConstraint(["tenant_id", "intent_id", "warehouse_id"],
                        ["stock_opening_intents.tenant_id", "stock_opening_intents.id", "stock_opening_intents.warehouse_id"],
                        name="fk_stock_opening_intent_identity"),
                      CheckConstraint("state IN ('posted','cancelled')", name="ck_stock_opening_decision"),
                      Index("uq_stock_opening_posted_warehouse", "tenant_id", "warehouse_id", unique=True,
                            postgresql_where=text("state='posted'"), sqlite_where=text("state='posted'")))


class StockTransferIntent(Base):
    """Durably prepared, not posted. An exact reviewed transfer may be retried after a browser restart."""
    __tablename__ = "stock_transfer_intents"
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    request_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    request_hash: Mapped[str] = mapped_column(String(64))
    preview_hash: Mapped[str] = mapped_column(String(64))
    plan_json: Mapped[str] = mapped_column(Text)
    preview_json: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("length(request_hash)=64 AND length(preview_hash)=64",name="ck_transfer_intent_hash"),
    )


class StockTransferBatch(Base):
    """One explicitly confirmed, ordered batch of existing paired transfers."""
    __tablename__ = "stock_transfer_batches"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),index=True)
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    preview_hash: Mapped[str] = mapped_column(String(64))
    evidence_json: Mapped[str] = mapped_column(Text)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint("tenant_id","request_key",name="uq_stock_transfer_batch_request"),
        CheckConstraint("length(request_hash)=64 AND length(preview_hash)=64",name="ck_transfer_batch_hash"),
    )


class StockBalance(Base):
    __tablename__ = "stock_balances"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), primary_key=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), primary_key=True)
    qty_micro: Mapped[int] = mapped_column(BigInteger, default=0)
    value_cents: Mapped[int] = mapped_column(BigInteger, default=0)
    last_unit_cost_micro: Mapped[int] = mapped_column(BigInteger, default=0)  # cents per base unit * 1e6


class StockLevel(Base):
    """When goods are ordered (below ``min``) and up to how much (``target``, or the minimum), per warehouse.
    Advice only (stock_order.py): no money, no stock."""

    __tablename__ = "stock_levels"
    __table_args__ = (
        CheckConstraint("min_qty_micro IS NULL OR min_qty_micro > 0", name="ck_stock_level_min_positive"),
        CheckConstraint("target_qty_micro IS NULL OR (min_qty_micro IS NOT NULL AND target_qty_micro >= min_qty_micro)",
                        name="ck_stock_level_target"),
    )

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), primary_key=True, autoincrement=False)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"), primary_key=True, autoincrement=False)
    min_qty_micro: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    target_qty_micro: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    changed_by: Mapped[str] = mapped_column(String(64))
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PurchaseOrder(Base):
    """What was ordered from a supplier for one warehouse (stock_order.py). No money, no stock: what arrived is
    counted from the posted papers with this ``order_id``. ``closed``: a person said nothing more comes."""

    __tablename__ = "purchase_orders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    closed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    lines: Mapped[list["PurchaseOrderLine"]] = relationship(lazy="selectin", order_by="PurchaseOrderLine.line_no")


class PurchaseOrderLine(Base):
    __tablename__ = "purchase_order_lines"
    __table_args__ = (
        CheckConstraint("qty_micro > 0", name="ck_purchase_order_qty_positive"),
        CheckConstraint("(pack_id IS NULL) = (pack_count IS NULL)", name="ck_purchase_order_pack_pair"),
    )

    order_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"), primary_key=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), primary_key=True, autoincrement=False)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    qty_micro: Mapped[int] = mapped_column(BigInteger)
    pack_id: Mapped[int | None] = mapped_column(ForeignKey("item_packs.id"), nullable=True)
    pack_count: Mapped[int | None] = mapped_column(Integer, nullable=True)


class FormAnswer(Base):
    """What the server answered to one press in the office (form_once.py). Written with the work; the person's own answers older than two days go when they next save."""

    __tablename__ = "form_answers"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    staff_id: Mapped[str] = mapped_column(String(64))
    asked: Mapped[str] = mapped_column(String(64))                   # sha256 of method, address and body
    status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    answer: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class StockMovement(Base):
    """Append-only. kind: receipt | supplier_return | sale_consumption |
    production_consumption | production_output | invoice_adjustment |
    cogs_adjustment (qty 0, value moved to COGS) | refund_restock | transfer_out |
    transfer_in | write_off | count_gain | count_loss (#60 S1: expense, not COGS) |
    event_use (goods of a catering event, and what came back; neither a sale nor a loss)."""

    __tablename__ = "stock_movements"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    kind: Mapped[str] = mapped_column(String(24))
    qty_micro: Mapped[int] = mapped_column(BigInteger)       # signed
    value_cents: Mapped[int] = mapped_column(BigInteger)     # signed, stock value change
    cogs_cents: Mapped[int] = mapped_column(BigInteger, default=0)  # cost recognized as COGS by this movement
    ref_type: Mapped[str] = mapped_column(String(24))
    ref_id: Mapped[str] = mapped_column(String(64))
    ref_line: Mapped[int] = mapped_column(Integer, default=0)
    negative_stock: Mapped[bool] = mapped_column(default=False)
    business_date: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "kind", "ref_type", "ref_id", "ref_line", "item_id",
                                       name="uq_stock_movement_ref"),)


class PriceVariance(Base):
    """Late invoice price difference whose destination could not be proven (owner gate 18.12).

    When a matched invoice changes the cost of goods that already left the receiving warehouse,
    ``_post_invoice`` follows them (transfer, production, sale). The part it cannot follow with
    certainty (mixed stock, several destinations, a supplier return, unexplained quantity) is NOT
    named COGS and NOT added to stock: it is kept here as an open variance for a finance decision.
    Append-only; ``seq`` is the posting order inside the invoice."""

    __tablename__ = "price_variances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("supplier_documents.id"), index=True)   # the invoice
    credit_id: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))    # 0 = the invoice itself, else a later discount
    seq: Mapped[int] = mapped_column(Integer)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))           # invoiced item
    at_item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))        # where the trail stopped
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    amount_cents: Mapped[int] = mapped_column(BigInteger)                  # signed
    reason: Mapped[str] = mapped_column(String(32))
    business_date: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "document_id", "credit_id", "seq", name="uq_price_variance_seq"),)


class LateCostShare(Base):
    """#198 (PRIME 19.12): the part of a late invoice's difference that went to COGS, per sale line.

    ``_post_invoice`` books the difference of units already sold as COGS. When such a sale line is later
    refunded back into stock (#48 "restock"), the units come back at the cost they left with - and their
    share of the late difference must come back with them, not stay in COGS. Rows with ``refund_id`` = ""
    are written by the invoice (units of the invoiced inflow the sale line still held, and how many other
    units it took, so a mixed sale only gives back what is certainly ours); rows with a ``refund_id`` are
    what each refund brought back (negative qty/amount). Append-only: corrections are new rows."""

    __tablename__ = "late_cost_shares"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("supplier_documents.id"), index=True)   # the invoice
    credit_id: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))    # 0 = the invoice itself, else a later discount
    refund_id: Mapped[str] = mapped_column(String(36), default="")         # "" = written by the invoice
    sale_id: Mapped[str] = mapped_column(String(36), index=True)
    sale_ref_line: Mapped[int] = mapped_column(Integer)                    # the sale_consumption ref_line
    part: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))    # which posting of the invoice (F146)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    qty_micro: Mapped[int] = mapped_column(BigInteger)                     # ours sold (+) / refunded (-)
    others_micro: Mapped[int] = mapped_column(BigInteger, default=0)       # other units the line took
    amount_cents: Mapped[int] = mapped_column(BigInteger)                  # COGS share (+/-) / back (opposite)
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "document_id", "credit_id", "refund_id", "sale_id", "sale_ref_line", "part",
                                       name="uq_late_cost_share"),)


class SaleConsumptionPlan(Base):
    """#69 part 2 (V03): what ONE sale takes from stock, fixed when the sale is made.

    One row per stock movement the sale will cause: the item, the quantity, the warehouse and,
    for a recipe offer, the recipe id and version that were valid at the sale. A later recipe,
    stock mode, variant or warehouse change does not change an already made sale. Append-only."""

    __tablename__ = "sale_consumption_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    sale_id: Mapped[str] = mapped_column(ForeignKey("sales.id"), index=True)
    ref_line: Mapped[int] = mapped_column(Integer)          # canonical sale component ref (compact or extended)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    qty_micro: Mapped[int] = mapped_column(BigInteger)       # > 0, taken out
    recipe_id: Mapped[int | None] = mapped_column(ForeignKey("recipes.id"), nullable=True)
    recipe_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "sale_id", "ref_line", "item_id", name="uq_sale_consumption_plan"),
                      CheckConstraint("qty_micro > 0", name="ck_sale_consumption_plan_qty"))


class ProductStockSetting(Base):
    """F107: what a sale of the offer took from stock, and since when (one row per change, append-only).

    A till's sale can arrive days after it was made; it takes what was linked THEN. Rows are in the order the
    changes were made (``id``). An offer that was there when the history began has a first row of that moment:
    how it was before is not known. A newer offer's first change also writes how it was until then
    (``since`` = 1970). No rows = never changed."""

    __tablename__ = "product_stock_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), index=True)
    mode: Mapped[str] = mapped_column(String(8))
    item_id: Mapped[int | None] = mapped_column(ForeignKey("items.id"), nullable=True)
    since: Mapped[datetime]


class SalesWarehouseSetting(Base):
    """F107: the warehouse the sales of a place took stock from, and since when. As ``ProductStockSetting``."""

    __tablename__ = "sales_warehouse_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    warehouse_id: Mapped[int | None] = mapped_column(ForeignKey("warehouses.id"), nullable=True)
    since: Mapped[datetime]


class Recipe(Base):
    """Versioned recipe of a menu offer; ingredients per ONE portion."""

    __tablename__ = "recipes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), nullable=True)
    output_item_id: Mapped[int | None] = mapped_column(ForeignKey("items.id"), nullable=True)  # batch recipes
    version: Mapped[int] = mapped_column(Integer)
    valid_from: Mapped[date] = mapped_column(Date)
    yield_micro: Mapped[int] = mapped_column(BigInteger, default=QTY_SCALE)  # output per batch of lines
    created_at: Mapped[datetime]

    lines: Mapped[list["RecipeLine"]] = relationship(lazy="selectin", order_by="RecipeLine.id")


class RecipeLine(Base):
    __tablename__ = "recipe_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipes.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    qty_micro: Mapped[int] = mapped_column(BigInteger)      # what is taken from stock, the loss included
    loss_bp: Mapped[int | None] = mapped_column(Integer, nullable=True)     # the share of it that is thrown away


class DishCard(Base):
    """How a dish (or a batch product) is made (``dishes.py``). What goes into it is its recipe."""

    __tablename__ = "dish_cards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    product_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"), nullable=True)
    output_item_id: Mapped[int | None] = mapped_column(ForeignKey("items.id"), nullable=True)
    version: Mapped[int] = mapped_column(Integer)
    minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    steps: Mapped[str] = mapped_column(Text)                   # one line is one step
    updated_by: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime())

    __table_args__ = (UniqueConstraint("tenant_id", "id", name="uq_dish_card_scope"),
                      UniqueConstraint("tenant_id", "product_id", name="uq_dish_card_product"),
                      UniqueConstraint("tenant_id", "output_item_id", name="uq_dish_card_item"),
                      CheckConstraint("(product_id IS NULL) <> (output_item_id IS NULL)", name="ck_dish_card_one_dish"))


class DishPicture(Base):
    """A picture of a dish. The picture itself never changes; only its place among the others does."""

    __tablename__ = "dish_pictures"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    card_id: Mapped[int] = mapped_column(Integer)
    position: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64))
    width: Mapped[int] = mapped_column(Integer)
    height: Mapped[int] = mapped_column(Integer)
    content: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    thumb: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())

    __table_args__ = (ForeignKeyConstraint(["tenant_id", "card_id"], ["dish_cards.tenant_id", "dish_cards.id"], name="fk_dish_picture_card"),
                      UniqueConstraint("tenant_id", "card_id", "sha256", name="uq_dish_picture_once"),
                      CheckConstraint("length(content) BETWEEN 1 AND 1500000 AND length(thumb) BETWEEN 1 AND 100000",
                                      name="ck_dish_picture_size"))


class ProductionBatch(Base):
    __tablename__ = "production_batches"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    recipe_id: Mapped[int] = mapped_column(ForeignKey("recipes.id"))
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    output_item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    output_qty_micro: Mapped[int] = mapped_column(BigInteger)
    cost_cents: Mapped[int] = mapped_column(BigInteger)
    idempotency_key: Mapped[str] = mapped_column(String(128))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "idempotency_key", name="uq_batch_idempotency"),)


class StockWriteOff(Base):
    """Goods taken off the stock without a sale (spoiled, damaged, expired, staff, sample, other).
    The lines are the ``write_off`` stock movements (ref_id = id); the value is an expense, not COGS.
    (tenant, Idempotency-Key) is unique: a retry answers with the first document."""

    __tablename__ = "stock_write_offs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    reason: Mapped[str] = mapped_column(String(16))
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    value_cents: Mapped[int] = mapped_column(BigInteger)        # positive: stock value that left
    idempotency_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    business_date: Mapped[date] = mapped_column(Date)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "idempotency_key", name="uq_write_off_idempotency"),)


class StockCount(Base):
    """Stocktake (inventuur) of one warehouse: draft -> posted | cancelled. ``as_you_go``: every item is compared
    with the book at the moment it was counted (``StockCountLine.counted_at``); otherwise all at ``as_of``."""

    __tablename__ = "stock_counts"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    warehouse_id: Mapped[int] = mapped_column(ForeignKey("warehouses.id"))
    status: Mapped[str] = mapped_column(String(10))
    as_of: Mapped[datetime]
    as_you_go: Mapped[bool] = mapped_column(default=False, server_default=false())
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    gain_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    loss_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    posted_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    posted_at: Mapped[datetime | None] = mapped_column(nullable=True)

    __table_args__ = (Index("ix_stock_counts_warehouse_status", "tenant_id", "warehouse_id", "status"),)


class StockCountLine(Base):
    """One item of a count. ``counted_qty_micro`` None = not counted (changes nothing). The book
    quantity at the moment it was counted, the adjustment and its value are kept when the count is posted."""

    __tablename__ = "stock_count_lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    count_id: Mapped[str] = mapped_column(ForeignKey("stock_counts.id"), index=True)
    item_id: Mapped[int] = mapped_column(ForeignKey("items.id"))
    counted_qty_micro: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    counted_at: Mapped[datetime | None] = mapped_column(nullable=True)
    confirm_zero: Mapped[bool] = mapped_column(default=False, server_default=false())
    book_qty_micro: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    adjustment_qty_micro: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    adjustment_value_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)

    __table_args__ = (UniqueConstraint("count_id", "item_id", name="uq_stock_count_line"),)


# ------------------------------------------------------------ identity (RFC-0002)
# Secrets are never stored in clear: PINs/passwords as argon2id hashes, device
# and session tokens as SHA-256 of 256-bit random values, TOTP secrets
# encrypted (AES-GCM) with the server key.


class Staff(Base):
    __tablename__ = "staff"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    display_name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column(default=True)
    pin_hash: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # #81 blind index: "<key id>:" + HMAC-SHA256(server pepper, tenant | PIN).
    # Lets the server find the ONE staff member a PIN belongs to without
    # trying every Argon2 hash; unique per tenant (the database enforces it).
    # NULL = legacy PIN set before #81 (or deactivated): PIN-only login cannot find it.
    pin_index: Mapped[str | None] = mapped_column(String(80), nullable=True)
    failed_pin_attempts: Mapped[int] = mapped_column(Integer, default=0)
    pin_locked_until: Mapped[datetime | None] = mapped_column(nullable=True)
    # Shared strong login credentials; portal credentials never authorize Office.
    login: Mapped[str | None] = mapped_column(String(64), nullable=True)
    credential_kind: Mapped[str] = mapped_column(String(8), default="admin", server_default="admin")
    password_hash: Mapped[str | None] = mapped_column(String(200), nullable=True)
    totp_secret_enc: Mapped[str | None] = mapped_column(String(200), nullable=True)
    totp_last_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    failed_login_attempts: Mapped[int] = mapped_column(Integer, default=0)
    login_locked_until: Mapped[datetime | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime]

    # An ended role (F112) is nobody's right: it is left out here, in the one place every check reads from.
    roles: Mapped[list["StaffRole"]] = relationship(
        primaryjoin="and_(Staff.id == StaffRole.staff_id, StaffRole.role != 'ended')", order_by="StaffRole.id",
        lazy="selectin", cascade="all, delete-orphan")
    register_grants: Mapped[list["StaffRegisterGrant"]] = relationship(lazy="selectin",
                                                                       cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("tenant_id", "display_name", name="uq_staff_name"),
        UniqueConstraint("tenant_id", "login", name="uq_staff_login"),
        UniqueConstraint("tenant_id", "pin_index", name="uq_staff_pin_index"),
        Index("uq_staff_tenant_id", "tenant_id", "id", unique=True),
    )


class StaffRegisterGrant(Base):
    """#81: the registers (tills) a staff member may work on, set in OFFICE.

    No rows = the staff member works on every register of the locations where
    they hold a role (pre-#81 behaviour). One or more rows = ONLY those
    registers. The device decides the register; the grant decides whether
    this person may log in on it. Checked at login and on every request."""

    __tablename__ = "staff_register_grants"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    staff_id: Mapped[str] = mapped_column(ForeignKey("staff.id"), index=True)
    register_id: Mapped[int] = mapped_column(ForeignKey("registers.id"))
    created_by: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("staff_id", "register_id", name="uq_staff_register_grant"),)


class StaffRole(Base):
    """Role of a staff member, either tenant-wide (location NULL) or for one location.

    The application may not delete rows here (A1): a role taken away becomes ``ended`` without a place,
    and the next role given reuses the row. Who had what and when is in the audit log."""

    __tablename__ = "staff_roles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    staff_id: Mapped[str] = mapped_column(ForeignKey("staff.id"), index=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"))
    role: Mapped[str] = mapped_column(String(16))  # cashier|waiter|kitchen|manager|owner
    location_id: Mapped[int | None] = mapped_column(ForeignKey("locations.id"), nullable=True)

    __table_args__ = (UniqueConstraint("staff_id", "role", "location_id", name="uq_staff_role"),)


class Device(Base):
    """An enrolled till/tablet. Bound to one tenant + location (+ register)."""

    __tablename__ = "devices"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    register_id: Mapped[int | None] = mapped_column(ForeignKey("registers.id"), nullable=True)
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    enrolled_by: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime]
    last_seen_at: Mapped[datetime | None] = mapped_column(nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(nullable=True)
    failed_pin_attempts: Mapped[int] = mapped_column(Integer, default=0)
    pin_locked_until: Mapped[datetime | None] = mapped_column(nullable=True)
    # A till with its own database: when it last said that its products and prices are the centre's.
    goods_at: Mapped[datetime | None] = mapped_column(nullable=True)


    __table_args__ = (
        Index("uq_devices_tenant_location_id", "tenant_id", "location_id", "id", unique=True),
    )


class EnrollmentCode(Base):
    __tablename__ = "enrollment_codes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"))
    register_id: Mapped[int | None] = mapped_column(ForeignKey("registers.id"), nullable=True)
    device_name: Mapped[str] = mapped_column(String(100))
    created_by: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None] = mapped_column(nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(36), nullable=True)


class AuthSession(Base):
    """Server-side session: looked up on EVERY request, revocable at once."""

    __tablename__ = "auth_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    staff_id: Mapped[str] = mapped_column(ForeignKey("staff.id"), index=True)
    device_id: Mapped[str | None] = mapped_column(ForeignKey("devices.id"), nullable=True, index=True)
    kind: Mapped[str] = mapped_column(String(8))  # till (PIN on device) | admin (password + TOTP)
    mfa: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime]
    last_seen_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    revoked_at: Mapped[datetime | None] = mapped_column(nullable=True)


class Approval(Base):
    """Single-use manager step-up approval bound to ONE request (hash)."""

    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    action: Mapped[str] = mapped_column(String(32))
    request_hash: Mapped[str] = mapped_column(String(64))
    approver_id: Mapped[str] = mapped_column(ForeignKey("staff.id"))
    approver_role: Mapped[str] = mapped_column(String(16))
    requested_by: Mapped[str] = mapped_column(ForeignKey("staff.id"))
    session_id: Mapped[str] = mapped_column(String(36))
    device_id: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None] = mapped_column(nullable=True)


class AuthEvent(Base):
    """Append-only audit of authentication and authorization decisions."""

    __tablename__ = "auth_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str | None] = mapped_column(ForeignKey("tenants.id"), nullable=True, index=True)
    at: Mapped[datetime]
    event: Mapped[str] = mapped_column(String(48))
    outcome: Mapped[str] = mapped_column(String(16))  # ok|fail|locked|denied
    staff_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    device_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    session_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)     # whole, see auth.whole_detail


class DeviceJournalEntry(Base):
    """Append-only, hash-chained journal of money operations per stream
    (ADR-0012 §3). Today a stream is one register on the central server
    (``register:<id>``); on an offline edge node it is the device. The entry
    stores a hash of a canonical summary of the business record, so a later
    change to the sale/refund, a deleted entry or an edited hash is detected
    by ``journal.verify``. Sync (push/ack) is a later stage (O1b)."""

    __tablename__ = "device_journal"

    id: Mapped[str] = mapped_column(String(26), primary_key=True)  # ULID
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    stream_id: Mapped[str] = mapped_column(String(64))
    seq: Mapped[int] = mapped_column(Integer)
    entry_type: Mapped[str] = mapped_column(String(32))      # sale | refund | drawer_open | cash_move | drawer_close
    entity_id: Mapped[str] = mapped_column(String(36))
    summary_hash: Mapped[str] = mapped_column(String(64))
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (UniqueConstraint("tenant_id", "stream_id", "seq", name="uq_journal_stream_seq"),)


class SyncOutbox(Base):
    """EDGE side: one row per journal entry to push to the central server,
    written in the same transaction as the sale (ADR-0012 §7). The payload is
    portable (register code, SKUs) because local ids differ from central ids.
    Rows are never deleted before the central server acknowledged them."""

    __tablename__ = "sync_outbox"

    entry_id: Mapped[str] = mapped_column(String(26), primary_key=True)   # = device_journal.id
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    device_id: Mapped[str] = mapped_column(String(64))
    seq: Mapped[int] = mapped_column(Integer)
    entry_type: Mapped[str] = mapped_column(String(32))
    payload: Mapped[str] = mapped_column(Text)                              # canonical JSON
    payload_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16), default="pending")      # pending|acked|quarantined|rejected
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    next_attempt_at: Mapped[datetime | None] = mapped_column(nullable=True)
    last_error: Mapped[str | None] = mapped_column(String(300), nullable=True)
    server_result: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_at: Mapped[datetime]
    acked_at: Mapped[datetime | None] = mapped_column(nullable=True)
    group_proof_status: Mapped[str | None] = mapped_column(String(16), nullable=True)
    group_proof_next_at: Mapped[datetime | None] = mapped_column(nullable=True)

    __table_args__ = (UniqueConstraint("tenant_id", "device_id", "seq", name="uq_sync_outbox_seq"),
                      Index("ix_sync_outbox_group_proof", "tenant_id", "device_id", "group_proof_status", "entry_type", "seq"))


class DeviceCursor(Base):
    """CENTRAL side: how far a device's journal has been ingested."""

    __tablename__ = "device_cursors"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_seq: Mapped[int] = mapped_column(Integer, default=0)
    last_hash: Mapped[str] = mapped_column(String(64))
    updated_at: Mapped[datetime]


class DeviceInbox(Base):
    """CENTRAL side: every ingested device journal entry exactly once
    (unique device+seq). ``quarantined`` = received and acknowledged but NOT
    applied; a manager retries or dismisses it (never silently dropped)."""

    __tablename__ = "device_inbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    device_id: Mapped[str] = mapped_column(String(64))
    seq: Mapped[int] = mapped_column(Integer)
    entry_id: Mapped[str] = mapped_column(String(26))
    entry_type: Mapped[str] = mapped_column(String(32))
    entry_hash: Mapped[str] = mapped_column(String(64))
    payload: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(16))      # accepted | quarantined | resolved | dismissed
    reason: Mapped[str | None] = mapped_column(String(300), nullable=True)
    sale_id: Mapped[str | None] = mapped_column(String(36), nullable=True)  # created document: sale or refund (O3)
    entry_at: Mapped[datetime | None] = mapped_column(nullable=True)   # the till's own time of the entry (#81 O2b)
    received_at: Mapped[datetime]
    resolved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(String(300), nullable=True)

    __table_args__ = (UniqueConstraint("tenant_id", "device_id", "seq", name="uq_device_inbox_seq"),
                      UniqueConstraint("tenant_id", "entry_id", name="uq_device_inbox_entry"))


class PermissionSnapshot(Base):
    """#81 O2b: who may work on one till, one row per version (``authority.py``).
    CENTRAL: every version it issued (signed when sent, ``signature`` NULL).
    EDGE: the versions this till received, with the centre's signature."""

    __tablename__ = "permission_snapshots"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    device_id: Mapped[str] = mapped_column(String(64))
    issued_at: Mapped[datetime]
    body: Mapped[str] = mapped_column(Text)
    signature: Mapped[str | None] = mapped_column(String(100), nullable=True)

    __table_args__ = (Index("ix_permission_snapshots_device", "tenant_id", "device_id", "version"),)


class PosSettings(Base):
    """CENTRAL: per-tenant POS settings a manager edits in the settings screen.
    offline_limit_hours: how long a till may sell without contact with the
    central server (owner decision 2026-11-25: at most 72 h)."""

    __tablename__ = "pos_settings"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    offline_limit_hours: Mapped[int] = mapped_column(Integer, default=72)
    # Highest amount a cashier may type for an open-price product ("vaba summa").
    open_price_max_cents: Mapped[int] = mapped_column(BigInteger, default=20000, server_default="20000")
    # Highest line discount (%) a waiter/cashier gives alone; above it a different manager approves.
    discount_free_pct: Mapped[int] = mapped_column(Integer, default=10, server_default="10")
    # #48: a cashier refunds cash/transfer sales alone up to this sum per original sale
    # (cumulative); above it a manager approves. 0 = every refund needs a manager.
    refund_free_cents: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    # ... and one staff member at most this much without a manager in any rolling 24 h
    # (a new shift does not reset it). Both above 0 = manager-less refunds are possible.
    refund_free_staff_cents_24h: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    updated_at: Mapped[datetime]
    updated_by: Mapped[str] = mapped_column(String(64))


class EdgeSyncState(Base):
    """EDGE: the till's own record of its last successful contact with the
    central server and the limit the server gave it. ``max_seen_at`` is the
    latest local time the till has used; a clock set back behind it blocks
    selling (the limit cannot be dodged by changing the clock)."""

    __tablename__ = "edge_sync_state"

    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), primary_key=True)
    device_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_contact_at: Mapped[datetime]
    max_seen_at: Mapped[datetime]
    offline_limit_hours: Mapped[int] = mapped_column(Integer)


class DayClosure(Base):
    """Z report: one place, one business day, closed once (append-only).

    The figures are frozen as canonical JSON with its SHA-256; reconciliation
    rule R15 recomputes them from the immutable sales, refunds and drawers.
    """
    __tablename__ = "day_closures"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(ForeignKey("locations.id"), index=True)
    business_date: Mapped[date] = mapped_column(Date)
    z_no: Mapped[int] = mapped_column(Integer)                 # per place: Z1, Z2, ...
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    report_json: Mapped[str] = mapped_column(Text)
    report_hash: Mapped[str] = mapped_column(String(64))

    __table_args__ = (
        UniqueConstraint("tenant_id", "location_id", "business_date", name="uq_day_closure_day"),
        UniqueConstraint("tenant_id", "location_id", "z_no", name="uq_day_closure_no"),
    )


# PEOPLE management cost data; not a legal payroll ledger or payment instruction.
class PeoplePayTerm(Base):
    """Effective-dated immutable gross terms. Global monthly pool, optional hourly job/place override."""
    __tablename__ = "people_pay_terms"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    staff_id: Mapped[str] = mapped_column(String(36))
    location_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    position: Mapped[str] = mapped_column(String(100))
    scope_key: Mapped[str] = mapped_column(String(180))
    effective_at: Mapped[datetime]
    kind: Mapped[str] = mapped_column(String(8))
    gross_cents: Mapped[int] = mapped_column(BigInteger)
    employer_cost_bp: Mapped[int | None] = mapped_column(Integer, nullable=True)
    monthly_paid_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "staff_id"], ["staff.tenant_id", "staff.id"]),
        ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        UniqueConstraint("tenant_id", "staff_id", "scope_key", "effective_at", name="uq_people_term_effective"),
        UniqueConstraint("tenant_id", "staff_id", "id", name="uq_people_term_staff_id"),
        UniqueConstraint("tenant_id", "request_key", name="uq_people_term_request"),
        CheckConstraint("gross_cents >= 0 AND (employer_cost_bp IS NULL OR employer_cost_bp >= 10000)",
                        name="ck_people_term_amount"),
        CheckConstraint("(kind = 'monthly' AND location_id IS NULL AND scope_key = '*' AND monthly_paid_minutes IS NOT NULL AND monthly_paid_minutes > 0) OR "
                        "(kind = 'hourly' AND monthly_paid_minutes IS NULL)", name="ck_people_term_kind"),
    )


class PeopleWorkRevision(Base):
    """Each plan/attendance revision is an immutable observation or correction."""
    __tablename__ = "people_work_revisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    staff_id: Mapped[str] = mapped_column(String(36))
    location_id: Mapped[int] = mapped_column(Integer)
    position: Mapped[str] = mapped_column(String(100))
    series_id: Mapped[str] = mapped_column(String(36))
    revision: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(10))  # plan or attendance
    status: Mapped[str] = mapped_column(String(10))  # draft, approved, cancelled
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime | None] = mapped_column(nullable=True)
    unpaid_breaks_json: Mapped[str] = mapped_column(Text)  # all break observations, paid flag preserved
    correction_note: Mapped[str] = mapped_column(String(300))
    pay_term_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "staff_id"], ["staff.tenant_id", "staff.id"]),
        ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        ForeignKeyConstraint(["tenant_id", "staff_id", "pay_term_id"],
                             ["people_pay_terms.tenant_id", "people_pay_terms.staff_id", "people_pay_terms.id"]),
        UniqueConstraint("tenant_id", "series_id", "revision", name="uq_people_work_revision"),
        Index("uq_people_work_staff_id", "tenant_id", "staff_id", "id", unique=True),
        UniqueConstraint("tenant_id", "request_key", name="uq_people_work_request"),
        Index("ix_people_work_staff", "tenant_id", "staff_id", "kind", "starts_at"),
        CheckConstraint("revision >= 1 AND kind IN ('plan','attendance') AND status IN ('draft','approved','cancelled')",
                        name="ck_people_work_state"),
        CheckConstraint("ends_at IS NULL OR ends_at > starts_at", name="ck_people_work_duration"),
        CheckConstraint("(kind <> 'plan' AND status <> 'approved') OR ends_at IS NOT NULL",
                        name="ck_people_work_closed"),
    )


class PeopleWorkShareRevision(Base):
    """What one shift was for, as somebody said it (#415 W1). The shift stays the only source of time and pay."""
    __tablename__ = "people_work_share_revisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    series_id: Mapped[str] = mapped_column(String(36))
    revision: Mapped[int] = mapped_column(Integer)
    staff_id: Mapped[str] = mapped_column(String(36))
    work_revision_id: Mapped[str] = mapped_column(String(36))          # the working time that was looked at
    note: Mapped[str] = mapped_column(String(300))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "staff_id", "work_revision_id"],
                             ["people_work_revisions.tenant_id", "people_work_revisions.staff_id", "people_work_revisions.id"]),
        UniqueConstraint("tenant_id", "id", name="uq_people_work_share_id"),
        UniqueConstraint("tenant_id", "series_id", "revision", name="uq_people_work_share_revision"),
        UniqueConstraint("tenant_id", "request_key", name="uq_people_work_share_request"),
        CheckConstraint("revision >= 1", name="ck_people_work_share_revision"),
    )


class PeopleWorkShare(Base):
    """Seconds of the shift for one event or one place. The database itself refuses another company's event."""
    __tablename__ = "people_work_shares"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    revision_id: Mapped[str] = mapped_column(String(36))
    position: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    draft_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    location_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    activity: Mapped[str] = mapped_column(String(16))
    seconds: Mapped[int] = mapped_column(Integer)

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "revision_id"], ["people_work_share_revisions.tenant_id", "people_work_share_revisions.id"]),
        ForeignKeyConstraint(["tenant_id", "draft_id"], ["catering_drafts.tenant_id", "catering_drafts.id"]),
        ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        UniqueConstraint("tenant_id", "revision_id", "position", name="uq_people_work_share_line"),
        CheckConstraint("seconds > 0", name="ck_people_work_share_seconds"),
        CheckConstraint("(kind = 'event' AND draft_id IS NOT NULL AND location_id IS NULL) OR "
                        "(kind IN ('sales_place','production','transport','administration') AND draft_id IS NULL AND location_id IS NOT NULL)",
                        name="ck_people_work_share_carrier"),
    )


class PeopleDayCostRevision(Base):
    """User's explicit daily expense evidence; corrections append, absence is unknown."""
    __tablename__ = "people_day_cost_revisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(Integer)
    business_date: Mapped[date] = mapped_column(Date)
    category: Mapped[str] = mapped_column(String(10))  # rent / other
    revision: Mapped[int] = mapped_column(Integer)
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(10))  # estimated / confirmed
    note: Mapped[str] = mapped_column(String(300))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        UniqueConstraint("tenant_id", "location_id", "business_date", "category", "revision",
                         name="uq_people_day_cost_revision"),
        UniqueConstraint("tenant_id", "request_key", name="uq_people_day_cost_request"),
        CheckConstraint("revision >= 1 AND category IN ('rent','other') AND status IN ('estimated','confirmed')",
                        name="ck_people_day_cost_state"),
    )


class PeopleRecurringCost(Base):
    """Effective-dated monthly operating estimate. Daily evidence can override it."""
    __tablename__ = "people_recurring_costs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(10))
    effective_from: Mapped[date] = mapped_column(Date)
    monthly_cents: Mapped[int] = mapped_column(BigInteger)
    active: Mapped[bool] = mapped_column(default=True)
    note: Mapped[str] = mapped_column(String(300))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        UniqueConstraint("tenant_id", "location_id", "category", "effective_from", name="uq_people_recurring_effective"),
        UniqueConstraint("tenant_id", "request_key", name="uq_people_recurring_request"),
        CheckConstraint("monthly_cents >= 0 AND category IN ('rent','other')", name="ck_people_recurring_amount"),
    )


class PeopleResultClose(Base):
    """Immutable management day result snapshot. No general ledger entry."""
    __tablename__ = "people_result_closes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(Integer)
    business_date: Mapped[date] = mapped_column(Date)
    revision: Mapped[int] = mapped_column(Integer)
    snapshot_json: Mapped[str] = mapped_column(Text)
    snapshot_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(12))
    reason: Mapped[str] = mapped_column(String(300))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        UniqueConstraint("tenant_id", "location_id", "business_date", "revision", name="uq_people_result_close"),
        UniqueConstraint("tenant_id", "request_key", name="uq_people_close_request"),
        CheckConstraint("revision >= 1 AND status IN ('provisional','confirmed')", name="ck_people_close_state"),
    )




class PeoplePortalInvite(Base):
    """Owner-issued single-use onboarding code, never a stored plaintext token."""
    __tablename__ = "people_portal_invites"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    staff_id: Mapped[str] = mapped_column(String(36))
    email: Mapped[str] = mapped_column(String(64))
    token_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    expires_at: Mapped[datetime]
    used_at: Mapped[datetime | None] = mapped_column(nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "staff_id"], ["staff.tenant_id", "staff.id"]),
        UniqueConstraint("tenant_id", "token_hash", name="uq_people_portal_invite_token"),
    )


class PeopleScheduleAck(Base):
    """Acknowledgment is evidence of this precise published schedule revision."""
    __tablename__ = "people_schedule_acks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    staff_id: Mapped[str] = mapped_column(String(36))
    work_revision_id: Mapped[str] = mapped_column(String(36))
    acknowledged_at: Mapped[datetime]
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "staff_id", "work_revision_id"],
                             ["people_work_revisions.tenant_id", "people_work_revisions.staff_id", "people_work_revisions.id"]),
        UniqueConstraint("tenant_id", "staff_id", "work_revision_id", name="uq_people_schedule_ack"),
    )


class PeopleSharedCostRevision(Base):
    """One monthly cost pool revision. Payment due and accrual are separate facts."""
    __tablename__ = "people_shared_cost_revisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    pool_key: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(String(100))
    period_start: Mapped[date] = mapped_column(Date)
    category: Mapped[str] = mapped_column(String(10))
    revision: Mapped[int] = mapped_column(Integer)
    accrual_cents: Mapped[int] = mapped_column(BigInteger)
    payment_due_cents: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status: Mapped[str] = mapped_column(String(10))
    source_ref: Mapped[str | None] = mapped_column(String(150), nullable=True)
    note: Mapped[str] = mapped_column(String(300))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    __table_args__ = (
        UniqueConstraint("tenant_id","id",name="uq_people_shared_cost_id"),
        UniqueConstraint("tenant_id","pool_key","period_start","revision",name="uq_people_shared_cost_revision"),
        UniqueConstraint("tenant_id","request_key",name="uq_people_shared_cost_request"),
        UniqueConstraint("tenant_id","source_ref",name="uq_people_shared_cost_source"),
        CheckConstraint("revision >= 1 AND category IN ('rent','other') AND status IN ('estimated','confirmed')",
                        name="ck_people_shared_cost_state"),
    )


class PeopleSharedCostWeight(Base):
    __tablename__ = "people_shared_cost_weights"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    revision_id: Mapped[str] = mapped_column(String(36))
    location_id: Mapped[int] = mapped_column(Integer)
    weight_bp: Mapped[int] = mapped_column(Integer)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id","revision_id"],["people_shared_cost_revisions.tenant_id","people_shared_cost_revisions.id"]),
        ForeignKeyConstraint(["tenant_id","location_id"],["locations.tenant_id","locations.id"]),
        UniqueConstraint("tenant_id","revision_id","location_id",name="uq_people_shared_cost_weight"),
        CheckConstraint("weight_bp > 0 AND weight_bp <= 10000",name="ck_people_shared_weight"),
    )


class PeopleZeroWorkReview(Base):
    """Explicit owner evidence for a place/day with no work, not missing data."""
    __tablename__ = "people_zero_work_reviews"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(Integer)
    business_date: Mapped[date] = mapped_column(Date)
    revision: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(10))
    no_allocated_labour: Mapped[bool] = mapped_column()
    reason: Mapped[str] = mapped_column(String(300))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id","location_id"],["locations.tenant_id","locations.id"]),
        UniqueConstraint("tenant_id","location_id","business_date","revision",name="uq_people_zero_work_revision"),
        UniqueConstraint("tenant_id","request_key",name="uq_people_zero_work_request"),
        CheckConstraint("revision >= 1 AND status IN ('declared','withdrawn')",name="ck_people_zero_work_state"),
    )


class PeoplePosition(Base):
    """Stable business job identity, deliberately unrelated to access roles."""
    __tablename__ = "people_positions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool] = mapped_column()
    revision: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime]
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    __table_args__=(UniqueConstraint("tenant_id","id",name="uq_people_position_id"),UniqueConstraint("tenant_id","request_key",name="uq_people_position_request"))


class PeoplePositionAlias(Base):
    """Names are reserved to the same identity; old names remain historical."""
    __tablename__ = "people_position_aliases"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    position_id: Mapped[str] = mapped_column(String(36))
    name: Mapped[str] = mapped_column(String(100))
    name_key: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime]
    __table_args__=(
        ForeignKeyConstraint(["tenant_id","position_id"],["people_positions.tenant_id","people_positions.id"]),
        UniqueConstraint("tenant_id","name_key",name="uq_people_position_alias"),
    )


class PeoplePositionLink(Base):
    """New immutable link without rewriting old pay or work records."""
    __tablename__ = "people_position_links"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),index=True)
    staff_id: Mapped[str] = mapped_column(String(36))
    position_id: Mapped[str] = mapped_column(String(36))
    term_id: Mapped[str | None] = mapped_column(String(36),nullable=True)
    work_revision_id: Mapped[str | None] = mapped_column(String(36),nullable=True)
    __table_args__=(
        ForeignKeyConstraint(["tenant_id","position_id"],["people_positions.tenant_id","people_positions.id"]),
        ForeignKeyConstraint(["tenant_id","staff_id","term_id"],["people_pay_terms.tenant_id","people_pay_terms.staff_id","people_pay_terms.id"]),
        ForeignKeyConstraint(["tenant_id","staff_id","work_revision_id"],["people_work_revisions.tenant_id","people_work_revisions.staff_id","people_work_revisions.id"]),
        UniqueConstraint("tenant_id","term_id",name="uq_people_position_term"),
        UniqueConstraint("tenant_id","work_revision_id",name="uq_people_position_work"),
        CheckConstraint("(term_id IS NULL) <> (work_revision_id IS NULL)",name="ck_people_position_link"),
    )


class PeoplePlanningSettings(Base):
    __tablename__="people_planning_settings"
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),primary_key=True)
    default_start_minutes: Mapped[int] = mapped_column(Integer)
    default_duration_minutes: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    updated_at: Mapped[datetime]
    updated_by: Mapped[str] = mapped_column(String(64))
    __table_args__=(CheckConstraint("default_start_minutes >= 0 AND default_start_minutes < 1440 AND default_duration_minutes > 0 AND default_duration_minutes <= 1440",name="ck_people_planning_defaults"),)


class PeoplePunchObservation(Base):
    """Immutable authenticated clock observation. It is not approved attendance."""
    __tablename__ = "people_punch_observations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    staff_id: Mapped[str] = mapped_column(String(36))
    location_id: Mapped[int] = mapped_column(Integer)
    device_id: Mapped[str] = mapped_column(String(36))
    session_id: Mapped[str] = mapped_column(String(36))
    sequence: Mapped[int] = mapped_column(BigInteger)
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(12))
    recorded_at: Mapped[datetime]
    state: Mapped[str] = mapped_column(String(10))
    reason: Mapped[str] = mapped_column(String(300))
    position_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    position_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    plan_revision_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    pay_term_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "staff_id"], ["staff.tenant_id", "staff.id"]),
        ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        ForeignKeyConstraint(["tenant_id", "location_id", "device_id"], ["devices.tenant_id", "devices.location_id", "devices.id"]),
        ForeignKeyConstraint(["tenant_id", "position_id"], ["people_positions.tenant_id", "people_positions.id"]),
        ForeignKeyConstraint(["tenant_id", "staff_id", "plan_revision_id"], ["people_work_revisions.tenant_id", "people_work_revisions.staff_id", "people_work_revisions.id"]),
        ForeignKeyConstraint(["tenant_id", "staff_id", "pay_term_id"], ["people_pay_terms.tenant_id", "people_pay_terms.staff_id", "people_pay_terms.id"]),
        UniqueConstraint("tenant_id", "request_key", name="uq_people_punch_request"),
        UniqueConstraint("tenant_id", "staff_id", "sequence", name="uq_people_punch_sequence"),
        UniqueConstraint("tenant_id","staff_id","id",name="uq_people_punch_staff_id"),
        Index("ix_people_punch_location_time", "tenant_id", "location_id", "recorded_at"),
        CheckConstraint("sequence > 0 AND kind IN ('start','break_start','break_end','end')", name="ck_people_punch_action"),
        CheckConstraint("(state = 'accepted' AND reason = '') OR (state = 'held' AND reason <> '')", name="ck_people_punch_state"),
        CheckConstraint("(position_id IS NULL) = (position_name IS NULL)", name="ck_people_punch_position"),
        CheckConstraint("kind = 'start' OR (position_id IS NULL AND plan_revision_id IS NULL AND pay_term_id IS NULL)", name="ck_people_punch_context"),
    )


class PeoplePunchReview(Base):
    """One explicit decision per raw source; draft is separate from approval."""
    __tablename__ = "people_punch_reviews"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),index=True)
    staff_id: Mapped[str] = mapped_column(String(36))
    source_id: Mapped[str] = mapped_column(String(36))
    source_hash: Mapped[str] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(24))
    work_revision_id: Mapped[str | None] = mapped_column(String(36))
    note: Mapped[str] = mapped_column(String(300))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    __table_args__=(
        ForeignKeyConstraint(["tenant_id","staff_id","source_id"],
                             ["people_punch_observations.tenant_id","people_punch_observations.staff_id","people_punch_observations.id"]),
        ForeignKeyConstraint(["tenant_id","staff_id","work_revision_id"],
                             ["people_work_revisions.tenant_id","people_work_revisions.staff_id","people_work_revisions.id"]),
        UniqueConstraint("tenant_id","source_id",name="uq_people_punch_review_source"),
        UniqueConstraint("tenant_id","request_key",name="uq_people_punch_review_request"),
        CheckConstraint("(outcome='attendance_draft' AND work_revision_id IS NOT NULL) OR (outcome='held_explained' AND work_revision_id IS NULL)",name="ck_people_punch_review_outcome"),
    )


class PeopleContractRevision(Base):
    """Private, immutable contract preparation evidence, never signature proof."""
    __tablename__ = "people_contract_revisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    staff_id: Mapped[str] = mapped_column(String(36))
    series_id: Mapped[str] = mapped_column(String(36))
    revision: Mapped[int]
    state: Mapped[str] = mapped_column(String(16))
    kind: Mapped[str] = mapped_column(String(16))
    parent_series_id: Mapped[str | None] = mapped_column(String(36))
    pay_term_id: Mapped[str | None] = mapped_column(String(36))
    content_enc: Mapped[str] = mapped_column(Text)
    content_hash: Mapped[str] = mapped_column(String(64))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]

    __table_args__ = (
        ForeignKeyConstraint(["tenant_id","staff_id"], ["staff.tenant_id","staff.id"]),
        ForeignKeyConstraint(["tenant_id","staff_id","pay_term_id"],
                             ["people_pay_terms.tenant_id","people_pay_terms.staff_id","people_pay_terms.id"]),
        UniqueConstraint("tenant_id","series_id","revision",name="uq_people_contract_revision"),
        UniqueConstraint("tenant_id","staff_id","id",name="uq_people_contract_staff_id"),
        UniqueConstraint("tenant_id","request_key",name="uq_people_contract_request"),
        CheckConstraint("revision >= 1 AND state IN ('draft','review','withdrawn')",
                        name="ck_people_contract_state"),
        CheckConstraint("kind IN ('employment','amendment','termination')",
                        name="ck_people_contract_kind"),
    )


class PeopleContractAcknowledgment(Base):
    """Employee has read this exact review version. This is NOT a signature."""
    __tablename__ = "people_contract_acknowledgments"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    staff_id: Mapped[str] = mapped_column(String(36))
    contract_revision_id: Mapped[str] = mapped_column(String(36))
    content_hash: Mapped[str] = mapped_column(String(64))
    acknowledged_at: Mapped[datetime]
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id","staff_id"],["staff.tenant_id","staff.id"]),
        ForeignKeyConstraint(["tenant_id","staff_id","contract_revision_id"],
                             ["people_contract_revisions.tenant_id","people_contract_revisions.staff_id","people_contract_revisions.id"]),
        UniqueConstraint("tenant_id","staff_id","contract_revision_id",name="uq_people_contract_ack"),
    )


class PeopleAccessRevision(Base):
    """Owner-configured PEOPLE operational access; immutable decision history."""
    __tablename__ = "people_access_revisions"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),index=True)
    staff_id: Mapped[str] = mapped_column(String(36))
    revision: Mapped[int]
    scope_hash: Mapped[str] = mapped_column(String(64))
    rules_json: Mapped[str] = mapped_column(Text)
    invalidated: Mapped[bool]
    note: Mapped[str] = mapped_column(String(300))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    __table_args__=(
        ForeignKeyConstraint(["tenant_id","staff_id"],["staff.tenant_id","staff.id"]),
        UniqueConstraint("tenant_id","staff_id","revision",name="uq_people_access_revision"),
        UniqueConstraint("tenant_id","request_key",name="uq_people_access_request"),
        CheckConstraint("revision >= 1",name="ck_people_access_revision"),
    )


class PeopleAccessTemplate(Base):
    """Reusable owner-named template head; it never grants permissions itself."""
    __tablename__ = "people_access_templates"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),index=True)
    name: Mapped[str] = mapped_column(String(100))
    name_key: Mapped[str] = mapped_column(String(200))
    revision: Mapped[int]
    active: Mapped[bool]
    __table_args__=(
        UniqueConstraint("tenant_id","id",name="uq_people_access_template_id"),
        UniqueConstraint("tenant_id","name_key",name="uq_people_access_template_name"),
        CheckConstraint("revision >= 1",name="ck_people_access_template_revision"),
    )


class PeopleAccessTemplateRevision(Base):
    """Frozen copy of each reusable rule set; applying it is a separate action."""
    __tablename__ = "people_access_template_revisions"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),index=True)
    template_id: Mapped[str] = mapped_column(String(36))
    revision: Mapped[int]
    name: Mapped[str] = mapped_column(String(100))
    active: Mapped[bool]
    values_json: Mapped[str] = mapped_column(Text)
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    __table_args__=(
        ForeignKeyConstraint(["tenant_id","template_id"],["people_access_templates.tenant_id","people_access_templates.id"]),
        UniqueConstraint("tenant_id","template_id","revision",name="uq_people_access_template_history"),
        UniqueConstraint("tenant_id","request_key",name="uq_people_access_template_request"),
        CheckConstraint("revision >= 1",name="ck_people_access_template_history"),
    )



class SafeDocument(Base):
    """Private immutable original plan/supporting document; never authority approval."""
    __tablename__ = "safe_documents"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),index=True)
    location_id: Mapped[int]
    sha256: Mapped[str] = mapped_column(String(64))
    media_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int]
    metadata_enc: Mapped[str] = mapped_column(Text)
    original_enc: Mapped[str] = mapped_column(Text)
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    __table_args__=(
        ForeignKeyConstraint(["tenant_id","location_id"],["locations.tenant_id","locations.id"]),
        UniqueConstraint("tenant_id","id",name="uq_safe_document_scope"),
        UniqueConstraint("tenant_id","location_id","sha256",name="uq_safe_document_original"),
        UniqueConstraint("tenant_id","request_key",name="uq_safe_document_request"),
        CheckConstraint("size_bytes > 0 AND size_bytes <= 8388608",name="ck_safe_document_size"),
    )


class SafeFormRevision(Base):
    """Immutable versioned form preparation, not a published plan."""
    __tablename__ = "safe_form_revisions"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),index=True)
    document_id: Mapped[str] = mapped_column(String(36))
    revision: Mapped[int]
    payload_enc: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str] = mapped_column(String(64))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    __table_args__=(
        ForeignKeyConstraint(["tenant_id","document_id"],["safe_documents.tenant_id","safe_documents.id"]),
        UniqueConstraint("tenant_id","document_id","revision",name="uq_safe_form_revision"),
        UniqueConstraint("tenant_id","request_key",name="uq_safe_form_request"),
        CheckConstraint("revision >= 1",name="ck_safe_form_revision"),
    )


class SafePublication(Base):
    """Owner-reviewed exact SAFE form publication for one effective business day."""
    __tablename__ = "safe_publications"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),index=True)
    document_id: Mapped[str] = mapped_column(String(36))
    location_id: Mapped[int]
    source_revision: Mapped[int]
    effective_day: Mapped[date]
    payload_enc: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str] = mapped_column(String(64))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime]
    __table_args__=(
        ForeignKeyConstraint(["tenant_id","document_id","source_revision"],["safe_form_revisions.tenant_id","safe_form_revisions.document_id","safe_form_revisions.revision"]),
        ForeignKeyConstraint(["tenant_id","location_id"],["locations.tenant_id","locations.id"]),
        UniqueConstraint("tenant_id","id",name="uq_safe_publication_scope"),
        UniqueConstraint("tenant_id","document_id","effective_day",name="uq_safe_publication_day"),
        UniqueConstraint("tenant_id","request_key",name="uq_safe_publication_request"),
    )


class SafeObservation(Base):
    """Actual online typed observation, append-only. Deviations remain unresolved."""
    __tablename__="safe_observations"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),index=True)
    publication_id: Mapped[str] = mapped_column(String(36))
    field_index: Mapped[int]
    business_day: Mapped[date]
    outcome: Mapped[str] = mapped_column(String(16))
    value_enc: Mapped[str] = mapped_column(Text)
    value_hash: Mapped[str] = mapped_column(String(64))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    recorded_by: Mapped[str] = mapped_column(String(36))
    observed_at: Mapped[datetime]
    __table_args__=(
        ForeignKeyConstraint(["tenant_id","publication_id"],["safe_publications.tenant_id","safe_publications.id"]),
        ForeignKeyConstraint(["tenant_id","recorded_by"],["staff.tenant_id","staff.id"]),
        Index("uq_safe_observation_scope","tenant_id","id",unique=True),
        UniqueConstraint("tenant_id","publication_id","business_day","field_index",name="uq_safe_observation_daily"),
        UniqueConstraint("tenant_id","request_key",name="uq_safe_observation_request"),
        CheckConstraint("field_index >= 0 AND field_index < 200 AND outcome IN ('pass','deviation','recorded')",name="ck_safe_observation"),
    )


class SafeDeviationEvent(Base):
    """Separate immutable containment, typed recheck and independent review."""
    __tablename__="safe_deviation_events"
    id: Mapped[str] = mapped_column(String(36),primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"),index=True)
    observation_id: Mapped[str] = mapped_column(String(36))
    sequence: Mapped[int]
    kind: Mapped[str] = mapped_column(String(16))
    outcome: Mapped[str] = mapped_column(String(16))
    payload_enc: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str] = mapped_column(String(64))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(36))
    created_at: Mapped[datetime]
    __table_args__=(
        ForeignKeyConstraint(["tenant_id","observation_id"],["safe_observations.tenant_id","safe_observations.id"]),
        ForeignKeyConstraint(["tenant_id","created_by"],["staff.tenant_id","staff.id"]),
        UniqueConstraint("tenant_id","observation_id","sequence",name="uq_safe_deviation_sequence"),
        UniqueConstraint("tenant_id","request_key",name="uq_safe_deviation_request"),
        CheckConstraint("sequence >= 1 AND ((kind='action' AND outcome='recorded') OR (kind='recheck' AND outcome IN ('pass','deviation')) OR (kind='verify' AND outcome='verified'))",name="ck_safe_deviation_event"),
    )

class CateringDraft(Base):
    """An internal event identity, not a confirmed booking or a financial document."""
    __tablename__ = "catering_drafts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    location_id: Mapped[int] = mapped_column(Integer)
    warehouse_id: Mapped[int] = mapped_column(Integer)
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id","location_id"], ["locations.tenant_id","locations.id"]),
        ForeignKeyConstraint(["tenant_id","warehouse_id"], ["warehouses.tenant_id","warehouses.id"]),
        UniqueConstraint("tenant_id","id",name="uq_catering_draft_scope"),
    )


class CateringDraftRevision(Base):
    """Immutable internal menu and estimated cost evidence, recalculation never changes it."""
    __tablename__ = "catering_draft_revisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    draft_id: Mapped[str] = mapped_column(String(36))
    revision: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(160))
    title_search: Mapped[str] = mapped_column(String(500))
    event_date: Mapped[date] = mapped_column(Date)
    payload_json: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str] = mapped_column(String(64))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id","draft_id"], ["catering_drafts.tenant_id","catering_drafts.id"]),
        UniqueConstraint("tenant_id","draft_id","revision",name="uq_catering_draft_revision"),
        UniqueConstraint("tenant_id","request_key",name="uq_catering_draft_request"),
        CheckConstraint("revision >= 1",name="ck_catering_draft_revision"),
    )


class CateringCostEntry(Base):
    """What an event really cost beside work and goods, with its source. Taking back is a row of its own."""
    __tablename__ = "catering_cost_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    draft_id: Mapped[str] = mapped_column(String(36))
    kind: Mapped[str] = mapped_column(String(16))
    amount_cents: Mapped[int] = mapped_column(Integer)
    cost_date: Mapped[date] = mapped_column(Date)
    source: Mapped[str] = mapped_column(String(200))
    reverses_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "draft_id"], ["catering_drafts.tenant_id", "catering_drafts.id"]),
        ForeignKeyConstraint(["tenant_id", "draft_id", "kind", "reverses_id"],
                             ["catering_cost_entries.tenant_id", "catering_cost_entries.draft_id", "catering_cost_entries.kind", "catering_cost_entries.id"]),
        UniqueConstraint("tenant_id", "draft_id", "kind", "id", name="uq_catering_cost_entry"),
        UniqueConstraint("tenant_id", "reverses_id", name="uq_catering_cost_reversal"),
        UniqueConstraint("tenant_id", "request_key", name="uq_catering_cost_request"),
        CheckConstraint("kind IN ('transport','rental','packaging','other','overhead')", name="ck_catering_cost_kind"),
        CheckConstraint("(reverses_id IS NULL AND amount_cents >= 0) OR (reverses_id IS NOT NULL AND amount_cents <= 0)", name="ck_catering_cost_amount"),
        Index("ix_catering_cost_entries_event", "tenant_id", "draft_id"),
    )


class CateringGoodsEntry(Base):
    """Goods an event took from the stock, or (``returns_id``) what of them came back. Its lines are the ``event_use`` movements."""
    __tablename__ = "catering_goods_entries"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    draft_id: Mapped[str] = mapped_column(String(36))
    warehouse_id: Mapped[int] = mapped_column(Integer)
    returns_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    value_cents: Mapped[int] = mapped_column(BigInteger)                 # cost to the event; what came back is negative
    unpriced_items: Mapped[str] = mapped_column(Text)                    # JSON list: goods whose price nobody knew then
    happened_at: Mapped[datetime] = mapped_column(UTCDateTime())
    business_date: Mapped[date] = mapped_column(Date)
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "draft_id"], ["catering_drafts.tenant_id", "catering_drafts.id"]),
        ForeignKeyConstraint(["tenant_id", "warehouse_id"], ["warehouses.tenant_id", "warehouses.id"]),
        ForeignKeyConstraint(["tenant_id", "draft_id", "warehouse_id", "returns_id"],
                             ["catering_goods_entries.tenant_id", "catering_goods_entries.draft_id", "catering_goods_entries.warehouse_id", "catering_goods_entries.id"]),
        UniqueConstraint("tenant_id", "draft_id", "warehouse_id", "id", name="uq_catering_goods_entry"),
        UniqueConstraint("tenant_id", "request_key", name="uq_catering_goods_request"),
        CheckConstraint("(returns_id IS NULL AND value_cents >= 0) OR (returns_id IS NOT NULL AND value_cents <= 0)", name="ck_catering_goods_value"),
        Index("ix_catering_goods_entries_event", "tenant_id", "draft_id"),
    )


class CateringMenuRevision(Base):
    """One version of a named catering menu; the newest one is in use. No price list, stock or money."""
    __tablename__ = "catering_menu_revisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    menu_id: Mapped[str] = mapped_column(String(36))
    revision: Mapped[int] = mapped_column(Integer)
    location_id: Mapped[int | None] = mapped_column(Integer, nullable=True)      # none: the whole company's
    name: Mapped[str] = mapped_column(String(120))
    active: Mapped[bool]
    lines_json: Mapped[str] = mapped_column(Text)
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        UniqueConstraint("tenant_id", "menu_id", "revision", name="uq_catering_menu_revision"),
        UniqueConstraint("tenant_id", "request_key", name="uq_catering_menu_request"),
        CheckConstraint("revision >= 1", name="ck_catering_menu_revision"),
    )


class CateringOfferRevision(Base):
    """One version of an offer, kept as the client got it. Not a sale, an invoice or a reservation."""
    __tablename__ = "catering_offer_revisions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    offer_id: Mapped[str] = mapped_column(String(36))
    revision: Mapped[int] = mapped_column(Integer)
    number: Mapped[str] = mapped_column(String(20))
    location_id: Mapped[int] = mapped_column(Integer)
    valid_until: Mapped[date] = mapped_column(Date)
    change_reason: Mapped[str] = mapped_column(String(200))
    payload_json: Mapped[str] = mapped_column(Text)
    payload_hash: Mapped[str] = mapped_column(String(64))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "location_id"], ["locations.tenant_id", "locations.id"]),
        UniqueConstraint("tenant_id", "offer_id", "revision", name="uq_catering_offer_revision"),
        UniqueConstraint("tenant_id", "number", "revision", name="uq_catering_offer_number"),
        UniqueConstraint("tenant_id", "request_key", name="uq_catering_offer_request"),
        CheckConstraint("revision >= 1", name="ck_catering_offer_revision"),
    )


class CateringOfferMark(Base):
    """What a person says became of one version: sent, accepted or declined, by whom and when."""
    __tablename__ = "catering_offer_marks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    tenant_id: Mapped[str] = mapped_column(ForeignKey("tenants.id"), index=True)
    offer_id: Mapped[str] = mapped_column(String(36))
    seq: Mapped[int] = mapped_column(Integer)
    revision: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(16))
    on_date: Mapped[date] = mapped_column(Date)
    draft_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    person: Mapped[str] = mapped_column(String(200))
    note: Mapped[str] = mapped_column(String(200))
    request_key: Mapped[str] = mapped_column(String(64))
    request_hash: Mapped[str] = mapped_column(String(64))
    created_by: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime())
    __table_args__ = (
        ForeignKeyConstraint(["tenant_id", "offer_id", "revision"],
                             ["catering_offer_revisions.tenant_id", "catering_offer_revisions.offer_id", "catering_offer_revisions.revision"]),
        UniqueConstraint("tenant_id", "offer_id", "seq", name="uq_catering_offer_mark"),
        UniqueConstraint("tenant_id", "request_key", name="uq_catering_offer_mark_request"),
        CheckConstraint("kind IN ('sent', 'accepted', 'declined')", name="ck_catering_offer_mark_kind"),
        CheckConstraint("(kind = 'accepted') = (draft_id IS NOT NULL)", name="ck_catering_offer_mark_choice"),
    )


APPEND_ONLY = (CateringGoodsEntry, CateringCostEntry, PeopleWorkShareRevision, PeopleWorkShare, CateringOfferRevision, CateringOfferMark, CateringMenuRevision, CateringDraft, CateringDraftRevision, SafeDeviationEvent, SafePublication, SafeObservation, SafeDocument, SafeFormRevision, PeopleAccessTemplateRevision, PeopleAccessRevision, StockOpeningIntent, StockOpeningDecision, PeopleContractRevision, PeopleContractAcknowledgment, PeoplePunchReview, PeoplePunchObservation, StockTransferBatch, ReceivingSource, PeoplePositionAlias, PeoplePositionLink, PeopleZeroWorkReview, PeopleSharedCostRevision, PeopleSharedCostWeight, PeopleScheduleAck, PeoplePayTerm, PeopleWorkRevision, PeopleDayCostRevision, PeopleRecurringCost, PeopleResultClose, Sale, SaleLine, Refund, RefundLine, OutboxEvent, KitchenTicketLine, AuthEvent, StockMovement,
               DrawerCashMovement,
               BankTransaction, BankLineDecision, DeviceJournalEntry, DayClosure, OrderLineMove, KitchenLineMove, KitchenLineDelivery, SaleConsumptionPlan, ProductStockSetting, SalesWarehouseSetting,
               PriceVariance, LateCostShare, PermissionSnapshot, MenuPublication, MenuDeviceAck, SaleGroupReceiptProof, SaleGroupProof)


class AppendOnlyViolation(RuntimeError):
    pass


@event.listens_for(Session, "before_flush")
def _guard_append_only(session: Session, _ctx, _instances) -> None:
    for obj in list(session.dirty) + list(session.deleted):
        if isinstance(obj, APPEND_ONLY) and (
            obj in session.deleted or session.is_modified(obj, include_collections=False)
        ):
            raise AppendOnlyViolation(
                f"{type(obj).__name__} is append-only; record a correction instead"
            )
