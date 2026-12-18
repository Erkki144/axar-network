# Button audit 06.12.2026: every button → API → storage → visible later

Question from the owner: does every button save what it should, where it
should, and can it be viewed afterwards (also after a page reload)?

Method: every `api(...)` call in `static/one/app.mjs` (till) and
`static/office/*.mjs` (office) was traced to its endpoint, the table it
writes, and the screen or endpoint where the result can be read back.
Every write endpoint already has a unit test; the gaps below are about
**viewability**, not about lost data.

## Till (`/one/`)

| Button / action | API | Stored in | Viewable later |
|---|---|---|---|
| Seadme sidumine (enrol) | `POST /auth/devices/enroll` | `devices` | office Seadmed (register, last use) |
| PIN-sisselogimine | `POST /auth/pin-login` | `auth_sessions`, `auth_events` | office Tegevuste logi |
| Ava kassa | `POST /drawer/open` | `drawer_sessions` | till while open; **office Vahetused (new)** |
| Sisse / välja (sularaha) | `POST /drawer/{id}/movements` | `drawer_cash_movements` | till while open; **office Vahetused (new)** |
| Sulge vahetus (Edasi → Kinnita) | `POST /drawer/{id}/close` | `drawer_sessions` (counted, variance) | **office Vahetused (new)**, reconciliation R-checks |
| Maksa sularahas / kaardiga / segamakse | `POST /sales/cash` etc. | `sales`, `sale_lines`, `payments`, `outbox_events` | till sales list, receipt, daily report |
| Tšekk | `GET /sales/{id}/receipt.txt` | read only | reprint any time |
| Tagastus (with manager PIN) | `POST /auth/approvals`, `POST /sales/{id}/refunds` | `refunds`, `refund_lines` (+ disposition, PR #92) | sale detail, daily report, inventory card |
| Laud / tellimus / köök | `/tables`, `/orders/...`, `/kitchen/tickets/...` | `orders`, `order_lines`, `kitchen_tickets` | till tables + kitchen views, survives reload (e2e) |
| Kaardimakse kontroll | `POST /payments/{id}/reconcile` | `payments` | sale detail, reconciliation |
| Päevaaruanne | `GET /reports/daily` | read only | yes |

## Office (`/office/`)

| Tab | Writes | Viewable later |
|---|---|---|
| Kooskõla | read only | yes |
| Tooted ja hinnad | products, price drafts, 4-eyes approval | yes (list + draft status) |
| Töötajad | staff, roles, PIN, office login, till grants | yes |
| **Vahetused (new)** | read only | drawers of a day + movements with names |
| Kaod (14.12) | read only | written-off returns and kitchen voids of a period, per product |
| Ülekanded (13.12) | bank statement import (sandbox) | invoices owed / overdue / paid, every bank line with its outcome |
| Kassa seaded | POS settings (offline limit etc.), audited | yes |
| Võrguühenduseta kirjed | quarantine decisions | yes |
| Ladu (inventory app) | suppliers, items, documents, posting, recipes | stock, item card, documents |

## Gaps found (data is saved, but there is no screen to view it)

| # | What | Status |
|---|---|---|
| G1/G2 | Closed drawers and cash movements were visible only while the drawer was open | **fixed in this PR** (office Vahetused + e2e after reload) |
| G3 | Receivables / bank import: API exists, no office screen | **fixed 13.12**: office Ülekanded (open and overdue invoices, pasted or file statement import - sandbox, what each bank line did; `GET /receivables/bank-transactions`) |
| G4 | Devices: enrolment code, list, revoke only via API | **fixed**: office Seadmed (one-time code, list with register and last use, two-step revoke) |
| G5 | Audit log: stored, no screen | **fixed**: office Tegevuste logi (names instead of ids, problems-only filter; owner or tenant-wide manager) |
| G7 | Staff deactivate: API exists, no button | **fixed**: two-step Deaktiveeri in Töötajad; sessions end, PIN freed |
| G8 | Inventory production / returns / extra warehouse / sell-item setup: API only | **returns fixed 14.12**: office „Tagasta tarnijale“ on a posted invoice; the return note number was dropped and a repeated return moved stock twice – now kept (`supplier_returns`, migration 0029) and keyed. **production fixed 15.12**: Ladu > Tootmine – new finished good, batch recipe with live unit cost, „Toota“ N batches (keyed: a double click produces once; the same key with another body is 409, was silently the first batch), produced batches listed; only the own place's warehouse (was any), business date, audited `stock.produced`, short ingredients flagged. **warehouses fixed 15.12**: Ladu > Laod lists, adds and renames warehouses and sets „Müük võtab siit“ (was: the office said „Lisa ladu (Ladu)“ with no such button, and with no warehouse the Ladu screen was a dead end); a place manages only its own (403), the place keeps exactly one sales warehouse, audited `stock.warehouse_created` / `stock.warehouse_changed`; a till sale takes stock from the chosen one (e2e). **Sell-item fixed 15.12** (#156): Ladu > Retseptid „Seo laokaubaga“ (one piece per sale, change / remove, audited; a new invoice item can be resale goods; `products.stock_since`, migration 0032, keeps R9 right for sales made before the link). |
| G9 | Waste report (refund waste, PR #92): rows exist on the stock card, no summary | **fixed 14.12**: office Kaod (written-off returns + voids after the kitchen for a period, per product and line by line, with reasons and people; `GET /admin/losses`) |
