# G2 / #40 – MS1a outlet menu publication

**Status:** isolated implementation, not release readiness. I04 (identity and scope), I06 (sale/stock/cost history), I09 (linked records and recovery). Existing POS product endpoint and cashier app remain unchanged during Claude's #315 lease. The new `/api/v1/menu` POS realm reads the outlet's published revision and current canonical catalog. It is not yet consumed by the cashier grid or signed edge snapshot. Do not equate server publication with acknowledgement by a POS/TV device.

## Data and commands

- One `MenuDraft` per tenant/location, optimistic monotonically increasing version; independent groups with stable keys/parent links, sibling-name casefold uniqueness, max six levels. Placement key + canonical product ID + group key + plain display label; same product may occupy multiple groups but not duplicate inside one group. Ordered arrays = layout order. Validator excludes price, tax, modifiers or stock fields; no catalog writes. Active/visible product required; an unpriced product may be drafted but cannot be published at an outlet without a sale offer; an empty menu cannot accidentally replace a working publication.
- `MenuPublication` append-only (ORM and PG grants/RLS), exact JSON hash, revision (draft version), timestamp/actor, unique per tenant/location/revision. Group rename cannot alter the copied layout. Old publications remain accessible; rollback copies older layout into a **new draft version** then explicitly publishes. Current publication is greatest revision; late retry of old version returns old result, never moves pointer. Save & publish share a per-outlet transaction lock (PG advisory; SQLite immediate writer). Exact no-op/retry is not logged twice; successful commands have audit events. Stale concurrent different edits reject (409).
- Office realm: existing catalog role with real MFA and location manager check. Till realm: bound outlet from existing auth; explicit demo register only. No cross-tenant location or product lookups. PG tenant isolation and publication privilege checks. Price/availability from current authoritative catalog, not archived layout; unavailable product cannot be offered; chooser includes its approved variants. No effect on receipt, stock, price or ledger. Synthetic stock proof: receive 10 kg for €50, sell 2 × 200 g, archive product then group, replay worker: 9.6 kg / €48 stock + €2 COGS remain, unchanged historic receipt; menu remains as immutable snapshot but deactivated product unavailable. Existing reporting classifications remain separate, historic classification snapshot not yet implemented.
- Office visible tab: outlet, nested display groups, product picker, display labels, immediate draft saves, separately published preview, previous revision restoration. No raw HTML; rendering uses text nodes. The UI explicitly states till/edge consumption is remaining work. No shared template/channel editors, drag-and-drop, approval/scheduling, signed per-register revision or historical sale menu/classification provenance yet. Future work connects the new read model to #315, uses existing signed edge catalog mechanism, rejects stale publication as appropriate, retains sale-time snapshots, tests complete end-to-end/real hardware, no new catalog duplicates.

Migration 0056 reserved on isolated stack after 0055; coordinate 0053/0054 before integration and reparent to the final predecessor if necessary. No parallel Alembic heads; no production migration without approval. Downgrade drops only these new tables; preserve data/export before any rollback in a real environment.

### Full-suite acceptance contracts

The first exact-tree CI caught two intentionally strict inventories not yet updated for this addition: SCOUT's exact Office navigation list and the PostgreSQL head-to-0046 rollback table delta. Keep both strict: the new menu screen must be reached without page errors or writes; the downgrade must remove precisely the newly introduced tables and preserve the accepted historical inbox record after re-upgrade. When adding a screen or migration, search existing SCOUT, ledger classification, migration head/delta and route/realm inventories before publishing. Do not ignore a newly failing test or replace an exact assertion with a subset comparison.

### MS1b: the product card's reverse view — “Kus müüakse?”

The Office card automatically loads a read-only, real-MFA/catalog-role-scoped reverse view for the canonical ID, one row per authorized location. Exact ordered group paths and direct placement labels for the current draft and latest immutable publication are shown separately, with revisions; a missing placement is not evidence that the cashier cannot sell the product. The adjacent current offer uses the same canonical price, chooser, open-price and sold-out resolver as the existing POS. It is not a frozen price, physical quantity or device acknowledgement. A variant may be selected under its base (the card already links to the base); direct placements are never inferred from names. Refresh does not redraw the editable product fields. Other-tenant product returns 404; scoped manager receives no other location's paths or prices; till realm refused.

The draft and latest publication joins share one query, restricted by tenant and location; only requested product, related base and variants are considered by the canonical catalog resolver. Synthetic 1000 unrelated products regression checks exactly one price resolution per outlet for the selected plain product. No new table, write, migration, change to POS callers, stock or financial history. Test both full and filtered canonical chooser behavior and location price overrides, publication/draft divergence, sold-out and inactive products, UI refresh with unsaved text, and literal markup display. No operational readiness claim: signed edge/actual cashier menu consumption remains separate.

Local deliberate fault probes in disposable source copy: remove outlet scope, substitute draft for publication, remove targeted catalog filter. Each made its corresponding new regression test fail; the source was restored. These are targeted probes, not a claim that every possible mutation is covered.

## MS1c: signed publication transport to a bound edge (isolated candidate)

The already established signed device-specific `catalog/v1` body now contains
only the latest immutable publication for the device's exact tenant and outlet.
No draft or other location's layout leaves the centre. The edge applies it in
the existing catalogue transaction after canonical products/price data; local
menu history is append-only. Revision, source IDs, layout hash, canonical
structure, product references and publication time are checked. Same revision
and identical body are a no-op; an older, conflicting, missing-explicitly-null,
foreign or malformed publication cannot silently replace a known revision.
Older centres omitting this field retain local history. Rollback at the office
is a new revision, not rewriting or deleting old records.

I04/I06/I09: no price, tax, inventory, order/checkout, device permission or
accounting changes; no schema migration beyond MS1a. A synthetic real edge sale
after disconnected restart must reconcile at the centre exactly once. Real
centre/edge fixtures test old signed replay after restart and atomic rejection,
other outlet and draft exclusion, malformed/hash mismatch/legacy compatibility,
and exact receipt/price continuity. Initial enrollment is unchanged; the first
successful **signed** refresh delivers the menu. A signed menu persisted at
the edge is not proof of display or a centre-visible device ACK. Actual cashier
grid, acknowledgement, shared templates and channel-specific display remain
separate. Do not release this change until the combined migration chain and
cashier/Office integration are validated.
