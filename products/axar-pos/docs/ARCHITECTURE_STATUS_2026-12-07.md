# AXAR kassa — arhitektuur, tööloogika, tehtud vs plaan ja edasine järjekord

**Seis:** 2026-12-07. `main` @ `becc1b3`: #101 (X/Z aruanded) ja #102 („otsas“ ja vaba summa) on ühendatud.
**Kontrollitud koodist:** `axar_pos/*.py` (~11 000 rida), migratsioonid 0001–0016, 41 + 18 testifaili ja kasutajaliides (`static/one`, `static/office`).
**Võrreldud plaanidega:**
- ADR-0001 (`docs/ARCHITECTURE.md`);
- `docs/DELIVERY_ROADMAP.md` (P0–P3);
- `docs/BACKOFFICE_REQUIREMENTS_ET.md` §11 (G01–G32);
- `docs/AXAR_ONE_SYSTEM_INVENTORY.md`;
- `docs/issue68/FULL_CASHIER_WORKSTATION.md`;
- Odoo/Square võrdlusnimekiri.

**Kõik maksed on simuleeritud.** Päris terminali, printerit ega tootmiskeskkonda pole.

## 1. Lühidalt

- **Kassa põhitöö on olemas ja testitud:**
  - müük (kiirmüük ja laud);
  - köök;
  - jagatud arve (sularaha, simuleeritud kaart, ülekanne);
  - tagastus koos laodispositsiooniga;
  - sularaha sisse ja välja;
  - X- ja Z-aruanne;
  - võrguühenduseta töö kuni 72 h;
  - kontoris tooted, hinnad nelja silma kinnitusega, töötajad, seadmed ja seaded.
- **Pilootkasutuseks puudub kolm asja:**
  - päris riistvara ja paigaldus: Windowsi/Androidi kassa, printer, kaarditerminal;
  - raamatupidamise edastus;
  - mõned igapäevased kassavõimalused: lisandid ja märkused, soodustused, kaardimakse tagastus.
- **Järgmine samm** on lisandid ja köögimärkused (nimekirja punkt 3). Selle järel tulevad soodustused, kaardi tagastus ja seadistusviisard. Need ei vaja ühtegi äriotsust.

## 2. Arhitektuur — osad ja nende ühendus

```
 Kassa (brauser /pos)  ─┐                      ┌─ Kontor (brauser /office)
 Köögivaade (kassa režiim)│  HTTPS + SSE        │  tooted, hinnad, töötajad, seadmed,
                          ▼                      ▼  vahetused + Z, seaded, kooskõla, logi
                    ┌──────────── Keskserver (FastAPI) ────────────┐
                    │ realms: POS / OFFICE / READ / AUTH           │
                    │ auth · catalog · orders · payments · services │
                    │ inventory · closing · availability · sync     │
                    │ events (outbox) · reconcile R1–R15 · backup   │
                    └───────┬──────────────────────────┬───────────┘
                            ▼                          ▼
              PostgreSQL 16 (RLS firma kaupa)    Worker: outbox → ladu (COGS),
                                                 raamatupidamise järjekord
 Võrguühenduseta kassa (edge): SQLite + räsiahelaga päevik ──sync push──▶ keskserver (karantiin juhile)
```

