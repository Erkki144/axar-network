# CATERING #408 — C1a menu estimate
Depends on exact #406 source-pages candidate. Scope I01/I04/I05/I06/I07/I10/F179. One existing Office page, no new ledger or registry yet.

Office → Catering → Menüümeister uses current authorized inventory offer and warehouse lists. Select date, guest count, source warehouse, search dishes, number per person or fixed count, optional explicitly proposed VAT-inclusive unit price. Uses the existing recipe/stock source planner (version references and loss-inclusive quantities), catalog price and configured tax resolver, exact integer VAT, one aggregate ingredient demand per item, current value/last unit cost of selected warehouse. This is current planning evidence, not actual/future carrying value, a production order or reservation. Allergen display is only direct item markers, not complete batch lineage or safety certification. Stock shortage compares current on-hand only, not other commitments. Non-stock/unknown source and missing costs block a complete result, not silently zero. Non-food expense estimates are explicit manual inputs; no zero default. No new customer records, accepted offers, payment, stock or ledger writes.

C1a is deliberately not yet a full catering product: form is unsaved; C1b adds event draft/revision persistence on approved integration base, then named menu templates, scoped client presentation and later C2–C5 acceptance. No mail sending, customer documents, booking, real payment or invoice. All data synthetic. Cross-device and full integration proof, independent review and complete catalogue required before release. Rollback removes this page/API only; no migration or persisted records to undo.

Tests: `tests/test_catering_preview.py` and `tests_e2e/test_catering_preview_ui.py`, guard/module-map tests, full existing regression required. Browser desktop/mobile checks and future recipe vs original current stock, no duplicate consumption, missing cost/strict quantity. Sample 20 soups at 12.40 gross = 200 net, 4 kg at 5/kg = 20 food, 15 labour, explicit zero remaining categories, 165 estimated result; change to 60 → 12 kg required, current 10 kg, 2 kg missing, 525 result. Not business forecast.

Independent C1a review: price selection now uses current approved versions (same-day no earlier than current local time; future default noon displayed), variant chooser requires explicit product identity, monetary/quantity aggregate browser exact bounds and named missing categories. Preview has no form-answer write/cache. Server exposes configured calendar date/timezone. These fix three failing synthetic counterexamples from review; not a new domain or stock change.

## C1b-1: internal event estimates (F180)

Sündmused: search and reopen saved event estimates, save an explicit next
revision after recalculation. A stable event draft ID and tenant/location/warehouse
identity refer to append-only revisions. Each revision stores the canonical
request, server-recomputed estimate, exact evidence digest, actor, time and
request identity. Replaying a successful request returns its original revision;
conflicting content or stale revision or price evidence is refused. The existing
location row serializes competing writes. Current price/stock changes never
rewrite old revisions. PostgreSQL application grants permit only reading and
appending these two registers; populated evidence prevents destructive downgrade.
No booking, stock reservation, labour assignment, ledger, customer data, invoice,
real payment or communication is created by saving an estimate.

The current Office flow reopens the latest saved revision; the read API exposes
prior revisions and history. No named reusable menu templates, phase/portion
advice, customer offer or approved PEOPLE time allocation is implied. Pending
save retries use the same request while the workspace remains open; cross-reload
uncertain-save recovery is not yet demonstrated. Changes to a saved draft require
explicit recalculation; editing or navigating to another draft does not implicitly
post any business transaction.

## C1b2a: read-only version history (F182)

Use Versiooniajalugu on an open saved event. History is an independent read-only panel: the latest 100 version metadata entries and exact version-number lookup (including older entries), using the existing scoped endpoints. View title, event date, guest count, historical calculations and source times, saved explicit cost inputs and recorded staff ID/time. Current unsaved editor, estimate and expected revision do not change; stale or failed read responses cannot replace another selection or the current editor. Closing history never saves or recalculates. No change to persistence schema, customer records, stock or finance. Recovery across global navigation/reload remains a separate next slice.

## CAT-2: events, menus by course and the client's page

