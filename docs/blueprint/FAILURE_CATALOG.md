# AXAR rikete kataloog (inseneriteadmiste süsteem, versioon 1)

**Mõte:** parimate kassasüsteemide ja hajussüsteemide tegijate õppetunnid ei jää AXARis arvamuseks.
Iga teadaolev rikkeklass on siin seotud AXARi kaitse ja vähemalt ühe automaattestiga, mis kaitse
eemaldamisel kukub.

`tests/test_failure_catalog.py` kontrollib CI-s kolme asja:

1. iga allpool viidatud test on päriselt olemas;
2. igal real on test või ausalt märgitud `LÜNK`;
3. ID-d on unikaalsed.

**Allikad** on avalikud: maksete API-de dokumentatsioon (nt Stripe "Idempotent requests"),
hajussüsteemide kirjandus (Kleppmann, *Designing Data-Intensive Applications*; Jepseni analüüsid),
Fowleri raamatupidamismustrid, Eesti Panga sularaha ümardamise reegel ja PCI DSS põhimõte, et
kaardiandmeid ei salvestata.

Koodi teistest süsteemidest ei kopeerita. Võetakse ainult rikkeklass ja disainiotsus.

**Uue mooduli reegel:**

- Enne koodi lisab autor siia selle valdkonna rikkeklassid.
- PR-i ei loeta valmis, kui tema read on `LÜNK`, välja arvatud juhul, kui omanik on lünga teadlikult aktsepteerinud.

