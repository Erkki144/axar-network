# AXAR TOITLUSTUSE DNA — terviklik ahel ja selle rakendamine

Omaniku ülesanne 19.12.2026: „Täiusta ahelat, kõik nähtud ja töö väljad, mõtlemine iga väikseima asja peale. Totaalne
toitlustus DNA ja selle implementeerimine.“

See on BLUEPRINTi osa, mitte uus backlog. Iga lünk viitab olemasolevale PR-ile või [`DELIVERY_ROADMAP.md`](../DELIVERY_ROADMAP.md)
sammule. Invariandid: [`CORE.md`](CORE.md). Mõõdetud nupu → õiguse → tabeli kaart: [`ELUPUU.md`](ELUPUU.md).
**Kood + test on tõend.** Kui see fail ja kood lähevad lahku, kehtib kood ning see fail parandatakse.

**Seis** on loetud koodist `main` @ `cabb04d` ja avatud mustand-PR-idest 19.12.2026 (tõendi tase **K**, mitte iga rida pole testiga üle
kontrollitud):

| Märk | Tähendus |
|---|---|
| ✅ | olemas `main`-is (tabel/teenus + testid) |
| 🟡 | mustand-PR-is või osaliselt |
| ❌ | puudub |
| ❓ | kontrollimata, vajab kinnitust |
| ⚖ | maksu- või õigusreegel: vajab raamatupidaja/EMTA kinnitust enne koodi |

---

## 1. Üheksa geeni (kehtivad igas lülis, eranditeta)

