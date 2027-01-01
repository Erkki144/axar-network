# NOTE: no `from __future__ import annotations` here — FastAPI must resolve the
# locally defined dependency aliases (Who, Db) at route-definition time.
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated, Iterator, Literal
from zoneinfo import ZoneInfo

from fastapi import Depends, FastAPI, Header, HTTPException, Path as PathParam, Query, Request, Response
import mimetypes

from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.exc import TimeoutError as SAPoolTimeout
from sqlalchemy.orm import Session, object_session, sessionmaker

import asyncio
import functools
import json
import re
import logging
import time
import uuid

from starlette.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse

log = logging.getLogger("axar.api")

# ES modules must be served as JavaScript or browsers refuse to run them.
mimetypes.add_type("text/javascript", ".mjs")


class NoCacheStatic(StaticFiles):
    """Static files with no-store, so a cashier device never runs stale UI code."""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-store"
        return response

from . import __version__, accounting_month, allergens, auth, authority, availability, browser_guard, buildings, card_refunds, catalog, catalog_import, closing, combos, discounts, dishes, drawer_sync, edge_catalog, edge_login, edge_setup, edge_sync, events, extras, form_once, group_proof, invoice_log, journal, losses, office_search, realms, inventory, item_groups, log_words, margin_guard, menu_studio, offline, orders, payments, portions, prep, price_file, price_labels, product_overview, proposals, receiving, recipe_use, reconcile, sales_report, services, stock_import, stock_order, supplier_credits, sync, time_prices, today as today_page
from . import setup as first_run
from . import people_admin, people_week, catering_preview, catering_drafts, catering_menus, catering_offer, catering_offers, open_bills
from .config import Settings
from .db import bind_tenant, init_db, make_engine, request_factory, seed_demo, verify_pilot_runtime_role
from .search_text import literal_contains
from .money import format_eur
from .models import (Building, DiningTable, DrawerCashMovement, DrawerSession, Kitchen, Location, KitchenRoute, KitchenTicket, Product, Refund, Register,
                     Sale, StockCount, Tenant)

STATIC = Path(__file__).parent / "static"

Cents = Annotated[int, Field(strict=True, ge=0, le=100_000_000)]
DB_INT_MAX = 2**31 - 1   # the database's INTEGER: a larger page cursor is a 422, not a driver error
Qty = Annotated[int, Field(strict=True, ge=1, le=999)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# Owner 07.12: a short kitchen note per line. Trimmed, one line, no control characters.
Note = Annotated[str, Field(min_length=1, max_length=140, pattern=r"^[^\x00-\x1f\x7f]*\S[^\x00-\x1f\x7f]*$")] | None


Extras = Annotated[list[Annotated[int, Field(strict=True, ge=1)]], Field(max_length=10)]


class ComboIn(Strict):
    """One part of a combo. The lines with the same ``no`` are the parts of one combo, in the order of its parts."""
    id: Annotated[int, Field(strict=True, ge=1)]
    no: Annotated[int, Field(strict=True, ge=1, le=1_000_000)]


class SaleLineIn(Strict):
    product_id: Annotated[int, Field(strict=True, ge=1)]
    quantity: Qty
    # open-price product only ("vaba summa"); the server checks kind and limit
    unit_price_cents: Annotated[int, Field(strict=True, ge=1, le=10_000_000)] | None = None
    note: Note = None   # kitchen note ("ilma sibulata"); never changes the price
    extras: Extras = []   # paid extras on each unit; the same one twice = two of them
    combo: ComboIn | None = None


Id = Annotated[int, Field(strict=True, ge=1)]


Version = Annotated[int, Field(strict=True, ge=1)]


class OrderLineIn(Strict):
    product_id: Annotated[int, Field(strict=True, ge=1)]
    quantity: Annotated[int, Field(strict=True, ge=1, le=999)]
    unit_price_cents: Annotated[int, Field(strict=True, ge=1, le=10_000_000)] | None = None
    note: Note = None
    course: Annotated[int, Field(strict=True, ge=1, le=4)] | None = None   # owner 08.12: käik; None = at once
    line_id: Id | None = None   # an existing line of the bill; see ``orders.set_lines``
    extras: Extras | None = None   # none given = the line keeps what it has (a till that does not know extras)
    combo: ComboIn | None = None   # left out = as it was; null = none: on every line of a combo it ends the combo


class SoldOutIn(Strict):
    product_id: Id
    sold_out: bool


class OrderLinesIn(Strict):
    version: Version
    away: Annotated[bool, Field(strict=True)] = False       # a counter sale only
    lines: Annotated[list[OrderLineIn], Field(max_length=200)]


class OrderVersionIn(Strict):
    version: Version


class OrderSendIn(Strict):
    version: Version
    course: Annotated[int, Field(strict=True, ge=2, le=4)] | None = None   # "Saada käik N"


class PayOrderIn(Strict):
    version: Version
    register_id: Annotated[int, Field(strict=True, ge=1)]
    tendered_cents: Annotated[int, Field(strict=True, ge=0, le=100_000_000)]


class BillPaymentIn(Strict):
    """One tender against an open bill (C3). ``expected_total_cents`` is the
    total the device showed; a changed bill is rejected (409 bill_changed)."""
    method: Literal["cash", "card", "transfer"]
    register_id: Annotated[int, Field(strict=True, ge=1)]
    expected_total_cents: Cents
    amount_cents: Annotated[int, Field(strict=True, ge=1, le=100_000_000)]
    tendered_cents: Cents = 0                                   # cash
    simulate: Literal["approved", "declined", "timeout", "offline"] = "approved"  # card (SIMULATED terminal)
    customer_name: Annotated[str, Field(max_length=200)] = ""   # transfer
    customer_code: Annotated[str | None, Field(max_length=32)] = None
    due_days: Annotated[int, Field(strict=True, ge=0, le=90)] = 14


class BankLineIn(Strict):
    bank_tx_id: Annotated[str, Field(min_length=1, max_length=64)]
    booked_date: date
    amount_cents: Annotated[int, Field(strict=True, ge=-100_000_000, le=100_000_000)]
    reference: Annotated[str, Field(max_length=35)] = ""
    payer: Annotated[str, Field(max_length=200)] = ""


class BankImportIn(Strict):
    lines: Annotated[list[BankLineIn], Field(min_length=1, max_length=1000)]


class BankLineDecisionIn(Strict):
    """What the person saw and chose: ``invoice_id`` + the sum that goes on it, or no invoice + a reason."""
    version: Annotated[int, Field(strict=True, ge=0, le=DB_INT_MAX)]
    invoice_id: Annotated[str, Field(min_length=1, max_length=36)] | None = None
    amount_cents: Annotated[int, Field(strict=True, ge=0, le=100_000_000)] = 0
    note: Annotated[str, Field(max_length=200)] = ""

    @model_validator(mode="after")
    def _one_choice(self):
        if (self.invoice_id is None) != (self.amount_cents == 0):
            raise ValueError("amount_cents goes with invoice_id")
        return self


class ExtraIn(Strict):
    """An extra for a product: one that exists, or a new one with its price. ``group_id``: for the whole group."""
    extra_id: Id | None = None
    name: Annotated[str, Field(max_length=60)] | None = None
    price_cents: Annotated[int, Field(strict=True, ge=0, le=10_000_000)] | None = None
    group_id: Id | None = None

    @model_validator(mode="after")
    def one_of_two(self):
        if (self.extra_id is None) == (self.name is None) or (self.name is None) != (self.price_cents is None):
            raise ValueError("give extra_id, or name and price_cents")
        return self


class QuoteDiscountIn(Strict):
    pct: Annotated[int, Field(strict=True, ge=1, le=100)]
    reason_code: Literal["STAFF", "REGULAR", "COMPLAINT", "PROMO", "OTHER"] | None = None
    reason_text: Annotated[str, Field(max_length=140)] | None = None
    discount_id: Id | None = None


class QuoteOwnDiscountIn(QuoteDiscountIn):
    pct: Annotated[int, Field(strict=True, ge=1, le=100)] | None      # null = this line goes without the sale's discount


class QuoteLineIn(SaleLineIn):
    # Preview of a table bill's discounted line (the discount itself lives on the bill line)
    discount_pct: Annotated[int, Field(strict=True, ge=1, le=100)] | None = None
    discount_reason: Literal["STAFF", "REGULAR", "COMPLAINT", "PROMO", "OTHER"] | None = None
    line_id: Id | None = None                    # a line of the bill ``order_id``: it keeps its own price
    own: QuoteOwnDiscountIn | None = None        # a counter sale's line with a discount of its own, in place of the sale's


class QuoteIn(Strict):
    lines: Annotated[list[QuoteLineIn], Field(min_length=1, max_length=200)]
    register_id: int | None = None  # outlet prices (P1-1a); till sessions use their own register
    order_id: Annotated[str | None, Field(max_length=36)] = None   # an open bill: its lines keep their own price (F62)
    discount: QuoteDiscountIn | None = None      # for the whole counter sale; each product gets what it takes (owner 30.12)


# ------------------------------------------------------------ catalog (P1-1a)

PriceCents = Annotated[int, Field(strict=True, ge=0, le=10_000_000)]


# The most a product may be put down (owner 30.12): 0 = no discounts, null = as the group (above) says.
DiscountMax = Annotated[int, Field(strict=True, ge=0, le=100)] | None


class GroupIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    parent_id: int | None = None
    sort: int = 0
    active: bool = True
    # what a new product of the group starts with; null = as the group above, left out = as it was
    default_tax: Literal["standard", "reduced", "zero"] | None = None
    default_station: Literal["kitchen", "bar", "none"] | None = None
    course: Annotated[int, Field(strict=True, ge=1, le=4)] | None = None      # 1 = at once; 2-4 waits at a table
    discount_max_pct: DiscountMax = None

    def fields(self) -> dict:
        return {k: v for k, v in self.model_dump().items() if not k.startswith(("default_", "course", "discount_")) or k in self.model_fields_set}


class VariantCreateIn(Strict):
    """Owner 08.12: a forced choice of a product ("kaerapiim", "medium")."""
    label: Annotated[str, Field(min_length=1, max_length=60)]
    base_price_cents: PriceCents
    sku: Annotated[str | None, Field(min_length=1, max_length=64)] = None


class ProductCreateIn(Strict):
    sku: Annotated[str | None, Field(min_length=1, max_length=64)] = None       # none = the next free number
    name: Annotated[str, Field(min_length=1, max_length=200)]
    base_price_cents: PriceCents
    group_id: int | None = None
    tax_category: Literal["standard", "reduced", "zero"] | None = None          # none = the group's
    kind: Literal["standard", "system", "gift_card", "open_price", "extra"] = "standard"
    short_name: Annotated[str | None, Field(max_length=40)] = None
    description: Annotated[str | None, Field(max_length=500)] = None
    hidden_at_till: bool = False
    stock_mode: Literal["none", "item", "recipe"] = "none"
    barcodes: Annotated[list[str], Field(max_length=20)] = []
    reason: Annotated[str | None, Field(max_length=200)] = None
    prep_station: Literal["kitchen", "bar", "none"] | None = None               # none = the group's


class ProductUpdateIn(Strict):
    version: int
    name: Annotated[str | None, Field(min_length=1, max_length=200)] = None
    short_name: Annotated[str | None, Field(max_length=40)] = None
    group_id: int | None = None
    tax_category: Literal["standard", "reduced", "zero"] | None = None
    kind: Literal["standard", "system", "gift_card", "open_price", "extra"] | None = None
    description: Annotated[str | None, Field(max_length=500)] = None
    hidden_at_till: bool | None = None
    active: bool | None = None
    stock_mode: Literal["none", "item", "recipe"] | None = None
    barcodes: Annotated[list[str] | None, Field(max_length=20)] = None
    prep_station: Literal["kitchen", "bar", "none"] | None = None
    discount_max_pct: DiscountMax = None


class PriceListIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]


class OutletPriceListIn(Strict):
    price_list_id: int | None


class PriceProposalIn(Strict):
    product_id: int
    price_list_id: int | None = None
    price_cents: PriceCents | None  # None on a list = "not sold at these outlets"
    valid_from: datetime | None = None
    reason: Annotated[str | None, Field(max_length=200)] = None


class CostLimitIn(Strict):
    """For everything, or for one group or one product. ``None`` = no limit of its own."""
    limit_bp: Annotated[int, Field(strict=True, ge=1, le=100_000)] | None
    group_id: Annotated[int | None, Field(strict=True, ge=1)] = None
    product_id: Annotated[int | None, Field(strict=True, ge=1)] = None


class PlacePriceIn(Strict):
    """Neither id = the base price. ``price_cents`` None = not sold there, unless ``follows_base``."""
    price_list_id: int | None = None
    location_id: int | None = None
    price_cents: PriceCents | None = None
    follows_base: bool = False


class ProductPricesIn(Strict):
    prices: Annotated[list[PlacePriceIn], Field(min_length=1, max_length=500)]
    valid_from: datetime | None = None
    reason: Annotated[str | None, Field(max_length=200)] = None


class DecisionIn(Strict):
    note: Annotated[str | None, Field(max_length=200)] = None


class PricesApproveIn(Strict):
    version_ids: Annotated[list[Annotated[str, Field(min_length=1, max_length=36)]], Field(min_length=1, max_length=500)]
    note: Annotated[str | None, Field(max_length=200)] = None


class CatalogFileIn(Strict):
    text: Annotated[str, Field(min_length=1, max_length=1_000_000)]


class CatalogFileApplyIn(CatalogFileIn):
    hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]      # the preview the person saw


class ProposalApproveIn(Strict):
    payload_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    note: Annotated[str | None, Field(max_length=200)] = None


class CashSaleIn(Strict):
    register_id: Id
    away: Annotated[bool, Field(strict=True)] = False       # the customer takes it along
    lines: Annotated[list[SaleLineIn], Field(min_length=1, max_length=200)]
    tendered_cents: Cents
    expected_total_cents: Cents | None = None               # what the till shows; another sum now takes no money


class SyncEntryIn(Strict):
    entry: dict
    payload: Annotated[str, Field(max_length=journal.MAX_SYNC_PAYLOAD)]
    payload_hash: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class SyncPushIn(Strict):
    device_id: Annotated[str, Field(min_length=1, max_length=64)]
    # empty = heartbeat: confirms contact and fetches the current policy
    entries: Annotated[list[SyncEntryIn], Field(min_length=0, max_length=500)]


class SyncCatalogIn(Strict):
    have: Annotated[str, Field(max_length=64)] | None = None     # the version the till already has


class PosSettingsIn(Strict):
    """POS settings a manager edits (owner decision 2026-11-25: limits are set
    in the POS settings screen). Offline limit: 1-72 h."""
    offline_limit_hours: Annotated[int, Field(ge=1, le=offline.MAX_OFFLINE_HOURS)]
    # highest amount a cashier may type for an open-price product ("vaba summa")
    open_price_max_cents: Annotated[int, Field(strict=True, ge=100, le=10_000_000)] | None = None
    # highest line discount (%) a waiter gives alone; above it a different manager approves (0 = always)
    discount_free_pct: Annotated[int, Field(strict=True, ge=0, le=100)] | None = None
    # #48: refund per sale a cashier makes alone (cash/transfer); 0 = always a manager
    refund_free_cents: Annotated[int, Field(strict=True, ge=0, le=100_000)] | None = None
    # ... and per staff member in any rolling 24 h (a new shift does not reset it); 0 = always a manager
    refund_free_staff_cents_24h: Annotated[int, Field(strict=True, ge=0, le=1_000_000)] | None = None


class DismissIn(Strict):
    note: Annotated[str, Field(min_length=5, max_length=300)]


class OlderPriceIn(Strict):
    replaced_at: AwareDatetime      # which price change the manager was shown


class DiscountsAcceptIn(Strict):
    proof: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]      # exactly which discounts and limit the manager was shown
    replaced_at: AwareDatetime | None = None      # the older price shown together with the discounts, if any


class ReceiptSeriesIn(Strict):
    """Per-register receipt series (owner decision 2026-11-25: set in settings).
    ``prefix`` null = labels off. ``next_number`` can only move forward."""
    prefix: Annotated[str | None, Field(pattern=r"^[A-Z0-9]{1,8}$")] = None
    next_number: Annotated[int, Field(strict=True, ge=1, le=99_999_999)]


class DayCloseIn(Strict):
    location_id: Id
    business_date: date


class DrawerOpenIn(Strict):
    register_id: Id
    opening_float_cents: Cents


class RefundLineIn(Strict):
    line_no: Id
    quantity: Qty
    # #48: what happens to the returned goods (server rules in services._check_disposition)
    disposition: Literal["restock", "waste", "none"] = "none"
    waste_reason: Annotated[str | None, Field(max_length=200)] = None


class CashRefundIn(Strict):
    register_id: Id
    lines: Annotated[list[RefundLineIn], Field(min_length=1, max_length=200)]
    reason: Annotated[str, Field(min_length=3, max_length=500)]
    # Card sales only: what the SIMULATED terminal does. Not part of the request
    # hash: a retry after a lost answer may send another value, the attempt id
    # (not this) decides what the provider does with the same refund.
    simulate: Literal["approved", "declined", "timeout", "offline"] | None = None


class DrawerCloseIn(Strict):
    counted_cents: Cents
    note: Annotated[str | None, Field(max_length=500)] = None


class OfficeDrawerCloseIn(Strict):
    counted_cents: Cents
    note: Annotated[str, Field(min_length=5, max_length=300)]


class DrawerCashMoveIn(Strict):
    direction: Literal["in", "out"]
    amount_cents: Annotated[int, Field(strict=True, ge=1, le=100_000_000)]
    reason_code: Literal["SAFE_DROP", "FLOAT_TOPUP", "CASH_CORRECTION", "BANK_DEPOSIT", "OTHER"]
    reason_text: Annotated[str, Field(min_length=5, max_length=300)]


class DrawerCashMoveApprovalRequest(DrawerCashMoveIn):
    drawer_id: Id


Identity = auth.Principal  # backwards-compatible name


class ShiftHasTill(services.Conflict):
    code = "shift_has_till"


class EnrollIn(Strict):
    code: Annotated[str, Field(min_length=8, max_length=40)]
    # #72: sent by a till's own node (edge_setup), not by a browser: the token it made for
    # itself. The answer then also carries what the node needs to sell.
    device_token: Annotated[str | None, Field(pattern=r"^[A-Za-z0-9_-]{43,100}$")] = None


class PinLoginIn(Strict):
    # #81: omit staff_id = PIN-only login (the server finds the person by the
    # blind PIN index). A given staff_id is the pre-#81 name-grid path.
    staff_id: Annotated[str | None, Field(min_length=1, max_length=36)] = None
    pin: Annotated[str, Field(min_length=1, max_length=16)]
    # #81 O2b: asked by a till's own node (edge_login), not by a browser: add this
    # till's signed staff permissions and the PIN's current mark to the answer.
    with_authority: bool = False


class PasswordLoginIn(Strict):
    tenant_id: Annotated[str, Field(min_length=1, max_length=64)]
    login: Annotated[str, Field(min_length=1, max_length=64)]
    password: Annotated[str, Field(min_length=1, max_length=200)]
    totp: Annotated[str, Field(min_length=6, max_length=6)]


class RefundApprovalRequest(Strict):
    sale_id: Annotated[str, Field(min_length=1, max_length=36)]
    register_id: Id
    lines: Annotated[list[RefundLineIn], Field(min_length=1, max_length=200)]
    reason: Annotated[str, Field(min_length=3, max_length=500)]


class DrawerCloseApprovalRequest(Strict):
    drawer_id: Id
    counted_cents: Cents


class OrderVoidIn(Strict):
    """Owner 07.12: take an item the kitchen already has off an open bill."""
    version: Version
    product_id: Id
    line_id: Id | None = None   # the bill line; needed only when the product is on several lines
    quantity: Annotated[int, Field(strict=True, ge=1, le=999)]
    reason_code: Literal["CUSTOMER_CHANGED", "KITCHEN_ERROR", "WRONG_ITEM", "OTHER"]
    reason_text: Annotated[str, Field(max_length=300)] | None = None


DiscountReason = Literal["STAFF", "REGULAR", "COMPLAINT", "PROMO", "OTHER"]
Pct = Annotated[int, Field(strict=True, ge=1, le=100)]


class OrderDiscountIn(Strict):
    """Owner 07.12: % off one line of an open bill (null pct removes the discount)."""
    version: Version
    line_id: Id | None = None   # the bill line; needed only when the product is on several lines
    pct: Pct | None
    reason_code: DiscountReason | None = None
    reason_text: Annotated[str, Field(max_length=140)] | None = None
    discount_id: Id | None = None               # a named discount of OFFICE; its reason is known


class BillDiscountIn(Strict):
    """Owner 29.12: % off every line now on the bill (null pct takes all discounts away)."""
    version: Version
    pct: Pct | None
    reason_code: DiscountReason | None = None
    reason_text: Annotated[str, Field(max_length=140)] | None = None
    discount_id: Id | None = None               # a named discount of OFFICE; its reason is known


class DiscountIn(Strict):
    """Owner 30.12: a named discount the tills choose from."""
    name: Annotated[str, Field(min_length=1, max_length=40, pattern=r"^[^\x00-\x1f]+$")]
    pct: Pct
    up_to: bool = False                         # the seller chooses the per cent, at most ``pct``
    reason_code: DiscountReason = "PROMO"
    needs_manager: bool = False
    location_id: Id | None = None               # null = every place
    everything: bool = True                     # false = only the products and groups below
    active: bool = True
    product_ids: Annotated[list[Id], Field(max_length=2000)] = []
    group_ids: Annotated[list[Id], Field(max_length=500)] = []


class ComboPartIn(Strict):
    name: Annotated[str, Field(max_length=40)] = ""          # "Jook": said when there is something to choose
    products: Annotated[list[Id], Field(min_length=1, max_length=60)]


class ComboSaveIn(Strict):
    """Owner 30.12: several products at one price (docs/KOMPLEKTID_K6.md)."""
    name: Annotated[str, Field(min_length=1, max_length=60, pattern=r"^[^\x00-\x1f]+$")]
    price_cents: Annotated[int, Field(strict=True, ge=1, le=10_000_000)]
    parts: Annotated[list[ComboPartIn], Field(min_length=2, max_length=6)]
    days: Annotated[int, Field(strict=True, ge=1, le=127)] = 127        # bit 0 = Monday


class ComboNewIn(ComboSaveIn):
    location_id: Id | None = None               # null = every place


class TimePriceIn(Strict):
    """Owner 30.12: a price that holds between two times (docs/AJAHINNAD_K7.md)."""
    location_id: Id | None = None               # null = every place
    price_cents: Annotated[int, Field(strict=True, ge=1, le=10_000_000)]
    days: Annotated[int, Field(strict=True, ge=1, le=127)]                 # bit 0 = Monday
    from_minute: Annotated[int, Field(strict=True, ge=0, le=1439)]
    to_minute: Annotated[int, Field(strict=True, ge=0, le=1440)]           # not after the start = the next day
    first_day: date | None = None
    last_day: date | None = None
    replaces_id: Annotated[str | None, Field(max_length=36)] = None


class ComboActiveIn(Strict):
    active: Annotated[bool, Field(strict=True)]


class KitchenIn(Strict):
    """Owner 08.12: a kitchen / bar of a place and the printer its tickets print on."""
    location_id: Id
    name: Annotated[str, Field(min_length=1, max_length=60, pattern=r"^[^\x00-\x1f]+$")]
    printer_name: Annotated[str | None, Field(max_length=60, pattern=r"^[^\x00-\x1f]*$")] = None


class KitchenPatchIn(Strict):
    name: Annotated[str | None, Field(min_length=1, max_length=60, pattern=r"^[^\x00-\x1f]+$")] = None
    printer_name: Annotated[str | None, Field(max_length=60, pattern=r"^[^\x00-\x1f]*$")] = None
    active: bool | None = None


PlaceCode = Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")]
PlaceName = Annotated[str, Field(min_length=1, max_length=120, pattern=r"^[^\x00-\x1f]*\S[^\x00-\x1f]*$")]


class LocationIn(Strict):
    """#27: a place (outlet) created from OFFICE. The code is permanent (reports, imports)."""
    code: PlaceCode
    name: PlaceName


class LocationPatchIn(Strict):
    name: PlaceName


class PlaceBuildingIn(Strict):
    """#32: the building of a place by its name; null = in no building."""
    building: PlaceName | None


class RegisterIn(Strict):
    """#27: a till of a place. The code is permanent; the receipt series is set separately."""
    location_id: Id
    code: PlaceCode
    name: PlaceName


class RegisterPatchIn(Strict):
    name: PlaceName | None = None
    active: bool | None = None


Seats = Annotated[int, Field(strict=True, ge=1, le=50)]
MapRow = Annotated[int, Field(strict=True, ge=1, le=20)]
MapCol = Annotated[int, Field(strict=True, ge=1, le=12)]
def _nonblank(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("must not be blank")
    return v


# The table's display name ("Laud 1"): may repeat in another place. The code is the tenant's
# internal identifier (references, sync); the office may leave it out and the server picks one.
TableName = Annotated[str, Field(min_length=1, max_length=100, pattern=r"^[^\x00-\x1f]+$"), AfterValidator(_nonblank)]


class TableIn(Strict):
    """Owner 09.12 (saalikaart): a table of a place, its seats and its cell on the floor map."""
    location_id: Id
    code: Annotated[str, Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]*$")] | None = None
    name: TableName
    seats: Seats | None = None
    map_row: MapRow | None = None
    map_col: MapCol | None = None


class TablePatchIn(Strict):
    name: TableName | None = None
    seats: Seats | None = None
    map_row: MapRow | None = None
    map_col: MapCol | None = None
    active: bool | None = None


class KitchenRouteIn(Strict):
    register_id: Id | None = None          # None = the location default (tables, tills without own route)
    station: Literal["kitchen", "bar"]
    kitchen_id: Id | None = None           # None = no route (screens of the place show the line)


class KitchenRoutesIn(Strict):
    location_id: Id
    routes: Annotated[list[KitchenRouteIn], Field(max_length=400)]


class KitchenTimersIn(Strict):
    """Owner 08.12: yellow after ``warn_min``, red after ``late_min`` minutes (1–240)."""
    location_id: Id
    warn_min: Annotated[int, Field(ge=1, le=240)]
    late_min: Annotated[int, Field(ge=1, le=240)]

    @model_validator(mode="after")
    def _order(self):
        if self.warn_min >= self.late_min:
            raise ValueError("warn_min must be less than late_min")
        return self


class KitchenReadyIn(Strict):
    kitchen_id: Id | None = None
    station: Literal["kitchen", "bar"] | None = None   # the screen shows only this station's lines


class KitchenLineIn(KitchenReadyIn):
    done: Annotated[bool, Field(strict=True)] = True


class OrderGuestsIn(Strict):
    version: Version
    guests: Annotated[int, Field(strict=True, ge=1, le=200)] | None


class OrderReleaseIn(Strict):
    """F63: free a table whose bill has nothing on it."""
    version: Version


class OrderMoveIn(Strict):
    """Owner 07.12: the whole bill to a free table of the same place."""
    version: Version
    table_id: Id


class SplitLineIn(Strict):
    product_id: Id
    line_id: Id | None = None   # the bill line; needed only when the product is on several lines
    quantity: Annotated[int, Field(ge=1, le=9999)]


class OrderSplitIn(Strict):
    """Owner 08.12: some items of this open bill go to ``table_id`` (a new bill there or its open bill).
    Without ``table_id`` (owner 29.12) they get a bill of their own at this same table."""
    version: Version
    table_id: Id | None = None
    lines: Annotated[list[SplitLineIn], Field(min_length=1, max_length=200)]


class OrderMergeIn(Strict):
    """Owner 07.12: this open bill joins ``target_order_id`` (both versions checked)."""
    version: Version
    target_order_id: Annotated[str, Field(min_length=1, max_length=36)]
    target_version: Version


class DiscountApprovalRequest(Strict):
    order_id: Annotated[str, Field(min_length=1, max_length=36)]
    product_id: Id
    line_id: Id | None = None   # the bill line; needed only when the product is on several lines
    pct: Pct
    reason_code: DiscountReason | None = None
    reason_text: Annotated[str, Field(max_length=140)] | None = None
    discount_id: Id | None = None


class BillDiscountApprovalRequest(Strict):
    order_id: Annotated[str, Field(min_length=1, max_length=36)]
    version: Version
    pct: Pct
    reason_code: DiscountReason | None = None
    reason_text: Annotated[str, Field(max_length=140)] | None = None
    discount_id: Id | None = None


class OrderVoidApprovalRequest(Strict):
    order_id: Annotated[str, Field(min_length=1, max_length=36)]
    product_id: Id
    line_id: Id | None = None   # the bill line; needed only when the product is on several lines
    quantity: Annotated[int, Field(strict=True, ge=1, le=999)]
    reason_code: Literal["CUSTOMER_CHANGED", "KITCHEN_ERROR", "WRONG_ITEM", "OTHER"]
    reason_text: Annotated[str, Field(max_length=300)] | None = None


class ApprovalIn(Strict):
    action: Literal["refund", "drawer_close", "drawer_cash_out", "order_void", "discount", "bill_discount"]
    # #81: omit = the manager types only their PIN (the server finds them).
    approver_id: Annotated[str | None, Field(min_length=1, max_length=36)] = None
    pin: Annotated[str, Field(min_length=1, max_length=16)]
    request: dict


class RoleIn(Strict):
    role: Literal["cashier", "waiter", "kitchen", "manager", "owner"]
    location_id: Annotated[int | None, Field(strict=True, ge=1)] = None


class StaffIn(Strict):
    display_name: Annotated[str, Field(min_length=1, max_length=100)]
    roles: Annotated[list[RoleIn], Field(min_length=1, max_length=20)]
    pin: Annotated[str | None, Field(min_length=4, max_length=8)] = None
    # Button audit 13.12: with these the person, their grants and a generated PIN are saved in ONE
    # transaction (the office "Lisa töötaja"); register_ids [] = no till at all (#81, never "all").
    register_ids: Annotated[list[Annotated[int, Field(strict=True, ge=1)]] | None, Field(max_length=200)] = None
    generate_pin: bool = False


class StaffChangeIn(Strict):
    """F112: all of it as it shall be; ``version`` = the person as the office last showed them."""
    display_name: Annotated[str, Field(min_length=1, max_length=100)]
    roles: Annotated[list[RoleIn], Field(min_length=1, max_length=20)]
    register_ids: Annotated[list[Annotated[int, Field(strict=True, ge=1)]], Field(max_length=200)]
    version: Annotated[str, Field(min_length=16, max_length=16)]


class SetupIn(Strict):
    """First-run setup: company, first outlet and its tills, owner's office login."""
    setup_code: Annotated[str, Field(min_length=4, max_length=64)]
    company_name: Annotated[str, Field(min_length=2, max_length=100)]
    location_name: Annotated[str, Field(min_length=2, max_length=100)]
    register_names: Annotated[list[Annotated[str, Field(min_length=1, max_length=60)]],
                              Field(min_length=1, max_length=20)]
    owner_name: Annotated[str, Field(min_length=2, max_length=100)]
    login: Annotated[str, Field(min_length=3, max_length=64, pattern=r"^[a-z0-9._-]+$")]
    password: Annotated[str, Field(min_length=12, max_length=200)]


class PinIn(Strict):
    pin: Annotated[str, Field(min_length=4, max_length=8)]


class RegisterGrantsIn(Strict):
    """#81: the tills this person may work on, explicitly; [] = no till at all (never "all")."""
    register_ids: Annotated[list[Annotated[int, Field(strict=True, ge=1)]], Field(max_length=200)]


class CredentialsIn(Strict):
    login: Annotated[str, Field(min_length=3, max_length=64, pattern=r"^[a-z0-9._-]+$")]
    password: Annotated[str, Field(min_length=12, max_length=200)]


class EnrollCodeIn(Strict):
    location_id: Id
    register_id: Annotated[int | None, Field(strict=True, ge=1)] = None
    device_name: Annotated[str, Field(min_length=1, max_length=100)]


class ItemIn(Strict):
    sku: Annotated[str | None, Field(min_length=1, max_length=64)] = None      # none: the next free number
    name: Annotated[str, Field(min_length=1, max_length=200)]
    kind: Literal["ingredient", "finished", "resale", "packaging"]
    uom: Literal["kg", "l", "pcs"]
    group_id: Id | None = None


class ItemGroupIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)]
    parent_id: Id | None = None
    sort: Annotated[int, Field(strict=True, ge=0, le=1_000_000)] = 0
    active: bool = True


class ItemMoveIn(Strict):
    item_ids: Annotated[list[Id], Field(min_length=1, max_length=1000)]
    group_id: Id | None = None
    preview: bool = False


class ProductMoveIn(Strict):
    product_ids: Annotated[list[Id], Field(min_length=1, max_length=1000)]
    group_id: Id | None = None
    preview: bool = False


class GroupOrderIn(Strict):
    parent_id: Id | None = None
    ids: Annotated[list[Id], Field(min_length=1, max_length=500)]


class WarehouseIn(Strict):
    location_id: Id
    code: Annotated[str, Field(min_length=1, max_length=32)]
    name: Annotated[str, Field(min_length=1, max_length=100)]
    is_default: bool = False


class WarehouseUpdateIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    is_default: Literal[True] | None = None     # a place keeps one: make ANOTHER the default instead


class TransferLineIn(Strict):
    item_id: Id
    qty_micro: Annotated[int, Field(strict=True, ge=1, le=10**15)]


class TransferIn(Strict):
    """#14: goods from one warehouse of the company to another (at average cost)."""
    from_warehouse_id: Id
    to_warehouse_id: Id
    lines: Annotated[list[TransferLineIn], Field(min_length=1, max_length=50)]
    happened_at: datetime | None = None                       # booked later than it happened


class WriteOffLineIn(Strict):
    """An item and how much (micro base units), or a menu offer and how many portions."""
    item_id: Annotated[int | None, Field(strict=True, ge=1)] = None
    qty_micro: Annotated[int | None, Field(strict=True, ge=1, le=10**15)] = None
    product_id: Annotated[int | None, Field(strict=True, ge=1)] = None
    quantity: Annotated[int | None, Field(strict=True, ge=1, le=10_000)] = None


class WriteOffIn(Strict):
    """#60 S1: goods off the stock without a sale (spoiled, broken, staff meal ...)."""
    warehouse_id: Id
    reason: Literal["spoiled", "damaged", "expired", "staff", "sample", "other"]
    note: Annotated[str, Field(max_length=300)] | None = None
    lines: Annotated[list[WriteOffLineIn], Field(min_length=1, max_length=50)]
    happened_at: datetime | None = None


class OpeningLineIn(Strict):
    item_id: Id
    qty_micro: Annotated[int, Field(strict=True, ge=1, le=10**15)]
    value_cents: Annotated[int, Field(strict=True, ge=0, le=10**12)]
    confirm_zero_value: Annotated[bool, Field(strict=True)] = False


class OpeningPostIn(Strict):
    cutover_confirmed: Annotated[bool, Field(strict=True)]


class OpeningIn(Strict):
    warehouse_id: Id
    as_of: datetime
    source: Annotated[str, Field(min_length=1, max_length=300)]
    lines: Annotated[list[OpeningLineIn], Field(min_length=1, max_length=1000)]


class CountIn(Strict):
    """#60 S1: a stocktake of one warehouse, counted as you go; as_of = all of it was counted at that moment."""
    warehouse_id: Id
    as_of: datetime | None = None
    note: Annotated[str, Field(max_length=300)] | None = None


class CountLineIn(Strict):
    item_id: Id
    counted_qty_micro: Annotated[int | None, Field(strict=True, ge=0, le=10**15)]
    confirm_zero: bool = False
    counted_ago_s: Annotated[int, Field(strict=True, ge=0, le=7 * 86400)] = 0    # it waited for the connection this long


class CountLinesIn(Strict):
    lines: Annotated[list[CountLineIn], Field(min_length=1, max_length=1000)]


class CountOneIn(Strict):
    warehouse_id: Id
    counted_qty_micro: Annotated[int, Field(strict=True, ge=0, le=10**15)]
    confirm_zero: bool = False


class DiscountForProductIn(Strict):
    on: bool


class SupplierIn(Strict):
    code: Annotated[str, Field(min_length=1, max_length=32)]
    name: Annotated[str, Field(min_length=1, max_length=200)]


class SupplierEditIn(SupplierIn):
    was: SupplierIn                                                            # what the person saw


class ItemFields(Strict):
    """What can be corrected on goods; the unit cannot."""
    sku: Annotated[str, Field(min_length=1, max_length=64)]
    name: Annotated[str, Field(min_length=1, max_length=200)]
    kind: Literal["ingredient", "finished", "resale", "packaging"]
    group_id: Id | None


class ItemEditIn(ItemFields):
    was: ItemFields


class AllergensIn(Strict):
    """None = not checked; an empty list = checked, contains none."""
    was: Annotated[list[str], Field(max_length=14)] | None
    now: Annotated[list[str], Field(max_length=14)] | None


class ItemUseIn(Strict):
    active: Annotated[bool, Field(strict=True)]


MicroQty = Annotated[int, Field(strict=True, ge=1, le=10**15)]


class OrderLineIn(Strict):
    """Either ``qty_micro``, or ``pack_id`` + ``pack_count``, as on a purchase line."""
    item_id: Id
    qty_micro: MicroQty | None = None
    pack_id: Id | None = None
    pack_count: Annotated[int, Field(strict=True, ge=1, le=1_000_000)] | None = None
    was_on_way_micro: Annotated[int, Field(strict=True, ge=0, le=10**18)]      # what the person saw


class OrderSentIn(Strict):
    supplier_id: Id
    warehouse_id: Id
    lines: Annotated[list[OrderLineIn], Field(min_length=1, max_length=500)]


class OrderClosedIn(Strict):
    closed: bool


class DocLineIn(Strict):
    """P1: either ``qty_micro``, or ``pack_id`` + ``pack_count`` (the server derives the quantity;
    a quantity sent alongside must agree)."""
    item_id: Id
    qty_micro: MicroQty | None = None
    net_cents: Cents
    vat_rate_bp: Annotated[int, Field(strict=True, ge=0, le=10000)]
    vat_recoverable: bool = True
    pack_id: Id | None = None
    pack_count: Annotated[int, Field(strict=True, ge=1, le=1_000_000)] | None = None
    # PRODUCT CORE slice 1: the line as the supplier wrote it; remember_name = a person confirms it
    supplier_name: Annotated[str, Field(max_length=200)] | None = None
    supplier_code: Annotated[str, Field(max_length=64)] | None = None
    remember_name: bool = False
    note_id: Annotated[str, Field(max_length=36)] | None = None   # invoice of several delivery notes: whose goods


class MatchLineIn(Strict):
    name: Annotated[str, Field(max_length=200)] | None = None
    code: Annotated[str, Field(max_length=64)] | None = None
    barcode: Annotated[str, Field(max_length=32)] | None = None


class MatchIn(Strict):
    supplier_id: Id
    lines: Annotated[list[MatchLineIn], Field(min_length=1, max_length=2000)]


class PackIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=60)]
    qty_micro: MicroQty
    barcode: Annotated[str, Field(max_length=32)] | None = None
    supplier_id: Id | None = None
    supplier_sku: Annotated[str, Field(max_length=64)] | None = None


class LevelIn(Strict):
    item_id: Id
    min_qty_micro: MicroQty | None
    target_qty_micro: MicroQty | None
    was_min: MicroQty | None                                                   # what the person saw
    was_target: MicroQty | None


class LevelsIn(Strict):
    warehouse_id: Id
    lines: Annotated[list[LevelIn], Field(min_length=1, max_length=1000)]


class PackUpdateIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=60)] | None = None
    active: bool | None = None


class SupplierDocIn(Strict):
    supplier_id: Id
    doc_type: Literal["delivery_note", "invoice"]
    doc_no: Annotated[str, Field(min_length=1, max_length=64)]
    doc_date: date
    warehouse_id: Id
    lines: Annotated[list[DocLineIn], Field(min_length=1, max_length=500)]
    freight_cents: Cents = 0
    matches_document_id: Annotated[str | None, Field(max_length=36)] = None
    matches_document_ids: Annotated[list[Annotated[str, Field(max_length=36)]], Field(min_length=1, max_length=60)] | None = None
    review: bool = False   # PRODUCT CORE S2: received line by line, posted only when every line is checked
    replaces_document_id: Annotated[str | None, Field(max_length=36)] = None   # the corrected version of this draft
    paper_net_cents: Cents | None = None   # the total before VAT on the paper: checked, not stored
    order_id: Annotated[str | None, Field(max_length=36)] = None   # the goods of this purchase order


class LineCheckIn(Strict):
    status: Literal["ok", "short", "damaged", "extra"]
    received_qty_micro: Annotated[int, Field(strict=True, ge=0, le=10**15)] | None = None
    received_pack_count: Annotated[int, Field(strict=True, ge=0, le=1_000_000)] | None = None
    received_net_cents: Cents | None = None
    note: Annotated[str, Field(max_length=200)] | None = None


class SupplierCreditLineIn(Strict):
    source: Annotated[str, Field(min_length=1, max_length=64)]
    net_cents: Annotated[int, Field(gt=0, le=10**11)]


class SupplierCreditIn(Strict):
    supplier_id: Annotated[int, Field(gt=0)]
    credit_no: Annotated[str, Field(min_length=1, max_length=64)]
    credit_date: date
    lines: Annotated[list[SupplierCreditLineIn], Field(min_length=1, max_length=200)]


class ReturnIn(Strict):
    item_id: Id
    qty_micro: MicroQty
    return_no: Annotated[str, Field(min_length=1, max_length=64)]


class RecipeLineIn(Strict):
    """What is taken from stock (``qty_micro``), or the clean quantity that must be left after the loss (``clean_micro``).
    Both, as a recipe is read, only if they agree."""
    item_id: Id
    qty_micro: MicroQty | None = None
    clean_micro: MicroQty | None = None
    loss_bp: Annotated[int, Field(strict=True, ge=0, le=9000)] = 0

    @model_validator(mode="after")
    def _one_quantity(self):
        if self.qty_micro is None and self.clean_micro is None:
            raise ValueError("give qty_micro or clean_micro")
        if None not in (self.qty_micro, self.clean_micro) and self.clean_micro != inventory.clean_qty(self.qty_micro, self.loss_bp):
            raise ValueError("qty_micro and clean_micro do not agree")
        if self.taken() > 10**15:
            raise ValueError("the quantity is too large")
        return self

    def taken(self) -> int:
        return self.qty_micro if self.qty_micro is not None else inventory.with_loss(self.clean_micro, self.loss_bp)


class RecipeIn(Strict):
    product_id: Annotated[int | None, Field(strict=True, ge=1)] = None
    output_item_id: Annotated[int | None, Field(strict=True, ge=1)] = None
    lines: Annotated[list[RecipeLineIn], Field(min_length=1, max_length=100)]
    yield_micro: MicroQty = 1_000_000
    valid_from: date


class UsedInLineIn(Strict):
    recipe_id: Id
    item_id: Id
    qty_micro: MicroQty


class UsedInIn(Strict):
    lines: Annotated[list[UsedInLineIn], Field(min_length=1, max_length=1000)]


class NewSoldItemIn(Strict):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    group_id: Id | None = None


class SellItemIn(Strict):
    product_id: Id
    item_id: Id | None            # None removes the link
    as_resale: bool = False       # the item was entered as an ingredient: make it resale goods
    new_item: NewSoldItemIn | None = None      # make the stock item too (pieces, resale), in the same step

    @model_validator(mode="after")
    def _one_item(self):
        if self.new_item is not None and self.item_id is not None:
            raise ValueError("either an existing item or a new one")
        return self


class ProduceIn(Strict):
    output_item_id: Id
    warehouse_id: Id
    batches: Annotated[int, Field(strict=True, ge=1, le=10_000)]
    happened_at: datetime | None = None


class DocumentPostIn(Strict):
    """When the goods arrived, if they were on the shelf before the document is confirmed."""
    happened_at: datetime | None = None


class RecipePreviewIn(Strict):
    product_id: Annotated[int | None, Field(strict=True, ge=1)] = None
    lines: Annotated[list[RecipeLineIn], Field(min_length=0, max_length=100)]
    yield_micro: MicroQty = 1_000_000


def drawer_close_hash(drawer_id: int, counted_cents: int) -> str:
    return services._sha256(services._canonical({"drawer_id": drawer_id, "counted_cents": counted_cents}))


def _sales_csv(content, name: str, silent: list) -> Response:
    """A file of sales. ``silent`` tills may still bring some (F211): the name says it, as the file is passed on without
    the page it came from. The rows are the same either way."""
    return Response(content=content, media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}{"-poolik" if silent else ""}.csv"',
                             "X-Axar-Silent-Tills": str(len(silent))})


def _sale_out(sale: Sale) -> dict:
    return {
        "id": sale.id,
        "receipt_no": sale.receipt_no,
        "register_receipt_no": sale.register_receipt_no,
        "receipt_label": sale.receipt_label,
        "register_id": sale.register_id,
        "drawer_session_id": sale.drawer_session_id,
        "cashier_id": sale.cashier_id,
        "correlation_id": sale.correlation_id,
        "created_at": sale.created_at.isoformat(),
        "business_date": sale.business_date.isoformat(),
        "payment_method": sale.payment_method,
        "away": sale.away,
        "simulated": True,
        "total_cents": sale.total_cents,
        "net_cents": sale.net_cents,
        "vat_cents": sale.vat_cents,
        "cash_rounding_cents": sale.cash_rounding_cents,
        "cash_due_cents": sale.cash_due_cents,
        "tendered_cents": sale.tendered_cents,
        "change_cents": sale.change_cents,
        "lines": [
            {
                "line_no": ln.line_no,
                "product_id": ln.product_id,
                "sku": ln.sku,
                "name": ln.name,
                "reporting_group_path": json.loads(ln.reporting_group_path) if ln.reporting_group_path is not None else None,
                "reporting_group_source": ln.reporting_group_source,
                "unit_price_cents": ln.unit_price_cents,
                "quantity": ln.quantity,
                "gross_cents": ln.gross_cents,
                "vat_rate_bp": ln.vat_rate_bp,
                "vat_cents": ln.vat_cents,
                "net_cents": ln.net_cents,
                "extra_of": ln.extra_of,
                "combo_no": ln.combo_no, "combo_name": ln.combo_name,
            }
            for ln in sale.lines
        ],
    }


def _refund_out(r: Refund) -> dict:
    return {
        "id": r.id,
        "refund_no": r.refund_no,
        "refund_label": r.refund_label,
        "original_sale_id": r.original_sale_id,
        "original_receipt_no": r.original_sale.receipt_no,
        "register_id": r.register_id,
        "drawer_session_id": r.drawer_session_id,
        "cashier_id": r.cashier_id,
        "approved_by": r.approved_by,
        "approver_role": r.approver_role,
        "reason": r.reason,
        "correlation_id": r.correlation_id,
        "created_at": r.created_at.isoformat(),
        "business_date": r.business_date.isoformat(),
        "payment_method": r.payment_method,
        "simulated": True,
        "total_cents": r.total_cents,
        "vat_cents": r.vat_cents,
        "net_cents": r.net_cents,
        "cash_rounding_cents": r.cash_rounding_cents,
        "cash_paid_cents": r.cash_paid_cents,
        "card_refund_cents": r.card_refund_cents,
        "lines": [
            {"line_no": ln.line_no, "sale_line_id": ln.sale_line_id, "sku": ln.sku,
             "name": ln.name, "unit_price_cents": ln.unit_price_cents,
             "quantity": ln.quantity, "gross_cents": ln.gross_cents,
             "vat_rate_bp": ln.vat_rate_bp, "vat_cents": ln.vat_cents, "net_cents": ln.net_cents,
             "disposition": ln.disposition, "waste_reason": ln.waste_reason}
            for ln in r.lines
        ],
    }


def _drawer_out(d: DrawerSession) -> dict:
    return {
        "id": d.id,
        "register_id": d.register_id,
        "status": d.status,
        "opened_by": d.opened_by,
        "opened_at": d.opened_at.isoformat(),
        "opening_float_cents": d.opening_float_cents,
        "closed_by": d.closed_by,
        "closed_at": d.closed_at.isoformat() if d.closed_at else None,
        "sale_count": d.sale_count,
        "cash_sales_cents": d.cash_sales_cents,
        "refund_count": d.refund_count,
        "cash_refunds_cents": d.cash_refunds_cents,
        "cash_in_cents": d.cash_in_cents,
        "cash_out_cents": d.cash_out_cents,
        # While open: running expectation. Once closed: frozen at close.
        "expected_cents": d.expected_cents
        if d.status == "closed"
        else d.opening_float_cents + d.cash_sales_cents - d.cash_refunds_cents
             + d.cash_in_cents - d.cash_out_cents,
        "counted_cents": d.counted_cents,
        "variance_cents": d.variance_cents,
        "note": d.note,
    }


def _cash_movement_out(m: DrawerCashMovement) -> dict:
    return {
        "id": m.id, "drawer_session_id": m.drawer_session_id, "register_id": m.register_id,
        "sequence_no": m.sequence_no,
        "direction": m.direction, "amount_cents": m.amount_cents,
        "reason_code": m.reason_code, "reason_text": m.reason_text,
        "actor": m.actor, "approval_id": m.approval_id, "created_at": m.created_at.isoformat(),
    }


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    # Fail closed BEFORE touching any database.
    if settings.profile not in ("dev", "pilot"):
        raise RuntimeError(f"unknown AXAR_POS_PROFILE {settings.profile!r}")
    if settings.profile == "pilot" and settings.pilot_problems():
        raise RuntimeError("refusing to start the pilot profile: " + "; ".join(settings.pilot_problems()))
    admin_engine = make_engine(settings.admin_database_url or settings.database_url, settings.db_pool_timeout_s,
                               settings.local_key)
    engine = make_engine(settings.database_url, settings.db_pool_timeout_s) if settings.admin_database_url \
        else admin_engine
    if settings.profile == "pilot":
        try:
            verify_pilot_runtime_role(engine)
        except Exception:
            engine.dispose()
            admin_engine.dispose()
            raise
    admin_factory: sessionmaker[Session] = init_db(admin_engine)
    if settings.seed_demo_data:
        seed_demo(admin_factory)
    factory = request_factory(engine)

    if settings.demo_identity and settings.secret_key:
        # Fail closed: header identity must never coexist with real auth.
        raise RuntimeError("AXAR_POS_DEMO_IDENTITY cannot be enabled when AXAR_POS_SECRET_KEY is set")
    if settings.edge_state is not None:       # #72: go on as the till this node was set up as
        edge_setup.restore(settings, admin_factory)
    box = auth.SecretBox(settings.secret_key) if settings.secret_key else None
    # First run (no company yet, real sessions): a one-time code for /setup/,
    # shown only in the server's own output, so only whoever runs the server
    # can create the first company.
    setup_state = {"code": None}
    if box is not None and not settings.demo_identity:
        with admin_factory() as s0:
            if settings.edge_state is None and first_run.setup_needed(s0):
                setup_state["code"] = settings.setup_code or first_run.generated_code(settings.secret_key)
                banner = (f"AXAR ONE first-run setup: open /setup/ and enter the setup code "
                          f"{setup_state['code']}")
                log.warning(banner)
                print(banner, flush=True)
    setup_lock = __import__("threading").Lock()

    def setup_open() -> bool:
        """Asks the database: another process may have created the company (F81)."""
        if setup_state["code"] is None:
            return False
        with admin_factory() as s0:
            if first_run.setup_needed(s0):
                return True
        setup_state["code"] = None  # closed for good
        return False

    pepper = auth.pin_pepper(settings.secret_key)  # #81 blind PIN index; None = PIN-only login off
    # #81 O2b: this process is a till's own node with real sign-in; PINs belong to the centre.
    # With ``edge_state`` it is one from the first start, also before anybody has entered the code (#72).
    edge_identity = (settings.edge_state is not None or bool(settings.edge_device_id)) and not settings.demo_identity
    waiting = settings.edge_state is not None and settings.edge_device_id is None
    if edge_identity and not waiting and (pepper is None or not settings.central_public_key):
        raise RuntimeError("a till's node needs AXAR_POS_SECRET_KEY (its own, not the centre's) and "
                           "AXAR_POS_CENTRAL_PUBLIC_KEY")
    if edge_identity and authority.public_key(settings.secret_key) == settings.central_public_key:
        raise RuntimeError("this till has the centre's own AXAR_POS_SECRET_KEY; give it a key of its own")
    login_limiter = auth.RateLimiter(limit=20, window_s=300)

    lifespan = None
    # #81 O2b: a till's own node sends its journal to the centre by itself.
    edge_sender = edge_sync.Runner(factory, settings) if edge_identity and settings.central_sync else None
    if settings.inprocess_worker or edge_sender:
        import contextlib
        import threading

        from . import worker as _worker

        @contextlib.asynccontextmanager
        async def lifespan(app_: FastAPI):
            # Lifespan (Starlette >= 1.0 removed add_event_handler/on_event).
            stop = threading.Event()
            if edge_sender:
                edge_sender.start()

            def loop():
                wid = f"inproc:{uuid.uuid4().hex[:8]}"
                while not stop.wait(1.0):
                    try:
                        _worker.run_once(app_.state.request_factory, settings, wid)
                    except Exception:  # never kill the API; failures are recorded per consumer
                        log.exception("in-process worker round failed")

            t = threading.Thread(target=loop, daemon=True, name="axar-worker") if settings.inprocess_worker else None
            if t:
                t.start()
            try:
                yield
            finally:
                stop.set()
                if edge_sender:
                    edge_sender.stop()
                if t:
                    t.join(timeout=5)

    # No /docs or /redoc page: they run a script from another site at the till's own address (F78).
    app = FastAPI(title="AXAR POS (simulated cash)", version=__version__, lifespan=lifespan,
                  docs_url=None, redoc_url=None)
    app.router.route_class = form_once.OnceRoute
    app.state.settings = settings
    # session_factory: owner/maintenance sessions (seeding, tests, admin CLI);
    # NOT subject to RLS. request_factory: what API requests use.
    app.state.session_factory = admin_factory
    app.state.request_factory = factory
    app.state.engine = engine
    app.state.admin_engine = admin_engine

    @app.exception_handler(services.DomainError)
    async def _domain_error(_req: Request, exc: services.DomainError):
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": exc.code, "message": exc.message},
        )

    @app.exception_handler(SAPoolTimeout)
    async def _pool_busy(_req: Request, _exc: SAPoolTimeout):
        """#60 load test: every connection is busy (overload). Nothing was written - the request
        never got a connection - so the till may retry the SAME request (same Idempotency-Key):
        a recorded sale replays, an unrecorded one is created once. 503 + Retry-After says so,
        instead of an anonymous 500."""
        return JSONResponse(status_code=503, headers={"Retry-After": "2"}, content={
            "error": "server_busy",
            "message": "Server on hetkel hõivatud. Proovi mõne sekundi pärast uuesti - sama makset kaks korda ei võeta."})

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        """Request ID (trace) + one structured log line per request. No bodies,
        tokens or PINs are logged."""
        rid = request.headers.get("x-request-id", "")
        if not (8 <= len(rid) <= 64 and all(ch.isalnum() or ch in "-_" for ch in rid)):
            rid = str(uuid.uuid4())
        request.state.request_id = rid
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Request-ID"] = rid
            if request.url.path.startswith(("/api/v1/admin/safe/","/api/v1/people/","/api/v1/admin/ai/","/api/v1/admin/people/contracts","/api/v1/admin/people/work-history/","/api/v1/admin/people/team-plan","/api/v1/admin/people/team-clock","/api/v1/admin/people/access-templates")) or ("/api/v1/admin/staff/" in request.url.path and request.url.path.endswith("/people-access")) or request.url.path in ("/api/v1/admin/people/portal-invites","/api/v1/admin/people/punches","/api/v1/admin/people/clock-review","/api/v1/admin/people/team-board"):
                response.headers["Cache-Control"]="no-store"
            for name, value in browser_guard.HEADERS.items():
                response.headers.setdefault(name, value)
            worker_policy=browser_guard.ocr_worker_policy(request.url.path)
            if worker_policy is not None:
                response.headers["Content-Security-Policy"]=worker_policy
            return response
        finally:
            route = request.scope.get("route")
            log.info(json.dumps({"event": "http", "request_id": rid, "method": request.method,
                                 "route": getattr(route, "path", request.url.path), "status": status,
                                 "ms": round((time.perf_counter() - start) * 1000, 1)}))

    def db(request: Request) -> Iterator[Session]:
        s = factory()
        s.info["correlation_id"] = getattr(request.state, "request_id", None)
        try:
            yield s
        finally:
            s.close()

    def identity(
        request: Request,
        s: Annotated[Session, Depends(db)],
        authorization: Annotated[str | None, Header()] = None,
        x_device_token: Annotated[str | None, Header()] = None,
        x_tenant_id: Annotated[str | None, Header()] = None,
        x_cashier_id: Annotated[str | None, Header()] = None,
        x_role: Annotated[str | None, Header()] = None,
        form: Annotated[tuple[str, str] | None, Depends(form_once.form_key)] = None,
    ) -> auth.Principal:
        who = person(request, s, authorization, x_device_token, x_tenant_id, x_cashier_id, x_role)
        # Recheck the *current* owner permission before any cached form answer
        # can short-circuit the route handler. A former owner cannot replay it.
        if request.url.path.startswith("/api/v1/admin/ai/"):
            ai_gateway.require_owner(who,settings)
        form_once.begin(s, request, form, tenant_id=who.tenant_id, staff_id=who.staff_id, now=settings.clock())
        return who

    def person(request: Request, s: Session, authorization: str | None, x_device_token: str | None, x_tenant_id: str | None,
               x_cashier_id: str | None, x_role: str | None) -> auth.Principal:
        if not settings.demo_identity:
            # Server-side sessions only. X-Tenant-ID / X-Cashier-ID / X-Role
            # are ignored entirely here (RFC-0002 threat: role spoofing).
            bearer = authorization[7:] if authorization and authorization.startswith("Bearer ") else None
            who = auth.resolve_session(s, bearer=bearer, device_token=x_device_token,
                                       settings=settings, now=settings.clock(),
                                       touch=request.url.path != "/api/v1/events/stream")
            s.info["actor"] = {"kind": "staff", "staff_id": who.staff_id, "device_id": who.device_id,
                               "session_id": who.session_id}
            enforce_realm(request, who)
            return who
        if not x_tenant_id or not x_cashier_id:
            raise HTTPException(401, "X-Tenant-ID and X-Cashier-ID headers required (demo identity)")
        tenant = s.get(Tenant, x_tenant_id)
        if tenant is None:
            raise HTTPException(403, "unknown tenant")
        role = x_role or "cashier"
        if role not in services.ROLES:
            raise HTTPException(403, "invalid role")
        bind_tenant(s, tenant.id)
        s.info["actor"] = {"kind": "staff", "staff_id": x_cashier_id[:64], "device_id": None, "session_id": None}
        who = auth.Principal(tenant_id=tenant.id, tenant_name=tenant.name, staff_id=x_cashier_id[:64],
                             staff_name=x_cashier_id[:64], roles=frozenset({role}), demo=True)
        enforce_realm(request, who)
        return who

    def enforce_realm(request: Request, who: auth.Principal) -> None:
        """#76: till and office sessions never cross (axar_pos/realms.py)."""
        route = request.scope.get("route")
        try:
            realms.check(request.method, getattr(route, "path", request.url.path), who.kind, who.demo)
        except realms.WrongRealm as e:
            err = services.Forbidden(str(e))
            err.code = "wrong_realm"
            raise err from None

    def need(permission: str):
        def dep(who: Annotated[auth.Principal, Depends(identity)]) -> auth.Principal:
            if not who.can(permission):
                raise services.Forbidden(f"your role may not do this ({permission})")
            return who
        return dep

    def till_register(who: auth.Principal, register_id: int) -> None:
        """Money and drawer actions: only on the register bound to this device."""
        if who.demo:
            return
        if who.device_id is None:
            raise auth.DeviceRequired("this action must be done on an enrolled till")
        if who.register_id != register_id:
            raise services.Forbidden("this device is bound to another register")

    def same_location(who: auth.Principal, location_id: int | None) -> None:
        """Till sessions see only their location's tables, bills and tickets."""
        if who.demo or who.location_id is None:
            return
        if location_id != who.location_id:
            raise services.NotFound("not found at this location")

    def client_ip(request: Request) -> str | None:
        return request.client.host if request.client else None

    Db = Annotated[Session, Depends(db)]
    Who = Annotated[auth.Principal, Depends(identity)]
    Catalog = Annotated[auth.Principal, Depends(need("catalog.read"))]
    Seller = Annotated[auth.Principal, Depends(need("sale"))]
    SalesReader = Annotated[auth.Principal, Depends(need("sales.read"))]
    DrawerUser = Annotated[auth.Principal, Depends(need("drawer"))]
    Refunder = Annotated[auth.Principal, Depends(need("refund.request"))]
    Reporter = Annotated[auth.Principal, Depends(need("reports"))]
    Waiter = Annotated[auth.Principal, Depends(need("orders"))]
    KitchenReader = Annotated[auth.Principal, Depends(need("kitchen.read"))]
    KitchenUser = Annotated[auth.Principal, Depends(need("kitchen.update"))]

    @app.get("/health")
    def health():
        return {"status": "ok", "version": __version__, "payments": "simulated-cash-only"}

    @app.get("/", include_in_schema=False)
    def ui_root():
        return RedirectResponse("/setup/" if setup_open() else "/one/", status_code=307)

    classic = (STATIC / "index.html").read_text(encoding="utf-8")
    classic_policy = {"Content-Security-Policy": browser_guard.policy_for_inline(classic)}

    @app.get("/classic", include_in_schema=False)
    def ui_classic():
        return HTMLResponse(classic, headers=classic_policy)

    # AXAR ONE cashier UI (issue #11), served same-origin so it can call the API.
    app.mount("/one", NoCacheStatic(directory=STATIC / "one", html=True), name="one")

    # #76: the till and the office are two applications with two logins.
    @app.get("/pos", include_in_schema=False)
    @app.get("/pos/", include_in_schema=False)
    def ui_pos():
        return RedirectResponse("/one/", status_code=307)

    @app.get("/office", include_in_schema=False)
    def ui_office_slash():
        return RedirectResponse("/office/", status_code=307)

    app.mount("/office", NoCacheStatic(directory=STATIC / "office", html=True), name="office")
    ocr_assets=STATIC.parent / "ocr_assets"
    if ocr_assets.is_dir():
        app.mount("/ocr-local", NoCacheStatic(directory=ocr_assets, html=False), name="ocr-local")
    app.mount("/people", NoCacheStatic(directory=STATIC / "people", html=True), name="people")
    # Neutral, DOM-only shared asset. The three application realms remain separate.
    app.mount("/ui-shared", NoCacheStatic(directory=STATIC / "shared", html=False), name="ui-shared")


    @app.get("/setup", include_in_schema=False)
    def ui_setup_slash():
        return RedirectResponse("/setup/", status_code=307)

    app.mount("/setup", NoCacheStatic(directory=STATIC / "setup", html=True), name="setup")

    def outlet_of(who: auth.Principal, s: Session, register_id: int | None) -> int | None:
        """The outlet whose prices apply: a till session's own location;
        otherwise the given register's location (demo / office preview);
        otherwise base prices."""
        if who.location_id is not None:
            return who.location_id
        if register_id is not None:
            return services.get_register(s, who.tenant_id, register_id).location_id
        return None

    @app.get("/api/v1/products")
    def products(who: Catalog, s: Db, register_id: Annotated[int | None, Query()] = None):
        """What this till may sell, at this outlet's approved prices (P1-1a)."""
        return catalog.till_catalog(s, who.tenant_id, outlet_of(who, s, register_id), settings.clock())

    @app.get("/api/v1/menu")
    def till_menu(who: Catalog, s: Db, register_id: Annotated[int | None, Query()] = None, layout_only: bool = False):
        location_id = outlet_of(who, s, register_id)
        if location_id is None:
            raise catalog.InvalidCatalog("Vali müügikoht.")
        menu_studio.ensure_location(s, who.tenant_id, location_id)
        if layout_only:
            return {"location_id": location_id, "published": menu_studio._publication_out(
                    menu_studio._publication(s, who.tenant_id, location_id))}
        return menu_studio.till_state(s, who.tenant_id, location_id, settings.clock())

    @app.get("/api/v1/registers")
    def registers(who: Catalog, s: Db):
        out = []
        for r in services.list_registers(s, who.tenant_id):
            if not who.demo and who.register_id is not None and r.id != who.register_id:
                continue  # a till sees only its own register
            d = services.get_open_drawer(s, who.tenant_id, r.id)
            out.append({
                "id": r.id, "code": r.code, "name": r.name,
                "location": {"id": r.location.id, "code": r.location.code, "name": r.location.name},
                # the cash of a till is for those who sell or see sales (owner 29.12); without the key: not told, not "closed"
                **({"open_drawer": _drawer_out(d) if d else None} if who.can("sales.read") else {}),
            })
        return out

    @app.get("/api/v1/registers/{register_id}/drawer")
    def drawer_current(register_id: int, who: SalesReader, s: Db):      # not for the kitchen (owner 29.12)
        services.get_register(s, who.tenant_id, register_id)
        d = services.get_open_drawer(s, who.tenant_id, register_id)
        return {"drawer": _drawer_out(d) if d else None}

    @app.get("/api/v1/drawer/{drawer_id}")
    def drawer_get(drawer_id: int, who: DrawerUser, s: Db):
        return _drawer_out(services.get_drawer(s, who.tenant_id, drawer_id))

    @app.post("/api/v1/drawer/open", status_code=201)
    def drawer_open(body: DrawerOpenIn, who: DrawerUser, s: Db):
        till_register(who, body.register_id)
        now = settings.clock()
        reg = services.get_register(s, who.tenant_id, body.register_id)
        if closing.is_closed(s, who.tenant_id, reg.location_id, services.business_date_for(now, settings)):
            raise closing.DayAlreadyClosed("today's business day is already closed (Z) for this place")
        # A till that may not sell opens no shift. Closing one and cash in / out stay possible: that cash is real.
        offline.guard(s, settings, who.tenant_id, now, staff_id=who.cashier_id, permission="drawer")
        d = services.open_drawer(s, who.tenant_id, body.register_id, who.cashier_id,
                                 body.opening_float_cents, now,
                                 before_commit=drawer_sync.hook(settings, drawer_sync.OPEN, actor=who.cashier_id, now=now))
        return _drawer_out(d)

    @app.get("/api/v1/drawer/{drawer_id}/x-report")
    def drawer_x_report(drawer_id: int, who: DrawerUser, s: Db):
        """Interim (X) report of one shift: reads only, may be printed any time."""
        d = services.get_drawer(s, who.tenant_id, drawer_id)
        till_register(who, d.register_id)
        names = _names(s, who.tenant_id)
        out = closing.x_report(s, who.tenant_id, drawer_id, settings.clock())
        out["drawer"]["opened_by_name"] = names.get(d.opened_by, d.opened_by)
        return out

    @app.post("/api/v1/drawer/{drawer_id}/close")
    def drawer_close(drawer_id: int, body: DrawerCloseIn, who: DrawerUser, s: Db,
                     x_approval_id: Annotated[str | None, Header(max_length=36)] = None):
        d0 = services.get_drawer(s, who.tenant_id, drawer_id)
        till_register(who, d0.register_id)
        now = settings.clock()
        approver = None

        def variance_allowed(sess, _d) -> bool:
            # Managers may close with a variance; others need a step-up approval
            # bound to exactly this drawer and counted amount.
            nonlocal approver
            if who.demo or who.roles & set(auth.MANAGER_ROLES):
                return True
            if not x_approval_id:
                return False
            a = auth.peek_approval(sess, who, x_approval_id, "drawer_close",
                                   drawer_close_hash(drawer_id, body.counted_cents), now)
            auth.consume_approval(sess, a.id, now)
            approver = a.approver_id
            return True

        d = services.close_drawer(s, who.tenant_id, drawer_id, who.cashier_id,
                                  body.counted_cents, body.note, now, variance_allowed=variance_allowed,
                                  before_commit=drawer_sync.hook(settings, drawer_sync.CLOSE, actor=who.cashier_id,
                                                                 now=now, approved_by=lambda: approver))
        return _drawer_out(d)

    @app.get("/api/v1/drawer/{drawer_id}/movements")
    def drawer_cash_movements(drawer_id: int, who: DrawerUser, s: Db):
        d = services.get_drawer(s, who.tenant_id, drawer_id)
        till_register(who, d.register_id)
        return [_cash_movement_out(m) for m in
                services.list_cash_movements(s, who.tenant_id, drawer_id)]

    @app.post("/api/v1/drawer/{drawer_id}/movements", status_code=201)
    def drawer_cash_move(
        drawer_id: int, body: DrawerCashMoveIn, who: DrawerUser, s: Db,
        idempotency_key: Annotated[str, Header(min_length=8, max_length=128)],
        x_approval_id: Annotated[str | None, Header(max_length=36)] = None,
    ):
        d = services.get_drawer(s, who.tenant_id, drawer_id)
        till_register(who, d.register_id)
        move_hash = services.cash_movement_hash(drawer_id, body.direction,
            body.amount_cents, body.reason_code, body.reason_text)
        # Replaying a committed command is safe without consuming the same
        # one-use manager token twice; the service checks the request hash.
        old = s.scalar(select(DrawerCashMovement).where(
            DrawerCashMovement.tenant_id == who.tenant_id,
            DrawerCashMovement.idempotency_key == idempotency_key))
        if old is not None:
            if old.request_hash != move_hash:
                raise services.IdempotencyConflict("cash movement key already used for different request")
            return _cash_movement_out(old)

        if body.direction == "out" and not (who.demo or who.roles & set(auth.MANAGER_ROLES)):
            if not x_approval_id:
                raise services.ApprovalRequired("a separate manager must approve physical cash OUT")
            approval = auth.peek_approval(s, who, x_approval_id, "drawer_cash_out", move_hash, settings.clock())
            auth.consume_approval(s, approval.id, settings.clock())
        else:
            approval = None

        now = settings.clock()
        m = services.record_cash_movement(s, who.tenant_id, drawer_id,
            direction=body.direction, amount_cents=body.amount_cents,
            reason_code=body.reason_code, reason_text=body.reason_text,
            actor=who.cashier_id, approval_id=approval.id if approval else None,
            idempotency_key=idempotency_key, now=now,
            before_commit=drawer_sync.hook(settings, drawer_sync.MOVE, actor=who.cashier_id, now=now,
                                           approved_by=lambda: approval.approver_id if approval else None))
        return _cash_movement_out(m)

    @app.put("/api/v1/registers/{register_id}/sold-out")
    def register_sold_out(register_id: int, body: SoldOutIn, who: Waiter, s: Db):
        """Mark a product sold out ("otsas") at this till's place, or available
        again. Every till of the place sees it; no money moves."""
        till_register(who, register_id)
        reg = services.get_register(s, who.tenant_id, register_id)
        state = availability.set_sold_out(s, tenant_id=who.tenant_id, location_id=reg.location_id,
                                          product_id=body.product_id, sold_out=body.sold_out,
                                          actor=who.staff_id or who.cashier_id, now=settings.clock(),
                                          device_id=who.device_id, session_id=who.session_id)
        return {"product_id": body.product_id, "location_id": reg.location_id, "sold_out": state}

    @app.get("/api/v1/registers/{register_id}/left")
    def register_left(register_id: int, who: Catalog, s: Db,
                      basket: Annotated[str, Query(max_length=4000, pattern=r"^(\d{1,9}:[1-9]\d{0,2}(,\d{1,9}:[1-9]\d{0,2})*)?$")] = ""):
        """How many more of each offer the goods at this till's place are enough for, where it is few.
        ``basket``: the counter sale being entered, as product:quantity,…; a table's bill is known to the server.
        Advice: writes nothing and refuses nothing."""
        till_register(who, register_id)
        reg = services.get_register(s, who.tenant_id, register_id)
        return {"left": portions.left(s, who.tenant_id, reg.location_id, [tuple(map(int, x.split(":"))) for x in basket.split(",") if x],
                                      register_id=reg.id, day=services.business_date_for(settings.clock(), settings))}

    def part_in(ln: SaleLineIn) -> combos.Part | None:
        return combos.Part(ln.combo.no, ln.combo.id) if ln.combo else None

    @app.post("/api/v1/sales/quote")
    def quote_sale(body: QuoteIn, who: Catalog, s: Db):
        """Non-binding server price preview for the basket. Writes nothing."""
        held, own, kept, place = {}, {}, {}, outlet_of(who, s, body.register_id)
        by_line = {}                                 # a product may be on the bill at two prices: before and after a time price
        if body.order_id is not None:
            on_bill = visible_order(s, who, body.order_id).lines
            held = {x.product_id: x.held_price_cents for ln in on_bill for x in extras.load(ln.extras)}
            held |= {ln.product_id: ln.held_price_cents for ln in on_bill}
            by_line = {ln.id: {**held, **{x.product_id: x.held_price_cents for x in extras.load(ln.extras)}, ln.product_id: ln.held_price_cents} for ln in on_bill}
            for ln in on_bill:                       # a combo on the bill keeps the cents it was put there with (F62)
                if ln.combo_version_id:
                    kept.setdefault((ln.combo_no, ln.product_id), []).append(combos.of_line(ln))
            own = {(ln.product_id, x.product_id): x.pct for ln in on_bill if ln.discount_pct for x in extras.load(ln.extras)}
        lines = [services.LineRequest(ln.product_id, ln.quantity, ln.unit_price_cents, ln.note,
                                      ln.discount_pct, ln.discount_reason, held_price_cents=by_line.get(ln.line_id, held).get(ln.product_id),
                                      extras=tuple(extras.Extra(x, "", by_line.get(ln.line_id, held).get(x), pct=own.get((ln.product_id, x))) for x in ln.extras),
                                      combo=(kept[ln.combo.no, ln.product_id].pop(0) if ln.combo and kept.get((ln.combo.no, ln.product_id)) else part_in(ln)))
                 for ln in body.lines]
        def ask(d: QuoteDiscountIn) -> discounts.Asked:
            return discounts.asked(s, who.tenant_id, place, **d.model_dump())
        if body.order_id is None and (body.discount is not None or any(ln.own for ln in body.lines)):
            lines = discounts.previewed(s, who.tenant_id, lines, ask(body.discount) if body.discount else None,
                                        {i: ask(ln.own) if ln.own.pct else None for i, ln in enumerate(body.lines) if ln.own},
                                        location_id=place, now=settings.clock())
        return services.quote_cash_sale(s, tenant_id=who.tenant_id, lines=lines, settings=settings, now=settings.clock(), location_id=place)

    @app.post("/api/v1/sales/cash")
    def create_cash_sale(
        body: CashSaleIn,
        who: Seller,
        s: Db,
        idempotency_key: Annotated[str, Header(min_length=8, max_length=128)],
    ):
        till_register(who, body.register_id)
        sess_now = settings.clock()
        # read before the sale takes the tenant receipt counter (held until commit)
        ticket_plan = orders.CounterTicketPlan(s, who.tenant_id, body.register_id,
                                               [ln.product_id for ln in body.lines])
        sale, replayed = services.create_cash_sale(
            s,
            tenant_id=who.tenant_id,
            register_id=body.register_id,
            cashier_id=who.cashier_id,
            idempotency_key=idempotency_key,
            lines=[services.LineRequest(ln.product_id, ln.quantity, ln.unit_price_cents, ln.note,
                                        extras=tuple(extras.Extra(x, "") for x in ln.extras), combo=part_in(ln)) for ln in body.lines],
            tendered_cents=body.tendered_cents,
            expected_total_cents=body.expected_total_cents,
            away=body.away,
            settings=settings,
            now=sess_now,
            actor_device_id=who.device_id,
            actor_session_id=who.session_id,
            refuse_sold_out=True,
            # #68 P0: the counter ticket is written in the sale's own transaction
            before_commit=lambda sess, sale: ticket_plan.write(sess, sale, sess_now),
        )
        return JSONResponse(
            status_code=200 if replayed else 201,
            content=_sale_out(sale),
            headers={"Idempotent-Replayed": "true" if replayed else "false"},
        )

    @app.get("/api/v1/sales")
    def sales(who: SalesReader, s: Db, business_date: date | None = None,
              receipt: Annotated[str | None, Query(max_length=32)] = None):
        # #48: ?receipt= finds a receipt on any day (a customer returns it later).
        found = (services.find_sales_by_receipt(s, who.tenant_id, receipt) if receipt is not None
                 else services.list_sales(s, who.tenant_id, business_date))
        return [_sale_out(x) for x in found
                if who.location_id is None or x.register.location_id == who.location_id]

    def visible_sale(s: Session, who: auth.Principal, sale_id: str):
        sale = services.get_sale(s, who.tenant_id, sale_id)
        same_location(who, sale.register.location_id)
        return sale

    @app.get("/api/v1/sales/{sale_id}")
    def sale(sale_id: str, who: SalesReader, s: Db):
        sale = visible_sale(s, who, sale_id)
        out = _sale_out(sale)
        state = services.refund_state(s, who.tenant_id, sale.id)
        modes = services.refund_stock_modes(s, who.tenant_id, sale)
        for ln_out, ln in zip(out["lines"], sale.lines):
            alloc = state.get(ln.id)
            ln_out["refunded_quantity"] = alloc.refunded_quantity if alloc else 0
            ln_out["refund_stock_mode"] = modes.get(ln.line_no)
        # #48: the till asks for a manager's PIN only when needed; the server decides anyway.
        out["refund_free_left_cents"] = (
            services.free_refund_left(s, who.tenant_id, sale.id, who.staff_id, settings.clock())
            if sale.payment_method in services.FREE_REFUND_METHODS and not who.demo else 0)
        out["refund_at"] = services.refund_till(s, who.tenant_id, sale)     # said before anyone counts out money
        return out

    @app.post("/api/v1/sales/{sale_id}/refunds")
    def create_refund(
        sale_id: str,
        body: CashRefundIn,
        who: Refunder,
        s: Db,
        idempotency_key: Annotated[str, Header(min_length=8, max_length=128)],
        x_approval_id: Annotated[str | None, Header(max_length=36)] = None,
    ):
        till_register(who, body.register_id)
        if not who.demo:
            visible_sale(s, who, sale_id)
        now = settings.clock()
        lines = [services.RefundLineRequest(x.line_no, x.quantity, x.disposition, x.waste_reason) for x in body.lines]
        role, approved_by, before_commit = who.role, None, None
        sale = services.get_sale(s, who.tenant_id, sale_id)
        sale_method = sale.payment_method
        card = sale_method in ("card", "mixed")
        if body.simulate is not None and not card:
            raise services.InvalidRefund("simulate applies to card and mixed refunds only")
        existing = (services._find_refund_by_key(s, who.tenant_id, idempotency_key)
                    or card_refunds.attempt_by_key(s, who.tenant_id, idempotency_key))
        if existing is None:
            services.require_refund_here(s, who.tenant_id, sale)
        if not who.demo:
            if existing is not None:   # replay / retry: the approval was consumed by the original
                role, approved_by = existing.approver_role, existing.approved_by
            elif (x_approval_id is None and sale_method in services.FREE_REFUND_METHODS
                  and who.staff_id and services.refund_free_cents(s, who.tenant_id) > 0):
                # #48: within the POS limit the cashier refunds alone; the sum per sale is
                # checked in the refund's own transaction (above it: 403 approval_required).
                role, approved_by = services.FREE_REFUND_ROLE, who.staff_id or who.cashier_id

                def before_commit(sess, refund):
                    services.check_free_refund(sess, refund)
            else:
                req_hash = services._refund_request_hash(sale_id, body.register_id, lines, body.reason)
                a = auth.peek_approval(s, who, x_approval_id, "refund", req_hash, now)
                role, approved_by = a.approver_role, a.approver_id

                def before_commit(sess, _refund, approval_id=a.id):
                    auth.consume_approval(sess, approval_id, now)
        create = services.create_cash_refund
        if sale_method == "transfer":      # #48: credit note on the sale's unpaid invoice, no money moves
            create = functools.partial(services.create_cash_refund, method="transfer")
        if card:
            create = functools.partial(card_refunds.create_card_refund, simulate=body.simulate or "approved")
        refund, replayed = create(
            s,
            tenant_id=who.tenant_id,
            register_id=body.register_id,
            cashier_id=who.cashier_id,
            role=role,
            sale_id=sale_id,
            idempotency_key=idempotency_key,
            lines=lines,
            reason=body.reason,
            settings=settings,
            now=now,
            approved_by=approved_by,
            actor_device_id=who.device_id,
            actor_session_id=who.session_id,
            before_commit=before_commit,
        )
        return JSONResponse(
            status_code=200 if replayed else 201,
            content=_refund_out(refund),
            headers={"Idempotent-Replayed": "true" if replayed else "false"},
        )

    @app.get("/api/v1/sales/{sale_id}/refunds")
    def sale_refunds(sale_id: str, who: SalesReader, s: Db):
        visible_sale(s, who, sale_id)
        return [_refund_out(r) for r in services.list_refunds(s, who.tenant_id, sale_id=sale_id)]

    @app.get("/api/v1/refunds/{refund_id}")
    def refund_get(refund_id: str, who: SalesReader, s: Db):
        refund = services.get_refund(s, who.tenant_id, refund_id)
        same_location(who, refund.register.location_id)
        return _refund_out(refund)

    @app.get("/api/v1/refunds/{refund_id}/receipt.txt", response_class=PlainTextResponse)
    def refund_receipt(refund_id: str, who: SalesReader, s: Db):
        refund = services.get_refund(s, who.tenant_id, refund_id)
        same_location(who, refund.register.location_id)
        return services.render_refund_receipt_text(refund, who.tenant_name, settings)

    @app.get("/api/v1/sales/{sale_id}/receipt.txt", response_class=PlainTextResponse)
    def receipt(sale_id: str, who: SalesReader, s: Db):
        sale = visible_sale(s, who, sale_id)
        staff = s.scalar(select(auth.Staff).where(auth.Staff.tenant_id == who.tenant_id,
                                                  auth.Staff.id == sale.cashier_id))
        return services.render_receipt_text(sale, who.tenant_name, settings,
                                            cashier_name=auth.name_at(s, staff, sale.created_at) if staff else None)

    @app.get("/api/v1/reports/daily")
    def daily(who: Reporter, s: Db, business_date: date | None = None):
        # The report is tenant-wide: only owners and tenant-wide managers.
        if not who.demo and "owner" not in who.roles and None not in who.location_ids:
            raise services.Forbidden("the tenant-wide report needs an owner or tenant-wide manager")
        bdate = business_date or services.business_date_for(settings.clock(), settings)
        return services.daily_summary(s, who.tenant_id, bdate)

    # ------------------------------------------------- tables / orders / kitchen

    def bills_out(o) -> list[dict]:
        """The unpaid bills of this bill's table with what each still owes; [] while the table has only one."""
        s = object_session(o)
        there = orders.bills_at(s, o.tenant_id, [o.table_id]).get(o.table_id, [])
        now = settings.clock()
        return [{"id": x.id, "version": x.version, "status": x.status, "item_count": sum(ln.quantity for ln in x.lines),
                 "remaining_cents": payments.bill_state(s, o.tenant_id, x, now, settings).remaining}
                for x in there] if len(there) > 1 else []

    def order_out(o) -> dict:
        # Product names/prices are resolved client-side from the catalog;
        # amounts come from the server quote and the sale.
        limits = discounts.Limits(object_session(o), o.tenant_id, o.location_id)
        combo_ids = combos.ids_of(object_session(o), o.tenant_id, {ln.combo_version_id for ln in o.lines} - {None})
        return {
            "id": o.id, "table_id": o.table_id, "table_name": o.table.name, "status": o.status,
            "version": o.version, "opened_by": o.opened_by, "sale_id": o.sale_id, "merged_into": o.merged_into,
            "created_at": o.created_at.isoformat(), "updated_at": o.updated_at.isoformat(),
            "fired_course": o.fired_course, "away": o.away, "guests": orders.guests_of(object_session(o), o), "part_of": o.part_of, "bills": bills_out(o),
            "lines": [{"line_id": ln.id, "product_id": ln.product_id, "quantity": ln.quantity, "sent_quantity": ln.sent_quantity,
                       "unit_price_cents": ln.unit_price_cents, "held_price_cents": ln.held_price_cents, "note": ln.note,
                       "at_time_price": ln.held_price_cents is not None and limits.timed(ln),
                       "discount_pct": ln.discount_pct, "discount_reason": ln.discount_reason,
                       "discount_text": ln.discount_text, "discount_name": ln.discount_name, "course": ln.course,
                       "combo": {"no": ln.combo_no, "id": combo_ids[ln.combo_version_id], "name": ln.combo_name,
                                 "off_cents": ln.combo_off_cents} if ln.combo_version_id else None,
                       "extras": [{"product_id": x.product_id, "name": x.name, "held_price_cents": x.held_price_cents}
                                  for x in extras.load(ln.extras)], "held": orders.held(o, ln)}
                      for ln in o.lines],
            # the till shows the manager PIN fields above this line discount (owner 07.12)
            "discount_free_pct": orders.discount_free_pct(object_session(o), o.tenant_id),
        }

    def ticket_out(t, kitchen_id: int | None = None, kitchens: dict | None = None, places: dict | None = None) -> dict:
        """With ``kitchen_id`` (owner 08.12) only that kitchen's lines (and unrouted ones) and
        that kitchen's own status; ``ticket_status`` is the whole order's."""
        if kitchens is None:
            kitchens = {k.id: k for k in object_session(t).scalars(
                select(Kitchen).where(Kitchen.tenant_id == t.tenant_id))}
        if places is None:
            places = orders.ticket_places(object_session(t), t.tenant_id, [t])
        # F66: the tables the food goes to now. The ticket keeps its first table while anything is
        # for it; units for another table are their own row.
        at = {ln.id: places.get(ln.id) or [(t.table_name, ln.quantity)] for ln in t.lines}
        names = [name for ln in t.lines for name, _q in at[ln.id]]
        table_name = t.table_name if t.table_name in names or not names else names[0]
        lines = [ln for ln in t.lines if kitchen_id is None or ln.kitchen_id in (kitchen_id, None)]
        mine_done = bool(lines) and all(ln.ready_at is not None for ln in lines)
        mine_started = any((ln.started_at or ln.crossed_at) is not None and ln.ready_at is None for ln in lines)
        status = t.status if kitchen_id is None or t.status == "served" else (
            "ready" if t.status == "ready" or mine_done else "in_progress" if mine_started else "new")
        guests = orders.ticket_guests(object_session(t), t)
        return {"id": t.id, "ticket_no": t.ticket_no, "order_id": t.order_id, "table_name": table_name,
                "moved_from": t.table_name if table_name != t.table_name else None,
                "status": status, "ticket_status": t.status, "created_at": t.created_at.isoformat(),
                "ready_at": t.ready_at.isoformat() if t.ready_at else None,
                "express": t.kind == "counter", "away": t.away, "guests": guests, "void": t.kind == "void", "sale_id": t.sale_id,
                "lines": [{"line_id": ln.id, "product_id": ln.product_id, "name": ln.name, "quantity": quantity,
                           "station": ln.station, "note": ln.note, "extras": ln.extras, "combo": ln.combo_name, "kitchen_id": ln.kitchen_id, "course": ln.course,
                           "kitchen": kitchens[ln.kitchen_id].name if ln.kitchen_id in kitchens else None,
                           "printer": kitchens[ln.kitchen_id].printer_name if ln.kitchen_id in kitchens else None,
                           "to_table": table if table != table_name else None,
                           "ready": ln.ready_at is not None,
                           "crossed": ln.crossed_at is not None,
                           "started": (ln.started_at or ln.crossed_at) is not None} for ln in lines for table, quantity in at[ln.id]]}

    @app.get("/api/v1/tables")
    def tables(who: Waiter, s: Db):
        mine = [t for t in orders.list_tables(s, who.tenant_id) if who.location_id is None or t.location_id == who.location_id]
        bills = orders.bills_at(s, who.tenant_id, [t.id for t in mine])
        states = orders.floor_states(s, who.tenant_id, [o for there in bills.values() for o in there])
        rows = [(t, bills.get(t.id, [])) for t in mine]

        def at_a_glance(there: list) -> dict:
            all_ = [states[o.id] for o in there]          # a guest's own bill never hides what the table waits for
            return {"state": next(w for w in ("ready", "kitchen", "open") if any(x["state"] == w for x in all_)),
                    "cooking": any(x["cooking"] for x in all_), "partly_paid": any(x["partly_paid"] for x in all_)}
        return [{"id": t.id, "code": t.code, "name": t.name, "location_id": t.location_id,
                 "seats": t.seats, "map_row": t.map_row, "map_col": t.map_col,
                 "open_order": None if not there else {
                     "id": there[0].id, "version": there[0].version, "status": there[0].status,
                     "item_count": sum(ln.quantity for o in there for ln in o.lines), "bills": len(there), "guests": there[0].guests,
                     "versions": {o.id: o.version for o in there},      # a till sees that ANY bill of the table changed
                     **at_a_glance(there), "opened_at": min(o.created_at for o in there).isoformat()}} for t, there in rows]

    @app.get("/api/v1/open-bills")
    def open_bills_here(who: Waiter, s: Db):
        """Bills open in this place, oldest first, with what each still owes. Read-only."""
        places = None if who.location_id is None else {who.location_id}
        return open_bills.out([r for r in open_bills.rows(s, who.tenant_id, settings.clock(), settings, places) if not r["counter"]])

    @app.post("/api/v1/tables/{table_id}/order")
    def table_order(table_id: int, who: Waiter, s: Db):
        """Get-or-create the table's open order (idempotent by design)."""
        same_location(who, orders.get_table(s, who.tenant_id, table_id).location_id)
        return order_out(orders.open_order(s, who.tenant_id, table_id, who.cashier_id, settings.clock()))

    @app.post("/api/v1/registers/{register_id}/express-order")
    def express_order(register_id: int, who: Seller, s: Db):
        """Day simulation S1: the express sale's card / split payment. Get-or-create
        the open order on this register's hidden express table; the till then sets
        its lines and pays it through the normal bill flow."""
        till_register(who, register_id)
        reg = services.get_register(s, who.tenant_id, register_id)
        same_location(who, reg.location_id)
        t = orders.express_table(s, who.tenant_id, reg)
        return order_out(orders.open_order(s, who.tenant_id, t.id, who.cashier_id, settings.clock()))

    @app.get("/api/v1/orders/{order_id}")
    def order_get(order_id: str, who: Waiter, s: Db):
        return order_out(visible_order(s, who, order_id))

    def visible_order(s: Session, who: auth.Principal, order_id: str):
        o = orders.get_order(s, who.tenant_id, order_id)
        same_location(who, o.location_id)
        return o

    @app.put("/api/v1/orders/{order_id}/lines")
    def order_lines(order_id: str, body: OrderLinesIn, who: Waiter, s: Db):
        visible_order(s, who, order_id)
        o = orders.set_lines(s, who.tenant_id, order_id, body.version,
                             [(x.product_id, x.quantity, x.unit_price_cents, x.note, x.course, x.line_id, x.extras,
                               (x.combo.id, x.combo.no) if x.combo else 0 if "combo" in x.model_fields_set else None)
                              for x in body.lines],
                             settings.clock(), away=body.away, day=services.business_date_for(settings.clock(), settings))
        return order_out(o)

    @app.post("/api/v1/orders/{order_id}/void")
    def order_void(order_id: str, body: OrderVoidIn, who: Waiter, s: Db,
                   idempotency_key: Annotated[str, Header(min_length=8, max_length=128)],
                   x_approval_id: Annotated[str | None, Header(max_length=36)] = None):
        """Void a SENT item (owner 07.12): reason + a different manager's PIN approval,
        unless the person is a manager. The kitchen gets a void ticket."""
        visible_order(s, who, order_id)
        now = settings.clock()
        approved_by, approval_id, before_commit = None, None, None
        if who.demo or who.roles & set(auth.MANAGER_ROLES):
            approved_by = who.staff_id or who.cashier_id
        else:
            replay = s.scalar(select(KitchenTicket.id).where(KitchenTicket.tenant_id == who.tenant_id,
                                                             KitchenTicket.idempotency_key == idempotency_key))
            if replay is None:   # a replay was approved (and the approval consumed) the first time
                a = auth.peek_approval(s, who, x_approval_id, "order_void",
                                       orders.void_request_hash(order_id, body.product_id, body.quantity,
                                                                body.reason_code, body.reason_text, body.line_id), now)
                approved_by, approval_id = a.approver_id, a.id

                def before_commit(sess, approval_id=a.id):
                    auth.consume_approval(sess, approval_id, now)
        v, ticket, replayed = orders.void_sent(
            s, who.tenant_id, order_id, body.version, product_id=body.product_id, line_id=body.line_id, quantity=body.quantity,
            reason_code=body.reason_code, reason_text=body.reason_text, actor=who.staff_id or who.cashier_id,
            approved_by=approved_by, approval_id=approval_id, idempotency_key=idempotency_key, now=now,
            before_commit=before_commit)
        return JSONResponse(status_code=200 if replayed else 201, headers={"Idempotent-Replayed": str(replayed).lower()},
                            content={"void": {"id": v.id, "product_id": v.product_id, "name": v.name,
                                              "quantity": v.quantity, "reason_code": v.reason_code,
                                              "reason_text": v.reason_text, "voided_by": v.voided_by,
                                              "approved_by": v.approved_by, "created_at": v.created_at.isoformat()},
                                     "ticket": ticket_out(ticket),
                                     "order": order_out(orders.get_order(s, who.tenant_id, order_id))})

    def discount_word(s: Session, who, order, body, approval_id: str | None, now: datetime, action: str, request_hash):
        """What is asked for and who stands behind it: a named discount as OFFICE says, any other up to the POS limit
        the seller, above it a manager. (ask, approved_by, before_commit)"""
        if body.pct is None:
            return None, None, None
        if body.reason_code is None and body.discount_id is None:
            raise services.InvalidDiscount("a discount needs a reason")
        ask = discounts.asked(s, who.tenant_id, order.location_id, discount_id=body.discount_id, pct=body.pct,
                              reason_code=body.reason_code, reason_text=body.reason_text)
        asks = body.pct > orders.discount_free_pct(s, who.tenant_id) if ask.needs_manager is None else ask.needs_manager
        if not asks:
            return ask, None, None
        if who.demo or who.roles & set(auth.MANAGER_ROLES):
            return ask, who.staff_id or who.cashier_id, None
        a = auth.peek_approval(s, who, approval_id, action, request_hash(), now)
        return ask, a.approver_id, lambda sess, used=a.id: auth.consume_approval(sess, used, now)

    @app.get("/api/v1/discounts")
    def till_discounts(who: Catalog, s: Db, register_id: Annotated[int | None, Query()] = None):
        """The named discounts this till may choose from, and the products each is for (null = all)."""
        return discounts.at_till(s, who.tenant_id, outlet_of(who, s, register_id))

    @app.put("/api/v1/orders/{order_id}/discount")
    def bill_discount(order_id: str, body: BillDiscountIn, who: Waiter, s: Db,
                      x_approval_id: Annotated[str | None, Header(max_length=36)] = None):
        """% off the whole bill (owner 29.12), also a counter sale's; each product gets what it takes. When a manager
        has to stand behind it, a DIFFERENT one approves exactly this bill as it stands, percentage and reason (single use)."""
        now, order = settings.clock(), visible_order(s, who, order_id)
        ask, approved_by, before_commit = discount_word(s, who, order, body, x_approval_id, now, "bill_discount", lambda: (
            orders.bill_discount_hash(order_id, body.version, body.pct, body.reason_code, body.reason_text, body.discount_id)))
        return order_out(orders.set_bill_discount(
            s, who.tenant_id, order_id, body.version, ask=ask, actor=who.staff_id or who.cashier_id, approved_by=approved_by,
            now=now, before_commit=before_commit))

    @app.put("/api/v1/orders/{order_id}/lines/{product_id}/discount")
    def order_discount(order_id: str, product_id: int, body: OrderDiscountIn, who: Waiter, s: Db,
                       x_approval_id: Annotated[str | None, Header(max_length=36)] = None):
        """% off one line (owner 07.12). When a manager has to stand behind it, a DIFFERENT one approves exactly this
        line, percentage and reason (single use)."""
        now, order = settings.clock(), visible_order(s, who, order_id)
        ask, approved_by, before_commit = discount_word(s, who, order, body, x_approval_id, now, "discount", lambda: (
            orders.discount_request_hash(order_id, product_id, body.pct, body.reason_code, body.reason_text, body.line_id, body.discount_id)))
        return order_out(orders.set_discount(
            s, who.tenant_id, order_id, body.version, product_id=product_id, line_id=body.line_id, ask=ask,
            actor=who.staff_id or who.cashier_id, approved_by=approved_by, now=now, before_commit=before_commit))

    @app.post("/api/v1/orders/{order_id}/move")
    def order_move(order_id: str, body: OrderMoveIn, who: Waiter, s: Db):
        """Guests changed tables: the bill moves with them (no money moves)."""
        visible_order(s, who, order_id)
        orders.get_table(s, who.tenant_id, body.table_id)
        return order_out(orders.move_order(s, who.tenant_id, order_id, body.version, table_id=body.table_id,
                                           now=settings.clock()))

    @app.put("/api/v1/orders/{order_id}/guests")
    def order_guests(order_id: str, body: OrderGuestsIn, who: Waiter, s: Db):
        """How many sit at the table: for the kitchen and for sharing the bill evenly. No money depends on it."""
        visible_order(s, who, order_id)
        return order_out(orders.set_guests(s, who.tenant_id, order_id, body.version, body.guests, settings.clock()))

    @app.post("/api/v1/orders/{order_id}/release")
    def order_release(order_id: str, body: OrderReleaseIn, who: Waiter, s: Db):
        """The table was opened by mistake: its empty bill is closed and the table is free."""
        visible_order(s, who, order_id)
        return order_out(orders.release_order(s, who.tenant_id, order_id, body.version, settings.clock()))

    @app.post("/api/v1/orders/{order_id}/delivered")
    def order_delivered(order_id: str, who: Waiter, s: Db):
        """F67: the waiter took everything ready to this table, also a guest's on a bill of their own. Safe to repeat."""
        o = visible_order(s, who, order_id)
        here = [order_id] + [x.id for x in orders.bills_at(s, who.tenant_id, [o.table_id]).get(o.table_id, []) if x.id != order_id]
        return {"order_id": order_id,
                "delivered": sum(orders.deliver_order(s, who.tenant_id, oid, who.cashier_id, settings.clock()) for oid in here)}

    @app.post("/api/v1/orders/{order_id}/split")
    def order_split(order_id: str, body: OrderSplitIn, who: Waiter, s: Db):
        """A guest's items go to another table or onto their own bill at this one (no money moves); returns
        this bill and the id of the one that got the items."""
        visible_order(s, who, order_id)
        if body.table_id is not None:
            orders.get_table(s, who.tenant_id, body.table_id)
        o, to = orders.split_order(s, who.tenant_id, order_id, body.version, table_id=body.table_id,
                                   lines=[(x.product_id, x.quantity, x.line_id) for x in body.lines],
                                   actor=who.cashier_id, now=settings.clock())
        return {**order_out(o), "split_to": to}

    @app.post("/api/v1/orders/{order_id}/split/preview")
    def order_split_preview(order_id: str, body: OrderSplitIn, who: Waiter, s: Db):
        """What the chosen items and the rest would owe. Changes nothing."""
        visible_order(s, who, order_id)
        return orders.split_order(s, who.tenant_id, order_id, body.version, table_id=None,
                                  lines=[(x.product_id, x.quantity, x.line_id) for x in body.lines],
                                  actor=who.cashier_id, now=settings.clock(), dry=True)

    @app.get("/api/v1/orders/{order_id}/bill.txt", response_class=PlainTextResponse)
    def order_bill_text(order_id: str, who: Waiter, s: Db):
        """The bill to show or print before paying (owner 29.12). Not a receipt: nothing is sold yet."""
        o = visible_order(s, who, order_id)
        return payments.render_bill_text(s, settings, o, who.tenant_name, settings.clock())

    @app.post("/api/v1/orders/{order_id}/merge")
    def order_merge(order_id: str, body: OrderMergeIn, who: Waiter, s: Db):
        """Two tables pay together: this bill's lines join the target bill (no money moves)."""
        visible_order(s, who, order_id)
        visible_order(s, who, body.target_order_id)
        return order_out(orders.merge_orders(s, who.tenant_id, order_id, body.version,
                                             target_id=body.target_order_id, target_version=body.target_version,
                                             now=settings.clock()))

    @app.post("/api/v1/orders/{order_id}/kitchen")
    def order_kitchen(order_id: str, body: OrderSendIn, who: Waiter, s: Db,
                      idempotency_key: Annotated[str, Header(min_length=8, max_length=128)]):
        visible_order(s, who, order_id)
        ticket, replayed = orders.send_to_kitchen(s, who.tenant_id, order_id, body.version,
                                                  idempotency_key, settings.clock(), register_id=who.register_id,
                                                  course=body.course)
        return JSONResponse(status_code=200 if replayed else 201, content={
            "ticket": ticket_out(ticket), "order": order_out(orders.get_order(s, who.tenant_id, order_id))},
            headers={"Idempotent-Replayed": "true" if replayed else "false"})

    @app.post("/api/v1/sales/{sale_id}/kitchen")
    def sale_kitchen(sale_id: str, who: Seller, s: Db):
        """Counter sale paid first, then made (owner 07.12). One ticket per sale; a retry replays it."""
        sale = s.scalar(select(Sale).where(Sale.id == sale_id, Sale.tenant_id == who.tenant_id))
        if sale is None:
            raise services.NotFound("sale not found")
        same_location(who, sale.register.location_id)
        ticket, replayed = orders.send_sale_to_kitchen(s, who.tenant_id, sale_id, settings.clock())
        return JSONResponse(status_code=200 if replayed else 201, content={"ticket": ticket_out(ticket)},
                            headers={"Idempotent-Replayed": "true" if replayed else "false"})

    @app.post("/api/v1/orders/{order_id}/pay-cash")
    def order_pay(order_id: str, body: PayOrderIn, who: Seller, s: Db,
                  idempotency_key: Annotated[str, Header(min_length=8, max_length=128)]):
        till_register(who, body.register_id)
        visible_order(s, who, order_id)
        sale, replayed = orders.pay_order_cash(
            s, tenant_id=who.tenant_id, order_id=order_id, expected_version=body.version,
            register_id=body.register_id, cashier_id=who.cashier_id, tendered_cents=body.tendered_cents,
            idempotency_key=idempotency_key, settings=settings, now=settings.clock(),
            actor_device_id=who.device_id, actor_session_id=who.session_id)
        return JSONResponse(status_code=200 if replayed else 201, content=_sale_out(sale),
                            headers={"Idempotent-Replayed": "true" if replayed else "false"})

    # ---------------------------------------------------------- bill payments (C3)

    def company_money(who: Annotated[auth.Principal, Depends(need("receivables"))]) -> auth.Principal:
        """F127 (owner 27.12): invoices, the bank statement and what is decided about it belong to the whole company,
        and one bank line does not say which place it is for. A place manager neither sees nor decides them."""
        if who.visible_locations() is not None:
            raise services.Forbidden("bank money is for the owner or a tenant-wide manager")
        return who

    Receivables = Annotated[auth.Principal, Depends(company_money)]

    def invoice_out(i) -> dict:
        return {"id": i.id, "invoice_no": i.invoice_no, "reference_no": i.reference_no, "order_id": i.order_id,
                "sale_id": i.sale_id, "customer_name": i.customer_name, "customer_code": i.customer_code,
                "amount_cents": i.amount_cents, "paid_cents": i.paid_cents, "credited_cents": i.credited_cents,
                "outstanding_cents": payments.invoice_open(i), "status": i.status,
                "due_date": i.due_date.isoformat(), "created_at": i.created_at.isoformat()}

    @app.get("/api/v1/orders/{order_id}/bill")
    def bill_get(order_id: str, who: Seller, s: Db):
        o = visible_order(s, who, order_id)
        return payments.bill_out(o, payments.bill_state(s, who.tenant_id, o, settings.clock(), settings))

    @app.post("/api/v1/orders/{order_id}/payments")
    def bill_pay(order_id: str, body: BillPaymentIn, who: Seller, s: Db,
                 idempotency_key: Annotated[str, Header(min_length=8, max_length=128)]):
        till_register(who, body.register_id)
        visible_order(s, who, order_id)
        common = dict(tenant_id=who.tenant_id, order_id=order_id, register_id=body.register_id,
                      expected_total_cents=body.expected_total_cents, amount_cents=body.amount_cents,
                      idempotency_key=idempotency_key, actor=who.cashier_id, settings=settings,
                      now=settings.clock())
        if body.method == "cash":
            p, replayed = payments.pay_cash(s, tendered_cents=body.tendered_cents, **common)
        elif body.method == "card":
            p, replayed = payments.pay_card(s, simulate=body.simulate, **common)
        else:
            p, replayed = payments.pay_transfer(s, customer_name=body.customer_name,
                                                customer_code=body.customer_code, due_days=body.due_days,
                                                **common)
        o = orders.get_order(s, who.tenant_id, order_id)
        bill = payments.bill_out(o, payments.bill_state(s, who.tenant_id, o, settings.clock(), settings))
        payment = next(x for x in bill["payments"] if x["id"] == p.id)
        return JSONResponse(status_code=200 if replayed else 201, content={"payment": payment, "bill": bill},
                            headers={"Idempotent-Replayed": "true" if replayed else "false"})

    @app.post("/api/v1/payments/{payment_id}/reconcile")
    def card_reconcile(payment_id: str, who: Seller, s: Db):
        """Ask the (SIMULATED) provider, through ``terminals.flow``, what happened to a card payment whose answer was lost."""
        visible_order(s, who, payments.get_payment(s, who.tenant_id, payment_id).order_id)
        p = payments.reconcile_card(s, tenant_id=who.tenant_id, payment_id=payment_id, settings=settings,
                                    now=settings.clock())
        o = visible_order(s, who, p.order_id)
        return payments.bill_out(o, payments.bill_state(s, who.tenant_id, o, settings.clock(), settings))

    class SettleIn(Strict):
        register_id: Id

    @app.post("/api/v1/orders/{order_id}/settle")
    def bill_settle(order_id: str, body: SettleIn, who: Seller, s: Db):
        """Issue the receipt for a bill its tenders already cover (after a card
        approval whose receipt could not be issued, e.g. drawer closed). Idempotent."""
        till_register(who, body.register_id)
        visible_order(s, who, order_id)
        o = payments.settle_bill(s, tenant_id=who.tenant_id, order_id=order_id, register_id=body.register_id,
                                 actor=who.cashier_id, settings=settings, now=settings.clock())
        return payments.bill_out(o, payments.bill_state(s, who.tenant_id, o, settings.clock(), settings))

    @app.get("/api/v1/receivables/invoices")
    def receivable_invoices(who: Receivables, s: Db, view: Literal["all", "open", "closed"] = "all",
                            before: Annotated[int | None, Query(ge=1, le=DB_INT_MAX)] = None,
                            limit: Annotated[int, Query(ge=1, le=200)] = 200):
        return [invoice_out(i) for i in payments.invoices(s, who.tenant_id, view=view, before=before, limit=limit)]

    @app.get("/api/v1/receivables/summary")
    def receivable_summary(who: Receivables, s: Db):
        # Due dates are calendar dates, not the till's configurable business-day cutoff.
        today = settings.clock().astimezone(ZoneInfo(settings.business_timezone)).date()
        return payments.receivables_summary(s, who.tenant_id, today)

    @app.post("/api/v1/receivables/bank-import")
    def bank_import(body: BankImportIn, who: Receivables, s: Db):
        """SANDBOX statement import (no real bank connection): match by reference."""
        return payments.import_bank_lines(
            s, tenant_id=who.tenant_id, settings=settings, now=settings.clock(),
            lines=[payments.BankLine(x.bank_tx_id, x.booked_date, x.amount_cents, x.reference, x.payer)
                   for x in body.lines])

    @app.get("/api/v1/receivables/bank-transactions")
    def bank_transactions(who: Receivables, s: Db, view: Literal["all", "review"] = "all",
                          before: Annotated[int | None, Query(ge=1, le=DB_INT_MAX)] = None,
                          limit: Annotated[int, Query(ge=1, le=200)] = 200):
        """What each imported statement line did: paid an invoice, part of it, more than it (surplus kept for a
        person) or matched nothing - and what a person decided about the rest. The office reads it back after
        an import (button audit G3)."""
        rows = payments.bank_transactions(s, who.tenant_id, limit=limit, before=before, review_only=view == "review")
        decided = payments.line_decisions(s, who.tenant_id, [t.id for t, _ in rows])
        return [bank_line_out(t, no, decided[t.id]) for t, no in rows]

    def bank_line_out(t, invoice_no: int | None, decided: list) -> dict:
        return {"id": t.id, "bank_tx_id": t.bank_tx_id, "booked_date": t.booked_date.isoformat(),
                "amount_cents": t.amount_cents, "reference": t.reference, "payer": t.payer,
                "invoice_id": t.invoice_id, "invoice_no": invoice_no, "allocated_cents": t.allocated_cents,
                "unallocated_cents": payments.line_left(t, decided), "status": t.status,
                "needs_review": payments.line_open(t, decided), "version": len(decided),
                "decisions": [{"kind": d.kind, "invoice_no": no, "amount_cents": d.amount_cents, "note": d.note,
                               "created_by": d.created_by, "created_at": d.created_at.isoformat()}
                              for d, no in decided],
                "created_at": t.created_at.isoformat()}

    LineId = Annotated[int, PathParam(ge=1, le=DB_INT_MAX)]

    @app.get("/api/v1/receivables/bank-transactions/{line_id}/invoices")
    def bank_line_invoices(line_id: LineId, who: Receivables, s: Db, q: Annotated[str, Query(max_length=100)] = ""):
        """Unpaid invoices this money may be for, likeliest first (at most 20; ``q`` searches all of them)."""
        return [invoice_out(i) for i in payments.invoices_for_line(s, who.tenant_id, line_id, q)]

    @app.post("/api/v1/receivables/bank-transactions/{line_id}/decisions")
    def bank_line_decide(line_id: LineId, body: BankLineDecisionIn, who: Receivables, s: Db,
                         idempotency_key: Annotated[str, Header(min_length=8, max_length=128)]):
        """Put the left-over money on an unpaid invoice, or close the line with a reason (moves no money)."""
        now = settings.clock()
        _, replayed = payments.decide_bank_line(
            s, tenant_id=who.tenant_id, line_id=line_id, version=body.version, invoice_id=body.invoice_id,
            amount_cents=body.amount_cents, note=body.note, idempotency_key=idempotency_key,
            actor=who.cashier_id, settings=settings, now=now,
            on_decided=lambda t, inv: changed_by(s, who, "bank.line_decided", {
                "line": t.id, "invoice": inv.invoice_no if inv else None, "cents": body.amount_cents,
                "note": body.note.strip()}, now))
        t = payments.bank_line(s, who.tenant_id, line_id)
        no = payments.invoice_no_of(s, who.tenant_id, t.invoice_id)
        return JSONResponse(status_code=200 if replayed else 201,
                            content=bank_line_out(t, no, payments.line_decisions(s, who.tenant_id, [t.id])[t.id]),
                            headers={"Idempotent-Replayed": "true" if replayed else "false"})

    @app.get("/api/v1/kitchen/tickets")
    def kitchen_tickets(who: KitchenReader, s: Db, kitchen_id: int | None = None):
        if kitchen_id is not None:
            k = s.scalar(select(Kitchen).where(Kitchen.id == kitchen_id, Kitchen.tenant_id == who.tenant_id))
            if k is None:
                raise services.NotFound("kitchen not found")
            same_location(who, k.location_id)
        names = {k.id: k for k in s.scalars(select(Kitchen).where(Kitchen.tenant_id == who.tenant_id))}
        shown = orders.list_tickets(s, who.tenant_id, who.location_id, kitchen_id)
        places = orders.ticket_places(s, who.tenant_id, shown)
        bills = orders.bills_of(s, who.tenant_id, shown)             # noqa: F841 - read at once, not one by one below
        return [ticket_out(t, kitchen_id, names, places) for t in shown]

    @app.get("/api/v1/kitchen/kitchens")
    def kitchen_kitchens(who: KitchenReader, s: Db):
        """The kitchens of this place, for the kitchen screen's "which kitchen am I" choice."""
        q = select(Kitchen).where(Kitchen.tenant_id == who.tenant_id, Kitchen.active.is_(True))
        if who.location_id is not None:
            q = q.where(Kitchen.location_id == who.location_id)
        return [{"id": k.id, "name": k.name, "printer_name": k.printer_name, "location_id": k.location_id}
                for k in s.scalars(q.order_by(Kitchen.name))]

    def _dish_day():
        return services.business_date_for(settings.clock(), settings)

    def _jpeg(s, who, picture_id: str, small: bool) -> Response:
        # a picture never changes under its id, so the device keeps it; nobody else's cache may
        return Response(dishes.picture(s, who.tenant_id, picture_id, small), media_type="image/jpeg",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400, immutable"})

    @app.get("/api/v1/kitchen/dishes")
    def kitchen_dishes(who: KitchenReader, s: Db):
        """The cook's book: every dish with a recipe, steps or a picture."""
        return dishes.book(s, who.tenant_id, _dish_day())

    @app.get("/api/v1/kitchen/dish")
    def kitchen_dish(who: KitchenReader, s: Db, product_id: int | None = None, output_item_id: int | None = None,
                     times: Annotated[int, Query(ge=1, le=10_000)] = 1):
        """How one dish is made, with the goods for that many portions. No price, no cost."""
        return dishes.for_cook(s, who.tenant_id, dishes.Dish(product_id=product_id, output_item_id=output_item_id), times, _dish_day())

    @app.get("/api/v1/kitchen/pictures/{picture_id}")
    def kitchen_picture(picture_id: str, who: KitchenReader, s: Db, small: bool = False):
        return _jpeg(s, who, picture_id, small)

    @app.get("/api/v1/kitchen/events")
    def kitchen_events(who: KitchenReader, s: Db):
        """Confirmed catering at this place from today on: what to make and how many."""
        return catering_offers.for_cooks(s, who, settings.clock().astimezone(ZoneInfo(settings.business_timezone)).date())

    @app.post("/api/v1/kitchen/tickets/{ticket_id}/ready")
    def kitchen_ready(ticket_id: str, who: KitchenUser, s: Db, body: KitchenReadyIn | None = None):
        same_location(who, orders.get_ticket(s, who.tenant_id, ticket_id).location_id)
        k, st = (body.kitchen_id, body.station) if body else (None, None)
        return ticket_out(orders.mark_ready(s, who.tenant_id, ticket_id, settings.clock(), kitchen_id=k, station=st), k)

    @app.post("/api/v1/kitchen/tickets/{ticket_id}/start")
    def kitchen_start(ticket_id: str, who: KitchenUser, s: Db, body: KitchenReadyIn | None = None):
        """Owner 08.12: "töös" – the kitchen started this ticket (its own lines)."""
        same_location(who, orders.get_ticket(s, who.tenant_id, ticket_id).location_id)
        k, st = (body.kitchen_id, body.station) if body else (None, None)
        return ticket_out(orders.start_ticket(s, who.tenant_id, ticket_id, settings.clock(), kitchen_id=k, station=st), k)

    @app.post("/api/v1/kitchen/tickets/{ticket_id}/lines/{line_id}/done")
    def kitchen_cross_off(ticket_id: str, line_id: int, body: KitchenLineIn, who: KitchenUser, s: Db):
        """One item is made, the rest still cooks; the last one makes the ticket ready."""
        same_location(who, orders.get_ticket(s, who.tenant_id, ticket_id).location_id)
        return ticket_out(orders.cross_off(s, who.tenant_id, ticket_id, line_id, settings.clock(), done=body.done,
                                           kitchen_id=body.kitchen_id, station=body.station), body.kitchen_id)

    @app.get("/api/v1/kitchen/timers")
    def kitchen_timers(who: KitchenReader, s: Db):
        """When tickets turn yellow / red on this place's kitchen screens (set in the office)."""
        q = select(Location).where(Location.tenant_id == who.tenant_id)
        if who.location_id is not None:
            q = q.where(Location.id == who.location_id)
        locs = list(s.scalars(q.limit(2)))
        loc = locs[0] if len(locs) == 1 else None      # no single place: the defaults
        return {"location_id": loc.id if loc else None, "warn_min": loc.kds_warn_min if loc else 8,
                "late_min": loc.kds_late_min if loc else 15}

    @app.post("/api/v1/kitchen/tickets/{ticket_id}/recall")
    def kitchen_recall(ticket_id: str, who: KitchenUser, s: Db, body: KitchenReadyIn | None = None):
        """Owner 08.12: "valmis" tapped by mistake – the ticket comes back on the screen."""
        same_location(who, orders.get_ticket(s, who.tenant_id, ticket_id).location_id)
        k, st = (body.kitchen_id, body.station) if body else (None, None)
        return ticket_out(orders.recall_ticket(s, who.tenant_id, ticket_id, settings.clock(), kitchen_id=k, station=st), k)

    @app.post("/api/v1/kitchen/tickets/{ticket_id}/served")
    def kitchen_served(ticket_id: str, who: KitchenUser, s: Db):
        """Owner 08.12: the ready order was handed over; its number leaves the pickup screen."""
        same_location(who, orders.get_ticket(s, who.tenant_id, ticket_id).location_id)
        return ticket_out(orders.mark_served(s, who.tenant_id, ticket_id, settings.clock()))

    @app.get("/api/v1/kitchen/pickup")
    def kitchen_pickup(who: KitchenReader, s: Db):
        """Customer display: counter order numbers being made / ready at this place."""
        return orders.pickup_board(s, who.tenant_id, who.location_id, settings.clock())

    @app.get("/api/v1/operations/{idempotency_key}")
    def operation(idempotency_key: str, who: SalesReader, s: Db):
        """Was a sale/refund with this key recorded? (tenant-scoped)"""
        return orders.operation_status(s, who.tenant_id, idempotency_key)

    # ------------------------------------------------------------ realtime (SSE)

    @app.get("/api/v1/events/stream")
    async def event_stream(
        request: Request,
        who: Who,
        s: Db,
        last_event_id: Annotated[str | None, Header()] = None,
        max_s: Annotated[int, Query(ge=1, le=300)] = 300,
        after: Annotated[int | None, Query(ge=0)] = None,
    ):
        """Server-sent events: invalidation messages (ids + versions, never
        payload data) for the caller's tenant and location, in commit order.

        Resume: ``Last-Event-ID`` (or ``?after=``) = last seen sequence; with
        neither, the stream starts at the current head and the client loads a
        snapshot first. The stream ends after ``max_s`` seconds (the client
        reconnects with its cursor), when the session ends, or when the client
        disconnects. A heartbeat comment keeps proxies from closing it.
        """
        s.close()  # do not hold a pooled connection for the life of the stream
        bearer = request.headers.get("authorization", "")[7:] or None
        device_token = request.headers.get("x-device-token")
        cursor = after if after is not None else (
            int(last_event_id) if last_event_id and last_event_id.isdigit() else None)

        def fetch(cur: int | None) -> tuple[int, list[dict]]:
            with factory() as s2:
                bind_tenant(s2, who.tenant_id)
                if cur is None:
                    return events.latest_seq(s2, who.tenant_id), []
                rows = events.events_after(s2, who.tenant_id, cur, 200)
                head = rows[-1].recorded_seq if rows else cur  # also past events hidden by location
                scope = who.visible_locations()  # current principal (refreshed on every re-check)
                return head, [events.invalidation(e, who.session_id) for e in rows
                              if scope is None or e.location_id is None or e.location_id in scope]

        def still_valid() -> bool:
            """Re-authorize with the CURRENT session state (revocation, idle,
            roles); never extends the session. The scope used for the next
            batches is the refreshed principal's."""
            nonlocal who
            if who.demo:
                return True
            with factory() as s3:
                try:
                    fresh = auth.resolve_session(s3, bearer=bearer, device_token=device_token, settings=settings,
                                                 now=settings.clock(), touch=False)
                except auth.Unauthorized:
                    return False
            if not fresh.roles:
                return False
            who = fresh
            return True

        async def gen():
            nonlocal cursor
            started = time.monotonic()
            last_beat = last_auth = started
            cursor, _ = (await run_in_threadpool(fetch, None)) if cursor is None else (cursor, [])
            yield f"retry: 2000\nevent: hello\ndata: {json.dumps({'seq': cursor})}\n\n"
            while time.monotonic() - started < max_s:
                if await request.is_disconnected():
                    return
                cursor, items = await run_in_threadpool(fetch, cursor)
                for item in items:
                    yield f"id: {item['seq']}\nevent: {item['type']}\ndata: {json.dumps(item)}\n\n"
                now_m = time.monotonic()
                if now_m - last_auth >= settings.stream_auth_recheck_s:
                    last_auth = now_m
                    if not await run_in_threadpool(still_valid):
                        yield "event: auth\ndata: {\"reason\": \"session ended\"}\n\n"
                        return
                if now_m - last_beat >= 15:
                    last_beat = now_m
                    yield ": heartbeat\n\n"
                await asyncio.sleep(settings.stream_poll_s)
            yield f"event: bye\ndata: {json.dumps({'seq': cursor})}\n\n"

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @app.get("/api/v1/admin/event-health")
    def event_health(who: Who, s: Db):
        auth.require_admin(who)
        return {"head": events.latest_seq(s, who.tenant_id), "consumers": events.consumer_health(s, who.tenant_id)}

    # ------------------------------------------- reconciliation and trace (#60)

    @app.get("/api/v1/admin/reconciliation")
    def reconciliation(who: Who, s: Db):
        """Every cross-register invariant for this tenant (read-only). Spans all
        locations, so it needs the owner or a tenant-wide manager (MFA)."""
        auth.require_admin(who)
        return reconcile.check(s, who.tenant_id)

    @app.get("/api/v1/admin/trace/sales/{sale_id}")
    def trace_sale(sale_id: str, who: Who, s: Db):
        """One sale through every register it touched (read-only)."""
        auth.require_admin(who)
        return reconcile.trace_sale(s, who.tenant_id, sale_id)

    # ------------------------------------------------------------ auth (RFC-0002)

    def require_box() -> auth.SecretBox:
        if box is None:
            raise HTTPException(503, "AXAR_POS_SECRET_KEY is not configured")
        return box

    def throttle(request: Request, what: str) -> None:
        if not login_limiter.hit(f"{what}:{client_ip(request)}"):
            raise auth.Locked("too many attempts from this address; wait a few minutes")

    def staff_out(st) -> dict:
        return {"id": st.id, "display_name": st.display_name, "active": st.active,
                "roles": [{"role": r.role, "location_id": r.location_id} for r in st.roles],
                "has_pin": st.pin_hash is not None, "login": st.login if st.credential_kind == "admin" else None,
                # #81: False = legacy PIN that PIN-only login cannot find yet
                "pin_indexed": st.pin_index is not None,
                "register_ids": sorted(g.register_id for g in st.register_grants),
                "has_back_office_login": st.password_hash is not None and st.credential_kind == "admin",
                "has_people_login": st.password_hash is not None and st.credential_kind == "people", "version": auth.staff_version(st)}

    def device_out(d) -> dict:
        return {"id": d.id, "name": d.name, "location_id": d.location_id, "register_id": d.register_id,
                "created_at": d.created_at.isoformat(), "revoked": d.revoked_at is not None,
                "last_seen_at": d.last_seen_at.isoformat() if d.last_seen_at else None}

    def session_out(sess, raw: str, st) -> dict:
        return {"token": raw, "expires_at": sess.expires_at.isoformat(), "kind": sess.kind,
                "idle_minutes": settings.till_idle_minutes if sess.kind == "till" else settings.admin_idle_minutes,
                "staff": {"id": st.id, "display_name": st.display_name}}

    def the_device(s: Session, x_device_token: str | None):
        d = auth.device_by_token(s, x_device_token)
        if d is None:
            raise auth.Unauthorized("this device is not enrolled (or was revoked)")
        return d

    @app.get("/api/v1/auth/config")
    def auth_config():
        return {"mode": "demo" if settings.demo_identity else "server",
                "back_office_login": box is not None, "timezone": settings.business_timezone}

    @app.get("/api/v1/setup")
    def setup_status():
        """Whether this installation still needs its first company (owner
        connection: the app role cannot count other tenants)."""
        return {"needed": setup_open(),
                "available": box is not None and not settings.demo_identity}

    @app.post("/api/v1/setup", status_code=201)
    def setup_run(body: SetupIn, request: Request):
        throttle(request, "setup")
        if setup_state["code"] is None:
            raise first_run.SetupClosed("this installation is already set up; sign in to the office")
        first_run.check_code(setup_state["code"], body.setup_code)
        with setup_lock, admin_factory() as s:
            if s.get_bind().dialect.name == "postgresql":
                from sqlalchemy import text as _text

                s.execute(_text("LOCK TABLE tenants IN EXCLUSIVE MODE"))
            tenant, secret = first_run.run_setup(
                s, company_name=body.company_name, location_name=body.location_name,
                register_names=body.register_names, owner_name=body.owner_name, login=body.login,
                password=body.password, box=box, pepper=pepper, now=settings.clock())
        setup_state["code"] = None  # closed for good
        return {"tenant_id": tenant.id, "company_name": tenant.name, "login": body.login,
                "totp_secret": secret,
                "otpauth_uri": auth.provisioning_uri(secret, f"{body.login}@{tenant.id}", "AXAR ONE")}

    @app.post("/api/v1/auth/devices/enroll", status_code=201)
    def enroll(body: EnrollIn, request: Request, s: Db):
        throttle(request, "enroll")
        if edge_identity:
            if settings.edge_state is None:
                raise services.Conflict("this till was set up by hand; a code cannot change it")
            raw, dev = edge_setup.run(settings, admin_factory, body.code)
            return {"device_token": raw, "device": device_out(dev)}
        if body.device_token is not None and settings.secret_key is None:
            raise HTTPException(503, "AXAR_POS_SECRET_KEY is not configured")
        dev, raw = auth.enroll_device(s, code=body.code, ip=client_ip(request), now=settings.clock(),
                                      node_token=body.device_token)
        out = {"device_token": raw, "device": device_out(dev)}
        if body.device_token is not None:
            bind_tenant(s, dev.tenant_id)
            out["node"] = edge_setup.package(s, dev, settings)
            s.commit()                       # the register's prefix, if it had none
        return out

    @app.get("/api/v1/auth/device")
    def device_info(s: Db, x_device_token: Annotated[str | None, Header()] = None):
        d = the_device(s, x_device_token)
        staff = auth.pin_staff_list(s, d)
        tenant = s.get(Tenant, d.tenant_id)
        reg = s.get(auth.Register, d.register_id) if d.register_id else None
        loc = s.get(auth.Location, d.location_id)
        return {"device": device_out(d), "tenant_name": tenant.name, "location_name": loc.name,
                "register_name": reg.name if reg else None, "pin_only": pepper is not None,
                # #81 fail-closed: an unbound device, or one bound to an inactive or
                # foreign register, cannot sell; the till says so before any PIN.
                "register_ready": bool(reg and reg.active and reg.location_id == d.location_id),
                # #81: with the PIN index on, the till gets NO names at all: the
                # cashier and the approving manager both type only their PIN.
                # The list remains only for a server without AXAR_POS_SECRET_KEY.
                "staff": [] if pepper is not None else
                [{"id": x.id, "display_name": x.display_name,
                  "can_approve": bool(auth.roles_at(x, d.location_id) & set(auth.MANAGER_ROLES))}
                 for x in staff]}

    @app.post("/api/v1/auth/pin-login")
    def pin_login(body: PinLoginIn, request: Request, s: Db,
                  x_device_token: Annotated[str | None, Header()] = None):
        d = the_device(s, x_device_token)
        if edge_identity:
            if body.staff_id is not None:
                raise auth.PinOnlyMode("this till signs in with the PIN only")
            return session_out(*edge_login.pin_login(s, device=d, device_token=x_device_token, pin=body.pin, settings=settings,
                                                     now=settings.clock(), ip=client_ip(request), pepper=pepper))
        sess, raw, st = auth.pin_login(s, device=d, staff_id=body.staff_id, pin=body.pin, settings=settings,
                                       now=settings.clock(), ip=client_ip(request), pepper=pepper)
        out = session_out(sess, raw, st)
        if body.with_authority:
            # the mark of the PIN just checked, read before the permissions reload the person
            out["credential"] = edge_login.credential(st.pin_hash)
            out["policy"] = {"offline_limit_hours": offline.offline_limit_hours(s, d.tenant_id)}
            out["authority"] = authority.for_device(s, tenant_id=d.tenant_id, device_id=d.id,
                                                    secret_key=settings.secret_key, now=settings.clock())
        return out

    @app.post("/api/v1/auth/login")
    def password_login(body: PasswordLoginIn, request: Request, s: Db):
        throttle(request, "login")
        sess, raw, st = auth.password_login(s, tenant_id=body.tenant_id, login=body.login, password=body.password,
                                            totp=body.totp, box=require_box(), settings=settings,
                                            now=settings.clock(), ip=client_ip(request))
        return session_out(sess, raw, st)

    @app.post("/api/v1/auth/logout", status_code=204)
    def do_logout(who: Who, s: Db):
        if not who.demo:
            auth.logout(s, who, settings.clock())

    @app.get("/api/v1/auth/me")
    def me(who: Who,s: Db):
        can_team=who.demo
        if who.kind=="admin" and who.mfa and not settings.edge_device_id and not settings.edge_state:
            from . import people_access
            team_scope,_=people_access.team_scope(s,who)
            can_team=team_scope is None or bool(team_scope)
        return {"tenant_id": who.tenant_id, "tenant_name": who.tenant_name, "staff_id": who.staff_id,
                "display_name": who.staff_name, "roles": sorted(who.roles), "kind": who.kind, "mfa": who.mfa,
                "device_id": who.device_id, "location_id": who.location_id, "register_id": who.register_id,
                "permissions": sorted(p for p in auth.PERMISSIONS if who.can(p)), "demo": who.demo,
                # the office shows the activity-log tab only to whom the server will show it
                # goods, products and prices hold in every place: the office offers their forms only to these (F117)
                "whole_company": who.visible_locations() is None,
                "audit_log": "owner" in who.roles or None in who.location_ids,"people_team":can_team}

    @app.post("/api/v1/auth/approvals", status_code=201)
    def approve(body: ApprovalIn, request: Request, who: Who, s: Db,
                x_device_token: Annotated[str | None, Header()] = None):
        if who.demo:
            raise HTTPException(400, "approvals are not used in demo identity mode")
        d = the_device(s, x_device_token)
        if body.action == "refund":
            r = RefundApprovalRequest.model_validate(body.request)
            if not who.can("refund.request"):
                raise services.Forbidden("your role may not request refunds")
            services.require_refund_here(s, who.tenant_id, visible_sale(s, who, r.sale_id))
            req_hash = services._refund_request_hash(
                r.sale_id, r.register_id, [services.RefundLineRequest(x.line_no, x.quantity, x.disposition, x.waste_reason) for x in r.lines],
                r.reason)
        elif body.action == "order_void":
            r = OrderVoidApprovalRequest.model_validate(body.request)
            visible_order(s, who, r.order_id)
            req_hash = orders.void_request_hash(r.order_id, r.product_id, r.quantity, r.reason_code, r.reason_text, r.line_id)
        elif body.action == "discount":
            r = DiscountApprovalRequest.model_validate(body.request)
            visible_order(s, who, r.order_id)
            req_hash = orders.discount_request_hash(r.order_id, r.product_id, r.pct, r.reason_code, r.reason_text, r.line_id, r.discount_id)
        elif body.action == "bill_discount":
            r = BillDiscountApprovalRequest.model_validate(body.request)
            visible_order(s, who, r.order_id)
            req_hash = orders.bill_discount_hash(r.order_id, r.version, r.pct, r.reason_code, r.reason_text, r.discount_id)
        elif body.action == "drawer_close":
            r = DrawerCloseApprovalRequest.model_validate(body.request)
            req_hash = drawer_close_hash(r.drawer_id, r.counted_cents)
        else:
            r = DrawerCashMoveApprovalRequest.model_validate(body.request)
            if r.direction != "out" or not who.can("drawer"):
                raise services.Forbidden("only drawer cash-out requests can be approved")
            drawer = services.get_drawer(s, who.tenant_id, r.drawer_id)
            till_register(who, drawer.register_id)
            req_hash = services.cash_movement_hash(r.drawer_id, r.direction, r.amount_cents,
                                                   r.reason_code, r.reason_text)
        if edge_identity and body.approver_id is not None:
            raise auth.PinOnlyMode("the manager approves with the PIN only")
        try:
            a = auth.create_approval(s, who, device=d, action=body.action, request_hash=req_hash,
                                     approver_id=body.approver_id, pin=body.pin, now=settings.clock(),
                                     ip=client_ip(request), pepper=pepper,
                                     secret=edge_login.binder(s, settings, who.tenant_id) if edge_identity else None)
        except auth.InvalidCredentials as e:
            raise edge_login.PinNotKnownHere() if edge_identity else e
        return {"approval_id": a.id, "expires_at": a.expires_at.isoformat(), "approver_role": a.approver_role}

    # ------------------------------------------------- back office (MFA only)

    @app.get("/api/v1/admin/staff")
    def admin_staff(who: Who, s: Db):
        auth.require_admin(who)
        return [{**staff_out(x), "may_set_pin": auth.may_set_pin(who, x)}
                for x in s.scalars(select(auth.Staff).where(auth.Staff.tenant_id == who.tenant_id)
                                   .order_by(auth.Staff.display_name))]

    @app.post("/api/v1/admin/staff", status_code=201)
    def admin_create_staff(body: StaffIn, who: Who, s: Db):
        if body.generate_pin:
            if body.pin is not None or body.register_ids is None:
                raise HTTPException(422, "generate_pin goes with register_ids and without pin")
            st, pin = auth.create_staff_ready(s, who, display_name=body.display_name,
                                              roles=[(r.role, r.location_id) for r in body.roles],
                                              register_ids=body.register_ids, now=settings.clock(), pepper=pepper)
            return {**staff_out(st), "pin": pin}       # shown ONCE, never stored in clear
        if body.register_ids is not None:
            raise HTTPException(422, "register_ids goes with generate_pin")
        st = auth.create_staff(s, who, display_name=body.display_name,
                               roles=[(r.role, r.location_id) for r in body.roles], pin=body.pin,
                               now=settings.clock(), pepper=pepper)
        return staff_out(st)

    @app.put("/api/v1/admin/staff/{staff_id}")
    def admin_change_staff(staff_id: str, body: StaffChangeIn, who: Who, s: Db):
        return staff_out(auth.change_staff(s, who, staff_id, display_name=body.display_name,
                                           roles=[(r.role, r.location_id) for r in body.roles],
                                           register_ids=body.register_ids, version=body.version, now=settings.clock()))

    @app.put("/api/v1/admin/staff/{staff_id}/pin", status_code=204)
    def admin_set_pin(staff_id: str, body: PinIn, who: Who, s: Db):
        auth.set_pin(s, who, staff_id, body.pin, settings.clock(), pepper)

    @app.post("/api/v1/admin/staff/{staff_id}/pin/generate")
    def admin_generate_pin(staff_id: str, who: Who, s: Db):
        """#81: a random unique PIN, shown ONCE to the manager who hands it over."""
        return {"pin": auth.generate_pin(s, who, staff_id, settings.clock(), pepper)}

    @app.put("/api/v1/admin/staff/{staff_id}/registers")
    def admin_register_grants(staff_id: str, body: RegisterGrantsIn, who: Who, s: Db):
        return staff_out(auth.set_register_grants(s, who, staff_id, body.register_ids, settings.clock()))

    @app.put("/api/v1/admin/staff/{staff_id}/credentials")
    def admin_credentials(staff_id: str, body: CredentialsIn, who: Who, s: Db):
        secret = auth.set_back_office_credentials(s, who, staff_id, login=body.login, password=body.password,
                                                  box=require_box(), now=settings.clock())
        # Shown ONCE so it can be added to an authenticator app; never stored in clear.
        return {"totp_secret": secret,
                "otpauth_uri": auth.provisioning_uri(secret, f"{who.tenant_id}:{body.login}")}

    @app.post("/api/v1/admin/staff/{staff_id}/deactivate")
    def admin_deactivate(staff_id: str, who: Who, s: Db):
        return staff_out(auth.deactivate_staff(s, who, staff_id, settings.clock()))

    @app.post("/api/v1/admin/staff/{staff_id}/return")
    def admin_return(staff_id: str, who: Who, s: Db):
        st, pin = auth.return_staff(s, who, staff_id, settings.clock(), pepper)
        return {**staff_out(st), "pin": pin}           # shown ONCE, never stored in clear

    @app.post("/api/v1/admin/enrollment-codes", status_code=201)
    def admin_enroll_code(body: EnrollCodeIn, who: Who, s: Db):
        ec, code = auth.create_enrollment_code(s, who, location_id=body.location_id, register_id=body.register_id,
                                               device_name=body.device_name, now=settings.clock())
        return {"code": code, "expires_at": ec.expires_at.isoformat()}

    @app.get("/api/v1/admin/devices")
    def admin_devices(who: Who, s: Db):
        auth.require_admin(who)
        return [device_out(d) for d in s.scalars(select(auth.Device).where(auth.Device.tenant_id == who.tenant_id))
                if "owner" in who.roles or None in who.location_ids or d.location_id in who.location_ids]

    # ------------------------------------------- shifts / drawer history (office)

    def _names(s: Session, tenant_id: str) -> dict[str, str]:
        return dict(s.execute(select(auth.Staff.id, auth.Staff.display_name)
                              .where(auth.Staff.tenant_id == tenant_id)).all())

    def _shift_out(d: DrawerSession, names: dict[str, str], stranded: set[int] = frozenset()) -> dict:
        reg = d.register
        return {**_drawer_out(d), "stranded": d.id in stranded, "register": {"id": reg.id, "code": reg.code, "name": reg.name},
                "location": {"id": reg.location.id, "name": reg.location.name},
                "opened_by_name": names.get(d.opened_by, d.opened_by),
                "closed_by_name": names.get(d.closed_by, d.closed_by) if d.closed_by else None}

    @app.get("/api/v1/admin/drawers")
    def admin_drawers(who: Who, s: Db, business_date: date | None = None):
        """Every drawer session opened on a business day (local time), with its
        close figures: what the till did is viewable afterwards in OFFICE.
        A location manager sees only their locations."""
        tenant_wide = who.demo or "owner" in who.roles or None in who.location_ids
        # Office session with MFA; a location manager is checked against one of
        # their own locations and then sees only those.
        auth.require_admin(who) if tenant_wide else auth.require_admin(who, next(iter(who.location_ids), -1))
        day = business_date or services.business_date_for(settings.clock(), settings)
        rows = services.list_drawers_for_day(s, who.tenant_id, day, settings)
        if not tenant_wide:
            rows = [d for d in rows if d.register.location_id in who.location_ids]
        names = _names(s, who.tenant_id)
        stranded = drawer_sync.stranded(s, who.tenant_id, [d.id for d in rows])
        return {"business_date": day.isoformat(), "drawers": [_shift_out(d, names, stranded) for d in rows]}

    @app.post("/api/v1/admin/drawers/{drawer_id}/close")
    def admin_drawer_close(drawer_id: int, body: OfficeDrawerCloseIn, who: Who, s: Db):
        """Close a shift whose till is gone (its device is revoked). A shift of a
        working till is counted and closed on that till, never from here."""
        d = services.get_drawer(s, who.tenant_id, drawer_id)
        auth.require_admin(who, d.register.location_id)
        note = body.note.strip()
        if len(note) < 5:
            raise services.DomainError("a reason (at least 5 characters) is required")
        if d.status == "open" and d.id not in drawer_sync.stranded(s, who.tenant_id, [d.id]):
            raise ShiftHasTill("this shift belongs to a till that is still in use; close it on the till, or revoke "
                               "the device first if the till is gone")
        now = settings.clock()

        def log_it(sess: Session, row: DrawerSession) -> None:
            auth.audit(sess, now, "drawer.closed_in_office", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
                       device_id=who.device_id, session_id=who.session_id,
                       detail=f"vahetus #{row.id}, {row.register.name}: oodatud {format_eur(row.expected_cents)}, "
                              f"loetud {format_eur(row.counted_cents)}, vahe {format_eur(row.variance_cents)}")
        d = services.close_drawer(s, who.tenant_id, drawer_id, who.cashier_id, body.counted_cents, note, now,
                                  before_commit=log_it)
        return _shift_out(d, _names(s, who.tenant_id))

    @app.get("/api/v1/admin/drawers/{drawer_id}")
    def admin_drawer(drawer_id: int, who: Who, s: Db):
        """One drawer session with every cash-in / cash-out movement."""
        d = services.get_drawer(s, who.tenant_id, drawer_id)
        auth.require_admin(who, d.register.location_id)
        names = _names(s, who.tenant_id)
        return {**_shift_out(d, names), "movements": [
            {**_cash_movement_out(m), "actor_name": names.get(m.actor, m.actor)}
            for m in services.list_cash_movements(s, who.tenant_id, drawer_id)]}

    # ------------------------------------------------- day closing (Z, office)

    def _z_scope(who) -> set[int] | None:
        """None = every place of the tenant; else the manager's own places."""
        if who.demo or "owner" in who.roles or None in who.location_ids:
            auth.require_admin(who)
            return None
        auth.require_admin(who, next(iter(who.location_ids), -1))
        return {x for x in who.location_ids if x is not None}

    def _z_out(c, names: dict[str, str]) -> dict:
        return {**closing.closure_out(c), "created_by_name": names.get(c.created_by, c.created_by)}

    @app.get("/api/v1/admin/losses")
    def admin_losses(who: Who, s: Db, date_from: date | None = None, date_to: date | None = None):
        """Written-off returns and voids after the kitchen for business days date_from..date_to (button audit G9).
        Default: the current business day. A location manager sees only their own places."""
        scope = _z_scope(who)
        today = services.business_date_for(settings.clock(), settings)
        first, last = date_from or date_to or today, date_to or date_from or today
        if last < first:
            raise HTTPException(422, "date_to is before date_from")
        if (last - first).days >= losses.MAX_DAYS:
            raise HTTPException(422, f"at most {losses.MAX_DAYS} days at a time")
        return losses.losses(s, who.tenant_id, first, last, settings, scope, _names(s, who.tenant_id))

    @app.get("/api/v1/admin/today")
    def admin_today(who: Who, s: Db):
        """The office's first page: today against the same weekday up to the same time, what is sold out and
        what waits for a person. A location manager sees only their own places. Read-only."""
        scope = _z_scope(who)
        return today_page.today(s, who.tenant_id, settings.clock(), settings, scope, who.staff_id)

    @app.get("/api/v1/admin/open-bills")
    def admin_open_bills(who: Who, s: Db):
        """Every bill that is open now, counters too. A location manager sees only their own places. Read-only."""
        return open_bills.out(open_bills.rows(s, who.tenant_id, settings.clock(), settings, _z_scope(who)))

    @app.get("/api/v1/admin/search")
    def admin_search(who: Who, s: Db, q: Annotated[str, Query(max_length=100)]):
        """Products, goods, people, places and tills by name or code, a few of each, for the office's search box.
        A location manager finds only their own places and no people. Read-only."""
        return office_search.search(s, who.tenant_id, q, _z_scope(who))

    # PEOPLE management costing: initially owner-only, not a POS permission.
    def people_owner(who: Who) -> None:
        auth.require_admin(who)
        if not who.demo and "owner" not in who.roles:
            raise services.Forbidden("employee compensation and cost details are owner-only")

    def people_save(s, fn):
        try:
            row = fn()
            s.commit()
            return row
        except IntegrityError:
            s.rollback()
            raise services.Conflict("PEOPLE evidence changed; refresh and retry with the same request key") from None

    from . import people_portal, people_punch_store, people_punch_review, people_team, people_access, people_delegated_time, people_access_templates

    @app.get("/api/v1/people/punches")
    def people_punch_status(who: Who,s: Db):
        return people_punch_store.self_status(s,who,settings)

    @app.post("/api/v1/people/punches",status_code=201)
    def people_punch_save(body: people_punch_store.PunchIn, who: Who, s: Db):
        row=people_save(s,lambda:people_punch_store.record(s,who,body,settings))
        return people_punch_store.out(row)

    @app.get("/api/v1/admin/people/punches")
    def people_punch_raw_list(who: Who, s: Db, day: date | None=None):
        portal_enabled()
        people_owner(who)
        business_day=day or services.business_date_for(settings.clock(),settings)
        start,end=people_admin.business_window(business_day,settings)
        return people_punch_store.owner_observations(s,who.tenant_id,start,end)

    @app.get("/api/v1/admin/people/team-board")
    def people_team_board(who: Who,s: Db,day: date | None=None,location_id: int | None=None):
        _z_scope(who)   # original Office role and realm ceiling
        if not who.demo:portal_enabled()
        scope,matrix=people_access.team_scope(s,who)
        now=settings.clock()
        data=people_team.board(s,who.tenant_id,day or services.business_date_for(now,settings),now,settings,scope,location_id)
        data["location_permissions"]={str(loc["id"]):(matrix or {}).get(loc["id"],{}) for loc in data["locations"]}
        if any(v.get("plan_draft") or v.get("attendance_review") for v in data["location_permissions"].values()):
            from .models import PeoplePosition
            data["jobs"]=[{"id":j.id,"name":j.name} for j in s.scalars(select(PeoplePosition).where(
                PeoplePosition.tenant_id==who.tenant_id,PeoplePosition.active.is_(True)).order_by(PeoplePosition.name,PeoplePosition.id))]
        return data

    @app.get("/api/v1/admin/people/access-templates")
    def people_access_templates_list(who: Who,s: Db):
        portal_enabled()
        return people_access_templates.listing(s,who)

    @app.post("/api/v1/admin/people/access-templates",status_code=201)
    def people_access_template_save(body:people_access_templates.TemplateIn,who: Who,s: Db):
        portal_enabled()
        return people_save(s,lambda:people_access_templates.save(s,who,body,settings.clock()))

    @app.get("/api/v1/admin/people/access-templates/{template_id}/history")
    def people_access_template_history(template_id: str,who: Who,s: Db):
        portal_enabled()
        return people_access_templates.history(s,who,template_id)

    @app.get("/api/v1/admin/staff/{staff_id}/people-access")
    def staff_people_access(staff_id:str,who:Who,s:Db):
        portal_enabled()
        return people_access.overview(s,who,staff_id)

    @app.put("/api/v1/admin/staff/{staff_id}/people-access")
    def staff_people_access_save(staff_id:str,body:people_access.PolicyIn,who:Who,s:Db):
        portal_enabled()
        return people_save(s,lambda:people_access.save(s,who,staff_id,body,settings.clock()))

    @app.get("/api/v1/admin/people/team-plan/{series_id}")
    def people_team_plan_read(series_id:str,who:Who,s:Db):
        portal_enabled()
        return people_access.read_plan(s,who,series_id)

    @app.post("/api/v1/admin/people/team-plan",status_code=201)
    def people_team_plan_save(body:people_admin.WorkIn,who:Who,s:Db):
        portal_enabled()
        return people_save(s,lambda:people_access.save_plan(s,who,body,settings.clock()))

    @app.get("/api/v1/admin/people/team-clock")
    def people_team_clock(who: Who,s: Db,day: date | None=None):
        portal_enabled()
        start,end=people_admin.business_window(day or services.business_date_for(settings.clock(),settings),settings)
        return people_delegated_time.queue(s,who,start,end)

    @app.post("/api/v1/admin/people/team-clock/review",status_code=201)
    def people_team_clock_review(body:people_punch_review.ReviewIn,who: Who,s: Db):
        portal_enabled()
        return people_save(s,lambda:people_delegated_time.review_source(s,who,body,settings.clock()))

    @app.post("/api/v1/admin/people/team-clock/approve",status_code=201)
    def people_team_clock_approve(body:people_delegated_time.ApproveIn,who: Who,s: Db):
        portal_enabled()
        return people_save(s,lambda:people_delegated_time.approve(s,who,body,settings.clock()))

    @app.get("/api/v1/admin/people/clock-review")
    def people_clock_review_list(who: Who,s: Db,day: date | None=None):
        portal_enabled()
        people_owner(who)
        start,end=people_admin.business_window(day or services.business_date_for(settings.clock(),settings),settings)
        return people_punch_review.period(s,who.tenant_id,start,end)

    @app.post("/api/v1/admin/people/clock-review",status_code=201)
    def people_clock_review_save(body: people_punch_review.ReviewIn,who: Who,s: Db):
        portal_enabled()
        people_owner(who)
        row=people_save(s,lambda:people_punch_review.save(s,who.tenant_id,body,who.staff_id,settings.clock()))
        return people_punch_review.out(row)

    def portal_enabled():
        if settings.demo_identity or settings.edge_device_id or settings.edge_state:
            raise services.Forbidden("employee portal requires central secure authentication")

    @app.post("/api/v1/admin/people/portal-invites", status_code=201)
    def people_invite(body: people_portal.InviteIn, who: Who, s: Db):
        portal_enabled()
        return people_portal.invite(s,who,body,settings.clock())

    @app.get("/api/v1/admin/people/portal-status")
    def portal_status(who: Who, s: Db):
        people_owner(who)
        return people_portal.admin_status(s,who.tenant_id)

    @app.post("/api/v1/people/activate", status_code=201)
    def people_activate(body: people_portal.ActivateIn, request: Request, s: Db):
        portal_enabled()
        throttle(request,"people-activate")
        return people_portal.activate(s,body,require_box(),settings.clock())

    @app.post("/api/v1/people/login")
    def people_login(body: people_portal.LoginIn, request: Request, s: Db):
        portal_enabled()
        throttle(request,"login")
        email=people_portal.canonical_email(body.email)
        sess,raw,st=auth.password_login(s,tenant_id=body.tenant_id,login=email,password=body.password,
           totp=body.totp,box=require_box(),settings=settings,now=settings.clock(),ip=client_ip(request),kind="people")
        return session_out(sess,raw,st)

    @app.get("/api/v1/people/schedule")
    def personal_schedule(who: Who, s: Db, date_from: date | None=None,
                          days: Annotated[int, Query(ge=1,le=31)]=7):
        portal_enabled()
        from zoneinfo import ZoneInfo
        now=settings.clock()
        day=date_from or now.astimezone(ZoneInfo(settings.business_timezone)).date()
        return people_portal.schedule(s,who,day,days,settings,now)

    @app.post("/api/v1/people/acknowledge")
    def personal_ack(body: people_portal.AckIn, who: Who, s: Db):
        portal_enabled()
        return people_portal.acknowledge(s,who,body,settings.clock())

    from . import safe_documents as safe
    from . import safe_registers as sr
    from . import safe_deviations as sdv

    @app.get("/api/v1/admin/safe/deviations")
    def safe_office_deviations(who: Who,s: Db,location_id: int|None=None):
        safe.require_owner(who)
        return sdv.listing(s,who,require_box(),location_id)

    @app.get("/api/v1/admin/safe/deviations/{observation_id}")
    def safe_office_deviation(observation_id: str,who: Who,s: Db):
        safe.require_owner(who)
        return sdv.detail(s,who,observation_id,require_box())

    @app.post("/api/v1/admin/safe/deviations/{observation_id}",status_code=201)
    def safe_office_deviation_event(observation_id: str,body: sdv.ActionIn,who: Who,s: Db):
        safe.require_owner(who)
        return people_save(s,lambda:sdv.append(s,who,observation_id,body,require_box(),settings))

    @app.get("/api/v1/people/safe/deviations")
    def safe_own_deviations(who: Who,s: Db):
        portal_enabled()
        return sdv.listing(s,who,require_box())

    @app.post("/api/v1/people/safe/deviations/{observation_id}",status_code=201)
    def safe_own_deviation_event(observation_id: str,body: sdv.ActionIn,who: Who,s: Db):
        portal_enabled()
        return people_save(s,lambda:sdv.append(s,who,observation_id,body,require_box(),settings))


    @app.post("/api/v1/admin/safe/publications",status_code=201)
    def safe_publish(body: sr.PublishIn,who: Who,s: Db):
        safe.require_owner(who)
        return people_save(s,lambda:sr.publish(s,who,body,require_box(),settings))

    @app.get("/api/v1/admin/safe/daily")
    def safe_office_daily(who: Who,s: Db,day: date|None=None,location_id: int|None=None):
        safe.require_owner(who)
        return sr.daily(s,who,require_box(),settings,day,location_id)

    @app.post("/api/v1/admin/safe/observations",status_code=201)
    def safe_office_observation(body: sr.ObservationIn,who: Who,s: Db):
        safe.require_owner(who)
        return people_save(s,lambda:sr.record(s,who,body,require_box(),settings))

    @app.get("/api/v1/people/safe/daily")
    def safe_own_daily(who: Who,s: Db):
        portal_enabled()
        return sr.daily(s,who,require_box(),settings)

    @app.post("/api/v1/people/safe/observations",status_code=201)
    def safe_own_observation(body: sr.ObservationIn,who: Who,s: Db):
        portal_enabled()
        return people_save(s,lambda:sr.record(s,who,body,require_box(),settings))


    @app.get("/api/v1/admin/safe/documents")
    def safe_documents_list(who: Who,s: Db,location_id: int|None=None):
        safe.require_owner(who)
        return safe.listing(s,who,require_box(),location_id)

    @app.post("/api/v1/admin/safe/documents",status_code=201)
    async def safe_documents_upload(request: Request,who: Who,s: Db):
        from pydantic import ValidationError
        safe.require_owner(who)
        if request.headers.get("content-type","").split(";")[0].strip().lower()!="application/json":
            raise safe.InvalidSource("SAFE source upload must be JSON")
        raw=bytearray()
        async for part in request.stream():
            if len(raw)+len(part)>safe.MAX_REQUEST:
                return JSONResponse(status_code=413,content={"error":"source_too_large","message":"SAFE source upload too large"})
            raw.extend(part)
        try:
            body=safe.Upload.model_validate_json(bytes(raw))
        except ValidationError:
            raise safe.InvalidSource("invalid SAFE source upload") from None
        return await run_in_threadpool(people_save,s,lambda:safe.upload(s,who,body,require_box(),settings.clock()))

    @app.get("/api/v1/admin/safe/documents/{document_id}")
    def safe_documents_detail(document_id: str,who: Who,s: Db):
        safe.require_owner(who)
        return safe.detail(s,who,document_id,require_box())

    @app.get("/api/v1/admin/safe/documents/{document_id}/history")
    def safe_documents_history(document_id: str,who: Who,s: Db):
        safe.require_owner(who)
        return safe.history(s,who,document_id,require_box())

    @app.get("/api/v1/admin/safe/documents/{document_id}/original")
    def safe_documents_original(document_id: str,who: Who,s: Db):
        safe.require_owner(who)
        raw=people_save(s,lambda:safe.original(s,who,document_id,require_box(),settings.clock()))
        return Response(raw,media_type="application/octet-stream",headers={
            "Content-Disposition":'attachment; filename="safe-original"',
            "X-Content-Type-Options":"nosniff","Cache-Control":"no-store"})

    from . import safe_source_pages as source_pages

    @app.get("/api/v1/admin/safe/documents/{document_id}/pages")
    def safe_document_pages(document_id: str,who: Who,s: Db,
                            start: Annotated[int, Query(ge=1,le=10000)]=1,
                            count: Annotated[int, Query(ge=1,le=8)]=8):
        safe.require_owner(who)
        box=require_box()
        def read_original():
            d=safe.doc(s,who,document_id)
            if d.media_type!="application/pdf":
                raise safe.InvalidSource("page review requires a PDF original")
            return safe.original(s,who,document_id,box,settings.clock())
        # Commit the existing read audit before slow local extraction.
        original=people_save(s,read_original)
        result=source_pages.inspect_pdf(original,start,count)
        return JSONResponse(result,headers={"Cache-Control":"no-store"})

    @app.post("/api/v1/admin/safe/documents/{document_id}/page-selection",status_code=201)
    def safe_page_selection(document_id: str,body: source_pages.PageSelection,who: Who,s: Db):
        safe.require_owner(who)
        box=require_box()
        prior,raw=people_save(s,lambda:source_pages.prepare_selection(s,who,document_id,body,box,settings.clock()))
        if prior is not None:return prior
        extracted=source_pages.selected_evidence(raw,body)
        return people_save(s,lambda:source_pages.persist_selection(s,who,document_id,body,extracted,box,settings.clock()))

    @app.post("/api/v1/admin/safe/documents/{document_id}/draft",status_code=201)
    def safe_form_draft(document_id: str,body: safe.Draft,who: Who,s: Db):
        safe.require_owner(who)
        return people_save(s,lambda:safe.save_draft(s,who,document_id,body,require_box(),settings.clock()))

    from . import people_contracts as pc

    @app.get("/api/v1/admin/people/contracts")
    def admin_contracts(who: Who,s: Db,staff_id: str | None=None):
        portal_enabled()
        return pc.listing(s,who,staff_id)

    @app.post("/api/v1/admin/people/contracts",status_code=201)
    def admin_contract_draft(body: pc.DraftIn,who: Who,s: Db):
        portal_enabled()
        r=people_save(s,lambda:pc.save_draft(s,who,body,require_box(),settings.clock()))
        return pc.out(s,r)

    @app.post("/api/v1/admin/people/contracts/transition",status_code=201)
    def admin_contract_transition(body: pc.ReviewIn,who: Who,s: Db):
        portal_enabled()
        r=people_save(s,lambda:pc.transition(s,who,body,require_box(),settings.clock()))
        return pc.out(s,r)

    @app.get("/api/v1/admin/people/contracts/{series_id}")
    def admin_contract_detail(series_id: str,who: Who,s: Db,revision: Annotated[int | None, Query(ge=1)]=None):
        portal_enabled()
        return people_save(s,lambda:pc.detail(s,who,series_id,require_box(),settings.clock(),revision))

    @app.get("/api/v1/admin/people/contracts/{series_id}/history")
    def admin_contract_history(series_id: str,who: Who,s: Db):
        portal_enabled()
        return pc.history(s,who,series_id)

    @app.get("/api/v1/people/contracts")
    def employee_contracts(who: Who,s: Db):
        portal_enabled()
        return pc.listing(s,who)

    @app.get("/api/v1/people/contracts/{series_id}")
    def employee_contract_detail(series_id: str,who: Who,s: Db):
        portal_enabled()
        return people_save(s,lambda:pc.detail(s,who,series_id,require_box(),settings.clock()))

    @app.post("/api/v1/people/contracts/acknowledge")
    def employee_contract_ack(body: pc.AckIn,who: Who,s: Db):
        portal_enabled()
        return people_save(s,lambda:pc.acknowledge(s,who,body,settings.clock()))

    from . import people_shared_cost

    from . import people_zero_work

    @app.post("/api/v1/admin/people/zero-work",status_code=201)
    def people_zero_work_review(body: people_zero_work.ZeroWorkIn,who: Who,s: Db):
        people_owner(who)
        row=people_save(s,lambda:people_zero_work.save(s,who.tenant_id,body,who.staff_id,settings.clock(),settings))
        return people_zero_work.out(row)

    @app.get("/api/v1/admin/people/shared-costs")
    def people_shared_costs(who: Who, s: Db, period: date | None=None):
        people_owner(who)
        month=period or services.business_date_for(settings.clock(),settings).replace(day=1)
        if month.day!=1: raise services.DomainError("period must start on first day of month")
        return [people_shared_cost.out(s,who.tenant_id,r) for r in people_shared_cost.latest(s,who.tenant_id,month).values()]

    @app.post("/api/v1/admin/people/shared-costs",status_code=201)
    def people_shared_cost_save(body: people_shared_cost.SharedIn,who: Who,s: Db):
        people_owner(who)
        r=people_save(s,lambda:people_shared_cost.save(s,who.tenant_id,body,who.staff_id,settings.clock()))
        return people_shared_cost.out(s,who.tenant_id,r)

    from . import people_positions

    @app.get("/api/v1/admin/people/planning-settings")
    def people_planning_get(who: Who,s: Db):
        people_owner(who)
        return people_positions.planning(s,who.tenant_id)

    @app.put("/api/v1/admin/people/planning-settings")
    def people_planning_put(body: people_positions.PlanningIn,who: Who,s: Db):
        people_owner(who)
        r=people_save(s,lambda:people_positions.save_planning(s,who.tenant_id,body,settings.clock(),who.staff_id))
        return people_positions.planning_out(r)

    @app.get("/api/v1/admin/people/positions")
    def people_positions_list(who: Who,s: Db):
        people_owner(who)
        return people_positions.list_all(s,who.tenant_id)

    @app.post("/api/v1/admin/people/positions",status_code=201)
    def people_position_create(body: people_positions.CreateIn,who: Who,s: Db):
        people_owner(who)
        r=people_save(s,lambda:people_positions.create(s,who.tenant_id,body,settings.clock(),who.staff_id))
        return people_positions.out(r)

    @app.put("/api/v1/admin/people/positions/{position_id}")
    def people_position_change(position_id:str,body:people_positions.ChangeIn,who:Who,s:Db):
        people_owner(who)
        r=people_save(s,lambda:people_positions.change(s,who.tenant_id,position_id,body,settings.clock(),who.staff_id))
        return people_positions.out(r)

    @app.get("/api/v1/admin/people/terms")
    def people_terms(who: Who, s: Db, staff_id: str | None = None):
        people_owner(who)
        return people_admin.terms(s, who.tenant_id, staff_id)

    @app.post("/api/v1/admin/people/terms", status_code=201)
    def people_term_save(body: people_admin.TermIn, who: Who, s: Db):
        people_owner(who)
        row = people_save(s, lambda: people_admin.save_term(s, who.tenant_id, body, who.staff_id, settings.clock()))
        return people_admin.term_out(row)

    @app.get("/api/v1/admin/people/work")
    def people_work(who: Who, s: Db, business_date: date | None = None,
                    days: Annotated[int, Query(ge=1, le=31)] = 1, calendar: bool = False):
        people_owner(who)
        from datetime import timedelta
        day = business_date or services.business_date_for(settings.clock(), settings)
        if calendar:
            from datetime import datetime, time
            from zoneinfo import ZoneInfo
            tz = ZoneInfo(settings.business_timezone)
            start = datetime.combine(day, time.min, tzinfo=tz)
            end = datetime.combine(day + timedelta(days=days), time.min, tzinfo=tz)
        else:
            start, _ = people_admin.business_window(day, settings)
            _, end = people_admin.business_window(day + timedelta(days=days-1), settings)
        rows=[r for r in people_admin.latest_work(s, who.tenant_id) if r.starts_at < end and (r.ends_at is None or r.ends_at > start)]
        from . import people_positions
        ids=people_positions.linked_ids(s,who.tenant_id,[r.id for r in rows],kind="work")
        return [people_admin.work_out(r,ids.get(r.id)) for r in rows]

    @app.get("/api/v1/admin/people/work-history/{series_id}")
    def people_work_history(series_id: str, who: Who, s: Db):
        people_owner(who)
        from .models import PeopleWorkRevision
        rows=list(s.scalars(select(PeopleWorkRevision).where(PeopleWorkRevision.tenant_id==who.tenant_id,
                     PeopleWorkRevision.series_id==series_id).order_by(PeopleWorkRevision.revision.desc())))
        if not rows:raise services.NotFound("work series not found")
        return [people_admin.work_out(r) for r in rows]

    @app.post("/api/v1/admin/people/work", status_code=201)
    def people_work_save(body: people_admin.WorkIn, who: Who, s: Db):
        people_owner(who)
        row = people_save(s, lambda: people_admin.save_work(s, who.tenant_id, body, who.staff_id, settings.clock()))
        return people_admin.work_out(row)

    @app.post("/api/v1/admin/people/work-batch", status_code=201)
    def people_work_save_many(body: people_week.WorkBatchIn, who: Who, s: Db):
        people_owner(who)
        return people_week.save_many(s, who, body, settings.clock)

    @app.post("/api/v1/admin/people/clock-approve", status_code=201)
    def people_clock_approve(body: people_week.ClockBatchIn, who: Who, s: Db):
        portal_enabled()
        people_owner(who)
        return people_week.approve_clock(s, who, body, settings.clock)

    from . import event_costs, event_goods, event_result, people_work_shares

    @app.get("/api/v1/admin/people/work-costs")
    def people_work_costs(date_from: date, who: Who, s: Db, days: Annotated[int, Query(ge=1, le=31)] = 1):
        """Working time and its cost by what it was for, and the shifts that can be divided. Read-only."""
        people_owner(who)
        if not 2000 <= date_from.year < 2099:
            raise HTTPException(422, "date is outside the calendar in use")
        return people_work_shares.report(s, who.tenant_id, date_from, days, settings.clock(), settings)

    def hours_scope(who: Who, s: Session) -> set[int] | None:
        """Whose shifts this person divides: the owner's are all, a manager's those of their places where they may see the team."""
        _z_scope(who)
        return people_access.team_scope(s, who)[0]

    @app.get("/api/v1/admin/people/work-hours")
    def people_work_hours(date_from: date, who: Who, s: Db, days: Annotated[int, Query(ge=1, le=31)] = 1):
        """The shifts that can be divided and what they were for, without pay, for whoever runs the place. Read-only."""
        scope = hours_scope(who, s)
        if not 2000 <= date_from.year < 2099:
            raise HTTPException(422, "date is outside the calendar in use")
        return people_work_shares.hours(s, who.tenant_id, date_from, days, settings.clock(), settings, scope)

    @app.get("/api/v1/admin/catering/drafts/{draft_id}/result")
    def catering_event_result(draft_id: str, who: Who, s: Db):
        """The saved estimate of an event beside the working time that was written for it. The hours are for whoever runs
        the event's place, the cost of work for the owner alone: with one person at work it is that person's pay. Read-only."""
        auth.require_admin(who, catering_drafts.draft(s, who, draft_id).location_id)
        return event_seen(s, who, draft_id)

    def event_seen(s: Session, who: auth.Principal, draft_id: str) -> dict:
        return event_result.result(s, who, draft_id, settings.clock(), settings, money=who.demo or "owner" in who.roles)

    @app.post("/api/v1/admin/catering/drafts/{draft_id}/costs", status_code=201)
    def catering_event_cost(draft_id: str, body: event_costs.CostIn, who: Who, s: Db, response: Response):
        """What the event really cost, with its source. Whoever runs the event's place writes it; the answer is the whole result."""
        auth.require_admin(who, catering_drafts.draft(s, who, draft_id).location_id)
        now = settings.clock()
        if not people_save(s, lambda: event_costs.add(s, who, draft_id, body, now, now.astimezone(ZoneInfo(settings.business_timezone)).date())):
            response.status_code = 200
        return event_seen(s, who, draft_id)

    @app.post("/api/v1/admin/catering/costs/{entry_id}/void", status_code=201)
    def catering_event_cost_void(entry_id: str, body: event_costs.VoidIn, who: Who, s: Db, response: Response):
        auth.require_admin(who, event_costs.event_of(s, who, entry_id)[1].location_id)
        now = settings.clock()
        draft_id, new = people_save(s, lambda: event_costs.void(s, who, entry_id, body, now, now.astimezone(ZoneInfo(settings.business_timezone)).date()))
        if not new:
            response.status_code = 200
        return event_seen(s, who, draft_id)

    def event_goods_saved(s: Session, who: auth.Principal, response: Response, act) -> dict:
        """Goods leave or come back, and who did it is written with them. ``act`` gives the event and whether it is new."""
        now = settings.clock()

        def work():
            draft_id, new = act(now, lambda moment: services.business_date_for(moment, settings))
            if new:
                changed_by(s, who, "stock.event_goods", {"event": draft_id})
            return draft_id, new
        draft_id, new = people_save(s, work)
        if not new:
            response.status_code = 200
        return event_seen(s, who, draft_id)

    @app.post("/api/v1/admin/catering/drafts/{draft_id}/goods", status_code=201)
    def catering_event_goods(draft_id: str, body: event_goods.TakeIn, who: Who, s: Db, response: Response):
        """Goods leave the stock for an event, at average cost and only once. Whoever runs the event's place takes them."""
        auth.require_admin(who, catering_drafts.draft(s, who, draft_id).location_id)
        return event_goods_saved(s, who, response, lambda now, day_of: (draft_id, event_goods.take(s, who, draft_id, body, now, day_of)))

    @app.post("/api/v1/admin/catering/goods/{entry_id}/back", status_code=201)
    def catering_event_goods_back(entry_id: str, body: event_goods.BackIn, who: Who, s: Db, response: Response):
        auth.require_admin(who, event_goods.entry_of(s, who, entry_id)[1].location_id)
        return event_goods_saved(s, who, response, lambda now, day_of: event_goods.bring_back(s, who, entry_id, body, now, day_of))

    @app.post("/api/v1/admin/people/work-shares", status_code=201)
    def people_work_share_save(body: people_work_shares.SharesIn, who: Who, s: Db):
        """What a shift was for. A manager divides the shifts of their own places between what is done there; hours only, no pay."""
        scope = hours_scope(who, s)
        row = people_save(s, lambda: people_work_shares.save(s, who.tenant_id, body, who.staff_id, settings.clock(), scope))
        return people_work_shares.out(s, row)

    @app.get("/api/v1/admin/people/week")
    def people_week_summary(monday: date, who: Who, s: Db):
        people_owner(who)
        if monday.weekday():
            raise HTTPException(422, "a week starts on a Monday")
        if not 2000 <= monday.year < 2100:
            raise HTTPException(422, "date is outside the calendar in use")
        return people_week.summary(s, who.tenant_id, monday, settings)

    @app.get("/api/v1/admin/people/day-costs")
    def people_costs(who: Who, s: Db, business_date: date | None = None):
        people_owner(who)
        day = business_date or services.business_date_for(settings.clock(), settings)
        return [people_admin.cost_out(r) for r in people_admin.day_costs(s, who.tenant_id, day).values()]

    @app.post("/api/v1/admin/people/day-costs", status_code=201)
    def people_cost_save(body: people_admin.DayCostIn, who: Who, s: Db):
        people_owner(who)
        row = people_save(s, lambda: people_admin.save_day_cost(s, who.tenant_id, body, who.staff_id, settings.clock()))
        return people_admin.cost_out(row)

    @app.get("/api/v1/admin/people/recurring-costs")
    def people_recurring(who: Who, s: Db):
        people_owner(who)
        return [people_admin.recurring_out(r) for r in people_admin.recurring_costs(s, who.tenant_id).values()]

    @app.post("/api/v1/admin/people/recurring-costs", status_code=201)
    def people_recurring_save(body: people_admin.RecurringCostIn, who: Who, s: Db):
        people_owner(who)
        row = people_save(s, lambda: people_admin.save_recurring(s, who.tenant_id, body, who.staff_id, settings.clock()))
        return people_admin.recurring_out(row)

    @app.post("/api/v1/admin/people/day-result/close", status_code=201)
    def people_result_close(body: people_admin.ResultCloseIn, who: Who, s: Db):
        people_owner(who)
        row = people_save(s, lambda: people_admin.save_result_close(s, who.tenant_id, body,
                                                                  who.staff_id, settings.clock(), settings))
        return people_admin.close_out(row)

    @app.get("/api/v1/admin/people/day-result")
    def people_day_result(who: Who, s: Db, business_date: date | None = None):
        people_owner(who)
        now = settings.clock()
        day = business_date or services.business_date_for(now, settings)
        return people_admin.day_profit(s, who.tenant_id, day, now, settings)

    @app.get("/api/v1/admin/accounting-month")
    def admin_accounting_month(who: Who, s: Db, month: Annotated[str, Query(min_length=7, max_length=7)],
                               fmt: Annotated[str | None, Query(alias="format")] = None):
        """VAT of the sales and purchases of one month, the supplier papers behind it and what is still open.
        ``format=csv`` gives the papers as a file. The whole company, so not for the manager of one place. Read-only."""
        auth.require_admin(who)
        if fmt is not None and fmt != "csv":
            raise HTTPException(422, "format must be csv")
        now = settings.clock()
        try:
            first, last = accounting_month.month_days(month)
        except ValueError:
            raise HTTPException(422, "month must be YYYY-MM") from None
        if first > services.business_date_for(now, settings):
            raise HTTPException(422, "the month has not begun")
        if s.get_bind().dialect.name == "postgresql":          # one committed snapshot, as in the sales report
            s.rollback()
            s.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        data = accounting_month.month(s, who.tenant_id, first, last, now, settings)
        if fmt == "csv":
            return Response(content=accounting_month.purchases_csv(data), media_type="text/csv; charset=utf-8",
                            headers={"Content-Disposition": f'attachment; filename="ostuarved-{month}.csv"'})
        return data

    def chosen_places(s: Session, who, scope: set[int] | None, location_id: int | None, building_id: int | None) -> set[int] | None:
        """The places a report is about: one place, a whole building, or both with each place once. Nothing chosen:
        everything the person may see. An empty building is no place at all, never every place."""
        if location_id is not None:
            if s.scalar(select(Location.id).where(Location.id == location_id,
                                                  Location.tenant_id == who.tenant_id)) is None:
                raise services.NotFound("location not found")
            if scope is not None and location_id not in scope:
                raise services.Forbidden("managers may view only their own locations")
        if building_id is None and location_id is None:
            return scope
        chosen = set() if building_id is None else buildings.places_of(s, who.tenant_id, building_id, scope)
        return chosen | ({location_id} if location_id is not None else set())

    @app.get("/api/v1/admin/sales-report")
    def admin_sales_report(who: Who, s: Db, date_from: date | None = None, date_to: date | None = None,
                           location_id: int | None = None, building_id: int | None = None, by: str = "product",
                           fmt: Annotated[str | None, Query(alias="format")] = None):
        """Sales of business days date_from..date_to by product, hour, person, place and payment, with the same
        weekdays before. ``format=csv&by=…`` gives one split as a file. ``building_id`` takes all places
        of a building together; with ``location_id`` too, each place still counts once. A location
        manager sees only their own places. Read-only."""
        if fmt is not None and fmt != "csv":
            raise HTTPException(422, "format must be csv")
        if by not in sales_report.SPLITS:
            raise HTTPException(422, f"by must be one of {', '.join(sales_report.SPLITS)}")
        scope = _z_scope(who)
        today = services.business_date_for(settings.clock(), settings)
        first, last = date_from or date_to or today, date_to or date_from or today
        if last < first:
            raise HTTPException(422, "date_to is before date_from")
        if (last - first).days >= sales_report.MAX_DAYS:
            raise HTTPException(422, f"at most {sales_report.MAX_DAYS} days at a time")
        scope = chosen_places(s, who, scope, location_id, building_id)
        # All report splits, totals and comparison must use one committed
        # snapshot. Identity/location scope were already resolved in the
        # request transaction; the report itself is read-only. PostgreSQL's
        # usual READ COMMITTED could otherwise see a sale between two SELECTs.
        # Release the previous read transaction before setting isolation;
        # request_factory re-binds the verified tenant at the new begin.
        if s.get_bind().dialect.name == "postgresql":
            s.rollback()
            s.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        silent = sync.silent_tills(s, who.tenant_id, last, settings.clock(), settings, scope)
        data = sales_report.sales_report(s, who.tenant_id, first, last, settings, scope, _names(s, who.tenant_id))
        if fmt == "csv":
            return _sales_csv(sales_report.sales_report_csv(data, by), f"myyk-{by}-{first.isoformat()}-{last.isoformat()}", silent)
        return {**data, "complete": last < today, "silent_tills": silent}

    # ------------------------------------------------ invoice log (office, read-only)

    @app.get("/api/v1/admin/sales")
    def admin_sales(who: Who, s: Db, date_from: date | None = None, date_to: date | None = None,
                    receipt: Annotated[str | None, Query(max_length=32)] = None,
                    location_id: int | None = None, building_id: int | None = None, register_id: int | None = None,
                    payment_method: str | None = None, status: str | None = None,
                    limit: Annotated[int, Query(ge=1, le=invoice_log.PAGE_MAX)] = invoice_log.PAGE_DEFAULT,
                    offset: Annotated[int, Query(ge=0)] = 0,
                    fmt: Annotated[str | None, Query(alias="format")] = None):
        """Office invoice log: every till invoice of a period (or matching a printed number)
        with its numbers, till, cashier, payment method, VAT, status, credit notes and transfer
        invoice. ``building_id`` takes all places of a building together, as in the sales report.
        A location manager sees only their own places. Read-only."""
        if fmt is not None and fmt != "csv":
            raise HTTPException(422, "format must be csv")
        scope = _z_scope(who)
        today = services.business_date_for(settings.clock(), settings)
        first, last = date_from or date_to or today, date_to or date_from or today
        if last < first:
            raise HTTPException(422, "date_to is before date_from")
        if (last - first).days >= invoice_log.MAX_DAYS:
            raise HTTPException(422, f"at most {invoice_log.MAX_DAYS} days at a time")
        if payment_method is not None and payment_method not in invoice_log.PAYMENT_METHODS:
            raise HTTPException(422, "unknown payment_method")
        if status is not None and status not in invoice_log.STATUSES:
            raise HTTPException(422, "unknown status")
        if register_id is not None:
            reg = services.get_register(s, who.tenant_id, register_id)
            if scope is not None and reg.location_id not in scope:
                raise services.Forbidden("managers may view only their own locations")
        scope = chosen_places(s, who, scope, location_id, building_id)
        # Asked before the rows are read: a till that reports in between makes the file whole, never the other way round.
        # A search for one number has no period that could be short of something.
        silent = [] if fmt != "csv" or (receipt or "").strip() else sync.silent_tills(
            s, who.tenant_id, last, settings.clock(), settings, scope, register_id)
        data = invoice_log.invoice_log(
            s, who.tenant_id, first, last, receipt=receipt,
            register_id=register_id, payment_method=payment_method, status=status, scope=scope,
            limit=limit, offset=offset, names=_names(s, who.tenant_id), export=fmt == "csv")
        if fmt == "csv":
            if data["has_more"]:
                raise HTTPException(413, f"CSV piir on {invoice_log.EXPORT_MAX} arvet ja sama palju kreeditarveid. Kitsenda perioodi või filtreid.")
            name = f"arved-{first.isoformat()}-{last.isoformat()}" if not (receipt or "").strip() else "arved-otsing"
            return _sales_csv(invoice_log.invoice_log_csv(data, ZoneInfo(settings.business_timezone)), name, silent)
        return data

    @app.get("/api/v1/admin/day-closures/preview")
    def admin_day_close_preview(location_id: int, who: Who, s: Db, business_date: date | None = None):
        """What the Z would say now, and what still blocks it (open shifts)."""
        auth.require_admin(who, location_id)
        day = business_date or services.business_date_for(settings.clock(), settings)
        out = closing.preview(s, who.tenant_id, location_id, day, settings, now=settings.clock(),
                              include_unassigned=who.visible_locations() is None)
        if out["closure"]:
            out["closure"]["created_by_name"] = _names(s, who.tenant_id).get(out["closure"]["created_by"],
                                                                             out["closure"]["created_by"])
        return out

    @app.post("/api/v1/admin/day-closures", status_code=201)
    def admin_day_close(body: DayCloseIn, who: Who, s: Db):
        """Close one place's business day (Z). Once only; needs every shift closed."""
        auth.require_admin(who, body.location_id)
        now = settings.clock()
        c = closing.close_day(s, who.tenant_id, body.location_id, body.business_date, who.staff_id, now, settings)
        auth.audit(s, now, "day.closed", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
                   device_id=who.device_id, session_id=who.session_id,
                   detail=json.dumps({"location_id": c.location_id, "business_date": body.business_date.isoformat(),
                                      "z_no": c.z_no, "hash": c.report_hash}))
        s.commit()
        return _z_out(c, _names(s, who.tenant_id))

    @app.get("/api/v1/admin/day-closures")
    def admin_day_closures(who: Who, s: Db, limit: Annotated[int, Query(ge=1, le=366)] = 60):
        names = _names(s, who.tenant_id)
        return [_z_out(c, names) for c in closing.list_closures(s, who.tenant_id, _z_scope(who), limit)]

    @app.get("/api/v1/admin/day-closures/{closure_id}")
    def admin_day_closure(closure_id: int, who: Who, s: Db):
        from .models import DayClosure
        c = s.get(DayClosure, closure_id)
        if c is None or c.tenant_id != who.tenant_id:
            raise services.NotFound("day closure not found")
        auth.require_admin(who, c.location_id)
        return _z_out(c, _names(s, who.tenant_id))

    @app.get("/api/v1/admin/registers")
    def admin_registers(who: Who, s: Db):
        """#81 office: the tills a manager may grant staff to (the till's own
        /api/v1/registers stays in the POS realm). The manager of a place gets the tills of that place:
        without them the shifts and the day closing never opened (F118)."""
        auth.require_admin(who, None if who.visible_locations() is None else next(iter(who.location_ids), -1))
        return [{"id": r.id, "code": r.code, "name": r.name,
                 "location": {"id": r.location.id, "code": r.location.code, "name": r.location.name}}
                for r in services.list_registers(s, who.tenant_id)
                if who.demo or "owner" in who.roles or None in who.location_ids or r.location_id in who.location_ids]

    # ------------------------------------------- places and tills from OFFICE (#27)
    # A new tenant is set up in the browser: places (outlets) and their tills. Codes are
    # permanent; a till is switched off, never deleted (its receipts and journal stay).
    # A NEW place affects the whole tenant, so only the owner or a tenant-wide manager
    # adds one; a place's manager may rename it and add / rename / switch off its tills.

    def register_admin_out(r: Register) -> dict:
        return {"id": r.id, "code": r.code, "name": r.name, "active": r.active, "location_id": r.location_id,
                "receipt_prefix": r.receipt_prefix}

    def _place_audit(s: Session, who, event: str, detail: dict) -> None:
        auth.audit(s, settings.clock(), event, "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
                   device_id=who.device_id, session_id=who.session_id, detail=json.dumps(detail, ensure_ascii=False))

    def _code_taken(s: Session, model, tenant_id: str, code: str) -> bool:
        return s.scalar(select(model.id).where(model.tenant_id == tenant_id,
                                               func.upper(model.code) == code.upper())) is not None

    def warehouse_out(w) -> dict:
        return {"id": w.id, "code": w.code, "name": w.name, "location_id": w.location_id, "is_default": w.is_default}

    def _free_wh_code(s: Session, tenant_id: str, place_code: str) -> str:
        base = f"{place_code[:26]}-LADU"
        code, n = base, 1
        while _code_taken(s, inventory.Warehouse, tenant_id, code):
            n += 1
            code = f"{base}{n}"
        return code

    def _admin_location(s: Session, who, location_id: int) -> Location:
        loc = s.scalar(select(Location).where(Location.id == location_id, Location.tenant_id == who.tenant_id))
        if loc is None:
            raise services.NotFound("location not found")
        auth.require_admin(who, loc.id)
        return loc

    @app.get("/api/v1/admin/locations")
    def admin_locations(who: Who, s: Db, include_series: bool = False):
        """Places with ALL their tills (switched-off ones too) for the office."""
        vis = who.visible_locations()
        auth.require_admin(who, None if vis is None else next(iter(vis), -1))
        locs = [x for x in s.scalars(select(Location).where(Location.tenant_id == who.tenant_id).order_by(Location.code))
                if vis is None or x.id in vis]
        regs = s.scalars(select(Register).where(Register.tenant_id == who.tenant_id).order_by(Register.code)).all()
        whs = s.scalars(select(inventory.Warehouse).where(inventory.Warehouse.tenant_id == who.tenant_id)
                        .order_by(inventory.Warehouse.code)).all()
        visible = {x.id for x in locs}
        registers = {loc_id: [] for loc_id in visible}
        warehouses = {loc_id: [] for loc_id in visible}
        last = {}
        if include_series and visible:
            for loc_id in visible:
                auth.require_admin(who, loc_id)
            last = dict(s.execute(
                select(Sale.register_id, func.max(Sale.register_receipt_no))
                .join(Register, Register.id == Sale.register_id)
                .where(Sale.tenant_id == who.tenant_id, Register.tenant_id == who.tenant_id,
                       Register.location_id.in_(visible)).group_by(Sale.register_id)
            ).all())
        for reg in regs:
            if reg.location_id in visible:
                row = register_admin_out(reg)
                if include_series:
                    row["series"] = _series_values(reg, last.get(reg.id) or 0)
                registers[reg.location_id].append(row)
        for wh in whs:
            if wh.location_id in visible:
                warehouses[wh.location_id].append(warehouse_out(wh))
        roofs = {b.id: b.name for b in s.scalars(select(Building).where(Building.tenant_id == who.tenant_id))}
        return {"can_add_location": vis is None, "buildings": buildings.listed(s, who.tenant_id, vis),
                "locations": [{"id": x.id, "code": x.code, "name": x.name, "building": roofs.get(x.building_id),
                               "registers": registers[x.id], "warehouses": warehouses[x.id]}
                              for x in locs]}

    @app.post("/api/v1/admin/locations", status_code=201)
    def admin_location_create(body: LocationIn, who: Who, s: Db):
        auth.require_admin(who, None)
        tenant_wide(who)
        if _code_taken(s, Location, who.tenant_id, body.code):
            raise services.Conflict(f"a place with code {body.code} already exists")
        loc = Location(tenant_id=who.tenant_id, code=body.code, name=body.name.strip())
        s.add(loc)
        s.flush()
        # A place sells stock-tracked goods only from its default warehouse (inventory.consume_for_sale),
        # so the place gets one in the same transaction - as the first-run setup does.
        wh = inventory.Warehouse(tenant_id=who.tenant_id, location_id=loc.id, code=_free_wh_code(s, who.tenant_id, loc.code),
                                 name=f"{loc.name} ladu"[:100], is_default=True)
        s.add(wh)
        s.flush()
        _place_audit(s, who, "location.created", {"location_id": loc.id, "code": loc.code, "name": loc.name,
                                                  "warehouse": wh.code})
        try:
            s.commit()
        except IntegrityError:
            s.rollback()
            raise services.Conflict(f"a place with code {body.code} already exists")
        return {"id": loc.id, "code": loc.code, "name": loc.name, "registers": [], "warehouses": [warehouse_out(wh)]}

    @app.put("/api/v1/admin/locations/{location_id}")
    def admin_location_update(location_id: int, body: LocationPatchIn, who: Who, s: Db):
        loc = _admin_location(s, who, location_id)
        # Two at once take turns, so each logs the name it really replaced (old receipts read it, F144).
        s.refresh(loc, with_for_update={"key_share": True})
        before = loc.name
        loc.name = body.name.strip()
        _place_audit(s, who, "location.changed", {"location_id": loc.id, "before": before, "after": loc.name})
        s.commit()
        return {"id": loc.id, "code": loc.code, "name": loc.name}

    @app.put("/api/v1/admin/locations/{location_id}/building")
    def admin_location_building(location_id: int, body: PlaceBuildingIn, who: Who, s: Db):
        """Put a place into a building (made when new) or out of one. Changes what a building's sums are made of,
        so it is for the owner or a company-wide manager."""
        loc = _admin_location(s, who, location_id)
        tenant_wide(who)
        s.refresh(loc, with_for_update=True)
        before = s.get(Building, loc.building_id).name if loc.building_id else None
        b = buildings.named(s, who.tenant_id, body.building) if body.building is not None else None
        if loc.building_id != (b and b.id):
            loc.building_id = b and b.id
            _place_audit(s, who, "location.building", {"location_id": loc.id, "before": before, "after": b and b.name})
        s.commit()
        return {"id": loc.id, "building": b and b.name}

    @app.put("/api/v1/admin/buildings/{building_id}")
    def admin_building_rename(building_id: int, body: LocationPatchIn, who: Who, s: Db):
        auth.require_admin(who, None)
        tenant_wide(who)
        b, before = buildings.rename(s, who.tenant_id, building_id, body.name)
        if b.name != before:
            _place_audit(s, who, "building.changed", {"building_id": b.id, "before": before, "after": b.name})
        s.commit()
        return {"id": b.id, "name": b.name}

    @app.post("/api/v1/admin/registers", status_code=201)
    def admin_register_create(body: RegisterIn, who: Who, s: Db):
        loc = _admin_location(s, who, body.location_id)
        if _code_taken(s, Register, who.tenant_id, body.code):
            raise services.Conflict(f"a till with code {body.code} already exists")
        reg = Register(tenant_id=who.tenant_id, location_id=loc.id, code=body.code, name=body.name.strip(),
                       active=True)
        s.add(reg)
        s.flush()
        _place_audit(s, who, "register.created", {"register_id": reg.id, "location_id": loc.id, "code": reg.code,
                                                  "name": reg.name})
        try:
            s.commit()
        except IntegrityError:
            s.rollback()
            raise services.Conflict(f"a till with code {body.code} already exists")
        return register_admin_out(reg)

    @app.put("/api/v1/admin/registers/{register_id}")
    def admin_register_update(register_id: int, body: RegisterPatchIn, who: Who, s: Db):
        reg = s.scalar(select(Register).where(Register.id == register_id, Register.tenant_id == who.tenant_id)
                       .with_for_update(of=Register))
        if reg is None:
            raise services.NotFound("register not found")
        auth.require_admin(who, reg.location_id)
        before = register_admin_out(reg)
        if body.name is not None:
            reg.name = body.name.strip()
        if body.active is False and reg.active:
            # Money first: a till with cash in an open drawer cannot disappear from the floor.
            if s.scalar(select(DrawerSession.id).where(DrawerSession.tenant_id == who.tenant_id,
                                                       DrawerSession.register_id == reg.id,
                                                       DrawerSession.status == "open")) is not None:
                raise services.Conflict("close the drawer of this till before switching it off")
        if body.active is not None:
            reg.active = body.active
        _place_audit(s, who, "register.changed", {"register_id": reg.id, "before": before,
                                                  "after": register_admin_out(reg)})
        s.commit()
        return register_admin_out(reg)

    # ------------------------------------------- kitchens + routes (owner 08.12)
    # The office decides from which till which kitchen (and its printer) makes the items.

    def kitchen_admin_out(k) -> dict:
        return {"id": k.id, "location_id": k.location_id, "name": k.name, "printer_name": k.printer_name,
                "active": k.active}

    def _admin_kitchen(s: Session, who, kitchen_id: int) -> Kitchen:
        k = s.scalar(select(Kitchen).where(Kitchen.id == kitchen_id, Kitchen.tenant_id == who.tenant_id))
        if k is None:
            raise services.NotFound("kitchen not found")
        auth.require_admin(who, k.location_id)
        return k

    def _audit_kitchen(s: Session, who, event: str, detail: dict) -> None:
        auth.audit(s, settings.clock(), event, "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
                   device_id=who.device_id, session_id=who.session_id, detail=json.dumps(detail, ensure_ascii=False))

    @app.get("/api/v1/admin/kitchens")
    def admin_kitchens(who: Who, s: Db):
        wide = who.demo or "owner" in who.roles or None in who.location_ids
        locs = None if wide else set(who.location_ids)
        auth.require_admin(who, None if wide else next(iter(locs), -1))
        ks = [k for k in s.scalars(select(Kitchen).where(Kitchen.tenant_id == who.tenant_id).order_by(Kitchen.name))
              if locs is None or k.location_id in locs]
        rs = [r for r in s.scalars(select(KitchenRoute).where(KitchenRoute.tenant_id == who.tenant_id))
              if locs is None or r.location_id in locs]
        ls = [x for x in s.scalars(select(Location).where(Location.tenant_id == who.tenant_id))
              if locs is None or x.id in locs]
        return {"kitchens": [kitchen_admin_out(k) for k in ks],
                "timers": [{"location_id": x.id, "warn_min": x.kds_warn_min, "late_min": x.kds_late_min}
                           for x in sorted(ls, key=lambda x: x.id)],
                "routes": [{"location_id": r.location_id, "register_id": r.register_id, "station": r.station,
                            "kitchen_id": r.kitchen_id} for r in rs]}

    @app.post("/api/v1/admin/kitchens", status_code=201)
    def admin_kitchen_create(body: KitchenIn, who: Who, s: Db):
        auth.require_admin(who, body.location_id)
        loc = s.scalar(select(Location).where(Location.id == body.location_id, Location.tenant_id == who.tenant_id))
        if loc is None:
            raise services.NotFound("location not found")
        name = body.name.strip()
        if s.scalar(select(Kitchen.id).where(Kitchen.tenant_id == who.tenant_id, Kitchen.location_id == loc.id,
                                             func.lower(Kitchen.name) == name.lower())) is not None:
            raise services.Conflict("a kitchen with this name already exists here")
        k = Kitchen(tenant_id=who.tenant_id, location_id=loc.id, name=name,
                    printer_name=(body.printer_name or "").strip() or None, active=True, created_at=settings.clock())
        s.add(k)
        s.flush()
        _audit_kitchen(s, who, "kitchen.created", {"kitchen_id": k.id, "name": k.name, "printer": k.printer_name})
        s.commit()
        return kitchen_admin_out(k)

    @app.put("/api/v1/admin/kitchens/{kitchen_id}")
    def admin_kitchen_update(kitchen_id: int, body: KitchenPatchIn, who: Who, s: Db):
        k = _admin_kitchen(s, who, kitchen_id)
        before = kitchen_admin_out(k)
        if body.name is not None:
            k.name = body.name.strip()
        if "printer_name" in body.model_fields_set:
            k.printer_name = (body.printer_name or "").strip() or None
        if body.active is not None:
            k.active = body.active
        _audit_kitchen(s, who, "kitchen.changed", {"kitchen_id": k.id, "before": before, "after": kitchen_admin_out(k)})
        try:
            s.commit()
        except IntegrityError:
            s.rollback()
            raise services.Conflict("a kitchen with this name already exists here")
        return kitchen_admin_out(k)

    def table_admin_out(t: DiningTable) -> dict:
        return {"id": t.id, "code": t.code, "name": t.name, "location_id": t.location_id, "active": t.active,
                "seats": t.seats, "map_row": t.map_row, "map_col": t.map_col}

    def _cell_holder(s: Session, who, t_id: int | None, location_id: int, row, col) -> str | None:
        if row is None or col is None:
            return None
        with s.no_autoflush:   # read the OTHER holder; our own pending change is checked by the index
            return s.scalar(select(DiningTable.name).where(
                DiningTable.tenant_id == who.tenant_id, DiningTable.location_id == location_id,
                DiningTable.active.is_(True), DiningTable.map_row == row, DiningTable.map_col == col,
                *([DiningTable.id != t_id] if t_id is not None else [])))

    def _cell_conflict(name: str | None) -> services.Conflict:
        return services.Conflict(f"that place on the floor map is taken by {name}" if name
                                 else "that place on the floor map was just taken: reload")

    def _table_race(s: Session, who, e: IntegrityError, location_id: int, row, col, t_id: int | None):
        """The database decided (uq_table_map_cell, tenant+code): a race lost is a 409, never a 500."""
        s.rollback()
        text_ = str(e.orig).lower()
        if "map_row" in text_ or "uq_table_map_cell" in text_:
            return _cell_conflict(_cell_holder(s, who, t_id, location_id, row, col))
        return services.Conflict("a table with this code already exists")

    def _commit_table(s: Session, who, location_id: int, row, col, t_id: int | None) -> None:
        try:
            s.commit()
        except IntegrityError as e:
            raise _table_race(s, who, e, location_id, row, col, t_id)

    @app.get("/api/v1/admin/tables")
    def admin_tables(who: Who, s: Db):
        """Owner 09.12: the office's table list (also switched-off tables) of the places it administers."""
        wide = who.demo or "owner" in who.roles or None in who.location_ids
        locs = None if wide else set(who.location_ids)
        auth.require_admin(who, None if wide else next(iter(locs), -1))
        ts = s.scalars(select(DiningTable).where(DiningTable.tenant_id == who.tenant_id, DiningTable.kind == "table")
                       .order_by(DiningTable.code))
        return [table_admin_out(t) for t in ts if locs is None or t.location_id in locs]

    @app.post("/api/v1/admin/tables", status_code=201)
    def admin_table_create(body: TableIn, who: Who, s: Db):
        auth.require_admin(who, body.location_id)
        loc = s.scalar(select(Location).where(Location.id == body.location_id, Location.tenant_id == who.tenant_id))
        if loc is None:
            raise services.NotFound("location not found")
        if (body.map_row is None) != (body.map_col is None):
            raise orders.BadMapCell("give both map_row and map_col, or neither")
        taken = {c.lower() for c in s.scalars(select(DiningTable.code).where(DiningTable.tenant_id == who.tenant_id))}
        code = body.code
        if code is None:   # the office left it out: the place's next free P<place>-<n>
            n = 1
            while f"p{loc.id}-{n}" in taken:
                n += 1
            code = f"P{loc.id}-{n}"
        elif code.lower() in taken:
            raise services.Conflict("a table with this code already exists")
        if (holder := _cell_holder(s, who, None, loc.id, body.map_row, body.map_col)) is not None:
            raise _cell_conflict(holder)
        t = DiningTable(tenant_id=who.tenant_id, location_id=loc.id, code=code, name=body.name,
                        seats=body.seats, map_row=body.map_row, map_col=body.map_col, active=True)
        loc_id = loc.id   # read before the flush: a lost race leaves the session needing a rollback
        s.add(t)
        try:
            s.flush()
        except IntegrityError as e:
            raise _table_race(s, who, e, loc_id, body.map_row, body.map_col, None)
        _audit_kitchen(s, who, "table.created", table_admin_out(t))
        _commit_table(s, who, loc_id, body.map_row, body.map_col, None)
        return table_admin_out(t)

    @app.put("/api/v1/admin/tables/{table_id}")
    def admin_table_update(table_id: int, body: TablePatchIn, who: Who, s: Db):
        f = body.model_fields_set
        if ("map_row" in f) != ("map_col" in f) or (body.map_row is None) != (body.map_col is None):
            raise orders.BadMapCell("give both map_row and map_col (both null takes the table off the map)")
        # FOR UPDATE on the row: a till opening a bill on it waits, or has committed first (set_table_active).
        t = s.scalar(select(DiningTable).where(DiningTable.id == table_id, DiningTable.tenant_id == who.tenant_id,
                                               DiningTable.kind == "table").with_for_update())
        if t is None:
            raise services.NotFound("table not found")
        auth.require_admin(who, t.location_id)
        before = table_admin_out(t)
        if body.active is not None:
            orders.set_table_active(s, who.tenant_id, t.id, body.active)
        if body.name is not None:
            t.name = body.name
        if "seats" in f:
            t.seats = body.seats
        if "map_row" in f:
            t.map_row, t.map_col = body.map_row, body.map_col
        if t.active and (holder := _cell_holder(s, who, t.id, t.location_id, t.map_row, t.map_col)) is not None:
            s.rollback()
            raise _cell_conflict(holder)
        _audit_kitchen(s, who, "table.changed", {"table_id": t.id, "before": before, "after": table_admin_out(t)})
        _commit_table(s, who, t.location_id, t.map_row, t.map_col, t.id)
        return table_admin_out(t)

    @app.put("/api/v1/admin/kitchen-timers")
    def admin_kitchen_timers(body: KitchenTimersIn, who: Who, s: Db):
        """Owner 08.12: the office sets when tickets turn yellow / red on a place's screens."""
        auth.require_admin(who, body.location_id)
        loc = s.scalar(select(Location).where(Location.id == body.location_id, Location.tenant_id == who.tenant_id))
        if loc is None:
            raise services.NotFound("location not found")
        before = [loc.kds_warn_min, loc.kds_late_min]
        loc.kds_warn_min, loc.kds_late_min = body.warn_min, body.late_min
        _audit_kitchen(s, who, "kitchen_timers.changed", {"location_id": loc.id, "before": before,
                                                          "after": [body.warn_min, body.late_min]})
        s.commit()
        return {"location_id": loc.id, "warn_min": loc.kds_warn_min, "late_min": loc.kds_late_min}

    @app.put("/api/v1/admin/kitchen-routes")
    def admin_kitchen_routes(body: KitchenRoutesIn, who: Who, s: Db):
        """Replace the routes of ONE place. Every register and kitchen must belong to it."""
        auth.require_admin(who, body.location_id)
        regs = {r.id for r in s.scalars(select(Register).where(Register.tenant_id == who.tenant_id,
                                                               Register.location_id == body.location_id))}
        kits = {k.id for k in s.scalars(select(Kitchen).where(Kitchen.tenant_id == who.tenant_id,
                                                              Kitchen.location_id == body.location_id))}
        seen = set()
        for r in body.routes:
            if r.register_id is not None and r.register_id not in regs:
                raise orders.InvalidRoute("register is not at this place")
            if r.kitchen_id is not None and r.kitchen_id not in kits:
                raise orders.InvalidRoute("kitchen is not at this place")
            if (r.register_id, r.station) in seen:
                raise orders.InvalidRoute("one route per till and station")
            seen.add((r.register_id, r.station))
        s.execute(delete(KitchenRoute).where(KitchenRoute.tenant_id == who.tenant_id,
                                             KitchenRoute.location_id == body.location_id))
        for r in body.routes:
            if r.kitchen_id is not None:
                s.add(KitchenRoute(tenant_id=who.tenant_id, location_id=body.location_id, register_id=r.register_id,
                                   station=r.station, kitchen_id=r.kitchen_id))
        _audit_kitchen(s, who, "kitchen_routes.changed", {"location_id": body.location_id,
                       "routes": [[r.register_id, r.station, r.kitchen_id] for r in body.routes if r.kitchen_id]})
        s.commit()
        return admin_kitchens(who, s)

    @app.post("/api/v1/admin/devices/{device_id}/revoke")
    def admin_revoke(device_id: str, who: Who, s: Db):
        return device_out(auth.revoke_device(s, who, device_id, settings.clock()))

    # ------------------------------------------- receipt series + journal (O1a)

    @app.get("/api/v1/admin/registers/{register_id}/receipt-series")
    def receipt_series_get(register_id: int, who: Who, s: Db):
        reg = services.get_register(s, who.tenant_id, register_id)
        auth.require_admin(who, reg.location_id)
        return _series_out(s, who.tenant_id, reg)

    @app.put("/api/v1/admin/registers/{register_id}/receipt-series")
    def receipt_series_put(register_id: int, body: ReceiptSeriesIn, who: Who, s: Db):
        reg = s.scalar(select(Register).where(Register.id == register_id, Register.tenant_id == who.tenant_id)
                       .with_for_update(of=Register))
        if reg is None:
            raise services.NotFound("register not found")
        auth.require_admin(who, reg.location_id)
        last = _series_last(s, who.tenant_id, reg)
        if body.next_number <= last:
            raise services.Conflict(f"next_number must be greater than the last issued number {last} "
                                    "(receipt numbers are never reused)")
        before = {"prefix": reg.receipt_prefix, "floor": reg.receipt_floor}
        reg.receipt_prefix, reg.receipt_floor = body.prefix, body.next_number
        auth.audit(s, settings.clock(), "receipt_series.changed", "ok", tenant_id=who.tenant_id,
                   staff_id=who.staff_id, device_id=who.device_id, session_id=who.session_id,
                   detail=json.dumps({"register_id": reg.id, "before": before,
                                      "after": {"prefix": body.prefix, "floor": body.next_number}}))
        s.commit()
        return _series_out(s, who.tenant_id, reg)

    def _series_last(s: Session, tenant_id: str, reg) -> int:
        from sqlalchemy import func as _f

        return s.scalar(select(_f.coalesce(_f.max(Sale.register_receipt_no), 0)).where(
            Sale.tenant_id == tenant_id, Sale.register_id == reg.id)) or 0

    def _series_out(s: Session, tenant_id: str, reg) -> dict:
        return _series_values(reg, _series_last(s, tenant_id, reg))

    def _series_values(reg, last: int) -> dict:
        nxt = max(last + 1, reg.receipt_floor or 1)
        return {"register_id": reg.id, "prefix": reg.receipt_prefix, "last_number": last, "next_number": nxt,
                "next_label": f"{reg.receipt_prefix}-{nxt:06d}" if reg.receipt_prefix else None}

    @app.get("/api/v1/admin/registers/{register_id}/journal/verify")
    def journal_verify(register_id: int, who: Who, s: Db):
        """Recompute the register's hash-chained journal against the records."""
        from . import journal

        reg = services.get_register(s, who.tenant_id, register_id)
        auth.require_admin(who, reg.location_id)
        return journal.verify(s, who.tenant_id, journal.stream_for_register(reg.id))

    # ------------------------------------------------- offline sync (O1b)

    def sync_caller(request: Request, s: Db, authorization: Annotated[str | None, Header()] = None,
                    x_device_token: Annotated[str | None, Header()] = None) -> tuple[str, str | None]:
        """(tenant, device; None = demo identity) of whoever pushes a journal: a till
        session, or the till's own node with its device token alone (#81 O2b) - it
        must deliver the day's sales also after everybody has signed out."""
        if settings.demo_identity or authorization is not None:
            who = need("sale")(identity(request, s, authorization, x_device_token,
                                        *(request.headers.get(h) for h in ("x-tenant-id", "x-cashier-id", "x-role"))))
            return who.tenant_id, None if who.demo else who.device_id
        if auth.is_revoked(s, x_device_token):
            raise auth.TillRevoked("a manager revoked this till")       # it stops selling (``offline.record_revoked``)
        d = the_device(s, x_device_token)
        bind_tenant(s, d.tenant_id)
        if d.register_id is None:
            raise services.Forbidden("this device is not bound to a register")
        s.info["actor"] = {"kind": "system", "staff_id": None, "device_id": d.id, "session_id": None}
        return auth.device_seen(s, d, settings.clock())

    @app.post("/api/v1/sync/push")
    def sync_push(body: SyncPushIn, caller: Annotated[tuple, Depends(sync_caller)], s: Db):
        """A till pushes its journal (ADR-0012 §7). A device may only push its
        OWN stream; demo identity (tests/dev) may name the device."""
        tenant_id, device_id = caller
        if device_id is not None and device_id != body.device_id:
            raise services.Forbidden("a device may only push its own journal")
        for e in body.entries:
            if not isinstance(e.entry.get("seq"), int) or not isinstance(e.entry.get("id"), str):
                raise services.DomainError("each entry needs an integer seq and an id")
        out = sync.ingest(s, tenant_id=tenant_id, device_id=body.device_id,
                          items=[sync.Item(e.entry, e.payload, e.payload_hash) for e in body.entries],
                          settings=settings, now=settings.clock())
        out["policy"] = {"offline_limit_hours": offline.offline_limit_hours(s, tenant_id)}
        # #81 O2b: who may work on this till, signed; null for a device that is not enrolled
        out["authority"] = authority.for_device(s, tenant_id=tenant_id, device_id=body.device_id,
                                                secret_key=settings.secret_key, now=settings.clock())
        return out

    @app.post("/api/v1/sync/catalog")
    def sync_catalog(body: SyncCatalogIn, caller: Annotated[tuple, Depends(sync_caller)], s: Db):
        """A till asks whether its products, prices and limits are still the
        centre's (P1-1d). Only for its own register; a POST because a register
        without a receipt prefix gets one here (as at set-up)."""
        tenant_id, device_id = caller
        if device_id is None or not settings.secret_key:
            raise services.Forbidden("only an enrolled till has a catalogue of its own")
        out = edge_catalog.answer(s, s.get(auth.Device, device_id), body.have, settings.secret_key, settings.clock())
        s.commit()
        return out

    @app.post("/api/v1/sync/menu-applied")
    def sync_menu_applied(body: menu_studio.AppliedIn, s: Db,
                          x_device_token: Annotated[str | None, Header()] = None):
        # Device token, never Office/demo identity or a client-supplied device ID.
        if settings.demo_identity or settings.edge_device_id or not settings.secret_key:
            raise services.Forbidden("only the centre receives device menu acknowledgements")
        d = the_device(s, x_device_token)
        bind_tenant(s, d.tenant_id)
        result = menu_studio.acknowledge(s, d.tenant_id, d.id, body, settings.clock())
        s.commit()
        return result

    def proof_device(s: Db, x_device_token: Annotated[str | None, Header()] = None):
        if settings.demo_identity or settings.edge_device_id or not settings.secret_key:
            raise services.Forbidden("only the centre receives group evidence")
        d = the_device(s, x_device_token)
        ids = (d.tenant_id, d.id)
        s.rollback()  # do not hold a DB connection while receiving the bounded body
        return ids

    async def proof_body(request: Request, device: Annotated[tuple, Depends(proof_device)]):
        # Authenticate before reading. Bound actual bytes even for chunked
        # input; never decompress an untrusted body or log its receipt content.
        body = bytearray()
        async for part in request.stream():
            if len(body) + len(part) > group_proof.MAX_PROOF_BYTES:
                raise HTTPException(413, "classification proof too large")
            body.extend(part)
        try:
            proof = json.loads(body)
        except (ValueError, RecursionError):
            raise group_proof.InvalidProof("invalid JSON proof") from None
        return device, proof

    @app.post("/api/v1/sync/group-proof")
    def sync_group_proof(body: Annotated[tuple, Depends(proof_body)], s: Db):
        (tenant_id, device_id), proof = body
        bind_tenant(s, tenant_id)
        return group_proof.accept(s, tenant_id, device_id, proof, settings.clock())

    @app.get("/api/v1/sync/status")
    def sync_status(who: Seller, s: Db):
        """EDGE: may this till sell, and for how long without contact."""
        if not settings.edge_device_id:
            return {"edge": False}   # the central server is never limited; a plain answer, no 404 noise
        mine = {"tenant_id": who.tenant_id, "device_id": settings.edge_device_id}
        now = settings.clock()
        return {**offline.status(s, **mine, now=now), "queue": offline.queue(s, **mine, now=now),
                "catalog_problem": edge_sender is not None and edge_sender.catalog.problem is not None}

    @app.get("/api/v1/admin/pos-settings")
    def pos_settings_get(who: Who, s: Db):
        auth.require_admin(who)
        return {"offline_limit_hours": offline.offline_limit_hours(s, who.tenant_id),
                "offline_limit_max_hours": offline.MAX_OFFLINE_HOURS,
                "open_price_max_cents": availability.open_price_limit(s, who.tenant_id),
                "discount_free_pct": orders.discount_free_pct(s, who.tenant_id),
                **dict(zip(("refund_free_cents", "refund_free_staff_cents_24h"),
                           services.refund_free_limits(s, who.tenant_id)))}

    @app.put("/api/v1/admin/pos-settings")
    def pos_settings_put(body: PosSettingsIn, who: Who, s: Db):
        auth.require_admin(who)   # no location given: owner or tenant-wide manager only (applies everywhere)
        # #48: who may refund without a manager is the owner's decision; a manager may save the
        # other settings but not change these two (unchanged values are fine: the form sends all)
        cur = dict(zip(("refund_free_cents", "refund_free_staff_cents_24h"),
                       services.refund_free_limits(s, who.tenant_id)))
        if not who.demo and "owner" not in who.roles and any(
                getattr(body, k) is not None and getattr(body, k) != v for k, v in cur.items()):
            raise auth.Forbidden("only the owner changes the refund limits")
        hours = offline.set_offline_limit(s, tenant_id=who.tenant_id, hours=body.offline_limit_hours,
                                          actor=who.staff_id or who.cashier_id, now=settings.clock(),
                                          open_price_max_cents=body.open_price_max_cents,
                                          discount_free_pct=body.discount_free_pct,
                                          refund_free_cents=body.refund_free_cents,
                                          refund_free_staff_cents_24h=body.refund_free_staff_cents_24h)
        return {"offline_limit_hours": hours, "offline_limit_max_hours": offline.MAX_OFFLINE_HOURS,
                "open_price_max_cents": availability.open_price_limit(s, who.tenant_id),
                "discount_free_pct": orders.discount_free_pct(s, who.tenant_id),
                **dict(zip(("refund_free_cents", "refund_free_staff_cents_24h"),
                           services.refund_free_limits(s, who.tenant_id)))}

    def inbox_out(r) -> dict:
        return {"id": r.id, "device_id": r.device_id, "seq": r.seq, "entry_id": r.entry_id,
                "entry_type": r.entry_type, "status": r.status, "reason": r.reason, "sale_id": r.sale_id,
                "payload": sync.review_payload(r), "money_claim": sync.money_claim(r),
                "received_at": r.received_at.isoformat(),
                "resolved_by": r.resolved_by, "resolution_note": r.resolution_note}

    def review_scope(who: auth.Principal) -> frozenset[int | None] | None:
        scope = who.visible_locations()
        auth.require_admin(who, None if scope is None else next(iter(scope), -1))
        return scope

    @app.get("/api/v1/sync/quarantine")
    def sync_quarantine(who: Reporter, s: Db, include_dismissed: bool = False):
        return [{**inbox_out(r), "older_price": sync.older_price(s, r) if r.status == "quarantined" else None,
                 "money_only": sync.money_only(s, r) if r.status == "quarantined" else None,
                 "discounts": sync.open_discounts(s, r, settings) if r.status == "quarantined" else None}
                for r in sync.quarantine(s, who.tenant_id, location_ids=review_scope(who),
                                         include_dismissed=include_dismissed)]

    @app.post("/api/v1/sync/quarantine/{row_id}/retry")
    def sync_retry(row_id: int, who: Reporter, s: Db):
        return inbox_out(sync.retry(s, tenant_id=who.tenant_id, row_id=row_id, actor=who.cashier_id,
                                    settings=settings, now=settings.clock(), location_ids=review_scope(who)))

    @app.post("/api/v1/sync/quarantine/{row_id}/accept-older-price")
    def sync_accept_older_price(row_id: int, body: OlderPriceIn, who: Reporter, s: Db):
        return inbox_out(sync.accept_older_price(s, tenant_id=who.tenant_id, row_id=row_id, actor=who.cashier_id,
                                                 replaced_at=body.replaced_at, settings=settings,
                                                 now=settings.clock(), location_ids=review_scope(who)))

    @app.post("/api/v1/sync/quarantine/{row_id}/accept-discounts")
    def sync_accept_discounts(row_id: int, body: DiscountsAcceptIn, who: Reporter, s: Db):
        return inbox_out(sync.accept_discounts(s, tenant_id=who.tenant_id, row_id=row_id, actor=who.cashier_id,
                                               proof=body.proof, replaced_at=body.replaced_at, settings=settings,
                                               now=settings.clock(), location_ids=review_scope(who)))

    @app.post("/api/v1/sync/quarantine/{row_id}/accept-money-only")
    def sync_accept_money_only(row_id: int, who: Reporter, s: Db):
        return inbox_out(sync.accept_money_only(s, tenant_id=who.tenant_id, row_id=row_id, actor=who.cashier_id,
                                                settings=settings, now=settings.clock(), location_ids=review_scope(who)))

    @app.post("/api/v1/sync/quarantine/{row_id}/dismiss")
    def sync_dismiss(row_id: int, body: DismissIn, who: Reporter, s: Db):
        return inbox_out(sync.dismiss(s, tenant_id=who.tenant_id, row_id=row_id, actor=who.cashier_id,
                                      note=body.note, now=settings.clock(), location_ids=review_scope(who)))

    _PIN_REASON = {"no_match": "PIN ei sobinud", "not_granted": "tal pole selles kassas õigust",
                   "staff_locked": "töötaja on ajutiselt lukus"}
    _ROLE = {"cashier": "kassapidaja", "waiter": "teenindaja", "kitchen": "köök", "manager": "juhataja", "owner": "omanik"}

    def _readable(detail: str | None, names: dict[str, str], regs: dict[int, str], locs: dict[int, str],
                  things: dict[tuple[str, int], str]) -> str | None:
        """The audit detail in plain Estonian for OFFICE: names instead of ids;
        internal ids (approval) and modes left out. Unknown parts stay as they are."""
        if not detail:
            return detail
        if detail.startswith('{"target": ') and '"was": ' in detail:      # staff.renamed
            d = json.loads(detail)
            return f"kellele: {names.get(d['target'], d['target'])} · endine nimi: {d['was']}"
        record = log_words.parse(detail)
        if record is not None:
            return log_words.say(record, things, locs, regs)
        if ";" in detail and " " not in detail:                          # internal numbers only (food safety)
            return None
        parts = re.findall(r"(\w+)=(\[[^\]]*\]|\S+)", detail)
        if not parts:
            return {"same person": "sama inimene ei saa ise kinnitada"}.get(detail, detail)
        out = []
        for k, v in parts:
            ids = [x.strip(" '\"") for x in v.strip("[]").split(",") if x.strip(" '\"")]
            if k in ("mode", "approval"):
                continue
            if k == "reason":
                out.append(_PIN_REASON.get(v, v))
            elif k in ("target", "new"):
                out.append(f"{'kellele' if k == 'target' else 'uus'}: {names.get(v, v)}")
            elif k in ("roles", "before"):
                def role(x: str) -> str:
                    name, _, at = x.partition("@")
                    where = "" if not at else f" ({locs.get(int(at), at) if at.isdigit() else 'kõik kohad'})"
                    return _ROLE.get(name, name) + where
                out.append(("rollid: " if k == "roles" else "enne: ") + ", ".join(role(r) for r in ids))
            elif k == "registers":
                out.append("kassad: " + (", ".join(regs.get(int(i), i) if i.isdigit() else i for i in ids)
                                         if ids and ids != ["none"] else "mitte ühtegi"))
            elif k == "register":
                out.append(f"kassa: {regs.get(int(v), v) if v.isdigit() else 'määramata'}")
            elif k == "location":
                out.append(f"koht: {locs.get(int(v), v) if v.isdigit() else v}")
            else:
                out.append(f"{k}={v}")
        return " · ".join(out)

    @app.get("/api/v1/admin/auth-events")
    def admin_events(who: Who, s: Db, limit: Annotated[int, Query(ge=1, le=500)] = 100,
                     problems_only: bool = False):
        auth.require_admin(who)
        if "owner" not in who.roles and None not in who.location_ids:
            raise services.Forbidden("the audit log needs an owner or tenant-wide manager")
        q = select(auth.AuthEvent).where(auth.AuthEvent.tenant_id == who.tenant_id)
        if problems_only:
            q = q.where(auth.AuthEvent.outcome != "ok")
        rows = list(s.scalars(q.order_by(auth.AuthEvent.id.desc()).limit(limit)))
        # Button audit G5: names, so OFFICE shows who and which till, not ids.
        names = _names(s, who.tenant_id)
        devices = dict(s.execute(select(auth.Device.id, auth.Device.name)
                                 .where(auth.Device.tenant_id == who.tenant_id)).all())
        regs = {r.id: r.name for r in services.list_registers(s, who.tenant_id)}
        locs = dict(s.execute(select(Location.id, Location.name).where(Location.tenant_id == who.tenant_id)).all())
        things = log_words.names(s, who.tenant_id, [d for e in rows if (d := log_words.parse(e.detail))])
        return [{"at": e.at.isoformat(), "event": e.event, "outcome": e.outcome, "staff_id": e.staff_id,
                 "staff_name": names.get(e.staff_id) if e.staff_id else None,
                 "device_id": e.device_id, "device_name": devices.get(e.device_id) if e.device_id else None,
                 "detail": e.detail, "detail_text": _readable(e.detail, names, regs, locs, things)} for e in rows]

    # ------------------------------------------------------ inventory (#14)

    Stockkeeper = Annotated[auth.Principal, Depends(need("inventory"))]

    def check_out(c) -> dict | None:
        return None if c is None else {
            "status": c.status, "received_qty_micro": c.received_qty_micro, "received_net_cents": c.received_net_cents,
            "note": c.note, "checked_by": c.checked_by, "checked_at": c.checked_at.isoformat()}

    def doc_out(d, checks: dict | None = None) -> dict:
        """``checks``: line_no -> newest receiving check (S2). A review document lists, per line,
        the paper figures, the check and the difference (what to claim from the supplier)."""
        checks = checks or {}
        lines = []
        for ln in d.lines:
            c = checks.get(ln.line_no)
            out = {"line_no": ln.line_no, "item_id": ln.item_id, "qty_micro": ln.qty_micro,
                   "net_cents": ln.net_cents, "vat_rate_bp": ln.vat_rate_bp,
                   "vat_recoverable": ln.vat_recoverable, "pack_id": ln.pack_id,
                   "pack_count": ln.pack_count, "supplier_name": ln.supplier_name,
                   "supplier_code": ln.supplier_code, "note_id": ln.note_id}
            if d.review:
                out["check"] = check_out(c)
                out["difference"] = None if c is None or c.status == "ok" else {
                    "qty_micro": c.received_qty_micro - ln.qty_micro, "net_cents": c.received_net_cents - ln.net_cents}
            lines.append(out)
        res = {"id": d.id, "supplier_id": d.supplier_id, "doc_type": d.doc_type, "doc_no": d.cancelled_doc_no or d.doc_no,
               "doc_date": d.doc_date.isoformat(), "warehouse_id": d.warehouse_id, "status": d.status,
               "freight_cents": d.freight_cents, "matches_document_id": d.cancelled_matches_id or d.matches_document_id,
               "matches_document_ids": d.note_ids,
               "replaced_by_id": d.replaced_by_id, "order_id": d.order_id, "review": d.review, "lines": lines}
        if d.review:
            res["checked"] = sum(1 for ln in d.lines if ln.line_no in checks)
        return res

    def _day_of(moment: datetime) -> date:
        return services.business_date_for(moment, settings)

    def doc_with_checks(s: Session, d) -> dict:
        return doc_out(d, inventory.latest_checks(s, d.tenant_id, [d.id]).get(d.id) if d.review else None)

    def changed_by(s: Session, who: auth.Principal, event: str, detail: dict, now: datetime | None = None) -> None:
        """Who did it, in the SAME transaction as the change (AION 17.12): call before the commit."""
        auth.audit(s, now or settings.clock(), event, "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
                   device_id=who.device_id, session_id=who.session_id, detail=json.dumps(detail, ensure_ascii=False))

    @app.post("/api/v1/inventory/items", status_code=201)
    def inv_item(body: ItemIn, who: Stockkeeper, s: Db):
        it = inventory.create_item(s, who.tenant_id, sku=body.sku, name=body.name, kind=body.kind, uom=body.uom,
                                   group_id=body.group_id)
        changed_by(s, who, "stock.item_created", {"item": it.id, "sku": it.sku, "kind": it.kind, "uom": it.uom,
                                                  "group": it.group_id})
        s.commit()
        return {"id": it.id, "sku": it.sku, "name": it.name, "kind": it.kind, "uom": it.uom, "group_id": it.group_id,
                "active": it.active}

    def changed_fields(s: Session, who: auth.Principal, event: str, what: dict, changed: dict) -> None:
        """One audit row for each field."""
        for f, (was, now) in changed.items():
            changed_by(s, who, event, {**what, "field": f, "was": was, "now": now})

    @app.put("/api/v1/inventory/items/{item_id}")
    def inv_item_save(item_id: int, body: ItemEditIn, who: Stockkeeper, s: Db):
        tenant_wide(who)                       # like a rename from a file: every outlet sees it
        it, changed = inventory.update_item(s, who.tenant_id, item_id, was=body.was.model_dump(),
                                            now=body.model_dump(exclude={"was"}))
        changed_fields(s, who, "stock.item_changed", {"item": it.id}, changed)
        s.commit()
        return {"id": it.id, "sku": it.sku, "name": it.name, "kind": it.kind, "uom": it.uom, "group_id": it.group_id,
                "active": it.active}

    @app.put("/api/v1/inventory/items/{item_id}/in-use")
    def inv_item_use(item_id: int, body: ItemUseIn, who: Stockkeeper, s: Db):
        tenant_wide(who)                       # it leaves the lists of every outlet
        it, changed = inventory.set_item_use(s, who.tenant_id, item_id, active=body.active,
                                             today=services.business_date_for(settings.clock(), settings))
        changed_fields(s, who, "stock.item_changed", {"item": it.id}, changed)
        s.commit()
        return {"id": it.id, "sku": it.sku, "name": it.name, "active": it.active, "group_id": it.group_id}

    @app.get("/api/v1/inventory/allergens")
    def inv_allergens(who: Stockkeeper, s: Db):
        return allergens.overview(s, who.tenant_id, services.business_date_for(settings.clock(), settings))

    @app.put("/api/v1/inventory/items/{item_id}/allergens")
    def inv_item_allergens(item_id: int, body: AllergensIn, who: Stockkeeper, s: Db):
        tenant_wide(who)                       # the same goods are eaten in every place
        it, changed = allergens.mark(s, who.tenant_id, item_id, was=body.was, now=body.now)
        changed_fields(s, who, "stock.item_changed", {"item": it.id}, changed)
        s.commit()
        return {"item_id": it.id, "name": it.name, "allergens": allergens.marked(it)}

    # Goods, stock groups and recipes from a file (owner 25.12). A file reaches every outlet: tenant-wide only.
    @app.get("/api/v1/inventory/items/export")
    def inv_items_export(who: Stockkeeper, s: Db):
        tenant_wide(who)
        return Response(content=stock_import.export_goods(s, who.tenant_id), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="laokaubad.csv"'})

    @app.post("/api/v1/inventory/items/import/preview")
    def inv_items_import_preview(body: CatalogFileIn, who: Stockkeeper, s: Db):
        """What the file would change. Writes nothing."""
        tenant_wide(who)
        return stock_import.plan_goods(s, who.tenant_id, body.text)

    @app.post("/api/v1/inventory/items/import")
    def inv_items_import(body: CatalogFileApplyIn, who: Stockkeeper, s: Db):
        tenant_wide(who)
        done = stock_import.apply_goods(s, who.tenant_id, body.text, seen_hash=body.hash, actor=who.staff_id, now=settings.clock())
        changed_by(s, who, "stock.items_imported", {**done["counts"], "new_groups": len(done["new_groups"])})
        for r in done.pop("renamed"):              # one row each: an audit row holds 300 characters
            changed_by(s, who, "stock.item_renamed", {"item": r["item"], "was": r["was"], "now": r["now"]})
        s.commit()
        return done

    @app.get("/api/v1/inventory/recipes/export")
    def inv_recipes_export(who: Stockkeeper, s: Db):
        tenant_wide(who)
        text = stock_import.export_recipes(s, who.tenant_id, today=services.business_date_for(settings.clock(), settings))
        return Response(content=text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="retseptid.csv"'})

    @app.post("/api/v1/inventory/recipes/import/preview")
    def inv_recipes_import_preview(body: CatalogFileIn, who: Stockkeeper, s: Db):
        """What the file would change. Writes nothing."""
        tenant_wide(who)
        return stock_import.plan_recipes(s, who.tenant_id, body.text, today=services.business_date_for(settings.clock(), settings))

    @app.post("/api/v1/inventory/recipes/import")
    def inv_recipes_import(body: CatalogFileApplyIn, who: Stockkeeper, s: Db):
        tenant_wide(who)
        now = settings.clock()
        done = stock_import.apply_recipes(s, who.tenant_id, body.text, seen_hash=body.hash, now=now,
                                          today=services.business_date_for(now, settings))
        changed_by(s, who, "stock.recipes_imported", done["counts"], now)
        s.commit()
        return done

    @app.get("/api/v1/inventory/batch-recipes/export")
    def inv_batch_recipes_export(who: Stockkeeper, s: Db):
        tenant_wide(who)
        text = stock_import.export_batches(s, who.tenant_id, today=services.business_date_for(settings.clock(), settings))
        return Response(content=text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="partii-retseptid.csv"'})

    @app.post("/api/v1/inventory/batch-recipes/import/preview")
    def inv_batch_recipes_import_preview(body: CatalogFileIn, who: Stockkeeper, s: Db):
        """What the file would change. Writes nothing."""
        tenant_wide(who)
        return stock_import.plan_recipes(s, who.tenant_id, body.text, batch=True,
                                         today=services.business_date_for(settings.clock(), settings))

    @app.post("/api/v1/inventory/batch-recipes/import")
    def inv_batch_recipes_import(body: CatalogFileApplyIn, who: Stockkeeper, s: Db):
        tenant_wide(who)
        now = settings.clock()
        done = stock_import.apply_recipes(s, who.tenant_id, body.text, seen_hash=body.hash, now=now, batch=True,
                                          today=services.business_date_for(now, settings))
        changed_by(s, who, "stock.batch_recipes_imported", done["counts"], now)
        s.commit()
        return done

    # G1: the stock classification tree. Master data only: no stock movement, audited (was/now).
    @app.get("/api/v1/inventory/item-groups")
    def inv_item_groups(who: Stockkeeper, s: Db):
        return item_groups.list_groups(s, who.tenant_id)

    @app.post("/api/v1/inventory/item-groups", status_code=201)
    def inv_item_group_new(body: ItemGroupIn, who: Stockkeeper, s: Db):
        g, _ = item_groups.save_group(s, who.tenant_id, actor=who.staff_id, now=settings.clock(), **body.model_dump())
        changed_by(s, who, "stock.item_group_saved", {"group": g.id, "was": None, "now": item_groups.group_out(g)})
        s.commit()
        return item_groups.group_out(g)

    @app.put("/api/v1/inventory/item-groups/{group_id}")
    def inv_item_group_save(group_id: int, body: ItemGroupIn, who: Stockkeeper, s: Db):
        tenant_wide(who)                       # F125: it holds in every place
        g, was = item_groups.save_group(s, who.tenant_id, group_id=group_id, actor=who.staff_id,
                                        now=settings.clock(), **body.model_dump())
        changed_by(s, who, "stock.item_group_saved", {"group": g.id, "was": was, "now": item_groups.group_out(g)})
        s.commit()
        return item_groups.group_out(g)

    @app.post("/api/v1/inventory/items/regroup")
    def inv_items_regroup(body: ItemMoveIn, who: Stockkeeper, s: Db):
        """Move items to a group (or out of every group). ``preview`` shows the same list, writes nothing."""
        tenant_wide(who)                       # F125: it holds in every place
        changes = item_groups.move_items(s, who.tenant_id, body.item_ids, body.group_id, preview=body.preview)
        if body.preview:
            s.rollback()
        elif changes:
            changed_by(s, who, "stock.items_regrouped", {"to": body.group_id,
                                                         "items": [{"item": c["item"], "was": c["from"]} for c in changes]})
            s.commit()
        return {"preview": body.preview, "changes": changes}

    @app.post("/api/v1/inventory/items/{item_id}/packs", status_code=201)
    def inv_pack_create(item_id: int, body: PackIn, who: Stockkeeper, s: Db):
        p = inventory.create_pack(s, who.tenant_id, item_id=item_id, name=body.name, qty_micro=body.qty_micro,
                                  barcode=body.barcode, supplier_id=body.supplier_id, supplier_sku=body.supplier_sku,
                                  actor=who.staff_id, now=settings.clock())
        out = inventory._pack_out(p)
        changed_by(s, who, "stock.pack_created", out)
        s.commit()
        return out

    @app.get("/api/v1/inventory/items/{item_id}/packs")
    def inv_packs(item_id: int, who: Stockkeeper, s: Db, include_inactive: bool = False):
        return inventory.list_packs(s, who.tenant_id, item_id, include_inactive=include_inactive)

    @app.get("/api/v1/inventory/items/{item_id}/last-prices")
    def inv_last_prices(item_id: int, who: Stockkeeper, s: Db):
        """Read-only: shown beside the price being typed, so a misplaced comma is seen at once."""
        return inventory.last_prices(s, who.tenant_id, item_id, warehouse_ids=_purchase_warehouses(s, who))

    @app.get("/api/v1/inventory/items/{item_id}/price-history")
    def inv_price_history(item_id: int, who: Stockkeeper, s: Db):
        return inventory.price_history(s, who.tenant_id, item_id, warehouse_ids=_purchase_warehouses(s, who))

    @app.put("/api/v1/inventory/packs/{pack_id}")
    def inv_pack_update(pack_id: int, body: PackUpdateIn, who: Stockkeeper, s: Db):
        tenant_wide(who)                       # F125: it holds in every place
        p = s.scalar(select(inventory.ItemPack).where(inventory.ItemPack.id == pack_id,
                                                      inventory.ItemPack.tenant_id == who.tenant_id))
        was = None if p is None else {"name": p.name, "active": p.active}
        p = inventory.update_pack(s, who.tenant_id, pack_id, name=body.name, active=body.active)
        now = {"name": p.name, "active": p.active}
        if now != was:
            changed_by(s, who, "stock.pack_changed", {"pack": p.id, "item": p.item_id, "was": was, "now": now})
        s.commit()
        return inventory._pack_out(p)

    @app.get("/api/v1/inventory/packs/lookup")
    def inv_pack_lookup(who: Stockkeeper, s: Db, barcode: str | None = None, supplier_id: int | None = None,
                        supplier_sku: str | None = None):
        """Scan a barcode or type the supplier's code: the pack and its item, ready for a line."""
        return inventory.find_pack(s, who.tenant_id, barcode=barcode, supplier_id=supplier_id,
                                   supplier_sku=supplier_sku)

    @app.post("/api/v1/inventory/warehouses", status_code=201)
    def inv_wh(body: WarehouseIn, who: Stockkeeper, s: Db):
        vis = who.visible_locations()
        if vis is not None and body.location_id not in vis:
            raise services.Forbidden("a warehouse can be added only at your own location")
        w = inventory.create_warehouse(s, who.tenant_id, location_id=body.location_id, code=body.code,
                                       name=body.name, is_default=body.is_default, now=settings.clock())
        out = {"id": w.id, "code": w.code, "name": w.name, "location_id": w.location_id, "is_default": w.is_default}
        auth.audit(s, settings.clock(), "stock.warehouse_created", "ok", tenant_id=who.tenant_id,
                   staff_id=who.staff_id, device_id=who.device_id, session_id=who.session_id, detail=json.dumps(out))
        s.commit()
        return out

    @app.put("/api/v1/inventory/warehouses/{warehouse_id}")
    def inv_wh_update(warehouse_id: int, body: WarehouseUpdateIn, who: Stockkeeper, s: Db):
        """Button audit G8: rename / "sales take stock from here". Which warehouse a place's sales
        consume from changes its cost of goods sold, so it is the place's own decision and logged."""
        w = s.scalar(select(inventory.Warehouse).where(inventory.Warehouse.id == warehouse_id,
                                                       inventory.Warehouse.tenant_id == who.tenant_id))
        if w is None:
            raise services.NotFound("warehouse not found")
        vis = who.visible_locations()
        if vis is not None and w.location_id not in vis:
            raise services.Forbidden("a warehouse is managed by its own location")
        w, was = inventory.update_warehouse(s, who.tenant_id, warehouse_id, name=body.name,
                                            make_default=bool(body.is_default), now=settings.clock())
        now = {"name": w.name, "is_default": w.is_default}
        if now != was:
            auth.audit(s, settings.clock(), "stock.warehouse_changed", "ok", tenant_id=who.tenant_id,
                       staff_id=who.staff_id, device_id=who.device_id, session_id=who.session_id,
                       detail=json.dumps({"warehouse": w.id, "code": w.code, "location": w.location_id,
                                          "was": was, "now": now}))
        s.commit()
        return {"id": w.id, "code": w.code, "name": w.name, "location_id": w.location_id, "is_default": w.is_default}

    @app.get("/api/v1/inventory/locations")
    def inv_locations(who: Stockkeeper, s: Db):
        """The places this person may add or manage a warehouse at."""
        vis = who.visible_locations()
        return [{"id": x.id, "code": x.code, "name": x.name}
                for x in s.scalars(select(Location).where(Location.tenant_id == who.tenant_id).order_by(Location.code))
                if vis is None or x.id in vis]

    @app.post("/api/v1/inventory/suppliers", status_code=201)
    def inv_supplier(body: SupplierIn, who: Stockkeeper, s: Db):
        sp = inventory.create_supplier(s, who.tenant_id, code=body.code, name=body.name)
        changed_by(s, who, "stock.supplier_created", {"supplier": sp.id, "code": sp.code})
        s.commit()
        return {"id": sp.id, "code": sp.code, "name": sp.name}

    @app.put("/api/v1/inventory/suppliers/{supplier_id}")
    def inv_supplier_save(supplier_id: int, body: SupplierEditIn, who: Stockkeeper, s: Db):
        tenant_wide(who)
        sp, changed = inventory.update_supplier(s, who.tenant_id, supplier_id, was=body.was.model_dump(),
                                                now=body.model_dump(exclude={"was"}))
        changed_fields(s, who, "stock.supplier_changed", {"supplier": sp.id}, changed)
        s.commit()
        return {"id": sp.id, "code": sp.code, "name": sp.name}

    def _purchase_warehouses(s, who) -> set[int] | None:
        vis = who.visible_locations()
        if vis is None:
            return None
        return set(s.scalars(select(inventory.Warehouse.id).where(
            inventory.Warehouse.tenant_id == who.tenant_id, inventory.Warehouse.location_id.in_(vis))))

    COSTS = ("value_cents", "unit_cost_micro", "cogs_cents", "cost_cents", "unit_cost_cents")

    def own_costs(s, who, rows: list[dict], places=("warehouse_id",)) -> list[dict]:
        """F119 (owner 26.12): a place manager sees the quantities of every place, but what the goods cost only
        where one of ``places`` of the row is the own warehouse. A hidden cost is None, never 0."""
        own = _purchase_warehouses(s, who)

        def hide(row: dict) -> dict:
            return {k: None if k in COSTS else [hide(x) for x in v] if k == "lines" else v for k, v in row.items()}
        return rows if own is None else [r if any(r[p] in own for p in places) else hide(r) for r in rows]

    def whole_company_sums(who) -> None:
        if who.visible_locations() is not None:
            raise services.Forbidden("sums of all places are for the owner or a tenant-wide manager")

    def _own_purchase_document(s, who, document_id: str, *, check_source: bool = False):
        # Warehouse identity and the original note are fixed for the life of a
        # document; correction creates another row. Check scope before any
        # posting, cancel, check, return, or learning side effect.
        D = inventory.SupplierDocument
        row = s.execute(select(D.warehouse_id, D.matches_document_id).where(
            D.id == document_id, D.tenant_id == who.tenant_id)).one_or_none()
        if row is None:
            raise services.NotFound("document not found")
        _own_warehouse(s, who, row.warehouse_id, "purchase documents are managed in your own location's warehouse")
        if check_source and row.matches_document_id is not None and who.visible_locations() is not None:
            for note in s.get(D, document_id).note_ids:
                _own_purchase_document(s, who, note)

    def _purchase_references(s, tenant_id, docs, warehouses):
        # Scope the referenced documents too. Return opaque flags, not another
        # warehouse's paper ID/number. Keep own documents visible even when an
        # old tenant-wide accountant linked two places.
        if warehouses is None:
            return {}
        refs = {ref for d in docs for ref in (*d.note_ids, d.replaced_by_id) if ref}
        allowed = set(s.scalars(select(inventory.SupplierDocument.id).where(
            inventory.SupplierDocument.tenant_id == tenant_id,
            inventory.SupplierDocument.id.in_(refs), inventory.SupplierDocument.warehouse_id.in_(warehouses))))
        out = {}
        for d in docs:
            fields = {}
            if not allowed.issuperset(d.note_ids):
                fields.update(matches_document_id=None, matches_document_ids=[], source_restricted=True,
                              lines=[{**x, "note_id": None} for x in doc_out(d)["lines"]])
            if d.replaced_by_id and d.replaced_by_id not in allowed:
                fields.update(replaced_by_id=None, replacement_restricted=True)
            out[d.id] = fields
        return out

    @app.post("/api/v1/inventory/documents", status_code=201)
    def inv_doc(body: SupplierDocIn, who: Stockkeeper, s: Db):
        _own_warehouse(s, who, body.warehouse_id, "purchase documents are managed in your own location's warehouse")
        if who.visible_locations() is not None:
            if body.replaces_document_id is not None:
                _own_purchase_document(s, who, body.replaces_document_id, check_source=True)
            for note in (body.matches_document_id, *(body.matches_document_ids or ())):
                if note is not None:
                    _own_purchase_document(s, who, note)
        d = inventory.create_document(
            s, who.tenant_id, supplier_id=body.supplier_id, doc_type=body.doc_type, doc_no=body.doc_no,
            doc_date=body.doc_date, warehouse_id=body.warehouse_id, freight_cents=body.freight_cents,
            lines=[inventory.DocLine(x.item_id, x.qty_micro, x.net_cents, x.vat_rate_bp, x.vat_recoverable,
                                     pack_id=x.pack_id, pack_count=x.pack_count, supplier_name=x.supplier_name,
                                     supplier_code=x.supplier_code, remember_name=x.remember_name, note_id=x.note_id)
                   for x in body.lines],
            actor=who.staff_id, now=settings.clock(), matches_document_id=body.matches_document_id,
            note_ids=body.matches_document_ids,
            on_learned=lambda change: changed_by(s, who, "stock.supplier_name_learned", change), review=body.review,
            replaces_document_id=body.replaces_document_id,
            on_replaced=lambda was, new_id: changed_by(s, who, "stock.document_corrected", {**was, "now": new_id}),
            paper_net_cents=body.paper_net_cents, order_id=body.order_id)
        return doc_out(d, {})

    @app.post("/api/v1/inventory/documents/{document_id}/cancel")
    def inv_doc_cancel(document_id: str, who: Stockkeeper, s: Db):
        """A draft entered by mistake: never touched stock, stays readable, and its number is free again."""
        _own_purchase_document(s, who, document_id, check_source=True)
        was = inventory.cancel_draft(s, who.tenant_id, document_id)
        changed_by(s, who, "stock.document_cancelled", was)
        s.commit()
        return {"id": document_id, "status": "cancelled"}

    @app.post("/api/v1/inventory/documents/{document_id}/lines/{line_no}/check")
    def inv_line_check(document_id: str, line_no: int, body: LineCheckIn, who: Stockkeeper, s: Db):
        """S2: what actually arrived for one line (OK / short / damaged / extra). Append-only."""
        _own_purchase_document(s, who, document_id, check_source=True)
        c, was = inventory.check_line(
            s, who.tenant_id, document_id, line_no, status=body.status, received_qty_micro=body.received_qty_micro,
            received_pack_count=body.received_pack_count, received_net_cents=body.received_net_cents,
            note=body.note, actor=who.staff_id, now=settings.clock())
        # AuthEvent.detail is bounded to 300 characters. The full note already
        # lives in the immutable ReceivingCheck. Link that row rather than
        # truncating JSON (escaped quotes and Unicode notes can exceed the bound).
        def check_values(row):
            return None if row is None else {"status": row.status,
                "received_qty_micro": row.received_qty_micro, "received_net_cents": row.received_net_cents}
        detail = json.dumps({"document": document_id, "line": line_no, "check_id": c.id,
                             "now": check_values(c), "was": check_values(was)}, separators=(",", ":"))
        auth.audit(s, settings.clock(), "stock.line_checked", "ok", tenant_id=who.tenant_id,
                   staff_id=who.staff_id, device_id=who.device_id, session_id=who.session_id, detail=detail)
        s.commit()
        return check_out(c)

    @app.post("/api/v1/inventory/receiving/match")
    def inv_receiving_match(body: MatchIn, who: Stockkeeper, s: Db):
        """Read-only: what each supplier line most likely is. Known codes and confirmed names are
        'matched'; similar names are only 'suggested' and never confirmed by the server."""
        return receiving.match_lines(s, who.tenant_id, body.supplier_id,
                                     [x.model_dump() for x in body.lines])

    @app.get("/api/v1/inventory/suppliers/{supplier_id}/names")
    def inv_supplier_names(supplier_id: int, who: Stockkeeper, s: Db):
        """What this supplier's names were confirmed to mean (and by whom)."""
        return receiving.list_names(s, who.tenant_id, supplier_id)

    @app.post("/api/v1/inventory/documents/{document_id}/post")
    def inv_post(document_id: str, who: Stockkeeper, s: Db, body: DocumentPostIn | None = None):
        _own_purchase_document(s, who, document_id, check_source=True)
        return doc_with_checks(s, inventory.post_document(s, who.tenant_id, document_id, actor=who.staff_id,
                                                          now=settings.clock(), day_of=_day_of,
                                                          happened_at=body.happened_at if body else None))

    @app.get("/api/v1/inventory/documents/{document_id}/counted-since")
    def inv_counted_since(document_id: str, who: Stockkeeper, s: Db):
        """F156: goods of this draft that were counted on or after its date. Whoever confirms it says when they came."""
        _own_purchase_document(s, who, document_id, check_source=True)
        d = s.scalar(select(inventory.SupplierDocument).where(inventory.SupplierDocument.id == document_id,
                                                              inventory.SupplierDocument.tenant_id == who.tenant_id))
        return inventory.counted_since(s, d, _day_of)

    @app.post("/api/v1/inventory/documents/{document_id}/returns", status_code=201)
    def inv_return(document_id: str, body: ReturnIn, who: Stockkeeper, s: Db, response: Response):
        _own_purchase_document(s, who, document_id, check_source=True)
        now = settings.clock()
        r, created = inventory.return_to_supplier(
            s, who.tenant_id, document_id, item_id=body.item_id, qty_micro=body.qty_micro, return_no=body.return_no,
            now=now, actor=who.staff_id, bdate=services.business_date_for(now, settings))
        if not created:
            response.status_code = 200      # the same return number again: nothing moved
        return {"return_no": r.return_no, "item_id": r.item_id, "qty_micro": -r.qty_micro,
                "value_cents": -r.value_cents, "business_date": r.business_date.isoformat()}

    # What the suppliers owe back, and their credit notes. No stock and no cost moves here.
    @app.get("/api/v1/inventory/credits/owed")
    def inv_credits_owed(who: Stockkeeper, s: Db):
        return [{**x, "date": x["date"].isoformat()} for x in supplier_credits.owed(
            s, who.tenant_id, warehouse_ids=_purchase_warehouses(s, who))]

    @app.get("/api/v1/inventory/credits/discountable")
    def inv_credits_discountable(who: Stockkeeper, s: Db, supplier_id: int):
        """Posted invoices whose price a credit note can still put down, and their goods."""
        return supplier_credits.discountable(s, who.tenant_id, supplier_id=supplier_id, warehouse_ids=_purchase_warehouses(s, who))

    @app.get("/api/v1/inventory/credits")
    def inv_credits(who: Stockkeeper, s: Db):
        return supplier_credits.listed(s, who.tenant_id, warehouse_ids=_purchase_warehouses(s, who))

    def _own_credit(s, who, sources, credit_id: int | None = None) -> None:
        """A place writes and takes back only what is wholly its own; another company's is not found."""
        own = _purchase_warehouses(s, who)
        if credit_id is not None:
            if not supplier_credits.listed(s, who.tenant_id, credit_id=credit_id):
                raise services.NotFound("credit note not found")
            if not supplier_credits.listed(s, who.tenant_id, credit_id=credit_id, warehouse_ids=own):
                raise services.Forbidden("purchase documents are managed in your own location's warehouse")
            sources = [x["source"] for x in supplier_credits.listed(s, who.tenant_id, credit_id=credit_id)[0]["lines"]]
        for doc_id in {x.split(":")[1] for x in sources if x.startswith("discount:")}:
            _own_purchase_document(s, who, doc_id, check_source=True)      # its goods may lie in another place
        if credit_id is None and own is not None:
            theirs = {x["source"] for x in supplier_credits.owed(s, who.tenant_id, settled=True)}
            theirs -= {x["source"] for x in supplier_credits.owed(s, who.tenant_id, settled=True, warehouse_ids=own)}
            if theirs & set(sources):
                raise services.Forbidden("purchase documents are managed in your own location's warehouse")

    @app.post("/api/v1/inventory/credits", status_code=201)
    def inv_credit_new(body: SupplierCreditIn, who: Stockkeeper, s: Db, response: Response):
        _own_credit(s, who, [x.source for x in body.lines])
        c, created = supplier_credits.create(
            s, who.tenant_id, supplier_id=body.supplier_id, credit_no=body.credit_no, credit_date=body.credit_date,
            lines=[(x.source, x.net_cents) for x in body.lines], actor=who.staff_id, now=settings.clock())
        if created:
            changed_by(s, who, "stock.credit_saved", {"credit": c.id, "credit_no": c.credit_no, "supplier": c.supplier_id,
                                                      "net_cents": sum(x.net_cents for x in c.lines), "lines": len(c.lines)})
        else:
            response.status_code = 200      # the same note again: nothing was added
        s.commit()
        return supplier_credits.listed(s, who.tenant_id, credit_id=c.id)[0]

    @app.post("/api/v1/inventory/credits/{credit_id}/cancel")
    def inv_credit_cancel(credit_id: int, who: Stockkeeper, s: Db):
        _own_credit(s, who, (), credit_id)
        c = supplier_credits.cancel(s, who.tenant_id, credit_id, actor=who.staff_id, now=settings.clock())
        changed_by(s, who, "stock.credit_taken_back", {"credit": c.id, "credit_no": c.credit_no, "supplier": c.supplier_id})
        s.commit()
        return supplier_credits.listed(s, who.tenant_id, credit_id=credit_id)[0]

    @app.post("/api/v1/inventory/recipes", status_code=201)
    def inv_recipe(body: RecipeIn, who: Stockkeeper, s: Db):
        tenant_wide(who)                       # F125: it holds in every place
        now = settings.clock()
        today, valid_from = services.business_date_for(now, settings), body.valid_from
        if valid_from == now.astimezone(ZoneInfo(settings.business_timezone)).date():
            valid_from = today          # F70: "from today", after midnight, is the business day that still runs
        r = inventory.set_recipe(s, who.tenant_id, product_id=body.product_id, output_item_id=body.output_item_id,
                                 lines=[(x.item_id, x.taken(), x.loss_bp) for x in body.lines], yield_micro=body.yield_micro,
                                 valid_from=valid_from, now=now, today=today)
        changed_by(s, who, "stock.recipe_saved", {"recipe": r.id, "version": r.version, "product": r.product_id,
                                                  "output_item": r.output_item_id, "lines": len(r.lines)})
        s.commit()
        return {"id": r.id, "version": r.version, "valid_from": r.valid_from.isoformat()}

    @app.get("/api/v1/inventory/dish-card")
    def inv_dish_card(who: Stockkeeper, s: Db, product_id: int | None = None, output_item_id: int | None = None):
        return dishes.card(s, who.tenant_id, dishes.Dish(product_id=product_id, output_item_id=output_item_id))

    @app.post("/api/v1/inventory/dish-card")
    def inv_dish_card_save(body: dishes.CardIn, who: Stockkeeper, s: Db):
        tenant_wide(who)                       # F125: like the recipe, it holds in every place
        if dishes.save(s, who, body, settings.clock()):
            changed_by(s, who, "stock.dish_card_saved", {"product": body.product_id, "output_item": body.output_item_id})
        s.commit()
        return dishes.card(s, who.tenant_id, body)

    @app.post("/api/v1/inventory/dish-pictures", status_code=201)
    def inv_dish_picture_add(body: dishes.PictureIn, who: Stockkeeper, s: Db, response: Response):
        tenant_wide(who)
        ident, new = dishes.add_picture(s, who, body, settings.clock())
        if new:
            changed_by(s, who, "stock.dish_picture_added", {"product": body.product_id, "output_item": body.output_item_id, "picture": ident})
        else:
            response.status_code = 200
        s.commit()
        return dishes.card(s, who.tenant_id, body)

    @app.get("/api/v1/inventory/dish-pictures/{picture_id}")
    def inv_dish_picture(picture_id: str, who: Stockkeeper, s: Db, small: bool = False):
        return _jpeg(s, who, picture_id, small)

    @app.post("/api/v1/inventory/dish-pictures/{picture_id}/remove")
    def inv_dish_picture_remove(picture_id: str, who: Stockkeeper, s: Db):
        tenant_wide(who)
        p = dishes.remove_picture(s, who.tenant_id, picture_id, settings.clock())
        changed_by(s, who, "stock.dish_picture_removed", {"card": p.card_id, "picture": picture_id})
        s.commit()
        return {"removed": picture_id}

    @app.post("/api/v1/inventory/dish-pictures/{picture_id}/first")
    def inv_dish_picture_first(picture_id: str, who: Stockkeeper, s: Db):
        tenant_wide(who)
        dishes.first_picture(s, who.tenant_id, picture_id, settings.clock())
        changed_by(s, who, "stock.dish_picture_first", {"picture": picture_id})
        s.commit()
        return {"first": picture_id}

    @app.get("/api/v1/inventory/items/{item_id}/used-in")
    def inv_used_in(item_id: int, who: Stockkeeper, s: Db):
        return recipe_use.used_in(s, who.tenant_id, item_id, services.business_date_for(settings.clock(), settings))

    @app.post("/api/v1/inventory/items/{item_id}/used-in/preview")
    def inv_change_use_preview(item_id: int, body: UsedInIn, who: Stockkeeper, s: Db):
        return recipe_use.cost_of_change(s, who.tenant_id, item_id, [x.model_dump() for x in body.lines],
                                         today=services.business_date_for(settings.clock(), settings),
                                         warehouse_ids=_purchase_warehouses(s, who))

    @app.post("/api/v1/inventory/items/{item_id}/used-in")
    def inv_change_use(item_id: int, body: UsedInIn, who: Stockkeeper, s: Db):
        """Other goods or another quantity in many recipes at once: the same right as saving each of them."""
        tenant_wide(who)                       # F125: it holds in every place
        now = settings.clock()
        today = services.business_date_for(now, settings)
        saved = recipe_use.change_use(s, who.tenant_id, item_id, [x.model_dump() for x in body.lines], today=today, now=now)
        for r in saved:
            changed_by(s, who, "stock.recipe_goods_changed", {"recipe": r.id, "version": r.version, "product": r.product_id,
                                                              "output_item": r.output_item_id, "item": item_id})
        s.commit()
        return {**recipe_use.used_in(s, who.tenant_id, item_id, today), "changed": len(saved)}

    @app.post("/api/v1/inventory/sell-item")
    def inv_sell_item(body: SellItemIn, who: Stockkeeper, s: Db):
        tenant_wide(who)              # like the product card: the link affects every outlet
        now = settings.clock()
        item_id = body.item_id
        if body.new_item is not None:
            it = inventory.new_sold_item(s, who.tenant_id, product_id=body.product_id, name=body.new_item.name,
                                         group_id=body.new_item.group_id)
            changed_by(s, who, "stock.item_created", {"item": it.id, "sku": it.sku, "kind": it.kind, "uom": it.uom,
                                                      "group": it.group_id}, now)
            item_id = it.id
        p, change = inventory.sell_item(s, who.tenant_id, product_id=body.product_id, item_id=item_id, now=now,
                                        as_resale=body.as_resale)
        if change:
            auth.audit(s, now, "stock.offer_linked", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
                       device_id=who.device_id, session_id=who.session_id, detail=json.dumps(change))
        s.commit()
        return {"product_id": p.id, "stock_mode": p.stock_mode, "stock_item_id": p.stock_item_id, "version": p.version}

    @app.post("/api/v1/inventory/transfers", status_code=201)
    def inv_transfer(body: TransferIn, who: Stockkeeper, s: Db, response: Response,
                     idempotency_key: Annotated[str, Header(min_length=8, max_length=64)]):
        """#14: the SENDING place decides (its manager / stockkeeper); the receiver may be any place."""
        src = s.scalar(select(inventory.Warehouse).where(inventory.Warehouse.id == body.from_warehouse_id,
                                                         inventory.Warehouse.tenant_id == who.tenant_id))
        if src is None:
            raise services.NotFound("warehouse not found")
        vis = who.visible_locations()
        if vis is not None and src.location_id not in vis:
            raise services.Forbidden("goods are sent from your own location's warehouse")
        out, created = inventory.transfer(
            s, who.tenant_id, from_warehouse_id=body.from_warehouse_id, to_warehouse_id=body.to_warehouse_id,
            lines=[inventory.TransferLine(x.item_id, x.qty_micro) for x in body.lines], key=idempotency_key,
            now=settings.clock(), happened_at=body.happened_at,
            bdate=services.business_date_for(body.happened_at or settings.clock(), settings),
            before_commit=lambda value: changed_by(s, who, "stock.transferred", {
                "transfer": idempotency_key, "from": body.from_warehouse_id, "to": body.to_warehouse_id,
                "value_cents": value}))
        if not created:
            response.status_code = 200
        return out

    @app.get("/api/v1/inventory/transfers")
    def inv_transfers(who: Stockkeeper, s: Db):
        return own_costs(s, who, inventory.list_transfers(s, who.tenant_id), ("from_warehouse_id", "to_warehouse_id"))

    @app.post("/api/v1/inventory/production", status_code=201)
    def inv_produce(body: ProduceIn, who: Stockkeeper, s: Db, response: Response,
                    idempotency_key: Annotated[str, Header(min_length=8, max_length=128)]):
        """Button audit G8: a place produces in its own warehouse (like a transfer is sent from it)."""
        wh = s.scalar(select(inventory.Warehouse).where(inventory.Warehouse.id == body.warehouse_id,
                                                        inventory.Warehouse.tenant_id == who.tenant_id))
        if wh is None:
            raise services.NotFound("warehouse not found")
        vis = who.visible_locations()
        if vis is not None and wh.location_id not in vis:
            raise services.Forbidden("a batch is produced in your own location's warehouse")
        now = settings.clock()
        b, created = inventory.produce(
            s, who.tenant_id, output_item_id=body.output_item_id, warehouse_id=body.warehouse_id,
            batches=body.batches, idempotency_key=idempotency_key, actor=who.staff_id, now=now,
            bdate=services.business_date_for(body.happened_at or now, settings), happened_at=body.happened_at,
            before_commit=lambda b: changed_by(s, who, "stock.produced", {
                "batch": b.id, "item": b.output_item_id, "warehouse": b.warehouse_id, "batches": body.batches,
                "cost_cents": b.cost_cents}, now))
        out = inventory.batch_out(s, b)
        if not created:
            response.status_code = 200      # the same key again: nothing was produced twice
        return out

    def _own_warehouse(s, who, warehouse_id: int, why: str):
        wh = s.scalar(select(inventory.Warehouse).where(inventory.Warehouse.id == warehouse_id,
                                                        inventory.Warehouse.tenant_id == who.tenant_id))
        if wh is None:
            raise services.NotFound("warehouse not found")
        vis = who.visible_locations()
        if vis is not None and wh.location_id not in vis:
            raise services.Forbidden(why)
        return wh

    def _own_count(s, who, count_id: str):
        c = s.scalar(select(StockCount).where(StockCount.id == count_id, StockCount.tenant_id == who.tenant_id))
        if c is None:
            raise services.NotFound("stock count not found")
        _own_warehouse(s, who, c.warehouse_id, "a count is made in your own location's warehouse")
        return c

    @app.post("/api/v1/inventory/write-offs", status_code=201)
    def inv_write_off(body: WriteOffIn, who: Stockkeeper, s: Db, response: Response,
                      idempotency_key: Annotated[str, Header(min_length=8, max_length=64)]):
        """#60 S1: a place writes off goods from its own warehouse, at average cost (an expense)."""
        _own_warehouse(s, who, body.warehouse_id, "goods are written off from your own location's warehouse")
        now = settings.clock()
        out, created = inventory.write_off(
            s, who.tenant_id, warehouse_id=body.warehouse_id, reason=body.reason, note=body.note,
            lines=[inventory.WriteOffLine(x.item_id, x.qty_micro, x.product_id, x.quantity) for x in body.lines],
            key=idempotency_key, actor=who.staff_id, now=now, happened_at=body.happened_at,
            bdate=services.business_date_for(body.happened_at or now, settings))
        if created:
            auth.audit(s, now, "stock.written_off", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
                       device_id=who.device_id, session_id=who.session_id,
                       detail=json.dumps({"write_off": out["id"], "warehouse": out["warehouse_id"],
                                          "reason": out["reason"], "lines": len(out["lines"]),
                                          "value_cents": out["value_cents"]}))
            s.commit()
        else:
            response.status_code = 200      # the same key again: nothing was written off twice
        return out

    @app.get("/api/v1/inventory/write-offs")
    def inv_write_offs(who: Stockkeeper, s: Db):
        return inventory.list_write_offs(s, who.tenant_id, who.visible_locations())

    # Opening stock is a separate first-use balance, not an ordinary count gain.
    from . import opening_stock

    @app.post("/api/v1/inventory/opening-stock", status_code=201)
    def inv_opening_prepare(body: OpeningIn, who: Stockkeeper, s: Db, response: Response,
                            idempotency_key: Annotated[str, Header(min_length=8,max_length=64)]):
        _own_warehouse(s,who,body.warehouse_id,"opening stock belongs to your own warehouse")
        now=settings.clock()
        row,created=opening_stock.prepare(s,who.tenant_id,warehouse_id=body.warehouse_id,as_of=body.as_of,
            source=body.source,lines=[x.model_dump() for x in body.lines],key=idempotency_key,actor=who.staff_id,now=now,
            audit=lambda event,row:changed_by(s,who,event,{"opening":row.id,"warehouse":row.warehouse_id,"value_cents":row.total_cents},now))
        if not created:response.status_code=200
        return opening_stock.out(s,row)

    @app.get("/api/v1/inventory/opening-stock")
    def inv_opening_list(who:Stockkeeper,s:Db):
        return opening_stock.list_openings(s,who.tenant_id,who.visible_locations())

    @app.get("/api/v1/inventory/opening-stock/{intent_id}")
    def inv_opening_get(intent_id:str,who:Stockkeeper,s:Db):
        row=opening_stock._intent(s,who.tenant_id,intent_id)
        _own_warehouse(s,who,row.warehouse_id,"opening stock belongs to your own warehouse")
        return opening_stock.out(s,row)

    def opening_decide(row,who,s,response,action):
        intent_id=row.id
        if action=="posted":whole_company_sums(who)
        now=settings.clock()
        row,created=opening_stock.decide(s,who.tenant_id,intent_id,action=action,actor=who.staff_id,now=now,
            bdate_for=lambda t:services.business_date_for(t,settings),
            audit=lambda event,row:changed_by(s,who,event,{"opening":row.id,"warehouse":row.warehouse_id,"value_cents":row.total_cents},now))
        response.status_code=201 if created else 200
        return opening_stock.out(s,row)

    @app.post("/api/v1/inventory/opening-stock/{intent_id}/post",status_code=201)
    def inv_opening_post(intent_id:str,body:OpeningPostIn,who:Stockkeeper,s:Db,response:Response):
        if not body.cutover_confirmed:
            raise inventory.InvalidInventory("confirm that the warehouse has not gone live and all stock counts are verified")
        row=opening_stock._intent(s,who.tenant_id,intent_id)
        _own_warehouse(s,who,row.warehouse_id,"opening stock belongs to your own warehouse")
        return opening_decide(row,who,s,response,"posted")

    @app.post("/api/v1/inventory/opening-stock/{intent_id}/cancel",status_code=201)
    def inv_opening_cancel(intent_id:str,who:Stockkeeper,s:Db,response:Response):
        row=opening_stock._intent(s,who.tenant_id,intent_id)
        _own_warehouse(s,who,row.warehouse_id,"opening stock belongs to your own warehouse")
        return opening_decide(row,who,s,response,"cancelled")

    @app.post("/api/v1/inventory/counts", status_code=201)
    def inv_count_new(body: CountIn, who: Stockkeeper, s: Db):
        _own_warehouse(s, who, body.warehouse_id, "a count is made in your own location's warehouse")
        c = inventory.create_count(s, who.tenant_id, warehouse_id=body.warehouse_id, as_of=body.as_of,
                                   note=body.note, actor=who.staff_id, now=settings.clock())
        return inventory.count_out(s, c, blind=True)

    @app.get("/api/v1/inventory/counts")
    def inv_counts(who: Stockkeeper, s: Db):
        return inventory.list_counts(s, who.tenant_id, who.visible_locations())

    @app.get("/api/v1/inventory/counts/{count_id}")
    def inv_count_get(count_id: str, who: Stockkeeper, s: Db, blind: bool = False):
        return inventory.count_out(s, _own_count(s, who, count_id), blind=blind)

    @app.put("/api/v1/inventory/counts/{count_id}/lines")
    def inv_count_lines(count_id: str, body: CountLinesIn, who: Stockkeeper, s: Db, blind: bool = False):
        _own_count(s, who, count_id)
        c = inventory.set_count_lines(s, who.tenant_id, count_id,
                                      [(x.item_id, x.counted_qty_micro, x.confirm_zero, x.counted_ago_s)
                                       for x in body.lines],
                                      now=settings.clock())
        return inventory.count_out(s, c, blind=blind)

    @app.post("/api/v1/inventory/items/{item_id}/count", status_code=201)
    def inv_count_one(item_id: int, body: CountOneIn, who: Stockkeeper, s: Db, response: Response):
        """One goods counted on the spot (the product card). A count like any other: same booking, same history."""
        _own_warehouse(s, who, body.warehouse_id, "a count is made in your own location's warehouse")
        c = inventory.create_count(s, who.tenant_id, warehouse_id=body.warehouse_id, as_of=None, note=None,
                                   actor=who.staff_id, now=settings.clock())
        count_id = c.id
        try:
            inventory.set_count_lines(s, who.tenant_id, count_id, [(item_id, body.counted_qty_micro, body.confirm_zero, 0)],
                                      now=settings.clock())
            return inv_count_post(count_id, who, s, response)
        except services.DomainError:
            s.rollback()
            inventory.cancel_count(s, who.tenant_id, count_id)      # nothing half done is left to finish
            raise

    @app.post("/api/v1/inventory/counts/{count_id}/cancel")
    def inv_count_cancel(count_id: str, who: Stockkeeper, s: Db):
        _own_count(s, who, count_id)
        return inventory.count_out(s, inventory.cancel_count(s, who.tenant_id, count_id), blind=True)

    @app.post("/api/v1/inventory/counts/{count_id}/post")
    def inv_count_post(count_id: str, who: Stockkeeper, s: Db, response: Response):
        """Book the differences of a count (gains at average cost, losses at average cost)."""
        _own_count(s, who, count_id)
        now = settings.clock()
        c, posted = inventory.post_count(s, who.tenant_id, count_id, actor=who.staff_id, now=now,
                                         bdate_for=lambda t: services.business_date_for(t, settings))
        out = inventory.count_out(s, c)
        if posted:
            auth.audit(s, now, "stock.count.posted", "ok", tenant_id=who.tenant_id, staff_id=who.staff_id,
                       device_id=who.device_id, session_id=who.session_id,
                       detail=json.dumps({"count": c.id, "warehouse": c.warehouse_id, "as_of": c.as_of.isoformat(),
                                          "counted": out["summary"]["counted"], "gain_cents": c.gain_cents,
                                          "loss_cents": c.loss_cents}))
            s.commit()
        else:
            response.status_code = 200      # posted already: nothing was booked twice
        return out

    @app.get("/api/v1/inventory/production")
    def inv_production(who: Stockkeeper, s: Db):
        return own_costs(s, who, inventory.list_production(s, who.tenant_id))

    @app.get("/api/v1/inventory/production/plan")
    def inv_production_plan(warehouse_id: int, who: Stockkeeper, s: Db, ahead: Annotated[int, Query(ge=0, le=1)] = 1):
        """What to make for today (0) or tomorrow (1) in one own warehouse. Read-only advice; nothing is made."""
        wh = _own_warehouse(s, who, warehouse_id, "goods are made in your own location's warehouse")
        today = services.business_date_for(settings.clock(), settings)
        return prep.plan(s, who.tenant_id, wh, today + timedelta(days=ahead), today=today)

    def _own_production_batch(s, who, batch_id: str):
        batch = s.scalar(select(inventory.ProductionBatch).where(
            inventory.ProductionBatch.id == batch_id, inventory.ProductionBatch.tenant_id == who.tenant_id))
        if batch is None:
            raise services.NotFound("production batch not found")
        _own_warehouse(s, who, batch.warehouse_id, "production entries are visible in your own location")
        return batch

    @app.get("/api/v1/inventory/production/{batch_id}/stock-entries")
    def inv_production_entries(batch_id: str, who: Stockkeeper, s: Db):
        return inventory.production_batch_entries(s, _own_production_batch(s, who, batch_id))

    @app.get("/api/v1/inventory/production/{batch_id}")
    def inv_production_batch(batch_id: str, who: Stockkeeper, s: Db):
        batch = _own_production_batch(s, who, batch_id)
        return {**inventory.batch_out(s, batch), "stock_entries": inventory.production_batch_entries(s, batch)}

    @app.get("/api/v1/inventory/stock")
    def inv_stock(who: Stockkeeper, s: Db):
        return own_costs(s, who, inventory.stock(s, who.tenant_id))

    @app.get("/api/v1/inventory/to-order")
    def inv_to_order(who: Stockkeeper, s: Db):
        """What is below its minimum in the caller's own warehouses. Read-only advice; nothing is ordered."""
        return stock_order.to_order(s, who.tenant_id, today=services.business_date_for(settings.clock(), settings),
                                    locations=who.visible_locations())

    @app.get("/api/v1/inventory/orderable")
    def inv_orderable(warehouse_id: int, who: Stockkeeper, s: Db):
        """Goods to add to an order for one own warehouse, also when enough of them is left."""
        _own_warehouse(s, who, warehouse_id, "goods are ordered for your own location's warehouse")
        return stock_order.orderable(s, who.tenant_id, warehouse_id, scope=_purchase_warehouses(s, who),
                                     today=services.business_date_for(settings.clock(), settings))

    @app.get("/api/v1/inventory/orders")
    def inv_orders(who: Stockkeeper, s: Db):
        return stock_order.orders(s, who.tenant_id, warehouse_ids=_purchase_warehouses(s, who))

    @app.post("/api/v1/inventory/orders", status_code=201)
    def inv_order_sent(body: OrderSentIn, who: Stockkeeper, s: Db):
        """The person sent this order to the supplier. Nothing is sent, booked or moved by it."""
        _own_warehouse(s, who, body.warehouse_id, "goods are ordered for your own location's warehouse")
        o = stock_order.place_order(s, who.tenant_id, supplier_id=body.supplier_id, warehouse_id=body.warehouse_id,
                                    lines=[x.model_dump() for x in body.lines], actor=who.staff_id, now=settings.clock())
        changed_by(s, who, "stock.order_placed", {"order": o.id, "supplier": o.supplier_id, "warehouse": o.warehouse_id,
                                                  "lines": len(o.lines)})
        s.commit()
        return stock_order.orders(s, who.tenant_id, order_id=o.id)[0]

    @app.put("/api/v1/inventory/orders/{order_id}")
    def inv_order_closed(order_id: str, body: OrderClosedIn, who: Stockkeeper, s: Db):
        """Nothing more comes of this order (or, after all, it does)."""
        found = stock_order.orders(s, who.tenant_id, order_id=order_id)
        if not found:
            raise services.NotFound("order not found")
        _own_warehouse(s, who, found[0]["warehouse_id"], "orders are kept in your own location's warehouse")
        if stock_order.set_closed(s, who.tenant_id, order_id, body.closed, actor=who.staff_id, now=settings.clock()):
            changed_by(s, who, "stock.order_closed", {"order": order_id, "closed": body.closed})
        s.commit()
        return stock_order.orders(s, who.tenant_id, order_id=order_id)[0]

    @app.get("/api/v1/inventory/levels")
    def inv_levels(who: Stockkeeper, s: Db, warehouse_id: Annotated[int, Query(ge=1)]):
        _own_warehouse(s, who, warehouse_id, "minimums are set for your own location's warehouse")
        return stock_order.levels(s, who.tenant_id, warehouse_id)

    @app.put("/api/v1/inventory/levels")
    def inv_levels_save(body: LevelsIn, who: Stockkeeper, s: Db):
        _own_warehouse(s, who, body.warehouse_id, "minimums are set for your own location's warehouse")
        changed = stock_order.set_levels(s, who.tenant_id, body.warehouse_id, [x.model_dump() for x in body.lines],
                                         actor=who.staff_id, now=settings.clock())
        for x in changed:
            changed_by(s, who, "stock.level_changed", x)
        s.commit()
        return {"changed": len(changed)}

    @app.get("/api/v1/inventory/items/{item_id}/card")
    def inv_card(item_id: int, who: Stockkeeper, s: Db):
        return own_costs(s, who, inventory.stock_card(s, who.tenant_id, item_id))

    @app.get("/api/v1/inventory/reconciliation")
    def inv_recon(who: Stockkeeper, s: Db):
        whole_company_sums(who)
        return inventory.reconcile(s, who.tenant_id)

    @app.get("/api/v1/inventory/price-variances")
    def inv_price_variances(who: Stockkeeper, s: Db):
        return inventory.price_variances(s, who.tenant_id, _purchase_warehouses(s, who))

    @app.get("/api/v1/inventory/margin")
    def inv_margin(who: Stockkeeper, s: Db, business_date: date | None = None):
        whole_company_sums(who)
        bdate = business_date or services.business_date_for(settings.clock(), settings)
        rep = services.daily_summary(s, who.tenant_id, bdate)
        revenue = rep["net_total_cents"] - rep["net_vat_cents"]  # net of VAT, after refunds
        cost = inventory.cogs(s, who.tenant_id, bdate)
        return {"business_date": bdate.isoformat(), "net_revenue_cents": revenue, "cogs_cents": cost,
                "gross_margin_cents": revenue - cost}

    def recipe_out(r) -> dict | None:
        if r is None:
            return None
        return {"id": r.id, "version": r.version, "valid_from": r.valid_from.isoformat(), "product_id": r.product_id,
                "output_item_id": r.output_item_id, "yield_micro": r.yield_micro,
                "lines": [{"item_id": ln.item_id, "qty_micro": ln.qty_micro, "loss_bp": ln.loss_bp or 0,
                           "clean_micro": inventory.clean_qty(ln.qty_micro, ln.loss_bp)} for ln in r.lines]}

    @app.get("/api/v1/inventory/items")
    def inv_items(who: Stockkeeper, s: Db, group_id: Annotated[int | None, Query()] = None,
                  ungrouped: Annotated[bool, Query()] = False,
                  in_use: Annotated[bool | None, Query()] = None,
                  q: Annotated[str | None, Query(max_length=100)] = None):
        """G1: ``group_id`` lists that group and every subgroup below it; ``ungrouped`` the rest."""
        stmt = select(inventory.Item).where(inventory.Item.tenant_id == who.tenant_id)
        if group_id is not None:
            stmt = stmt.where(inventory.Item.group_id.in_(item_groups.subtree(s, who.tenant_id, group_id)))
        elif ungrouped:
            stmt = stmt.where(inventory.Item.group_id.is_(None))
        if in_use is not None:
            stmt = stmt.where(inventory.Item.active.is_(in_use))
        if q and q.strip():
            stmt = stmt.where(literal_contains(s, inventory.Item.name, q)
                              | literal_contains(s, inventory.Item.sku, q))
        return [{"id": i.id, "sku": i.sku, "name": i.name, "kind": i.kind, "uom": i.uom, "group_id": i.group_id,
                 "active": i.active}
                for i in s.scalars(stmt.order_by(inventory.Item.name))]

    @app.get("/api/v1/inventory/suppliers")
    def inv_suppliers(who: Stockkeeper, s: Db):
        return [{"id": x.id, "code": x.code, "name": x.name}
                for x in s.scalars(select(inventory.Supplier).where(inventory.Supplier.tenant_id == who.tenant_id)
                                   .order_by(inventory.Supplier.name))]

    @app.get("/api/v1/inventory/warehouses")
    def inv_warehouses(who: Stockkeeper, s: Db):
        vis = who.visible_locations()
        return [{"id": w.id, "code": w.code, "name": w.name, "location_id": w.location_id, "is_default": w.is_default,
                 "can_receive": vis is None or w.location_id in vis}
                for w in s.scalars(select(inventory.Warehouse).where(inventory.Warehouse.tenant_id == who.tenant_id)
                                   .order_by(inventory.Warehouse.id))]

    @app.get("/api/v1/inventory/documents")
    def inv_docs(who: Stockkeeper, s: Db, status: Literal["draft", "posted", "cancelled"] | None = None,
                 q: Annotated[str | None, Query(max_length=100)] = None,
                 date_from: date | None = None, date_to: date | None = None):
        """At most ``inventory.LISTED`` documents, drafts first, then the newest; search to find older ones."""
        warehouses = _purchase_warehouses(s, who)
        docs = inventory.list_documents(s, who.tenant_id, status, q=q, date_from=date_from, date_to=date_to,
                                        warehouse_ids=warehouses)
        back = inventory.supplier_returns(s, who.tenant_id, {d.id for d in docs})
        other = inventory.linked_numbers(s, who.tenant_id, docs, warehouses)
        refs = _purchase_references(s, who.tenant_id, docs, warehouses)
        checks = inventory.latest_checks(s, who.tenant_id, [d.id for d in docs if d.review])
        return [{**doc_out(d, checks.get(d.id)), **inventory.document_total(d), "returns": back.get(d.id, []),
                 "linked_no": other.get(d.id), **refs.get(d.id, {}),
                 **({"linked_restricted": True} if d.id in other and other[d.id] is None else {})} for d in docs]

    @app.get("/api/v1/inventory/documents/open-notes")
    def inv_open_notes(who: Stockkeeper, s: Db, supplier_id: int, invoice_id: Annotated[str | None, Query(max_length=36)] = None):
        """Goods of this supplier that came with a delivery note and wait for an invoice."""
        docs = inventory.open_notes(s, who.tenant_id, supplier_id, invoice_id=invoice_id,
                                    warehouse_ids=_purchase_warehouses(s, who))
        checks = inventory.latest_checks(s, who.tenant_id, [d.id for d in docs if d.review])
        return [{**doc_out(d, checks.get(d.id)), **inventory.document_total(d)} for d in docs]

    @app.get("/api/v1/inventory/documents/{document_id}")
    def inv_doc_get(document_id: str, who: Stockkeeper, s: Db):
        _own_purchase_document(s, who, document_id)
        d = s.scalar(select(inventory.SupplierDocument).where(inventory.SupplierDocument.id == document_id,
                                                              inventory.SupplierDocument.tenant_id == who.tenant_id))
        refs = _purchase_references(s, who.tenant_id, [d], _purchase_warehouses(s, who))
        return {**doc_with_checks(s, d), **inventory.document_total(d), **refs.get(d.id, {})}

    @app.get("/api/v1/inventory/documents/{document_id}/stock-entries")
    def inv_doc_movements(document_id: str, who: Stockkeeper, s: Db, include_cost_evidence: bool = False):
        _own_purchase_document(s, who, document_id, check_source=True)
        moves = inventory.supplier_document_movements(s, who.tenant_id, document_id)
        if not include_cost_evidence:
            return moves  # existing API contract
        from . import purchase_cost_evidence
        return {"movements": moves, "cost_evidence": purchase_cost_evidence.inspect(s, who.tenant_id, document_id)}

    @app.get("/api/v1/inventory/recipes")
    def inv_recipe_get(who: Stockkeeper, s: Db, product_id: int | None = None, output_item_id: int | None = None):
        on = services.business_date_for(settings.clock(), settings)
        return recipe_out(inventory.recipe_for(s, who.tenant_id, product_id=product_id,
                                               output_item_id=output_item_id, on=on))

    @app.post("/api/v1/inventory/recipes/preview")
    def inv_recipe_preview(body: RecipePreviewIn, who: Stockkeeper, s: Db):
        return inventory.preview_recipe(s, who.tenant_id, product_id=body.product_id,
                                        lines=[(x.item_id, x.taken()) for x in body.lines],
                                        yield_micro=body.yield_micro,
                                        on=services.business_date_for(settings.clock(), settings),
                                        warehouse_ids=_purchase_warehouses(s, who))

    @app.get("/api/v1/inventory/catering/meta")
    def catering_preview_meta(who: Stockkeeper, s: Db):
        local = settings.clock().astimezone(ZoneInfo(settings.business_timezone))
        visible = who.visible_locations()
        places = s.execute(select(Location.id, Location.name).where(Location.tenant_id == who.tenant_id).order_by(Location.name)).all()
        return {"today": local.date().isoformat(), "timezone": settings.business_timezone, "whole_company": visible is None,
                "sections": catering_drafts.used_sections(s, who),
                "places": [{"id": i, "name": n} for i, n in places if visible is None or i in visible]}

    @app.post("/api/v1/inventory/catering/preview")
    def catering_menu_preview(body: catering_preview.PreviewIn, who: Stockkeeper, s: Db):
        """Read-only internal menu and cost estimate; no proposal, sale or reservation is posted."""
        wh = _own_warehouse(s, who, body.warehouse_id, "estimate in your own location's warehouse")
        return catering_preview.preview(s, who.tenant_id, body=body, warehouse=wh,
                                        now=settings.clock(), timezone=settings.business_timezone)

    def _with_offer(s: Session, who: auth.Principal, event: dict) -> dict:
        """The event and the offer it stands in: whoever changes it sees whose it is and what the client has said."""
        today = settings.clock().astimezone(ZoneInfo(settings.business_timezone)).date()
        return {**event, "offer": catering_offers.of_events(s, who, [event["draft_id"]], today).get(event["draft_id"])}

    @app.post("/api/v1/inventory/catering/drafts", status_code=201)
    def catering_draft_save(body: catering_drafts.SaveIn, who: Stockkeeper, s: Db, response: Response):
        wh = _own_warehouse(s, who, body.preview.warehouse_id, "save estimate in your own location")
        out, created = catering_drafts.save(s, who, body, wh, settings.clock(), settings.business_timezone)
        if created:
            changed_by(s, who, "catering.draft_revision", {"draft": out["draft_id"],
                                     "revision": out["revision"], "snapshot_hash": out["snapshot_hash"]})
            s.commit()
        else:
            response.status_code = 200
        return _with_offer(s, who, out)

    @app.get("/api/v1/inventory/catering/drafts")
    def catering_draft_list(who: Stockkeeper, s: Db, q: Annotated[str | None, Query(max_length=100)] = None,
                            limit: Annotated[int, Query(ge=1,le=200)] = 100,
                            when: Literal["all", "upcoming", "past"] = "all"):
        today = settings.clock().astimezone(ZoneInfo(settings.business_timezone)).date()
        rows = catering_drafts.listing(s, who, q, limit, when=when, today=today)
        offers = catering_offers.of_events(s, who, [r["draft_id"] for r in rows], today)
        return [{**r, "offer": offers.get(r["draft_id"])} for r in rows]

    @app.get("/api/v1/inventory/catering/drafts/{draft_id}")
    def catering_draft_detail(draft_id: str, who: Stockkeeper, s: Db,
                              revision: Annotated[int | None, Query(ge=1,le=DB_INT_MAX)] = None):
        return _with_offer(s, who, catering_drafts.detail(s, who, draft_id, revision))

    @app.get("/api/v1/inventory/catering/drafts/{draft_id}/history")
    def catering_draft_history(draft_id: str, who: Stockkeeper, s: Db,
                               limit: Annotated[int, Query(ge=1,le=200)] = 100):
        return catering_drafts.history(s, who, draft_id, limit)

    @app.get("/api/v1/inventory/catering/drafts/{draft_id}/offer")
    def catering_client_offer(draft_id: str, who: Stockkeeper, s: Db,
                              revision: Annotated[int | None, Query(ge=1, le=DB_INT_MAX)] = None):
        """One exact saved version as the client may see it: no costs, margin, stock or staff."""
        return catering_offer.offer(s, who, draft_id, revision)

    @app.get("/api/v1/inventory/catering/drafts/{draft_id}/offer-start")
    def catering_offer_start(draft_id: str, who: Stockkeeper, s: Db):
        today = settings.clock().astimezone(ZoneInfo(settings.business_timezone)).date()
        return catering_offers.start(s, who, draft_id, today)

    @app.post("/api/v1/inventory/catering/offers/look")
    def catering_offer_look(body: catering_offers.SumsIn, who: Stockkeeper, s: Db):
        """Read-only: the sums of an offer that is still being written."""
        return catering_offers.look(s, who, body)

    @app.post("/api/v1/inventory/catering/offers", status_code=201)
    def catering_offer_save(body: catering_offers.OfferIn, who: Stockkeeper, s: Db, response: Response):
        out, created = catering_offers.save(s, who, body, settings.clock(), settings.business_timezone)
        if created:                                    # the log names the document, not the client
            changed_by(s, who, "catering.offer_saved", {"offer": out["number"], "revision": out["revision"]})
            s.commit()
        else:
            response.status_code = 200
        return out

    @app.get("/api/v1/inventory/catering/offers/{offer_id}")
    def catering_offer_detail(offer_id: str, who: Stockkeeper, s: Db,
                              revision: Annotated[int | None, Query(ge=1, le=DB_INT_MAX)] = None):
        return catering_offers.detail(s, who, offer_id, revision)

    @app.get("/api/v1/inventory/catering/offers/{offer_id}/kitchen")
    def catering_offer_kitchen(offer_id: str, draft_id: str, who: Stockkeeper, s: Db):
        return catering_offers.kitchen(s, who, offer_id, draft_id)

    @app.post("/api/v1/inventory/catering/offers/{offer_id}/marks", status_code=201)
    def catering_offer_mark(offer_id: str, body: catering_offers.MarkIn, who: Stockkeeper, s: Db, response: Response):
        out, created = catering_offers.mark(s, who, offer_id, body, settings.clock(), settings.business_timezone)
        if created:
            changed_by(s, who, "catering.offer_marked", {"offer": out["number"], "revision": out["revision"], "status": body.kind})
            s.commit()
        else:
            response.status_code = 200
        return out

    @app.get("/api/v1/inventory/catering/menus")
    def catering_menu_list(who: Stockkeeper, s: Db):
        return catering_menus.listing(s, who)

    @app.post("/api/v1/inventory/catering/menus", status_code=201)
    def catering_menu_save(body: catering_menus.MenuIn, who: Stockkeeper, s: Db, response: Response):
        out, created = catering_menus.save(s, who, body, settings.clock())
        if created:
            changed_by(s, who, "catering.menu_saved", {"menu": out["menu_id"], "name": out["name"],
                                                       "revision": out["revision"], "active": out["active"]})
            s.commit()
        else:
            response.status_code = 200
        return out

    @app.get("/api/v1/inventory/offers")
    def inv_offers(who: Stockkeeper, s: Db):
        on = services.business_date_for(settings.clock(), settings)
        groups = catalog.group_paths(s, who.tenant_id)
        uses = inventory.recipe_goods(s, who.tenant_id, on)
        return [{"id": p.id, "sku": p.sku, "name": p.name, "price_cents": inventory.offer_gross_price(s, who.tenant_id, p, on),
                 "stock_mode": p.stock_mode, "stock_item_id": p.stock_item_id, "group": catalog.shown_group(groups, p),
                 "uses": sorted(uses.get(p.id, ()))}
                for p in services.list_products(s, who.tenant_id)]

    # ------------------------------------------------------------ catalog + pricing (P1-1a)

    CatalogWriter = Annotated[auth.Principal, Depends(need("catalog.write"))]
    PriceApprover = Annotated[auth.Principal, Depends(need("pricing.approve"))]

    def tenant_wide(who: auth.Principal) -> None:
        """Base prices, price lists and the product card affect every outlet."""
        if who.visible_locations() is not None:
            raise services.Forbidden("catalog and prices are managed tenant-wide (owner or tenant-wide manager)")

    @app.get("/api/v1/catalog/menu/{location_id}")
    def menu_office(location_id: int, who: CatalogWriter, s: Db):
        _admin_location(s, who, location_id)
        return menu_studio.office_state(s, who.tenant_id, location_id, settings.clock(), who.visible_locations())

    @app.put("/api/v1/catalog/menu/{location_id}")
    def menu_save(location_id: int, body: menu_studio.SaveIn, who: CatalogWriter, s: Db):
        _admin_location(s, who, location_id)
        saved, changed = menu_studio.save(s, who.tenant_id, location_id, body, who.staff_id, settings.clock())
        if changed:
            changed_by(s, who, "menu.draft_saved", {"location_id": location_id, "version": saved["version"]})
        s.commit()
        return saved

    @app.post("/api/v1/catalog/menu/{location_id}/publish")
    def menu_publish(location_id: int, body: menu_studio.PublishIn, who: CatalogWriter, s: Db):
        _admin_location(s, who, location_id)
        published, changed = menu_studio.publish(s, who.tenant_id, location_id, body.version, who.staff_id, settings.clock())
        if changed:
            changed_by(s, who, "menu.published", {"location_id": location_id, "revision": published["revision"],
                                                   "layout_hash": published["layout_hash"]})
        s.commit()
        return published

    @app.get("/api/v1/catalog/menu/{location_id}/versions/{revision}")
    def menu_version(location_id: int, revision: int, who: CatalogWriter, s: Db):
        _admin_location(s, who, location_id)
        return menu_studio.publication_version(s, who.tenant_id, location_id, revision)

    @app.post("/api/v1/catalog/menu/{location_id}/reuse/preview")
    def menu_reuse_preview(location_id: int, body: menu_studio.ReuseIn, who: CatalogWriter, s: Db):
        _admin_location(s, who, location_id)
        _admin_location(s, who, body.source_location_id)
        return menu_studio.reuse_preview(s, who.tenant_id, location_id, body, settings.clock())

    @app.post("/api/v1/catalog/menu/{location_id}/reuse")
    def menu_reuse(location_id: int, body: menu_studio.ReuseConfirmIn, who: CatalogWriter, s: Db):
        _admin_location(s, who, location_id)
        _admin_location(s, who, body.source_location_id)
        saved, changed = menu_studio.reuse(s, who.tenant_id, location_id, body, who.staff_id, settings.clock())
        if changed:
            changed_by(s, who, "menu.reused", {"location_id": location_id, "version": saved["version"],
                                               "source_location_id": body.source_location_id,
                                               "source_revision": body.source_revision,
                                               "preview_hash": body.preview_hash,
                                               **({"mode": body.mode} if body.mode != "copy" else {})})
        s.commit()
        return saved

    @app.get("/api/v1/catalog/groups")
    def cat_groups(who: Catalog, s: Db):
        return catalog.list_groups(s, who.tenant_id)

    @app.get("/api/v1/catalog/tax-rates")
    def cat_tax_rates(who: Catalog, s: Db):
        """Today's rate of each VAT class, in basis points: the forms name the class with its rate."""
        today = settings.clock().astimezone(ZoneInfo(settings.business_timezone)).date()
        return {k: services.tax_rate_for(s, k, today) for k in catalog.TAX_CATEGORIES}

    @app.post("/api/v1/catalog/groups", status_code=201)
    def cat_group_new(body: GroupIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        g = catalog.save_group(s, who.tenant_id, now=settings.clock(), **body.fields())
        changed_by(s, who, "catalog.group_saved", {"group": g.id, "was": None, "now": catalog.group_out(g)})
        s.commit()
        return catalog.group_out(g)

    @app.get("/api/v1/catalog/old-headings")
    def cat_old_headings(who: Catalog, s: Db):
        return catalog.old_headings(s, who.tenant_id)

    @app.post("/api/v1/catalog/old-headings/adopt")
    def cat_headings_adopt(who: CatalogWriter, s: Db):
        """The till headings that are only words on products become groups; the till shows the same as before."""
        tenant_wide(who)
        made = catalog.adopt_headings(s, who.tenant_id, now=settings.clock())
        if made:
            changed_by(s, who, "catalog.headings_adopted", {"groups": made})
        s.commit()
        return made

    @app.post("/api/v1/catalog/groups/order")
    def cat_group_order(body: GroupOrderIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        was = catalog.order_groups(s, who.tenant_id, body.parent_id, body.ids, now=settings.clock())
        if was != body.ids:
            changed_by(s, who, "catalog.groups_ordered", {"parent": body.parent_id, "was": was, "now": body.ids})
        s.commit()
        return catalog.list_groups(s, who.tenant_id)

    @app.post("/api/v1/catalog/products/regroup")
    def cat_products_regroup(body: ProductMoveIn, who: CatalogWriter, s: Db):
        """Move products to a group (or out of every group). ``preview`` shows the same list, writes nothing."""
        tenant_wide(who)
        changes = catalog.regroup_products(s, who.tenant_id, body.product_ids, body.group_id, now=settings.clock(),
                                           preview=body.preview)
        if body.preview:
            s.rollback()
        else:
            if changes:
                changed_by(s, who, "catalog.products_regrouped", {"to": body.group_id, "products": [
                    {"product": c["item"], "was": c["from"]} for c in changes]})
            s.commit()
        return {"preview": body.preview, "changes": changes}

    @app.put("/api/v1/catalog/groups/{group_id}")
    def cat_group_save(group_id: int, body: GroupIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        old = catalog.groups_by_id(s, who.tenant_id).get(group_id)
        was = catalog.group_out(old) if old else None
        g = catalog.save_group(s, who.tenant_id, now=settings.clock(), group_id=group_id, **body.fields())
        changed_by(s, who, "catalog.group_saved", {"group": g.id, "was": was, "now": catalog.group_out(g)})
        s.commit()
        return catalog.group_out(g)

    @app.get("/api/v1/catalog/products")
    def cat_products(who: CatalogWriter, s: Db, group_id: Annotated[int | None, Query()] = None,
                     ungrouped: Annotated[bool, Query()] = False,
                     q: Annotated[str | None, Query(max_length=100)] = None,
                     include_inactive: Annotated[bool, Query()] = False):
        prices = catalog.current_prices(s, who.tenant_id, settings.clock())
        return [{**p, "price_cents": prices.get(p["id"])}
                for p in catalog.list_products(s, who.tenant_id, group_id=group_id, ungrouped=ungrouped, query=q,
                                               include_inactive=include_inactive)]

    def card_for(who: auth.Principal, s: Session, product_id: int, now: datetime) -> dict:
        """The product card as this person sees it. A save answers with the same card as the read after it."""
        card, mine = catalog.product_card(s, who.tenant_id, product_id, now), who.visible_locations()
        for row in card["places"]:           # whose price this person may propose; the server checks it again
            row["yours"] = mine is None or bool(row["places"]) and {x["id"] for x in row["places"]} <= mine
        return card

    @app.post("/api/v1/catalog/products", status_code=201)
    def cat_product_new(body: ProductCreateIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        now = settings.clock()
        p, v = catalog.create_product(s, who.tenant_id, actor=who.staff_id, now=now, **body.model_dump())
        s.commit()
        return {"product": card_for(who, s, p.id, now), "price_draft": catalog.version_out(v) if v else None}

    @app.post("/api/v1/catalog/products/{product_id}/variants", status_code=201)
    def cat_variant_new(product_id: int, body: VariantCreateIn, who: CatalogWriter, s: Db):
        """Owner 08.12: "Latte" → "Latte · kaerapiim" (its price is a draft: four eyes)."""
        tenant_wide(who)
        now = settings.clock()
        p, v = catalog.create_variant(s, who.tenant_id, product_id, actor=who.staff_id, now=now, label=body.label,
                                      price_cents=body.base_price_cents, sku=body.sku)
        s.commit()
        return {"product": card_for(who, s, p.id, now), "price_draft": catalog.version_out(v) if v else None}

    @app.post("/api/v1/catalog/products/{product_id}/extras", status_code=201)
    def cat_extra_new(product_id: int, body: ExtraIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        now = settings.clock()
        x, v = catalog.add_extra(s, who.tenant_id, product_id, actor=who.staff_id, now=now, extra_id=body.extra_id,
                                 name=body.name, price_cents=body.price_cents, group_id=body.group_id)
        changed_by(s, who, "catalog.extra_added", {"extra": x.id, "product": None if body.group_id else product_id, "group": body.group_id})
        s.commit()
        return {"product": card_for(who, s, product_id, now), "price_draft": catalog.version_out(v) if v else None}

    @app.post("/api/v1/catalog/extras/{link_id}/remove")
    def cat_extra_off(link_id: int, who: CatalogWriter, s: Db):
        tenant_wide(who)
        was = catalog.remove_extra(s, who.tenant_id, link_id, now=settings.clock())
        changed_by(s, who, "catalog.extra_removed", was)
        s.commit()
        return was

    @app.get("/api/v1/catalog/discounts")
    def cat_discounts(who: CatalogWriter, s: Db):
        return discounts.listed(s, who.tenant_id)

    def discount_saved(s: Session, who, discount_id: int | None, body: DiscountIn) -> dict:
        tenant_wide(who)
        was = next((x for x in discounts.listed(s, who.tenant_id) if x["id"] == discount_id), None)
        now = discounts.save(s, who.tenant_id, now=settings.clock(), discount_id=discount_id, **body.model_dump())
        if was != now:
            changed_by(s, who, "catalog.discount_saved", {"discount": now["id"], "was": was, "now": now})
        s.commit()
        return now

    @app.post("/api/v1/catalog/discounts", status_code=201)
    def cat_discount_new(body: DiscountIn, who: CatalogWriter, s: Db):
        return discount_saved(s, who, None, body)

    @app.put("/api/v1/catalog/discounts/{discount_id}")
    def cat_discount_save(discount_id: int, body: DiscountIn, who: CatalogWriter, s: Db):
        return discount_saved(s, who, discount_id, body)

    @app.get("/api/v1/combos")
    def till_combos(who: Catalog, s: Db, register_id: Annotated[int | None, Query()] = None):
        """What a till of this place sells together today."""
        now = settings.clock()
        return combos.at_till(s, who.tenant_id, outlet_of(who, s, register_id), now, services.business_date_for(now, settings))

    @app.get("/api/v1/catalog/combos")
    def cat_combos(who: CatalogWriter, s: Db):
        return combos.listed(s, who.tenant_id, viewer=who.staff_id, places=who.visible_locations())

    @app.get("/api/v1/catalog/combos/choices")
    def cat_combo_choices(who: CatalogWriter, s: Db):
        return combos.for_form(s, who.tenant_id, now=settings.clock(), places=who.visible_locations())

    def combo_proposed(s: Session, who, body: ComboSaveIn, **where) -> dict:
        v = combos.propose(s, who.tenant_id, actor=who.staff_id, now=settings.clock(), places=who.visible_locations(),
                           **{**body.model_dump(), **where})
        changed_by(s, who, "catalog.combo_proposed", {"combo": v.combo_id, "version": v.id, "name": v.name, "price_cents": v.price_cents})
        s.commit()
        return {"combo_id": v.combo_id, "version_id": v.id}

    @app.post("/api/v1/catalog/combos", status_code=201)
    def cat_combo_new(body: ComboNewIn, who: CatalogWriter, s: Db):
        return combo_proposed(s, who, body)

    @app.put("/api/v1/catalog/combos/{combo_id}")
    def cat_combo_save(combo_id: int, body: ComboSaveIn, who: CatalogWriter, s: Db):
        return combo_proposed(s, who, body, combo_id=combo_id)

    @app.put("/api/v1/catalog/combos/{combo_id}/active")
    def cat_combo_active(combo_id: int, body: ComboActiveIn, who: CatalogWriter, s: Db):
        c = combos.set_active(s, who.tenant_id, combo_id, body.active, now=settings.clock(), places=who.visible_locations())
        changed_by(s, who, "catalog.combo_active", {"combo": c.id, "active": c.active})
        s.commit()
        return {"id": c.id, "active": c.active}

    @app.post("/api/v1/catalog/combos/versions/{version_id}/approve")
    def cat_combo_approve(version_id: str, who: PriceApprover, s: Db):
        tenant_wide(who)
        v = combos.decide(s, who.tenant_id, version_id, actor=who.staff_id, now=settings.clock(), approve=True)
        changed_by(s, who, "catalog.combo_approved", {"combo": v.combo_id, "version": v.id})
        s.commit()
        return {"combo_id": v.combo_id, "status": v.status}

    @app.post("/api/v1/catalog/combos/versions/{version_id}/reject")
    def cat_combo_reject(version_id: str, who: CatalogWriter, s: Db):
        """The proposer takes the own proposal back; anybody who may change the combo turns another's down."""
        v = combos.decide(s, who.tenant_id, version_id, actor=who.staff_id, now=settings.clock(), approve=False, places=who.visible_locations())
        changed_by(s, who, "catalog.combo_rejected", {"combo": v.combo_id, "version": v.id})
        s.commit()
        return {"combo_id": v.combo_id, "status": v.status}

    @app.get("/api/v1/catalog/export")
    def cat_export(who: CatalogWriter, s: Db):
        now = settings.clock()
        return Response(content=catalog_import.export_csv(s, who.tenant_id, now), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="tooted.csv"'})

    @app.post("/api/v1/catalog/import/preview")
    def cat_import_preview(body: CatalogFileIn, who: CatalogWriter, s: Db):
        """What the file would change. Writes nothing."""
        tenant_wide(who)
        return catalog_import.plan(s, who.tenant_id, body.text, actor=who.staff_id, now=settings.clock(),
                                   today=services.business_date_for(settings.clock(), settings))

    @app.post("/api/v1/catalog/import")
    def cat_import(body: CatalogFileApplyIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        done = catalog_import.apply(s, who.tenant_id, body.text, seen_hash=body.hash, actor=who.staff_id,
                                    now=settings.clock(), today=services.business_date_for(settings.clock(), settings))
        changed_by(s, who, "catalog.imported", {**done["counts"], "prices": done["prices"],
                                                "new_groups": len(done["new_groups"])})
        s.commit()
        return done

    @app.get("/api/v1/catalog/products/{product_id}")
    def cat_product(product_id: int, who: CatalogWriter, s: Db):
        return card_for(who, s, product_id, settings.clock())

    @app.get("/api/v1/catalog/products/{product_id}/overview")
    def cat_product_overview(product_id: int, who: CatalogWriter, s: Db):
        """What it earns, its stock, its sales of the last seven days and its discounts. Read-only."""
        now = settings.clock()
        return product_overview.overview(s, who.tenant_id, product_id, now=now, day=services.business_date_for(now, settings),
                                         places=who.visible_locations(), with_stock=who.can("inventory"))

    @app.post("/api/v1/catalog/products/{product_id}/discounts/{discount_id}")
    def cat_product_discount(product_id: int, discount_id: int, body: DiscountForProductIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        was, now = discounts.set_for_product(s, who.tenant_id, discount_id, product_id, body.on, now=settings.clock())
        if was != now:
            changed_by(s, who, "catalog.discount_saved", {"discount": now["id"], "was": was, "now": now})
        s.commit()
        return now

    @app.get("/api/v1/catalog/products/{product_id}/menu-placements")
    def cat_product_menu_placements(product_id: int, who: CatalogWriter, s: Db):
        visible = who.visible_locations()
        auth.require_admin(who, None if visible is None else next(iter(visible), -1))
        return menu_studio.product_usage(s, who.tenant_id, product_id, visible, settings.clock())

    @app.get("/api/v1/catalog/products/{product_id}/impact")
    def cat_product_impact(product_id: int, who: CatalogWriter, s: Db):
        return catalog.preview_product_change(s, who.tenant_id, product_id)

    @app.put("/api/v1/catalog/products/{product_id}")
    def cat_product_save(product_id: int, body: ProductUpdateIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        data = body.model_dump(exclude_unset=True)
        version = data.pop("version")
        barcodes = data.pop("barcodes", None)
        now = settings.clock()
        mode, most = s.execute(select(Product.stock_mode, Product.discount_max_pct).where(
            Product.tenant_id == who.tenant_id, Product.id == product_id)).one_or_none() or (None, None)
        p = catalog.update_product(s, who.tenant_id, product_id, now=now, expected_version=version, fields=data,
                                   barcodes=barcodes)
        if p.stock_mode != mode:         # what a sale takes from stock: always known who changed it
            changed_by(s, who, "stock.offer_linked", {"product_id": p.id, "before": {"mode": mode},
                                                      "after": {"mode": p.stock_mode}}, now)
        if p.discount_max_pct != most:
            changed_by(s, who, "catalog.discount_limit", {"product": p.id, "was": most, "now": p.discount_max_pct}, now)
        s.commit()
        return card_for(who, s, product_id, now)

    @app.get("/api/v1/pricing/lists")
    def price_lists(who: CatalogWriter, s: Db):
        return catalog.list_price_lists(s, who.tenant_id)

    @app.post("/api/v1/pricing/lists", status_code=201)
    def price_list_new(body: PriceListIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        pl = catalog.create_price_list(s, who.tenant_id, name=body.name)
        changed_by(s, who, "pricing.list_created", {"price_list": pl.id, "name": pl.name})
        s.commit()
        return {"id": pl.id, "name": pl.name, "active": pl.active, "outlets": []}

    @app.get("/api/v1/pricing/lists/export")
    def price_lists_export(who: CatalogWriter, s: Db):
        return Response(content=price_file.export_csv(s, who.tenant_id, settings.clock()), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="hinnakirjad.csv"'})

    @app.post("/api/v1/pricing/lists/import/preview")
    def price_lists_import_preview(body: CatalogFileIn, who: CatalogWriter, s: Db):
        """What the file would change. Writes nothing."""
        tenant_wide(who)
        return price_file.plan(s, who.tenant_id, body.text, actor=who.staff_id, now=settings.clock())

    @app.post("/api/v1/pricing/lists/import")
    def price_lists_import(body: CatalogFileApplyIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        done = price_file.apply(s, who.tenant_id, body.text, seen_hash=body.hash, actor=who.staff_id, now=settings.clock())
        changed_by(s, who, "pricing.lists_imported", {"products": done["counts"]["change"], "prices": done["prices"]})
        s.commit()
        return done

    @app.get("/api/v1/pricing/outlets")
    def price_outlets(who: CatalogWriter, s: Db):
        return catalog.list_outlets(s, who.tenant_id)

    @app.put("/api/v1/pricing/outlets/{location_id}")
    def price_outlet_set(location_id: int, body: OutletPriceListIn, who: PriceApprover, s: Db):
        tenant_wide(who)
        loc = catalog.assign_outlet(s, who.tenant_id, location_id=location_id, price_list_id=body.price_list_id,
                                    now=settings.clock(), actor=who.staff_id)
        s.commit()
        return {"id": loc.id, "name": loc.name, "price_list_id": loc.price_list_id}

    @app.post("/api/v1/pricing/prices", status_code=201)
    def price_propose(body: PriceProposalIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        vf = body.valid_from
        if vf is not None and vf.tzinfo is None:
            raise HTTPException(422, "valid_from needs a time zone")
        v = catalog.propose_price(s, who.tenant_id, actor=who.staff_id, now=settings.clock(),
                                  product_id=body.product_id, price_list_id=body.price_list_id,
                                  price_cents=body.price_cents, valid_from=vf, reason=body.reason)
        s.commit()
        return catalog.version_out(v)

    @app.post("/api/v1/pricing/products/{product_id}/prices", status_code=201)
    def product_prices_propose(product_id: int, body: ProductPricesIn, who: CatalogWriter, s: Db):
        """The base price and the prices of the places, all or none; a second person of the whole company approves
        them. The manager of a place proposes prices of the own place only (owner 28.12)."""
        if body.valid_from is not None and body.valid_from.tzinfo is None:
            raise HTTPException(422, "valid_from needs a time zone")
        done = catalog.propose_product_prices(s, who.tenant_id, product_id, [x.model_dump() for x in body.prices],
                                              actor=who.staff_id, now=settings.clock(), valid_from=body.valid_from, reason=body.reason,
                                              places=who.visible_locations())
        changed_by(s, who, "pricing.prices_proposed", {"product": product_id, "versions": [v.id for v in done]})
        s.commit()
        return [catalog.version_out(v) for v in done]

    @app.post("/api/v1/pricing/outlets/{location_id}/own-list", status_code=201)
    def price_outlet_own_list(location_id: int, who: CatalogWriter, s: Db):
        """Places that share a price list go apart. The prices stay the same until somebody changes one."""
        tenant_wide(who)
        pl = catalog.own_list(s, who.tenant_id, location_id, actor=who.staff_id, now=settings.clock())
        changed_by(s, who, "pricing.own_list", {"location": location_id, "price_list": pl.id})
        s.commit()
        return {"id": pl.id, "name": pl.name}

    @app.get("/api/v1/pricing/prices/pending")
    def price_pending(who: CatalogWriter, s: Db):
        return catalog.pending_prices(s, who.tenant_id, now=settings.clock(), viewer=who.staff_id)

    @app.get("/api/v1/pricing/time-prices")
    def time_prices_all(who: CatalogWriter, s: Db):
        return time_prices.listed(s, who.tenant_id, now=settings.clock(), viewer=who.staff_id, places=who.visible_locations())

    @app.get("/api/v1/pricing/products/{product_id}/time-prices")
    def time_prices_of(product_id: int, who: CatalogWriter, s: Db):
        now, places = settings.clock(), who.visible_locations()
        return {"rows": time_prices.listed(s, who.tenant_id, now=now, viewer=who.staff_id, places=places, product_id=product_id),
                **time_prices.for_form(s, who.tenant_id, product_id, now=now, places=places)}

    @app.post("/api/v1/pricing/products/{product_id}/time-prices", status_code=201)
    def time_price_new(product_id: int, body: TimePriceIn, who: CatalogWriter, s: Db):
        v = time_prices.propose(s, who.tenant_id, actor=who.staff_id, now=settings.clock(), zone=settings.business_timezone,
                                product_id=product_id, places=who.visible_locations(), **body.model_dump())
        changed_by(s, who, "pricing.time_price_proposed", {"product": product_id, "time_price": v.id, "price_cents": v.price_cents})
        s.commit()
        return {"id": v.id, "status": v.status}

    def time_price_step(s: Session, who, what: str, v) -> dict:
        changed_by(s, who, what, {"product": v.product_id, "time_price": v.id})
        s.commit()
        return {"id": v.id, "status": v.status}

    @app.post("/api/v1/pricing/time-prices/{time_price_id}/approve")
    def time_price_approve(time_price_id: str, who: PriceApprover, s: Db):
        tenant_wide(who)
        return time_price_step(s, who, "pricing.time_price_approved", time_prices.decide(s, who.tenant_id, time_price_id, actor=who.staff_id, now=settings.clock(), approve=True))

    @app.post("/api/v1/pricing/time-prices/{time_price_id}/reject")
    def time_price_reject(time_price_id: str, who: CatalogWriter, s: Db):
        """The proposer takes the own proposal back; anybody who may change the price turns another's down."""
        return time_price_step(s, who, "pricing.time_price_rejected", time_prices.decide(s, who.tenant_id, time_price_id, actor=who.staff_id, now=settings.clock(),
                                                                      approve=False, places=who.visible_locations()))

    @app.post("/api/v1/pricing/time-prices/{time_price_id}/end")
    def time_price_end(time_price_id: str, who: CatalogWriter, s: Db):
        return time_price_step(s, who, "pricing.time_price_ended", time_prices.end(s, who.tenant_id, time_price_id, actor=who.staff_id, now=settings.clock(),
                                                                places=who.visible_locations()))

    @app.get("/api/v1/pricing/margins")
    def price_margins(who: CatalogWriter, s: Db):
        """What the ingredients cost of each price, and which offers are over their limit. A place manager sees
        only the own places. Read-only."""
        now = settings.clock()
        return margin_guard.page(s, who.tenant_id, now=now, day=services.business_date_for(now, settings),
                                 places=who.visible_locations())

    @app.get("/api/v1/pricing/labels")
    def price_label_page(who: CatalogWriter, s: Db, location_id: Annotated[int | None, Query()] = None,
                         day: Annotated[date | None, Query()] = None):
        """What the price labels of one place say on a day. A place manager prints for the own places. Read-only."""
        return price_labels.page(s, who.tenant_id, location_id=location_id, day=day, now=settings.clock(),
                                 timezone=settings.business_timezone, places=who.visible_locations())

    @app.put("/api/v1/pricing/cost-limits")
    def price_cost_limit(body: CostLimitIn, who: CatalogWriter, s: Db):
        tenant_wide(who)
        change = margin_guard.set_limit(s, who.tenant_id, group_id=body.group_id, product_id=body.product_id,
                                        limit_bp=body.limit_bp, actor=who.staff_id or who.cashier_id, now=settings.clock())
        changed_by(s, who, "pricing.cost_limit", change)
        s.commit()
        return change

    @app.get("/api/v1/pricing/prices/{version_id}/preview")
    def price_preview(version_id: str, who: CatalogWriter, s: Db):
        return catalog.preview_price(s, who.tenant_id, version_id, settings.clock(),
                                     day_of=lambda at: services.business_date_for(at, settings))

    @app.post("/api/v1/pricing/prices/approve")
    def prices_approve(body: PricesApproveIn, who: PriceApprover, s: Db):
        """Several proposals at once, all or none (four eyes for each)."""
        tenant_wide(who)
        done = catalog.approve_prices(s, who.tenant_id, body.version_ids, approver=who.staff_id, now=settings.clock(),
                                      note=body.note)
        s.commit()
        return {"approved": len(done)}

    @app.post("/api/v1/pricing/prices/{version_id}/approve")
    def price_approve(version_id: str, body: DecisionIn, who: PriceApprover, s: Db):
        tenant_wide(who)
        v = catalog.approve_price(s, who.tenant_id, version_id, approver=who.staff_id, now=settings.clock(),
                                  note=body.note)
        s.commit()
        return catalog.version_out(v)

    @app.post("/api/v1/pricing/prices/{version_id}/reject")
    def price_reject(version_id: str, body: DecisionIn, who: PriceApprover, s: Db):
        tenant_wide(who)
        v = catalog.reject_price(s, who.tenant_id, version_id, actor=who.staff_id, now=settings.clock(),
                                 note=body.note)
        s.commit()
        return catalog.version_out(v)

    @app.post("/api/v1/pricing/prices/{version_id}/withdraw")
    def price_withdraw(version_id: str, body: DecisionIn, who: CatalogWriter, s: Db):
        v = catalog.reject_price(s, who.tenant_id, version_id, actor=who.staff_id, now=settings.clock(),
                                 note=body.note, withdraw=True)
        s.commit()
        return catalog.version_out(v)

    # ------------------------------------------------------------ AI proposals (ADR-0007, CORE P0)
    # AI files proposals server-side (proposals.submit); there is no route by which an AI writes.
    # People review here; approving runs the ordinary domain command as that person.

    from . import ai_gateway, ai_receiving, receiving_source, transfer_advice

    @app.get("/api/v1/admin/ai/status")
    def intelligence_status(who: Who):
        ai_gateway.require_owner(who,settings)
        now=settings.clock()
        return {**ai_gateway.status(settings),"business_date":services.business_date_for(now,settings).isoformat()}

    @app.post("/api/v1/admin/ai/plan")
    def intelligence_plan(body: ai_gateway.Question, who: Who, s: Db):
        if not body.question.strip():
            raise services.DomainError("question is empty")
        ai_gateway.reserve(s,who,settings,settings.clock())
        return ai_gateway.provider_plan(settings,body.question)

    @app.post("/api/v1/admin/ai/read")
    def intelligence_read(body: ai_gateway.ReadPlan, who: Who, s: Db):
        return ai_gateway.execute(s,who,settings,body,settings.clock())

    @app.post("/api/v1/admin/ai/receiving/parse-text")
    def intelligence_receiving_parse_text(body: ai_receiving.TextInput, who: Who):
        return ai_receiving.parse_text(who,settings,body)

    @app.post("/api/v1/admin/ai/receiving/preview")
    def intelligence_receiving_preview(body: ai_receiving.Extraction, who: Who, s: Db):
        return ai_receiving.preview(s,who,settings,body)

    @app.post("/api/v1/admin/ai/receiving/prepare")
    def intelligence_receiving_prepare(body: ai_receiving.Prepare, who: Who, s: Db):
        return ai_receiving.prepare(s,who,settings,body)

    @app.post("/api/v1/admin/ai/receiving/archive", status_code=201)
    async def intelligence_receiving_archive(request: Request, who: Who, s: Db):
        from pydantic import ValidationError
        from starlette.concurrency import run_in_threadpool
        ai_gateway.require_owner(who,settings)
        if request.headers.get("content-type","").split(";")[0].strip().lower() != "application/json":
            raise ai_receiving.InvalidExtraction("source upload must be JSON")
        raw=bytearray()
        async for part in request.stream():
            if len(raw)+len(part) > receiving_source.MAX_REQUEST:
                return JSONResponse(status_code=413,content={"error":"source_too_large","message":"source upload too large"})
            raw.extend(part)
        try:
            body=receiving_source.SourceUpload.model_validate_json(bytes(raw))
        except ValidationError:
            raise ai_receiving.InvalidExtraction("invalid source archive request") from None
        result,created=await run_in_threadpool(receiving_source.archive,s,who,settings,body,SupplierDocIn)
        return JSONResponse(result,status_code=201 if created else 200)

    @app.get("/api/v1/admin/ai/receiving/sources")
    def intelligence_receiving_sources(who: Who, s: Db, doc_no: Annotated[str, Query(min_length=1,max_length=64)]):
        return receiving_source.search(s,who,settings,doc_no)

    @app.get("/api/v1/admin/ai/receiving/sources/{document_id}")
    def intelligence_receiving_source(document_id: str, who: Who, s: Db):
        return receiving_source.metadata(s,who,settings,document_id)

    @app.get("/api/v1/admin/ai/receiving/sources/{document_id}/original")
    def intelligence_receiving_original(document_id: str, who: Who, s: Db):
        raw,media_type=receiving_source.original(s,who,settings,document_id)
        suffix={"image/png":"png","image/jpeg":"jpg","application/pdf":"pdf"}[media_type]
        return Response(raw,media_type="application/octet-stream",headers={
            "Content-Disposition":f'attachment; filename="source.{suffix}"',
            "X-Content-Type-Options":"nosniff","Cache-Control":"no-store"})

    @app.post("/api/v1/admin/ai/transfers/prepare-intent",status_code=201)
    def intelligence_transfer_prepare_intent(body: transfer_advice.Confirm,who: Who,s: Db,response: Response):
        result,created=transfer_advice.prepare_intent(s,who,settings,body)
        if not created:response.status_code=200
        return result

    @app.get("/api/v1/admin/ai/transfers/intent")
    def intelligence_transfer_intent(who: Who,s: Db,request_key: Annotated[str,Query(pattern=r"^[A-Za-z0-9-]{8,64}$")]):
        return transfer_advice.intent_status(s,who,settings,request_key)

    @app.post("/api/v1/admin/ai/transfers/confirm-intent",status_code=201)
    def intelligence_transfer_confirm_intent(body: transfer_advice.IntentConfirmation,who: Who,s: Db,response: Response):
        result,created=transfer_advice.confirm_intent(s,who,settings,body)
        if not created:response.status_code=200
        return result

    @app.get("/api/v1/admin/ai/transfers/history")
    def intelligence_transfer_history(who: Who,s: Db):
        return transfer_advice.history(s,who,settings)

    @app.post("/api/v1/admin/ai/transfers/parse-text")
    def intelligence_transfer_parse(body: transfer_advice.TextPlan,who: Who):
        return transfer_advice.parse_text(who,settings,body)

    @app.post("/api/v1/admin/ai/transfers/preview")
    def intelligence_transfer_preview(body: transfer_advice.Plan,who: Who,s: Db):
        return transfer_advice.preview(s,who,settings,body)

    @app.post("/api/v1/admin/ai/transfers/confirm",status_code=201)
    def intelligence_transfer_confirm(body: transfer_advice.Confirm,who: Who,s: Db,response: Response):
        # Compatibility route still creates the exact durable intent first.
        prepared,_=transfer_advice.prepare_intent(s,who,settings,body)
        if prepared["status"]=="posted":
            response.status_code=200
            return prepared["result"]
        result,created=transfer_advice.confirm_intent(s,who,settings,
            transfer_advice.IntentConfirmation(request_key=body.request_key,confirmed=True))
        if not created:response.status_code=200
        return result

    AiReviewer = Annotated[auth.Principal, Depends(need("ai.review"))]

    @app.get("/api/v1/ai/proposals")
    def ai_proposals(who: AiReviewer, s: Db):
        return proposals.pending(s, who.tenant_id, settings.clock())

    @app.get("/api/v1/ai/proposals/{proposal_id}")
    def ai_proposal(proposal_id: str, who: AiReviewer, s: Db):
        p = proposals.get(s, who.tenant_id, proposal_id)
        fresh, reason = True, None
        try:
            proposals.check_fresh(s, p, settings.clock())
        except services.DomainError as e:
            fresh, reason = False, e.code
        return {**proposals.out(p), "approvable": fresh, "blocked_by": reason}

    @app.post("/api/v1/ai/proposals/{proposal_id}/approve")
    def ai_proposal_approve(proposal_id: str, body: ProposalApproveIn, who: AiReviewer, s: Db):
        p = proposals.approve(s, who, proposal_id, payload_hash=body.payload_hash, now=settings.clock(),
                              note=body.note)
        s.commit()
        return proposals.out(p)

    @app.post("/api/v1/ai/proposals/{proposal_id}/reject")
    def ai_proposal_reject(proposal_id: str, body: DecisionIn, who: AiReviewer, s: Db):
        p = proposals.reject(s, who, proposal_id, now=settings.clock(), note=body.note)
        s.commit()
        return proposals.out(p)

    return app
