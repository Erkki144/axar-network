# Tagastus ilma juhita (#48) – kassapidaja piir

Väikese tagastuse saab kassapidaja teha ise, ilma juhi PIN-ita. Suurema summa kinnitab juht.
Piire kontrollib server deterministlikult samas tehingus, kus tagastus kirjutatakse. Kassa
näitab ainult eelvaadet.

## Reeglid

| Seadistus (`pos_settings`) | Tähendus | Vaikimisi |
|---|---|---|
| `refund_free_cents` | Ühe tšeki kõigi ilma juhita tagastuste summa kokku | 0 |
| `refund_free_staff_cents_24h` | Ühe töötaja ilma juhita tagastused kõigi tšekkide peale **libiseva 24 h** jooksul | 0 |

- Ilma juhita tagastus on võimalik ainult siis, kui **mõlemad** piirid on > 0. Kui kumbki on 0,
  kinnitab iga tagastuse juht, nagu varem.
- Lubatud ainult sularaha- ja arvega (ülekandega) müügil. Kaardimakse tagastus vajab alati juhti.
- Piir on kumulatiivne. Tšeki piiri arvestatakse kõigi selle tšeki varasemate ilma juhita
  tagastuste peale. Töötaja piiri arvestatakse `created_at > now − 24 h` järgi. Vahetuse vahetus,
  uus sisselogimine või teine kassa piire ei nulli.
- Juhi kinnitusega tagastused kumbagi piiri ei kuluta.
- Kui piir ületatakse, ei liigu midagi: drawer, varu ja arve jäävad puutumata. Server vastab
  `403 approval_required` ja kassa küsib juhi PIN-i.
- Seadistust muudab ainult **omanik**: tenant-wide juht võib salvestada teisi seadeid, aga tagastuspiiride muutmise korral saab ta 403 (AION, #188). Lubatud vahemikud on 0–1000,00 € (tšekk) ja
  0–10 000,00 € (töötaja). Iga muudatus auditeeritakse `pos_settings.changed` sündmusena koos
  väärtustega enne ja pärast.

## Teostus

- Tagastus salvestatakse `approver_role = "cashier_limit"` ja `approved_by = töötaja`. Tšekil on
  rida „Kinnitus: kassapiir, ilma juhita“.
- `services.check_free_refund` loeb piirid **värskelt ja lukustatult** (`pos_settings FOR SHARE`, `populate_existing`), mitte sessiooni vahemälust. Kui omanik langetab piiri tagastuse ajal, siis kas tema commit jõuab enne ja kontroll näeb uut väärtust, või ootab tema commit tagastuse lõpuni. Lukustamise järjekord on settings → staff. Kui töötaja rida puudub, keeldutakse (fail-closed).
- `services.check_free_refund` töötab `before_commit` ajal, pärast tagastusrea flush'i. Sel hetkel
  on kehtiv tagastus juba summade sees.
  - Tšeki summa on lõplik, sest sama müügi tagastused on serialiseeritud müügi
    `SaleRefundState FOR UPDATE` kaudu.
  - Töötaja summa jaoks lukustatakse töötaja rida (`staff FOR UPDATE`). Sama inimese kaks kassat
    ootavad siis üksteist ja teine näeb esimese tagastust.
  - Praegu serialiseerib tagastused ka tenant'i tagastusnumbri loendur. Töötaja lukk on vajalik
    siis, kui numeratsioon muutub (nt kassapõhine numeratsioon offline-režiimis, O1). Allpool
    olev mutatsioonitest tõestab, et lukk töötab ka iseseisvalt.
- `GET /api/v1/sales/{id}` tagastab `refund_free_left_cents` = min(tšeki jääk, töötaja 24 h jääk).
  Kassa kasutab seda, et otsustada, kas PIN-väli kohe näidata. Kui server on rangem (piiri vahepeal
  muudeti), kaardistatakse `approval_invalid` ilma `X-Approval-Id`-ta väärtuseks
  `approval_required` ja kassa küsib PIN-i.
- X/Z-aruanne näitab ilma juhita tagastusi eraldi reana `refunds-free`.

## Testid

- `tests/test_refund_limit.py` – 13 testi; kõik läbivad PostgreSQL-il, SQLite'il jääb vahele ainult
  üks PG-test:
  - vaikimisi 0;
  - tšeki piir koos kordusega;
  - üle piiri ei liigu midagi;
  - paralleelsed tagastused ühelt tšekilt;
  - kaardimakse;
  - seadistuse õigused, piirid ja audit;
  - töötaja eelarve 0;
  - eelarve kehtib üle tšekkide ja uue sisselogimise;
  - 24 h libisemine (23:59 → 0, 24:01 → 2,50);
  - kaks kassat, sama töötaja, kuus paralleelset tagastust;
  - AIONi ülevaatuse järel: tenant-wide juht ei saa piire muuta; tagastuse ajal langetatud piir
    on lõppkontrollis näha (ainult PG); puuduva töötaja rea korral keeldutakse.
- `tests_e2e/test_refund_limit_ui.py` – kassa ilma PIN-ita piires, üle piiri PIN, piir muudetud
  dialoogi ajal.
- `tests_e2e/test_office_admin.py::test_owner_sets_both_refund_limits_in_the_settings_screen`.
- Mutatsioonid: M1–M16 ja M18–M21 tapetud (M20 PG-l).
  - Töötaja luku eraldi tõestus PG-l: kui tagastusnumbri loenduri lukk on mutatsiooniga eemaldatud,
    jääb töötaja lukuga test roheliseks 8/8 korral. Kui eemaldada ka töötaja lukk, kukub test 6/8
    korral (2 või enam tagastust läheb läbi).
