# Till vertical slice: Base44 LAB prototype vs AXAR ONE (measured 2026-12-19)

**Status:**

| Part | State |
|---|---|
| Prototype | programmed and tested locally |
| Base44 build | passed (`/kassa`, checkpoint `6b25f31ed05b07d0ceb04bb8`) |
| Independent validation | not done |
| Real users | not tested |

The LAB prototype is a UX reference. It does not replace AXAR code: if an idea is adopted, it is rebuilt on the AXAR API with server tests.

## Method

- Both UIs are driven by Playwright on a tablet viewport (1024×768).
- A tap is one trusted `click` event, captured in the capture phase.
- Typed fields are counted separately. Every scenario below types 0 fields.
- Not counted:
  - AXAR ONE: opening the drawer (once per shift), the login and the setup steps of the e2e fixture;
  - LAB: the 4-digit PIN.
- The AXAR ONE script is `measure/axar_one_click_measure.py`. It runs inside `products/axar-pos/tests_e2e` and uses the suite's demo server and fixtures, on main `cabb04d`.
- The LAB script is `harness/measure.mjs`. It runs `vite preview` on the same JSX files that are in Base44.

## Tap count

| Scenario | AXAR ONE (main) | LAB prototype | Difference |
|---|---:|---:|---:|
| S1 counter sale, 2 items, card | 4 | 3 | −1 |
| S2 table: 3 items → kitchen → 2 guests each pay their own items by card | 18 | 13 | −5 |
| S3 table: item with a kitchen note → kitchen | 7 | 7 | 0 |

Where the difference comes from:

- **S1 (−1):** in the LAB the card button shows the amount ("Kaart 6,40 €") and one tap pays. AXAR ONE asks a second time with `#bill-confirm`.
  - Open question: should a confirmation be kept when there is a real terminal? The terminal confirms anyway.
- **S2 (−5):**
  - In AXAR ONE, splitting by guest goes through "move items to another table" (#129): pick the mode, pick the quantity, pick the target table, confirm. Then each bill is paid and the receipt is closed separately.
  - The LAB has a "Jaga" dialog with guest colours. Tapping an item assigns it to the current guest, and each guest pays by card. No second table and no receipt dialog in between.
- **S3 (0):** the same number of taps. The LAB note chip saves with one tap, but it needs one extra tap on the group tab.

## Ergonomics audit

`AUDIT_JS` is copied verbatim from `products/axar-pos/tests_e2e/test_ergonomics.py`. It checks targets of at least 40 px, labels, horizontal overflow and text under 12 px.

The audit ran on phone (390×844) and tablet (1024×768), on 7 screens each: till empty, till with bill, cash, split, note, tables, kitchen.

**Result: 0 issues on all 14 screens.**

## Regression guard

`measure.mjs` fails in each of these cases:

- a scenario's tap count goes over the budget of 3 / 13 / 7;
- the audit finds any issue;
- a functional check fails:
  - the note reaches the kitchen ticket;
  - a course marked ready closes the ticket;
  - after both guests pay, the bill is empty.

Mutation check: lowering the S1 budget to 2 makes the script report `s1_counter_card: 3 taps > budget 2` (1 failure).

## What is simulated

| Area | In the LAB | Real authority |
|---|---|---|
| Money, VAT, 5-cent rounding | `axarContract.js` (6 tests against AXAR values) | AXAR server (`money.py`, payments) |
| Payment | instant "paid" | terminal adapter, idempotent tenders |
| Stock badges | in-memory stock | AXAR inventory |
| Kitchen | in-memory tickets | AXAR kitchen tickets and routing |
| PIN | any 4 digits | server PIN and RBAC |

## Proposals for AXAR ONE

None of these is implemented in AXAR ONE yet.

1. **UX-1:** the card button shows the amount. Remove `#bill-confirm` for card when the terminal itself confirms. Saves 1 tap per card sale.
2. **UX-2:** split by guest inside the bill. Guest colours; tapping an item assigns it to the current guest; per-guest payment. Server side uses the existing `/orders/{id}/split` or a new per-guest tender. Saves about 5 taps on S2.
3. **UX-3:** a "Lemmikud" (favourites) tab, derived from sales and not set by hand. Show "Vähe"/"Otsas" (low / out) badges from stock.
4. **UX-4:** kitchen per course, "Valmis" (ready) per course, colour by waiting time (8 and 15 min).

Each proposal needs a separate AXAR PR with server tests, e2e tests and the same tap measurement.

## Blockers and limits

- **Base44 preview:** the browser check in Base44 is blocked by login plus the network allowlist. The local harness runs the same files (same sha256), but this is not a check of the Base44 runtime.
- **Base44 builder AI:**
  - costs credits: 1 of the free plan's 25 per month used so far, none in this slice;
  - the owner decides whether more is used.
- **GitHub sync in Base44:** paid, not used.
- **Measurement scope:**
  - the tablet viewport only;
  - no real users and no network latency;
  - AXAR ONE's real server round-trips make it slower than the LAB, and that is not measured here.

![LAB tablet](till-lab-shots/lab-tablet-till.png)
![LAB split](till-lab-shots/lab-tablet-split.png)
![AXAR ONE S2](till-lab-shots/axar-s2_table_two_guests.png)
