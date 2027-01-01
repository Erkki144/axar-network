"""Guards (integration architect): every event the code can emit has a committed
contract, and every database table is either checked by a reconciliation rule
or explicitly declared as not needing one.

These tests read the source and the schema, not a running system, so they
fail in CI the moment someone adds an event or a table and forgets the other
half (e.g. PR #71: ``drawer.cash.moved`` without a schema).
"""

from __future__ import annotations

import ast
from pathlib import Path

from axar_pos import reconcile
from axar_pos.models import Base

PKG = Path(__file__).resolve().parents[1] / "axar_pos"
SCHEMAS = Path(__file__).resolve().parents[2] / "axar-one" / "architecture" / "contracts" / "events"


# ------------------------------------------------------------------ events


def _str_values(node: ast.AST) -> set[str] | None:
    """Constant strings an expression can take (constants and if/else)."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        a, b = _str_values(node.body), _str_values(node.orelse)
        return a | b if a is not None and b is not None else None
    return None


def _emitted_events() -> tuple[set[tuple[str, int]], list[str]]:
    """``{(type, version)}`` for every ``emit(...)`` in the package, following
    one level of helper functions whose parameter is passed as ``type=``.
    Returns also the places whose type could not be resolved statically."""
    found: set[tuple[str, int]] = set()
    unresolved: list[str] = []
    for f in sorted(PKG.rglob("*.py")):
        if "migrations" in f.parts:
            continue
        tree = ast.parse(f.read_text(encoding="utf-8"))
        funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
        for fn in funcs.values():
            for call in (n for n in ast.walk(fn) if isinstance(n, ast.Call)):
                name = getattr(call.func, "attr", None) or getattr(call.func, "id", None)
                if name != "emit":
                    continue
                kw = {k.arg: k.value for k in call.keywords}
                if "type" not in kw:
                    continue
                version = kw["version"].value if isinstance(kw.get("version"), ast.Constant) else 1
                values = _str_values(kw["type"])
                if values is not None:
                    found |= {(v, version) for v in values}
                    continue
                param = kw["type"].id if isinstance(kw["type"], ast.Name) else None
                args = [a.arg for a in fn.args.args]
                if param not in args:
                    unresolved.append(f"{f.name}:{call.lineno}")
                    continue
                pos = args.index(param)
                for c in calls:
                    if getattr(c.func, "id", None) != fn.name:
                        continue
                    arg = next((k.value for k in c.keywords if k.arg == param), None)
                    if arg is None and len(c.args) > pos:
                        arg = c.args[pos]
                    vals = _str_values(arg) if arg is not None else None
                    if vals is None:
                        unresolved.append(f"{f.name}:{c.lineno}")
                    else:
                        found |= {(v, version) for v in vals}
    return found, unresolved


def test_every_emitted_event_has_a_committed_schema():
    found, unresolved = _emitted_events()
    assert unresolved == [], f"event type not a literal; make it one so the guard can check it: {unresolved}"
    assert len(found) >= 10, found  # the scanner itself works
    missing = sorted(f"{t}.v{v}.schema.json" for t, v in found if not (SCHEMAS / f"{t}.v{v}.schema.json").exists())
    assert missing == [], f"emitted events without a contract in contracts/events: {missing}"


def test_every_schema_belongs_to_an_event_the_code_can_emit():
    found, _ = _emitted_events()
    names = {f"{t}.v{v}.schema.json" for t, v in found}
    # Older versions stay while consumers migrate (04-event-catalog.md rule 2); list them here on purpose.
    kept_for_consumers = {"envelope.v2.schema.json", "order.changed.v1.schema.json", "order.closed.v1.schema.json"}
    orphans = sorted(p.name for p in SCHEMAS.glob("*.schema.json") if p.name not in names | kept_for_consumers)
    assert orphans == [], f"schemas no code emits (remove, or keep on purpose in this list): {orphans}"


# ------------------------------------------------------------------ registers

# Every table, and which reconciliation rule watches it. A table with money,
# stock, documents or published prices must name a rule; anything else must
# say why it does not need one. A new table fails here until it is classified.
TABLE_COVERAGE: dict[str, str] = {
    # money and sales
    "sales": "R2.sale_totals", "sale_lines": "R2.sale_totals", "drawer_sessions": "R1.drawer_cash",
    "payments": "R3.tenders", "refunds": "R4.refunds", "refund_lines": "R4.refunds",
    "refund_allocations": "R4.refunds", "sale_refund_state": "R4.refunds",
    "card_refund_attempts": "R4.refunds", "mock_terminal_refunds": "R4.refunds",
    "tenant_counters": "R5.numbering", "customer_invoices": "R12.receivables",
    "bank_transactions": "R12.receivables", "bank_line_decisions": "R12.receivables", "mock_terminal_txns": "R3.tenders",
    # events and exports
    "outbox_events": "R6.events_per_document", "event_consumers": "R7.event_pipeline",
    "event_inbox": "R7.event_pipeline", "event_dead_letters": "R7.event_pipeline", "export_queue": "R8.books_export",
    "books_deliveries": "R8.books_export",
    # stock
    "stock_movements": "R10.stock_ledger", "stock_balances": "R10.stock_ledger",
    "stock_transfer_batches": "R10.stock_ledger",
    "stock_opening_intents": "R10.stock_ledger", "stock_opening_decisions": "R10.stock_ledger",
    "recipes": "R9.stock_consumption", "recipe_lines": "R9.stock_consumption",
    "sale_consumption_plans": "R9.stock_consumption", "product_stock_settings": "R9.stock_consumption",
    "sales_warehouse_settings": "R9.stock_consumption",
    "production_batches": "R10.stock_ledger", "supplier_documents": "R10.stock_ledger",
    "drawer_cash_movements": "R1.drawer_cash",
    "day_closures": "R15.day_closures",
    "supplier_document_lines": "R10.stock_ledger", "supplier_returns": "R10.stock_ledger",
    # #60 S1: document value = its own movements (inventory.reconcile)
    "stock_write_offs": "R10.stock_ledger", "stock_counts": "R10.stock_ledger", "stock_count_lines": "R10.stock_ledger",
    "catering_goods_entries": "R10.stock_ledger",      # event_goods.mismatches: its cost = its own movements
    "price_variances": "R10.stock_ledger", "late_cost_shares": "R10.stock_ledger",
    # orders and kitchen
    "orders": "R11.orders_kitchen", "order_lines": "R11.orders_kitchen",
    "kitchen_tickets": "R11.orders_kitchen", "kitchen_ticket_lines": "R11.orders_kitchen",
    "order_voids": "R11.orders_kitchen", "order_line_moves": "R11.orders_kitchen",
    "kitchen_line_moves": "R11.orders_kitchen", "kitchen_line_deliveries": "R11.orders_kitchen",
    # offline tills
    "device_journal": "R13.offline_sync", "device_inbox": "R13.offline_sync", "device_cursors": "R13.offline_sync",
    # prices (P1-1a)
    "price_versions": "R14.sale_prices", "products": "R14.sale_prices",
}
NOT_A_LEDGER: dict[str, str] = {
    "dish_cards": "How a dish is made; what it takes from stock is its recipe",
    "dish_pictures": "Pictures of a dish",
    "discounts": "The company's named discounts; what was given stands on the bill and sale lines by itself",
    "discount_scopes": "Which products and groups a named discount is for",
    "time_prices": "A product's price between two times; what was sold is proved against it (R14.sale_prices)",
    "combos": "Which combos there are and where; a sold one stands on its sale lines (R14.sale_prices)",
    "combo_versions": "What a combo is called, costs and holds; what was sold is proved against it (R14.sale_prices)",
    "product_extras": "Which extras are offered with which products; a sold extra is a sale line of its own",
    "catering_menu_revisions": "Named menus: products and quantities, no money or stock",
    "catering_offer_revisions": "An offer as printed; not a sale, invoice, reservation or stock move",
    "catering_offer_marks": "What a person says became of an offer; no money or stock",
    "catering_cost_entries": "What an event cost, as a person wrote it with its source; nothing is bought, paid or posted",
    "people_work_share_revisions": "What a shift was for; the time and its cost stand on the working time",
    "people_work_shares": "Seconds of a shift for an event or a place; no pay or posting",
    "catering_drafts": "Internal event identity, not confirmed work or money",
    "catering_draft_revisions": "Immutable internal menu estimate; no financial or stock posting",
    "safe_deviation_events": "Append-only corrective and independent review evidence, no automatic release or ledger posting",
    "safe_publications": "Immutable human-reviewed monitoring schema, not government approval or financial posting",
    "safe_observations": "Immutable typed online daily observations, not inventory or money",
    "safe_documents": "Private encrypted immutable food-safety source, no posting or regulatory approval",
    "safe_form_revisions": "Versioned candidate forms, no active plan or operational readings",
    "stock_transfer_intents": "Unposted exact user intent; no money or stock until confirmed in stock_transfer_batches.",
    "receiving_sources": "Private non-financial original evidence; tenant/document FK and immutable source digest verified at archive and download (I04/I09); ordinary supplier document and stock ledger remain reconciled.",
    "tenants": "reference data", "locations": "reference data", "registers": "reference data",
    "tax_rates": "versioned reference data, read-only for the app",
    "dining_tables": "reference data",
    "kitchens": "reference data (owner 08.12); changes audited in auth_events",
    "kitchen_routes": "configuration (till -> kitchen); changes audited in auth_events",
    "product_availability": "sold-out marks; no money or stock", "warehouses": "reference data", "items": "reference data",
    "item_packs": "reference data (P1): a pack only derives a document line's qty_micro; stock moves from that line",
    "stock_levels": "advice when to order (roadmap 3.6): no money or stock; audited",
    "purchase_orders": "what was asked from a supplier (roadmap 3.6): no money or stock; audited; what came is on the papers",
    "cost_limits": "advice (margin guard): how much of a price the ingredients may cost; no money or stock; audited",
    "supplier_credits": "the supplier's credit note: what it settled, no money or stock moves",
    "supplier_credit_lines": "one thing a credit note settles: no money or stock moves",
    "supplier_invoice_notes": "which delivery notes an invoice is for: a link, no money or stock",
    "purchase_order_lines": "the lines of it: append-only, no money or stock",
    "form_answers": "the answer to one press in the office (F116): kept two days so that a repeated press does nothing twice",
    "item_groups": "stock classification tree (PRODUCT CORE G1): master data, no money or stock; archived not deleted, audited",
    "receiving_checks": "receiving review (PRODUCT CORE S2): what arrived per invoice line; append-only, audited; stock moves only when the invoice posts",
    "supplier_item_names": "learned lookup (PRODUCT CORE S1): which item a supplier's wording means; no money or stock, audited",
    "buildings": "names of houses (#32); which place stands in which is audited, no money or stock",
    "suppliers": "reference data", "product_groups": "sales reporting classification; no direct money or stock",
    "menu_drafts": "editable display configuration only; no price, stock or money; changes audited",
    "menu_device_acks": "append-only device report of applied configuration; not stock, money, display or current connectivity evidence",
    "sale_group_receipt_proofs": "single immutable original wire link and local receipt number for analytical proof",
    "sale_group_proofs": "append-only analytical evidence from precommitted original device receipt, not a financial or stock ledger",
    "menu_publications": "append-only display snapshot, not a financial ledger; canonical price and stock remain R14/R9/R10; publication audit and G2 invariants",
    "product_barcodes": "lookup keys", "price_lists": "names only; prices live in price_versions (R14)",
    "staff": "identity; audited in auth_events", "staff_roles": "identity; audited in auth_events",
    "devices": "identity; audited in auth_events", "auth_sessions": "identity; audited in auth_events",
    "enrollment_codes": "one-time codes; audited in auth_events", "approvals": "one-time step-up proofs",
    "auth_events": "append-only audit log itself",
    "staff_register_grants": "identity (#81 till grants); audited in auth_events",
    "pos_settings": "configuration; changes audited",
    "edge_sync_state": "edge-node cursor; R13 checks the documents it produced",
    "permission_snapshots": "identity (#81 O2b): who may work on a till; append-only, checked at ingest",
    "sync_outbox": "edge-node queue; R13 checks central effects",
    "people_access_templates": "owner-configured reusable templates; no live grants",
    "people_access_template_revisions": "immutable template history; individual permissions require separate save",
    "people_access_revisions": "owner-controlled immutable PEOPLE permissions; no financial posting",
    "people_contract_revisions": "encrypted append-only draft/review evidence; no legal signature or financial posting",
    "people_contract_acknowledgments": "immutable exact read acknowledgment; not legal signature or payroll",
    "people_pay_terms": "effective-dated management pay inputs; append-only and separate from legal payroll",
    "people_punch_reviews": "immutable clock source review linked to existing draft attendance; no automatic payroll",
    "people_punch_observations": "raw authenticated time observations; held conflicts; never approved payroll",
    "people_work_revisions": "management attendance/planning evidence; no payroll posting; work-revision tests",
    "people_day_cost_revisions": "explicit management cost evidence; not a GL posting; append-only revisions",
    "people_recurring_costs": "versioned management cost estimates; not a GL posting",
    "people_result_closes": "immutable management result snapshots; not a GL posting",
    "people_portal_invites": "identity onboarding; token hashes only, audited",
    "people_schedule_acks": "immutable employee acknowledgment of published revision, no financial posting",
    "people_shared_cost_revisions": "monthly shared cost inputs and actual source revisions, no GL posting",
    "people_shared_cost_weights": "explicit immutable cost allocation basis with tenant-paired foreign keys",
    "people_zero_work_reviews": "explicit append-only no-work declaration and withdrawal, not payroll posting",
    "people_positions": "business job settings, separate from login roles; audited",
    "people_position_aliases": "immutable historical name reservation",
    "people_position_links": "immutable tenant-paired job identity links",
    "people_planning_settings": "defaults for new plans only; audited and version-checked",
    "ai_proposals": "proposals only; an approved one runs a domain command whose ledger is checked (R14 for prices)",
}


def test_every_table_is_watched_by_a_rule_or_declared_not_a_ledger():
    tables = set(Base.metadata.tables)
    both = set(TABLE_COVERAGE) & set(NOT_A_LEDGER)
    assert both == set(), f"classified twice: {both}"
    unclassified = sorted(tables - set(TABLE_COVERAGE) - set(NOT_A_LEDGER))
    assert unclassified == [], (f"new tables need a reconciliation rule (TABLE_COVERAGE) or a reason "
                                f"(NOT_A_LEDGER): {unclassified}")
    stale = sorted((set(TABLE_COVERAGE) | set(NOT_A_LEDGER)) - tables)
    assert stale == [], f"classified tables that no longer exist: {stale}"


def test_every_named_rule_exists():
    rules = {f.__name__ for f in reconcile.RULES}
    assert len(rules) == len(reconcile.RULES)
    ids = set()
    from axar_pos.db import init_db, make_engine

    factory = init_db(make_engine("sqlite://"))
    with factory() as s:
        ids = {c["check"] for c in reconcile.check(s, "nobody")["checks"]}
    unknown = sorted(set(TABLE_COVERAGE.values()) - ids)
    assert unknown == [], f"TABLE_COVERAGE names rules that do not exist: {unknown}"
