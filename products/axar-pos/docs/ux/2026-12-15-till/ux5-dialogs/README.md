# UX-värav samm 4a: kassa dialoogid ja PIN-ekraan – klaviatuur ja fookus

Omaniku nõue 15.12 (#60), auditiplaani punkt 4: olekud, modaalide kattumine, klaviatuur ja fookus.
Mõõdetud `main` @ `788a2ce`, kassa 1024×768, Chromium (Playwright).

## Leiud

| # | Raskus | Leid | Kordamine |
|---|---|---|---|
| D1 | **P1** | Sularahamakse dialoogi ajal läks Tab pärast „Kinnita makse“ nuppu dialoogist välja taustale: menüü, kassa menüü, otsing, sooldout-lüliti ja kõik tooted. Enter tootel (või klaviatuurina töötav vöötkoodilugeja) lisas toote dialoogi taha korvi. Dialoog küsis 2,50 €, korv näitas 5,80 €. Müük salvestati 2,50 € (server arvutab õigesti), kuid teine toode **kadus pärast makset korvist**, kuigi kassapidaja arvas, et see on müüdud. | Kohv → Sularaha → Tab ×18 → Enter |
| D2 | **P1** | Lukustatud kassas (PIN-ekraan) liikus Tab samamoodi taustale: korvi, kassa menüüsse ja toodetele. | Logi sisse → Lukusta → Tab |
| D3 | P2 | Pärast dialoogi sulgemist jäi fookus `<body>`-le (nt pärast „Ava kassa“): klaviatuuriga kasutaja kaotas koha. | Ava kassa → Escape |

Pildid samal serveril, sama tegevus (Kohv → Sularaha → Tab kuni tooteni → Enter):

| Enne (`main`) | Pärast |
|---|---|
| ![enne](before-1024x768-pay-dialog-tab-enter.png) | ![pärast](after-1024x768-pay-dialog-tab-enter.png) |

Enne: korvis 2 rida, 5,80 €; dialoog 2,50 €. Pärast: Tab ei jõua ühegi tooteni, korvis 1 rida, 2,50 €.

## Parandus (ainult `static/one/app.mjs`)

- Kui dialoog või PIN-ekraan on avatud, on kõik nende taga `inert`: sinna ei saa fookust, klikki ega
  klahvi. Üks `MutationObserver` jälgib mõlema `hidden`-atribuuti, seega katab see kõik teed
  (makse, tagastus, taastamisekraan, lukustus, sessiooni kadumine). Dialoog ise on PIN-ekraani ajal samuti `inert`.
- Sulgemisel naaseb fookus nupule, mis dialoogi avas. Kui seda enam pole, siis makseklahvile, muidu
  esimesele tootele. Sisestusvälja ei fokusseerita, et tahvli klaviatuur ei hüppaks ette.
- Server, raha, õigused ja migratsioonid jäid puutumata. Olemasolevad sulgemiskeelud (ootel makse,
  taastamine) kehtivad edasi.

## Test

`tests_e2e/test_till_dialog_focus_ui.py` (moodulid `kassa`, `oigused`):

1. Kassa avamise dialoog: Tab ×12 jääb dialoogi; Escape ja edukas avamine ei jäta fookust `<body>`-le.
2. Makse dialoog: Tab ×40 jääb dialoogi; tootele ei saa fookust ka skriptiga; „/“ ei vii otsingusse.
   Korvis jääb 1 rida, 2,50 €. Escape tühistab ja fookus naaseb „Sularaha“ nupule. Tšekk: KOKKU 2,50 €.
3. Lukustus: Tab ×30 jääb PIN-ekraanile; pärast uut sisselogimist on taust taas kasutatav ja korv muutumata.

Punktid 1–2 on üks test, punkt 3 teine. Vana `app.mjs`-iga kukuvad mõlemad testid.

## Tegemata

- Mobiilivaate (390×844) dialoogid ja kontori (`/office`) dialoogid – järgmised sammud.
- Laadimise ja ühenduseta olekud dialoogis – osaliselt kaetud olemasolevate testidega
  (`test_offline_banner.py`, `test_crash_recovery*.py`), eraldi mõõtmata.
- Vöötkoodilugeja päris seadmega pole proovitud; test kasutab klaviatuuri.
- Inimproov.
