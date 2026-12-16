# UX-4d: kontori seadistus ja aruanded, mõõdetud (#60, omanik 15.12)

UX-värava samm 3d. Kontoris on omanik (parool ja TOTP), ekraan 1280×800. Kassa on uus seade, ekraan 1024×768, sisselogimine ainult PIN-iga ja kassa tuleb serverist. Demo-identiteeti ei kasutata. Mõõtmisel töötas taustatööline protsessi sees.

Test: `tests_e2e/test_office_setup_workflow_ui.py`. Kordamiseks (kaustast `products/axar-pos`):

```
AXAR_UX_REPORT=measure-after.json AXAR_SHOT_DIR=. python -m pytest tests_e2e/test_office_setup_workflow_ui.py
```

## Ahel

1. Kontorisse sisselogimine. Esimene kood on valesti trükitud, siis sisestatakse õige kood ja „Logi sisse“ vajutatakse kaks korda.
2. Töötajad → „Lisa töötaja“.
   - Esmalt vajutatakse ilma nimeta, mis annab vea.
   - Siis sisestatakse nimi „Liis“ ja „Lisa ja genereeri PIN“ vajutatakse kaks korda.
   - Roll „kassapidaja“ ja asukoht on vaikimisi õiged, neid ei pea puudutama.
3. Seadmed → „Seo uus seade“ → nimi → „Loo sidumiskood“ vajutatakse kaks korda.
4. Uues seadmes sisestatakse sidumiskood, seejärel Liisi PIN (6 klahvi) ja „Logi sisse“. Kassa tuleb serverist.
5. Vahetus:
   - kassa avamine algsummaga 50,00;
   - müük 2 × Kohv + Latte = 8,80 sularahas;
   - kassa sulgemine, loetud 58,80.
6. Kontoris vaadatakse vahetust ja suletakse päev (Z). „Kinnita“ vajutatakse kaks korda.

## Tulemus (`measure-after.json`)

| Samm | Puudutusi | Klahve | Eelarve testis |
|---|---|---|---|
| Kontori sisselogimine koos koodi parandusega | 5 | 35 | 5 / 35 |
| Töötaja lisamine (koos tühja nime veaga) | 5 | 4 | 5 / 4 |
| Seadme sidumine | 4 | 7 | 4 / 7 |
| Uue seadme sidumine ja PIN-iga sisselogimine | 9 | 19 | 9 / 19 |
| Vahetus: avamine, müük, sulgemine | 14 | 10 | 14 / 10 |
| Vahetuse vaade ja päeva sulgemine (Z) | 3 | 0 | 3 / 0 |

Käsitsi arvutatud summad on kontrollitud nii ekraanil kui ka serveris:
- vahetus: algsumma 50,00, sularahamüük 8,80, oodatud 58,80, loetud 58,80, vahe 0,00;
- Z-aruanne nr 1: 1 müük, kokku 8,80 €.

Serveris on lõpuks:
- 1 uus töötaja;
- 1 seade;
- 1 sidumiskood (`enroll_code.create`);
- 1 ebaõnnestunud kontori sisselogimine.

Brauser saatis 2 sisselogimist, 1 töötaja, 1 sidumiskoodi ja 1 päeva sulgemise päringu.

## Leiud

| # | Prioriteet | Leid | Olek |
|---|---|---|---|
| O1 | **P1** | Vale koodi järel oli veateade nupu „Logi sisse“ all. 1280×800 ekraanil jäi see nähtavast alast välja ja oli inglise keeles („wrong login, password or code“). Lisaks tühjendati parool ja kood. Inimene nägi ainult tühje välju ega teadnud, mis juhtus. Ta pidi kogu parooli uuesti sisestama: 18 klahvi rohkem. | **Parandatud.** Teade on nupu kohal ja eesti keeles ning ütleb, mida teha (kood vahetub iga 30 s järel). Parool jääb alles, kood tühjendatakse ja fookus läheb koodiväljale. Server kontrollib edasi kõiki kolme ja loeb iga ebaõnnestumise. |
| O2 | **P1** | „Loo sidumiskood“ topeltpuudutus lõi **2 kehtivat sidumiskoodi**. Teist koodi ei näidatud kunagi, aga see kehtis kuni aegumiseni. | **Parandatud.** Nupp on päringu ajal lukus. Tulemus on 1 kood. |
| O3 | P2 | Sisselogimise vormil puudus kaitse topeltsaatmise vastu. Topeltpuudutus võis saata sama koodiga teise katse, mis läheb lukustusloendurisse. Seda ei mõõdetud eraldi, sest vana koodiga kukub test juba O1 juures. | **Parandatud.** Päringu ajal teist ei saadeta. Test kontrollib, et sisselogimise päringuid on täpselt 2 (vale kood ja õige kood) ning ebaõnnestumisi 1. |
| O4 | P2 | „Lisa ja genereeri PIN“ topeltpuudutus saatis 2 päringut. Teise lükkas server tagasi (409, nimi on juba olemas), nii et töötajaid tekkis ikkagi 1. | **Parandatud.** Saadetakse 1 päring. |
| O5 | P2 | Sidumiskood on 19 märki, mis tuleb uues seadmes käsitsi sisse trükkida (19 klahvi). | Avatud. Lühem kood või QR nõuab turvaotsust (koodi entroopia ja aegumine). Seda ei muudetud. |
| O6 | P2 | Kontoris on 13 vahekaarti, mis jagunevad 1280×800 ekraanil kahele reale. Igapäevane vaade (Vahetused) on esimene, aga harvad seadistused on samas reas. | Avatud. Rühmitamine (nt Igapäevane / Seadistus) on järgmine eraldi samm. |

Negatiivne kontroll `main`-i failidega:
- vana `app.mjs`: test kukub, sest viga oli ingliskeelne ja parool tühjendati;
- vana `office-devices.mjs`: `enroll_code.create` = 2;
- vana `office-staff.mjs`: töötaja POST-päringuid oli 2.

Pildid:
- `before-login-wrong-code.png` / `after-login-wrong-code.png` (1280×800);
- `after-z-report.png`.

PIN-i ja sidumiskoodiga pilte ei avaldata. Need on küll ühekordse testibaasi omad, aga PIN-i ja koodi ei panda repos olevale pildile.

Muutmata jäid server, raha, KM, õigused ja migratsioonid. Muudetud on ainult kontori kasutajaliides ja test.

## Tegemata

- Toote ja hinna lisamine koos nelja silma kinnitusega. Selleks on vaja teist kontorikasutajat. Ahel on juba olemas `test_golden_journey_ui.py`-s, kuid vajutuste eelarvet sellele pole.
- Mobiilivaade (390×844) ja 1920×1080 kontoris.
- Inimese proov. Ükski automaattest ei asenda seda.