Office → Catering opens a list of events in the order of their day (coming / past, search), each with the price per guest and
the result or what is still missing. An event is one page: who and when, the menu by courses, other costs, and beside them the
figures, which follow what is typed; an older answer never replaces a newer one and figures of earlier input are dimmed. One
press saves: it works out the figures of what is on the screen first. When prices or stock moved since, the server refuses, the
page works the figures out again and asks to look before saving. When somebody else saved first, nothing is overwritten.

**Menu templates** (`catering_menu_revisions`, migration 0102): name, place or the whole company, lines with count, basis,
proposed price and course. Append-only versions, `expected_revision`, `request_key`; only a manager of all places saves one for
the whole company. A template is copied into an event; changing it later changes no event.

**Client's page** `GET /catering/drafts/{id}/offer`: a projection of one exact saved version — dishes, quantities, prices, VAT,
total and price per guest. It holds no cost, margin, stock, recipe or staff; refused while a price is missing. It is a draft to
print: no link is sent, nothing is accepted, booked, reserved or invoiced. Since CAT-3 the office shows the offer below instead.

Unsaved work is asked about on the page's own "← Sündmused"; it is still lost when another view of the menu is opened, until
the separate recovery slice arrives. Past events show the saved figures and are not worked out again.

## CAT-3: the offer, its answer and the kitchen's sheet

`catering_offer_revisions` and `catering_offer_marks` (migration 0103), both append-only. An offer has a number (`P<year>-0001`
per company), one to three exact saved event versions side by side, client, seller, times, place, service, extra fees with their
VAT, validity, advance, due days and the person's own terms. The server works out every sum; the client's sheet holds no cost,
margin or stock. A later change of the event changes no saved offer: the office says that there is a newer version.

What became of it is a mark on one version: sent (by a person; the program sends nothing), accepted (which option, who, when) or
declined. One version has one answer; an accepted offer is changed only as a new version with a reason. Accepting books no stock,
people or money. `/kitchen` gives the dishes, portions, allergens and goods of one option without prices or customer sums; unchecked
allergens are printed as unchecked, and a sheet of an offer nobody has accepted says so.

**Paper.** "Prindi" in the office bar prints any view with company, view, time and whether a list is filtered or cut short;
forms, buttons and searches stay out. Offers, kitchen sheets, supplier orders, transfer notes, invoices and Z reports print alone.

## What the event really took (#415 W2)

`GET /admin/catering/drafts/{id}/result` puts the plan of the newest saved version beside what was done. Work comes from approved
working time that was divided to the event. The other costs (transport, rent, packaging, other, overhead) come from
`catering_cost_entries` (migration 0116): one row for each bill, without VAT, with its day and source. Rows are only added; a mistake is
taken back by a row of its own with a reason. A kind nobody wrote stays as planned and is said to be so; "there was none" is a
row of 0 with a reason. The same sum from the same source is asked about once more. Nothing is bought, paid or posted, and the
place's own accounts do not change: a supplier's bill is still entered under Invoices.

Goods are taken from the stock by a person ("Võta kaup laost"): the form offers what the plan still asks for, and nothing leaves by
itself. A taking and what comes back are rows of `catering_goods_entries` (migration 0117); their lines are `event_use` movements in the
stock ledger, at average cost, and reconciliation compares the two. They are no sale and no loss: the place's day shows them under their
own name. What comes back returns the cost it took, to the cent. Until somebody takes goods, or when all of them came back, the planned
cost stands and is said to be so. Goods whose price nobody knew when they were taken leave the cost unknown.

- Goods come from a warehouse of the event's own place. Goods of another place are first moved there (Ladu, Liikumine).
- Dishes rung up at the till have taken their goods already. The form says so; the program cannot know which sale was for the event.
- When a supplier's bill later gives another price for goods an event took, the difference stays open among price differences, and the
  event keeps the cost known when the goods were taken.

Not here yet: calendar and capacity, booking stock and people, client's invoice, sending from the program. The terms are
the user's own text; legal and tax review comes before production.
