# G2 / #40 – outlet menu publication and display

**Current candidate: MS1f** (see bottom). Earlier sections record the historical slices, not current feature absence.

## MS1a outlet menu publication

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

## MS1d: actual cashier display

I04/I06/I09: publication is presentation, not pricing, stock or a new product.
The cashier reads the existing canonical outlet offers and a layout-only
response scoped to its bound location. Each placement renders independently
with a stable key; its canonical item ID is unchanged. The selected group
includes descendants, full paths disambiguate equal labels, search includes
the placement label, canonical name, SKU and barcode, and exact Enter matches
deduplicate only identical canonical IDs. Variant choices, unplaced barcode
sales and all existing cart/checkout rules remain canonical; published
placements without an eligible offer are not sold by inventing a price.
All duplicate tiles update sold-out status; no extra sale lines or records
arise from placement identity. The screen identifies the displayed revision.

The transaction emits one location-scoped catalog.menu.published invalidation
on new publication, never on a draft or exact/old retry. Existing live refresh
and signed edge transport share no new payment or inventory path. Reads use
request generation, register and session fences. Invalid/foreign/older/null
after known publication cannot replace the last verified layout. On a
transient read failure with a known same-session scope the till retains the
last verified offer/layout with explicit warning/retry; on first failure the
menu is unavailable, not guessed from reporting groups. A verified local null
allows the legacy view, and does not prove a disconnected centre has no menu.
No centre-visible device ACK is claimed. Stable placement keys preserve focus
through redraw. Menu preview remains flat path controls; full navigation design,
shared templates, historical menu provenance, central acknowledgement and
QR/TV are separate. No migration or financial write.

Tests: publication invalidation exactly once; real realm and bound location;
two visible placements of one canonical item, user adds two placements and searches the same item, pays 7.50 EUR
exactly once; current prices and sold-out states update together; failed initial
read and old/foreign/null responses remain explicit. Real enrolled edge:
two revisions, disconnected restart, user taps the signed menu; central receives
one 2.50 EUR sale after reconnect. The live browser journey was red before the
fix (12 legacy tiles instead of two published placements). No main merge or
deployment.

The committed shared event contract is
`products/axar-one/architecture/contracts/events/catalog.menu.published.v1.schema.json`
(no new consumer authority; invalidation only); producer payload is checked by
the regression. The existing strict event-schema inventory failed before the
contract was added and remains unchanged. Three deliberately removed protections
in disposable copies (publication event, ID-deduplicated exact search, older
revision refusal) each made its corresponding test fail.

## MS1e: device-reported durable application (not display attestation)

I04/I09. The centre receives a separate authenticated device-token POST only
after a successful signed catalogue refresh and a fresh read of a committed
local publication. It validates the exact immutable publication ID, tenant,
bound outlet, revision and hash. One append-only first receipt per device and
publication; same-revision retries are no-ops, older claims are rejected.
Device row locking serializes concurrent claims/revocation. Migration 0057
adds tenant-scoped insert/select-only evidence. It does not record a financial
event, change a sale or prove that a browser is open. An older centre or lost
ACK response does not undo the local menu; later successful refresh retries.
Office shows the latest confirmed revision per registered device, first receipt
time, unconfirmed/older/matching/revoked status, alongside the centrally
published revision. A separate refresh preserves unfinished menu inputs.
The device token authenticates the report; it is not hardware or display
attestation. No assertion about present connectivity or browser display is
made from ACK or publication. Direct central-connected browsers do not
generate this edge-local durability evidence.

Tests: lost response and restart, failed signature/hash and no write,
offline publication, exact replay, foreign outlet, revoked/missing token,
concurrent claims, location scope, actual enrolled browser and Office refresh.
No main merge or deployment.

## MS1f: reporting group at completed receipt, not the current group or display button

I04/I06/I09. The existing sales report had no reporting-group split and SaleLine
had no group field. New immutable SaleLine fields store the complete
root-to-leaf ID/name path at receipt issuance and source (receipt/device).
A single scoped recursive database statement reads membership and ancestry
at one statement snapshot; corrupt/cyclic/excessive-depth paths remain unknown.
NULL remains unknown (including all old receipts); [] means explicitly no group.
Migration 0058 is nullable/additive: no rewriting historic sales, including
existing journal hashes. A local/edge receipt's summary hash includes the
classification when it exists. Actual device journal carrying a deduplicated
per-line path dictionary preserves it when the centre changes its catalogue.
The centre validates format, line alignment and tenant IDs, never today's
names or parents; it records an authenticated device report, not independent
historical attestation. Legacy/invalid reports are explicitly unknown without
stopping real money. Exceptional optional metadata larger than the existing
20,000-character sync entry budget is omitted before hashing the payload;
the local receipt keeps the path, central group reporting shows unknown.
This bounded fallback never newly strands an otherwise-sendable money entry.
A separately versioned large-evidence transport remains a later improvement.

