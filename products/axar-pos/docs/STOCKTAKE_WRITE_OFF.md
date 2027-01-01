# Mahakandmine ja inventuur (#60 S1, lünk G1)

Enne seda sai kaup laost lahkuda ainult müügi, tootmise, ladudevahelise liikumise või tarnijale
tagastuse kaudu. Riknenud, purunenud või töötajate söödud kaubal polnud dokumenti. Ka loendamisel
leitud vahet polnud võimalik kirja panna. Laoseis ja tegelikkus läksid seega paratamatult lahku.

## Mahakandmine

`POST /api/v1/inventory/write-offs` (Idempotency-Key päis kohustuslik, õigus `inventory`, ainult oma
asukoha ladu)

| Väli | Tähendus |
|---|---|
| `warehouse_id` | ladu, millest kaup läheb |
| `reason` | `spoiled` riknenud · `damaged` purunenud · `expired` aegunud · `staff` töötaja toit · `sample` degusteerimine · `other` muu (vajab `note`) |
| `lines[]` | kas `{item_id, qty_micro}` (laokaup) või `{product_id, quantity}` (menüütoode portsjonites) |

- Menüütoode laotakse lahti müügi reegliga: kehtiv retsept äripäeva järgi või seotud laokaup.
  Laoga sidumata toodet (`stock_mode=none`) maha kanda ei saa (422).
- Liikumise liik on `write_off`. Väärtus arvutatakse keskmise omahinnaga (`_consume`,
  `to_cogs=False`). See on **kulu, mitte müüdud kauba kulu** (marginaaliaruande COGS ei muutu).
- Rohkem kui laos on: kanne tehakse, laoseis läheb miinusesse ja rida märgitakse
  `negative_stock`. Sama reegel kehtib müügil. Kooskõla kontroll R10 näitab hoiatust, mitte viga.
- Sama võti ja sama sisu annab esimese dokumendi tagasi (200). Sama võti teise sisuga annab 409.
  Kahe samaaegse sama võtmega päringu korral jääb üks dokument (unikaalne `(tenant, idempotency_key)`).
- Auditisündmus `stock.written_off`.

## Inventuur

**Iga kaup võrreldakse selle hetke laoseisuga, mil ta loeti (F155, 28.12).** Loendamise ajal võib müüa. Enne võrreldi
kõike inventuuri alguse seisuga: 24 pudelist müüdi 2, riiulist loeti õiged 22 ja programm kandis veel 2 maha.

- Ilma `as_of` väärtuseta alustatud inventuuris (`as_you_go`) saab rida oma loendushetke `counted_at`. Sama arvu
  korduv saatmine hetke ei muuda. `counted_ago_s` ütleb, kui kaua rida ühendust ootas.
- Antud `as_of` tähendab, et kõik loeti sel hetkel ja kantakse paberilt sisse. Nii käituvad ka enne 0087 alustatud mustandid.
- Kui sama kauba on teine, juba kinnitatud inventuur hiljem üle lugenud, tuleb 409 `count_order` koos kauba nimega.
- Allpool tähendab „loendushetk“ või `as_of` esimesel juhul rea enda hetke.

**Loetud kogus jääb kehtima, ka siis, kui varasem sündmus jõuab kohale hiljem (F156, 28.12).** Kinnitatud inventuur ütleb:
„hetkel T oli riiulis X“. Mis toimus enne T, on X-i sees juba arvesse võetud. Enne seda reeglit läks 22 loetud pudelist 20,
kui kassa saatis kaks varem müüdud pudelit alles pärast kinnitamist.

- Hiljem saabunud varasem liikumine kantakse oma õige ajaga ja kõige varasem hilisem inventuur võtab selle vastupidise
  kandega vastu (`ref_type = stock_count_late`, hetk = loendushetk). Loetud kogus ei muutu, müügi omahind jääb müügile.
