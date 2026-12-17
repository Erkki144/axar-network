# CC4000 tehniline vahearuanne · 18.12.2026

## Kinnitatud

- Kohalik inventuur: kuus kontoriprogrammi versiooni, kolm eri migratsiooni, kolm SQL Serveri varukoopiat. Failitase ei tõenda rakenduse töövoogu.
- Esimene koopia: SQL Server 2008 põlvkonna täisvarukoopia ühel andmekandjal, üks andmefail ja üks logifail. Varukoopial polnud SQL Serveri kontrollsummat. Töökoopia räsi vastas originaalile; `RESTORE VERIFYONLY`, eraldi restore ja `DBCC CHECKDB PHYSICAL_ONLY` läbisid. Võrdlusbaas on kirjutuskaitstud, töömasinal ei ole võrgukaarti.
- Esimeses skeemis: 234 tabelit, 2454 tabeliveergu, 326 välisvõtit, 255 aktiivset triggerit 137 tabelil, 96 protseduuri, 115 funktsiooni, 466 loetavat SQL mooduli definitsiooni. 0 kasutajavaadet. 1349 registreeritud sõltuvuskirjet, neist 108 ilma lahendatud objekti ID-ta. Kataloogirida ei võrdu unikaalse graafiservaga.
- Avalik graaf: 5256 sõlme, 9147 serva (7088 skeem, 1315 staatiline, 744 heuristiline). Loendatud graafis on lisaks ärilistele tabelitele veerud, indeksi- ja piiranguobjektid ning anonüümsed lahendamata viited.
- Kahe järgmise varukoopia kohalikud töökoopiad on originaalidega räsi alusel võrdsed, kuid neid pole veel taastatud. **1/3 taastatud, 1/3 kataloogitud, 0 tõendatud CC4000 dünaamilist äristsenaariumi.** Üksiku tehingu mõju ja reeglid selguvad järgmises etapis.

## Koodivõrdluse lähtekoht

AXAR ONE `main` `af73e3a`: lähtekood ja testide olemasolu üle vaadatud, selles voorus teste uuesti ei jooksutatud. Laosiire, KDS-i jaamatöö, saadetud rea tühistamine ja simuleeritud kaarditagastus on koodis olemas. Laoallika fikseerimine müügihetkel on #69/#187, mitte uus arendusjärjekord. Kreeditarve tervikahel, võrguühenduseta lauaarve, ajaloolise hinna ja köögimärkuse sünkroon, füüsiline makseterminal ning raamatupidamise vastuvõtukinnitus vajavad eraldi tõendit.

## Kuidas reegleid edasi tõendada

1. Erista SQL-i registreeritud seos lugemisest, kirjutamisest ja kaudsetest ahelreaktsioonidest.
2. Anna igale kinnitatud reeglile eeldus, sündmus, tehingupiir, tulemus, tõrke käitumine ja test. Dünaamilisi katseid ainult eraldi sünteetilises koopias.
3. Sünteetiline läbiv [27 € katkestuskatse #44](https://github.com/Erkki144/axar-network/issues/44#issuecomment-7821585519) katab makse, köögijaamad ja lao. Sama tulemus ei ole tõend päris terminali, kliendiandmete ega pärisraamatupidamise kohta.
4. Õpi ärilisest eesmärgist; ära kopeeri tootja koodi ega ehita uut pimedat triggeriahelat.
