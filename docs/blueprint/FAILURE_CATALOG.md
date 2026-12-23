# AXAR rikete kataloog (inseneriteadmiste süsteem, versioon 1)

**Mõte:** parimate kassasüsteemide ja hajussüsteemide tegijate õppetunnid ei jää AXARis arvamuseks.
Iga rikkeklass on seotud AXARi kaitse ja kontrolliga või selgelt märgitud lüngaga.
Testiviide tõendab kavandatud katvust; CI tulemus tõendab käivitatud testi.
Mutatsioonitõendit väidame ainult konkreetselt kontrollitud kaitse kohta.

`tests/test_failure_catalog.py` kontrollib CI-s kolme asja:

1. iga allpool viidatud test on päriselt olemas;
2. igal real on test või ausalt märgitud `LÜNK`;
3. ID-d on unikaalsed;
4. iga viidatud test on ka päriselt pytesti kollektsioonis, mitte ainult failis olemas.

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
| F25 | Vana kassa andmebaasi uuendus jätab vajaliku välja lisamata või juba märgitud migratsiooniharu jätab kaitse vahele | #240 integratsioon, kohalikult taastoodetud | SQLite lisab puuduva nullable välja tehingus; PostgreSQL keeldub puuduva 0046 kaitsega käivitumast | `tests/test_offline_authority.py::test_existing_sqlite_inbox_upgrades_without_losing_the_original_sale`, `tests/test_migration_supplier_note_link.py::test_standalone_0047_database_cannot_silently_skip_0046` |
| F26 | Ostuarve hinnavahe kaob, kuigi lao üldsaldo paistab õige | #238 ja #240 tegelik kontroll | R10 lähteostuarve väärtuse ja originaalse kaubakulu seoste kontroll | `tests/test_purchase_cost_reconciliation.py::test_matching_stock_balance_cannot_hide_missing_invoice_adjustment`, `tests/test_core_offline_integration.py::test_signed_offline_cash_refund_late_invoice_and_authority_quarantine` |
| F27 | Õiguse tõttu karantiini jäänud füüsilise sularaha lõplik käsitlus pole tõendatud | #237 ja #240; eraldi raha ja autoriseerimise olekud | R13 hoiab ka tagasi lükatud raha väited kontrollis; puuduva/kehtetu summa väärtus ei ole null. LÜNK: tegeliku sularaha loenduse tõendi ja raamatupidamise lahendamise poliitika vajab eraldi kinnitust | `tests/test_offline_money_review.py::test_dismissed_offline_cash_remains_unreconciled`, `tests/test_offline_money_review.py::test_untrusted_or_missing_money_claim_is_not_a_confirmed_zero`, `tests/test_offline_money_review.py::test_dismissed_refund_claim_does_not_cancel_accepted_sale` |
| F28 | Offline-sündmuse sentide või koguste vaikne teisendamine; sama brutosumma, kuid erinev sularaha; hind muutub enne kinnitamist | AXAR 22.12 sünteetiline kontroll; F04 laiendus | sünkroonimine valideerib täisarvud enne ühtegi rahakannet ning võrdleb tegeliku kande brutot ja olemasolul sularahavälju enne commit'i | `tests/test_offline_money_strict.py::test_non_integer_offline_claims_quarantine_without_posting`, `tests/test_offline_money_strict.py::test_refund_numeric_or_cash_mismatch_does_not_change_original`, `tests/test_offline_money_strict.py::test_price_change_between_quote_and_sale_cannot_hide_behind_same_cash_rounding` |
| F29 | Offline-tagastus kaotab laokäitluse või kasutab hilisemat tootekaarti; algne laokanne puudub | AXAR 22.12 sünteetiline läbimäng; #240 ja #241 järglane | iga rida kannab käitlusviisi, server loeb algset müügiplaani ning laotöötleja nõuab tõendatud algset liikumist | `tests/test_offline_refund_stock.py::test_offline_restock_and_waste_follow_original_sale_and_late_invoice`, `tests/test_offline_refund_stock.py::test_legacy_offline_refund_of_stocked_sale_needs_explicit_disposition`, `tests/test_refund_disposition.py::test_a_historical_recipe_does_not_become_a_restockable_item`, `tests/test_refund_disposition.py::test_stock_consumer_holds_refund_if_actual_outgoing_movement_is_missing` |
| F30 | Retsepti 100. koostisosa ja järgmise müügirea laokande viide kattuvad | AXAR 22.12 sünteetiline läbimäng; #242 järel leitud päris 409 | kanooniline komponendiviide, vana ühemõtteline viide säilib; mitmetähenduslik ajalooline allikas on kontrollis ja hinnavahe jääb lahtiseks | `tests/test_stock_reference_boundary.py::test_hundredth_recipe_component_and_same_direct_item_have_distinct_sources`, `tests/test_stock_reference_boundary.py::test_already_applied_legacy_collision_is_not_credited_as_proven`, `tests/test_stock_reference_boundary.py::test_expanded_write_off_uses_distinct_component_references` |
| F31 | Loendamata kassa loetud summa paistab nullina; Z on roheline kuigi offline-raha või vastassuunalised kassavahed on lahti | AXAR 22.12 sünteetiline läbimäng; I03/I08 | eelvaates teadmata on nulli asemel teadmata; loendus, tegelik keskkanne ja seadme väide eraldi, live hoiatus ei muuda ajaloolist Z-aruannet | `tests/test_offline_cash_closing.py::test_cash_count_and_quarantined_claim_stay_distinct_through_z` |
| F32 | Võrguta kassa laseb sisse vale inimese: vana PIN, lahkunud töötaja, äraarvamine või võltsitud keskuse vastus | #81 O2b; OWASP: katkine autentimine | keskuse „ei“ on lõplik; kohalik kontroll ainult varem keskuse kinnitatud PIN-ile, allkirjastatud õiguste, võrguta aja piiri ja lukustusega. Kassa ketta ja võtme vargus on dokumenteeritud jääkrisk | `tests/test_edge_login.py::test_old_pin_stops_at_the_next_contact_and_the_new_one_works_after_one_online_unlock`, `tests/test_edge_login.py::test_deactivation_ends_the_open_session_and_the_offline_pin`, `tests/test_edge_login.py::test_a_no_from_the_centre_is_never_overruled_by_the_till`, `tests/test_edge_login.py::test_guessing_offline_locks_the_till_and_survives_a_restart`, `tests/test_edge_login.py::test_a_false_centre_cannot_teach_the_till_a_pin` |

