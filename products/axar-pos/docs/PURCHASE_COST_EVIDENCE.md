# Linked late-invoice cost evidence

A late supplier invoice is not another receipt. The delivery note establishes
quantities and the posted initial stock value. The later invoice apportions only
its price difference to stock, COGS, or an explicitly open variance.

## Prevent duplicate revaluation

The existing unique document NUMBER constraint does not prevent two distinct
invoice numbers from claiming the same delivery note concurrently. Lock the
tenant's delivery-note row before checking/reserving the link (SQLite requests
already begin IMMEDIATE; PostgreSQL uses FOR UPDATE). A second claimant receives
a duplicate-document conflict. Legacy conflicting links are held at posting
rather than choosing an invoice or posting twice. A delivery note cannot claim
another delivery note. Revision 0046 additionally enforces one non-NULL delivery
note link per tenant with a unique database index. Independent invoices with no
note remain valid. PostgreSQL holds an ordinary table share lock during
preflight and index creation; existing SQLite demo files add the same index
under the existing IMMEDIATE transaction. A duplicate causes an actionable
upgrade failure, not guessed remediation, deletion, or automatic price correction.
Downgrade removes only the index. No production migration is authorized or run.
The application lock remains for predictable conflicts; the database index is
the final protection if a writer misses the lock.

Freight must not be silently discarded: the established allocation uses positive
net line values. A zero-net document with nonzero freight cannot be posted until
a valid basis is provided. No new arbitrary freight allocation policy.

## Visible check and use

Open Ladu → Ostudokumendid → matched invoice → Laokanded. The existing
stock-entries endpoint offers an opt-in cost-evidence object; default response
is unchanged and its existing inventory permission/tenant scope applies.

The read-only check compares the actual receipt lines with the accepted delivery
note, the matched quantities, historical document cost including recoverable vs
nonrecoverable VAT and allocated freight, movement types/dates/locations,
allocation sequence and original COGS shares against their sale movements.
It independently checks integer-cent conservation:

  invoice carrying cost − accepted note carrying cost
    = stock value adjustment + COGS adjustment + open variance.

Pending is not zero. Missing/contradictory evidence is held. A mathematically
balanced invoice with unresolved variance is shown as open even if two opposing
variances sum to zero. The absolute amounts of the origin-item differences must
also be conserved, so deleting equal and opposite adjustments cannot pass as zero. A later refund does not alter this invoice's original
cost split. The view is a recorded-amount consistency check, not a reconstruction
of every item-origin allocation in the inventory engine or a posting/ACK from
the accountant.

Example: receive 10 kg at €50, sell 4 kg, invoice €55. The €5 difference is €3
stock and €2 COGS, stock €33 and total COGS €22. Another example: return 2 of
10 kg to the supplier before the €10 price increase; €8 goes to stock and €2
is open, never COGS. The new view adds no clicks to the existing detail panel.

Synthetic tests include simultaneous distinct invoice numbers, PostgreSQL
lock-timeout proof, legacy duplicate rejection, zero freight allocation basis,
opposing variances, missing adjustments, modified per-sale COGS share, exact
money, cross-tenant isolation and real PIN-only cashier denial. Browser
regression checks visible allocation and open status in an actual purchasing
workflow. No real payment, accounting connection, merge, or deployment.

Revision 0046 tests cover old-schema duplicates causing a transactional upgrade
failure, unchanged source documents and stock movements, successful re-upgrade
after the synthetic conflict is removed, multiple unlinked invoices, direct-write
duplicate rejection, and SQLite restart/idempotency and misnamed nonunique index
detection. Historical real duplicate resolution requires explicit accounting
review; there is no automatic winner-selection or rollback of old postings.

## Whole-company consistency check (existing R10)

The existing stock ledger reconciliation now calls the same evidence evaluator
as the individual matched-invoice detail. A ledger and balance can both be
altered by exactly the same amount, or two opposing variances can be removed,
without revealing a discrepancy in aggregate stock balances. The document
proof must still fail. A balanced but unresolved variance is a warning, including
a zero net sum with nonzero count. Drafts are not posted evidence. An orphan
adjustment, variance or cost share referenced to a missing/unposted/unlinked
document is a failure, even if its value is zero.

The evaluator batches posted invoices, accepted notes, receiving checks and
source movements in bounded groups, uses tenant-scoped keyset pagination and
loads shared source rows instead of per-invoice queries. The same source logic
is used in the existing invoice detail and general R10 report. The API retains
its old stock-balance fields and adds the detail object; Office displays
Estonian reasons and invoice numbers under the existing Kooskõla view.
No new posting, correction, accounting acceptance or role. This is a
recorded consistency check, not an external audit opinion. Query-count
regression uses multiple real API-posted documents, including a forced batch
boundary; it is not a production-scale latency benchmark.

### Canonical component reference (F30)

A sale with a 100-component recipe and the same stock item on the next direct
line previously collided on the reference and the sale returned a misleading
409. Different items could hide the same ambiguity in apparently balanced
movement totals. The reference is an opaque ledger identity, not a division
by 100 everywhere.

One codec in `stock_refs.py` preserves direct/ingredients 1–99 compact
references. For component ordinals 100 and above it uses a disjoint reserved
range: 10,000,000 + 10,000 × original line + component ordinal. Bounds are
1–99,999 original lines, 0–9,999 component ordinal; the maximum stays below
the signed 32-bit database limit. Existing recipe API limit of 100 ingredients
is unchanged; this is not a claim that larger recipes are user-facing yet.
The codec rejects noncanonical values, and expanded write-offs use the same
source contract. Direct references and harmless historical plans are unchanged;
no migration, renumbering or rewrite of stored records.

The immutable recipe id/version, ordinal and original line are cross-checked
before a planned sale consumes stock, when deciding a refund disposition,
when reconciling actual movements (including their warehouse), and when
certifying books cost. A previously applied ambiguous plan cannot be a
verified source; a not-yet-consumed ambiguous plan stays held. A late invoice
does not assign that sale's unproven portion to COGS; it is an open variance.
Valid original stock receives its own value change. Invoice tracing reads
sale reference proofs in batches of 200 per replay, caches them across
affected items and transfer/production branches, and does not query per movement.

Office invoice detail displays the original sale line and recipe component
when the frozen movement is proven, or a review label when not. Synthetic
acceptance: 100 recipe components + one direct line, same physical item in
both; 101 unique movements. Receipt €60, sale cost €6.95, late bottle invoice
+€10, direct bottle refund reverses €2 from original source, final bottle
stock 9 units/€18 and total €6.95 COGS. The same 100-component setup works for
write-off with exact idempotency. Actual hardware, physical inventory and
external accounting acceptance remain separate.