| # | Geen | Mida see tähendab praktikas | Kuidas kontrollitakse |
|---|---|---|---|
| G1 | **Üks tõde, muutumatu** | Raha- ja kogusekanded on ainult lisatavad. Parandus on uus vastukanne, mis viitab algsele. Kustutamist pole. | append-only ORM-kaitse, `axar_app` ilma DELETE-ta (#194), R-reeglid |
| G2 | **Ühekordsus** | Iga toiming kannab idempotentsusvõtit või unikaalset viidet. Topeltpuudutus, kadunud vastus, korduv sündmus ja võrgukatkestus ei loo teist kannet. | unikaalsed viited, `test_offline_sync`, `test_events` |
| G3 | **Hetke versioon** | Dokument fikseerib oma hetke hinna, retsepti, maksumäära, ühiku ja lao. Hilisem muudatus ei muuda ajalugu. | `sale_consumption_plans` (V03), `price_versions`, `tax_rates` |
| G4 | **Päritolu** | Iga sent ja gramm teab, kust ta tuli: tarnija rida → ladu → pooltoode → müügirida → tagastus. Kui päritolu pole tõendatav, jääb see avatud erandiks, mitte oletuseks. | #198 hinnavahe jälg, `late_cost_shares` |
| G5 | **Tasakaal** | Kogus: sisse − välja = saldo. Raha: igal kandel on vastaspool (ladu ↔ kulu ↔ võlg ↔ raha). Ümardus on kumulatiivne, viimane sent sulgeb. | R10, `reconcile.py` |
| G6 | **Suletud ring füüsilise tõega** | Süsteem võrdleb end regulaarselt reaalsusega: inventuur, kassa loendus, pank, tarnija saldo. Vahe on nähtav ja põhjendatud kanne. | R1 (sahtel); inventuur 🟡 #193; pank 🟡; tarnija ❌ |
| G7 | **Õigus + audit** | PIN = isik. Kassa on seadmega seotud. Kassa- ja kontoriõigused on eraldi. Kõrge riskiga toiming vajab teise inimese kinnitust. Iga muudatus jätab „oli/sai“ jälje. | #81, `realms.py`, `auth_events`, `approvals` |
| G8 | **Erandipõhine kasutus** | Üks sisestus, õige seos ja arvutus tehakse automaatselt. Kasutaja näeb ainult erandit (tundmatu kaup, hinnavahe, puudujääk). Iga nupp teeb mõõdetud ja testitud toimingu. | klikimõõtmine `tests_e2e/test_ergonomics.py`, UX-4/5 |
| G9 | **Töötab ühenduseta** | Kassa müüb ka ilma võrguta. Keskserver otsustab. Lokaalne päevik ühtlustub täpselt üks kord. Võrguta tehtu on märgistatud. | `device_journal`, `test_72h_offline…`; #81 offline-õiguste lünk ❌ |

---

## 2. Põhiobjektid (nimisõnad)

Iga objekti juures: võtmeväljad, reeglid ja seis. Väljad on minimaalne tõde. UI võib näidata rohkem, kuid ei tohi omada eraldi tõde.

### 2.1 Organisatsioon ja ligipääs

| Objekt | Võtmeväljad | Reeglid | Seis |
|---|---|---|---|
| Üürnik / ettevõte | id, nimi, reg.kood, KMKR nr, valuuta (EUR), ajavöönd (Europe/Tallinn), **äripäeva vahetuse kellaaeg** | RLS isoleerib kõik. Ettevõtete vahel ühist laoseisu pole. Grupp (mitu firmat) on aruandluse vaade. | ✅ üürnik + RLS; ❓ mitu juriidilist isikut ühe omaniku all |
| Koht (location) | nimi, aadress, avamisajad, vaikimisi ladu, müügiladu | Kassa kuulub täpselt ühte kohta. Müük võtab kauba koha müügilaost. | ✅ |
| Kassa / seade | kood, koht, seadme sidumine (ühekordne kood), printer, terminal, offline-limiit | Kassa ID tuleb serverist, mitte brauserist. Sidumata seade ei müü. | ✅ #81 |
| Töötaja | nimi, PIN (räsi), rollid koha kaupa, kassaõigused, kontoriõigused, tagastuslimiit | PIN on unikaalne üürniku piires. PIN-i ei logita. Rolli muutus mõjub järgmisel toimingul, ka offline-kassas (lünk). | ✅; offline-tühistus ❌ (#81) |
| Roll | õiguste hulk (kassa ≠ kontor), ulatus (koht/üürnik) | Minimaalne õigus. Omanikuõigus eraldi. | ✅ |

### 2.2 Kaup ja retsept

| Objekt | Võtmeväljad | Reeglid | Seis |
|---|---|---|---|
| **Laokaup** (Item) | SKU, nimi, liik (tooraine / pooltoode / edasimüük / pakend), **baasühik** (kg/l/tk), rühm, aktiivne, allergeenid, säilitustingimus | Baasühik ei muutu pärast esimest liikumist (muutus = uus kaup + teisendus). Kogused hoitakse mikroühikutes, mitte ujukomana. | ✅ liik, ühik, rühm 🟡 #200; allergeenid ❌; säilitus ❌ |
| **Pakend / ühikuteisendus** | kaup, tarnija, pakendi nimi („kast 6×1 l“), kordaja baasühikusse, tarnija kood, vöötkood | Ost ja vastuvõtt käivad pakendis, ladu baasühikus. Teisendus on versioon (pakend muutub ⇒ uus rida). | 🟡 #196, #197 |
| **Retsept** | müügitoode või pooltoode, versioon, kehtib alates, read (kaup, **bruto** kogus, **neto** kogus või kaoprotsent), väljatulek partii kohta, valmistusaeg, jaam | Retsepti muutus = uus versioon, vana ei muutu. Müük kasutab müügihetke versiooni (avatud arve: maksmise hetk, omaniku otsus #69). Allergeenid arvutatakse ridadest, mitte ei sisestata käsitsi. | ✅ versioon, väljatulek; ❌ bruto/neto kadu, allergeenide päritolu |
| Pooltoode | laokaup (liik pooltoode) + tootmisretsept | Tootmine: tooraine välja, pooltoode sisse **sama väärtusega** (+ tööjõu/kulu reegel, kui otsustatakse). | ✅ tootmispartii |
| Laogrupp | puu (≤ 6 taset), arhiveeritakse, mitte ei kustutata | Grupi muutus ei muuda laoseisu, väärtust ega ajalugu. | 🟡 #200 |

### 2.3 Müük

| Objekt | Võtmeväljad | Reeglid | Seis |
|---|---|---|---|
| **Müügitoode** (Product) | SKU, nimi, lühinimi (nupp), liik (tava / avatud hind / kinkekaart / süsteem), maksukategooria, **laoseos** (puudub / laokaup / retsept), köögijaam, kirjeldus | Müügitoode ≠ laokaup. Üks laokaup võib olla mitme müügitoote taga ja üks müügitoode mitmes menüüs. | ✅ |
| **Variant / modifikaator** | alus, valik („suur“, „ilma sibulata“, „+juust“), hinnamuutus, **laomõju** (lisab või eemaldab retseptirea), kohustuslik/valikuline, min/max | Modifikaator muudab nii hinda kui ka laotarbimist. „Ilma“ ei tohi laost võtta. Köögipilet näitab modifikaatorit selgelt. | 🟡 variant (`stock_source`); ❌ modifikaatorid laomõjuga |
| Menüü / müügikoht (G2) | menüü, ekraan, nupu paigutus, müügikoht, ajavahemik | Toote koht menüüs ei mõjuta ladu ega raamatupidamist. | ✅ `product_groups`; ❓ G2 otsus |
| Hind | toode, hinnakiri, summa (KM-ga), kehtib alates/kuni, **teise inimese kinnitus** | Hinnamuutus kehtib uutele ridadele. Avatud arve rida hoiab oma hinda (⚖ / omaniku reegel). | ✅ `price_versions`, ettepanek + kinnitus |
| Maksumäär | kategooria, määr, kehtib alates | Määra muutus on uus versioon. Müük fikseerib määra. | ✅ `tax_rates` |
| Laud / saal | saal, laud, kohad, kuju | Üks avatud arve laua kohta või mitu (jagatud). Ümbertõstmine on logitud. | ✅ floor map, `order_line_moves` |
| Köök / jaam | jaam, printer/ekraan, marsruut kassast | Iga rida jõuab täpselt ühele jaamale. Jaama rike = nähtav hoiatus. | ✅ |

### 2.4 Osapooled ja raha

| Objekt | Võtmeväljad | Reeglid | Seis |
|---|---|---|---|
| Tarnija | nimi, reg.kood, KMKR, maksetähtaeg, IBAN, tarnepäevad, tarneaeg päevades, min tellimus | IBAN-i muutus = kõrge risk (pettus): teise inimese kinnitus. | ✅ põhi; ❌ IBAN, tähtaeg, tarnepäevad |
| Klient (B2B) | nimi, reg.kood, KMKR, e-arve aadress, maksetähtaeg, krediidilimiit | Isikuandmed minimaalsed (GDPR). | ✅ kliendiarved (R12) |
| Kinkekaart / ettemaks | kood, saldo, kehtivus, väljastanud koht | **Müük ei ole tulu, vaid kohustus.** Kasutamisel liigub kohustus tuluks. ⚖ Mitmeotstarbelise kinkekaardi KM tekib kasutamisel. | 🟡 toote liik `gift_card`; ❓ kohustusena arvestus |
| Kontoplaan | konto, liik, KM-kood, vastavus ekspordile | Iga sündmuse liik → kontod on seadistus, mitte kood. | ❌ (praegu eksport järjekorda) |

---

## 3. Ahel: 14 lüli

```mermaid
flowchart LR
  subgraph H[Hange]
    L1[1 Vajadus ja ostutellimus] --> L2[2 Vastuvõtt] --> L3[3 Ostuarve] --> L4[4 Tarnija maksmine]
  end
  subgraph S[Ladu ja köök]
    L5[5 Ladu: siire, inventuur, maha] --> L6[6 Retsept ja tootmine]
  end
  subgraph M[Müük]
    L7[7 Menüü ja hind] --> L8[8 Tellimus ja laud] --> L9[9 Köök] --> L10[10 Makse]
    L10 --> L11[11 Tagastus ja korrektuur]
    L10 --> L12[12 Vahetus ja päev]
  end
  subgraph F[Finants ja juhtimine]
    L13[13 Finants: KM, pearaamat, pank] --> L14[14 Juhtimine: erandid ja analüüs]
  end
  L2 --> L5
  L3 --> L5
  L6 --> L5
  L8 -- müügi tarbimisplaan --> L5
  L11 -- lattu / maha --> L5
  L4 --> L13
  L12 --> L13
  L5 -- laoväärtus, kulu --> L13
  L5 -- inventuur = füüsiline tõde --> L14
```

Iga lüli juures on samad lõigud: **kes ja millal**, **sammud** (minimaalsed klikid), **väljad**, **olekud**, **kanded** (kogus / raha / sündmus),
**äärmusjuhud**, **kontroll** ja **seis → järgmine samm**.

### Lüli 1 — vajadus ja ostutellimus

- **Kes:** kokk / laojuht, kontor. **Millal:** tarnepäeva eel.
- **Sammud:**
  1. Süsteem pakub koguse: sihttase − laoseis − teel olev + prognoositav kulu kuni järgmise tarneni, ümardatud pakendini.
  2. Kasutaja parandab ainult erandeid.
  3. Kinnita.
  4. Saada tarnijale (e-post/PDF/e-arve).
- **Väljad:** tarnija, tarnekuupäev, ladu, read (kaup, pakend, kogus, oodatav hind), märkus.
- **Olekud:** mustand → kinnitatud → saadetud → osaliselt vastu võetud → täielikult vastu võetud / suletud / tühistatud.
- **Kanded:** puuduvad (tellimus ei muuda ladu ega raha). Sündmus `purchase.order.sent`.
- **Äärmusjuhud:** tarnija muutis hinda; pakendit enam pole; tellimus saadeti kaks korda (idempotentsus); tarnepäev on püha.
- **Kontroll:** iga vastuvõtt viitab tellimusele või on põhjendatud „ilma tellimuseta“.
- **Seis:** ❌. **Järgmine:** laine 2 (punkt 6). Eeldus: #196 pakendid.

### Lüli 2 — vastuvõtt

- **Kes:** laojuht / kokk. **Millal:** kauba saabumisel, uksel, telefoniga.
- **Sammud:**
  1. Vali tellimus (või skaneeri saateleht).
  2. Read on eeltäidetud. Iga rea kohta OK / puudu / kahjustatud / üle.
  3. Märgi temperatuur (külmkaup).
  4. Märgi partii ja säilivus (kui kaup seda nõuab).
  5. Kinnita.
- **Väljad:** saatelehe nr, kuupäev, ladu, read (tarnija nimetus/kood → AXAR kaup, pakend, tellitud, saabunud, hind saatelehel, partii, säilib kuni, temperatuur).
- **Olekud:** mustand → kinnitatud (muutumatu) → (pretensioon avatud → lahendatud).
- **Kanded:**
  - Kogus: saabunud × pakend → laosisse.
  - Raha: laoväärtus saatelehe hinnaga (ajutine hind).
  - Puudujäägi pretensioon on tarnija nõue, mitte laokanne.
- **Äärmusjuhud:**
  - tundmatu tarnija kood → õpitakse ainult kinnitusega (#197);
  - 0 saabunud ei lähe arvele (#199);
  - saabus rohkem kui telliti;
  - asenduskaup;
  - pandipakend ⚖;
  - külmkaup üle lubatud temperatuuri → tagasi.
- **Kontroll:** R10. Pretensioonid on avatud kuni lahendamiseni.
- **Seis:** ✅ saateleht; 🟡 rida-realt #199, nimetus/kood #197; ❌ temperatuur, partii/säilivus.

### Lüli 3 — ostuarve

- **Kes:** kontor / raamatupidaja.
- **Sammud:**
  1. Arve saabub (e-arve / PDF / käsitsi).
  2. Süsteem sobitab tellimuse, saatelehe ja arve (3-way match).
  3. Kui kõik klapib, kinnitab süsteem ise. Kasutaja näeb ainult vahesid.
- **Väljad:** arve nr, kuupäev, maksetähtaeg, read, KM, transport/lisakulu ja selle jaotusreegel, viide saatelehele.
- **Olekud:** saabunud → sobitatud / vahega → kinnitatud → (kreeditarve).
- **Kanded:**
  - Kogust uuesti ei kanta.
  - Hinnavahe järgib kaupa: laos olev osa → laoväärtus, müüdud osa → kulu, siirdatud/toodetud osa → sinna, tõendamatu osa → avatud hinnavahe (#198).
  - Ostuvõlg tarnijale (lüli 4).
- **Äärmusjuhud:**
  - arve enne saatelehte;
  - arve mitmele saatelehele;
  - kreeditarve;
  - transport jaotub kaalu või väärtuse järgi;
  - KM ümardus rea vs arve tasemel ⚖;
  - arve teises valuutas;
  - sama arve nr kaks korda;
  - müük → arve → tagastus (#198, lahendatud `3810bff`).
- **Kontroll:** iga saateleht saab arve (avatud saatelehtede nimekiri). Avatud hinnavahe ootab finantsotsust.
- **Seis:** ✅ arve sobitamine; 🟡 hinnavahe jälg #198; ❌ kreeditarve (`test_golden_path` xfail #48), 3-way match tellimusega, mitme saatelehe arve.

### Lüli 4 — tarnija maksmine (ostuvõlad)

- **Sammud:**
  1. Maksmisele tulevad arved tähtaja järgi.
  2. Koosta maksefail (pain.001) → pank.
  3. Panga väljavõte sobitatakse automaatselt.
- **Väljad:** arve, summa, tähtaeg, IBAN, makse kuupäev, osamakse.
- **Olekud:** maksmata → maksmisel → makstud / osaliselt / vaidlusel.
- **Kanded:** ostuvõlg ↓, pank ↓.
- **Äärmusjuhud:**
  - IBAN muutus (pettus);
  - ettemaks;
  - tasaarveldus kreeditarvega;
  - topeltmakse.
- **Kontroll:** tarnija saldo vs tarnija saldoteatis (G6).
- **Seis:** ❌. **Märkus:** päris pangaühendus on tasuline/omaniku otsus. Esimene samm on maksefail ja väljavõtte import.

### Lüli 5 — ladu: saldo, siire, inventuur, mahakandmine

- **Kes:** laojuht. **Millal:** iga päev (siire), kuu lõpp / nädal (inventuur), jooksvalt (maha).
- **Sammud:**
  - **Siire:** vali kaubad → sihtladu → kinnita. Lähteladu −, sihtladu + sama väärtusega.
  - **Inventuur:** külmuta hetk → loe (telefon, riiuli järjekorras, pakendis) → süsteem arvutab vahe → kinnita.
  - **Mahakandmine:** kaup, kogus, põhjus (riknenud, kukkus, personali toit, degusteerimine) → kinnita.
- **Väljad:** ladu, kaup, kogus, ühik/pakend, põhjus, foto (valikuline), inventuuri hetk.
- **Olekud:** inventuur: avatud → loetud → kinnitatud (muutumatu).
- **Kanded:**
  - Kogus ±.
  - Raha: keskmise omahinnaga.
  - Vahe → inventuuri kulu (eraldi kontol, mitte müügikulu).
- **Äärmusjuhud:**
  - müük toimub inventuuri ajal (hetk + hiljem tulnud liikumised);
  - negatiivne laoseis (lubatud, märgistatud, viimase hinnaga);
  - samaaegne inventuur ja siire;
  - kaup loetakse kahes kohas.
- **Kontroll:** R10. Inventuuri vahe protsent kauba ja rühma kaupa (lüli 14).
- **Seis:** ✅ saldo, siire, maha (`losses.py`); 🟡 inventuur #193; ❓ inventuuri külmutatud hetk.

### Lüli 6 — retsept ja tootmine

- **Sammud:**
  - **Retsept:** read (kaup, bruto kogus), kaoprotsent või neto, väljatulek. Süsteem näitab omahinda, toidukulu % ja allergeene kohe (G8).
  - **Tootmine:** vali pooltoode → partiide arv → kinnita. Tegelik väljatulek on valikuline (erinevus = kadu).
- **Väljad:** versioon, kehtib alates, read, väljatulek, valmistusaeg, jaam, säilivus pärast valmistamist.
- **Kanded:**
  - Tootmine: tooraine − (keskmine omahind), pooltoode + (sama summa).
  - Kadu (tegelik < plaan) → tootmiskadu.
- **Äärmusjuhud:**
  - retsept retsepti sees (pooltoode pooltootes, sügavuspiir);
  - tsükkel (keelatud);
  - retsepti muutus avatud arve ajal (omaniku otsus: maksmise hetk);
  - asendus (S4, ootab otsust);
  - ühiku teisendus (1 tk muna ≈ 60 g);
  - kaal vs tükk.
- **Kontroll:** tootmise sisend = väljund väärtuses (R10).
- **Seis:** ✅ versioonid, väljatulek, tootmine; ❌ bruto/neto kadu, allergeenide arvutus, tegelik väljatulek; ❓ S4.

### Lüli 7 — menüü ja hind

- **Sammud:**
  - Toote kaart: nimi, hind, maksukategooria, laoseos (laokaup / retsept / puudub), jaam, menüüd.
  - Hinnamuutus: ettepanek → teine inimene kinnitab → kehtib alates.
  - Ajastatud hind (lõunamenüü, happy hour): reegel, mitte käsitsi muutmine.
- **Väljad:** vt 2.3. Lisaks nähtavus kassas, „otsas“ märge (`product_availability`).
- **Kanded:** puuduvad. Hind on versioon.
- **Äärmusjuhud:**
  - sama toode kahes kohas eri hinnaga (hinnakiri);
  - avatud hind (summa sisestatakse, piir);
  - süsteemitoode (nt teenustasu);
  - toode ilma laoseoseta (teadlik valik, nähtav aruandes).
- **Seis:** ✅ hinnad, hinnakirjad, kinnitus, otsas-märge; ❌ ajastatud hinnareeglid, modifikaatorid; ❓ G2.

### Lüli 8 — tellimus ja laud

- **Sammud:**
  - **Leti müük:** toode → makse (mõõdetud: 4 puudutust).
  - **Laud:** laud → read (kursid, märkused, modifikaatorid) → saada kööki.
- **Väljad:** laud, külaliste arv, teenindaja, read (toode, kogus, hind fikseeritud, kurss, märkus, modifikaatorid, külaline/koht).
- **Olekud:** rida: lisatud → köögis → valmis → serveeritud → (tühistatud enne / pärast kööki).
- **Kanded:**
  - Tellimus ise ei muuda raha ega ladu.
  - Tühistus pärast kööki = jääk (põhjus, laomõju valikuline).
- **Äärmusjuhud:**
  - kaks kassat sama laua kallal (lukk/versioon);
  - laua ümbertõstmine;
  - jagamine külaliste vahel;
  - teenindaja vahetus;
  - laud jääb ööseks avatuks (äripäeva vahetus);
  - hind muutub avatud arvel.
- **Kontroll:** R11 (tellimused ja köök).
- **Seis:** ✅ laud, kursid, märkused, ümbertõstmine, tühistus; ❌ modifikaatorid, külaline/koht real; ❓ lauaarve jagamine ilma ümbertõstmiseta (LAB mõõtis −5 puudutust).

### Lüli 9 — köök

- **Sammud:** pilet ilmub jaama ekraanile või printerisse → alusta → valmis → (serveeritud).
- **Väljad:** jaam, laud, kurss, read, modifikaatorid, märkused, allergeeni hoiatus, ajatempel iga oleku juures.
- **Kanded:** puuduvad (ladu liigub müügiga). Jääk/tühistus köögis → mahakandmine.
- **Äärmusjuhud:**
  - printer või ekraan maas (taastumine, hoiatus kassas);
  - sama pilet kaks korda (idempotentsus);
  - kursi „kutsu välja“;
  - pikk ootamine (hoiatus).
- **Seis:** ✅ piletid, marsruudid, jaamad; ❌ ajastus (kursi sünkroon, valmistusajad), allergeeni hoiatus piletil.

### Lüli 10 — makse

- **Sammud:** summa nähtav makse nupul → üks puudutus maksab (LAB). Segamakse: summa → meetod → ülejääk.
- **Väljad:** meetod (sularaha / kaart / kinkekaart / arvele / segamakse), summa, saadud, tagasi, terminali viide, jootraha.
- **Olekud:** kaardimakse: algatatud → terminal vastas → kinnitatud / tagasi lükatud / **teadmata** (taastatakse, hilinenud heakskiit ei kao).
- **Kanded:**
  - Raha: kassa/terminal +, müügitulu + KM.
  - Kogus: müügi tarbimisplaan → ladu − (sündmus, ühekordne).
- **Äärmusjuhud:**
  - sularaha ümardus 5 sendini (ainult sularahaosale);
  - terminal vastab pärast aegumist;
  - võrk kaob makse ajal;
  - kinkekaardi osamakse;
  - jootraha ⚖ (kelle tulu, maksustamine);
  - arvele müük kliendile.
- **Kontroll:** R2, R3, R12.
- **Seis:** ✅ sularaha, kaart (mock), segamakse, arve kliendile; ❓ jootraha; ❌ päris terminal (omaniku otsus DELIVERY_ROADMAP §4), kinkekaart kohustusena.

### Lüli 11 — tagastus ja korrektuur

- **Sammud:** leia tšekk → read ja kogused → **saatus** (raha tagasi / lattu / maha + põhjus) → limiidi piires ise, üle limiidi teine juht PIN-iga.
- **Väljad:** algne müük ja rida, kogus, saatus, põhjus, meetod (algse makse järjekorras: kaart enne).
- **Kanded:**
  - Raha: algse meetodi kaudu tagasi.
  - Kogus: lattu algse omahinnaga + hilise arve osa (#198).
  - Maha → kahjum.
- **Äärmusjuhud:**
  - tagastus teises kassas või päeval;
  - tagastus pärast Z-i;
  - osatagastus (#195 sendijääk);
  - üle müüdud koguse (keelatud);
  - kaardi tagastus ebaõnnestub → sularahas;
  - offline-tagastus.
- **Kontroll:** R4, R9.
- **Seis:** ✅; 🟡 #195, #198.

### Lüli 12 — vahetus ja päev

- **Sammud:** ava sahtel (vahetusraha) → müük → sisse- ja väljamaksed põhjusega → X → loendus (nominaalide kaupa) → Z → sulge päev.
- **Väljad:** sahtel, avamissumma, liikumised, loetud summa, oodatud summa, vahe + põhjus, Z nr.
- **Kanded:** sahtli kanded. Vahe → kassavahe kulu/tulu.
- **Äärmusjuhud:**
  - päev üle südaöö (äripäev ≠ kalendripäev);
  - unustatud Z;
  - avatud lauad päeva sulgemisel;
  - kassapidaja vahetus vahetuse keskel;
  - offline-kassa sulgemine.
- **Kontroll:** R1, R15.
- **Seis:** ✅.

### Lüli 13 — finants

- **Sammud:**
  1. Päeva lõpus tekivad koondkanded automaatselt: müük kategooria ja KM järgi, maksed meetodi järgi, laokulu, mahakandmine, inventuurivahe, hinnavahe.
  2. Kanded eksporditakse raamatupidamisse.
  3. Pank sobitatakse.
  4. Periood suletakse (lukk).
- **Väljad:** konto, deebet/kreedit, KM kood, allikadokument, äripäev, periood.
- **Olekud:** kanne: koostatud → eksporditud → vastu võetud (välise süsteemi kinnitus) → periood lukus.
- **Äärmusjuhud:**
  - parandus suletud perioodi (ainult järgmisse perioodi, viitega);
  - KM määra muutus perioodi sees;
  - ekspordi topeltsaatmine (idempotentsus);
  - välise süsteemi tagasilükkamine.
- **Kontroll:**
  - R8 eksport;
  - KM aruande alus = müügi + ostu KM;
  - laoväärtus = laokonto saldo;
  - kassa + pank + terminal = laekumised.
- **Seis:** ✅ ekspordijärjekord, kliendiarved, pangatehingud; ❌ kontoplaani vastendus seadistusena, KM aruande alus, perioodi lukk; 🟡 välise kande kinnitus (#4).

### Lüli 14 — juhtimine

- **Erandite pilt (üks ekraan):**
  - kassavahed;
  - inventuurivahe üle piiri;
  - avatud hinnavahed;
  - avatud pretensioonid;
  - toidukulu % vs siht;
  - tühistused ja tagastused töötaja kaupa;
  - negatiivne laoseis;
  - ühtlustamata offline-kassa.
- **Analüüs:** teoreetiline vs tegelik toidukulu, menüü analüüs (kate × populaarsus), prognoos → tellimusettepanek ja personaliplaan.
- **Seis:** ✅ aruanded osaliselt; ❌ erandite ekraan, teoreetiline vs tegelik, prognoos.

---

## 4. Läbivad teemad

| Teema | Reegel | Seis |
|---|---|---|
| Äripäev | Ettevõtte ajavöönd. Päev vahetub seadistatud kellaajal (nt 05:00), mitte südaööl. Kõik aruanded on äripäeva järgi. | ✅ ajavöönd; ❓ seadistatav vahetusaeg |
| Ühikud | Mikroühikud (10⁻⁶) täisarvudena. Pakend → baasühik ainult teisenduse kaudu. Kunagi ujukoma. | ✅ |
| Raha | Sendid täisarvudena. Hinnad KM-ga. KM arvutus ühes kohas. Ümardus kumulatiivne. | ✅ |
| Samaaegsus | Lukud kindlas järjekorras. Tehing kas õnnestub või ei jäta midagi. Kaks kasutajat ei riku reeglit (#200). | ✅ |
| Offline | Kassa: müük, makse, köök, tagastus limiidiga. Kontor: ainult võrguga. Märgistus ja ühtlustus üks kord. | ✅; ❌ offline-õiguste tühistus #81 |
| Audit | Iga põhiandmete muutus: kes, millal, oli, sai. Iga rahakanne: kes ja millise PIN-iga. | ✅ |
| Seadmed | Printer, terminal, kaal, köögiekraan: rike on nähtav ja taastumine automaatne. | ✅ printer/terminal mock; ❌ kaal |
| Andmekaitse | Isikuandmed minimaalsed. Kliendiandmeid ei kasutata analüüsiks ilma alusta. Testides ainult sünteetilised andmed. | ✅ |
| Mitu ettevõtet | Iga ettevõte on eraldi üürnik. Grupivaade ainult aruandluseks. Ettevõtete vaheline müük = arve. | ❓ |
| Juurdepääsetavus | Piisavad puutealad, kontrast, klaviatuur kontoris, eesti keel vaikimisi. | ✅ ergonoomika audit `tests_e2e/test_ergonomics.py` (täpsed piirid seal) |

---

## 5. Väikseimad detailid — kontrollnimekiri

Iga uus lüli või muudatus läbib selle nimekirja. Vastus on test, mitte lause.

1. **Null ja tühjus:** kogus 0, summa 0, NULL vs 0, tühi rida, tühi dokument.
2. **Märk:** negatiivne hinnavahe, kreeditarve, negatiivne laoseis, tagastus.
3. **Ümardus:** sendijääk jaotuses, kumulatiivne osatagastus, KM rea vs dokumendi tasemel, sularaha 5 senti.
4. **Ühik:** pakend ↔ baasühik, tk ↔ kg, ühiku muutus pärast liikumist.
5. **Aeg:** äripäev üle südaöö, seadme vale kell, ajavöönd, kehtib alates / kuni piiril, suveaeg.
6. **Versioon:** hind, retsept või KM muutub avatud dokumendi ajal.
7. **Kordus:** topeltpuudutus, kadunud vastus, korduv sündmus, sama dokumendi nr kaks korda.
8. **Järjekord:** sündmused vales järjekorras, arve enne saatelehte, tagastus enne arvet ja pärast seda.
9. **Samaaegsus:** kaks kassat, kaks kontorikasutajat, inventuur + müük, arhiveerimine + liigutamine.
10. **Katkestus:** võrk, printer ja terminal makse ajal; krahh pärast commit'i; taaskäivitus.
11. **Õigus:** õiguse kaotus offline-kassas, teise juhi kinnitus, limiidid, teise üürniku andmed.
12. **Päritolu:** kas iga sent ja gramm on jälgitav algdokumendini; kas tõendamatu osa on avatud erand.
13. **Füüsiline tõde:** millise loenduse vastu see lüli kontrollitakse.
14. **Kasutaja:** mitu puudutust, mida kasutaja peab teadma, mis on vaikimisi, kuidas viga parandatakse.
15. **Maks / õigus ⚖:** kas reegel vajab raamatupidaja kinnitust (kinkekaart, jootraha, pant, personali toit, esindus).

---

## 6. Rakendamine: lained

Üks vertikaalne terviklõik korraga. Iga lõik on väike ja läbib [DELIVERY_ROADMAP §3](../DELIVERY_ROADMAP.md) valmisoleku definitsiooni:
sõltumatu oraakel, vana koodiga kukkuv test, PG + SQLite + brauser.

**Lõpu värav igal lainel:** fikseeritud seemnega simulatsioon (restoran + müügikohad, #60 18.12 suunis) jookseb läbi lainega lisatud
lülid. See lõpeb füüsilise tõe kontrolliga (inventuur, kassa, pank) ja kõik R-reeglid on rohelised.

| Laine | Sisu | Eeldus | Seis |
|---|---|---|---|
| **0** | Olemasolevad mustandid main-i: #193 → #195 → #196 → #197 → #199 → #200 → #198 (#201 integratsioon) | **omaniku ülevaatus ja merge** | 🟡 #201 vajab `3810bff` + `fbad4ec` |
| **1 — kauba tõde** | 1a retsepti bruto/neto ja kadu; 1b allergeenid kaubast → retsept → menüü/pilet; 1c modifikaatorid laomõjuga; 1d G2 müügitoode ↔ menüü ↔ müügikoht; 1e inventuuri külmutatud hetk | laine 0, G2 otsus | ❌ |
| **2 — hange** | 2a ostutellimus + tellimusettepanek (sihttase); 2b 3-way match; 2c kreeditarve (#48 xfail); 2d mitme saatelehe arve; 2e vastuvõtu temperatuur, partii ja säilivus | laine 0 (#196 pakendid) | ❌ |
| **3 — raha lõpp** | 3a kontoplaani vastendus seadistusena; 3b päeva koondkanded; 3c KM aruande alus; 3d perioodi lukk; 3e ostuvõlad + maksefail; 3f panga väljavõtte import ja sobitamine; 3g kinkekaart kohustusena | laine 0; ⚖ raamatupidaja | ❌ / 🟡 |
| **4 — juhtimine** | 4a erandite ekraan; 4b teoreetiline vs tegelik toidukulu; 4c menüü analüüs; 4d köögi ajastus | lained 1–3 | ❌ |
| **5 — klient ja kanalid** | 5a lauaarve jagamine külaliste vahel (LAB mõõtmine); 5b broneeringud; 5c Wolt/Bolt Food tellimused kööki ja lattu; 5d püsiklient; 5e QR-tellimine | lained 1–2; lepingud/kulud = omaniku otsus | ❌ |
| **6 — prognoos** | müügiprognoos → tellimusettepanek ja personaliplaan; tööaja arvestus | laine 4 andmed | ❌ |

Paralleelselt kehtivad: #81 offline-õiguste tühistus (G7/G9) ja päris kaarditerminal (omaniku otsus).

---

## 7. Omaniku otsused (ootavad)

| Otsus | Mõjutab | Soovitus |
|---|---|---|
| G2: kas müügi- ja menüüklassifikatsioon pärib laogrupi vaikimisi | lüli 7, laine 1d | **Ei päri.** Kolm eraldi puud (ladu / müük / menüü). Uuel tootel pakutakse laogrupi järgi vaikimisi väärtust, mille kasutaja kinnitab. Nii teevad CC5 ja Odoo. |
| S4: asendused | lüli 6 | Ainult avaldatud reegel: retsepti versioon, ühik, koht, allergeen, roll. Logitakse tegelik kaup. Vana dokumendi tagastus pöörab algset kannet. |
| #201 merge järjekord | laine 0 | PRIME 01:56 järjekord |
| Äripäeva vahetuse kellaaeg | lüli 12, 13 | 05:00, seadistatav koha kaupa |
| Kinkekaardi, jootraha ja pandi käsitlus ⚖ | lüli 10, 13 | raamatupidaja kinnitus enne koodi |
| Kaarditerminali pakkuja, pangaühendus | lüli 4, 10 | DELIVERY_ROADMAP §4 |

---

## 8. Kuidas see fail elab

- Iga PR, mis muudab mõnda lüli, uuendab selle lüli **Seis** rida (SHA või PR nr).
- Uus lünk lisatakse siia ja vastavasse lainesse, mitte eraldi nimekirja.
- ⚖ ridu ei implementeerita enne, kui kinnitus on issue's kirjas.
