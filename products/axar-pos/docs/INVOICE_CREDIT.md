# Ülekandega müügi tagastus = kreeditarve (#48)

Müük, mis on tasutud pangaülekandega (arve viitenumbriga), tagastatakse **arve krediteerimisega**. Raha ei liigu:
kliendi arve summa väheneb. Kassas: **Vahetus → müügi real „Krediteeri arve…“**, siis vali kogused, kirjuta põhjus
ja kinnita. Serveris kehtib sama tagastuse tee (`POST /api/v1/sales/{id}/refunds`) nagu sularaha ja kaardi puhul:
sama Idempotency-Key, juhi kinnitus, ridade kogused, käibemaks ja laoliikumised.

## Reeglid

- `customer_invoices.credited_cents` on krediteeritud osa. Algset `amount_cents`-i ei muudeta kunagi.
  **Võlgu = summa − laekunud − krediteeritud.**
- Krediteerida saab ainult seda, mis on veel võlgu. Kui klient on arve (või selle osa) juba tasunud ja tagastus
  oleks suurem kui võlg, vastab server `409 invoice_already_paid` ja midagi ei muutu. Raha tagasimakse kliendi
  pangakontole on hilisem samm.
- Staatus järgib raha: kõik krediteeritud → `credited`; võlg 0 → `paid`; midagi laekunud → `partially_paid`;
  muidu `issued`.
- Kui hiljem laekub krediteeritud arvele makse, kantakse arvele ainult see, mis on veel võlgu. Ülejääk jääb
  pangaridadesse jaotamata osaks (`overpaid`), mille üle otsustab inimene.
- Kassast sularaha ei liigu: sahtli oodatud summa jääb samaks. X/Z näitab tagastust ülekande real ning
  „ootel ülekanded“ on nüüd tegelik võlg (krediteeritud osa ei tule kunagi).
- Arve rida ja tagastus lukustatakse ühes tehingus (`SELECT … FOR UPDATE`), nii et samaaegne pangaimport
  või teine kreeditarve ei saa krediteerida rohkem, kui on võlgu.
- `invoice_already_paid` tuleb alles pärast Idempotency-Key kontrolli. Kassa käsitleb seda seega lõpliku
  vastusena („sellise võtmega pole midagi salvestatud“). Kui kaotatud vastust korratakse pärast arve tasumist,
  saab kassa tagasi oma salvestatud kreeditarve (200).
- Segamakse (sularaha + ülekanne) on endiselt `422 invalid_refund`. Ühenduseta kassast tulev ülekandemüügi
  tagastus läheb karantiini, et ükski otsus ei sünniks ilma serverita.

## Kooskõla R12

`R12.receivables` kontrollib igal arvel kolme asja:
- laekunud + krediteeritud ≤ summa;
- staatus vastab rahale;
- `credited_cents` on täpselt selle müügi ülekandetagastuste summa.

Kui ülekandetagastusel pole arvet, on see viga.

## Tõendid

- `tests/test_invoice_credit.py` (SQLite ja PostgreSQL):
  - täielik krediteerimine ja hilisem makse kui ülejääk;
  - osaline krediteerimine ja ülejäänud osa laekumine;
  - makstud arve keeld;
  - osaliselt makstud arvel krediteeritakse ainult võlg;
  - korduspäring pärast tasumist annab 200;
  - R12 leiab vale kreediti ja vale staatuse;
  - 4 paralleelset kreeditarvet krediteerivad kokku täpselt ühe korra;
  - segamakse jääb keelatuks.
- `tests_e2e/test_invoice_credit_ui.py`: kassa telefonis, „Arvelt maha 2,50 €“, X-aruande read, sahtel 50,00 jääb
  samaks, makstud arve keeld eestikeelse teatega.
