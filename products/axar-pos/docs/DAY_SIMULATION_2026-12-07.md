# Päeva simulatsioon 07.12.2026: puudused, parandused ja puuduvad oskused

Omaniku palve: *luua objekt vaimusilmas, muuta konstruktsiooni, panna see
mõttes tööle, jälgida osade koostööd, otsida puudusi ja parandada; alles siis
ehitada.* Siin on selle töö tulemus.

## Meetod

1. **Mudel:** pärisserver koos päris sisselogimisega: seade, PIN, kontoris parool ja TOTP. Rollid:
   - kassapidaja Kati;
   - juht Mart;
   - omanik kontoris.
2. **Käivitus:** terve kohvikupäev läbiti päris brauseris. Iga sammu juures mõõdeti aega, tehti
   kuvatõmmis ning salvestati iga konsooli viga ja iga HTTP vastus koodiga ≥ 400.
3. **Vaatlus:** jälgisin, kus osad omavahel ei klapi. Näiteks lubas kassa tagastuse, mida server ei
   luba; kasutaja nägi tehnilist teksti; vale vastus jõudis brauseri konsooli.
4. **Parandus:** parandasin vead ja käivitasin sama päeva uuesti.
5. **Püsivaks:** päev on nüüd test `tests_e2e/test_day_simulation.py`, mis jookseb iga muudatusega.
   Normaalses päevas ei tohi olla ühtegi ebaõnnestunud päringut.

## Leitud puudused

| # | Mis juhtus simulatsioonis | Mõju | Seis |
|---|---|---|---|
| S1 | Kiirmüügis on ainult „Võta sularaha“. Kaardiga saab maksta ainult laua arvel. | Iga kaardiga maksev kiirmüügi klient. | **Parandatud (eraldi PR):** nupp „Kaart / ülekanne / jaga“ kiirmüügis, sama arvevoog kui laual |
| S2 | Kaardimüügil oli nupp „Tagasta…“. Juht sisestas PIN-i ja alles seejärel tuli inglisekeelne viga „only cash sales can be refunded…“. Juhi kinnitus kulus asjata. | Segadus kliendi ees, juhi aeg. | **Parandatud:** kaardi- ja ülekandemüügil pole tagastusnuppu, selle asemel on selgitus |
| S3 | Müükide nimekirjas ei olnud näha, kuidas klient maksis. | Juht ei saa vastata küsimusele „kas ma maksin kaardiga?“. | **Parandatud:** veerg „Makse“ |
| S4 | Tšeki laadimise veateade ütles „tšeki saab hiljem avada juhi vaatest“, aga sellist nuppu polnud. | Lubadus, mida süsteem ei täitnud. | **Parandatud:** nupp „Tšekk“ (koopia) igal müügil |
| S5 | Kassapidaja nägi vahekaardil „Juht“ punast keeldu „Päevaaruannet näeb ainult juht“, kuigi ta pidi sealt vahetuse sulgema. | Hirmutav ja vale sõnum. | **Parandatud:** vahekaart on nüüd „Vahetus“; kassapidaja näeb oma vahetuse summasid |
| S6 | Kassa vahega sulgemisel küsiti juhi PIN-i alles pärast ebaõnnestunud katset (403). | Üks asjatu vajutus ja segadus. | **Parandatud:** PIN-i küsitakse kohe, kui loetud summa erineb oodatust |
| S7 | Iga kassa käivitusel tuli konsooli 404 (`/sync/status` keskserveris). | Varjab päris vigu. | **Parandatud:** server vastab `{"edge": false}` |
| S8 | Tegevuste logis olid id-d ja tehniline tekst: `approval=4c7f…`, `location=1 register=1`, `roles=['manager']`, `kassad: [1, · 2]`. | Logist pole kasu. | **Parandatud:** „asukoht: Kesklinna kohvik · kassa: Kassa 1“, „rollid: juht“, „kassad: Kassa 1, Kassa 2“ |

## Konstruktsiooni muutus: kaardimakse kiirmüügis (S1)

Kaardimakse on asünkroonne. Terminal võib vastata hiljem või üldse mitte, ja
selle olekut hoiab tellimus. Kiirmüügil tellimust ei ole. Võimalused, mida
kaalusin:

- **A. Tellimus ilma lauata:** `orders.table_id` muutub tühjaks lubatuks. Seda puudutavad
  kooskõlakontroll R11, sündmused ja võrguühenduseta sünkroonimine. Suur risk.
- **B. Eraldi `/sales/card`, mis kutsub terminali otse:** see dubleerib juba testitud
  terminalivoo ja selle taastamise. Kahe koodiga on topelt võimalusi eksida.
