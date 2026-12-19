# AXAR ONE UX audit — kassa rahavoog ja kontor (19.12.2026)

Omaniku ülesanne #60 / PR #202 kõrval: hinnata olemasolevat toodet **maailmatasemel kassa- ja
ärijuhtimissüsteemide töövoogude vastu** ja parandada seda, mitte kopeerida. See dokument on audit;
tehtud koodimuudatus on üks lõik sellest (U1).

**Olek:** U1 programmeeritud, brauseris ja automaattestiga kontrollitud. Ülejäänu on ettepanekud, mis
vajavad omaniku otsust või eraldi PR-i. Ühtegi olemasolevat API-lepet, finantsloogikat ega õigust ei muudetud.

## 1. Meetod ja tõendite tase

| Märk | Tähendus |
|---|---|
| **T** | Käivitatud selles sessioonis: päris server, demoandmed, Chromium (1280×800 ja 390×844) või `pytest` |
| **K** | Loetud AXAR-i lähtekoodist või testidest |
| **D** | Avalikust tootjajuhendist / olemasolevast uuringust (`docs/discovery/`), ümber sõnastatud |
| **O** | Oletus, vajab kinnitust |

Käivitatud: `uvicorn axar_pos.main:app` (demo-identiteet, `AXAR_POS_SEED_DEMO=1`, SQLite), brauseris
kassa `/one/` ja kontor `/office/`; `pytest tests/` ja valitud `tests_e2e/`. Ei käivitatud: PostgreSQL,
päris makseterminal, päris kasutajad, tootmisandmed.

## 2. Mis on juba olemas (et seda mitte uuesti ehitada)

| Võime | Tõend | Olek |
|---|---|---|
| Server omab hinda, KM-i, ümardust, summat; idempotentsus; append-only müük | `axar_pos/money.py`, `services.py`, `tests/test_refunds.py` | ✅ T/K |
| Sahtel, vahetus, X/Z, tagastused, osamaksed, ülekanne | `api.py`, `tests_e2e/test_bill_payments_ui.py`, `test_cash_drawer_ui.py` | ✅ K |
| Lauad, käigud, köök, väljastus, jagamine/liigutamine | `api.py` `/orders/*`, `tests_e2e/test_courses_ui.py` | ✅ K |
| Ladu, ostuarved, tootmine, inventuur, kaod | `inventory.py`, PR #193/#196/#197/#199 | ✅ K |
| Võrguühenduseta järjekord, korduskatse, karantiin | `offline.py`, `sync.py`, `tests_e2e/test_crash_recovery*.py` | ✅ K |
| Kassa ja kontor on kaks eraldi rakendust ja sisselogimist | `realms.py`, `static/office/app.mjs` | ✅ K |
| Kassa ergonoomika mõõdetud (kerimine, puutealad, kontrast) | `docs/ux/2026-12-15-till/` (T1–T5) | ✅ T (varasem) |
| Ekraanide ergonoomikavärav igal vaatel (≥40 px, sildid, ülevool) | `tests_e2e/test_ergonomics.py` | ✅ K |

Järeldus: **andmete ja raha kiht on tugevam kui enamikul turu süsteemidest** (seevastu enamik konkurente
on UI-liim vanema andmebaasi peal — vt `docs/discovery/README.md`). Nõrkus ei ole arvestus, vaid
**leidmine, järgmine samm ja kontori infoarhitektuur**.

## 3. Leiud

### F1 · P1 · Kassas olid fikseeritud 10/20/50 € nupud lõks (parandatud selles PR-is)

`app.mjs` `renderPayment()` pakkus alati kolm fikseeritud summat. Kui ostukorv on suurem kui 50 €,
on **kõik kolm alla summa**: iga puudutus andis ainult „Sularahast ei piisa." ja 100 € rahatähte ei
saanud ühe puudutusega valida — kassapidaja pidi summa käsitsi trükkima. Arve dialoogil oli juba
`cashSuggestions()`, kassa dialoog lihtsalt ei kasutanud seda; ka seal lõppes helper 4 väärtusel, seega
suure arve juures jäi järgmine rahatäht pakkumata.

