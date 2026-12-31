# Vahearuanne (X) ja päeva sulgemine (Z)

Õppetund Odoost ja Squarest (07.12.2026): kassa päeva lõpp peab olema üks
selge samm. Ühel lehel on summad makseviiside kaupa, loetud ja oodatud
sularaha ning käibemaks. Pärast sulgemist ei saa päeva enam muuta.

## X: vahearuanne (kassas)

* **Kus:** kassa ülareal nupp **Kassa avatud → Vahearuanne (X)**.
* **Mida näitab:** praeguse vahetuse müügid; summa ja arv makseviiside kaupa
  (sularaha, kaart, ülekanne); tagastused makseviiside kaupa; käibemaks
  määrade kaupa; tšekivahemik; sularaha kassas (algsumma, sisse, välja,
  oodatud).
* **Mida ei tee:** ei kirjuta midagi ega sulge vahetust. Aruande saab printida.
* **API:** `GET /api/v1/drawer/{id}/x-report` (kassa piirkond, ainult oma kassa).

## Z: päeva sulgemine (kontoris)

* **Kus:** kontor → **Vahetused** → **Päeva sulgemine (Z)**, iga koha (asukoha)
  kohta eraldi.
* **Eeltingimus:** kõik selle koha vahetused, mis avati sel päeval või varem,
  peavad olema suletud. Sama kehtib hilisema avatud vahetuse kohta, kuhu
  jõudis selle päeva võrguta müük. Avatud vahetused on nimekirjas näha. Eelvaate saab
  avada ka siis, kui päeva veel sulgeda ei saa.
* **Kaks sammu:** „Sulge päev (Z)“ → „Kinnita“. Server määrab koha numbri (Z1,
  Z2, …) ja salvestab aruande kanoonilise JSON-ina koos SHA-256
  kontrollsummaga. Seda tehakse koha ja päeva kohta ainult üks kord; ka kaks
  samaaegset katset annavad ühe Z-aruande.
* **Pärast Z-d:** selle koha kassad ei saa sel äripäeval enam vahetust avada,
  vastus on `409 day_closed` ja kassas kuvatakse eestikeelne teade. Seega ei
  saa pärast sulgemist müüa. Järgmine äripäev algab tavapäraselt.
* **Rida on muutmatu:** ORM-i kaitse ei luba ridu muuta. PostgreSQL-is on
  rakenduse rollil ainult `SELECT` ja `INSERT` õigus ning RLS lubab näha ainult
  oma ettevõtte ridu. Sulgemine kirjutab tegevuste logisse kirje `day.closed`.
* **Kooskõla R15:** arvutab iga Z-aruande uuesti muutmatutest müükidest,
  tagastustest ja vahetustest. Kui aruande tekst või päeva dokumendid on
  hiljem muutunud, on tulemus „VIGA“.
* **Kassa, mis ei ole ühendust võtnud:** oma andmebaasiga kassa, millest pole
  pärast äripäeva lõppu (pooleli päeval 15 minutit) midagi kuulda, on eelvaates
  nimega kirjas, sest selle müügid võivad summadest puududa. Sama märge on
  müügiaruandes ja raamatupidaja kuus. See ei takista sulgemist ega lähe
  Z-aruandesse. Tühistatud seadet ei oodata. Ühendus ei tõenda, et iga kirje
  on vastu võetud: tagasi lükatud kirjed on ülevaatuse järjekorras.
* **Hiljem saabunud võrguta müük:** läheb oma müügipäeva. Kui sellel päeval on
  Z juba tehtud, jääb müük ülevaatuse järjekorda põhjusega `day_closed` ja
  Z-aruanne ei muutu.
* **API (kontori piirkond, juht oma kohtades, omanik kõikjal):**
  `GET /api/v1/admin/day-closures/preview?location_id&business_date`,
  `POST /api/v1/admin/day-closures {location_id, business_date}`,
  `GET /api/v1/admin/day-closures`, `GET /api/v1/admin/day-closures/{id}`.
* **Migratsioon:** `0015_day_closures`.

Maksed on endiselt simuleeritud. Fiskaal- või maksuameti liidest ei ole
(Eestis seda kassadele ei nõuta). Aruanne on mõeldud omanikule ja
raamatupidajale.