| F33 | Keskuse PIN-i lukustus kaob võrgu kadumisel või logi test loeb korrektset ID-d PIN-iks | AXAR 22.12 sünteetiline kolme punase testi reproduktsioon; I04 | online ja offline ebaõnnestunud katsed sama seadme loendurisse; keskuse 429 säilib restarti järel; audit eristab tegelikku ID-d vabatekstist ning kontrollib täpseid põhjuseid ja räsi. | `tests/test_edge_login.py::test_online_rejected_guesses_count_toward_offline_device_lock`, `tests/test_edge_login.py::test_central_lock_survives_disconnect_and_restart`, `tests/test_pin_identity.py::test_wrong_unknown_and_not_granted_pins_look_identical_and_lock_the_device` |

| F34 | Uue PIN-i pikkus ei vasta omaniku otsusele või vana PIN lakkab ootamatult töötamast | Omanik 22.12: 4-kohaline PIN | Uus ja uuendatav PIN täpselt neli ASCII numbrit; juhuslik genereerimine ja unikaalsus; varasemad pikemad PIN-id kehtivad kuni teadliku uuendamiseni. | `tests/test_pin_identity.py::test_new_pins_are_four_ascii_digits_legacy_still_works_until_reset`, `tests/test_staff_one_step.py::test_person_grants_and_pin_are_saved_together_and_the_pin_works`, `tests/test_staff_one_step.py::test_a_drawn_pin_that_is_taken_is_drawn_again_without_a_half_saved_person` |
| F35 | Võrguta müük saab keskuses saabumise päeva, hinna ja käibemaksumäära; hiline müük muudab juba suletud päeva | AXAR 22.12 koodiülevaatus, katsega tõendatud | kuupäev, KM, hind, retsept ja laohetk tulevad kassa kontrollitud müügiajast; Z-ga päev ei muutu, kirje ootab ülevaatust; Z ja hiline kirje lukustavad sama koha rea | `tests/test_offline_sale_time.py::test_sale_and_refund_synced_next_day_keep_their_own_day_and_moment`, `tests/test_offline_sale_time.py::test_vat_rate_is_the_one_of_the_sale_day`, `tests/test_offline_sale_time.py::test_price_approved_after_the_sale_does_not_quarantine_it`, `tests/test_offline_sale_time.py::test_a_day_with_a_z_report_never_changes_and_the_sale_waits_visibly`, `tests/test_offline_sale_time.py::test_z_waits_for_the_open_shift_that_took_in_the_late_sale`, `tests/test_offline_sale_time.py::test_z_and_a_late_document_take_turns_on_postgresql`, `tests/test_offline_sale_time_stock.py::test_enrolled_till_stock_moves_at_the_sale_and_a_later_count_is_not_charged_twice` |
| F36 | Uue kassa seadistus katkeb poole pealt: kood on kulunud, kassa on pooleli või keskuses on kaks seadet; kadunud andmebaasiga kassa alustab vana seadme päevikut otsast ja sünkroon seisab | #72; F05 laiendus | kassa teeb ja salvestab seadme tunnuse enne küsimist, sama kood sama tunnusega annab sama seadme; kõik andmed ühes tehingus; kadunud andmebaas = uus seade, võõras fail andmebaasi üle ei võta | `tests/test_edge_setup.py::test_a_lost_answer_is_repeated_with_the_same_code_and_makes_one_device`, `tests/test_edge_setup.py::test_an_answer_that_makes_no_sense_changes_nothing`, `tests/test_edge_setup.py::test_a_database_with_sales_is_not_taken_over_when_the_file_is_gone`, `tests/test_edge_setup.py::test_a_lost_database_starts_over_as_a_new_device_and_syncs`, `tests/test_edge_setup.py::test_receipt_numbers_go_on_after_the_last_one_the_centre_knows`, `tests/test_edge_setup.py::test_a_number_the_centre_only_has_in_the_journal_is_not_given_out_again` |
| F37 | Müügid kuhjuvad kassasse, aga keegi ei tea: saatmine ebaõnnestub püsivalt, PIN-iga sisselogimine töötab ja pikendab võrguta töö piirangut | AXAR 23.12 ülevaatus #252, katsega tõendatud | kassa hoiatab, kui vanim saatmata müük on üle tunni vana; müük jätkub ja hoiatus kaob, kui müügid on kohal | `tests/test_edge_sync.py::test_sales_that_never_get_through_are_reported_although_signing_in_works` |