| Kiht | Moodul / fail | Mida teeb |
|---|---|---|
| Kassa kasutajaliides | `static/one/app.mjs`, `index.html` | Kohaga seotud kassa ja PIN-sisselogimine. Režiimid: müük, laud, köök, juht. Ülemise rea hüpikmenüüs vahetus, sularaha sisse/välja ja X-aruanne. Lisaks vaba summa klaviatuur ja „otsas“ märkimine. |
| Kontori kasutajaliides | `static/office/*.mjs` | Vahekaardid: Kooskõla, Vahetused (+ Z), Tooted ja hinnad, Töötajad, Seadmed, Kassa seaded, Tegevuste logi, Võrguühenduseta kirjed. Laovaade (`inventory.mjs`). |
| API | `api.py` | 121 marsruuti. Iga marsruut on seotud valdkonnaga (`realms.py`): kassa seade ei pääse kontori API-le ja vastupidi. |
| Identiteet | `auth.py` | Seadme registreerimine koodiga, PIN (indeks + räsi), juhi parool + TOTP, juhi kinnitus (step-up), 5 rolli, kassa õigused selgesõnaliselt (fail-closed), auditilogi. |
| Tooted ja hinnad | `catalog.py` | Rühmad, tootekaart, hinnakirjad müügikoha kaupa ja hinnaversioonid. Hinna kinnitab teine juht (nelja silma põhimõte). Mõjuanalüüs. Toote tüüp `open_price`. |
| Saadavus | `availability.py` | „Otsas“ märge müügikoha kaupa ja vaba summa piirang. |
| Müük | `services.py`, `money.py` | Server arvutab hinna ja käibemaksu (täissentides). Idempotentsusvõti, tšekinumber kassa kaupa, tagastus koos dispositsiooniga (lattu / praak / ei liigu). |
| Tellimused | `orders.py` | Laud või kiirtellimus → read (versioonilukuga) → köögipilet → arve. |
| Maksed | `payments.py`, `terminals/` | Segamaksed. Kaart käib läbi `terminals.flow` → **simuleeritud** salvestatud liivakast. „Teadmata“ tulemus läheb kooskõlastamisele. Ülekanne → arve viitenumbriga → pangaimport → sidumine. |
| Kassasahtel | `services.py`, `closing.py` | Vahetuse avamine ja sulgemine, sularaha liikumised, oodatav vs loetud summa. X-aruanne vahetuse kohta. Z-aruanne koha ja päeva kohta: üks kord, räsiga, Z-number koha kaupa, pärast seda päeva enam ei avata. |
| Ladu | `inventory.py`, `consumers.py` | Laod, tarnijad, saatelehed, tootmine, versioonitud retseptid, liikuv keskmine omahind, mahakandmine müügil, marginaal, tarnijale tagastus. |
| Sündmused | `events.py`, `worker.py` | Outbox + inbox, iga tarbija täpselt üks kord, DLQ, SSE voog. Tarbijad on ladu ja raamatupidamise järjekord (`export_queue`). |
| Võrguühenduseta | `journal.py`, `offline.py`, `sync.py`, `sync_agent.py` | Seadme päevik räsiahelaga. Piirang 72 h (seadistatav), kassa lukustub. Sünkroonimine täpselt üks kord, vigased kirjed karantiini. |
| Kooskõla | `reconcile.py` | Reeglid R1–R15 üle kassasahtli, müügi, maksete, tagastuste, numeratsiooni, sündmuste, lao, köögi, hindade, arvete, sünkroonimise ja Z-aruannete. Tahtliku rikkumise testid. |
| Andmebaas | `models.py`, `migrations/` 0001–0016 | PostgreSQL RLS firma kaupa (`axar_app` roll). Finantsread on ORM-i tasemel ainult lisatavad. Varundus ja taastamise harjutus CI-s. |

## 3. Kuidas kassa töötab — üks päev

1. **Kassa paigaldus:** kontor annab seadmele registreerimiskoodi ja seade seotakse kassaga. Kassat ei valita, sest see on kohaga seotud.
2. **Sisselogimine:** töötaja sisestab PIN-i. Server kontrollib, et tal on luba just selles kassas töötada.
3. **Vahetuse avamine:** algkassa sisestatakse. Kui päeva Z on juba tehtud, avamine keelatakse (`day_closed`).
4. **Müük:**
   - nupud tulevad kataloogist ja hind müügikoha hinnakirjast;
   - „otsas“ tooted on hallid ja server keeldub (`sold_out`);
   - vaba summa toode küsib summa klaviatuuril, piirangu järgi.
   - **Kiirmüük:** ostukorv → hinnapäring (server arvutab) → makse.
   - **Laud:** tellimus → kööki → köögivaade „valmis“ → arve → üks või mitu makset.
