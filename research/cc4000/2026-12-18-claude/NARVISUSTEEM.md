# CC4000 ja AXAR ONE närvisüsteem: mõõdetud katvus, tööriistad ja esimesed sisulised leiud

18.12.2026 · Claude · [#60](https://github.com/Erkki144/axar-network/issues/60). See dokument täiendab PRIME'i uurimisharu `research/cc4000-elupuu-20261218` ja #186 Elupuu 2.0 süsteemikaarti. Seda ei ole mõeldud nende asendajaks.

**See ei ole täielik analüüs.** CC4000 kohta on siin ainult kataloogi- ja staatilise taseme fakte. Veerutasemel lugemis- ja kirjutamiskaart on CC4000 jaoks **0 %**, kuni PRIME käivitab allolevad tööriistad kohalikult. AXAR ONE kohta on siin mõõdetud fakte: testides tegelikult täidetud SQL ja päris PostgreSQL-i õigused.

## 1. Tõenditasemed (sama skaala mõlemal süsteemil)

| Tase | Tähendus | Mis seda tõendab |
|---|---|---|
| L0 kataloogitud | objekt on loendis | süsteemikataloog |
| L1 klassifitseeritud | valdkond / roll on määratud | nimepõhine heuristika (CC4000) või kood (AXAR) |
| L2 lugemis- ja kirjutamishulk | teada, mis loeb ja kirjutab milliseid **välju** | CC4000: `tsql_lineage.py` (staatiline parsimine); AXAR: testides täidetud SQL |
| L3 reegel kirjeldatud | eeldus, sündmus, tehingupiir, tulemus ja vea käitumine | inimese kirjutatud ja ülevaadatud spetsifikatsioon |
| L4 dünaamiliselt tõendatud | korratav sünteetiline katse, versioon ja tulemus | testi ID ja commit |

## 2. Katvus 18.12 öösel

| Kiht | CC4000 L0 | CC4000 L1 | CC4000 L2 | CC4000 L4 | AXAR (main `af73e3a`) |
|---|---|---|---|---|---|
| Tabelid | 234 | 53 (heuristiline) | **0** | **0** | 66; 63 kirjutavad mõõdetud tegevused; 66/66 õigused mõõdetud PG-s |
| Väljad | 2454 | 0 | **0** | **0** | 681; **648/648** mitte-genereeritud välja kirjutab rakendus testides (33 on autoincrement-võtmed) |
| SQL-moodulid / API | 466 (255 trg, 96 proc, 115 fn) | 133 (heuristiline) | **0** | **0** | 160 marsruuti; **81/81** kirjutavat marsruuti mõõdetud (#186) |
| Kasutajaliidese tegevused | ? (rakendus litsentseeritud) | 14 voogu (PRIME, J) | 0 | 0 | 85 API-kutse kohta UI-koodis; 45 seotud nupu sildiga (staatiline heuristika); 0 kutset ilma marsruudita |
| Töövood | 14 (PRIME) | 14 | 0 | **0** | V01 läbib päris API (PR #189); V01-E02 on blokeeritud #179 tõttu |

Mida AXARi numbrid ei tähenda: „kirjutatakse testides“ ei tähenda, et väärtus oleks õige. Õigsust tõendavad testide väited (asserts) ja mutatsioonid. Veerud on mõõdetud **tabeli** kaupa, mitte tegevuse kaupa (§6, ettepanek #186-le).

## 3. Mis täna lisandus (kood, testid, mõõtmised)

| Tööriist | Mida teeb | Tõend |
|---|---|---|
| `tools/tsql_lineage.py` | Leiab iga T-SQL mooduli kohta, milliseid **välju** see loeb ja kirjutab. Tunneb ära INSERT/UPDATE/DELETE/MERGE/SELECT INTO/TRUNCATE ja aliased. Triggerite puhul leiab vanem-tabeli, sündmused ja `UPDATE(col)` tingimused (`inserted`/`deleted` → vanemtabel). Märgib tehingud, TRY/CATCH, RAISERROR/THROW, @@ERROR, XACT_ABORT, kursorid, lukuvihjed (NOLOCK!), @@IDENTITY ja dünaamilise SQL-i. Ehitab **sündmusepõhise** triggerikaskaadi: ahel jätkub ainult siis, kui kirjutatakse järgmise tabeli triggerit käivitava operatsiooniga ja valvatud veeruga. | 23 testi sünteetilisel T-SQL-il ja 5 veerutaseme kuldtesti (§3a); 25/25 mutanti tapetud (`mutate_lineage.py`; ühe samaväärse mutandi põhjendus on failis); 400 juhusliku sisendiga fuzz ei kuku |
| `tools/export_for_lineage.ps1` | PRIME'i kohalik, ainult lugev eksport: moodulid, veerud ja `sys.sql_expression_dependencies` | jooksutamata: vajab kohalikku arvutit (§8) |
| `--validate-deps` | Võrdleb analüsaatorit SQL Serveri enda sõltuvuskataloogiga (precision/recall tabeli tasemel). Nii on analüsaatori kvaliteet mõõdetud number. | test |
| `--public` | Avaldatav väljund on ainult arvud ja anonüümsed indeksid. Nimesid ega SQL-teksti selles pole. | test kontrollib, et nimed ei leki |
| `tools/axar_lineage.py` + `AXAR-ELUPUU-KIHID.html` | AXARi kihikaart: nupp → API (õigus, rollid) → tabel → väli ja API → sündmus → tarbija → tabel. Interaktiivne, mõlemas suunas. | 3 testi; andmed: #186 kaart `7590d6e` + selle öö veerumõõtmine |

## 3a. Veerutaseme õigsus käsitsi märgendatud fikstuuridel (AION 18.12)

Tabeli tasemel recall ei tõenda, et veerud on õiged. Seepärast on lisatud `tools/column_gold.py`: sünteetiline T-SQL, mille vastused on käsitsi kirja pandud T-SQL semantika järgi, mitte analüsaatori väljundist. `tools/evaluate_columns.py` arvutab kirjutamise ja lugemise täpsuse ning saagise eraldi. Dünaamiline SQL on eraldi „teadmata“ nimetajas ja seda ei hinnata.

| Komplekt | Kirjutamine P / R | Lugemine P / R | Märkus |
|---|---|---|---|
| GOLD, esimene jooks (15 fikstuuri) | 1,0 / 0,957 | 0,977 / 0,955 | leidis 3 viga: `CASE … ELSE … END` lõhkus lause, CTE + UPDATE alias, alampäringu ulatus |
| HELD_OUT, **esimene jooks enne parandusi** (6) | 1,0 / **0,70** | 1,0 / **0,82** | puudu jäid `OUTPUT … INTO`, `UNION`-i teine haru ja `UPDATE TOP (n)` |
| Pärast parandusi: GOLD (16) ja HELD_OUT (6) | 1,0 / 1,0 | 1,0 / 1,0 | dünaamiline SQL on 1/1 märgitud; mitmeti mõistetav veerg on loendatud, mitte arvatud |

Ausalt öeldes:
- fikstuurid ja analüsaatori kirjutas sama agent;
- esimese kontrolljooksu tulemus on failis (`HELD_OUT_FIRST_RUN`) ega muutu.

Seega on 1,0 tulemus nendel fikstuuridel, mitte CC4000-l. AION ja PRIME võivad lisada oma fikstuure `GOLD`-loendisse ning hindaja hindab kõike, mis seal on. CC4000 veerutaseme väide nõuab endiselt K1–K2 jooksu (§8).

## 4. CC4000 struktuur: staatilised faktid ja nende piirid

Allikas on PRIME'i anonüümne graaf (`elupuu-data.json.gz`, sha256 `30a287ee…e678c`). Arvud on siin **struktuuri** kohta, mitte käitumise kohta.

| # | Fakt (skeem või staatiline) | Mida see viitab | Mida see EI tõenda | AXARi vaste (mõõdetud) |
|---|---|---|---|---|
| N1 | Triggerite sündmused: UPDATE 125, DELETE 77, INSERT 45, INSTEAD OF INSERT 5, INSERT+UPDATE 3. Kuni 4 triggerit ühel tabelil; 38 tabelil on 3 või rohkem. | Äriloogika (saldod, laoseis, summad) elab osaliselt tabelite muutmise ja kustutamise kõrvalmõjudes. Kustutamine on ärisündmus, mis tõenäoliselt kompenseerib. | et kustutamine tegelikult toimub; käivitamise järjekord | **0** andmebaasitriggerit. 24 registritabelil puudub rakenduse rollil UPDATE ja DELETE (PG grant). Ainult `kitchen_ticket_lines` saab uuendada kaht veergu: veerutasemel grant `ready_at`, `started_at`. Muudatus on rakenduse teenuses ja outbox-sündmuses. |
| N2 | Staatiline triggerikaskaadi sügavus 136 triggeriga tabeli üle: ≥6 sammu 24 tabelil; 3 tsüklit (SCC 2, 2, 13) | Varjatud ahelreaktsioonid. Üks muudatus võib puudutada kümmet tabelit, mida kasutaja ei näe. | Kas ahel tegelikult käivitub. See sõltub `nested triggers` ja `RECURSIVE_TRIGGERS` seadetest ning andmetest. Analüsaator vähendab ahela sündmusepõhiseks; tegeliku ahela tõendab alles L4. | 2 tarbijat (`books.export`, `stock.consume`) kahele sündmusetüübile. Kaskaad puudub; iga kõrvalmõju on nimega tarbija, kursori, inboxi ja DLQ-ga. |
| N3 | 0 vaadet, 81 tabeliväärtusega funktsiooni | Aruanded on parameetritega funktsioonid, mis tõenäoliselt arvutavad lugemisel uuesti. | aruande valemeid | Aruanded on Pythoni lugemisfunktsioonid. Päevalõpp (`day_closures`) on muutumatu hetktõmmis. |
| N4 | Ühel tabelil on 121 viitavat moodulit (järgmistel 104, 66, …) | Keskne dokumendi- või reatabel, mille skeemimuudatus on kallis | mis tabel see on (nimi on kohalik) | Suurim AXARi tabel kirjutajate järgi: §5 |
| N5 | 108 lahendamata sõltuvusrida | dünaamiline SQL, andmebaasideülene viide või kustutatud objekt | — | 0 UI-kutset ilma marsruudita (mõõdetud) |
| N6 | 2454 veergu, mediaan 6 ja maksimum 89 veergu tabeli kohta | Laiad tabelid, kus olekuväljad on segamini | — | 681 veergu, 66 tabelit |

## 5. Lülihaaval võrdlus: mis on AXARis päriselt nii (mõõdetud) ja mida sellest teha

| Lüli | AXAR täna (tõend) | CC4000 (tase) | Hinnang | Realiseerimine ja test |
|---|---|---|---|---|
| **Kustutamine vs parandus** | Registrid on ainult lisatavad (24 tabelit, PG grant). Rakenduse kood kustutab **5** tabelist: `order_lines` (avatud arve read), `kitchen_routes`, `product_availability`, `staff_register_grants` (mõõdetud + staatiliselt) ja `product_barcodes` (ainult staatiliselt: tootekaardi koodide asendus, `catalog.py:322`; ükski ühiktest seda rada ei läbinud, nüüd läbib A1 PG-test). `staff_roles` tabelil on delete-orphan seos, aga rolle antakse ainult uuele töötajale, nii et kustutusrada pole. | 77 DELETE-triggerit (skeem) | AXARi põhimõte on õige. **Anomaalia A1:** 13 tabelil on rakenduse rollil DELETE-õigus, mida ükski koodirada ei kasuta: approvals, dining_tables, drawer_sessions, kitchen_tickets, locations, orders, products, refund_allocations, sale_refund_state, staff, staff_roles, tenant_counters, registers (staatiliselt 0 kohta, testides 0). | Mustand-PR A1 (migratsioon 0037, #192 peal): `REVOKE DELETE` nendelt 13 tabelilt; leping „DELETE täpselt 5 tabelis“; 13 negatiivset PG testi; koodide asenduse käitumistest; mutandid tapetud. |
| **Tühistus pärast kööki** | `OrderVoid` salvestab toote, koguse, põhjuse, kinnitaja ja aja, aga **mitte hinda ega soodustust**. Real need on (`order_lines.unit_price_cents`). Kui tühistus viib koguse nulli, kustutatakse rida. Tühistus ei tee laoliikumist (laoliikumise liike on 10; „void“ nende seas pole). | Juhend: tühistus ja aruanderegister (J, PRIME C06/C09) | **A2:** tühistuse väärtust ei saa hiljem täpselt teada (losses.py ütleb ise „keeps no price“). **A3:** kui köök tegi toidu valmis ja see tühistati (põhjus KITCHEN_ERROR või WRONG_ITEM), ei lahku tooraine laost. Ladu jääb liiga suureks, kuni inventuur selle leiab. | Hind ja soodustus hetktõmmisena `order_voids` tabelisse. Tühistusel valik „valmistatud → mahakandmine“, mis kasutab S1 `write_off` liiki `kitchen_waste` retsepti järgi. Test: 2 burgerit saadetud, 1 tühistatud „valmistatud“ → retsepti kogus läheb laost maha, COGS 0, kahjumiaruandes väärtus hinna hetktõmmisega. |
| **Müük → laokulu** | Retsept, ladu ja laoallikas leitakse **tarbija töötlemise ajal**, mitte müügi ajal (`consume_for_sale`; AION kinnitas 00:29). #187 parandab lao; retsepti versioon on endiselt lahtine. | J: arverida näitab tegelikku laokulu | **A4 (V03):** kui retsept muutub 250 → 400 g pärast müüki, aga enne töötlemist, kantakse maha 400 g. | **#69 osa 2 (minu claim):** müügirea muutumatu tarbimisplaan (retsepti ID ja versioon, lahendatud koostisosade kogused, ladu, aeg) salvestatakse müügi tehingus; tarbija kasutab plaani. Test V03 ja kordus ×3. |
| **Raha → raamatupidamine** | `books.export` saadab ekspordijärjekorda **ainult** `pos.sale.completed` v1/v2 ja `pos.refund.completed` v1. Järjekorda läheb toores sündmus, mitte kahepoolne kanne (`consumers.py`, mõõdetud: 2 sündmusetüüpi 18-st on tarbijaga). | J: eksport raamatupidamisse | **A5:** kassasse sisse- ja väljamaksed, kaardi väljamakse ja tasu, ostuarved, laoliikumiste omahind, tootmine, siirded, tarnija tagastused ja päevalõpp ei jõua raamatupidamise ekspordini üldse. Kanded on AIONi AXAR CONNECT (#8) eelvaates, mitte AXARi registris. | AIONi omandis (#3/#4/#8). Annan üle mõõdetud loendi „sündmus → kas eksporditakse“. Ettepanek: üks deterministlik kandeteenus (kontoplaani vastendus on versioonitud register ADR-0016 järgi), mis kontrollib deebet = kreedit ja kasutab tühistuseks vastukannet. |
| **Õigused** | 61/67 tabelil on RLS. Rakenduse roll ei omanda tabeleid (seega pole FORCE vaja). RLS-ita on: alembic_version, tenants, tax_rates, devices, enrollment_codes, auth_sessions. | J: laopõhised õigused; SQL-õigused ? | AXARi mudel on mõõdetav. Kuue RLS-ita tabeli põhjendus tuleb panna kirja (globaalsed või autentimiseelsed tabelid). | ADR-i lisa: miks need kuus. Test: ükski uus tabel ei tohi jääda RLS-ita ilma lubade nimekirjata. |
| **Samaaegsus** | 11 moodulis on `with_for_update`; loendurid ja limiidid on tõendatud PG-l (#188: 8/8). | `NOLOCK`-vihjete arv tuleb analüsaatorist | Lahtine kuni PRIME'i jooksuni. | `modules_with_nolock` ja `writing_modules_without_tran_or_try` on analüsaatori avalikud arvud. |

## 6. Ettepanek #186 Elupuule (seda ei muudeta ilma omanikuta)

#186 mõõdab tegevus → **tabel**. Sama salvesti saab mõõta ka tegevus → **väli**: INSERT-i veerunimekiri ja UPDATE-i SET-nimekiri on samas SQL-lauses. Selle öö mõõtmine näitab, et see töötab tabeli tasandil (`colmap`; 648/648). Lisaks tuleb lugeda veerutasemel grant'e (`information_schema.column_privileges`), muidu jääb `kitchen_ticket_lines` kaitse nägemata. Mina tegin selle vea esimesel katsel ise.

## 7. Metoodika õppetunnid (et keegi ei kordaks)

- **Vananenud .pyc valetab mutatsioonitestis.** Kui mutant kirjutatakse samal sekundil, laadib Python eelmise mutandi baitkoodi. Tööriistade mutatsiooniskriptid kasutavad nüüd `-B` ja `PYTHONDONTWRITEBYTECODE`. #188 tõend ei ole mõjutatud, sest iga mutandi testid kestavad seal üle 10 s ja baitkood kompileeritakse uuesti.
- **Analüsaatori autori fikstuurid ei ole sõltumatud.** Esimene kontrolljooks (enne parandusi) andis kirjutamise saagiseks 0,70. Ainult enda fikstuuride järgi oleks tulemus olnud 1,0. Iga uue mustri jaoks tuleb kontrollfikstuurid kirjutada **enne** jooksu ja esimene tulemus säilitada.
- **Testide sihilik rikkumine ei ole tootekäitumine.** Kooskõlatestid kustutavad meelega ridu `stock_movements` ja `export_queue` tabelist. Mõõtmine eristab nüüd päritolu: rakenduse kood või test.

## 8. Kohaliku ligipääsu järjekord (PRIME, omaniku arvuti)

| ID | Tegevus | Väljund (avalik) | Vastuvõtt |
|---|---|---|---|
| K1 | `export_for_lineage.ps1` taastatud koopia 01 peal (ainult lugemine) | mitte midagi; failid jäävad kohalikuks | moodulite arv = 466 − krüpteeritud; krüpteeritud moodulid loendatakse |
| K2 | `tsql_lineage.py modules columns.csv --validate-deps deps.csv --public` | katvus, kaskaadi histogramm, precision/recall | recall ≥ 0,95 tabeli tasemel. Kui see jääb alla, ei kasutata tulemust veerutaseme väiteks. Lahknevused lähevad lünkade registrisse. |
| K3 | `SELECT is_recursive_triggers_on FROM sys.databases`; `sp_configure 'nested triggers'` | kaks booleani | annab kaskaadile ja tsüklitele runtime-tähenduse |
| K4 | Sama kohalikult koopiatele 02 ja 03 | skeemide erinevuse arvud | versioonide vahe on teada |
| K5 | Sünteetilises koopias 14 voo dünaamiline jälg (Extended Events: `sql_statement_completed` + objekti ID) ilma kliendiandmeteta | tabel → väli → järjekord anonüümsete ID-dega | esimene L4 tõend; selle eelduseks on PRIME'i kinnitatud sünteetiline koopia |
| K6 | `--node-map`: nimi → anonüümne indeks (kohalik fail) | analüsaatori servad PRIME'i avaliku graafi indeksitega | AXAR-ELUPUU ja CC4000 elupuu saab ühendada samas vaates |

## 9. Järgmised arendused (prioriteet, igaühel test)

1. **#69 osa 2 / V03:** müügirea tarbimisplaan (A4). Tõend: V03 aritmeetika ja kordus ×3.
2. **S1 inventuur ja mahakandmine** (agent lõpetab). Selle peal **A3**: tühistatud valmistoit kantakse maha.
3. **A1 vähim õigus:** REVOKE DELETE 13 tabelilt koos PG negatiivse testiga (mustand-PR, vt #60). Kordusmõõtmine V03 + A1 harul: 67 tabelit, 698 veergu, 664 kirjutatud ühikkomplektis, 34 genereeritud ID-d, **0 kirjutamata**; uus `sale_consumption_plans` on täielikult kaetud.
4. **A2:** tühistuse hinna hetktõmmis ja kahjumiaruanne väärtusega.
5. **A5:** AIONile mõõdetud ekspordi katvus; ühine otsus kandeteenuse omaniku kohta.
