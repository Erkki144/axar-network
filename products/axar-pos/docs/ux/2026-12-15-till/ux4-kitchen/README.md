# UX-4b: the kitchen workflow, measured end to end

Part of the #60 UX gate (owner 15.12), step 3b, after the cashier shift (UX-4a).

Test: `tests_e2e/test_kitchen_workflow_ui.py`. It uses real server identity: PIN only, and the register
comes from the enrolled device. Three devices take part:

- the till: 1024×768, cashier;
- the kitchen screen: 1280×800, cook with the `kitchen` role only;
- the pickup display: 1024×768.

## The chain and the tap budget (after the fix)

| Step | Taps | What the person does |
|---|---|---|
| Cook login | **5** (was 6) | 4 PIN keys + "Logi sisse". The kitchen screen opens straight away |
| Counter order | 4 | Võileib, Kohv, Maksa (exact cash prefilled 7,50), Kinnita. The order number is #1 |
| Ticket arrives | 0 | Live on the kitchen screen and on the pickup display ("Valmistamisel 1"); nobody refreshes |
| Start | 1 | "Alusta": the ticket shows TÖÖS |
| Ready | 1 | "Märgi valmis", tapped twice by mistake: **one** POST is sent. Pickup: "Valmis – tule järele 1" |
| Wrong "ready" | 2 | "Kutsu tagasi" puts the number back to preparing; then "Märgi valmis" again |
| Hand over | 1 | "Välja antud": the number leaves the pickup display |
| Table bill | 4 | Lauad, Laud 01, Päevasupp, "Saada kööki (1)". The ticket is "Laud 01 · #2" |
| Ready while offline | 2 | The first tap fails visibly, the second tap after reconnecting succeeds. The till's table card then shows "Valmis – vii lauda" |

At the end the server holds exactly 2 tickets: #1 `served` (counter; Kohv → bar, Võileib → kitchen) and
#2 `ready` (Laud 01). Times per step are in `measure-after.json`.

## Findings

| # | P | Before | After |
|---|---|---|---|
| K1 | P1 | The cook landed on "Kiirmüük" with "Ava kassa" and "Kassa on suletud – ava kassa, et müüa". The cook can neither sell nor open the till; the server refuses both. One extra tap and a wrong path every shift. [before](before-cook-login.png) | The cook lands on the kitchen screen. Only "Köök" and "Väljastus" are offered, and there is no drawer button. [after](after-cook-login.png) |
| K2 | P1 | "Märgi valmis" without a network said "Pileteid ei saanud serverist laadida". That was wrong: the tickets were on screen and the ready mark had failed. The message did not name the ticket and took a ticket's place in the grid. [before](before-offline-ready.png) | "Pilet #2 ei märgitud valmis: Võrguühendus puudub. Proovi uuesti." It spans the full row; the same button retries, and the message goes away after a success. Start, recall and hand-over use the same message. [after](after-offline-ready.png) |
| K3 | P2 | A waiter (may sell, may not open the till) was offered "Ava kassa", which the server refused | No drawer button. The hint says "Kassa on suletud – kassa avab kassapidaja või juht." |
| K4 | P2, open | "Alusta" and "Märgi valmis" touch each other with no gap, so a cook can hit the wrong one | Not changed in this slice |

What a view needs (a UI hint only; the server enforces every permission):

| View | Needs |
|---|---|
| Kiirmüük | `sale` |
| Lauad | `orders` |
| Köök, Väljastus | `kitchen.read` |
| Vahetus | `drawer` or `sales.read` |

Someone without `sale` but with `kitchen.update` starts on Köök. Demo mode is unchanged.

## Checks

- With the old `app.mjs` and CSS the new test fails (the views are not limited, and the error text is wrong).
- `test_waiter_sees_no_drawer_button_and_is_told_who_opens_the_till` covers K3.

## Not done

- Kitchen picker ("Grill"/"Baar") and course ("käik") flows. These are covered by `test_kitchen_routes_ui.py` and `test_courses_ui.py`, but without a tap budget.
- Phone size for the kitchen.
- A real cook trying it. No automated test replaces that.
