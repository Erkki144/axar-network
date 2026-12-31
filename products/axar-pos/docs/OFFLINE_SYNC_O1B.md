# O1b: offline till sync (edge → central)

Status: draft PR, built on O1a (device journal, PR #49). Payments stay simulated.
Design source: ADR-0012 §7 (offline-first). Owner decisions: offline for at most
72 h, tills run on Windows and Android, per-register receipt numbers (`K1-000123`).

## What it does

A till keeps selling when the network is down. Every sale or refund on the till
writes, **in the same database transaction**:

1. the document (sale/refund) itself,
2. a hash-chained journal entry (`device_journal`, O1a),
3. a `sync_outbox` row holding the portable payload and its SHA-256 hash.

If any part fails, none of it is written, so the outbox never holds a sale that
does not exist (and the reverse).

The **sync agent** (`axar_pos/sync_agent.py`) pushes pending outbox rows to the
central server in strict `seq` order, in batches of up to 50. The central
server (`axar_pos/sync.py`, `POST /api/v1/sync/push`) ingests each entry in one
transaction.

```
till                                   central
----                                   -------
sale + journal + outbox  (1 txn)
agent: batch of pending rows  ───────► per entry, 1 txn:
                                         lock device cursor
                                         check seq, prev_hash, entry hash, payload hash
                                         apply (sale with key edge:<entry id>) or quarantine
                                         inbox row + advance cursor, commit
       ◄────── acked_through + per-entry result
mark rows acked / quarantined / rejected
```

## Guarantees and how they are enforced

| Requirement | Mechanism | Test |
|---|---|---|
| Idempotency | Sale created with idempotency key `edge:<journal entry ULID>`; `device_inbox` is unique per (tenant, device, seq) | `test_lost_response_and_replayed_batches_never_duplicate`, `test_retry_never_sells_twice_even_if_the_sale_already_exists` |
| No duplicates | Re-sent entry with the same hash → `duplicate`, nothing changes; same seq, different content → `conflict` (audited, agent stops) | same + `test_forged_entry_and_reused_seq_are_refused` |
| Parallel pushes | The device cursor row is locked (`SELECT … FOR UPDATE`) per entry; after a quarantine rollback the cursor is re-checked | `test_two_agents_pushing_the_same_device_in_parallel_apply_each_sale_once` (runs on PostgreSQL in CI) |
| Order | An entry that does not follow the cursor is a `gap`; nothing after it is processed; the agent resends from `acked_through` | `test_out_of_order_entries_are_not_applied_until_the_gap_is_filled` |
| Integrity | Broken `prev_hash`, entry hash or payload hash → `chain_broken`, audited, the stream stops | `test_tampered_payload_breaks_the_chain_and_blocks_the_agent` |
| Review queue for bad entries | Entries that cannot be applied are acknowledged as `quarantined` (stream moves on) and wait for a manager: `GET /api/v1/sync/quarantine`, `POST …/{id}/retry`, `POST …/{id}/dismiss` (reason ≥ 5 characters, audited) | `test_unappliable_sales_are_quarantined_not_lost_then_retried_once`, `test_price_mismatch_is_quarantined_and_can_be_dismissed_with_a_reason` |
| Recovery when the connection returns | Network error / timeout / 5xx / 429 changes nothing locally; retry with exponential backoff + jitter (2 s … 5 min); a lost response is resent and comes back `duplicate` | `test_offline_sales_sync_exactly_once_after_the_network_returns`, `test_server_errors_are_retried_with_growing_backoff` |
| Access | A device can push only its own journal; the quarantine queue needs the `Reporter` permission (manager) | `tests/test_auth.py::test_sync_push_only_for_the_devices_own_journal_and_quarantine_needs_a_manager` |

Rows are never deleted on either side: acked outbox rows and inbox rows stay for
audit (retention policy is O5).

### Quarantine reasons (examples)

- unknown or inactive register / product,
- drawer closed or another domain rule refused the sale,
- `price_mismatch`: the till charged a total that neither the central prices nor the
  prices it had before a recent change give (see "A sale at the price before a change"),
- `day_closed`: the business day the entry was made on already has its Z report
  (see "Time of an offline document"),
- refund made offline (see limitations),
- invalid payload.

`retry` re-applies with the **same** idempotency key, so a retry never sells
twice. `dismiss` records who, when and why.

## Time of an offline document

A sale or refund keeps the time it was **made on the till** (`at` of the journal
entry; part of the entry's hash, and for an enrolled till checked by
`authority.problem`). Business date, VAT rate, price, recipe, stock movement and
the event for Books all follow it. The arrival stays in `device_inbox.received_at`.
Before 22.12.2026 the centre used the arrival time: a sale of 10 March synced on
11 March was recorded on 11 March with that day's VAT rate, without a warning.

- A till clock up to 5 minutes ahead is taken as "now", never as the future.
- **A day with a Z report is never changed.** An entry for it is quarantined as
  `day_closed`; a retry gives the same answer. How such money is recorded is an
  open owner/accountant decision; until then it stays visible in the review queue.
- The place row is locked (shared by late entries, exclusive for a Z), so a Z
  cannot be frozen while a late entry for that day is being recorded.
- A late sale is booked in the shift that is open centrally. A Z of the sale's
  day waits until that shift is closed too.
- A stock count that was **posted** before the sale arrived cannot know about it;
  the next count corrects the difference.
- Documents recorded before this change keep the date they got.

Tests: `tests/test_offline_sale_time.py`, `tests/test_offline_sale_time_stock.py`.

## Configuration

| Variable | Meaning |
|---|---|
| `AXAR_POS_CENTRAL_URL` | On a till: the address of the central server, https. |
| `AXAR_POS_EDGE_STATE` | On a till: path of the node's own file, made on the first start. With it the till is set up at the till with a code from OFFICE; the hand-made settings below, `AXAR_POS_SECRET_KEY` and `AXAR_POS_CENTRAL_PUBLIC_KEY` are then not allowed. |
| `AXAR_POS_EDGE_DEVICE_ID` | Set by hand on a till without `AXAR_POS_EDGE_STATE`: this installation is an edge node and writes `sync_outbox` rows for this device. Unset on the central server. |

Migration `0006_offline_sync` adds `sync_outbox`, `device_cursors`,
`device_inbox`, with row-level security on `tenant_id` and `SELECT, INSERT,
UPDATE` (no `DELETE`) for the application role.

## Known limitations (O1b)

1. **Central prices.** A sale is applied at the central prices valid when it was
   made (a price approved later does not matter). If they differ from
   what the till charged, the sale is quarantined, not recorded "as sold". The
   one exception is a total proved by the centre's own earlier approved prices
   (see "A sale at the price before a change").
2. **Offline refunds** sync automatically since O3 (see below). Bills paid in cash and / or
   by card do too (see "Bills: card and split payments"); one with a bank transfer or a
   discount still goes to the review queue.
3. **Cash drawer** — done, see "The till's shift". The till's own opening opens it at the
   centre; a sale still waits if that opening waits.
4. **72 h limit** — done in O1c, see below.
5. The agent's HTTP transport — done, see "O2b, third slice". First set-up with an
   OFFICE code — done, see "Setting up a till". Encrypted files: see `TILL_ENCRYPTION.md`. An installer
   for Windows/Android is still the edge packaging work (#72).

## Migration numbering

O1b uses migration `0006` (parent `0005`, from PR #49). The payments PR #26
currently also uses `0006`; whichever merges second is renumbered to `0007`.
`tests/test_migration_history.py` fails if two heads exist, so this cannot be
missed. Already-applied migrations 0001–0005 are not changed.

## Verification (this PR)

- `tests/test_offline_sync.py`: 14 tests, SQLite and PostgreSQL, including a seeded soak test: 72 h of offline selling (>100 sales) with random network faults (down, 503, response lost after commit) and clock jumps; afterwards every sale is on the central server exactly once with equal totals and the outbox is fully acked.
- Full suites: SQLite 277 passed / 14 PostgreSQL-only skipped; PostgreSQL 291 passed;
  migrations up/down/up + `alembic check` clean; browser e2e 44 passed; bandit clean.
- Mutation check (each change must make a test fail): duplicate check ignoring the
  hash, no gap check, a lost response treated as acked, no payload-hash check,
  retry with a fresh idempotency key - all 5 caught.

## O1c: offline limit (owner decision: at most 72 h, set in the POS settings)

| Rule | How | Test (`tests/test_offline_limit.py`) |
|---|---|---|
| A till may sell without the central server for at most `offline_limit_hours` | every NEW sale/refund on an edge node runs `offline.guard`; past the limit it is refused with `423 offline_limit_exceeded` | `test_sales_stop_after_72h_without_contact_and_restart_when_the_connection_returns` |
| Nothing already sold is affected | the guard runs after the idempotency check: a retry of an existing sale still returns it; the outbox keeps syncing | same |
| Contact = any 200 answer from the central server | the sync agent records it (`edge_sync_state.last_contact_at`) with the server's current limit; with nothing pending it sends a heartbeat (empty push) every 5 min | `test_a_heartbeat_renews_the_window_when_nothing_is_pending`, `test_failed_contact_does_not_extend_the_window` |
| Limit set by a manager in the POS settings | `GET/PUT /api/v1/admin/pos-settings` `{offline_limit_hours: 1..72}`; owner or tenant-wide manager with MFA; audited (`pos_settings.changed`, before/after) | `test_manager_sets_the_limit_and_the_till_gets_it_on_the_next_contact`, `tests/test_auth.py::test_offline_limit_setting_needs_an_owner_or_tenant_wide_manager` |
| The till never accepts more than 72 h | values from the server are clamped to 1..72 | `test_a_server_cannot_raise_the_limit_above_72h` |
| The clock cannot be set back to dodge the limit | the till keeps the latest time it used (`max_seen_at`); a clock more than 5 min behind it blocks selling (`clock_moved_back`) until fixed | `test_setting_the_clock_back_blocks_selling` |
| A till must have been online once | no contact record → selling refused | `test_a_till_that_never_connected_cannot_sell` |
| The central server is never limited | the guard is a no-op without `AXAR_POS_EDGE_DEVICE_ID` | `test_the_central_server_is_never_limited` |

`GET /api/v1/sync/status` (edge only) tells the till UI whether it may sell, the deadline and the remaining seconds.

### Till UI (O1d)
- **Warning banner** (yellow) when 12 h or less remain: "Keskserveriga pole ühendust. Kassa lukustub 8 h 59 min pärast (piirang 72 h), kui ühendus ei taastu. Müügid on alles."
- **Lock banner** (red) with the reason: limit exceeded, clock set back, or never connected.
- Refreshed every 60 s and immediately after a refused sale. A central (non-edge) till asks once, gets 404 and stops.
- A refused sale shows "Makset ei salvestatud: Kassa on lukus …" and keeps the basket.
- `offline_limit_exceeded` / `clock_moved_back` are treated as **definitive** (nothing recorded): the server checks the idempotency key before the offline guard, so a recorded sale would have been replayed. The payment journal is cleared instead of being left "unknown".
- Tests: `tests_e2e/test_offline_banner.py` (warning + selling works, lock + basket kept + selling after contact, clock set back, no banner centrally).

Migration `0007_offline_limit`: `pos_settings` (central) and `edge_sync_state` (edge), RLS + grants without DELETE.

## O3: offline refunds sync automatically

| Rule | How | Test (`tests/test_offline_refunds.py`) |
|---|---|---|
| A refund made on the till is applied centrally to the central copy of its original sale | the till's refund payload carries the original sale's journal entry id; the central server finds that entry in `device_inbox` and refunds the sale it created | `test_offline_sale_and_partial_refunds_sync_exactly_once` |
| Never refunded twice | idempotency key `edge:<refund entry id>`; inbox dedup per device+seq; a retry of an already-applied refund links to it | same + `test_retry_never_refunds_twice_even_if_the_refund_already_exists` |
| Order is respected | a refund of a sale that is still quarantined (or dismissed) is quarantined too; once the sale is retried, the refund can be retried | `test_refund_waits_for_its_quarantined_sale_and_applies_once_after_retry` |
| Amounts must match | the central refund total must equal what the till paid out, otherwise `price_mismatch` → review queue, nothing applied | `test_refund_whose_amount_differs_is_quarantined_not_applied` |
| Same rules as at the till | manager/owner role required; open central drawer with enough cash; never more units than sold | existing refund rules in `services.create_cash_refund` |

`device_inbox.sale_id` holds the id of the document an entry created (a sale or a refund).
Mutation check: 4 of 5 deliberate bugs caught; the 5th (dropping the status check) is equivalent, because a quarantined or dismissed sale never has a central sale id.

## O2b, first slice: signed staff permissions (#81)

Every answer to `POST /api/v1/sync/push` for an enrolled, register-bound till carries `authority`: the current
permission snapshot (`body`, canonical JSON) and its Ed25519 `signature`. Code: `axar_pos/authority.py`;
tests: `tests/test_offline_authority.py`.

| Rule | How |
|---|---|
| Staff are managed in OFFICE only | the centre writes one snapshot per till: staff ids, roles, who may use this till, who may approve, the offline limit, and per person a mark that changes with their PIN (second slice below). No names, no PIN, no PIN hash |
| A change is dated | deactivating a person or changing their registers writes the new version in the same transaction; other changes at the till's next contact |
| The till trusts only its centre | signature checked on receipt and before each sale or refund; an answer that fails is ignored as a whole (no acks, offline window not renewed); an older version never replaces a newer one |
| A till refuses people the snapshot does not list | `403 authority_denied`; no snapshot or a changed one: `423 authority_missing`. Nothing is recorded |
| Ingest checks the entry, not its word | version issued to this device, not expired (offline limit after it was replaced), not older than one already used; cashier allowed by that version **and** at the time of the entry; refund approver a different manager/owner; entry time not in the future, not before the version or the previous accepted entry (5 min tolerance) |
| Nothing is lost | a failed check is quarantined with the reason `authority: …`; a retry repeats the check, so such an entry can only be dismissed with a note |

**Setup.** On the centre: `python -m axar_pos.cli authority-public-key`; set the value on each till as
`AXAR_POS_CENTRAL_PUBLIC_KEY` and pass it to `SyncAgent(central_public_key=…)`. Changing `AXAR_POS_SECRET_KEY` on the
centre changes this key too: tills stop syncing (nothing is lost) until they get the new one.

**Consequences to know.** A till that is offline when a person is deactivated keeps letting them sell until its next
contact (at most the offline limit); those entries wait in quarantine. A till clock more than 5 minutes ahead gets its
fresh entries quarantined (a retry later works); one more than 5 minutes behind can have entries refused after a
permission change.

**Not covered.** Whether the person at the till is the named one: see the second slice. A till whose software was replaced can still
backdate an entry as far as its previous accepted one. Posting money that a no longer allowed person took offline
needs an owner decision; today it can only be reviewed and dismissed.

Migration `0047_permission_snapshots`: table with RLS, `SELECT, INSERT` for the application role, and
`device_inbox.entry_at`.

## O2b, second slice: PIN on the till without the centre (#81)

Code: `axar_pos/edge_login.py`; tests: `tests/test_edge_login.py`, `tests_e2e/test_edge_login_ui.py` (two real servers,
the centre really stopped). No schema change.

| Rule | How |
|---|---|
| The centre checks the PIN whenever it answers | the till's node forwards each login (3 s limit). A definite no (wrong PIN, locked, till revoked) is final and removes what the till kept; a proxy page, 5xx or a wrongly signed answer counts as no answer |
| No PIN data is sent to tills | after the centre's yes the till hashes the PIN just typed: Argon2id with its own salt, blind index under its own key. It knows only people who unlocked **this** till online |
| Offline unlock is limited | only inside the offline limit, with an unmoved clock, and only for people the current signed permissions list. Wrong PINs lock the till with the usual backoff, also over a restart |
| A change in OFFICE reaches the till at its next contact (login or sync) | new PIN: the old one stops working offline. Deactivated or lost till grant: the open session ends too |
| The manager's approval PIN works the same way | the manager must have unlocked this till online once before; approvals are checked on the till, also when the centre is up |

**Setup.** On the till's node: `AXAR_POS_CENTRAL_URL` (https only), `AXAR_POS_CENTRAL_PUBLIC_KEY`, and an
`AXAR_POS_SECRET_KEY` of its **own**: the node refuses to start with the centre's key.

**Risks to know.** New PINs have exactly four ASCII digits; existing longer credentials remain usable until reset. Someone who takes both the till's disk and its key can try all of them and learn
the PINs of people who used that till. Then revoke the device and give those people new PINs. With a key that is not on that disk the disk alone
tells nothing: `TILL_ENCRYPTION.md`.
A till that is offline keeps accepting a withdrawn PIN until its next contact, at most the offline limit.

**Not covered yet.** A manager who has no till grant, or has not unlocked this till online, cannot
approve on it.

## O2b, third slice: the till delivers its journal by itself (#81, P2-1)

Code: `axar_pos/edge_sync.py`; tests: `tests/test_edge_sync.py` (real sockets and TLS), `tests_e2e/test_edge_login_ui.py`
(two real servers, the centre stopped and started again). No schema change.

| Rule | How |
|---|---|
| Sales leave the till without anybody signed in | a background thread in the till's node runs `SyncAgent`; a new sale goes out within about 2 s, a failed one with the agent's backoff (2 s … 5 min) |
| The node identifies itself with its device token | `POST /api/v1/sync/push` accepts `X-Device-Token` without a session, only for that device's own journal and only while it is active and bound to a register. Every other route still needs a session, and a bad session is never replaced by the device token |
| Only the centre's own answer counts | it must be JSON for this device with a signed permission snapshot; a Wi-Fi login page, redirect, 5xx or unsigned answer acknowledges nothing and does not renew the offline limit |
| The line is encrypted | https with a trusted certificate; http only to the same machine |
| A till that could never deliver does not start | `AXAR_POS_CENTRAL_URL` on a till without `AXAR_POS_EDGE_DEVICE_TOKEN` is a start-up error: PIN logins would keep renewing the limit while no sale leaves the till |
| A stopped stream is visible | `GET /api/v1/sync/status` has `queue` (`pending`, `oldest_pending_at`, `stopped`, `overdue`); when the centre refused an entry the till shows a red banner. Selling goes on |
| Sales that do not get through are visible | `overdue` = the oldest unsent sale is over 1 h old; the till shows a warning. The offline limit cannot tell this: every PIN login renews it, also when only the sales fail |

**Setup.** On the till's node, besides the second slice's variables: `AXAR_POS_EDGE_DEVICE_TOKEN`, the token this device
got when it was enrolled. It is a secret: keep it out of logs and backups that leave the till.

**Risk to know.** Before, sending needed a person's session as well. Now whoever has the device token can send entries
naming a person the signed permissions allow at that time. The centre's checks of version, person, time and amounts are
unchanged. When a till is lost, revoke the device: its token stops working at once.

**Not covered.** A real till, a slow or lossy network, a certificate behind a company proxy, several processes per
node.

## The till's shift: opening, cash in / out, closing (#252)

Code: `axar_pos/drawer_sync.py`; tests: `tests/test_drawer_sync.py`, `tests_e2e/test_edge_setup_ui.py`,
`tests_e2e/test_edge_login_ui.py`. No schema change. **Update the centre before the tills**: an older centre does not
know the new entries and puts them in the review queue.

Three journal entries, `drawer_open`, `cash_move` and `drawer_close`, are written in the transaction that changes the
till's drawer and travel in the same order as its sales. Later entries name the opening entry.

| Rule | How |
|---|---|
| Nobody opens a drawer at the centre by hand | the till's opening opens it, at the till's own time and with its float |
| One open drawer per register | another open drawer makes the opening wait (`drawer_already_open`); close it, then "Proovi uuesti". If it was opened by hand for this same shift (same float, nothing done in it, no other till's), the opening joins it |
| Who may | signed permissions, as for sales. Cash out and a close with a difference need a manager, or one who approved it and is not the same person |
| The centre does its own sums | expected cash comes from the centre's ledger. If the till expected another sum, the shift's note in OFFICE says both |
| A day with a Z does not change | the entry waits (`day_closed`) |
| A till past its offline limit | opens no new shift; cash in / out and closing still work, because that cash is real |

**A sale of the shift waits for review when the shift is closed.** The shift closes all the same, with the difference
and the note visible. If the sale is accepted later, it goes into the shift open at that time, whose expected cash is
then too high by the same sum; the two differences cancel out. How such money should be booked is the owner's decision.

**A till that is gone never closes its shift** (database lost, machine broken). In OFFICE: accept or dismiss that till's
waiting entries, revoke the device, then Vahetused → "Sulge vahetus siin" with the counted cash and a reason, then
"Proovi uuesti" on the new till's opening. Only a shift that came from a revoked device can be closed there
(`POST /api/v1/admin/drawers/{id}/close`); a working till's shift is counted on the till (409 `shift_has_till`). Order
matters: after the device is revoked its waiting entries can no longer be accepted.

**Not covered.** Until the old shift is closed, sales of the new till go into the old one: day totals are right, but the
two shifts show opposite differences. A shift opened before this version has no opening entry: its sales sync as before, its close waits.

## Setting up a till with a code from OFFICE (#72, #81)

Code: `axar_pos/edge_setup.py`; tests: `tests/test_edge_setup.py`, `tests_e2e/test_edge_setup_ui.py` (two real
servers, the till starts from an empty folder). No schema change.

1. The installer starts the node with `AXAR_POS_CENTRAL_URL`, `AXAR_POS_EDGE_STATE` and `AXAR_POS_DATABASE_URL`
   (a file next to it), bound to 127.0.0.1.
2. OFFICE → devices: make a code for that register. On the till open `/one/` and type it.
3. The till asks for a PIN and is ready. The first PIN of each person needs the centre.

| Rule | How |
|---|---|
| The code is all a person types | the node passes it to the centre and stores in one transaction: company, place, register, VAT rates, products, barcodes, approved prices of this place (also future ones), POS limits, cash rounding, time zone, day start. Ids stay the centre's |
| No more than a sale needs | no people, PIN data, costs, stock, other registers or places. People are learnt at their PIN login |
| A lost answer never uses up a code | the node makes and saves its device token before it asks; the same code with the same token gives the same device again |
| Nothing half done | an answer that is incomplete, of another version or not the centre's leaves the database empty; the same code works again |
| Receipt numbers are not repeated | the till's series starts after the highest number the centre knows for that register: its own sales and the numbers in the journals of that register's tills, also of entries that wait for review or were dismissed. **Not known:** receipts printed before the database was lost that never reached the centre; those numbers can be given out again |
| The number on the paper is the number at the centre | setting up gives a register without a prefix one of its own (`K<id>`, e.g. `K1-000123`), so no two tills print the same number and the count goes on after a lost database. The centre keeps the number and label the till printed, also when an earlier sale still waits. If that number is already used there, the money is recorded with the printed label and R5 names both. A till set up before this gets its prefix with the next catalogue (below) |
| A refund's number names its sale | `K1-000123/T1` is the first refund of receipt `K1-000123`; there is no counter that a lost database could start again. The centre keeps the printed number and the receipt search accepts it. `refund_no` stays the centre's own gap-free count. A sale without a label keeps printing `refund_no` |
| A code for another register is refused as such | a till already bound to a register gets a clear answer for a good code of another one, and that code stays unused. A used, expired or another company's code is only "wrong" |
| A browser that lost its data gets in again | a new code for the same register; the till stays the same device. It needs the centre |
| File lost, database there | refused: the database may hold sales that were not sent. Put the file back |
| Database lost, file there | the till becomes a new device (a new journal under the old one would stop the sync); the old file is kept as `….lost-<time>`. Revoke the old device in OFFICE |

**Risks to know.** Without `AXAR_POS_LOCAL_KEY_FILE` the file holds the till's key and device token in plain text (only the till's own user may read it on
Linux; on Windows this depends on the folder's permissions). The centre's public key is trusted because it comes over
https at set-up. With the key file both the file and the database are encrypted: `TILL_ENCRYPTION.md`.

**Not covered.** Tables, kitchens, recipes and stocked items are not sent, so on such a till a refund cannot put goods
back to stock, only return the money. No installer, no real device tried.

## Changes in OFFICE reach the till by themselves (P1-1d)

Code: `axar_pos/edge_catalog.py`; tests: `tests/test_edge_catalog.py`, `tests_e2e/test_edge_setup_ui.py`. No schema
change. **Update the centre before the tills**: with an older centre a till keeps what it got at set-up.

| Rule | How |
|---|---|
| Nobody has to do anything at the till | the node's thread asks `POST /api/v1/sync/catalog` every 30 s with its device token; the open page reads products and prices again |
| What comes | products, prices of this place (also future ones), barcodes, groups, VAT rates, POS limits, names, receipt prefix and start number. A register without a prefix gets one here too |
| Only the centre can change a price | the set is signed for this till; another till's, a changed or an unsigned one is not used |
| All or nothing | one transaction; if anything in the set is unusable the till keeps the old one and shows a warning. A product missing from the set is a fault, because OFFICE only hides products |
| Selling never waits for it | no line = the till sells by what it has |
| Receipt numbers never go back | the start number only grows |

**Approve a price with a start time a few minutes ahead.** Then every connected till has it before it starts and all
change at the same moment. A price that starts at once reaches a till up to about 30 s later (longer without a line);
sales in between are at the old price (next section).

## A sale at the price before a change

Before: such a sale could never be recorded. "Proovi uuesti" gave the same answer for ever, and dismissing it left the
customer's money unexplained. Code: `sync.older_price`, `sync.accept_older_price`; tests: `tests/test_older_price.py`,
`tests_e2e/test_office_admin.py`. No schema change; only the centre needs the update.

| Rule | How |
|---|---|
| Only the centre's own approved prices count | for each approval in force when the sale was made: what did a till sell at that had not heard of it? The total must match to the cent. Nobody can type an amount |
| A recent change is accepted at once | if it was approved no longer before the sale than the offline limit, the sale goes into its own shift. It has to be at once: a till sends the whole day in one go, its closing included |
| An older change is for a manager | OFFICE → Võrguühenduseta kirjed shows each product with both prices and "Võta vastu" |
| No guessing | if two different sets of prices give the total, it waits as `price_mismatch` |
| Everything else is still checked | device, register, permissions, open drawer, day with a Z, stock, cash rounding |
| It can be found later | log event `sync.older_price_accepted`, the reason `older_price: …` on the entry, and R14 proves the price again from the entry |

**Not covered.** A till that got a new VAT category, a place moved to another price list, or a product hidden meanwhile
still waits for review.

## A late entry goes to its own shift

Before: a retry put the sale in the drawer open at that moment, so the shift it was made in was over and the next one
short by the same money. Code: `sync.own_shift`, `services.add_to_closed_shift`; tests: `tests/test_late_entry_own_shift.py`.
No schema change; only the centre needs the update.

| Rule | How |
|---|---|
| The shift is proved, not guessed | it is the last opening before the entry in the till's own hash-chained journal |
| What was counted never changes | the sale, refund or cash movement changes what was expected, and so the difference; the shift's note says so and `drawer.closed` is sent again with the next version |
| Only a manager changes a closed shift | an entry that arrives for a closed shift waits as `shift_closed`; "Proovi uuesti" or "Võta vastu" adds it. Log event `sync.added_to_closed_shift` |
| A shift in a Z report is final | `shift_final`, also when the entry itself belongs to the next, still open day |
| No more is paid out than the shift held | a refund whose sale still waits is refused until the sale is recorded |

**Not covered.** If the centre has no accepted opening of the shift (it waits itself, or the till is from before shifts
travelled), the entry goes to the register's open drawer as before. How to record money for a day that already has its Z
is a decision for the owner and the accountant.

**Not covered.** Time zone, day start and cash rounding are only taken at set-up. A till configured by hand (without
`AXAR_POS_EDGE_STATE`) is left alone. "Sold out" marks are the till's own.

### Integrated test candidate (#237 + #238)

Revision chain is 0045 → 0046 (supplier invoice claim) → 0047 (permission snapshots).
These are separate draft changes, not merged or deployed. An existing local SQLite
inbox gains the nullable device timestamp and snapshot table within the same
startup transaction as the supplier-note unique index. Existing inbox rows,
including their original payload and status, remain unchanged; missing timestamps
stay unknown rather than being reconstructed.

A database created on the isolated 0047 draft may report the new head without
having the 0046 index. Integrated PostgreSQL startup refuses that drift. Only a
disposable draft database may be recreated. For a database that contains real
history, stop, take a verified backup and plan a reviewed forward repair; do not
downgrade or discard permission history to make the revision marker match.

This integration does not resolve offline PIN identity (added later, see O2b second slice), actual cash disposition
after authority quarantine, key rotation, or real payment terminal operation.

Verified on isolated integration copy of #238 7b856c2 and #237 b4f029c:

- SQLite full pre-cross-test suite: 1078 passed, 59 skipped, 1 known xfail;
  added cross-workflow regression ran separately (passed).
- PostgreSQL 16 target set: 61 passed, 3 SQLite-only/skipped; added cross-workflow
  regression separately (passed). Full PostgreSQL/CI still required.
- Local Chromium: 10 flows (restaurant/bistro, offline banner, late invoice).
- SQLite old-inbox regression failed before adding the column migration and
  passed after. Removing the PostgreSQL index-drift check in a disposable copy
  failed the specific expected-error regression; the unchanged copy passed.
- New end-to-end synthetic cross-workflow regression: both till and centre,
  signed permissions, receipt of 10 units for €10, 2 sold and 1 money-only
  refund, repeated sync, late €20 invoice: 8 units/€16 stock + €4 COGS.
  Duplicate invoice rejected. After staff deactivation a disconnected sale
  reaches quarantine, not inventory or a central sale; R10 remains balanced,
  R13 warns and the overall report is incomplete. Physical cash disposition
  still requires the separate business policy. Test ran on SQLite and PG.

### O3: original stock disposition over the offline stream

A refund now records four fields for every original sale line:
`[original_line_no, quantity, disposition, waste_reason]`. Values come
from the actual persisted refund lines. A new receiver verifies disposition
and reason; it never infers a physical return from a money-only refund.
The old two-field format lacks that decision; it is accepted only for an
original sale line proven non-stock by its immutable consumption plan.
A stocked or unresolved legacy line stays in the review queue. Older
receivers reject the four-field shape rather than applying a reduced
money-only refund. Upgrade/rollout must be reviewed in a staging environment,
central first, and existing offline queues must be reconciled before rollout.
No migration or rewriting of previously recorded events is done.

The refund dialog and server both use the original sale's frozen stock mode.
A later link/unlink or recipe edit cannot change whether these sold items were
sealed stock or prepared food. Unknown old plans or ambiguous movement
references have an explicit money-only choice and require review for any
physical disposition. New references use the reserved extended component range documented in
PURCHASE_COST_EVIDENCE.md. Previously ambiguous references are not rewritten;
their source must be investigated rather than guessed.

The ordered stock consumer verifies the unique direct original movement
against its frozen plan (item, warehouse, quantity and value); a missing or
contradictory original stops that stock event without applying a movement.
Cumulative base cost remains the original amount, and existing late-invoice
shares follow the returned units. A waste disposition records the reason and
does not put the item back. This is not a new independent write-off document
or a policy for cash counted from a quarantined payment.

Synthetic cross-workflow: independent edge and centre databases, receipt
10 units/€10, sale 3, late €20 supplier invoice, later central product changed
to recipe; one sealed unit restocked, one damaged unit marked waste; replay
and review: 8 units/€16 remaining stock, €4 sold COGS, two refund records,
original warehouse and cost. No live payments or actual devices.

### Returned goods at a till that knows no warehouse (#48, #72)

A till set up with a code gets the products (and whether each is a stocked item, a recipe or neither) but no
warehouses, so it cannot freeze a consumption plan. Until now every refund of a stocked product there could only be
"money only": the goods never came back to stock, and the till's own stock consumer stopped at its first stocked sale.

- The sale's journal entry now also says what each line was when it was sold: `"stock": ["item", "recipe", "none"]`,
  in line order (`services.entry_stock_modes`). Only a till without a warehouse writes it. The refund dialog and the
  till's own check read it (`journal.till_stock_modes`), so a later change in OFFICE does not change an old sale.
- It is a note for the till only. The centre still fixes its own plan when the sale arrives and checks the
  disposition against that plan. Stock moves at the centre only; the till's consumer skips such sales and refunds.
- If the sale took nothing from stock at the centre (OFFICE unlinked the product before the sale arrived), nothing can
  come back: the refund is recorded as money only, and the log says so (`sync.refund_without_stock`).
- A sale made before this update has no note and stays "money only".

**Money only, by a manager.** When the centre's plan disagrees in another way (the product became a recipe before the
sale arrived, or the place has no sales warehouse), or an old till did not say what became of the goods, the refund
waits in the review queue and retry can never solve it. OFFICE then names the goods and offers "Võta vastu ainult
rahana" (`sync.accept_money_only`, `POST /api/v1/sync/quarantine/{id}/accept-money-only`):

| Rule | How |
|---|---|
| Only what cannot move is left out | decided from the centre's own fixed plan of the sale; other lines of the refund move as the till said. A refund that waits for another reason has no such button and the endpoint answers 409 |
| Nobody types an amount | totals, cash, device, permissions, shift and Z are checked as in any retry |
| It stays visible | log event `sync.refund_money_only` with the person and what the till said; the received entry is unchanged |
| Stock is not guessed | nothing moves for these goods; the screen asks for a count (Ladu → Inventuur) |

**Not covered.** A product linked to stock in OFFICE after the till's last catalogue refresh is still refunded as money only.

Code: `services.py`, `journal.py`, `inventory.py`, `sync.py`; tests: `tests/test_till_refund_stock.py`,
`tests/test_refund_money_only.py`, `tests_e2e/test_edge_setup_ui.py`. No migration. Centre and tills can be updated in either order.

## Bills: card and split payments

Code: `payments.py` (`record_till_bill`), `sync.py` (`_record_bill`); tests: `tests/test_till_bills.py`,
`tests_e2e/test_edge_setup_ui.py`. No migration. **Update the centre before the tills**: an older centre puts every bill
in the review queue, as before. After the centre is updated such entries can be retried only if a new till wrote them.

On a till every card or split payment is a bill, also at the counter (a hidden table). The bill's entry now also says
how it was paid: each payment with its id, amount, rounding, change, person, time and the shift that took its cash.

| Rule | How |
|---|---|
| One bill, one receipt, its own payments | bill, payments, receipt, stock plan and events are written in one transaction, once per entry; a payment id the centre already has makes the entry wait (`bill_duplicate`) |
| The payments make up the bill exactly | sum = the centre's own total; cash rounding, change and the cash part are worked out again; anything else waits |
| Only cash goes in the drawer | each cash payment into the shift that took it. If that shift is already closed at the centre, the bill waits and a manager's retry adds the cash to it; a shift in a Z never changes |
| The card is not charged again | the centre keeps the till's payment id and the terminal's reference and asks the terminal nothing |
| Same table | a bill of a real table is recorded at the table with that code; without one, at the register's hidden table |

**Still waits for a person:** a bill with a bank transfer (`bill_transfer`; the invoice number and reference would have to
come from the centre), with a discount written by a till of an older version (`bill_discount`), or any bill of a till from
before bills were described (`bill_not_described`).

### Discounts on a bill

The entry names for each discounted line the percentage, the cents taken off, the reason, who gave it and who approved it.
Tests: `tests/test_till_bill_discounts.py`, `tests_e2e/test_edge_setup_ui.py`. No migration; update the centre first.

| Rule | How |
|---|---|
| The centre works the discount out itself | same half-up rule; percentage and cents must fit on every line, not only in the total. Otherwise the bill waits (`price_mismatch`) |
| Above the limit a manager stands behind it | one and the same person must be a manager here both in the till's permission version and in the one in force when the bill was paid (the same holds for cash taken out and a drawer difference); that person is written down. Otherwise the bill waits (`discount_approval`) |
| The guest has already paid, so there is a way out | OFFICE shows the lines and "Kinnita soodustus ja võta müük vastu" (`POST /api/v1/sync/quarantine/{id}/accept-discounts`). That manager becomes the approver; log event `sync.discount_accepted`, in several rows when more than 30 lines were approved, so none is cut off. A plain retry approves nothing |
| The approval holds only for what was shown | the list gives a `proof` of the entry, the limit and the lines, and the button sends it back. If the limit or the set of lines has changed, also while the bill is being recorded, nothing is approved (`discounts_changed`) and OFFICE shows the new list |
| The longest bill a till may make is received | an entry may be 150 000 characters (was 20 000: about 90 discounted lines were refused, and a refused entry blocks every later one of that till) |
| With an older price | one button accepts both, and only when both were shown |

The limit is the centre's limit at the time of receiving, so a bill made before OFFICE lowered the limit may wait too.

**Not covered.** A till set up by a code gets no tables, and only a table's bill has the discount button: there no discount can
be given on the screen yet.

**Risk to know.** That a card payment succeeded is the till's word; only comparing with the card provider's own report
proves it, and there is no real provider yet (the terminal is simulated).

## Refunds to a card

Code: `card_refunds.py` (`for_entry`, `till_attempt`), `sync.py` (`_refund_card`, `_check_card`); tests:
`tests/test_till_card_refund.py`. No migration. **Update the centre before the tills**, as for bills.

Before: the refund's entry did not say that the money went to a card, and the centre tried to pay it out in cash. Every
such refund waited and no retry helped, so the centre's revenue and VAT stayed too high. The entry now names the card
payment, the amount, and the terminal's attempt and reference.

| Rule | How |
|---|---|
| The card is not refunded again | the centre writes the till's attempt as finished and asks the terminal nothing; the same attempt is taken once (`card_refund_duplicate`) |
| Back to the charge it came from | the payment must be the sale's one card payment, otherwise `card_refund_mismatch` |
| Card first, the rest in cash | the centre works the split out again; a refund that arrives before an earlier waiting one waits as well |
| Only cash leaves the drawer | a card refund changes no drawer sum or refund count, also in a shift already closed |
| Two refunds at the same time | while the centre itself is sending money of the sale to the card, the till's refund waits (`card_refund_open`) |

**Still waits for a person:** a refund from a till of an older version (`card_refund_not_described`), and of a sale with
several card payments (a till refuses that refund itself). That the terminal paid the money back is the till's word, as
for card payments.

## One sale, one place to refund it

Code: `services.refund_till`; tests: `tests/test_refund_at_its_till.py`, `tests_e2e/test_edge_setup_ui.py`. No migration.

Before: a sale made on a till with its own database could be refunded there and, through the centre, at another till.
Neither asked the other, so the customer was paid twice (5,00 sold, 10,00 paid out), also while the network was up.
The till's entry then waited as `over_refund`, after the money was gone.

| Rule | How |
|---|---|
| The till that made the sale refunds it | the centre answers `refund_at_its_till` (409) and writes nothing; the other till names the right one before a line or a PIN is asked |
| The till is lost, broken or replaced | office revokes its device; from then on the centre refunds the sale, and only what is not already refunded |
| Sales made directly at the centre | unchanged |

**Limits:** a revoked till that cannot reach the centre does not know it (next section). A card sale made on a till is declined at the centre by the SIMULATED terminal, which
does not know another node's charge; how a real provider answers is not checked.

## A revoked till stops

Code: `offline.record_revoked`, `sync_agent._revoked`, `auth.TillRevoked`; tests: `tests/test_revoked_till_stops.py`,
`tests_e2e/test_edge_setup_ui.py`. No migration (`edge_sync_state.offline_limit_hours` = -1 means revoked).

Before: the centre answered a revoked till only with a general 401. The till took it for a failed connection, so a
signed-in cashier went on selling and refunding up to the offline limit (72 hours), and the centre took none of it.

| Rule | How |
|---|---|
| It stops when the centre says so | with something to send at the next attempt, otherwise at the check-in every 5 minutes; also after a restart |
| What stops | new sales, bill payments, refunds, opening a shift, signing in |
| What goes on | reading, counting and closing the open drawer |
| Unsent entries | stay on the till; the banner says how many. The centre does not take them any more |
| Nothing else stops a till | a proxy's 401, a sign-in page, a centre that does not know the till |

**Limits:** a till without a connection works on until its offline limit, as before. Update the centre and the tills in
either order; both are needed for the rule to work.

### Integrated authentication control (I04, F32–F33)

Online invalid PIN decisions count against the same durable device counter as
offline failures. A central 429 persists locally with the maximum central
backoff (one hour) because the reply has no remaining-duration evidence.
A verified later central success can clear the lock sooner. Network loss or
restart alone cannot clear it. This is intentionally conservative; real TLS,
credential storage on the physical till, and actual edge installation remain
unverified. No financial or historical ledger data changes.

Owner policy 22.12.2026: every new or reset till/manager PIN has exactly four
ASCII digits, including leading zero if nontrivial. Both generation paths
retain random selection, uniqueness per tenant and rejection of trivial PINs.
Existing longer credentials remain usable until deliberately renewed; no bulk
reset or silent account lockout. Office password/TOTP is unchanged.
