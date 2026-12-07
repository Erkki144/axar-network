# Kassa ja kontori töö simulatsioon 07.12.2026

Omaniku palve: simuleerida kassa ja kontori tööd. Vaja on teada, kas kõik tegevused toimivad, kas
andmeid saab sisestada ja kätte, ning kas kõik on ergonoomiline ja lihtne kasutada.

## Meetod

Kogu kassa ja kontor käidi läbi päris brauseris kahel laiusel: telefon (390 px) ja arvuti
(1366 px). Iga ekraani ja dialoogi kohta salvestati kuvatõmmis ja kontrolliti, kas
- tuli mõni HTTP vastus koodiga ≥ 400, konsooli viga või lehe viga;
- leidub nähtav nupp või väli, mis on väiksem kui 40 × 40 px (sõrmega raske tabada);
- leidub silt puuduva sisestusväli või valik (ekraanilugeja ei tea, mis see on);
- miski ulatub ekraanist välja.

Kassas olid läbimängus järgmised vaated ja tegevused:
- kiirmüük, nii tühi kui ka ostukorviga;
- kassa avamine;
- sularahamakse ja tšekk;
- kiirmüük kaardiga;
- lauad ja laua tellimus;
- köök;
- vahetus;
- tagastus;
- vahetuse sulgemine.

Kontoris olid läbimängus järgmised vaated:
- kõik kaheksa vahekaarti;
- lao vahekaardid „Arved“, „Laoseis“ ja „Retseptid“;
- uue ostuarve vorm.

Andmete ring „kontor sisestab → kassa kasutab → kontor näeb“ on juba eraldi testitud:
- `test_catalog_ui`: kontoris lisatud toode ja teise inimese kinnitatud hind jõuavad kohe kassasse;
- `test_inventory_ui`: ostuarve võtab kauba lattu, retsept ja müük vähendavad laoseisu, tagastus
  paneb kauba tagasi;
- `test_server_auth`: töötaja, PIN ja kassaõigused, seadme sidumine ja tühistamine ning tegevuste
  logi;
- `test_day_simulation`: terve päev, vahetus ja kontoris nähtav tulemus.

## Leitud ja parandatud

| # | Leid | Parandus |
|---|---|---|
| E1 | Telefonis oli kassa vahetuse vaates müügitabel lõigatud: nupp „Tagasta…“ ja kaardimakse selgitus jäid ekraanist välja. | Telefonis on müük kaart: tšekk, aeg ja summa ülal, makseviis all, nupud omal real. |
| E2 | Kontori tegevuste logi vahekaart oli näha ka asukoha juhile. Kui ta seda avas, tuli punane keeld ja server vastas 403. | `/auth/me` ütleb nüüd `audit_log`. Vahekaarti näidatakse ainult neile, kellele server logi näitab, ja kontrolli teeb endiselt server. |
| E3 | Kontoris oli toodete nimekiri täpploendi väikesed lingid (26 px). | Täislaiuses read, 44 px. |
| E4 | „Lisa töötaja“ ja „Seo uus seade“ olid 20 px kõrged. | 44 px. |
| E5 | Müügipunkti hinnakirja valikul ei olnud silti ja valik oli väike. | Silt (`aria-label`) ja 44 px. |
| E6 | Telefonis võttis kontori päis ligi 200 px. | Kompaktne päis: logo, alad ja väljalogimine ühel real. |
| E7 | Kassa otsinguväli oli 18 px kõrge, kuigi selle ümbris on 46 px. | Väli täidab nüüd kogu ümbrise. |
| E8 | Kassa alumise menüü sildid olid 10 px. | 12 px. |

Kontori vahekaartide riba kerib telefonis külgsuunas meelega. Aktiivne vahekaart keritakse nähtavale
ja viimati kasutatud vahekaart jäetakse meelde.

## Tulemus

- Kõigil ekraanidel kahel laiusel ei tulnud ühtegi ebaõnnestunud päringut, konsooli viga ega lehe viga.
- Ühtegi liiga väikest sihtmärki, silt puuduvat välja ega ekraanist väljuvat elementi ei leitud.
- Kontroll on nüüd püsiv test `tests_e2e/test_ergonomics.py` ja jookseb iga muudatusega.
  Kuvatõmmised salvestatakse, kui on seatud `AXAR_SHOT_DIR`.

## Mida see simulatsioon ei kata (järgmised sammud)

- Kontrastsuse mõõtmine ja ekraanilugejaga tegelik läbimäng.
- Ülejäänud enne esimest päris kliendipäeva vajalikud oskused: kaardi- ja ülekandemakse tagastus,
  päeva sulgemise aruanne (Z) ja vahearuanne (X), „otsas“ märge, allahindlus ning lisandid.
  Loetelu on dokumendis `DAY_SIMULATION_2026-12-07.md`.

## Omaniku tagasiside 07.12 (kuvatõmmis kassast)

| # | Omaniku märkus | Mis muutus |
|---|---|---|
| T1 | Loosungeid pole vaja. | Kassa ülaosast eemaldati „Kiire teenindus. Vähem samme.“, alapealkiri ja „Teadmiseks“ kaart. Tooted on kohe ülal. |
| T2 | Kassa peab olema kohapõhine: ülal paremal ei tohi saada kassat valida. Teenindaja logib sisse oma koodiga. | Kassa valikut pole enam üheski režiimis. Asukoht ja kassa on näha vasakul ülal. Päris kassa seotakse kontoris loodud ühekordse sidumiskoodiga ühe koha ja kassaga ning teenindaja logib sisse PIN-iga. Seda saab arvutis käivitada ühe käsuga `python scripts\start_real_till.py`. Demos saab testimiseks kasutada lehe aadressis `?kassa=KOOD`, kassas endas seda valikut pole. |
| T3 | Nupud „Sularaha sisse“ ja „Sularaha välja“ peavad olema eraldi: ülemises reas nupuna, mis avab akna, ja loogiliselt korraldatud. | Ülemises reas on suletud kassa korral nupp „Ava kassa“. Avatud kassa korral on seal nupp „Kassa avatud · summa ▾“, mis avab akna „Kassa ja vahetus“: sularaha kassas, „Sularaha sisse“, „Sularaha välja / seifi“ ja „Sulge vahetus ja loe raha“. Paremal paneelil on nüüd ainult tellimus. |
