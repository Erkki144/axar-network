# AXAR Office: one workspace, coherent information architecture

Owner request 2026-12-28; implementation staged separately, not a release claim.
Keep stable view keys, existing records, API and authorization. Human-facing terms must identify the business purpose, not the database module. Never show a planned feature as an active screen.

## Navigation contract

| Domain | User's question | Existing entry point (stable key) |
| --- | --- | --- |
| Täna | What needs attention now? | today |
| AI abiline | What can I find or prepare? | intelligence |
| Müük ja raha | What sold, how paid, how closed? | sales, invoices (Müügiarved), receivables, shifts (Kassavahetused), losses |
| Tooted | What am I selling, at what price/margin, where? | catalog, margins, menu |
| Ladu | What was received, moved, counted, produced, or written off? | inventory:invoices (Ostuarved), stock, items, transfers, writeoffs, counts, recipes, production, allergens, warehouses |
| Kohad ja seadmed | Where is work done and by what equipment? | places, tables, kitchens, devices |
| Personal | Who works where, when, under which terms? | staff, team-board, people-costs |
| Kontroll ja seaded | What is incomplete, inconsistent or configured? | recon, quarantine, log, settings |

SAFE (#33) becomes a separate accessible **Enesekontroll** domain only after its actual plan/measurement/review routes work. Do not mix it into financial reconciliation. Future People subviews: employees, roster, time approval, contracts, training, payroll/export, permissions; distinct by responsibility and record scope. Financial operating result and payroll remain distinct. Current Töö ja kulud renders multiple sections in one page; it needs progressive separation with cross-links, not another staff register.

## Interaction and shared data contract

- One canonical record and stable identifier; links to source invoice, sale, product, staff, location, stock movement and approval/history. Reuse shared controls and state definitions (draft, pending, approved, cancelled/reversed, error, offline/unconfirmed).
- Distinguish sales and purchase documents and cash-register and work shifts. Labels visible and searchable by task words; search lists only existing offered views, not theoretical features. Group searches use the same menu catalog. Deep links to existing data are scoped again on the server.
- Move between workflows with specific related record/location/date context; don't silently replace unsaved input or modify history. Avoid copying confidential HR records into the cash register or general search. Do not turn a hidden button into a substitute for server authorization.
- Each new view gets a name, parent domain, stable key, search synonyms, applicable roles/scope, status, linked records, loading/empty/error/permission states, test and source references. Existing shared theme and accessible controls; keyboard and touch, 390px/1280px, no horizontal document overflow. A user should see where they are, what they can do, and whether it is saved.
- Acceptance: find each implemented workflow by plain Estonian terms, open the correct screen/action, preserve rights and record identity, see status, return without losing work. Test real Office journeys, not just menus. Measure clicks and completion time, not just page counts. New screen may not duplicate an existing workflow.

## First slice

The actual Office menu previously put people beside physical equipment and both sales and inventory used “Arved”; the global search lacked work/roster aliases. This slice separates Personal, distinguishes invoice/shift labels, adds work-intent and group search, and retains existing tab IDs and offered-view checks. Search also opens the actual week, working-time, wage-term, portal and day-confirmation sections with heading focus; an authenticated owner can locate the contracts section by “tööleping”. The location manager does not gain access to owner-only cost/contract pages through search. Subsequent slices must further separate the large People page, unify operational scope/date where appropriate, and verify all cross-domain data transitions. This is not a claim that the whole UI or integration has been validated.

## The way back (#415 N2, 31.12)

- Back and Forward bring the page to the height where that step was left (`address.mjs`, memory of the open page only). A new view starts from its top. The page is never moved once the person has touched it.
- A combo, a discount and a product group half written wait as they are, one per record (`createKeptForms` in `fill.mjs`); the menu says "pooleli", the form says that it is not saved, "Alusta uuesti" gives it up. A new form of this kind takes the same helper.
- Signing out, or another person signing in, starts a new office: nothing unsaved is carried over.
- Not covered yet: a reload loses unsaved work; the AI paper-receiving wizard loses what was typed when its view is left.

## The day of an event, and who signs in next (#415, 31.12)

- From its day on, what an event really took (hours, goods, bills) stands right under its name; before it, after the menu and the planned costs. It used to be the last thing inside the price panel, which scrolls by itself on a computer: nobody saw it without looking for it.
- Whoever runs the place writes goods and bills, and divides the working time of the shifts worked there (owner's decision 31.12): beside the event, three presses for a whole shift. The server sends them no pay and no cost (`GET /people/work-hours`); shifts, events and work of another place are not found, a part that the owner gave elsewhere is only a length, and such a shift is changed by the owner alone. Who may not see the team of a place may not divide its shifts. The owner divides them in „Tööaeg ja töötasu“, with the cost.
- After signing out the next person starts from the first view, not from the last person's.