5. **Makse:**
   - sularaha koos ümardamise ja tagasirahaga;
   - kaart (simuleeritud terminal, „teadmata“ tulemus on turvaline);
   - ülekanne (arve viitenumbriga).
   - Sama idempotentsusvõti ei tee kunagi teist müüki.
6. **Pärast müüki:**
   - tšekinumber K1-000123;
   - tšekk tekstina;
   - sündmus `pos.sale.completed` → worker kannab retsepti järgi laost maha (omahind) ja paneb rea raamatupidamise järjekorda.
7. **Päeva jooksul:** sularaha sisse/välja koos põhjusega (üle piiri vajab juhi kinnitust), X-aruanne ja tagastused koos laodispositsiooniga.
8. **Vahetuse lõpp:** sularaha loendus ja vahe. Kontoris tehakse Z-aruande eelvaade → sulgemine → printimine. R15 arvutab Z-i hiljem uuesti üle.
9. **Võrgukatkestus:** kassa müüb kohapeal (päevik), kuni 72 h. Ühenduse taastudes läheb kõik keskserverisse täpselt üks kord. Lauaarved läheb juhi läbivaatusele.

## 4. Tehtud vs plaanitud

Olek: ✅ tehtud ja testitud · 🟡 osaline · ⬜ puudub · 🔒 ootab omaniku otsust.