- **C. Igal kassal üks peidetud „kiirmüügi laud“:** kaardimakse kasutab sama arvevoogu, mis
  on juba testitud: jagatud arve, kadunud vastus, keeldutud kaart ja taastamine. Kassal on
  korraga üks klient ja laual on korraga üks avatud tellimus, seega need sobivad kokku.

**Valik: C.** Vaja on väikest migratsiooni (lauale lipp „peidetud“), laudade
vaate filtrit ja nuppu „Kaart“ kiirmüügis. See tuleb eraldi PR-ina koos
simulatsiooniga, et seda saaks enne põhiharusse viimist eraldi läbi
mängida.

**Tehtud:**
- migratsioon `0014` (`dining_tables.kind`, `register_id`);
- `POST /api/v1/registers/{id}/express-order` (ainult kassa realm, kassa ja asukoha kontroll);
- laudade nimekiri ei näita kiirmüügi lauda;
- kassas nupp „Kaart / ülekanne / jaga“.

Pärast tšekki tühjeneb ostukorv. Keeldutud kaardi korral jääb arve avatuks ja klient saab maksta uuesti
või teisiti. Testid:
- `tests/test_express_card.py` (SQLite ja PostgreSQL/RLS);
- brauseris `test_express_sale_paid_by_card_after_a_decline`;
- päeva simulatsioonis lisandus kiirmüük kaardiga.

## Puuduvad oskused ja anded

Need on asjad, mida kohvik pärisoperatsioonis vajab, aga mille peale pole
seni tuldud või mis pole veel valmis. Järjestus näitab, mida on vaja enne
esimest päris kliendipäeva.

### P1: enne esimest päris kliendipäeva

1. ~~**Kaardimakse kiirmüügis**~~ (S1): tehtud, vt allpool.
2. **Kaardi- ja ülekandemakse tagastus** terminali või panga kaudu. Praegu saab kassast tagastada
   ainult sularaha.
3. **Päeva sulgemine (Z-aruanne) ja vahearuanne (X):** kõik kassad, summad makseviiside ja
   käibemaksumäärade lõikes, prinditav ja hiljem vaadatav.
4. **Tšekiprinter (ESC/POS) ja rahasahtli avamine.** Printer on kavas ühendada; vaja on
   adapterit ja printimise testi.
5. **„Otsas“ märge** tootele otse kassas, et teenindaja ei müüks seda, mida enam pole.
6. **Allahindlus ja hinnamuutus** kassas: põhjus, juhi kinnitus ja logi.
7. **Lisandid ja märkused** (piim, suurus, „ilma suhkruta“), mis jõuavad köögi tšekile.

### P2: esimese kuu jooksul

8. **Arve jagamine ridade kaupa;** laua ülekandmine ja laudade ühendamine.
9. **Jootraha** eraldi, nii et see ei lähe käibe hulka.
10. **Inventuur (laoloendus)** ja madala laoseisu hoiatus.
11. **Raamatupidamise eksport** (Merit, Directo, e-arve) ja käibedeklaratsiooni (KMD) andmed.
12. **Tööaja arvestus:** töötaja märgib PIN-iga töö alguse ja lõpu.
13. **Järelevalve:** häire omanikule, kui kassa on võrguühenduseta, töötleja jääb maha või varundus
    ebaõnnestub.

### P3: kasvamiseks

14. Kliendiekraan.
15. Püsikliendid ja kinkekaardid.
16. E-tšekk e-postiga.
17. Vene- ja ingliskeelne kasutajaliides.
18. **Koolitusrežiim:** harjutusmüük, mis ei lähe aruandesse.

### Arendusoskused, mida lisan töövõtetesse

- **Päeva simulatsioon igas muudatuses.** Tehtud: `test_day_simulation.py`.
- **Lõunatipu simulatsioon:** 3 kassat ja köök korraga, 30 klienti 10 minutiga. Mõõdame aega ja
  konflikte. *Järgmine.*
- **Häirete simulatsioon:** võrk kaob makse ajal, server taaskäivitub, terminal ei vasta. Osaliselt
  on see olemas, vt kokkujooksmise taastamise testid. Lisan selle päeva simulatsiooni sisse.
- **Kuvatõmmised telefoni ja tahvli laiusel** iga ekraani kohta, mida võrrelda enne ja pärast.
- **Ligipääsetavuse kontroll** (fookus, kontrast, ekraanilugeja tekstid) iga uue vaate juures.
- **„Lubadus = funktsioon“ kontroll:** iga kasutajale näidatud juhis („vajuta …“, „ava …“) peab
  viitama nupule, mis on päriselt olemas. S4 oli just selline viga.
