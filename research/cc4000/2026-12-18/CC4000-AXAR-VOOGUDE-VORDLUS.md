# CC4000 → AXAR ONE · ärivoogude võrdlus v0.2
18.12.2026 · PRIME'i sõltumatu hinnang, Claude'i ja AIONi eraldi ülevaatuseks. Ei ole täielikkuse, valmiduse ega ühendamise kinnitus. Olemasoleva [#60](https://github.com/Erkki144/axar-network/issues/60) Elupuu 2.0 täiendus, mitte uus arendusjärjekord.

## Tõendid ja katvus

- **J** = Ektaco ametlik CC4000 juhend kinnitab kasutajale kirjeldatud tegevust, mitte selle konkreetse koopia versiooni ega SQL-i käitumist. **K** = kohalik kataloog / staatiline viide. **A** = AXARi fikseeritud lähtekood või mustand. **M** = sõltumatult arvutatud sünteetiline ootus. **T** = jooksutatud ning versiooni ja tulemusega tõendatud katse. **?** = uurimata. Vähemalt J või K ei võrdu T.
- CC4000: **2/3 taastatud**, **1/3 füüsilise tervikluse ja kirjutuskaitsega kinnitatud**, **1/3 kataloogitud**. 02 SQL-i taaste lõppes, kuid kinnitused jäid kohalikku arvutisse ootele. 03 kontrollimata. **466/466** esimese koopia SQL-moodulil definitsioon ja sõltuvuste väljavõte olemas; **0/466** on seni selles registris otsast lõpuni reegli ja käitumise järgi kinnitatud. 108 lahendamata viiterida kataloogi metoodikas; eraldi väljakutseanalüüsist 821 *võimalikku* triggeriteed, mitte täitmisjärjekord. **6/6** Office versiooni inventuuris, **0/6** käitumine versioonide kaupa proovitud. **0/14** allolevat CC4000 töövoogu sünteetiliselt tervikuna läbi mängitud. Nuppude, integratsioonide ja aruannete tegelik üldnimetaja veel teadmata.
- AXARi võrreldav `main` on [af73e3a](https://github.com/Erkki144/axar-network/commit/af73e3a0e72a7a13f609b536f1f0c7a6297489e5). Alltoodud mustandite staatus on GitHubis kontrollitud; rohelised üksiku PR-i kontrollid ei tõenda integreeritud #44 rada. Selle võrdluse käigus ei jooksutatud AXARi toodet, CC4000 klienti, päris makset, füüsilist riistvara ega raamatupidamise adapterit.

## Otsused ja mõõdetav teostus

| ID / järg | Äriline tähendus ja CC4000 tõend | AXARi otsus, olemasolev rada ja vastuvõtukriteerium |
|---|---|---|
| C01 · P1 | Ostutellimus → osaline vastuvõtt. J: tarnija, dokumendi kuupäev ja reatasemel sihtladu; mustand laoseisu ei muuda. | **Võta äripõhimõte.** Ostuvõlg ja ladu on seotud, mitte sama olek. 10 tellitud, 6 vastu võetud, 4 ootel; 6 jagunevad kahe lubatud lao vahel. Kordus ei lisa kaupa uuesti. Reatasemel valik vajab koodi ja õiguste kontrolli. |
| C02 · P1 | Laosiire ja ostukreedit. J: liikumise suunad ja alusdokumendid. | **Täiusta.** Seo [#183](https://github.com/Erkki144/axar-network/pull/183)/[#44](https://github.com/Erkki144/axar-network/issues/44); 600 g väljub ühest laost ja sama kogus/ajalooline väärtus siseneb teise, COGS 0. Tühistamisel vastukanne; põhjenduse ja algkande viide kohustuslik. |
| C03 · P1 | Tootmine, valmistoode ja retseptikulu. J: toorme kulu ja valmistoodangu sisend eristatavad. | **Võta eesmärk, ära kopeeri retseptilülitit.** Eraldi käsud „Siirda valmistoode“, „Siirda tooraine“, „Tooda sihtlattu“. 1 kg tooret → 4 portsjonit; 1 valmistoodangu müük jätab 3 portsjonit, ei tee uut toormekulu. Valmistamata retseptitoode tarvitab versioonitud tooret täpselt üks kord; kulu/saagise erandid eraldi. |
| C04 · P0 | Müügirea hind ja allikas. J: arverida võimaldab näha tegelikku laokulu; offline ajalooline hind ja laosidumine teadmata. | **Täiusta [#69/#187](https://github.com/Erkki144/axar-network/pull/187), mitte paralleelne lahendus.** #187 mustand seob online-müügi müügikoha vaikelaoga, mitte iga rea/koostisosaga; offline määrab lao hiljem. V02: hind, reasoodustus, sihtladu, retsept ja äriööpäev peavad tulema müügihetkest või müük läheb eraldi erandiks. Kogu arve soodustus ei kuulu lahendusse. |
| C05 · P0 | Segamakse ja tagastus. J: arvel makseviiside vaade, tagastusel valik mis läheb lattu; tagastusjärjestus ja muutmisjälg pole kinnitatud. | **Täiusta [#179](https://github.com/Erkki144/axar-network/pull/179), [#185](https://github.com/Erkki144/axar-network/pull/185) ja #44 V01.** #179 on simuleeritud kaardi+sularaha mustand, mitte terminal ega ülekanne. Järgmisel päeval tagasta 500 senti sama kaardimakse vastu, vana tšekk/Z ei muutu, suletud kaup naaseb õigesse lattu ajaloolise väärtusega; valmistoidu tagastusel ei teki toorainet tagasi. |
| C06 · P0 | Õigus, roll, tühistamine. J: laopõhised õigused; SQL-is lubatud rolli, PIN-i, seadme ja tenant’i tegelikud kombinatsioonid ?. | **Täiusta #48/[#188](https://github.com/Erkki144/axar-network/pull/188).** Kassas PIN, seade määrab kassa; kontoris eraldi õigused. Puuduva õiguse korral null ärikannet. PG-l samaaegne kahe tagastuse katse üle libiseva 24 h piiri; vahetuse vahetus ei nulli summat, asukoha/tenanti piir säilib. #188 mustandi loogika ei ole maini fakt. |
| C07 · P0 | Kassa ↔ köök ↔ laud. K: graaf on hüpotees, CC4000 kohalik köögi- või riistvarakäitumine ?. | **Ära ehita uut KDS-i.** AXARis jaamapõhine valmimine on koodis; #44 rike peab tõestama: üks makse ja üks pilet jaama kohta, ühe jaama „Valmis“ ei kuuluta kogu tellimust valmis, kahe asukoha ristkuva ei teki. |
| C08 · P0 | Katkestus. J: lokaalne vahetus ja avatud arved, köögiprinteri varulahendus ning hilisem sünkroon; dubleerimine, võrgujaotus ja konfliktireegel ?. | **Täiusta #44.** WAN kadus, LAN kadus ja ühendus taastunud, kuid järjekord alles ootel on kolm selget olekut; võrguühenduseta lauaarvet ei loeta AXARis toetatuks. V02 kordus ×3 tohib pärast kontrollitud lahendust teha ühe müügi ja ühe laokande. Tundmatu maksetulemus ei tähenda „maksmata“. |
| C09 · P0 | X/Z, raha ning raamatupidamine. J: aruanderegistrist saab makseid/soodustusi ja puuduvat numeratsiooni vaadata; parandamise audit *. | **Ära kasuta kinnitatud ajaloo vaikset ülekirjutamist.** Kassa sulg, kaardi väljamakse, pank ja pearaamatu ACK on eri tõendid. V01: esimese päeva Z muutumatu ja 450 s netolaekumine, algne kaardi vahekonto 0, tasaarvestus 1000−500−50; puuduv või vale ACK ei lähe roheliseks. AXARi R8 püsiv välise kinnituse tõend vajab kontrolli. |
| C10 · P1 | Inventuur ja mahakandmine. J: mahakandmine on eristatav siirdest; partiide, loendushetke ja vahepealsete müükide käitumine ?. | **Uuri ja täienda olemasolevat ladu.** Inventuuri hetkel 10, loetakse 9; pärast loendushetke müüdud üks ei muuda loendusvahet. Kinnitatud paranduseks −1 eraldi kandena, kordus 0. Põhjendus, läbiviija ja kinnitaja nähtavad. |
| C11 · P1 | Menüüd, kampaaniad, kliendid ja hinnad. Sama hinna-, kontakti- ja nõusolekumudeli olemasolu CC4000 koopiates ?. | **Uuri**, kasuta AXARi olemasolevaid menüü ja toote töörajasid. Sama müügirida säilitab kinnitatud nime, summa ja müügikoha; hilisem hinnamuutus või kliendikaardi kustutamine ei muuda ajaloolist tšekki. Käibe- ja maksumõju test alles eraldi kinnitatud maksuprofiiliga. |
| C12 · P1 | Kassa ja kontori ergonoomika. J: laotoimingute klaviatuurikiirvalik ja arverea detailid. | **Võta kiirus, mitte vanad nupud.** Sama vastuvõtt või tagastus hiire ja klaviatuuriga ühise käsuga, mõõda kaks igapäevajuhtu tegeliku töötajaga: aeg, vead, liigsed vajutused, kas järgmine õige tegevus on nähtav. |
| C13 · P2 | Integratsioonid, välisseadmed, varundus ja taastamine. J: äritegevuse variandid; kohalik litsents, päris riistvara, andmeeksport ja taastamise RPO/RTO ?. | **Uuri.** Simuleeritud printer või makseterminal ei tõenda füüsilist seadet. Eraldi test: duplikaat ACK, hiline vastus ja kadunud vastus, kontrollitud taastamine sünteetilises keskkonnas; kirja andmekadu ja aeg. |
| C14 · P2 | Aruande päritolu ja võrdlev mõju. J: arvest tegeliku laokuluni on dokumenteeritud vaade; süsteemiülene ahel ja inimloetav veaselgitus ?. | **Ehitada uus vaade pärast P0.** „Miks saldo erineb?“ kuvab tšeki → laokande → makse → sulgemise → välise kinnituse, milline seos puudub ja ohutu järgmine samm. Test: üks viivitatud ACK tekitab ühe õige erandi, mitte raha/ladu korrigeeriva AI-toimingu. Uudsus AXARile, mitte väide maailmas ainulaadsusest. |

\* CC4000 juhend kirjeldab makseviisi muutmist registris ja mõju aruannetele. See on UX-vaatlus, mitte tõend, et vana süsteem ei jäta auditeeritavat ajalugu.

## V02 · neli aega, üks originaalmüük

Laiendab olemasoleva [#44](https://github.com/Erkki144/axar-network/issues/44) katkestuskatse ja [varasema võrdluse](./PILOT-REGRESSION-BENCHMARKS.md) mõõdetavaid tingimusi, ei ole eraldi pull request. Fikseeri müügi aeg, algne äriööpäev, serveri vastuvõtu aeg ja kinnituse aeg eraldi. Sünteetiline: sularaha, nullmaks, A ja B eraldi, testist sõltumatu lihtne omahind. D1 katkestuse ajal müüakse kaks ühikut. Vahepeal muutuvad hind, retsept ja vaikimisi ladu; sünkroon toimub D2. Kui poliitika lubab, postitub täpselt üks originaaltoiming alltoodud väärtustega. Kui periood on suletud või poliitika keelab automaatse postituse, ei kirjutata D1 Z-d ümber ega muudeta summat D2 hindade põhjal: juht näeb erandit, kõik kanded ootavad (mitte poolik müük). Oluline: eeldatav kassa D1 on 5900 s ainult enne esialgset sulgemist või eraldi oodatud aruandes, mitte juba kinnitatud Z paranduseks. Kordus ×3 ning kadunud vastus ei dubleeri makset, laokannet ega köögitööd; köögimärkus säilib, kui selle kohalejõudmine pole kinnitatud, ei näita POS „saadetud“.

```json
{
  "id": "PRIME-LAB-V02",
  "evidence": "M, 5 arithmetic values verified, runtime not tested",
  "input": {
    "captured": {
      "qty": 2,
      "unitPriceCents": 500,
      "rowDiscountCents": 100,
      "warehouse": "A",
      "unitsPerItemGrams": 250,
      "costPerKgCents": 600,
      "businessDate": "D1",
      "kitchenNote": "no onion"
    },
    "later": {
      "unitPriceCents": 650,
      "warehouse": "B",
      "unitsPerItemGrams": 300,
      "costPerKgCents": 800,
      "businessDate": "D2"
    },
    "stockGrams": {
      "A": 2000,
      "B": 3000
    },
    "openingCash": 5000
  },
  "expected": {
    "totalCents": 900,
    "cogsCents": 300,
    "warehouseAGrams": 1500,
    "warehouseBGrams": 3000,
    "expectedCashCents": 5900
  }
}
```

## Kohalik tööjärjekord (ei blokeeri AXARi #44)

1. 02 kontrolli SQL-i füüsiline terviklus ja kirjutuskaitse, seejärel 03 päis, räsi, maht, taaste ja sama kontroll **ilma originaale muutmata**. Võrdle ainult anonüümseid skeemi- ja moodulitüüpide muutusi, päris kronoloogia tõenda varukoopia metaandmetest.
2. Kohapeal käivita staatiline analüsaator, loe kriitiliste SQL-moodulite tegelik reegel, kontrolli täpselt sündmust, tehingupiiri, vea- ja korduskäitumist. Esimeseks C01+C03 ning C04+C05, siis ülejäänud valdkonnad. Ära märgi ülejäänud 466 reegleid selle põhjal tõendatuks.
3. Nuppude ja ekraanide inventuur versiooniti: roll + nähtavus + sisend + dokument/olek + tehing + raha/ladu/maks + logi + aruande väli + katkestuse tulemus. Ainult seaduslikult käivitatav klient, eraldatud sünteetiline keskkond; muidu J/K kirje, mitte T. Aruannetele sama nimetaja meetod. Mahtu mõõta kinnitatud inventuuri, mitte oletuse järgi.
4. Iga uue tõendi külge: versioon või SHA, tõendiliik, kontrollitav tulemus, sõltuvus, piirang. Claude hindab paralleelselt AXARi lähtekoodi, AION vaidlustab tõendi ja testiootuse. #44 kandidaat fikseeritud SHA-l; kui #179 sõltuvus puudub, V01 märgitud blokeerituks, mitte kergemaks tehtud.

**CC4000 esmased allikad:** [Saatelehed](https://ektaco.ee/helpcenter/compucash-4000-kontor/ladu/saatelehed-cc4000/) · [Arvete register](https://ektaco.ee/helpcenter/compucash-4000-kontor/muugijuht/arvete-register-cc4000/) · [Peakassa ja offline](https://ektaco.ee/helpcenter/kassa/cc4000-kassa/peakassa-ja-offline-too-cc4000/) · [Kontori KKK](https://ektaco.ee/helpcenter/compucash-4000-kontor/kkk/korduma-kippuvad-kusimused-mis-on-seotud-cc4000-kkk-kontoriga/). Need pole CC5 allikad. 
