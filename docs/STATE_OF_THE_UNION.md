# AXAR ONE — STATE OF THE UNION (Etapp 0, evidence register R1)
**Snapshot:** 2026-12-28 (Tallinn/UTC date); AION read-only GitHub evidence audit, Master Plan v1.1 + DeepSeek critique.
**State:** DRAFT / PARTIAL. Etapp 0 is NOT accepted, no production or main merge authorized. This is a working repository artifact, not a substitute for independent review. Historical run results are scoped to exact commits, not live systems.

Canonical repo-wide documentation path chosen here: `docs/STATE_OF_THE_UNION.md`, alongside `docs/AXAR_ONE_SYSTEM_INVENTORY.md` and `docs/INTEGRATION_MATRIX.md`. This expands rather than silently supersedes those historical documents. Coordination #60, #212, #402, #33.
Source mandate: [v1.0](https://github.com/Erkki144/axar-network/issues/60#issuecomment-8137899284), [v1.1](https://github.com/Erkki144/axar-network/issues/60#issuecomment-8138022147).

## Executive decision
**Stop the addition of broad new independent feature branches until the integration graph and required gates are reviewed.** Safe isolated fixes, evidence gathering and existing draft completion may continue only within assigned scope. Keep #391 and other failed-candidate integrations blocked. Do not blanket-disable functionality or change tests to manufacture a green build. #382 is a useful exact regression reference, NOT the latest full integrated tree and not deployable by this evidence alone. Main differs substantially. No real data, real payment or release work without explicit owner approval.

### Exact snapshot
- main resolved via GitHub compare: `b8f4e71ab301fd1eb8a262642e76738cb61ed381`. Comparing main to #382: `diverged`, 480 ahead / 3 behind, merge base `cabb04d437e03a20aba2db4bbded89c4c6fd15fa`. The website/main commits and POS candidate remain distinct; release impact must be examined.
- #248 working integration head: `f3560caf5f43355594d815f53e02930edc43a1f6`, POS CI failed (PG lane).
- #382 evidence anchor: `ebebbe53361afc275bcecfa03360e1e23e5e3762`; #382 draft reports `mergeable=false`. Main not touched.
- #400 Claude stack head: `47228d547c6a119162c7b9b1c7cdda17134ba15f`; newer POS CI **failed**, although three specific no-internet tests passed.
- #391 PEOPLE stack head: `6d9fdc91d34d13fbef02b22ba1f7248e561cf8c7`; POS CI **failed**.
- Search returned 100 newest open PRs plus 14 PRs in <= Dec 7 query, deduplicated to **110** discovered open PR records. Metadata index below. Not proof of exhaustive branch/PR inventory: search capped at 100; exact per-PR head, changed files, state and dependency/CI inspected for selected critical set; remaining rows and local-only work pending. No claim that all branches were audited.
- In this work no tests were re-executed locally, no physical hardware or live partner integration was tested. Exact GitHub logs were read independently of author assertions; no full security assessment or human UX audit performed.

## 0a — legacy document revalidation
| Prior claim/source | Current validation or correction, at #382 unless stated | Status |
|---|---|---|
| `docs/AXAR_ONE_SYSTEM_INVENTORY.md` and `docs/INTEGRATION_MATRIX.md`, 26 Nov, main 1b7a3af | Valid historical inventory only; new POS, stock, menu, people and AI code is present in candidate #382. It is not a current release map. | MUST RECONCILE each row |
| Inventory C01–C03 POS/receipt/refund and stock C13–C14 | Browser bistro-day test passed at #382, actual automated cash + simulated card, refund, inventory and shift close. Real receipt hardware/legal review is not proven. | verified slice only |
| Inventory C11 tenant isolation | PG log names four explicit RLS/append-only test passes; tests create two tenants and scope reads/writes. New modules/locations/AI/export/search coverage must be rechecked. | partial, strong baseline |
| Inventory C23 backup & restore | Six individually named PostgreSQL tests actually passed, including full restore and continued sales, not just archive creation. See below. | verified synthetic restore; field RPO/RTO pending |
| Integration matrix said menu publication MISSING | #382 contains menu publication, acknowledgments, rebase lineage and 0086 join. #341 exact head is an **ancestor** of #382 (verified compare); the old #382 PR description about pending #341 conflicts is stale for ancestry, not proof all semantics are preserved. Recheck actual UI/menu behavior. | prior missing claim obsolete for candidate; release pending |
| Integration matrix/accounting R8 | Actual bistro-day test explicitly expects R8.books_export not OK. No external delivery/ACK proof here. | BLOCKED for real delivery |
| `products/axar-pos/docs/ROADMAP_ONE.md`, 24 Dec audit e2bee28 | Historical missing printer/terminal/legal receipt/install claims are not current proof; no physical hardware evidence was found in the reviewed new PRs. | revalidate per item |
| Surnud kood | No call-graph/reachability proof gathered. #381 legacy isolation discovered, not inspected; never infer code is dead from age or unused-looking naming. | PENDING |

0a acceptance: complete every old inventory/matrix/roadmap row (old claim, exact new file/test/SHA, confirmed/stale/unknown and reason). The table above is a first targeted revalidation, not complete.

## 0b — critical PR inventory and module readiness
All SHAs from fetched PR metadata, not abbreviated guesses. Base SHA is the PR snapshot metadata, not necessarily the current base tip. Workflow status retrieved by exact head; actual CI PR logs often check out a synthetic merge commit, see jobs. No green SHA grants release eligibility.

| PR | Head branch | Exact head | Reported base | PR state | axar-pos workflow |
|---|---|---|---|---|---|
| [#248](https://github.com/Erkki144/axar-network/pull/248) | `prime/offline-pin-integrated-20261222` | `f3560caf5f43355594d815f53e02930edc43a1f6` | `prime/cash-count-closure-proof-20261222` @ `1133420ccbf7` | draft / mergeable to stated base | failure [52206969102](https://github.com/Erkki144/axar-network/actions/runs/52206969102) |
| [#341](https://github.com/Erkki144/axar-network/pull/341) | `prime/menu-source-rebase-20261226` | `26548f5941ebe670847926d884955af3e7f30083` | `prime/menu-reuse-20261226` @ `92faa0ebede2` | draft / mergeable to stated base | not refreshed |
| [#350](https://github.com/Erkki144/axar-network/pull/350) | `prime/f107-history-proof-20261226` | `a7745518462f344266abeaaf7206db1f4144bf97` | `prime/offline-pin-integrated-20261222` @ `ba161d66dbbe` | draft / mergeable to stated base | not refreshed |
| [#379](https://github.com/Erkki144/axar-network/pull/379) | `claude/margin-guard` | `09d5e56bee0cdd5651f9730ad31b5c41b0534517` | `prime/offline-pin-integrated-20261222` @ `ffcfa5d2e5ee` | merged test history / not mergeable / merged | not refreshed |
| [#380](https://github.com/Erkki144/axar-network/pull/380) | `prime/intelligence-r13-acceptance-20261228` | `fa4907271196d9cc870efaeff5db32e26700f859` | `prime/people-day-cost-clean-20261227` @ `cdd8b35f8b30` | draft / mergeable to stated base | not refreshed |
| [#382](https://github.com/Erkki144/axar-network/pull/382) | `prime/holistic-acceptance-20261228` | `ebebbe53361afc275bcecfa03360e1e23e5e3762` | `prime/offline-pin-integrated-20261222` @ `6de4e4f50e7c` | draft / not mergeable / merged | success [52204748522](https://github.com/Erkki144/axar-network/actions/runs/52204748522) |
| [#383](https://github.com/Erkki144/axar-network/pull/383) | `prime/opening-stock-20261228` | `ba0dc88b7e6decf14f378a838024d12892040076` | `prime/holistic-acceptance-20261228` @ `498cc3975023` | draft / mergeable to stated base | not refreshed |
| [#385](https://github.com/Erkki144/axar-network/pull/385) | `prime/people-contract-prep-20261228` | `465f0d0eef4eba826e83f8c71b6a31734ec59a79` | `prime/holistic-acceptance-20261228` @ `ebebbe53361a` | draft / mergeable to stated base | not refreshed |
| [#386](https://github.com/Erkki144/axar-network/pull/386) | `prime/people-clock-team-20261228` | `e097ba3cdd6185c9e7af96376df1e0d093bb8ccd` | `prime/holistic-acceptance-20261228` @ `ebebbe53361a` | draft / mergeable to stated base | not refreshed |
| [#387](https://github.com/Erkki144/axar-network/pull/387) | `prime/people-opening-integrated-20261228` | `fdd9f22a0b0d4d612a5286a370942852b45212ad` | `prime/holistic-acceptance-20261228` @ `ebebbe53361a` | draft / mergeable to stated base | failure [52207273317](https://github.com/Erkki144/axar-network/actions/runs/52207273317) |
| [#388](https://github.com/Erkki144/axar-network/pull/388) | `claude/nice-cray-ols7p2` | `51b1c559141d4ca6d93491472cd988b7439880ab` | `prime/offline-pin-integrated-20261222` @ `f3560caf5f43` | draft / mergeable to stated base | not refreshed |
| [#389](https://github.com/Erkki144/axar-network/pull/389) | `prime/people-access-20261228` | `291db8b84ebd013ef6e55ee14b2554b3652526c3` | `prime/people-opening-integrated-20261228` @ `fdd9f22a0b0d` | draft / mergeable to stated base | not refreshed |
| [#390](https://github.com/Erkki144/axar-network/pull/390) | `prime/people-time-rights-20261228` | `37a127f0805cf4ad484d90e701ea44097f8ca846` | `prime/people-access-20261228` @ `291db8b84ebd` | draft / mergeable to stated base | not refreshed |
| [#391](https://github.com/Erkki144/axar-network/pull/391) | `prime/people-access-templates-20261228` | `6d9fdc91d34d13fbef02b22ba1f7248e561cf8c7` | `prime/people-time-rights-20261228` @ `37a127f0805c` | draft / mergeable to stated base | failure [52210209664](https://github.com/Erkki144/axar-network/actions/runs/52210209664) |
| [#393](https://github.com/Erkki144/axar-network/pull/393) | `claude/honest-cost` | `c77fdae208087ee04f3c6540148888769cf16518` | `prime/offline-pin-integrated-20261222` @ `f3560caf5f43` | draft / mergeable to stated base | success [52212208085](https://github.com/Erkki144/axar-network/actions/runs/52212208085) |
| [#394](https://github.com/Erkki144/axar-network/pull/394) | `claude/easy-count` | `fd61a9360ad351d054a6f21ac5b37de0ccf139c7` | `prime/offline-pin-integrated-20261222` @ `f3560caf5f43` | draft / mergeable to stated base | success [52212210598](https://github.com/Erkki144/axar-network/actions/runs/52212210598) |
| [#395](https://github.com/Erkki144/axar-network/pull/395) | `claude/tight-office` | `e580011e34f8093654139dd8c0474bcfc5afb239` | `prime/offline-pin-integrated-20261222` @ `f3560caf5f43` | draft / mergeable to stated base | failure [52212211310](https://github.com/Erkki144/axar-network/actions/runs/52212211310) |
| [#396](https://github.com/Erkki144/axar-network/pull/396) | `claude/groups` | `b0db8ec623db884ac0dbe52565bb50c68bcb7126` | `prime/offline-pin-integrated-20261222` @ `f3560caf5f43` | draft / mergeable to stated base | failure [52212215530](https://github.com/Erkki144/axar-network/actions/runs/52212215530) |
| [#397](https://github.com/Erkki144/axar-network/pull/397) | `claude/place-prices` | `0f8e6b7835d05c16064b2ee2e80ac000c0a0e822` | `prime/offline-pin-integrated-20261222` @ `f3560caf5f43` | draft / mergeable to stated base | failure [52212411056](https://github.com/Erkki144/axar-network/actions/runs/52212411056) |
| [#400](https://github.com/Erkki144/axar-network/pull/400) | `claude/move-many` | `47228d547c6a119162c7b9b1c7cdda17134ba15f` | `prime/offline-pin-integrated-20261222` @ `f3560caf5f43` | draft / mergeable to stated base | failure [52212656065](https://github.com/Erkki144/axar-network/actions/runs/52212656065) |
| [#401](https://github.com/Erkki144/axar-network/pull/401) | `claude/place-manager-price` | `7c3f90e9c810ec56babcc33286a08bce80edacdd` | `prime/offline-pin-integrated-20261222` @ `f3560caf5f43` | draft / mergeable to stated base | in_progress [52212658079](https://github.com/Erkki144/axar-network/actions/runs/52212658079) |

| Functional domain | Proven at selected evidence anchor / draft | Remaining work / acceptance gap |
|---|---|---|
| POS / KITCHEN | #382 browser sale-to-kitchen, split and recoverable simulated payments, refund, closing, cross-device bill consistency | real terminal / payment outcome, printer, fiscal/receipt review, current integrated head |
| STOCK / PRODUCTS | #382 bistro day through receiving/production/stock movement; sale and inventory rules below. #394 inventory draft; #400 transfers draft | reconcile latest inventory/transfer/pricing migrations and browser failures, detailed physical count |
| MENU | #341 in #382 ancestry; menu files/migrations present, actual menu publish proof must be mapped | #396 grouping and #397 place offers/prices stack diverged; preserve correct sale snapshot |
| OFFICE / UX | #382 baseline office tests pass; #393 CSS constraint test exists, #393 all 5 workflows green; #395/396/397/400 POS failures | fix UX regressions, human task/keyboard audit and accessibility, PEOPLE/SAFE coherent shell |
| PEOPLE | #382 older cost/portal UI tests pass; #387 contracts/clock/opening-stock joined but red; #391 rights template descendant red | #387/#391 error review and role-scoped end-to-end including newest views, real user validation |
| SAFE | Issue #33/#402 requirements, reported local WIP not independently verified at this snapshot | private signed-source upload lifecycle, draft form approval, actual observations and full trace/permission tests; no fabricated completion |
| FINANCE / CONTROL | #382 bistro-day reconciliations, daily profit test code, R8 books export exception | true external test exchange + ACK/error; no claim legal payroll/tax certification |
| AI | #382 gateway/read-workflow and permission tests present; provider off by default, verified code paths read existing data | complete ACL/search and SAFE no-fabrication rule coverage on final tree; no actual paid provider calls |
| CONNECT / operations | #382 synthetic restore passed; #400 local offline named tests pass but whole candidate red | physical devices, recovery/failures/network rejoin full scenarios, throughput/RPO/RTO, pilot owner approval |

0b acceptance: all relevant branches (including local-only work when authors resume), all active PRs exact SHA/base, route/entity/permissions/tests, conflict and dead-code candidates backed by evidence, operations and device status. Remaining records explicitly pending at end of file.

## 0c — actual Git ancestry (not inferred from PR titles)
GitHub compare exact endpoints; "ahead" with behind=0 proves ancestor history, not that every semantic change survived conflict resolution. "Diverged" means **do not treat either tip as a superset**.

| Base PR SHA → Head PR SHA | Compare status | Ahead | Behind | Exact merge base |
|---|---|---:|---:|---|
| 248→382 | diverged | 22 | 12 | `6de4e4f50e7c4cf671dea2d9262cfe0eea883f45` |
| 350→382 | ahead | 64 | 0 | `a7745518462f344266abeaaf7206db1f4144bf97` |
| 380→382 | ahead | 58 | 0 | `fa4907271196d9cc870efaeff5db32e26700f859` |
| 341→382 | ahead | 217 | 0 | `26548f5941ebe670847926d884955af3e7f30083` |
| 383→387 | ahead | 5 | 0 | `ba0dc88b7e6decf14f378a838024d12892040076` |
| 385→387 | ahead | 3 | 0 | `465f0d0eef4eba826e83f8c71b6a31734ec59a79` |
| 386→387 | ahead | 4 | 0 | `e097ba3cdd6185c9e7af96376df1e0d093bb8ccd` |
| 387→389 | ahead | 1 | 0 | `fdd9f22a0b0d4d612a5286a370942852b45212ad` |
| 389→390 | ahead | 1 | 0 | `291db8b84ebd013ef6e55ee14b2554b3652526c3` |
| 390→391 | ahead | 1 | 0 | `37a127f0805cf4ad484d90e701ea44097f8ca846` |
| 248→393 | ahead | 12 | 0 | `f3560caf5f43355594d815f53e02930edc43a1f6` |
| 393→394 | ahead | 6 | 0 | `c77fdae208087ee04f3c6540148888769cf16518` |
| 394→395 | ahead | 11 | 0 | `fd61a9360ad351d054a6f21ac5b37de0ccf139c7` |
| 395→396 | ahead | 5 | 0 | `e580011e34f8093654139dd8c0474bcfc5afb239` |
| 396→397 | ahead | 7 | 0 | `b0db8ec623db884ac0dbe52565bb50c68bcb7126` |
| 397→400 | ahead | 3 | 0 | `0f8e6b7835d05c16064b2ee2e80ac000c0a0e822` |
| 400→401 | ahead | 5 | 0 | `47228d547c6a119162c7b9b1c7cdda17134ba15f` |
| 382→400 | diverged | 56 | 22 | `6de4e4f50e7c4cf671dea2d9262cfe0eea883f45` |
| 391→400 | diverged | 56 | 30 | `6de4e4f50e7c4cf671dea2d9262cfe0eea883f45` |
| 388→382 | diverged | 22 | 1 | `6de4e4f50e7c4cf671dea2d9262cfe0eea883f45` |

```mermaid
flowchart TD
    G["Common history 6de4e4f"] --> W["#248 evolving working branch (red)"]
    G --> R["#382 R4 exact candidate (green)"]
    A["#350 sale-time proof"] --> R
    B["#380 intelligence"] --> R
    M["#341 menu rebase"] --> R
    R --> P["#387 combined PEOPLE + opening stock (red)"]
    K["#383 / #385 / #386 exact ancestors"] --> P
    P --> P9["#389"]
    P9 --> P10["#390"]
    P10 --> P11["#391 rights templates (red)"]
    W --> C1["#393 shared look/cost (green)"]
    C1 --> C2["#394 count (green)"]
    C2 --> C3["#395 compact Office (red)"]
    C3 --> C4["#396 groups (red)"]
    C4 --> C5["#397 prices (red)"]
    C5 --> C6["#400 multi-move/offline (red)"]
    C6 --> C7["#401 manager price proposal (in progress)"]
    R -. "diverged with #400; integration design/review required" .-> C6
```

#382 and current #248 diverged (22 ahead / 12 behind, common 6de4e4f); #382 and #400 diverged (56 commits on #400 side, 22 on #382 side). #391 and #400 also diverged (56 vs 30). #388 is not in #382 ancestry. #341 IS in #382 ancestry: correct the previous characterization of #341 as wholly separate. Still validate #382's menu migration and runtime semantics; don't merge #341 twice. #387 contains #383/#385/#386 exact heads and #391 sits on #389→#390→#387. Claude's #393→#394→#395→#396→#397→#400→#401 actual ancestry confirmed. Diagrams compress full history and do not assert direct parents except where confirmed by PR bases.

### Deterministic next integration sequence (proposal pending PRIME/AION technical gate)
1. Finish 0a–0d, compare final heads again, align authoritative source and owner role; freeze broad changes. Review current #248 PG failure, #382 mergeability and 0086/menu semantics; keep #382 immutable regression anchor.
2. Diagnose #248 failed PG lane and #387/#391 failures; separate code defects vs stale assertions. Produce targeted reproductions and reviewed fixes on their own base; no merge to main. #391 blocked until all relevant errors fixed and full CI passes for exact revised tree.
3. Reconcile Claude's incremental #393/#394 functionality first; then #395/#396/#397/#400. Preserve already-proven changes, not repeated blind merges. #400 all three offline tests PASS individually but overall browser red; fix the three specific residual failures. Check #401 policy only after predecessor stable.
4. Draft one throwaway integration candidate based on chosen verified lineage with exact fixes from both families, reconcile latest #248 changes and 0087/0096 vs 0088–0095 migration graph. Compare all changed contracts and preserve historical data. Do **not** choose a literal merge order until base and semantics reviewed. Require upgrade from each relevant populated predecessor, fresh install, safe rollback/restore strategy and exact CI, not a green subset.
5. Apply rule matrix, cross-module guard tests, full synthetic day/month, human UX and physical rehearsal gates. Real terminal payments, real work shift, external live accounting data and release remain separately owner-authorized.

0c acceptance: exact dependency edges for all relevant active PRs, intended integration base, conflict resolutions, migration DAG and independent sign-off. This targeted graph is a useful start, not complete.

## 0d — business rule traceability matrix, Master Plan sections 5–12 (initial sample)
Evidence types: **LOG-PASS** = named result observed in exact #382 CI or indicated other PR; **CODE+SUITE** = test body/name checked and whole relevant suite passed, named test result not separately observed; **PARTIAL** = scope limited/not full rule; **GAP** = not yet verified (not automatically absent). Explicitly no assumption test coverage is sufficient merely because an HTTP write-route returns 2xx. #382 POS run [52204748522](https://github.com/Erkki144/axar-network/actions/runs/52204748522); [PG job](https://github.com/Erkki144/axar-network/actions/runs/52204748522/job/161434626551), [browser job](https://github.com/Erkki144/axar-network/actions/runs/52204748522/job/161434626569).
Paths are under `products/axar-pos/tests` or `tests_e2e`.

| Rule / invariant | Specific evidence | Status / missing check |
|---|---|---|
| 5 PIN, open/close shift, cash and synthetic card | tests_e2e/test_bistro_day_ui.py::test_a_bistro_day_from_packs_to_books; test_cashier_ui.py::test_close_drawer_requires_confirmation_and_shows_variance | LOG-PASS; whole physical shift still pending |
| 5 split/tender/decline/lost response/partially paid bill | tests_e2e/test_bill_payments_ui.py::test_85_euro_bill_split_three_ways, ::test_partially_paid_bill_is_marked_and_continued, ::test_declined_card_and_lost_card_answer_reconciled, ::test_lost_tender_answer_recovers_once_after_reload | LOG-PASS mock provider; physical provider/terminal and complete all combinations pending |
| 5 no duplicate sale/payment | tests/test_postgres.py::test_same_idempotency_key_in_parallel_creates_one_sale; tests_e2e/test_cross_device_orders.py::test_two_devices_pay_same_bill_only_one_sale; test_crash_recovery_round2.py::test_simultaneous_payment_of_same_table_from_two_tabs | LOG-PASS for tested scopes; physical settlement and provider retry pending |
| 5 kitchen consistency / tickets | tests_e2e/test_cross_device_orders.py::test_kitchen_ticket_from_waiter_device_appears_in_kitchen_device, ::test_lost_kitchen_answer_retry_does_not_duplicate_ticket, ::test_stale_device_cannot_overwrite_and_is_told | LOG-PASS baseline; split/void/modifier and failure combinations on final candidate pending |
| 5 discounts, returns & rounding | tests_e2e/test_discount_ui.py::test_staff_discount_on_a_line_is_charged_and_printed, test_card_refund_ui.py::test_card_sale_refunds_to_the_card_and_the_drawer_keeps_its_cash; tests/test_refunds.py::test_refund_rounding_for_odd_amounts, ::test_over_refund_rejected_and_nothing_written; test_sales.py::test_cash_sale_server_computes_totals_vat_rounding_and_change | LOG-PASS named browser / CODE+SUITE rounding; legal rules and physical print/payment pending |
| 5 WAN outage / service restart | #400 tests_e2e/test_venue_without_internet.py three named LOG-PASS, [job](https://github.com/Erkki144/axar-network/actions/runs/52212656065/job/161460743948) | PARTIAL green slice on red draft. It simulates local server and browser routing, not all true outage types. Printer fault, payment terminal and WAN rejoin matrix required |
| 6 draft does not move stock | tests/test_inventory.py::test_supplier_document_movements_draft_and_scope creates draft and asserts empty stock-entry list plus other tenant denied | CODE+SUITE; add explicit ledger balance before/after for every draft type, not just entry list |
| 6 receiving/production/recipe/sale/rounding | tests_e2e/test_bistro_day_ui.py PASSED with explicit values; test_inventory.py::test_owner_acceptance_receive_recipe_sell_margin, ::test_batch_production_then_sale_never_double_deducts, ::test_cost_rounding_never_leaves_residue | LOG-PASS + CODE+SUITE; exact version proofs and new input scenarios revalidate |
| 6 no duplicate stock movement/return and late cost | tests/test_inventory.py::test_duplicate_document_and_double_post_are_refused, ::test_a_return_note_is_kept_and_the_same_return_twice_moves_stock_once, ::test_concurrent_sales_and_workers_consume_exactly, ::test_cheaper_late_invoice_after_a_partial_sale_and_a_top_up | CODE+SUITE; trace every later correction and warehouse isolation |
| 6 inventory during active sale | bistro day LOG-PASS; #394 test_stocktake.py::test_goods_sold_before_their_shelf_is_counted_are_not_missing; #394 suite green | PARTIAL, #394 exact incremental candidate; full time/order/posting/concurrency on joined tree required |
| 6 immutable historical sale/cost and unknown cost | test_sales.py::test_price_change_does_not_alter_past_sale; #350 ancestor, #393 unknown cost PR, #388 not ancestor | PARTIAL; exact test assertions for sale-time recipe/price/unknown cost in joined tree pending |
| 6 transfers/opening/writeoffs | bistro day confirms writeoff/stocktake. #387 opening and #400 transfer drafts red | PARTIAL; all-or-nothing multi-line, stock cost equivalence, replay and distinct warehouse evidence pending |
| 7 PEOPLE plan/time/cost | #382 browser test_people_costs_ui.py::test_people_work_two_places_rates_and_cost_result, ::test_people_roster_ten_outlets_twenty_workers_filter_preserves_conflicts | LOG-PASS baseline; #387/#391 later clock/contract/rights fail CI; payroll legal approval not inferred |
| 7 employee self/authority contracts | #387 and #391 draft statements, test_people_auth.py::test_owner_only_payroll_permissions baseline CODE+SUITE | PARTIAL; actor/employee/manager scoping on final contract and access templates, revocation |
| 8 SAFE private plan, approved version, generated blank draft, observed check, correction | #33/#402 requirements; remote implementation/test evidence not verified here | GAP/BLOCKER. Require source version proof + no fabricated observations/signatures; scope audit across PEOPLE/SAFE/STOCK |
| 9 financial source totals | bistro day LOG-PASS (37.30 sales, 2.50 refunds, 34.80 net, 27.30 net cash, 3.84 COGS); test_e2e_chain_reconciliation.py::test_one_business_day_reconciles_across_every_register; test_prime_complete_site_day.py code expected 39.51/29.51 immutable closes | LOG-PASS / CODE+SUITE; named profit test not isolated in logs |
| 9 accounting ACK/export failure | bistro day explicitly expects unresolved R8.books_export | GAP external delivery. Require one allowed provider sandbox with accepted/rejected/duplicate/timeout + ACK reconciliation; real data separately authorized |
| 11 authorized AI numeric query and limits | test_ai_gateway.py::test_owner_only_read_matches_recorded_sales_and_missing_costs, ::test_permission_rechecked_even_if_a_form_answer_exists; test_ai_read_workflow.py::test_ai_local_reads_real_restaurant_stock_profit_and_staffing | CODE+SUITE; do not assume semantic search/AI permissions, prompt isolation or SAFE no-fabrication universally covered |
| 12 tenant isolation and server-side enforcement | test_postgres.py::test_app_role_is_not_owner_and_cannot_bypass_rls, ::test_rls_hides_other_tenants_rows_even_without_where, ::test_rls_rejects_writing_rows_for_another_tenant | LOG-PASS. Fixture creates two tenants, each distinct location, registers. Direct RLS protection for sales/products, API test_tenancy_and_identity exists. Full two-tenant + two outlets each, actual-role auth and all newest domain/API/search/export/AI tests required |
| 12 per-tenant API and location scopes | test_tenancy_and_identity.py::test_cannot_read_or_list_another_tenants_sales, ::test_cannot_use_another_tenants_register; browser test_office_whole_job_ui.py::test_the_costs_of_another_place_are_a_dash_and_the_page_says_why | CODE+SUITE and LOG-PASS baseline; live role scope and no leakage of counts/IDs/reports/new permission snapshots pending |
| 12 audit/immutability | PG test_app_role_cannot_update_or_delete_append_only_tables PASS; checked list includes sales/refunds, outbox, auth_events, stock_movements, recipe snapshots, journals, selected payment/stock settings; test_refunds.py::test_refund_records_are_append_only; test_inventory.py::test_open_price_variances_are_tenant_scoped_and_append_only | LOG-PASS selected records, not universal audit log proof. Need actor/scope/time/before-after/correlation read/write and immutability tests for every privileged action including HR and SAFE; retention/deletion policy distinct from append-only evidence |
| UX shared tokens & use | #393 test_one_look checks color/font/radius and selected contrast, suite green; #382 browser pages/tap-budget/worker journeys exist | PARTIAL; actual hands-on three persona flows, taps/keyboard/focus/labels/warnings, baseline-vs-candidate and human operator required. #395–#400 regression evidence. |
| Restore/recovery and load | exact PG backup tests below; concurrent sale/idempotency and receipt tests in #382 PG log | PARTIAL; measured pilot RPO/RTO and separate day/month recovery, workload under agreed targets needed |

0d acceptance: atomic rule IDs for all Master Plan #5–12 sub-rules with test path + test ID, exact SHA, named result or explicitly untested, gap issue and responsible role. This initial matrix covers core invariants and marks missing evidence; it does not claim exhaustive coverage.

## Root-cause triage: #391 (8 failures, 7 distinct scenarios incl repeated JS check; branch held)
[SQLite](https://github.com/Erkki144/axar-network/actions/runs/52210209664/job/161452190736), [PG](https://github.com/Erkki144/axar-network/actions/runs/52210209664/job/161452190840), [browser](https://github.com/Erkki144/axar-network/actions/runs/52210209664/job/161452190795). Logs confirm counts: SQLite 2444 passed/1 failed; PG 2521 passed/6 failed; browser 520 passed/1 failed. The below are observed failure causes and hypotheses, not proven final root-cause decisions or fixes.

| Failing lane / test | Observed assertion | Proposed next diagnostic / acceptance |
|---|---|---|
| PG lineage from 0082 | test_join_existing_cost_or_people_lineage_preserves_data[0082]: expected 0088, got 0095 | reproduce populated 0082→current, inspect complete DAG and data preservation. If 0095 is intended, distinguish test of known historical target from test of full head; verify every new schema/data invariant before changing assertion |
| PG lineage from 0084 | same function [0084]: expected 0088, got 0095 | same independently for 0084 lineage |
| PG lineage from 0060 | same function [0060]: expected 0088, got 0095 | same independently for menu lineage; preserve all source links |
| PG legacy menu | test_legacy_menu_draft_upgrade_does_not_invent_source: 0095 != 0088 | check migration target and that legacy menu draft does not invent source; preserve explicit assertion |
| PG permission snapshot/schema round trip | test_snapshots_are_tenant_isolated_append_only_and_the_migration_goes_both_ways: inventory of added tables differs from expected 0046-based set | explicit table delta expected vs actual, check no existing table lost; validate privacy, append-only grants and downgrade/restore data safety; no blanket relaxation |
| SQLite JS separation | test_till_and_office_are_separate_applications: import allowlist assertion fails | enumerate disallowed import(s), classify pure shared helper vs coupling to state/application; agree ADR or move to neutral shared library with independent startup tests, do not allow arbitrary cross-app bundle imports |
| PG JS separation | same assertion | same source issue may manifest across DB lanes; prove on both |
| Browser office traversal | test_office_every_area_and_tab_opens_without_errors: stopped/truncated at 45.8s | inspect per-area timelines and actual routes visited; navigation graph and runtime profiling, reproduce isolated and full CI. This proves traversal budget not met, not that every page is broken. Don't raise timeout solely to pass |

#387 earlier PG and Office traversal also failed (5 PG, 1 browser). Trace which failures first appear in #387/#389/#390/#391 rather than attributing all to latest template feature. Keep old red logs. A test expectation update requires evidence of intended behavior, AION/ARCHITECT decision and GUARD review. Don't downgrade live data.

### Other observed integration failures
- #248 POS [PG job](https://github.com/Erkki144/axar-network/actions/runs/52206969102/job/161441707007): test_no_till_is_passed_again_and_again, 1 failed / 2320 passed. Root cause pending. Do not assume latest working branch green.
- #395 browser [job](https://github.com/Erkki144/axar-network/actions/runs/52212211310/job/161458754083): office search target size 42 vs required 44, till menu groups layout TypeError. SQLite/PG also fail; triage required.
- #400 [browser job](https://github.com/Erkki144/axar-network/actions/runs/52212656065/job/161460743948) 547 passed / 3 failed: multi-move UI expected 1 got 2; office search touch target 42 vs 44; till menu group layout TypeError. Determine source/lineage, fix each with regression, retain three **named PASS** offline checks. PG + SQLite lanes successful on same run, not all workflow green. #396/#397 POS failures observed at workflow level, exact jobs pending.

## Backup, migration and fixture evidence
At #382 PG job six exact tests passed:
- test_backup_restores_identical_content_rls_grants_and_keeps_selling — synthetic full restore, content equality, grants, post-restore sale.
- test_corrupted_dump_and_non_empty_target_are_refused.
- test_verify_detects_a_changed_restore.
- test_a_live_backup_is_consistent_while_the_till_keeps_selling.
- test_credentials_never_go_on_the_command_line.
- test_client_tools_must_match_the_server_major_version.
This is meaningful full restore evidence on disposable test DBs. Not evidence of production restore, specific day selective restore, backup custody, measured RPO/RTO. Selective recovery must preserve accounting history and reconcile, not splice arbitrary rows into live database.

Fixture inspection: tests/conftest.py::database_urls is function-scoped. SQLite uses unique tmp_path file; PostgreSQL creates random unique test database and tears it down; shared test role setup guarded. Main app fixture seeds two tenants. This proves isolation for users of this fixture, not every custom fixture, browser process, test ordering or concurrency across external services. Need targeted isolation/random-order/repeated tests and audit other fixtures. Test-only configuration is not production.
Migration: the existing migration_history/numbering tests and PG model-drift check are present; exact #382 PG model-drift named PASS. Do not require every migration to have a destructive automatic downgrade: classify reversible, additive/forward-only, irreversible with prechange backup + validated restore, no downgrade with data. Verify applied migrations unchanged; fresh install, populated upgrades from all real predecessor lineages, retries/idempotence at migration-tool level, absence of data loss, and rollback/restore drill with independent review. All migrations not classified yet.

## Pilot block checklist (not authorization)
- Complete 0a–0d; independent technical sign-off on graph and selected integration base.
- Full coverage matrix and red-test closure on unique candidate; verify migrations + tenant/location/actor scopes including SAFE/PEOPLE, audit data and export/AI routes. No test weakening.
- Human operator UX audit: sale→receipt, schedule→employee, count→approval. Record task success, taps, meaningful confirmations, keyboard navigation, focus, errors, mobile/desktop. Existing automated UX/tap-budget evidence useful; not a substitute for real operator observation.
- Confirm actual Zoo site hardware, no purchases or live access implied. Isolated rehearsal on two tills, KDS, actual receipt printer, supported card terminal in allowed test mode, WAN/LAN/provider failure, printer fault and service/power restoration. One real work shift is a **pilot**, not prerequisite to authorization for the pilot; require owner approval, rollback and staffing before using real transactions.
- Verify accounting provider selection and allowed sandbox exchange, ACK/reject/timeout/retry without duplicate posting; no real records to external partner without owner consent.
- Load target proposal from critique: 1,000 orders/day, 10 concurrent tills, 100,000 products; agree realistic peak order rates, p95 latency, errors, correctness, data size and recovery limits before tests. These are candidate benchmark scenarios, not measured capacity. Run 30-day synthetic simulation with all covered invariants and reproducible seed.
- Restore full DB in isolated environment and prove RPO/RTO. For recovery of one day or individual records, document supported mechanism + reconciled recovery and privacy.
- Owner decides physical pilot and later main/release. Technical gates cannot be replaced by CI statistics. Do not delay all UX stage-2 work until physical pilot: stage-2 DoD, module DoD, and stricter pre-pilot gates are separately staged.

## Remaining work / handoff
**Next action:** PRIME/ARCHITECT revalidate current exact heads and review this artifact; fill missing 0a row reconciliation and 0b open PR/branch details, then 0c per-PR ancestry and 0d atomic rule coverage. Parallel safe diagnostic work can be proposed on #248/#387/#391/#395/#400 without merging them. No branch deletion, no runtime changes in this docs PR. GUARD separate approval remains pending. No claim Etapp 0 is done.

### Discovered open PR index (search results, detail coverage indicated)
| PR | Title | Created UTC | Evidence status |
|---|---|---|---|
| [#401](https://github.com/Erkki144/axar-network/pull/401) | AXAR ONE: koha juhataja pakub oma koha hinda | 2026-12-28T02:52:27Z | exact head checked above |
| [#400](https://github.com/Erkki144/axar-network/pull/400) | AXAR ONE: mitu kaupa korraga teise lattu; kaks kassat ja köök ilma internetita | 2026-12-28T02:52:26Z | exact head checked above |
| [#397](https://github.com/Erkki144/axar-network/pull/397) | AXAR ONE: igal müügikohal oma hind tootekaardil (F166, 0096) | 2026-12-28T02:48:46Z | exact head checked above |
| [#396](https://github.com/Erkki144/axar-network/pull/396) | AXAR ONE: laokaubad ja tooted rühmades ühtemoodi (F165) | 2026-12-28T02:48:44Z | exact head checked above |
| [#395](https://github.com/Erkki144/axar-network/pull/395) | AXAR ONE: kitsam kontor, sorditavad nimekirjad ja liikumiste õige aeg (F156, F158, F159) | 2026-12-28T02:48:43Z | exact head checked above |
| [#394](https://github.com/Erkki144/axar-network/pull/394) | AXAR ONE: lihtne inventuur, müük lugemise ajal ei tekita puudujääki (F155, 0087) | 2026-12-28T02:48:42Z | exact head checked above |
| [#393](https://github.com/Erkki144/axar-network/pull/393) | AXAR ONE: ühtne välimus ja aus omahind | 2026-12-28T02:48:41Z | exact head checked above |
| [#391](https://github.com/Erkki144/axar-network/pull/391) | PEOPLE R11: named owner-managed permission templates and explicit per-person assignment | 2026-12-28T02:32:15Z | exact head checked above |
| [#390](https://github.com/Erkki144/axar-network/pull/390) | PEOPLE R10: separate manager attendance review and approval permissions | 2026-12-28T02:27:20Z | exact head checked above |
| [#389](https://github.com/Erkki144/axar-network/pull/389) | PEOPLE R9: owner-managed employee permission matrix and scoped manager scheduling | 2026-12-28T02:21:35Z | exact head checked above |
| [#388](https://github.com/Erkki144/axar-network/pull/388) | axar-pos F144: vana tšekk ja suletud päev jäävad samaks, kui koht või kassa saab uue nime | 2026-12-28T02:10:35Z | exact head checked above |
| [#387](https://github.com/Erkki144/axar-network/pull/387) | R8 integrated acceptance: PEOPLE contracts, clock, manager UX and opening stock | 2026-12-28T02:08:44Z | exact head checked above |
| [#386](https://github.com/Erkki144/axar-network/pull/386) | PEOPLE R7: schedule-to-clock review, scoped team board and attendance journeys | 2026-12-28T02:01:34Z | exact head checked above |
| [#385](https://github.com/Erkki144/axar-network/pull/385) | PEOPLE R6: private contract register, immutable employee review and history | 2026-12-28T01:45:50Z | exact head checked above |
| [#383](https://github.com/Erkki144/axar-network/pull/383) | F157: Alginventuur — explicit quantity and carrying value, immutable confirmation | 2026-12-28T01:09:31Z | exact head checked above |
| [#382](https://github.com/Erkki144/axar-network/pull/382) | AXAR holistic acceptance R1: product core, PEOPLE, and intelligence in one candidate | 2026-12-28T00:37:34Z | exact head checked above |
| [#381](https://github.com/Erkki144/axar-network/pull/381) | Isolate legacy root product from AXAR ONE | 2026-12-27T23:50:33Z | metadata discovery only; detail pending |
| [#380](https://github.com/Erkki144/axar-network/pull/380) | AXAR Intelligence: receipt OCR, traceable transfers and stock replenishment (R14) | 2026-12-27T23:43:45Z | exact head checked above |
| [#372](https://github.com/Erkki144/axar-network/pull/372) | PEOPLE acceptance: clean successor to #370, daily cost uniqueness + SCOUT completeness | 2026-12-27T20:39:14Z | metadata discovery only; detail pending |
| [#368](https://github.com/Erkki144/axar-network/pull/368) | F135: fail closed on overlapping TOTP code replay | 2026-12-27T17:13:15Z | metadata discovery only; detail pending |
| [#367](https://github.com/Erkki144/axar-network/pull/367) | F132: literal Estonian Product Core registry search independent of database locale | 2026-12-27T16:43:15Z | metadata discovery only; detail pending |
| [#366](https://github.com/Erkki144/axar-network/pull/366) | Kontor: kohad eraldi ja koos, kasum ja rühmad, hallatav kassamenüü (#326–#341) | 2026-12-27T15:57:37Z | metadata discovery only; detail pending |
| [#365](https://github.com/Erkki144/axar-network/pull/365) | F134: validate pilot database runtime privileges before migration | 2026-12-27T15:36:55Z | metadata discovery only; detail pending |
| [#350](https://github.com/Erkki144/axar-network/pull/350) | F107: uncertain empty legacy stock plans must not look reconciled | 2026-12-26T16:20:39Z | exact head checked above |
| [#341](https://github.com/Erkki144/axar-network/pull/341) | MS1i: shared outlet baseline and explicit three-way menu override rebase | 2026-12-26T10:42:49Z | exact head checked above |
| [#336](https://github.com/Erkki144/axar-network/pull/336) | MS1h: reuse published outlet menu with explicit draft preview | 2026-12-26T08:03:23Z | metadata discovery only; detail pending |
| [#335](https://github.com/Erkki144/axar-network/pull/335) | G2 MS1g: complete original offline reporting-group evidence after reconnect | 2026-12-26T06:54:48Z | metadata discovery only; detail pending |
| [#333](https://github.com/Erkki144/axar-network/pull/333) | G2 MS1f: immutable receipt reporting group, offline evidence and snapshot-consistent report | 2026-12-26T04:20:50Z | metadata discovery only; detail pending |
| [#332](https://github.com/Erkki144/axar-network/pull/332) | G2 MS1e: device-confirmed applied menu, separate from publication and screen | 2026-12-26T03:06:57Z | metadata discovery only; detail pending |
| [#331](https://github.com/Erkki144/axar-network/pull/331) | G2 MS1d: avaldatud menüü päris kassakuval ja offline | 2026-12-26T02:22:32Z | metadata discovery only; detail pending |
| [#328](https://github.com/Erkki144/axar-network/pull/328) | G2 MS1c: signed outlet menu reaches the edge and survives restart | 2026-12-26T01:00:56Z | metadata discovery only; detail pending |
| [#327](https://github.com/Erkki144/axar-network/pull/327) | G2 #40 MS1b: canonical product card — Kus müüakse? | 2026-12-26T00:16:30Z | metadata discovery only; detail pending |
| [#326](https://github.com/Erkki144/axar-network/pull/326) | G2 #40 MS1a F99: independent outlet menu publishing and versioned Office editor | 2026-12-25T22:54:53Z | metadata discovery only; detail pending |
| [#322](https://github.com/Erkki144/axar-network/pull/322) | PRIME F93: retain independent recipe import and cost-history evidence | 2026-12-25T22:09:28Z | metadata discovery only; detail pending |
| [#319](https://github.com/Erkki144/axar-network/pull/319) | PRIME independent #318: prevent wrong recipe target and duplicate goods (F93) | 2026-12-25T21:08:47Z | metadata discovery only; detail pending |
| [#304](https://github.com/Erkki144/axar-network/pull/304) | Kassa müüb toote triipkoodi järgi; skanner ei vajuta enam vale nuppu (F80) | 2026-12-25T06:16:06Z | metadata discovery only; detail pending |
| [#303](https://github.com/Erkki144/axar-network/pull/303) | Kassa menüü näitab alati kehtivat hinda ja märget „OTSAS“ (F79) | 2026-12-25T02:10:02Z | metadata discovery only; detail pending |
| [#293](https://github.com/Erkki144/axar-network/pull/293) | POS F61: integrate full receivables overview with current PRIME (#281) | 2026-12-24T19:11:49Z | metadata discovery only; detail pending |
| [#283](https://github.com/Erkki144/axar-network/pull/283) | OFFICE #281: complete receivables balance, historical invoice/bank paging (F61) | 2026-12-24T12:58:49Z | metadata discovery only; detail pending |
| [#261](https://github.com/Erkki144/axar-network/pull/261) | BUILD: opt-in real local Ollama code proposal worker (single pinned file) | 2026-12-23T18:51:46Z | metadata discovery only; detail pending |
| [#259](https://github.com/Erkki144/axar-network/pull/259) | PRIME: full-candidate CI evidence across POS, BUILD, SCOUT and SECURITY | 2026-12-23T18:25:08Z | metadata discovery only; detail pending |
| [#248](https://github.com/Erkki144/axar-network/pull/248) | Offline PIN integration: durable lockouts and four-digit issuance (I04) | 2026-12-22T19:46:14Z | exact head checked above |
| [#247](https://github.com/Erkki144/axar-network/pull/247) | Product Core: actual cash count, live offline exceptions and immutable Z | 2026-12-22T18:31:38Z | metadata discovery only; detail pending |
| [#246](https://github.com/Erkki144/axar-network/pull/246) | axar-pos #81 O2b, viil 2: PIN avab kassa ka siis, kui keskserver ei vasta | 2026-12-22T18:18:16Z | metadata discovery only; detail pending |
| [#245](https://github.com/Erkki144/axar-network/pull/245) | Product Core: invariant-first CI evidence gate and non-regression floor | 2026-12-22T18:09:08Z | metadata discovery only; detail pending |
| [#244](https://github.com/Erkki144/axar-network/pull/244) | Product Core: dismissed device money claims stay visible in R13 and Office | 2026-12-22T17:19:37Z | metadata discovery only; detail pending |
| [#243](https://github.com/Erkki144/axar-network/pull/243) | Product Core: unambiguous recipe and sale component references | 2026-12-22T16:50:53Z | metadata discovery only; detail pending |
| [#242](https://github.com/Erkki144/axar-network/pull/242) | Offline refund: preserve disposition, original stock source and cost | 2026-12-22T16:31:00Z | metadata discovery only; detail pending |
| [#241](https://github.com/Erkki144/axar-network/pull/241) | Integrated money invariants, executable mutation checks and offline cash validation | 2026-12-22T16:15:31Z | metadata discovery only; detail pending |
| [#240](https://github.com/Erkki144/axar-network/pull/240) | Integration candidate: Product Core and signed offline authority #237/#238 | 2026-12-22T15:31:57Z | metadata discovery only; detail pending |
| [#239](https://github.com/Erkki144/axar-network/pull/239) | axar-pos: failure catalogue (engineering knowledge v1) + money property tests; money refuses floats | 2026-12-22T15:25:42Z | metadata discovery only; detail pending |
| [#238](https://github.com/Erkki144/axar-network/pull/238) | Product Core: one receipt–invoice link and R10 cost reconciliation | 2026-12-22T14:31:57Z | metadata discovery only; detail pending |
| [#237](https://github.com/Erkki144/axar-network/pull/237) | axar-pos #81 O2b: signed staff permissions for offline tills, checked at ingest | 2026-12-22T14:24:52Z | metadata discovery only; detail pending |
| [#236](https://github.com/Erkki144/axar-network/pull/236) | Product Core: prove purchase and sales cost and prevent duplicate linked invoices | 2026-12-22T10:23:36Z | metadata discovery only; detail pending |
| [#235](https://github.com/Erkki144/axar-network/pull/235) | Books: separate the original sale outlet from the refund cash drawer | 2026-12-21T23:07:38Z | metadata discovery only; detail pending |
| [#234](https://github.com/Erkki144/axar-network/pull/234) | Books: derive frozen journals from completed POS sales and refunds | 2026-12-21T22:29:39Z | metadata discovery only; detail pending |
| [#233](https://github.com/Erkki144/axar-network/pull/233) | Books: persist verified readback without resending the export | 2026-12-21T22:21:30Z | metadata discovery only; detail pending |
| [#232](https://github.com/Erkki144/axar-network/pull/232) | Office: open the exact production batch from a stock card | 2026-12-21T21:44:15Z | metadata discovery only; detail pending |
| [#231](https://github.com/Erkki144/axar-network/pull/231) | Office: trace posted inputs and output from a production batch | 2026-12-21T18:59:30Z | metadata discovery only; detail pending |
| [#230](https://github.com/Erkki144/axar-network/pull/230) | Office: explain late supplier cost on the affected sales invoice | 2026-12-21T18:42:34Z | metadata discovery only; detail pending |
| [#229](https://github.com/Erkki144/axar-network/pull/229) | Office: trace actual stock entries from a purchase document | 2026-12-21T13:05:59Z | metadata discovery only; detail pending |
| [#228](https://github.com/Erkki144/axar-network/pull/228) | Office: open supplier source documents from the stock card | 2026-12-21T12:57:00Z | metadata discovery only; detail pending |
| [#227](https://github.com/Erkki144/axar-network/pull/227) | Office: open sale and refund receipts from the stock card | 2026-12-21T12:49:34Z | metadata discovery only; detail pending |
| [#226](https://github.com/Erkki144/axar-network/pull/226) | Office: open linked stock movements from a sales invoice | 2026-12-21T08:01:51Z | metadata discovery only; detail pending |
| [#225](https://github.com/Erkki144/axar-network/pull/225) | Books #4: verify lost-response readback without resending | 2026-12-20T20:40:29Z | metadata discovery only; detail pending |
| [#224](https://github.com/Erkki144/axar-network/pull/224) | [PRIME] Raamatupidamise vastuvõtt ei võrdu CSV ekspordiga (#4, #60) | 2026-12-20T20:15:29Z | metadata discovery only; detail pending |
| [#223](https://github.com/Erkki144/axar-network/pull/223) | [PRIME] Restoranipäev brauseris: tootmine, inventuur ja CSV (#60) | 2026-12-20T20:06:41Z | metadata discovery only; detail pending |
| [#222](https://github.com/Erkki144/axar-network/pull/222) | [PRIME] Restoranipäeva vastuvõtutest: tootmisest kassalõpuni (#60) | 2026-12-20T19:44:02Z | metadata discovery only; detail pending |
| [#221](https://github.com/Erkki144/axar-network/pull/221) | [DO NOT MERGE] Product Core · kassa ja finantside ühine vastuvõtukatse (#60) | 2026-12-20T19:04:12Z | metadata discovery only; detail pending |
| [#220](https://github.com/Erkki144/axar-network/pull/220) | [PRIME] Säilita osamakse sisestus arve taustavärskendusel (#60) | 2026-12-20T18:53:58Z | metadata discovery only; detail pending |
| [#219](https://github.com/Erkki144/axar-network/pull/219) | [AXAR ONE] #60 Kiirem telefonikassa ja arveregister | 2026-12-20T18:29:51Z | metadata discovery only; detail pending |
| [#218](https://github.com/Erkki144/axar-network/pull/218) | perf(pos): reduce invoice export queries and remove unused helpers (#60) | 2026-12-20T17:37:52Z | metadata discovery only; detail pending |
| [#217](https://github.com/Erkki144/axar-network/pull/217) | chore(web, tools): remove unused imports and demo argument | 2026-12-20T17:37:18Z | metadata discovery only; detail pending |
| [#216](https://github.com/Erkki144/axar-network/pull/216) | [AION] #60 independent financial oracle: receipt, VAT, CSV, drawer and stock | 2026-12-20T17:11:55Z | metadata discovery only; detail pending |
| [#214](https://github.com/Erkki144/axar-network/pull/214) | ATLAS · tööjaotus ja vastuvõtukontrollid #35 #78 | 2026-12-20T14:47:41Z | metadata discovery only; detail pending |
| [#209](https://github.com/Erkki144/axar-network/pull/209) | [AION draft] Offline clock watermark: serialize contact and parallel money actions | 2026-12-20T09:42:07Z | metadata discovery only; detail pending |
| [#208](https://github.com/Erkki144/axar-network/pull/208) | [AION draft] #81 offline O2a: device/register binding and replay integrity | 2026-12-20T09:33:34Z | metadata discovery only; detail pending |
| [#205](https://github.com/Erkki144/axar-network/pull/205) | docs(blueprint): AXAR toitlustuse DNA – terviklik ahel ja rakendamise lained (#60) | 2026-12-19T09:35:33Z | metadata discovery only; detail pending |
| [#204](https://github.com/Erkki144/axar-network/pull/204) | axar-pos UX-6: kassa kiirsummad ei ole enam lõks + kontori UX audit (#60) | 2026-12-19T03:56:36Z | metadata discovery only; detail pending |
| [#202](https://github.com/Erkki144/axar-network/pull/202) | AXAR LAB: Base44 eraldatud UX-prototüüpimise tööriistana (sünteetiline katse) | 2026-12-19T02:20:34Z | metadata discovery only; detail pending |
| [#201](https://github.com/Erkki144/axar-network/pull/201) | [DO NOT MERGE] PRODUCT CORE: integratsioon ja vastuvõtukontroll | 2026-12-19T01:56:00Z | metadata discovery only; detail pending |
| [#200](https://github.com/Erkki144/axar-network/pull/200) | PRODUCT CORE G1: laokaupade rühmapuu ja register "Kaubad" | 2026-12-18T21:10:36Z | metadata discovery only; detail pending |
| [#199](https://github.com/Erkki144/axar-network/pull/199) | PRODUCT CORE S2: vastuvõtt rida-realt (OK/puudu/kahjustatud/üle), lattu saabunu, pretensioon | 2026-12-18T16:52:50Z | metadata discovery only; detail pending |
| [#198](https://github.com/Erkki144/axar-network/pull/198) | axar-pos: hilise ostuarve hinnavahe järgib kaupa; jälitamatu osa on avatud hinnavahe, mitte müügikulu | 2026-12-18T14:44:15Z | metadata discovery only; detail pending |
| [#197](https://github.com/Erkki144/axar-network/pull/197) | axar-pos PRODUCT CORE S1: tarnija nimetus/kood vastuvõtus, õpitakse ainult kinnitusega | 2026-12-18T09:56:01Z | metadata discovery only; detail pending |
| [#196](https://github.com/Erkki144/axar-network/pull/196) | axar-pos P1: pakendid ja tarnija koodid (ahel lõik 1, #60) | 2026-12-18T07:33:41Z | metadata discovery only; detail pending |
| [#195](https://github.com/Erkki144/axar-network/pull/195) | [mustand] axar-pos #48: osatagastuste laoväärtus kumulatiivse ümardusega (sendijääk) | 2026-12-18T06:35:36Z | metadata discovery only; detail pending |
| [#193](https://github.com/Erkki144/axar-network/pull/193) | axar-pos S1: laost mahakandmine ja inventuur (#60 S1, G1) | 2026-12-18T01:37:25Z | metadata discovery only; detail pending |
| [#190](https://github.com/Erkki144/axar-network/pull/190) | research(cc4000): närvisüsteemi tööriistad – T-SQL väljataseme analüsaator ja mõõdetud AXARi kihikaart (#60) | 2026-12-18T00:39:49Z | metadata discovery only; detail pending |
| [#189](https://github.com/Erkki144/axar-network/pull/189) | AXAR LAB V01: PRIME-i oraakel päris API kaudu + CC4000 hinnang (#44, #60) | 2026-12-18T00:07:20Z | metadata discovery only; detail pending |
| [#184](https://github.com/Erkki144/axar-network/pull/184) | axar-pos UX-5d: kontori topeltvajutus aeglasel serveril ei loo kirjet mitu korda | 2026-12-17T14:25:59Z | metadata discovery only; detail pending |
| [#181](https://github.com/Erkki144/axar-network/pull/181) | axar-pos UX-5c: PIN-ekraan taastub ühenduse katkemisest ise; PIN ühenduseta ütleb, et seda ei kontrollitud | 2026-12-17T06:22:18Z | metadata discovery only; detail pending |
| [#178](https://github.com/Erkki144/axar-network/pull/178) | AXAR ELAV: mudelist sõltumatu tuum (#177) | 2026-12-16T22:00:21Z | metadata discovery only; detail pending |
| [#175](https://github.com/Erkki144/axar-network/pull/175) | axar-pos UX-4d: kontori seadistus mõõdetud; vale koodi teade on nähtav, üks puudutus = üks sidumiskood | 2026-12-16T10:41:08Z | metadata discovery only; detail pending |
| [#173](https://github.com/Erkki144/axar-network/pull/173) | axar-pos UX-4c: lao töövoog mõõdetud; uue tarnija/kaubaga arve ei jää kinni ega loo kaupa kaks korda | 2026-12-16T06:51:35Z | metadata discovery only; detail pending |
| [#170](https://github.com/Erkki144/axar-network/pull/170) | axar-pos UX-4a: kassapidaja vahetus mõõdetud; summa parandus ühe puudutusega, vahetuse vaade uueneb pärast tagastust | 2026-12-15T22:39:22Z | metadata discovery only; detail pending |
| [#125](https://github.com/Erkki144/axar-network/pull/125) | Ladu: seotud ostuarve ei tohi ümber hinnata teist ladu | 2026-12-07T21:02:29Z | metadata discovery only; detail pending |
| [#124](https://github.com/Erkki144/axar-network/pull/124) | AXAR CONNECT: Odoo catalog preflight and inventory design references | 2026-12-07T20:49:39Z | metadata discovery only; detail pending |
| [#122](https://github.com/Erkki144/axar-network/pull/122) | OFFICE: Laoseis ja laokaart lao kaupa | 2026-12-07T20:46:28Z | metadata discovery only; detail pending |
| [#121](https://github.com/Erkki144/axar-network/pull/121) | PEOPLE: clickable contract creation and archive workflow preview | 2026-12-07T20:41:53Z | metadata discovery only; detail pending |
| [#119](https://github.com/Erkki144/axar-network/pull/119) | OFFICE: toote müügivalmiduse lugemisvaade müügikoha kaupa | 2026-12-07T20:07:30Z | metadata discovery only; detail pending |
| [#79](https://github.com/Erkki144/axar-network/pull/79) | AXAR ATLAS v0.1: interactive architecture map + source evidence + browser E2E (draft) | 2026-11-27T10:00:12Z | metadata discovery only; detail pending |
| [#73](https://github.com/Erkki144/axar-network/pull/73) | AXAR NERVE: evidence-based PostgreSQL/edge architecture, device topology and 15 pilot gates | 2026-11-26T20:34:58Z | metadata discovery only; detail pending |
| [#67](https://github.com/Erkki144/axar-network/pull/67) | Research: all 71 CC5 public-index articles, 52 AXAR integration gates, screenshot audit and CI | 2026-11-26T18:09:58Z | metadata discovery only; detail pending |
| [#45](https://github.com/Erkki144/axar-network/pull/45) | AXAR ONE readiness audit 2026-11-25 (#44) — docs only | 2026-11-25T12:14:54Z | metadata discovery only; detail pending |
| [#37](https://github.com/Erkki144/axar-network/pull/37) | AXAR ONE: Living System vision and staged engineering roadmap | 2026-11-25T11:26:27Z | metadata discovery only; detail pending |
| [#30](https://github.com/Erkki144/axar-network/pull/30) | AXAR ONE architecture v1.1: offline-first edge node, hierarchy + migration contract (#29, #27, #25) | 2026-11-25T10:20:59Z | metadata discovery only; detail pending |
| [#28](https://github.com/Erkki144/axar-network/pull/28) | AXAR ONE: multi-company operating model, warehouse and POS architecture v1 | 2026-11-25T10:11:55Z | metadata discovery only; detail pending |
| [#9](https://github.com/Erkki144/axar-network/pull/9) | AXAR ONE: agentide ühine töövoog + POS-võrdlus + interaktiivne UX-prototüüp | 2026-11-22T11:48:18Z | metadata discovery only; detail pending |
| [#8](https://github.com/Erkki144/axar-network/pull/8) | AION: AXAR CONNECT sales + refunds accounting previews, reconciliation and outbox | 2026-11-22T11:33:16Z | metadata discovery only; detail pending |
