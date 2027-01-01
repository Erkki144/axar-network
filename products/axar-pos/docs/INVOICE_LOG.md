# Arvete logi ja arve numbrid kontoris (#60 P1-6)

Kontoris oli seni müükide ja arvete kohta ainult diagnostikavaate „Müügi teekond" (ühe müügi id
järgi) ning eraldi „Ülekanded" vahekaart. Iga päevane küsimus — *millised arved täna väljastati,
mis numbriga, mis olekus ja kas mõni on krediteeritud* — jäi kassasse või API-sse. See dokument
kirjeldab lahendust: **Arved** vahekaart kontoris ja seda toitev kirjutamata lugemisliides.

## 1. Mida arveks loetakse (olemasolev mudel, muutmata)

| Dokument | Mudel | Number | Märkus |
|---|---|---|---|
| Kassaarve | `Sale` (muutumatu) | `receipt_no` (kogu ettevõtte lünkadeta loendur) + `register_receipt_no` (kassa oma lünkadeta seeria) + `receipt_label` (nt `K1-000123`, kui kassal on prefiks) | luuakse üks kord, kui arve on kaetud; tagantjärele ei muudeta |
| Kreeditarve (tagastus) | `Refund` (muutumatu) | `refund_no` | viitab algsele arvele (`original_sale_id`); algse arve rida ei muudeta |
| Ülekandearve | `CustomerInvoice` | `invoice_no` + Eesti viitenumber `reference_no` | tekib ülekandega maksel; seotud müügiga `sale_id` kaudu, tasutakse pangareaga |
| Kassa päevik | `DeviceJournalEntry` | `seq` kassa voo kohta | räsiahelaga logi iga müügi ja tagastuse kohta; `verify` arvutab ahela andmebaasist uuesti |

Numbriseeria reeglid (ADR-0012 §3, muutmata): iga kassa seeria on lünkadeta ja number ei kordu
kunagi; prefiksiga seeria trükitakse tšekile, ilma prefiksita kehtib üldnumber. Seeria muudatus
(`PUT /api/v1/admin/registers/{id}/receipt-series`) ei luba järgmist numbrit viimasest
väljastatust väiksemaks ja logitakse sündmusena `receipt_series.changed`.

## 2. Turu võrdlus (lühidalt)

| Süsteem / allikas | Arve number | Arvete logi / otsing | AXAR teeb teisiti |
|---|---|---|---|
| Lightspeed Retail | müügi ID / tšekinumber kassapõhiselt | „Sales history" viimased 30 päeva, otsing ID või tšekikoodi skaneerimisega, olekumärgised (pooleli, soodustus, tagastus), vanemad müügid aruannete/klientide kaudu | AXAR-i logi katab kogu perioodi (kuni 366 päeva korraga) ja otsing leiab numbri järgi **kõigist päevadest** |
| Square | makse/tšeki ID | „Transactions": filtrid (kuupäev, makseviis, tüüp, olek, asukoht, töötaja), otsing tšeki ID / kaardi / kliendi järgi, CSV eksport | sama otsing ka ülekandearve numbri ja viitenumbri järgi; kreeditarve on eraldi dokument viitega algsele arvele |
| Toast | tšekinumber | Order Manager / Advanced Check Search, tühistatud maksete ja ridade aruanded, tühistatud tšeki kordustrükk eraldi aruandest | AXAR ei kustuta ega muuda arvet: tagastus on uus kreeditarve, mille number ja põhjus on logis näha |
| Odoo (raamatupidamine) | dokumenditüübi seeria, lünkadeta | arve loend filtritega, kreeditarve viitab algarvele | AXAR-il on lisaks kassapõhine seeria ja räsiahelaga päevik, mille saab kontorist ühe nupuga kontrollida |
| Eesti KM-arve nõue (EMTA) | unikaalne järjestikune number | arvel number, kuupäev, KM jaotus; kreeditarvel viide algarvele | arve read ja KM jaotus on müügi hetkel külmutatud; logi näitab iga rea KM-i ja kogu arve KM-i |

