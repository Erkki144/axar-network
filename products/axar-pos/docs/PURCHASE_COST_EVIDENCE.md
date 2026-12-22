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
another delivery note. No migration or retroactive data rewriting. No external
process may insert directly into the POS tables; a database-level unique link
constraint, with an explicit historical duplicate-remediation migration, remains
a future defense-in-depth.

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