- `GET /inventory/counts/{id}` näitab seda real (`late_qty_micro`, `late_value_cents`) ja kokkuvõttes (`late_cents`).
- Liikumine, mahakandmine ja tootmine võtavad `happened_at` ehk millal see tegelikult toimus: ajavööndiga, mitte tulevikus,
  kõige rohkem 92 päeva tagasi. Tühi tähendab „praegu“. Kontoris on väli peidus nupu „Juhtus varem?“ taga.
- Arve või saateleht, mille kaup loeti selle kuupäeval või hiljem, küsib kinnitamisel (409 `counted_since`): kas kaup oli
  loendamise ajal juba riiulis? Vastus läheb kaasa `happened_at` väljal. Kaubad annab `GET …/documents/{id}/counted-since`.
- Kontoris kirjutatud kellaaeg on alati Eesti aeg, mis tahes vööndis arvuti ka on.

| Samm | Päring | Reegel |
|---|---|---|
| Alusta | `POST /inventory/counts {warehouse_id, as_of?, note?}` | `as_of` (vaikimisi praegu) ei tohi olla tulevikus ega varasem kui selle lao viimane kinnitatud inventuur (409 `count_order`) |
| Loe | `PUT /inventory/counts/{id}/lines` | `counted_qty_micro` ≥ 0 või `null` (= lugemata, ei muuda midagi); iga kaup üks kord |
| Vaata | `GET /inventory/counts/{id}?blind=true` | pime vaade peidab arvestusliku koguse ja vahed, et need loendajat ei suunaks |
| Kinnita | `POST /inventory/counts/{id}/post` | vt allpool; teine kinnitamine ei kanna midagi uuesti (200) |
| Tühista | `POST /inventory/counts/{id}/cancel` | ainult mustand; kinnitatud inventuur on lõplik (409 `count_not_draft`) |

Kinnitamisel tehakse järgmist:

1. Inventuuri ja lao read lukustatakse (`FOR UPDATE`). Kaks sama lao inventuuri ei saa korraga
   kinnituda. Kui hilisem on juba kinnitatud, saab varasem vastuseks 409 `count_order`.
2. Kui mõni müük või tagastus enne `as_of` hetke pole veel laotöötlejast (`stock.consume`) läbi
   käinud, tuleb vastuseks 409 `pending_stock_events`. Hiljem tehtud müük kinnitamist ei takista.
3. Lugemata 0 vajab `confirm_zero=true`, sest tühi lahter ja „laos pole midagi“ on eri asjad.
4. Iga loetud kauba kohta arvutatakse `vahe = loetud − arvestuslik kogus hetkel as_of`.
   Arvestuslik kogus on kõigi liikumiste summa, mille `created_at ≤ as_of`. Müügi liikumine
   kannab müügi aega, mitte töötlemise aega.
5. Vahe kantakse **praegusele** saldole. Pärast loendushetke tehtud müügid jäävad alles.
   Näide: arvel 10 kg, loetud 10 kg, pärast loendust müüdi 0,2 kg → kinnitamise järel 9,8 kg.
6. Ülejääk (`count_gain`) hinnatakse kauba **kaalutud keskmise omahinnaga** selles laos
   (`last_unit_cost_micro`: keskmine pärast viimast liikumist, mille järel saldo oli positiivne).
   Kui ladu on tühi või miinuses, kasutatakse viimast teadaolevat keskmist. See on kooskõlas
   ADR-0011-ga. **Parandus 18.12:** varasem tekst „viimane ostuhind“ oli vale. Kood ei ole kunagi
   viimast ostuhinda eraldi hoidnud, seda kinnitavad nüüd testid. Puudujääk (`count_loss`) läheb
   välja keskmise omahinnaga ja on kulu, mitte COGS. Liikumised kannavad `created_at = as_of`.
7. Rida jätab alles arvestusliku koguse, vahe ja väärtuse. Dokument jätab alles kogu ülejäägi ja
   puudujäägi, kinnitaja ja aja. Auditisündmus on `stock.count.posted`.

## Kontor

