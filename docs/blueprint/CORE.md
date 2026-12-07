# AXAR CORE protokoll — lünkade maatriks koodi ja testide tõenditega

Allikas: omaniku suunised issue **#60** (kommentaarid 7485298902 ja 7485363277). See on BLUEPRINTi osa, mitte
eraldi projekt: iga rida viitab olemasolevale moodulile ja testile. **Kood + test on tõend**; dokument ainult viitab.

TRUTH, POLICY, RECOVERY, ECONOMICS, LAB, EVOLUTION, PRIVACY ja ATLAS on **olemasolevate moodulite võimed, mitte uued
teenused**:

| Võime | Kus elab (olemasolev moodul) |
|---|---|
| TRUTH (üks tõde, kontrollitav) | `axar_pos/reconcile.py` (R1–R15), append-only ORM-kaitse `models.py`, `journal.py` |
| POLICY (kes mida tohib) | `auth.py` (PERMISSIONS, step-up), `realms.py` (kassa ≠ kontor), `action_contract.py`, `proposals.py` |
| RECOVERY (taastumine) | `events.py` + `consumers.py` (outbox/inbox/DLQ), `offline.py`/`sync.py`, `terminals/flow`, `backup.py` |
| ECONOMICS (kulu ja eelarve) | `axar-build/gateway.py` (sentides broneering), `tools/agents/relay.py` (käivitused päevas) |
| LAB (proovid liivakastis) | testide komplektid, `tests_e2e/`; replay-liivakast puudub (vt P0-6) |
| EVOLUTION (muudatused kontrolliga) | AXAR BUILD töövoog, MergeBinding, `docs/agents/COLLABORATION.md` |
| PRIVACY (rentnikud, saladused) | PostgreSQL RLS (`migrations/`), `tests/test_tenancy_and_identity.py`, saladuste eemaldus |
| ATLAS (kaart) | `docs/blueprint/README.md`, PR #79 (AION, avatud) |

Olek: ✅ tõestatud testiga · 🟡 osaliselt · ❌ puudub. Sõltuvused ja järjekord: P0 enne P1, P1 enne P2.

## P0