| Valdkond | Plaan (allikas) | Olek | Tõend / mis puudu |
|---|---|---|---|
| Sularahamüük, tšekiseeria kassa kaupa | ADR-0001 POS | ✅ | `test_sales`, `test_device_journal` |
| Laud → köök → arve, jagatud makse | C3, #29 | ✅ | `test_orders`, `test_payments`, e2e `test_bill_payments_ui` |
| Kaardimakse | P0-3 / P2-4 | 🟡 🔒 | Adapter on ühendatud, liivakast simuleeritud. **Päris pakkuja ootab otsust.** |
| Ülekanne + pangaimport | C3 | 🟡 | API ja test on olemas; **kontoris pangaimpordi vaadet pole**. |
| Tagastus + laodispositsioon | P1-2 / #48 | 🟡 | Sularahas ✅ (`test_refund_disposition`). **Kaardi/ülekande tagastus puudub** (`services.py:937`). |
| Sularaha sisse/välja | P1-9 / #68 | ✅ | `test_cash_drawer_movements`, R1 |
| X/Z aruanne | Odoo/Square 1 | ✅ | #101, `test_day_closing`, R15 |
| „Otsas“ + vaba summa | Odoo/Square 2 | ✅ | #102, `test_sold_out_open_price` |
| Lisandid / köögimärkused | Odoo/Square 3, P1-5, #68 E3 | ⬜ | — |
| Soodustused + põhjus + juhi kinnitus | Odoo/Square 4, P1-5, G13 | ⬜ | Real on ainult väli `net_cents`. |
| Tellimuse tüübid, hinnakiri tüübi järgi | P1-5, G15 | ⬜ | — |
| Makseviisid seadistatava registrina | P1-5, G14 | 🟡 | Makseviisid on koodis fikseeritud. |
| Tooted, rühmad, hinnakirjad müügikoha kaupa, nelja silma kinnitus | P1-1a, G01/G02/G05 | ✅ | `test_catalog_pricing`, e2e `test_catalog_ui` |
| Hinna massmuutus | P1-1e | ⬜ | — |
| Kaalukaup (0,352 kg) | P1-1b | ⬜ | Müügirea kogus on täisarv. |
| Retsepti laiendus (ühikud, kadu, hoiatused) | P1-1c | 🟡 | Versioonitud retsept ja omahind on olemas; ühikuteisendus ja hoiatused puuduvad. |
| Võrguühenduseta kassa saab uued hinnad | P1-1d | ⬜ | `sync_agent` hindu ei tõmba. |
| Võrguühenduseta lauaarved | P1-4 | ⬜ | Lähevad karantiini (`sync.py:114`). |
| Raamatupidamise edastus | P1-3 / G30 | 🟡 🔒 | Järjekord on olemas, edastajat pole. **Formaadi otsustab raamatupidaja.** |
| Kontori müügivaated (arvete loend, koondaruanne, B2B) | P1-6, G08–G10 | 🟡 | Päeva- ja marginaaliaruanne on kassa juhirežiimis; kontoris arvete loendit pole. |
| Inventuur, praak, ladudevaheline liikumine | P1-7, G18/G19 | ⬜ | — |
| Laoallika reegel (baar vs köök) | P1-7b / #69 | ⬜ | Kasutatakse ainult müügikoha vaikimisi ladu. |
| Töötajad, seadmed, logi kontoris | P1-8, G24/G26 | ✅ | `office-staff.mjs`, `office-devices.mjs`, e2e `test_office_admin` |
| Õiguste grupid andmetena | P1-8, G25 | 🟡 | On 5 fikseeritud rolli. |
| Müügikoha valmisoleku kontroll / seadistusviisard | P1-10, Odoo/Square 5 | ⬜ | — |
| Kassa seaded (offline-piirang, vaba summa piir) | P0-2 | ✅ | `test_offline_limit`, e2e |
| Karantiin, kooskõla ja jälgimine kontoris | P0-2 | ✅ | e2e `test_office_admin` |
| Ajastatud kooskõlakontroll + tervisemärk | P0-4 | ⬜ | `worker.py` reconcile'i ei käivita. |
| Majutus, TLS, monitooring, runbook | P0-4 | 🔒 | Keskserveri majutus ootab otsust. |
| Windowsi/Androidi kassa paigaldus + HTTP transport | P2-1 | ⬜ 🔒 | Riistvara otsus. |
| Krahhi- ja koormustest 10 kohaga | P2-2 | 🟡 | `test_crash_recovery*` ja `test_durability` on olemas; 10 koha koormus puudub. |
| Tšeki- ja köögiprinter (ESC/POS) | P2-3, G29 | ⬜ 🔒 | Tšekk on ainult tekstina. Printeri mudel on omaniku otsus. |
| Menüü avaldamine / teler | P2-5 | ⬜ | — |
| Kliendid, lojaalsus, piirangud | P2-6 | ⬜ | — |
| Kinkekaardid | P2-9 / #70 | ⬜ | — |
| Kassa elutsükkel (hooaeg) | P2-10 | ⬜ | — |
| Hierarhia: juriidiline isik → objekt → müügikoht | P3-1 / #27 | ⬜ | Praegu asutus → asukoht → kassa/ladu. |
| AXAR RECEIVE (saatelehe tuvastus) | ülesanne #9 | ⬜ | — |
| Saaliplaan, tööaja arvestus, omaniku telefonivaade | Odoo/Square 7 | ⬜ | Lauad on nimekirjana, mitte plaanina. |

**Kokku 39 plaanirida:** 9 ✅, 9 🟡, 21 puudu (sh majutus). Neist 5 ootab omaniku otsust (terminal, majutus, printer, riistvara, raamatupidamise formaat).

## 5. Edasine järjekord

Põhimõte: kõigepealt asjad, mis ei vaja äriotsust ja mida kassapidaja vajab iga päev. Seejärel tuleb andmeahel lõpuni (ladu → raamatupidamine). Päris seadmed tulevad siis, kui omanik on teinud oma otsused, ja viimasena laiendused. Iga samm on üks PR testidega ning kooskõlareeglid R1–R15 peavad jääma roheliseks.

### Etapp A — kassa igapäevatöö (otsuseid pole vaja)