„Ladu“ alla tulevad vahekaardid **Mahakandmine** ja **Inventuur**. Inventuur avaneb vaikimisi pimedana.
Linnukese eemaldamisel näeb arvestuslikku kogust ja vahet. Kogus 0 küsib eraldi kinnitust („jah, 0“).
Iga loetud rea juures on loendamise kellaaeg. Enne kinnitamist näitab leht suurimad vahed ja lugemata kaubad.
„Loetud varem paberile?“ avab kuupäeva ja kellaaja välja ning kogu inventuur kehtib selle hetke kohta.

**Müügid, mis on alles laoseisu jõudmas.** `GET /inventory/counts/{id}` annab mustandil välja
`pending_stock_events`: mitu müüki või tagastust enne `as_of` hetke ei ole veel laos kirjas. Kuni see ei
ole 0, ei ole vahed lõplikud. Kontor ütleb seda ja uuendab ise ainult arvestusliku koguse, vahe ja
väärtuse; sisestatud kogused jäävad alles. „Kinnita inventuur“ ootab samal põhjusel (409
`pending_stock_events`) ise kuni 20 sekundit ja kinnitab siis, ilma uue vajutuseta. Oodates on väljad
lukus. Kui inimene inventuurist lahkub, siis enam ei kinnitata. Kui müügid 20 sekundiga kohale ei jõua,
tuleb senine teade ja nupp töötab uuesti.

## Teadlikult tegemata (järgmised lõigud)

- Mahakandmise ja inventuuri kulu ei lähe veel raamatupidamise eksporti (`books.export` kannab ainult
  müüki ja tagastust). Kulu on laoliikumistes olemas ja vaadatav, kuid ekspordi kanne vajab eraldi
  kontoplaani otsust.
- Kahjude vaade (`losses.py`, kontori „Kaod“) näitab ainult tühistusi ja tagastuse jäätmeid. Sinna ei
  ole veel lisatud mahakandmisi ega inventuuri puudujääke.
- Partiid ja säilivusajad puuduvad. Kogus on lao ja kauba kaupa.
- Neljasilmapõhimõte puudub. Kinnitada võib sama juht, kes inventuuri tegi. Suure puudujäägi
  piirmäär ja teise juhi kinnitus on eraldi otsus.

## Testid

- `tests/test_stocktake.py`: SQLite ja PostgreSQL, sh samaaegsed kinnitused.
- `tests/test_stocktake_auth.py`: päris seansid. Kassapidaja ei tohi, teise asukoha juht ei tohi.
- `tests_e2e/test_stocktake_ui.py`: moodul „ladu“.
- `tests_e2e/test_stocktake_pending_ui.py`: laotöötleja käivitub ainult testi käsul, nii et ootamine on korratav.

## Loendamine kirjutades või rääkides (T9, 30.12)

Pooleli inventuuris „Kirjuta või räägi“: „limonaad kolm kasti viis, jahu 9,5 kg, sool null“. Programm näitab kirjutamise ajal,
mida ta mõistis, ja üks vajutus kannab selged read samasse loendusse. Edasi kehtib kõik nagu trükitud kogusel: salvestamine,
ühenduse katkemine, ülevaatus ja kinnitamine.

- **Ei ole tehisaru ega teenus.** Reeglid on lehel endal (`count-text.mjs`). Rääkimiseks on telefoni klaviatuuri mikrofon; seda, kuhu
  klaviatuur heli saadab, määrab telefoni seadistus, mitte AXAR. AXAR ise heli ei salvesta ega saada.
- **Mõistab:** arvud numbrite ja sõnadega („kakskümmend viis“, „üheksa koma viis“, „kolm ja pool“), ühikud, kauba pakendid, käändes nimed,
  järjekord „3 kasti limonaadi“, kauba triipkood, arv kauba nimes („Mineraalvesi 0,5 l 24“).
- **Ootab inimest:** mitu sobivat kaupa või pakendit, nimi ainult osalt sama, kogus puudub, vale ühik, pool tükki, kaks arvu järjest, null.
- **Juba loetud kaup:** inimene valib, kas kirjutada asemele või liita. Sama kaup kahel riiulil samas tekstis liidetakse.
- Fotolt lugemist ei ole: see vajab tasulist tehisaru ja omaniku otsust.
