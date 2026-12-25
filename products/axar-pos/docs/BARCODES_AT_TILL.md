# Triipkood kassas (F80)

* **Kus kood tuleb:** kontori tootekaardi väljalt. Kood on ettevõttes ainulaadne ja koosneb numbritest. Kassa
  saab koodid koos menüüga; koodi muutus jõuab avatud kassasse kohe, võrguta kassasse järgmisel ühendusel.
* **Skaneerimine:** kiirmüügis või valitud lauaga. Otsinguvälja ei pea enne puudutama ja valitud rühm ei loe.
  Tulemus on sama mis toote puudutusel: variantidega toode küsib varianti, vaba summa küsib summat, otsas toodet
  ei lisata. Variandi enda kood lisab kohe variandi.
* **Otsinguväli:** kood ja Enter töötavad ka seal. Neljast esimesest numbrist alates näitab menüü sobivat toodet,
  aga müüb ainult täielik kood.
* **Midagi ei lisata, kui** kood on tundmatu, sobib ka teise toote SKU-ga, laud on valimata, makse on pooleli või
  käib otsas toodete märkimine. Põhjus on ekraanil.
* **Skanneri seadistus:** skanner peab töötama klaviatuurina ja lõpetama koodi Enteriga (tavaline tehaseseade).
  Kassa peab skaneeringuks klahve, mille vahe on kuni 100 ms.
* **Avatud aknas** skaneeritud kood ei vajuta ühtegi nuppu. Kui aknas on valitud tekstiväli, läheb kood sellesse.

Kood: `static/one/scan.mjs`, `addScanned` failis `static/one/app.mjs`, `catalog.till_catalog`.
