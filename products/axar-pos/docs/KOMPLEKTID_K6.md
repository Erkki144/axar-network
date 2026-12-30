# K6: komplekt ja päevapakkumine ühe hinnaga

Seis: programmeeritud ja kohapeal testitud (`combos.py`, `one/combos.mjs`, `office/office-combos.mjs`, migratsioon 0113); sõltumatu kontroll tegemata. Reeglid kinnitas omanik 30.12. Näide: supp + kohv 7,90 €, eraldi 6,50 + 2,60 = 9,10 €.

## Kes ja milleks

| Kes | Mida teeb | Sammud |
|---|---|---|
| Kassapidaja, telefon või sülearvuti | müüb komplekti | nupp → valik ainult siis, kui on mida valida → korvis. Valikuta komplekt on üks vajutus |
| Kokk ja barista | teevad oma osa | supp läheb kööki, kohv baari, juures komplekti nimi |
| Juhataja kontoris | nimi, hind, osad, koht, päevad | üks vorm; kõrval osade tavahind ja kliendi võit |
| Raamatupidaja | käive ja käibemaks | iga osa on oma tootereal oma määraga |

## Otsus: osad on tavalised read, komplekt on nende ühine hinnaalandus sentides

- Iga osa on arvel tavaline tooterida oma kinnitatud hinnaga. Vahe osade tavahinna ja komplekti hinna vahel jaguneb ridadele
  tavahindade suhtes. Ülejäänud sendid lähevad suurema jäägiga reale, võrdse jäägi korral esimesele. Summa on täpselt komplekti hind.
- Käibemaks arvutatakse iga rea alandatud summast, nii et eri määrad jäävad õigeks.
- Ladu, retsept, köögi marsruut, müügiaruanne ja tagastus töötavad ridadega nagu praegu.
- Jaotuse arvutab ainult server. Kassa näitab serveri vastust.

Kaalutud ja kõrvale jäetud: komplekt tootena, osad lisanditena (`extras.py`). Kood näitab kaht takistust:
lisandit köögipilet eraldi ei suuna (`orders.counter_ticket_in_tx`), nii et kohv jõuaks koos supiga kööki; ja
`reconcile._sale_prices` (R14) nõuab igal real kehtinud kinnitatud hinda, mida jaotatud hind ei ole.

## Reeglid

1. Komplekti hind kinnitatakse nelja silmaga nagu iga hind. Avatud arvel jääb kehtima hind, millega komplekt lisati (F62).
2. Komplekt ei saa olla kallim kui osad eraldi: müük keeldub ja kontor hoiatab.
3. Ühe komplekti read käivad koos: teisele lauale, teisele arvele, tühistamisel ja koguse muutmisel. Osa eemaldamine lõpetab
   komplekti ja teised read lähevad tavahinnale; kassa ütleb seda enne.
4. Komplekti real muud soodustust ei ole, ka kogu arve soodustus läheb neist mööda. Toode, millele soodustust ei anta
   (`discount_max_pct` = 0), ei saa komplekti kuuluda. See järgib omaniku 30.12 otsust, et osa tooteid soodustust ei saa.
5. Otsas toode: valik on hall. Kui kohustuslikul osal muud valikut ei ole, on hall kogu komplekt.
6. Tagastus: kogu komplekt või üks osa; osa eest antakse tagasi selle rea alandatud summa, mitte tavahind.
7. Kassa ilma ühenduseta müüb viimati saadud komplekte; keskus arvutab jaotuse uuesti ja lahknevus läheb ülevaatusele.
8. Koht: juhataja muudab oma koha komplekte, kõigi kohtade omi ainult kogu ettevõtte juhataja või omanik (otsus 27.12).
9. Kassas kaks vajutust komplekti nupul on kaks komplekti, nagu tootel; valikuakna ja kontori nupu topeltvajutus on üks.
10. Põhitoode, mida müüakse variantidena („Latte“), osaks ei sobi: valitakse kindel variant. Kontor pakub ainult sobivaid tooteid.

## Testid enne koodi

- 6,50 + 2,60 komplektina 7,90: alandus 1,20 jaguneb 0,86 ja 0,34, read 5,64 ja 2,26, kokku 7,90.
- Kolm võrdset osa ja jagamatu sent; kaks komplekti ühel arvel; kogus 3; kaks käibemaksumäära.
- Ridade summa on alati täpselt komplekti hind (juhuslikud hinnad ja kogused).
- Jagamine, liitmine, tõstmine, tühistus ja tagastus mõlemas järjekorras; hinnamuutus avatud arve ajal; kaks kassat korraga.
- Kaks kohta eri komplektidega; võõra koha juhataja saab keeldumise; ühenduseta müük jõuab keskusesse sama summaga.
- Köök ja baar näevad kumbki oma osa; topeltvajutus teeb ühe komplekti; telefon, sülearvuti ja lehe uuesti avamine.
- Mutatsioonid: jääk esimesele reale, alandus tavahinnast eraldi ümardatult, soodustus komplekti real.

## Ei kuulu siia

Ajahinnad (K7), automaatne äratundmine korvis olevatest toodetest, kinkekaart.
