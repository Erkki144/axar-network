# UX-4c: the stock workflow, measured end to end

Part of the #60 UX gate (owner 15.12), step 3c, after the cashier shift (UX-4a) and the kitchen (UX-4b).

Test: `tests_e2e/test_stock_workflow_ui.py`. Real server identity: the owner signs in to the office with
password + TOTP, and the cashier logs in at an enrolled till with a PIN only (the register comes from the
server). The in-process worker books consumption, as in production.

- the office: 1280×800, owner;
- the till: 1024×768, cashier Kati.

## The chain and the tap budget (after the fix)

A `<select>` counts as 2 taps (open, pick); a text field as 1 tap plus the characters typed.

| Step | Taps | Keys | What the person does |
|---|---|---|---|
| Invoice, new supplier and new item | 13 | 31 | Uus ostuarve, supplier "+ uus", name, number, item "+ uus", name, qty, net **with a typo** (`5O,00`), Salvesta → "Rea netosumma on vigane", net again, Salvesta → draft 62,00 € |
| Post | 1 | 0 | "Kinnita ja võta lattu", tapped twice by mistake: the goods are taken in **once** (one receipt on the card) |
| Recipe | 6 | 3 | Retseptid, Päevasupp, ingredient, 0,2, Salvesta → cost 1,00 € per portion, version 1 |
| Till sale | 4 | 0 | Päevasupp twice, Maksa (exact cash 11,80 prefilled), Kinnita |
| Stock check | 2 | 0 | Laoseis (9,6 kg, 48,00 € without any refresh), Laokaart (Vastuvõtt 10 kg, Müük −0,4 kg, cost 2,00 €) |
| Second invoice, existing supplier, new item | 11 | 18 | Arved, Uus ostuarve, Talu OÜ, number, "+ uus", Porgand, qty, net, Salvesta **tapped twice** |
| Post while offline | 2 | 0 | The first tap fails visibly on the row ("Võrguühendus puudub."), the invoice stays a draft; one tap after reconnecting posts it |
| Return to supplier | 4 | 4 | Tagasta tarnijale, 2 kg, note T-1, Kinnita tapped twice → one return, 10,00 € out of stock |

Times per step are in `measure-after.json`.

**Checked on the server at the end** (hand-worked figures, not the server against itself):

- exactly one supplier "Talu OÜ"; one item "Kartul", one item "Porgand";
- invoices A-1001 and A-1002, both posted;
- Kartul 7,6 kg = 10 − 0,4 sold − 2 returned, value 38,00 € (7,6 × 5,00 €); Porgand 5 kg, 4,00 €;
- the potato card has exactly receipt, sale consumption and supplier return; cost of sales 2,00 €;
- the browser sent exactly one supplier POST and two item POSTs (Kartul, Porgand).

## Findings

| # | P | Before | After |
|---|---|---|---|
| L1 | P1 | An invoice with a **new supplier** and a typo in any line could not be saved after the typo was fixed. The first Salvesta had already created the supplier, but the form still said "+ uus tarnija", so every later Salvesta failed with the English server text **"a supplier with this code exists"**. The only way out was Tühista and typing the whole invoice again; the new supplier was also missing from the list until another tab was opened. [before](before-stuck-after-typo.png) | Everything typed is checked **before** anything is created on the server. A supplier or item created on the way stays selected in the form, so a retry after any failure never creates it again. The fixed invoice saves with one tap. [after](after-draft-after-typo.png) |
| L2 | P1 | A double tap on "Salvesta mustandina" with a new item created the item **twice** ("Porgand", "Porgand"; 2 item POSTs). Stock bought later could then land on either one and be split over two items. | A second tap while saving does nothing: 1 item POST, 1 item. |
| L3 | P2 | A new supplier or item typed with a name that already exists ("talu oü ", "Kartul") was created again as a second one (or failed in English for the supplier). | "Tarnija „Talu OÜ“ on juba olemas – vali see loendist." / "Kaup „Kartul (kg)“ on juba olemas – vali see loendist." Nothing is sent to the server until it is fixed. |
| L4 | P1, open | There is **no stock count (inventuur)** in the office: a counted difference cannot be booked anywhere. | Not in this slice. It moves stock value and cost, so the rule (who approves, which account takes the difference) needs the owner's decision first. |
| L5 | P2, open | The stock card shows no document (which invoice, which sale, which return note) and no running balance. | Not changed in this slice. |

Posting offline, posting twice and the return note were already correct: the post button is disabled while
it runs, the return note number is the server's idempotency key, and an offline failure is shown on the row
with the same button as the retry.

## Checks

- With the old `inventory.mjs`, all three new tests fail: the workflow stops at L1, the name test finds no
  message, and the double-tap test sees 2 item POSTs.
- No server, money, VAT or migration code changed. The server still decides everything; the checks in the
  form only stop the browser from creating duplicates.

## Not done

- Production ("Tootmine") and transfers between warehouses are not in this budget. Their browser tests
  are `test_production_ui.py` and `test_stock_transfer_ui.py`, without a tap count.
- Office views at 1024×768 and phone size.
- A real person trying it. No automated test replaces that.