The Office sales report groups by recorded ID/name path (rename/reparent may
create separate historical rows). Refunds follow the original sale-line path
but still count on the actual refund business day/place. Gross, VAT and quantity
derive from original immutable lines, not current product/price/group or menu.
The report and CSV count each line once; no double counting ancestors. The
existing by-product view intentionally uses today's product label. Menu button
placement attribution is not inferred, is not implemented by this slice, and
requires separate click/context semantics if different placements merge into
one order line. No payment, stock or financial calculation changes.
A rollback that drops the new columns would lose post-upgrade classification
evidence and invalidate those receipts' new journal summary hashes. Use a
verified backup/recovery plan rather than dropping those columns on a live
database. No production migration is authorized here.

A forced concurrent PostgreSQL sale reproduced €2.50 totals and €5.00 grouped
rows in a single READ COMMITTED response. The report now begins a read-only
logical snapshot at REPEATABLE READ after identity/scope resolution (tenant
binding is restored on transaction start); every split and comparison uses
that snapshot. The next fresh report sees the newly committed sale. SQLite's
existing serialized transaction remains unchanged. The SQLite schema upgrade
also explicitly adds both nullable fields before the half-upgrade guard;
old SQLite and PostgreSQL legacy receipt/journal evidence is preserved.

### MS1f CI follow-up: definitive bill refusal is visible while the bill reloads

#333's exact database lanes were green; the browser retry returned 362 passes
and one F83 failure in the existing cross-device bill test (the server rejected
the stale amount and the new bill was 7.50 EUR, but the explicit refusal was
not visible). The cashier UI was unchanged from #332. A deterministic test
holds the actual post-409 bill read: old code hides the refusal until a read
returns. The corrected dialog immediately names the known refusal and disables
payment while refreshing; a failed refresh exposes only a read retry, not a
payment retry; a verified fresh bill permits a new intent/key. Older pending
live responses are fenced by request generation and sending state. Old pending
money journal is cleared only for the already-known definitive rejection as
before, no changes to payment or order arithmetic or server writes. Both old
cross-device scenarios plus delayed and failed reads are mandatory browser
evidence. The browser CI now logs actual test IDs (remove default -q) and has
40-minute job budget, keeping individual 420-second timeout and every test.
A second deterministic invalidation after a successfully refreshed refusal
also exposed a stale 7.50 EUR dialog while the actual basket had become 10.00
EUR and the read had failed. The earlier refusal is now retained and the read
retry is required again; regression completes exactly one 10.00 EUR sale.

### MS1g: supplemental original classification, never a second sale

The MS1f oversize regression is the counterexample: two valid 64-level
historical paths with long escaped labels exceed the existing 20,000-character
money-payload limit. Central sale is EUR 5.00 once, group evidence explicitly
unknown. The local receipt already precommits the exact group path/source in
the original journal summary. The accepted inbox entry hash commits that
summary; do not make a new claim and do not rewrite the receipt.

A separate device-token-only endpoint receives a bounded (6,000,000 actual
UTF-8 bytes) proof: exact wire entry, local receipt number, compact path
dictionary. The server verifies wire integrity, matches the original accepted
(or resolved) inbox entry hash and reconstructs the *entire* original summary
using the mapped immutable central sale and exact original lines, amounts,
VAT rate and receipt label. Only the local receipt id/number and omitted path
dictionary are supplied by the device. Source is the original receipt, not
today's product tree. Valid path identifiers must still belong to this tenant.
Foreign/revoked devices, altered summary or wire, self-consistent but never
accepted replacement hashes, known paths, invalid types, or inconsistent
sale fields refuse the whole supplement. Pre-MS1f receipts without the
committed field cannot prove a new classification. A mismatched historical
record remains unknown rather than being relabeled. The scope includes the
current bound register/location; changed binding may prevent supplementation.

0059 adds append-only sale_group_receipt_proofs keyed by original inbox id
with exact original wire, local receipt number, summary hash and first
received_at; sale_group_proofs links that proof once per original sale line
and exact path. The full proof can be reconstructed centrally for later audit.
It also adds nullable outbox proof delivery fields; the money payload limit,
money delivery state, original receipt/journal hashes, stock and financial
calculations remain the same. The edge has a separate bounded sender thread
that waits until there is no pending/rejected monetary entry and sends at
most one supplement per round; a lost reply delays just this proof. Exact
retry/concurrency returns first evidence, without adding money. An old centre
or refused proof leaves an unacknowledged supplemental item for retry; no
invented evidence. The source outbox remains durable across restart. Legacy
local evidence absent or unverifiable becomes explicitly unavailable, not
acknowledged. Derived group report/CSV distinguishes late evidence; actual
amounts, VAT, refund date/place and original issued closures never change.
The original immutable sale-line remains NULL for late proof; only the
read-only analytical report joins the sidecar. Rollback dropping 0059 loses
supplemental evidence and retry state, not the original financial entry;
do not do this on live data, use verified recovery only.