Allikad: Lightspeed „Searching for sales in Retail POS", Square „View and search transactions",
Toast „Reprint and Resend Receipts", EMTA „VAT accounting and invoices"; turu kirjeldus ka
`docs/discovery/sales.md` §1.

## 3. Mis lisandus

### 3.1 Kontori API (ainult lugemine)

`GET /api/v1/admin/sales` — kontori arvete logi. Kuulub automaatselt OFFICE realm-i
(`/api/v1/admin/` eesliide), seega kassa PIN-sessioon saab `403 wrong_realm`.

Päringu parameetrid:

| Parameeter | Tähendus |
|---|---|
| `date_from`, `date_to` | äripäevad (kaasa arvatud); vaikimisi tänane; kuni 366 päeva korraga |
| `receipt` | trükitud number: numbrid = üldnumber `receipt_no` **või** ülekandearve `invoice_no` **või** viitenumber; tekst = kassaseeria silt `receipt_label` või viitenumber (tõstutundetu). Otsing käib kõigist päevadest, nagu kassa tšekiotsing |
| `location_id`, `register_id` | müügikoht / kassa; teise koha haldaja saab `403`, tundmatu id `404` |
| `building_id` | hoone kõik müügikohad koos, nagu müügiaruandes (#32); koos `location_id`-ga loetakse iga koht üks kord. Juhataja, kellel on ainult osa hoonest, saab `403`; tundmatu või teise ettevõtte hoone `404`; tühjal hoonel arveid ei ole |
| `payment_method` | `cash` / `card` / `mixed` / `transfer` |
| `status` | `paid` (kehtiv) / `partially_refunded` / `refunded` |
| `limit` (1–500, vaikimisi 200), `offset` | lehitsemine; `totals` ja `total` katavad alati kogu filtri |
| `format=csv` | perioodi arved ja kreeditarved semikooloniga CSV-na, iga dokument omal real, kreeditarve miinusega (F76; UTF-8 BOM, kuni 10 000 arvet ja sama palju kreeditarveid, piiri ületamisel HTTP 413 ja faili ei väljastata) raamatupidajale; kui valitud koha või kassa seade ei ole pärast perioodi lõppu ühendust võtnud, lõpeb faili nimi `-poolik` (F211) |

Vastus sisaldab iga arve kohta: mõlemad numbrid ja sildi, aja ja äripäeva, koha ja kassa,
kassapidaja nime, makseviisi, neto/KM/kokku summad, oleku, kreeditarved (number, aeg, summa,
põhjus, makseviis, kinnitaja) ja seotud ülekandearved (number, viitenumber, olek, võlg, tähtaeg)
ning read KM-iga. Lõppsumma `totals` = sama filtri müük ja tagastused.

**Tagastus kuulub oma perioodi (F76).** Märtsi arve tagastus aprillis on aprilli kreeditarve: see on aprilli CSV-s
ja aprilli `totals.refunded_cents` sees ning märtsi summad ei muutu. Nii on perioodi CSV veeru „Kokku €“ summa sama
mis selle perioodi Z-aruannete neto. Arve real on kreeditarvete numbrid, mitte summa, et sama raha ei loetaks kaks
korda. Kreeditarve kuulub kassale, kus tagastus tehti. Numbri järgi otsides tulevad arve kõik dokumendid.
`credit_notes` on filtri kreeditarved koos algse arvega (`original`); kontor näitab neid, mille arvet loendis pole.
Veerud: „Tagastatud €“ asemel on „Algne arve“ ja lõppu lisandusid „Dokument“ ning „Äripäev“.

Moodul: `axar_pos/invoice_log.py` (puhas lugemine, sama muster nagu `losses.py`). Ühtegi uut
migratsiooni, raha-, KM- ega numbriloogika muudatust ei ole.

### 3.2 Kontori vahekaart „Arved"

`static/office/office-invoices.mjs`, ühendatud `office.mjs`-is (vahekaart „Arved" kohe
„Vahetused" kõrval):

- **Periood ja filtrid:** Alates/Kuni + kiirvalikud Täna / Eile / 7 päeva / See kuu; müügikoht,
  kassa, makseviis, olek. Kokkuvõte: arveid, müük, käibemaks, tagastatud.
- **Otsing numbri järgi** kõigist päevadest (üldnumber, kassaseeria silt, ülekandearve number
  või viitenumber).
- **Arve detail:** read koos KM-ga, kreeditarved põhjuse ja kinnitajaga, ülekandearve staatus,
  tšekikoopia (`receipt.txt`).
- **Asukohaga seotud kassafilter:** valitud müügikoha puhul näidatakse ainult selle koha kassasid. Kui
  varem valitud kassa ei kuulu uude kohta, tühistatakse kassafilter. „Tühjenda filtrid“ taastab tänase päeva.
- **Hoone (#32):** kui kohtadele on hoone määratud, saab valida hoone kõik kohad koos. Kassafiltris on siis ainult
  selle hoone kassad. Kui hoone on vahepeal tühjaks jäänud, näitab vaade jälle kõiki müügikohti.
- **Ühenduse viga:** säilivad valitud filtrid ja kuvatakse „Proovi uuesti“. Vana kokkuvõtet ei esitata
  eduka vastusena ning CSV on kuni eduka päringuni peidetud. Hilinenud, enam mitteaktiivse vaate vastus
  ei tohi uuema vaate andmeid asendada.
- **Laadi CSV** sama filtri arvetest ja kreeditarvetest.
- **Arve numbrid kassade kaupa:** iga kassa seeria (prefiks, järgmine number, viimane
  väljastatud) ja seeria muutmine (server keeldub numbri taaskasutamisest, logib muudatuse).
- **Kontrolli päevikut:** käsib serveril kassa räsiahela uuesti arvutada ja näitab tulemust.

Ligipääs: kontori sessioon (parool + TOTP); koha juht näeb ainult oma kohti. Kõik, mida ekraan
näitab, tuleb serverist; vahekaardi pealelaadimine ei salvesta midagi kliendis.

## 4. Testid ja kontroll

```bash
cd products/axar-pos
python -m pytest tests/test_invoice_log.py tests/test_invoice_log_auth.py   # 8 passed
python -m pytest tests_e2e/test_office_invoices_ui.py                        # 1 passed
python -m pytest tests_e2e/test_views_contrast_ui.py -k office               # 2 passed (1024 + 390 px)
python -m pytest tests_e2e/test_ergonomics.py                                # 2 passed (390 + 1366 px)
```

- `tests/test_invoice_log.py` — loend ja summad võrduvad päevaaruandega, seeria silt ja otsing
  kõigist päevadest, kreeditarved ja olekufiltrid (algne arve ei muutu), ülekandearve side ja
  otsing numbri/viitenumbri järgi, filtrid ja lehitsemine, vigane sisend (422/404), CSV,
  teise ettevõtte tühjus.
- `tests/test_invoice_log_auth.py` — päris sessioonid: kassa PIN-sessioon saab `wrong_realm`,
  koha juht näeb ainult oma kohta ja saab teise koha filtri eest `403`, teine ettevõte `404`.
- `tests_e2e/test_office_invoices_ui.py` — päris brauser: logi, otsing, detail, kreeditarve,
  tšekikoopia, filtrid, CSV allalaadimine, seeria muutmine (keeld + jõustumine uuel müügil),
  päeviku kontroll ja andmete tagasilugemine pärast lehe värskendamist.
- `test_views_contrast_ui.py` ja `test_ergonomics.py` käivad läbi kõik kontori vahekaardid,
  sealhulgas uue „Arved" vahekaardi (kontrast, 48 px puutealad, sildistatud väljad, ülevool).

## 5. Mida see ei sisalda / ei ole kontrollitud

- **Ei ole** hulgiarve (B2B) loomist, e-arve saatmist, PDF-i ega e-posti (P1-6 järgmised osad).
- **Ei ole** arvete muutmist ega kustutamist — müük ja tagastus on muutumatud dokumendid
  (kehtiv põhimõte); parandus on uus kreeditarve.
- Kontrollitud on SQLite-ga; PostgreSQL-i (`AXAR_TEST_PG`) ei käivitatud selles sessioonis.
- Päris kasutajaid, päris pangaühendust ega tootmisandmeid ei testitud; demo-identiteet on
  kontoris ainult arenduseks.