| # | Invariant | Olek | Tõend (kood → test) | Järgmine samm |
|---|---|---|---|---|
| P0-0 | #107 turvaparandused on eeldus | ✅ / 🟡 | #107 ühendatud (main 6f7da24); AION P0 täiendused PR **#110** (`tools/agents/test_relay.py`, 18 testi) | #110 ühendamine (omanik) |
| P0-1a | Deterministlikud olekumasinad ja tehingupiirid | ✅ | müük/tagastus/sahtel `services.py`, arve `payments.py`, kaardimakse `terminals/flow` → `test_registers_and_concurrency.py::test_stale_open_drawer_read_cannot_commit_into_closed_drawer`, `test_refunds.py::test_failed_second_line_rolls_back_first_line_counter`, `test_card_terminal_flow.py::test_crash_before_the_terminal_answered_resolves_to_no_money` | — |
| P0-1b | Transactional outbox/inbox, idempotentsus, järjekord agregaadi kaupa | ✅ | `events.py`, `consumers.py` → `test_events.py::test_rolled_back_transactions_emit_nothing`, `::test_consumer_applies_each_event_once_in_order_and_redelivery_is_a_noop`, `::test_block_policy_keeps_order_for_financial_consumers`, `::test_poison_event_goes_to_dead_letter_and_consumer_continues` | — |
| P0-1c | Duplikaadid ja vales järjekorras sündmused | ✅ | `sync.py` → `test_offline_sync.py::test_out_of_order_entries_are_not_applied_until_the_gap_is_filled`, `::test_lost_response_and_replayed_batches_never_duplicate`; `test_payments.py::test_parallel_same_key_records_one_payment` | — |
| P0-1d | Krahh pärast commit'i, enne avaldamist | ✅ (PR #112) | sündmus samas tehingus, avaldab tarbija → `test_crash_recovery.py` (5): tööline maas, surm pärast mõju enne commit'i, surm kursori liigutamisel, kadunud HTTP vastus, paralleelne taaskäivitus | — |
| P0-1e | Võrdlus (reconciliation) | ✅ | `reconcile.py` → `test_e2e_chain_reconciliation.py::test_each_tampered_register_is_named`, `test_guard_contracts.py::test_every_table_is_watched_by_a_rule_or_declared_not_a_ledger` | — |
| P0-1f | Rentnike isoleerimine | ✅ | RLS kõigil rentniku tabelitel → `test_postgres.py::test_rls_hides_other_tenants_rows_even_without_where`, `test_tenancy_and_identity.py`, `test_events.py::test_consumers_never_see_other_tenants_events` | — |
| P0-2 | **AI ainult volitatud domeenikäskude kaudu, mitte otse andmebaasi** | ✅ (see PR) | `axar_pos/proposals.py` (ADR-0007), migratsioon 0017 + RLS → `tests/test_ai_proposals.py` (34 testi): kassa- ja rahatoimingud keelatud, tundmatu intent keelatud, range payload, duplikaat, payload-hash'iga seotud kinnitus, aegumine, muutunud andmed = stale, täidetakse kord, teine rentnik 404, AI ei saa otsustada, õigus + rentnikuülene ulatus, domeenireeglid kehtivad edasi, hind vajab ikka teist inimest | AI agendi identiteet (teenusetõend) HTTP kaudu esitamiseks; kontori vaade |
| P0-3 | Muutumatud finantsparandused, pärismakseid ei kerita tagasi | ✅ | append-only `Sale`/`SaleLine`/`OutboxEvent`/`Refund` → `test_refunds.py::test_refund_records_are_append_only`, `::test_full_refund_mirrors_sale_and_leaves_original_untouched`, `test_postgres.py::test_app_role_cannot_update_or_delete_append_only_tables`; hilinenud kaardi heakskiit ei kao: `test_card_terminal_flow.py::test_a_late_approval_is_never_discarded_even_if_the_attempt_was_marked_declined` | — |
| P0-4 | Sõltumatu kontrollija + commit'iga seotud deterministlik CI | 🟡 | AXAR BUILD: webhook arvutab oleku head SHA järgi, MergeBinding, review independence (`axar-build/tests/test_gateway.py::test_review_never_goes_to_the_model_that_implemented_the_task`); `main` kaitse `ops/BRANCH_PROTECTION.md` | Gemini/AION ülevaade käivitub alles pärast omaniku võtmeid ja muutujaid (#110) |
| P0-5 | Mudelite eval-andmestikud, marsruutimine mõõdetud kvaliteedi/kulu/privaatsuse järgi | ❌ | `gateway.py` ROUTES on staatiline tabel (ajutine, #60) | eval-komplekt (sanitiseeritud) + tulemused → marsruut; ilma tasuliste kõnedeta (mock/Ollama) |
| P0-6 | Checkpoint/replay liivakastis | ❌ | olemas: varundus/taastus `test_backup_restore.py`, võrguta ahel 72 h `test_offline_sync.py::test_72h_offline_with_a_flaky_network_converges_exactly_once` | sündmuste replay sanitiseeritud koopiasse, tulemuse võrdlus reconcile'iga |
| P0-7 | Aatomiline eelarvebroneering ja kõvad piirid kõigil mudeli sisenemisteedel, sh GitHubi töövood | 🟡 (gateway ✅ PR #113) | gateway: broneering `with_for_update` all enne kõnet (`test_gateway.py::test_budget_reservation_refuses_a_call_that_could_overspend`, `::test_spend_is_never_lost_under_reservation`); töövood: ledger-broneering #110 (`test_relay.py::test_daily_budget…`) | PR #113: üks tingimuslik UPDATE, `test_budget_race.py` (leidis SQLite'i kaotatud uuenduse vea); järgmine: ühine piir töövoogudele |

## P1 (pärast P0)

| Võime | Olek | Taaskasutab |
|---|---|---|
| Ainult erandeid näitav juhi lühikokkuvõte (CEO brief) | ❌ | `reconcile.py` leiud + AXAR BUILD olek |
| Digitaalne kaksik sanitiseeritud andmetel | ❌ | P0-6 replay |
| Ise parandav mustand-PR koos regressioonitestiga | 🟡 | relee `HANDOFF: claude` (#110), AXAR BUILD järjekord |
| Versioneeritud oskuste ettepanekud, vajavad kinnitust | ❌ | `proposals.py` muster (hash + kinnitus) |
| Struktureeritud A2A ümbrikud | 🟡 | relee markerid `<!-- axar-agent:… hop=N -->` + `HANDOFF:` (#110) |

## P2

| Võime | Olek | Märkus |
|---|---|---|
| Hääl/foto käsud eelvaate ja kinnitusega | 🟡 | AXAR BUILD käsukast `source=voice`; täitmine ainult P0-2 kaudu |
| Väline A2A | ❌ | alles pärast autentimist ja lepinguid |

## Vastuvõtutestid (omaniku nimekiri) → kus

| Nõue | Test |
|---|---|
| Duplikaat / vales järjekorras sündmus | `test_offline_sync.py`, `test_events.py`, `test_ai_proposals.py::test_duplicate_submission_returns_the_first_and_a_changed_payload_conflicts` |
| Krahh pärast commit'i enne avaldamist | `test_crash_recovery.py` (PR #112) |
| Võrguta replay | `test_offline_sync.py::test_72h_offline_with_a_flaky_network_converges_exactly_once` |
| Teise rentniku ligipääs | `test_tenancy_and_identity.py`, `test_postgres.py`, `test_ai_proposals.py::test_other_tenant_cannot_see_approve_or_target` |
| Eelarve võidujooks | `axar-build/tests/test_budget_race.py` (PR #113); `test_relay.py` ledger (#110) |
| Aegunud kinnitus | `test_auth.py::test_approval_is_bound_to_the_exact_request_and_expires`, `test_ai_proposals.py::test_expired_proposal_cannot_be_approved`, `::test_approval_is_refused_when_the_data_moved_after_the_ai_looked` |
| Pöördumatud kõrvalmõjud | `test_ai_proposals.py::test_till_and_money_actions_are_never_open_to_ai`, `test_card_terminal_flow.py`, `test_auth.py::test_cash_out_requires_another_managers_bound_one_use_approval` |

Säilitatakse alati: kassa PIN ja seadmega sidumine, kassa/kontori eraldus (`realms.py`), võrguta töö ja rahainvariandid
(`products/axar-pos/AGENTS.md`).
