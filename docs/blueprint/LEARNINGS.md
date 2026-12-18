# Teadmistebaas: avastused, algpõhjused, reeglid

Omaniku juhis 18.12 (#60): sama probleemi ei lahendata kaks korda. Iga kirje: mis juhtus, miks, mis parandati
ja **reegel**, mida järgmine arendus järgib. Tõendi tase nagu [`ELUPUU.md`](ELUPUU.md): T = testiga kontrollitud.

| # | Kuupäev, töö | Avastus (T) | Algpõhjus | Parandus | Reegel edaspidi |
|---|---|---|---|---|---|
| L1 | 18.12 P1 | `CHECK ((a IS NULL AND b IS NULL) OR (a IS NOT NULL AND b > 0))` lasi läbi rea `a=1, b=NULL` | SQL-is on `NULL > 0` tulemus NULL, ja CHECK lükkab tagasi ainult FALSE | `... AND b IS NOT NULL AND b > 0`; test kirjutab rea otse andmebaasi | Iga CHECK, mis puudutab tühjaks lubatud veergu, saab NULL-iga negatiivse testi |
| L2 | 18.12 P1 | Ajapiiranguga katkestatud mutatsioonitööriist jättis mutandi lähtekoodi; `git diff --stat` ei näidanud midagi (ridade arv sama) | `finally` ei käivitu SIGTERM-i korral | tööriist teeb varukoopia, taastab selle järgmisel käivitusel ja käsitleb SIGTERM-i | „Puhas“ kontrollitakse sisu järgi (muster olemas täpselt üks kord), mitte ridade arvu järgi. Mutatsiooni ei käivitata worktree's, kus jookseb mõni muu test |
| L3 | 18.12 P1 | Kontori arvevorm: kui rida lükati tagasi pärast uue tarnija loomist, lõi järgmine salvestus tarnija uuesti ja jäi lõksu („supplier with this code exists“) | vorm ei jätnud loodud tarnijat meelde (kauba jättis) | loodud tarnija valitakse vormis ära | Iga reasisene „+ uus …“ peab kordusel olema idempotentne. Brauseritest sisaldab teed „esimene salvestus kukub, teine õnnestub“ |
| L4 | 18.12 P1 | Testirežiimi rollipäis lubab igal rollil läbi minna (kassapidaja sai pakendi luua) | demo-identiteet on mõeldud UI-testideks | õiguste test viidi päris sessiooniga faili | Õiguste keeldu testitakse ainult päris sessiooniga (`test_auth.shop`), mitte `as_role` päisega |
| L5 | 18.12 S1 | Dokumentatsioon väitis, et ülejääk hinnatakse viimase ostuhinnaga, kood kasutab libisevat keskmist | väide kirjutati koodi lugemata | dokumendi tekst parandati, kaks testi lukustavad käitumise | Iga rahaarvutust kirjeldav lause dokumendis vajab testi, mis ta murraks |
| L6 | 18.12 S1 | Varasem „mutatsioonid 20/20“ ei olnud korratav, sest skripti polnud repos | tõend jäi agendi sessiooni | `tools/mutate_stocktake.py` 15 mutanti, 15/15 | Tõend loetakse olemasolevaks ainult siis, kui seda saab repost uuesti käivitada |
| L7 | 18.12 #195 | Osadena tagastamisel kogunes sendijääk (1000 / 1001 / 2+1) | iga osa ümardati eraldi | väärtus = ümardatud(kogu tagastatud seni) − juba tagastatud | Osadena jagatud rahasumma arvutatakse kumulatiivselt, nii et osade summa = terviku summa |