Mõõdetud (T): 4 × Raamat = 63,96 € → sularaha 63,95 €. Enne: nupud 10 / 20 / 50 €, kõik alla summa.
Pärast: `Täpne 63,95 € · 65,00 € · 100,00 € · 200,00 €`; üks puudutus 100 € → tagasi 36,05 €.
Katvus: `tests_e2e/test_cash_suggestions_ui.py` (2 testi, sh 2,50 € korv ja 63,95 € korv).

Reegel edaspidi: **kiirsumma nupp ei tohi kunagi pakkuda summat, mis ei kata ostukorvi.**

### F2 · P1 · Kontor avaneb diagnostikavaatel ja 13 võrdse kaaluga sakki ühes reas

`static/office/office.mjs` `TABS` on üks lame massiiv: Kooskõla, Vahetused, Ülekanded, Kaod,
Tooted ja hinnad, Töötajad, Kohad ja kassad, Seadmed, Lauad, Köögid, Kassa seaded, Tegevuste logi,
Võrguühenduseta kirjed. Vaikeväärtus on `recon` ehk **kooskõla kontroll** (K, T: ekraanipilt).

Tagajärg: juhataja, kes avab kontori hommikul, maandub diagnostikatööriistale, mitte päeva seisu.
Iga kord tuleb 13 sildist uuesti otsida, sest rühmad puuduvad: päevatöö (Vahetused, Ülekanded, Kaod),
kaubad (Tooted ja hinnad, Kohad, Lauad, Köögid) ja seadistus (Töötajad, Seadmed, Kassa seaded) on
samas reas. Telefonis kerib riba külgsuunas (see on `test_ergonomics.py`-s teadlikult lubatud).

Ettepanek (ei ole selles PR-is tehtud — muudab seda, mida kasutaja näeb): **„Täna" avavaade**
(päeva müük, avatud sahtlid, avatud arved, lahendamata kood, kooskõla olek) + rühmitatud navigatsioon
Päev / Kaubad / Seaded. Lubadus: päeva number on **1 puudutuse** kaugusel; ükski praegune sakk ei kao.

### F3 · P2 · Kaardimakse maksab ühe puudutuse rohkem kui vaja