## Kontrollitavad esmased allikad

- F01, F02, F18, F22, F26: [Fowler: Accounting Patterns](https://martinfowler.com/eaaDev/AccountingNarrative.html), [ERPNext immutable ledger](https://docs.frappe.io/erpnext/immutable-ledger-in-erpnext).
- F05, F06, F11: [Stripe idempotency](https://docs.stripe.com/api/idempotent_requests), [AWS Builders’ Library](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/). AXARi võtmete säilitamise aegu ei saa tuletada Stripe'i omadest.
- F07, F08: [Stripe payment lifecycle](https://docs.stripe.com/payments/paymentintents/lifecycle). AXARi olekud ja pakkuja kinnitus tuleb kontrollida eraldi.
- F09, F10: [PostgreSQL transaction isolation](https://www.postgresql.org/docs/18/transaction-iso.html).
- F11, F12, F27: [Oracle Simphony offline modes](https://docs.oracle.com/en/industries/food-beverage/simphony/19.7/sipou/c_workstation_online_offline_modes.htm).
- F15, F16: [OWASP Broken Access Control](https://top10.owasp.org/2021/A01_2021-Broken_Access_Control/).
- F17, F25: [Google SRE release engineering](https://sre.google/sre-book/release-engineering/). AXARi tegeliku taastamise tõendiks jääb oma taastetest.
- Muud viited tabelis on disainipõhimõtted või AXARi tähelepanekud, mitte väited konkreetse konkurendi intsidendist.

## Kuidas kataloog kasvab

1. **Uus rikkeklass** tuleb intsidendist, konkurendi avalikust tõrkest, ülevaatusest või standardist. Lisa rida koos allikaga.
2. **Kaitse ja test:** kirjuta test, mis kukub ilma kaitseta (mutatsioon). Seejärel kaitse.
3. **`LÜNK`** on lubatud ainult nimega ja ausalt. Lünga sulgemine on eraldi töö.

### Automaatne rahareeglite mutatsioonivärav

POS CI käivitab `python scripts/check_money_mutations.py` pärast tavalist testikomplekti.
Iga mutatsiooni puhul jookseb esialgu muutmata funktsioonil nimetatud test edukalt.
Seejärel muudetakse üks konkreetne kaitse ainult ajutises testkoopias: pool allapoole,
märgi kadu või sendisisendi vaikne ujukoma teisendus. Kõigil kolmel peab tõendatud
assertion ebaõnnestuma; kogumis- või käivitusviga ei loeta mutatsiooni tabamiseks.
Muud kataloogi read ei ole automaatselt mutatsiooniga valideeritud.

ADR: `products/axar-pos/docs/MONEY_INVARIANTS.md`.
