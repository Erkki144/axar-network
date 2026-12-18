# Card and mixed refunds through the terminal adapter (#48 slices 2-3)

SIMULATED provider only (`terminals/recorded.py`, the recorded sandbox). No real card
processing, no real money. A real provider adapter plugs in behind the same contract
(`terminals/base.py`, `TerminalAdapter.refund`) after the owner chooses a provider.

## What changed

Before: a card sale could not be refunded at all (`services.py`: "only cash sales can be
refunded"). Now a sale paid **only by card** (one captured card payment) is refunded to that
card. Mixed (cash + card) and several-card-payment sales stay refused with a clear
`422 invalid_refund` (a later slice); transfer sales are credited on their invoice (`INVOICE_CREDIT.md`).

## Mixed sales (cash + card), slice 3

A mixed sale is refunded **card first**, up to what is still unrefunded on the card; the rest
is paid in cash from this register's drawer in the same refund (`payment_method="mixed"`,
`card_refund_cents` + `cash_paid_cents`). The cash part uses the cumulative per-sale cash
rounding on cash gross only, so after a full refund Σ cash paid = the sale's cash due and
Σ card refunded = the card payment. Once the card part is used up, the terminal is not asked.
The drawer must hold the cash part before the terminal is asked (`409
insufficient_drawer_cash`, nothing sent to the card). Cash + bank transfer sales stay refused.

Why card first: money goes back to the traceable instrument and the drawer keeps its cash.
This is a policy the owner can change (e.g. let the cashier choose).

Migration 0031 adds `refunds.card_refund_cents` (existing card refunds: = total). The X/Z
report counts each refund's card part under card and its cash part under cash.

## Flow (`axar_pos/card_refunds.py`)

1. **Plan + attempt, one transaction.** The request is validated and priced by the same
   `services.refund_plan` as a cash refund (lines, VAT half-up per line, over-refund check).
   The step-up approval is consumed and a `card_refund_attempts` row is committed as
   `sending`. At most one open attempt (`sending` / `unknown` / `approved`) per sale is
   allowed by a partial unique index, so the same units are never sent back twice.
2. **Terminal, no database transaction held.** `terminals.flow.refund` with the attempt id as
   the provider's idempotency key.
3. **Outcome.**

| Terminal says | Attempt | Refund written | HTTP |
|---|---|---|---|
| refunded (same id and amount) | `done` | yes, `payment_method="card"`, `cash_paid_cents=0` | 201 |
| declined / refused (over the amount) | `declined` | no | 422 `card_refund_declined` |
| not sent (offline) on the first try | `declined` | no | 422 `card_refund_declined` |
| no answer (timeout), or an answer for another id/amount | `unknown` | no | 409 `card_refund_unknown` |
| refunded, but the POS could not book it (drawer closed meanwhile) | `approved` | no, until retried | 409 `card_refund_unrecorded` |

The same request with the **same Idempotency-Key** retries: an `unknown` attempt asks the
provider again under the same id (it refunds once); an `approved` attempt is booked without
asking the terminal again. The `simulate` field is not part of the request hash. A retry needs
no second manager PIN (the approval was used by this refund). A declined refund is final: a new
refund needs a new key and a new approval.

## Money and reports

- No cash leaves the drawer. `cash_refunds_cents` and the drawer's `refund_count` (cash refunds)
  do not change; the drawer closes on the same count as before the refund.
- The refund counts in the X/Z report under **card** (`refund_by_method.card`), and the net and
  VAT lines go down by the refunded amount.
- The refund receipt says "Kaardile tagasi" instead of "Sularahas välja".
- Reconciliation R4 (refund counters = refund ledger) holds: the sale's refunded cash counter
  stays unchanged for card refunds.

## Till

The shift view offers **"Tagasta kaardile…"** for card sales. The dialog says the money goes
back to the same card and no cash is given. The result shows "Kaardile tagasi X €". A lost
answer leaves the dialog in "Proovi uuesti (sama tagastus)" (same key); a declined refund is a
plain error and starts over.

## Tests

- `tests/test_card_refunds.py`: approve, replay, two-part full refund, over-refund, declined,
  offline, lost answer then same-key retry (provider refunds once), approved-but-unbooked then
  retry, a double tap while the terminal works (told to wait, terminal asked once), cash sale
  refuses `simulate`, open drawer and manager required, other tenant 404, reconciliation R4 on
  tampered amounts and unbooked approvals,
  8 parallel refunds, flow mapping, recorded provider idempotency and cap.
- `tests/test_card_refunds_auth.py`: real auth, step-up approval across a retry and a decline.
- `tests/test_mixed_refunds.py`: card first then cash, cumulative cash rounding, lost answer,
  decline, not enough drawer cash (refused before the terminal), cash + transfer refused.
- `tests_e2e/test_card_refund_ui.py`, `tests_e2e/test_mixed_refund_ui.py`: the till in the
  browser, hand-worked figures.