| # | Samm | Sõltub | Integreerub |
|---|---|---|---|
| A1 | **Lisandid ja köögimärkused:** lisandigrupid tootel (kohustuslik/valikuline, hinnaga või ilma) ja vaba tekstiga märkus real. Kuvatakse köögipiletil ja tšekil. | — | catalog → orders → köögivaade → tšekk → R14 hind |
| A2 | **Soodustused:** protsent või summa, rea või arve kohta. Põhjus on kohustuslik; üle piiri vajab juhi kinnitust (PIN/step-up). Soodustused on X/Z-is eraldi real. | A1 (rea mudel) | services/orders → closing X/Z → auditilogi → R2 |
| A3 | **Kaardi ja ülekande tagastus müügist:** `terminals.flow` refund (simuleeritud). „Teadmata“ tulemus ei topelda. Tagastus on X/Z-is makseviisi kaupa. | — | payments → refunds → closing → R4 |
| A4 | **Seadistusviisard ja müügikoha valmisolek:** firma andmed → koht → kassa → hinnakiri → ladu → töötajad → seade. Foorituli; poolikult seadistatud koht ei saa müüa. | — | office → catalog/inventory/auth |
| A5 | **Ajastatud kooskõlakontroll workeris + tervisemärk kontoris** | — | worker → reconcile → office |

### Etapp B — andmeahel lõpuni

| # | Samm | Sõltub | Integreerub |
|---|---|---|---|
| B1 | Inventuur, praak, ladudevaheline liikumine, laoseis ajahetke seisuga | — | inventory → uus R-reegel |
| B2 | Laoallika reegel (jook baarist, burger köögist) | B1 | consumers.stock_consume |
| B3 | Kontori müügivaated: arvete loend, koondaruanne jaotustega, pangaimport ja sidumine | A2 | reports → receivables |
| B4 | Raamatupidamise edastus (fail või ühendus, kviitung, kordus ilma topeltkandeta) | 🔒 raamatupidaja formaat, A2, A3 | export_queue → R8 „ok“ |
| B5 | Võrguühenduseta kassa: hinnad ja kataloog iga ühendusega, lauaarved keskserverisse | A1, A2 | sync_agent → sync → R13/R14 |
| B6 | Kaalukaup (`qty_micro` müügireal) | — | services → inventory → refunds (migratsioon) |

### Etapp C — päris seadmed (vajavad sinu otsust)

| # | Samm | Sinu otsus |
|---|---|---|
| C1 | Windowsi kassa paigaldus (installer, SQLCipher, autostart) + HTTP transport; Androidi prototüüp | sihtriistvara |
| C2 | Tšeki- ja köögiprinter: prindijärjekord, kohalik sild, ESC/POS, printeri katkestus | printeri mudel |
| C3 | Kaarditerminal pakkuja liivakastis (kinnitus, keeldumine, aegumine, tagastus) | terminali pakkuja |
| C4 | Keskserveri majutus, TLS, varukoopiad väljaspool serverit, monitooring, taastamise harjutus | majutus |
| C5 | Krahhi- ja koormustest 10 koha × 2 h | — (pärast C1) |

### Etapp D — laiendused ja piloot

D1 saaliplaan → D2 tööaja arvestus (sisse/välja) → D3 omaniku telefonivaade (päeva müük, Z, hoiatused) → D4 kliendid ja lojaalsus → D5 kinkekaardid → D6 menüü avaldamine ja teler → D7 hierarhia (juriidiline isik → objekt → müügikoht) → D8 AXAR RECEIVE → **piloot ühes kohas 2 nädalat** (eeldab etappe A–C).

### Sõltuvused lühidalt

```
A1 ─▶ A2 ─▶ B3 ─▶ B4🔒
A3 ─────────────▶ B4
A1,A2 ─▶ B5 ─▶ C1🔒 ─▶ C5 ─▶ PILOOT
B1 ─▶ B2                     C2🔒 ─▶ PILOOT
A4, A5 (sõltumatud)         C3🔒, C4🔒 ─▶ PILOOT
```

## 6. Sinu otsused (äriküsimused)

1. Kaarditerminali pakkuja (C3).
2. Keskserveri majutus (C4).
3. Kassa riistvara: Windowsi arvuti ja/või Androidi seade (C1).
4. Printeri mudel (C2).
5. Raamatupidamise ekspordi formaat ja programm, kokku leppida raamatupidajaga (B4).

Etapi A ja B sammud ei vaja ühtegi neist otsustest. Neid saab teha kohe.
