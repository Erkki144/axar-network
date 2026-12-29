# Ahel TOODE → RETSEPT → OST → LADU → TOOTMINE → MÜÜK → OMAHIND → RAAMATUPIDAMINE

## Lõik (1): mõõdetud inventuur ja lüngad (18.12)

Allikas on põhiharu `cabb04d` kood, mitte mälu ega oletus. Iga rida viitab failile või mõõtmisele.

**Tähised:**
- **olemas:** kood ja testid on olemas.
- **poolik:** osa on olemas, kuid gate'i nõue ei ole täidetud.
- **puudub:** koodis ei ole.
- **omanik:** ärireegel, mille peab otsustama omanik. Ma ei vaikesta seda ise.

CC4000 võrdlus ei ole siin tõendatud. Avalikud CC5, Odoo ja Toasti juhendid on ainult käitumise võrdlusalus (gate). CC4000 pariteedi kohta saab väita midagi alles pärast PRIME'i kohalikku K1–K5 kontrolli.

### 1. Mis praegu olemas on (mõõdetud)

| Kiht | Tabelid (veerud) | API | Kontori vaade | Testid |
|---|---|---|---|---|
| Müügitoode | `products` (20: sku, name, price_cents, tax_category, group_id, kind, stock_mode, stock_item_id, stock_since, variant_of_id, variant_label, prep_station, hidden_at_till, version, …), `product_barcodes`, `product_groups`, `product_availability` | `catalog/products` CRUD, `/impact`, `/variants`, `catalog/groups` | „Tooted ja hinnad“ (`office-catalog.mjs`) | `test_catalog_pricing` 13, `test_variant_stock` 3 |
| Hind | `price_lists`, `price_versions` (four-eyes: proposed → approved / rejected / withdrawn, valid_from), `locations.price_list_id`, `tax_rates` | `pricing/*` | „Hinnad“, „Hinnakirjad ja müügipunktid“ | `test_catalog_pricing` |
| Laokaup | `items` (6: sku, name, kind ∈ ingredient / finished / resale / packaging, uom ∈ kg / l / pcs, active) | `inventory/items`, `/card` | kauba loomine saatelehe ja retsepti vaates, `inventory.mjs` | `test_inventory` 19 |
| Tarnija ja ost | `suppliers` (2: code, name), `supplier_documents` (doc_type, matches_document_id, freight_cents, status), `supplier_document_lines` (item_id, qty_micro, net_cents, vat_rate_bp, vat_recoverable), `supplier_returns` | `inventory/documents` + `/post`, `/returns`, `inventory/suppliers` | „Arved“ | `test_inventory` |
| Ladu | `warehouses`, `stock_balances` (qty_micro, value_cents, last_unit_cost_micro = kaalutud keskmine), `stock_movements` (10 liiki põhiharus, #193-ga 13; unikaalne viide) | `inventory/stock`, `/warehouses`, `/transfers`, `/reconciliation` | „Laoseis“, „Liikumised“, „Laod“ | `test_stock_transfers` 5, `test_stock_ledger_both_sides` 4 |
| Retsept | `recipes` (product_id **või** output_item_id, version, valid_from, yield_micro), `recipe_lines` (item_id, qty_micro) | `inventory/recipes`, `/preview` | „Retseptid“ | `test_inventory` |
| Tootmine | `production_batches` (recipe_id, output_item_id, output_qty_micro = yield × partiid, cost_cents) | `inventory/production` | „Tootmine (partiid)“ | `test_production` 5 |
| Müük → ladu | `sales.stock_warehouse_id`, `sale_consumption_plans` (#192), `stock.consume` tarbija | — | — | `test_sale_consumption_plan` 9, `test_sell_stock_item` 9 |
| Tagastus → ladu | `refund_lines.disposition` (restock / waste / none), kumulatiivne väärtus (#195) | — | kassa tagastus | `test_refund_disposition` 4, `test_restock_cumulative` 9 |
| Inventuur, mahakandmine | #193: `stock_write_offs`, `stock_counts`, `stock_count_lines` | `inventory/write-offs`, `/counts` | #193 | `test_stocktake` 25 |
| Omahind | `inventory/margin` (COGS päeva kohta), R9 tarbimine, R10 laoraamat | `inventory/margin` | „Marginaal portsjonilt“, „Kooskõla“ | `test_e2e_chain_reconciliation` |
| Raamatupidamine | `export_queue` ← `books.export` tarbija | — | — | `test_event_contracts` |

### 2. Lüngad gate'i lõikude kaupa

#### (1) Identiteet, ühikud, pakendid, hinnad

| Nõue | Seis | Tõend ja märkus |
|---|---|---|
| Ühtne kaubaidentiteet | **poolik** | Müügitoode (`products`) ja laokaup (`items`) on kaks eraldi identiteeti. Need seob `stock_item_id` või retsept. Kasutaja loob sama kauba kaks korda, näiteks „Cola 0,5 l“ toote ja „Cola pudel“ laokauba (`test_refund_disposition` fikstuur). |
| Mõõtühikud | **poolik** | Ainult `kg`, `l` ja `pcs` (`inventory.UOMS`). Grammi, ml ja tüki vahel puudub teisendus, samuti tihedus. |
| Ostu-, pakend- ja retseptiühik | **puudub** | Saatelehe rida on alati põhiühikus `qty_micro`. „2 kasti × 12 pudelit“ tuleb käsitsi ümber arvutada. Pakendi ribakoodi ega tarnija tootekoodi ei ole. |
| Tarnija tootekood ja ostuhinna ajalugu | **puudub** | `suppliers` sisaldab ainult code ja name. Viimast ostuhinda ega hinnaajalugu tarnija kaupa ei hoita (vt `STOCKTAKE_WRITE_OFF.md` parandus 18.12). |
| Hinnad, maks ja asukoha versioonid | **olemas** | `price_versions` four-eyes ja `tax_rates.valid_from`. |
| Variandid | **poolik** | `variant_of_id` ja `variant_label` on olemas. Variandi oma retsepti või laokauba päritolu kontrollib `stock_source` (`test_variant_stock`). |

#### (2) Retseptigraaf

| Nõue | Seis | Tõend ja märkus |
|---|---|---|
| Pesastatud pooltoode | **poolik** | Pooltoode toodetakse (`produce`) ja kulub siis kui kaup. Variant „lahuta retsept müügil otse tooraineks ilma tootmiseta“ puudub. CC4000-s on see võimalik (gate'i viide). |
| Tsüklite keeld | **poolik** | Ainult otsene `item_id == output_item_id` (`set_recipe`). Kaudset tsüklit A → B → A ei kontrollita. Täna on see kahjutu, sest tootmine kulutab laoseisu ega lahuta retsepti rekursiivselt. Ohtlikuks muutub see siis, kui lisandub otsene lahutamine. Seega tuleb keeld teha enne seda või sellega koos. |
| Bruto, neto ja kadu % | **olemas** | `recipe_lines.qty_micro` on laost võetav kogus, `loss_bp` kadu; puhas kogus arvutatakse. |
| Saagis ja tegelik partii väljund | **poolik** | `yield_micro` on fikseeritud ja tootmise väljund on alati `yield × partiid` (`produce`). Tegelikku väljundit ega erinevust ei salvestata. |
| Modifikaatorid (lisa / ilma) laole | **puudub** | Tellimuse rea märkus läheb ainult kööki, laole ei mõju. |
| Allergeenid | kauba juures märgitud, toote oma arvutatud retseptist (`allergens.py`, vaade „Allergeenid“) | kassas ja tšekil veel ei näe |
| Kus kaupa kasutatakse | **puudub** | Kauba kaardil puudub vastupidine sõltuvus. Toote kaardil on `/impact`, kuid see näitab ainult avatud arveid. |
| Muutumatu avaldamine | **olemas** | Retseptid on versioonitud (`valid_from`). Müük fikseerib plaani (#192). |

#### (3) Ost, siire, tootmine, inventuur

| Nõue | Seis | Tõend ja märkus |
|---|---|---|
| Ostutellimus | **puudub** | Algus on saateleht või arve. Tellimust ega selle vastavust saatelehele ei ole. |
| Saateleht → arve → kreedit, hiline arve | **olemas** | `matches_document_id`, liigid `invoice_adjustment` ja `cogs_adjustment`. |
| Siire | **olemas** | `transfer_out` / `transfer_in` keskmise omahinnaga. |
| Inventuur ja mahakandmine | **olemas (#193)** | 15/15 mutanti tapetud. |
| Partii ja säilivusaeg | **puudub** | Ainult siis, kui omanik peab vajalikuks. **omanik** |
| Topelt-tarbimise keeld | **olemas** | Liikumisel on unikaalne viide (tenant, kind, ref_type, ref_id, ref_line, item). |

#### (4) Müük

| Nõue | Seis | Tõend ja märkus |
|---|---|---|
| Õige ladu ja ajalooline retsept | **olemas** | `stock_warehouse_id` (#179) ja tarbimisplaan (#192). |
| Tühistus pärast kööki | **puudub (A3)** | Valmistatud toit ei lahku laost. **omanik** |
| Offline | **poolik (V02)** | Plaan koostatakse keskserveris sünkroniseerimise ajal. Õige lahendus on O2. |
| Negatiivse lao poliitika | **poolik** | Negatiivne saldo on lubatud ja märgitud (`negative_stock`). Seda ei saa keelata. **omanik** |

#### (5) Omahind ja raamatupidamine

| Nõue | Seis | Tõend ja märkus |
|---|---|---|
| Laoväärtus ja COGS | **olemas** | Kaalutud keskmine (ADR-0011), R9 ja R10. |
| **Laofaktid raamatupidamises** | **puudub** | `consumers.BOOKS_EVENTS` = ainult `pos.sale.completed` ja `pos.refund.completed`. Ostud, COGS, mahakandmised, inventuuri vahed, tootmine, siirded, tarnija tagastused ja hilise arve korrektsioonid **ei jõua** `export_queue`-sse. Ahela viimane lüli on katki. AIONi lepinguala; mina teostan. |
| Suletud periood | **puudub** | Hiline arve muudab COGS-i tänase kuupäevaga. Suletud perioodi kaitset pole. **omanik / AION** |

### 3. Teostusjärjekord (Claude)

Iga samm on eraldi mustand-PR koos negatiivsete testide, mutatsioonide, PG ja SQLite testide, sama SHA CI ning brauseri E2E-ga, kus muutub kasutajaliides.

1. **P1, pakendid ja tarnija kood.** Uus tabel `item_packs`: kaup, nimetus, kogus põhiühikus, ribakood, tarnija ja tarnija kood.
   - Saatelehe rida võib olla pakendites. Põhiühikus kogus arvutatakse deterministlikult ja rida jätab alles pakendi ning pakendite arvu.
   - Kontoris käib „+ pakend“ otse saatelehe realt, ilma vaatest lahkumata.
   - Ajalugu ei muutu: vanad read jäävad põhiühikusse.
   - **Olek 18.12: programmeeritud ja testitud, sõltumatult kontrollimata** (commit `2b172a2`, migratsioon 0039).
     Testid: `tests/test_item_packs.py`, `tests/test_item_packs_auth.py` (päris sessioon), `tests_e2e/test_item_packs_ui.py`
     (brauser: uus pakend reas, „= 100 kg“ enne salvestust, skanner, sama pakk uuesti = +1, kasutusest maha).
     Mutatsioonid: `tools/mutate_item_packs.py`. Täiskomplektide tulemus ja CI lisatakse PR-i.
   - Jääb veel lahti: pakendit saab laokaardilt hallata alles siis, kui kaubal on laoliikumine (kaardile pääseb
     laoseisu kaudu); see laheneb ühtse tootekaardiga (samm 5). Tarnija hinnakirja (pakendi hind) P1 ei sisalda.
2. **P2, kaudse retseptitsükli keeld ja „kus kasutatakse“.** Graafi kontroll salvestamisel ja vastupidine sõltuvus kauba kaardil.
3. **P3, bruto, neto ja saagis.**
   - Retseptireal on bruto ja kadu %.
   - Tootmisel saab sisestada tegeliku väljundi.
   - Erinevus läheb eraldi liikumisena, mitte peidetuna.
4. **P4 (koos AIONiga), laofaktid raamatupidamisse.** Iga laoliikumise liik saab sündmuse ja `books.export` lepingu. Kanded kontrollib AION.
5. **Ühtne tootekaart (UX).** Müügitoode, laokaup, pakendid, retsept, hind, marginaal ja sõltuvused ühes vaates, kus info avaneb järk-järgult. See tuleb siis, kui P1–P3 andmemudel on paigas.

### 4. Omaniku otsused (ei vaikestata)

- Negatiivne ladu: kas lubada (praegu), hoiatada või keelata, ja kas kaupade kaupa.
- Partii ja säilivus: kas on vaja ja milliste kaupade jaoks.
- A3: kas valmistatud ja seejärel tühistatud toit kantakse laost maha.
- Suletud periood: kas hiline arve läheb arve kuupäevale või avatud perioodi.
- Ühtne identiteet: kas iga müüdav pudel peab olema ka laokaup (CC5 mudel) või jääb eraldus alles (praegune).
