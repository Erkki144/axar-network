# Find a receipt by its number (#48)

A customer often brings a receipt back on a later day. Until now the till's Vahetus view listed
**today's sales only**, so an older receipt could not be refunded from the till at all.

## What it does

- Vahetus has **"Leia tšekk numbri järgi (ka varasem päev)"**: type the number printed on the
  receipt and press Otsi (or Enter).
- `GET /api/v1/sales?receipt=<text>` (same `sales.read` permission and location filter as the list):
  - `123` or `#123`: the tenant-wide receipt number;
  - anything else: a till's own label (`K1-000123`), case-insensitive, exact match (no wildcards);
  - surrounding spaces are ignored; unknown or malformed text returns `[]`; longer than 32 → 422.
  - Without `receipt` the endpoint behaves exactly as before (`business_date` filter).
- The result row shows the date and time and the same actions as today's list
  (Tšekk / Tagasta… / Tagasta kaardile… / Krediteeri arve…). The refund itself is unchanged:
  the money leaves **today's** drawer, the original sale stays untouched.
- Not found: "Tšekki „9999“ ei leitud. Kontrolli numbrit tšekil." Empty: "Sisesta tšeki number."

## Proof

- `tests/test_receipt_lookup.py`: yesterday's sale found by `1`, `#1`, ` 1 ` and refunded today
  (2,50 out of today's drawer); register label found in any case; wildcards, garbage, too long and
  another tenant's number find nothing; the day filter is unchanged.
- `tests_e2e/test_receipt_lookup_ui.py`: on a phone, yesterday's receipt is not in today's list, is
  found by number with yesterday's date and refunded; drawer 50,00 + 5,00 − 2,50 = 52,50.
- Mutations L1–L7 (parameter ignored, no tenant filter, case-sensitive label, no trim, LIKE,
  till searches today only, no not-found message): all killed.

Not covered by a test: location scoping of the result (it reuses the list's existing filter; the
demo identity has no location).
