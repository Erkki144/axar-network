# AXAR ONE — tühjast serverist esimese suletud päevani

See juhend käib läbi sama teekonna, mida automaatne test `products/axar-pos/tests_e2e/test_zero_to_sale.py` kontrollib iga muudatuse juures. Pildid on tehtud selle testi käigus.

Teekonnal pole käsurida, demoandmeid ega peidetud skripte. Maksed on simuleeritud: päris kaardi- ega pangamakseid ei tehta.

## 0. Käivita

Topeltklõpsa failil `products/axar-pos/start-axar.bat`. Esimesel korral loob see oma keskkonna ja serveri võtme kausta `.axar-local\`. Kaust jääb ainult sinu arvutisse.

Brauser avaneb aadressil http://127.0.0.1:8000/. Käivitusaknas on rida:

```
AXAR ONE first-run setup: open /setup/ and enter the setup code XXXXXXXX
```

Seda koodi läheb vaja ainult esimesel korral.

## 1. Esmane seadistus (`/setup/`)

Seadistus tehakse üks kord. Sisesta:
- seadistuskood käivitusaknast;
- ettevõtte nimi;
- esimene müügikoht ja selle kassad;
- omaniku nimi, kasutajanimi ja parool (vähemalt 12 märki).

![Seadistus](shots/01-setup.png)

Pärast seda näed **autentimisrakenduse võtit**. Lisa see telefoni rakendusse, näiteks Google Authenticator või Microsoft Authenticator: **Lisa konto → Sisesta võti käsitsi**. Võtit näidatakse ainult üks kord.

![Valmis](shots/02-setup-done.png)

Pärast seda on seadistus jäädavalt suletud. Kõik muu tehakse kontoris.

## 2. Kontor (`/office/`)

Sisselogimiseks on vaja ettevõtte tunnust, kasutajanime, parooli ja rakenduse 6-kohalist koodi.

- **Töötajad.** „Lisa töötaja“ annab igale töötajale serveri loodud PIN-i. PIN-i näidatakse üks kord ja selle annad töötajale isiklikult.
  - Juhile vali „Kõik müügikohad“.
  - Juhile vajuta ka „Loo kontori sisselogimine“, et ta saaks hindu kinnitada.

  ![Töötajad](shots/03-office-staff.png)

- **Müügikohad ja kassad.** „Seo uus seade“ annab kassale ühekordse koodi, mis kehtib 15 minutit. Siin saab lisada ka uusi müügikohti ja kassasid.

  ![Seadme kood](shots/04-office-device-code.png)

- **Tooted ja hinnad.** Lisa toode koos hinnaga.
  - Hind hakkab kehtima alles siis, kui **teine inimene** selle kinnitab.
  - Juht logib kontorisse oma kontoga ja vajutab „Kinnita“.

  ![Hinna kinnitus](shots/05-manager-approved-price.png)

## 3. Kassa (`/one/` kassa arvutis või tahvlis)

1. Esimesel korral sisesta kontoris saadud **seadme kood**. Seade on nüüd jäädavalt selle kassaga seotud.
2. Edaspidi sisestab töötaja **ainult oma PIN-i**. Nime ega kassat ta ei vali.

   ![PIN](shots/06-till-pin.png)

3. **Ava vahetus** (vahetusraha) → **toode** → **Maksa** → summa → **Kinnita**.

   ![Müük](shots/07-till-sale.png)

4. **Tagastus.** Ava „Juht“ → „Tagasta“ → põhjus.
   - Kinnituseks sisestab **teine juht** oma PIN-i.
   - Kassapidaja enda PIN ei kehti.

   ![Tagastus](shots/08-till-refund.png)

5. **Sulge vahetus.** Sisesta loetud sularaha ja kinnita.

   ![Suletud](shots/09-till-closed.png)

## 4. Päeva aruanne (kontor)

Aruandes on müügid, tagastused, käibemaks ja sularaha, kassade ja maksumäärade kaupa. Kõik summad arvutab server.

![Aruanne](shots/10-office-daily-report.png)

## Mida see veel ei tee

- **Päris kaardimaksed ja e-kassa.** Need ootavad terminali- ja teenusepakkuja valikut.
- **Kaalukaup, retseptide laiendus, laoseisu lugemine ja ladude vaheline liikumine.** Need tulevad järgmiste sammudena (`docs/DELIVERY_ROADMAP.md`).
- **Serverisse paigaldamine.** See skript töötab ainult selles arvutis (127.0.0.1). Pilootkeskkond vajab PostgreSQL-i ja eraldi saladuste hoidlat (`AXAR_POS_PROFILE=pilot`).