LAB-uuring (PR #202, `research/till-lab-comparison.md`) mõõtis: kaardinupp ei näita summat ja pärast
seda tuleb veel `#bill-confirm`. Sama järeldus kehtib siin; **ei dubleeri** — teostus kuulub LAB UX-1
järgi eraldi PR-i. Tingimus: päris terminali korral peab kinnitus jääma (terminal kinnitab ise).

### F4 · P2 · Puuduvad lemmikud ja „viimati müüdud"

Kassas on kategooriad ja otsing (`/`), aga mitte ühtegi ühe puudutuse kiirvalikut suure menüü jaoks.
LAB UX-3 pakub müügi põhjal tuletatud lemmikuid — õige suund: **mitte käsitsi seadistatav**, vaid
müügiandmetest. Selles audit ei tehta uut ettepanekut; vajab serveri agregatsiooni ja oma PR-i.

### F5 · P2 · Arve sularaha-kiirvalik lõppes 4 väärtusel (parandatud F1-ga koos)

Sama `cashSuggestions()` helper: `out.length >= 4` peatas tsükli enne järgmist rahatähte. Nüüd on
järjekord „täpne → ümardatud 5 € → rahatähed" ja lagi 5, seega 62,20 € arve pakub 65 / 100 / 200 €.
Katvus: sama testifail (arve dialoog kasutab sama helperit).

### F6 · P2 · Kaks navigatsioonimudelit ühes tootes

Kassa kasutab vasakut ikooniriba (Kiirmüük, Lauad, Köök, Väljastus, Vahetus), kontor ülemist
sakkide riba. Disainitokenid on ühised (`one/styles.css` + `integration.css` + `office.css`) — hea —,
aga **liikumise mudel ei ole**. Ettepanek: kontor kasutab sama vasakut riba rühmadega (F2), nii et
„kus ma olen" küsimus on mõlemas rakenduses sama koha peal.

## 4. Puudujääkide register turu töövoogude vastu

Iga rida: parim teadaolev töövoog (D) → AXAR-i olek → kellel töö → järgmine samm.
AXAR ei kopeeri neid; iga rida ütleb, **mida AXAR teeb teisiti**.

| Valdkond | Turu muster (D) | AXAR täna | Omanik / järgmine samm |
|---|---|---|---|
| Kassa leidmine | Toast/Square: lemmikud + otsing + triipkood | kategooriad + otsing; lemmikud puuduvad (F4) | LAB UX-3 → eraldi PR |
| Kaardimakse | Square: üks puudutus, summa nupul | kaks sammu (F3) | LAB UX-1 → eraldi PR |
| Arve jagamine | Toast: külalise kaupa, värvid | laudade kaupa liigutamine (#129) | LAB UX-2 → eraldi PR |
| Köök | MICROS/Toast: käigu kaupa, ooteaja värv | käigud ✅, ooteaja värv puudub | LAB UX-4 |
| Ost ja ladu | MarketMan/R365: arve → retsept → tegelik kulu | ✅ tugev (PR #196–#199) | #60 P1 jätkub |
| Retsept ja omahind | MarketMan: kulu müügihetkel, mahakandmine eraldi | ✅ (bistroo päev, #196) | hoida |
| Töötajad | Lightspeed: rollid, PIN, vahetuse aruanne | ✅ PIN + rollid + vahetus | hoida |
| Finants | Odoo: pearaamat, pangasobitamine | müük → sündmus → järjekord; **saatja puudub** (R8) | #60 P1/P4, omaniku otsus |
| Kontori avavaade | Lightspeed/Toast: „Täna" ülevaade | avaneb kooskõlal, 13 sakki (F2) | **see audit, U2** |
| Võrguühenduseta | (enamikul nõrk) | ✅ outbox/inbox, karantiin | hoida — see on eelis |

## 5. Järjekord ja mõõdetavad vastuvõtukriteeriumid

| Lõik | Sisu | Vastuvõtt (mõõdetav) | Sõltuvus |
|---|---|---|---|
| **U1** (see PR) | Kiirsummad ei ole lõks; kassa ja arve kasutavad sama helperit | ✅ 63,95 € korv: 0 nuppu alla summa, 100 € ühe puudutusega; 2 e2e testi | — |
| U2 | Kontori „Täna" + rühmitatud navigatsioon | päeva müük 1 puudutuse kaugusel; 13 sakki alles; klaviatuuriga läbitav; e2e 390 px ja 1366 px | F2 otsus (omanik) |
| U3 | Kaart ühe puudutusega, summa nupul | kaardimüük 3 puudutuseni (praegu 4); terminali kinnitus säilib | LAB UX-1, terminali liides |
| U4 | Lemmikud müügiandmetest | top-8 toode ≤1 puudutus; seadistust pole vaja; tühi ajalugu → kategooriad | serveri agregatsioon |
| U5 | Arve jagamine külalise kaupa | laud, 3 toodet, 2 külalist: 18 → 13 puudutust | LAB UX-2, serveri osamakse |

Iga lõik: oma PR, oma test, enne/pärast mõõt samal SHA-l. Ükski ei muuda raha- ega õigusreeglit.

## 5a. Järeltegevus: arvete logi ja numbrid kontoris

Omaniku järgmine ülesanne (19.12): arved, arve number ja arvete logi kontorist ligipääsetavaks.
Tehtud eraldi PR-is: kontori vahekaart **Arved** + lugemisliides `GET /api/v1/admin/sales`
(filtrid, otsing numbri järgi kõigist päevadest, detail koos kreeditarvete ja tšekikoopiaga,
CSV, kassade seeriate haldus ja päeviku kontroll). Täpsem kirjeldus: `docs/INVOICE_LOG.md`.
F2 („Täna" avavaade + rühmitatud navigatsioon) jääb endiselt omaniku otsuseks.

## 6. Mida see audit ei tõenda

- **Päris kasutajaid ei testitud.** Ükski puudutuste arv ei ole inimese proov.
- Kontorit nähti ainult demo-identiteediga; päris parool + TOTP sisselogimist ei läbitud.
- PostgreSQL-i, päris terminali, printerit ega pangaühendust ei käivitatud.
- F2, F3, F4, F6 on **ettepanekud**, mitte tehtud töö. Ainult F1 ja F5 on koodis.
