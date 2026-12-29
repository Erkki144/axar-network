# Toode otsas ja vaba summa

Teine punkt Odoo ja Squarei õppetundide nimekirjast (07.12.2026).

## „Otsas“

* **Kassas:** menüü kohal on nupp **Märgi otsas**. Selles režiimis märgib
  toote puudutus selle otsas või toob selle tagasi müüki. Nupuga **Valmis**
  saab tagasi tavalisse müügirežiimi.
* **Mõju:** märge kehtib kogu kohale, st kõigile selle koha kassadele. Otsas
  toode on menüüs hall ja kannab silti „OTSAS“. Kui seda puudutatakse,
  ostukorvi midagi ei lisata ja kassa annab teate.
* **Server:** server ei luba otsas toodet uude kiirmüüki lisada ega arvel
  selle kogust suurendada (`409 sold_out`). Kui toode on arvel juba olemas,
  saab arve siiski tasuda. Sama koha teised kassad näevad märget kohe
  (sündmus `catalog.availability.changed`, F79); kui reaalajas ühendus on maas,
  siis ühenduse taastumisel või vaate vahetamisel.
* **Andmed:** tabelis `product_availability` on rida seni, kuni toode on
  otsas. Rahaga see ei ole seotud. Tegevuste logisse kirjutatakse
  `product.sold_out` ja `product.available`.
* **API:** `PUT /api/v1/registers/{id}/sold-out {product_id, sold_out}`
  (kassa piirkond, ainult oma kassa). Kassa tootenimekiri näitab
  `sold_out`.

## „Jääb 4“: mitu veel saab

* **Kassas:** kui kaupa jätkub kuni 10 portsjoniks, on toote nupul arv, nt „Jääb 4“, või „Laos 0“.
  Midagi vajutada ega seadistada ei ole vaja. Arv arvestab juba ka käesolevat ostukorvi.
* **Arvutus (server, `axar_pos/portions.py`):** selle koha müügilao seis, millest on maha võetud kõigi laudade
  avatud arved, makstud, aga laost veel võtmata müügid ja ostukorv. Määrab kaup, mida on kõige vähem.
  Köögis tehtud poolvalmistis loeb nii palju, kui seda on valmis tehtud.
* **See on nõuanne:** müüki ei keelata, sest kaup võib olla köögis enne, kui arve on sisestatud. Müügi peatab
  „Märgi otsas“.
* **Kui ei tea, siis ei ütle:** kaup, mida selles laos pole kunagi vastu võetud, ei anna arvu. Kui ühendus
  katkeb, kaob arv nupult. Oma serveriga kassas (ilma laota) arvu ei ole.
* **API:** `GET /api/v1/registers/{id}/left?basket=toode:kogus,…` ainult loeb.

## Vaba summa

* **Toode:** toote tüüp on `open_price`. Kontoris valitakse uue toote juures
  „Vaba summa – kassapidaja sisestab hinna“. Sellisel tootel pole hinda, mida
  peaks kinnitama. Demo-andmetes on toode „Vaba summa (KM 24%)“.
* **Kassas:** toote puudutus avab numbriklahvistiku. Sisestatud summas on
  käibemaks sees. Kui sama toode lisatakse uuesti, liidetakse summa samale
  reale (ühel arvel on üks rida). Nupp „−“ eemaldab rea.
* **Ülempiir:** määratakse kontoris kassa seadetes jaotises „Vaba summa“.
  Vaikimisi on see 200,00 €. Kassa kontrollib piiri juba enne saatmist. Server
  kontrollib alati ise ja lükkab suurema summa tagasi
  (`422 open_price_over_limit`).
* **Server:**
  * võtab sisestatud summa vastu ainult vaba summaga toote puhul. Fikseeritud
    hinnaga toote hinda muuta ei saa (`422 price_not_editable`);
  * käibemaksu arvutab server;
  * summa on osa müügi kordumiskaitse võtmest (idempotency key);
  * summa salvestatakse arve real (`order_lines.unit_price_cents`) ja
    võrguühenduseta kassa kirjes (`[sku, kogus, summa]`).
* **Kooskõla R14:** vaba summaga real kontrollitakse, et summa on positiivne.
  Ülejäänud ridadel kontrollitakse jätkuvalt kinnitatud hinda.
* **Tüübi muutmine:** kui toodet on juba müüdud, ei saa selle tüüpi muuta
  vaba summa tooteks ega tagasi. Selle asemel tuleb luua uus toode, et
  müügiajalugu jääks arusaadavaks.
* **Migratsioon:** `0016_sold_out_open_price`.
