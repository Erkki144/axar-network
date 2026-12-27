# #4: Read back an uncertain accounting delivery

A timeout, connection loss, or process exit after a write is not a rejection.
Recovery must start with a read-only lookup in the intended provider company by
the immutable export reference. If the provider cannot supply a complete lookup
(including pagination), recovery must leave the delivery unknown, not resend.

The verifier expects a frozen journal in provider account codes, integer cents,
and canonical dimensions. The future delivery adapter must freeze that plan and
its mappings before attempting delivery. It must not reconstruct it from
current mappings, menu data, or amounts alone. For one unique match, compare
company, outlet, business date, currency, and the complete multiset of journal
lines, including dimensions. Reordering is harmless, combining or omitting
lines is not. A receipt must refer to a committed record, not an accepted
request. The integration must persist a verified receipt transactionally and
must not overwrite an existing conflicting receipt. That write, its uniqueness
across exports, the lease/restart boundary, and the adapter itself are out of
scope here.

The synthetic SQLite provider commits entry A before dropping the reply; it
then returns a reply for entry B, whose total and business day are identical.
Reopening the provider store and reading repeatedly does not create another
record. A partial lookup, wrong outlet, missing receipt, duplicates, and changed
lines cannot clear the unknown state.

This module is not wired into the delivery queue or Office. It never writes to
either. No live accounting system, provider-specific search capability, or
end-to-end application restart is verified here.

## Durable local confirmation

`books_delivery.freeze` freezes one trusted EUR mapping on the existing
`books.export` row, checks the source event and accounting date, and assigns
`AXAR:<event-id>`. Re-freezing with an identical plan is a no-op; changing the
company, outlet, provider or lines requires a separate correction process.
The mapping worker and actual provider transport are not part of this slice.

`books_delivery.recover` reads the frozen plan, calls a read-only lookup
outside the database transaction, and re-checks the exact export under lock
before committing the verified receipt and queue state together. No sender
or public endpoint is exposed. Missing or partial lookup stays pending. A
receipt may only be used once in a provider company, including across tenants.
A failed local commit may be followed by another read; it is not permission
to resend. R8 rejects a receipt string without its stored proof. Downgrading
reopens only the accounting rows whose proof is removed; it does not change
sale, payment, stock or ledger entries.

A real adapter must demonstrate exhaustive lookup of committed records,
stable provider/company/account identifiers and provider-side idempotency
before any real delivery is enabled. No Merit or other service was contacted.

## POS revenue and tender mapping

`books_mapping.freeze_pos` builds a journal from an exact completed POS event
already staged by `books.export`. The caller supplies an explicit account map
for the event's outlet; there are no default account numbers or live settings.
The mapping snapshot stays with that original journal. A refund at the same
outlet reverses the original account mapping even if codes later change;
switching provider/company/outlet requires a separate reconciliation decision.
The snapshot is internal metadata, not part of the journal sent to a provider.

- Cash uses the amount actually received/paid, and the difference from the
  invoiced amount is a separate rounding line. Card goes to a clearing account,
  not to the bank. Transfer goes to receivables, with the original invoice
  identifier, not to the bank even if a statement later matched.
- Revenue and output VAT use the recorded net/VAT cents and historical rate
  on the source lines. The mapper checks balance; it never recalculates past
  VAT by applying today's rate. The card amount in a v1 refund is read from the
  exact committed refund row, because the legacy event does not include it.
- Cross-outlet cash uses the refund's recorded drawer and its unique earlier
  `drawer.opened` event (historical outlet, not the register's current location).
  With a distinct, same-provider/company payout mapping, the cash and cash
  rounding lines use the payout outlet and accounts. Revenue, VAT and any card
  portion keep the original outlet. Both outlet dimensions must match on
  readback. The journal stores the exact drawer/opening reference internally.
  Missing or ambiguous provenance and different-company postings are held.
- Zero-value documents, missing mappings, inconsistent totals, pending card
  tenders and unsupported cases do not generate a journal or a receipt.
- This prepares only the revenue side: no inventory/COGS, supplier postings,
  bank settlement, live mapping UI, retry sender or tax export. A real account
  chart and external receipt workflow still need separate validation.

## Inventory/COGS evidence and posting-line preparation

The invoice register's existing sale trace now distinguishes three states:
stock consumer pending, recorded movements verified, and cost evidence held
for review. A proved unstocked sale or money-only/waste refund can have zero
stock movement; a missing movement is not treated as zero. The visible cost
proof is deliberately not an external accounting receipt.

`books_stock.prove_stock` checks the existing accounting event hash/identity,
committed stock inbox, frozen sale consumption plan, movement identity, item,
quantity, historical warehouse and business date. Ambiguous movement reference
numbers, unplanned legacy sales, negative stock and unbalanced movements are
held. A restock must match the original direct-item movement and cumulative
partial-return cost, not today's average cost. The already recorded late-cost
shares explain the signed refund adjustment separately. This verifies recorded
movements and their source, not a reconstruction of every historical purchase
valuation or the independent correctness of the supplier invoice allocation.

`journal_lines` prepares signed inventory/COGS pairs from that proof with
explicit warehouse-scoped accounts and movement identifiers. It does not
write a new journal, alter the frozen revenue journal or acknowledge it. The
supplier invoice's own COGS adjustment still needs a distinct posting and
durable idempotent delivery boundary. For example, 10 units received at €10,
sold, revalued by a late invoice to €20 and then fully restocked: original
COGS €10, invoice COGS adjustment €10, refund COGS −€20, stock €20, net COGS
zero. Only the sale/refund movement proofs and posting lines are implemented
here; the separate supplier adjustment journal is not posted. No new
permission, schema, live adapter or default account mapping.