Not a general transport for arbitrary metadata, not a display attestation,
not historical menu-click provenance, not a proof of the truth of a claim
from a dishonest offline device. Mandatory I02/I04/I06/I09 regressions:
original real offline oversized sale, rejected modified proof, actual API
authentication/tenant isolation/append-only PostgreSQL privileges, body cap,
lost response/restart, four retry requests in parallel, issued Z unchanged, refund after late
evidence, real browser sale and background delivery with Office report.

## MS1h — explicit reuse of a published layout at another outlet

The existing published revision is the reusable source, not a second catalog.
Office chooses a different authorized outlet and an exact published revision
(up to the existing 30 recent versions in the chooser). Preview is read-only,
shows both complete trees and stable product IDs plus current target-specific
offers, including sold-out, no approved offer, inactive/hidden/missing products,
open prices and variant chooser prices. Source and target both require the
existing Office catalog-write and location authorization; no tenant leaks.
The source is immutable; its newer publications do not alter the selected
revision. Copying is not template inheritance or live synchronization.

Preview hash covers tenant, source revision/layout/hash, target location and
draft version/layout, and current observed target offers. Apply recomputes
under the existing target menu lock and exact expected version; changed/stale
preview refuses. Four concurrent confirms can produce at most one changed
draft; a lost response must reload/preview again, never mutate twice. Missing,
inactive or hidden canonical products block the copy, while a missing local
price can be kept in the editable draft; the existing publish guard prevents
activating it until the approved local offer exists. An explicit choice replaces
the complete target draft; there is no auto-publish, automatic price approval,
stock, ledger, receipt, reporting group or product write. Audit records source
location/revision and preview hash in the same transaction. Local price/stock
rules remain authoritative and are rechecked at ordinary publication/sale;
preview is an observation, not a price lock. No migration. Existing menu editor
can independently modify the copied draft, and the published menu stays put
until the separate normal publish action. No ongoing inheritance/overrides,
bulk fan-out, channel sharing or placement attribution claimed here.

I04: both locations and tenant/POS realm; I06: existing receipt, same IDs and
target local price; I09: stale preview, parallel confirmation, real Office
preview/refusal/retry/publish. New regressions failed on the old API (404).
Rollback: removal of this optional copy workflow leaves all normal menu
drafts/publications and historical evidence intact.

## MS1i — optional shared source version and safe local override update

Reuse now has three explicit choices: copy (detaches an existing basis),
link (initializes a target draft from one immutable published source and
remembers that exact source), or update a linked draft from a **newer**
publication of the same source outlet. Existing publication versions
provide the shared immutable identity, so no duplicated menu catalog or
recursive live inheritance is introduced. Several target outlets can
link to the same source revision, then advance independently. A later
source publication never changes a target draft, prices or till until an
authorized user specifically previews, confirms and separately publishes it.
Named tenant-wide templates not tied to an outlet and bulk assignment are
separate future possibilities; this is a shared outlet baseline.

0060 adds nullable source_publication_id (FK) on MenuDraft only.
Legacy drafts without demonstrated provenance remain NULL. Normal manual
edits keep the baseline; link/detach changes increment draft version even
if the layout is identical. A scoped target manager can edit the local
draft but cannot see a source location/revision without that location's
authorization. Existing publication/device sync remain authoritative and
unchanged; audit of explicit link/rebase records mode, target draft
version, source location/revision and preview fingerprint, not financial
data. Exact old basis (including NULL), target draft and recomputed
candidate/offer statuses are bound to the preview hash; apply uses target
lock/version and checks both source/target authority.

Three-way comparison is keyed by stable group/placement keys and compares
the old source, current saved target draft and selected new source.
Independent local label change and source move merge; local additions
and deletions survive unless the same row/field changed incompatibly.
Order: preserve surviving baseline key order unless one side or both
identically reorder; independent inserted keys retain their original
adjacency constraints. Conflicting reorders or cyclic insertion anchors
are explicit conflicts, not guessed placements. A resulting orphan,
duplicate sibling, cycle/invalid structure or size cap conflict blocks
the whole candidate. A row deleted on one side and edited on the other
is a conflict. Office shows the current draft, selected source and
proposed merged result, conflict values, and the target offer status.
Operator can adjust saved local draft and preview again or explicitly
choose a new copy/link; no hidden automatic choice. A price-less draft
still cannot be published. No active publication or receipt is rewritten.
Rollback removing column loses optional draft linkage only; layouts and
source publications remain intact. Do not downgrade production.

I04 both outlet scopes and hidden source basis; I06 unchanged receipt,
legacy additive migration; I09 independent additions/removals/label and
move, conflicting same field/orphan/order, versioned identical-layout
link/detach, concurrent confirmation, real Office local rename +
update + separate publication. Three baseline red API tests refused the
new mode (422). No claim of named independent template registry, POS
click provenance or actual screen attestation.