| ID | Rikkeklass (mis mujal on katki läinud) | Allikas | AXARi kaitse | Test |
|---|---|---|---|---|
| F01 | KM arvutatakse ujukomaga või ümardatakse vales kohas; tšeki KM ei klapi | raamatupidamismustrid | `money.vat_from_gross` täisarvudes, ümardus pooleni üles; võrdlus täpse murdarvuga | `tests/test_money_properties.py::test_vat_equals_exact_rational_vat_rounded_half_up`, `tests/test_money_properties.py::test_vat_never_exceeds_gross_and_net_never_negative` |
| F02 | Osatagastused kuhjavad ümardusvea viimasele tagastusele (negatiivne neto, KM > summa) | AXAR AIONi ülevaatus 22.11, üldine pro-rata viga | kumulatiivne jagamine `allocate_half_up` | `tests/test_money_properties.py::test_cumulative_shares_never_drift_and_end_exactly_at_total`, `tests/test_refund_allocation.py::test_p0_hundred_one_cent_units_refunded_one_by_one` |
| F03 | Sularaha ümardus rakendub igale osale eraldi ja summa triivib | Eesti Pank, 5 senti alates 2025 | ümardus ainult viimasel sularahaosal | `tests/test_money_properties.py::test_cash_rounding_is_nearest_multiple_and_bounded`, `tests/test_payments.py::test_cash_rounding_only_on_final_cash_part` |
| F04 | Ujukoma jõuab rahateele (0,1 + 0,2 ≠ 0,3) | arhitektuuri invariant nr 1 | `money._cents` keeldub float-ist ja bool-ist ka API-st mööda minnes | `tests/test_money_properties.py::test_float_amounts_are_not_silently_accepted` |
| F05 | Topeltpuudutus või korduspäring võtab raha kaks korda | Stripe idempotentsus | idempotentsusvõti on seotud kassa ja üürnikuga | `tests/test_payments.py::test_double_tap_same_key_records_one_payment`, `tests/test_registers_and_concurrency.py::test_idempotency_key_bound_to_register` |
| F06 | Vastus kaob pärast commit'i ja kordus müüb teist korda | Kleppmann: exactly-once | sama võtme kordus tagastab salvestatud tulemuse | `tests/test_crash_recovery.py::test_lost_response_after_commit_never_sells_twice`, `tests/test_offline_sync.py::test_lost_response_and_replayed_batches_never_duplicate` |
| F07 | Kaarditerminali vastus kaob ja raha staatus on teadmata, kuid kassa oletab | maksete teenusepakkujate dokumentatsioon | olek `unknown` blokeerib, lahendatakse ainult päringu kaudu | `tests/test_card_terminal_flow.py::test_lost_answer_is_unknown_then_resolved_through_the_flow`, `tests/test_payments.py::test_card_unknown_blocks_settlement_until_reconciled` |
| F08 | Hiline kaardi kinnitus visatakse ära ja raha on võetud ilma müügita | maksete teenusepakkujate dokumentatsioon | hilist kinnitust ei visata kunagi ära; ülemakse nimetatakse | `tests/test_card_terminal_flow.py::test_a_late_approval_is_never_discarded_even_if_the_attempt_was_marked_declined` |
| F09 | Paralleelsed tagastused tagastavad kokku rohkem kui makstud | Jepsen: samaaegsuse vead | rea- ja müügitaseme lukk | `tests/test_card_refunds.py::test_parallel_card_refunds_never_send_more_than_was_paid`, `tests/test_refund_limit.py::test_parallel_refunds_of_one_sale_cannot_pass_the_limit_together` |
| F10 | Kassa suletakse samal ajal, kui müük käib, ja sahtli saldo ei klapi | Jepsen: samaaegsuse vead | sahtli lukk, sulgemine võrdleb pearaamatuga | `tests/test_registers_and_concurrency.py::test_parallel_sales_vs_close_keep_drawer_consistent`, `tests/test_registers_and_concurrency.py::test_close_refuses_when_running_total_disagrees_with_ledger` |
| F11 | Võrguühenduseta kassa müüb sünkroniseerimisel kaks korda või kaotab müügi | Kleppmann: replikatsioon | seadme logi järjekorranumbrid, dedup, karantiin | `tests/test_offline_sync.py::test_offline_sales_sync_exactly_once_after_the_network_returns`, `tests/test_offline_sync.py::test_unappliable_sales_are_quarantined_not_lost_then_retried_once` |
| F12 | Võrguühenduseta kassa kell keeratakse tagasi või kassa müüb lõputult | võrguühenduseta kassade praktika | 72 h piir, kella tagasikeeramine blokeerib | `tests/test_offline_limit.py::test_setting_the_clock_back_blocks_selling`, `tests/test_offline_limit.py::test_sales_stop_after_72h_without_contact_and_restart_when_the_connection_returns` |
| F13 | Kassalogi muudetakse tagantjärele | fiskaalmälu põhimõte | räsiahel, ainult lisamine | `tests/test_device_journal.py::test_deleted_entry_and_edited_hash_are_detected`, `tests/test_device_journal.py::test_journal_rows_are_append_only_through_the_orm` |
| F14 | Tšekinumbrid kordusid või neisse tekkis auk | fiskaalnõuded | kassapõhine lünkadeta numeratsioon | `tests/test_device_journal.py::test_failed_sale_burns_no_journal_seq_and_no_register_number`, `tests/test_device_journal.py::test_numbers_are_never_reused_and_changes_are_audited` |
| F15 | Ühe kliendi andmed lekivad teisele (SaaS) | OWASP: katkine juurdepääsukontroll | üürniku piirang + PostgreSQL RLS | `tests/test_tenancy_and_identity.py::test_cannot_read_or_list_another_tenants_sales`, `tests/test_payments.py::test_bank_lines_never_match_another_tenants_invoice` |
| F16 | Rakendusel on rohkem õigusi kui vaja (kustutamine) | vähima õiguse põhimõte | `axar_app` kustutab ainult sealt, kus see on vajalik | `tests/test_least_privilege_delete.py::test_app_role_cannot_delete` |
| F17 | Varukoopia ei taastu, kui seda päriselt vaja on | SRE praktika: taastamise harjutus | taastamine + kontroll + RLS/õigused | `tests/test_backup_restore.py::test_backup_restores_identical_content_rls_grants_and_keeps_selling`, `tests/test_backup_restore.py::test_verify_detects_a_changed_restore` |
| F18 | Suletud päeva andmed muutuvad pärast Z-raportit | raamatupidamise lukustatud periood | päeva sulgemise read ainult lisamiseks, R15 kontroll | `tests/test_day_closing.py::test_r15_fails_when_a_closed_day_changes_afterwards`, `tests/test_day_closing.py::test_day_closure_rows_are_append_only` |
| F19 | Makstud letitellimus ei jõua kööki või jõuab kaks korda | restoranikassade praktika | köögitšekk luuakse samas tehingus | `tests/test_counter_kitchen_atomic.py::test_every_paid_counter_sale_with_station_items_has_exactly_one_ticket` |
| F20 | Töötaja annab endale allahindluse või tühistuse ilma teise isikuta | sisekontroll: nelja silma põhimõte | piir + teise juhi kinnitus | `tests/test_discount_approval.py::test_up_to_the_limit_the_waiter_decides_above_it_another_manager`, `tests/test_order_void_approval.py::test_a_waiter_needs_a_different_managers_approval_for_exactly_this_void` |
| F21 | Sündmuse skeem muutub ja tarbija tõlgendab raha valesti | skeemi versioonimine | rangelt kehtestatud skeem, tundmatu väli lükatakse tagasi | `tests/test_event_contracts.py::test_schema_rejects_unknown_fields_so_changes_need_a_new_version`, `tests/test_event_contracts.py::test_sale_financial_identities_consumers_rely_on` |
| F22 | Laosaldo rida kaob ja summa paistab õige | Fowler: pearaamatu mustrid | saldo kontrollitakse liikumiste vastu | `tests/test_stock_ledger_both_sides.py::test_a_lost_balance_row_is_named_even_when_movements_sum_to_zero` |
| F23 | Printer jääb tšeki keskel seisma ja klient saab poole tšeki | restoranikassade praktika | LÜNK: printeri riistvaratesti pole; vaja pärisriistvara proovi | LÜNK |
| F24 | Kaardiandmed (PAN) satuvad AXARi logidesse või andmebaasi | PCI DSS | LÜNK: terminaliadapter ei saa PAN-i, aga automaatne skaneerimine logidest puudub | LÜNK |

## Kuidas kataloog kasvab

1. **Uus rikkeklass** tuleb intsidendist, konkurendi avalikust tõrkest, ülevaatusest või standardist. Lisa rida koos allikaga.
2. **Kaitse ja test:** kirjuta test, mis kukub ilma kaitseta (mutatsioon). Seejärel kaitse.
3. **`LÜNK`** on lubatud ainult nimega ja ausalt. Lünga sulgemine on eraldi töö.
