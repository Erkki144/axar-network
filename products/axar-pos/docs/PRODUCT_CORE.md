# AXAR ONE – PRODUCT CORE: arhitektuur ja viilud

Staatus 18.12.2026: **ettepanek + viil 1 programmeeritud ja testitud, sõltumatult kontrollimata.**
Omaniku otsuseid vajavad kohad on märgitud **[OTSUS]**.

## 1. Mida uurisime (avalikud allikad, mitte täielik analüüs)

| Süsteem / standard | Mida teeb hästi | Puudus / risk | Mida AXAR võtab |
|---|---|---|---|
| GS1 (GTIN-hierarhia, GDSN) | Iga pakenditase (põhiühik → sisepakend → kast → alus) on eraldi GTIN, mis viitab põhiühikule; koguse muutus = uus GTIN | Toiduainete “sort/vorm/grupp” ei ole GTIN-i asi | Pakend on oma suurusega **muutumatu** kirje (P1 `item_packs` juba nii); suurus muutub → uus pakend |
| LanguaL (tahuline toidukirjeldus) | Toode = mitu sõltumatut tahku: tooteliik, allikas, osa, füüsiline vorm, kuumtöötlus, töötlemis- ja säilitusviis, pakend | Liiga detailne köögi igapäevatööks | **Tahud, mitte puu**: “riivitud” on töötlemisvormi tahk, mitte juustusort |
| FoodOn (LanguaL järglane, ontoloogia) | Semantilised seosed (on-osa, valmistatud-millest) | Raske hallata väikeettevõttel | Seosetüübid on piiratud loend, mitte vaba graaf |
| Toast xtraCHEF | Arverida = “invoice item”; mitu invoice item'it grupeeritakse üheks “product”'iks retseptide ja laoarvestuse jaoks; uued read peatuvad ülevaatusel | Sõltub OCR-ist ja käsitsi kaardistamisest | Täpselt see eraldus: **tarnija rida ≠ meie kaup**, seos kinnitatakse inimese poolt ja õpitakse |
| Odoo | Toote mall + variant; tarnijainfo (tarnija kood, nimi, hind, min kogus) on eraldi kirje; ostu-UoM sama kategooria sees | Variandid ja UoM kategooriad on kasutajale keerulised | Tarnija artikkel eraldi kirjena; ühikud ainult kg/l/tk + pakend |
| Lightspeed | Pakendiformaat põhiühikust (kast 24 pudelit → +24) | Tarnija koodi eraldi välja avalikust dokumentatsioonist ei leidnud | Sama: vastuvõtt teisendab pakendid põhiühikuks serveris |
| Erply | Ostuarve import sobitab koodi, UPC või nime järgi | Mitme sobivuse korral **valib juhusliku** – just see, mida me ei tohi teha | Mitmetähenduslik = konflikt, mitte valik |
| CC4000 / CC5 | (konfidentsiaalne; ainult omaniku arvutis olevad anonüümsed kokkuvõtted, CC5 avalik juhend) | – | Ei pöördprojekteeri |

Allikad: gs1.org GTIN-reeglid ja GDM juhend, langual.org, Nature npj Sci Food 2018 (FoodOn), Toast support “xtraCHEF Item Review / Assign Invoice Items to Products”, Odoo dokumentatsioon ja moodulid, Lightspeed K/O-series help, wiki.erply.com “Importing purchase invoices”. SAP, Directo: veel uurimata.

## 2. Mudel: neli suhet, mida alati eristame

| Suhe | Tähendus | Kus elab | Kes otsustab |
|---|---|---|---|
| **identne** | sama füüsiline kaup (sama kaup eri pakendis, eri tarnija koodiga, eri nimetusega) | `items` + `item_packs` + `supplier_item_names` | inimene kinnitab üks kord, siis teada |
| **sarnane** | nimelt lähedane, aga võib olla erinev (Piim 2,5% vs 3,5%) | ainult arvutatud soovitus, mitte salvestatud | süsteem **ei kinnita kunagi** |
| **asendatav** | retseptis võib kasutada teist (mozzarella ↔ gouda pitsas) | tulevane `recipe_substitutes` retsepti tasemel | omanik/kokk; õppimine ei muuda |
| **ühine grupp** | sama toorainegrupp (piimad), omadused jäävad kaubale | tulevane `ingredient_groups` (kaup võib olla mitmes) | omanik |

Tahud (mitte puu): tooteliik/sort, töötlemisvorm, säilitus, allergeenid – kauba atribuudid, mitte kategooria tasemed. Üks kaup võib olla mitme tarnija, pakendi, retsepti ja grupiga seotud.

## 3. Viilud (üks terviklik asi korraga)

| Viil | Sisu | Staatus |
|---|---|---|
| P1 | pakendid, ribakood, tarnija kood, pakendirida → põhiühik | programmeeritud, testitud (#196) |
| S1 | tarnija nimetus/kood dokumendireal, deterministlik sobitamine (teada / konflikt / soovitus / tundmatu), õppimine ainult kinnitusega | programmeeritud, testitud (#197) |
| S2 | vastuvõtu kontroll rida-realt: OK / puudu / kahjustatud / üle, lattu läheb saabunu, pretensioon | programmeeritud, testitud (#199); originaal kõrval → koos OCR-iga |
| **G1** | laokaupade rühmapuu (tooraine / pooltoode / müügikaup / pakend), kaubaregister „Kaubad“, hulgi ümberpaigutus eelvaatega | **programmeeritud, testitud (see haru)** |
| G2 | müügi- ja aruandlusklassifikatsioon eraldi kassamenüüst (sama toode mitmes menüüs), rühma vaikeseaded kontrollitud pärilikkusega | kavandatud; vaikeseadete pärilikkus → **[OTSUS]** |
| S3 | ostuhinna ajalugu tarnija + pakendi kaupa, hinnamuutuse mõju retseptidele | ajalugu tarnija kaupa tehtud (laokaart); pakendi kaupa ja mõju retseptidele kavandatud |
| S4 | toorainegrupid + retseptipõhine asendatavus | kavandatud, vajab **[OTSUS]** grupeerimise reeglid |
| S5 | allergeenid/säilitus kaubakaardil (ühtne tootekaart) | kavandatud, toiduohutus → **[OTSUS]** |
| S6 | duplikaatide avastus (sarnased kaubad meie registris) – ainult soovitused | kavandatud |
| OCR | foto/PDF tuvastus | **[OTSUS]**: tasuline AI/OCR vajab eraldi luba; seni käsitsi + skanner + CSV |

## 4. Viil S1 – ärireeglid (deterministlik, ilma AI-ta)

1. Rea võti = `name_key`: Unicode NFKC, väiketähed, koma→punkt numbris, number ja ühik lahku (“25KG” → “25 kg”), kirjavahemärgid → tühik.
2. **Teada**: aktiivse pakendi ribakood (pakend sellele tarnijale või tarnijata), selle tarnija kood aktiivsel pakendil, selle tarnija **inimese kinnitatud** nimetus. Üks vastus → `matched`, eeltäidetud. Mitu erinevat → `conflict`, midagi ei eeltäideta.
3. **Soovitus**: sarnasus (järjekorrast sõltumatu) kaupade, pakendite ja kõigi kinnitatud nimetuste vastu; ≥ 0,55; kuni 3. Kogused võrreldakse täpsete murdarvudega (500 g = 0,5 kg; 33 cl = 0,33 l). Erinev kogus/protsent → `relation = differs`, skoor −0,15, selgitus näha.
4. **Õppimine**: ainult dokumendi salvestamisel real, kus inimene märkis “jäta meelde”; samas tehingus auditikirje `stock.supplier_name_learned` (ka mis oli enne). Ühe nime eri tähendused samal dokumendil → keeld. Ümbersuunamine ei muuda vanu dokumente.
5. Andmebaas: unikaalne (tarnija, võti); tühi võti keelatud; PG RLS; rakenduse roll võib muuta ainult kaupa/pakendit, mitte võtit, tarnijat ega kinnitajat; kustutada ei saa.

## 4b. Viil S2 – vastuvõtu kontroll (deterministlik)

1. Arve või saateleht salvestatakse märkega **„Kontrolli kaup enne lattu võtmist"** (`review`). Ilma märketa töötab kõik nagu varem.
2. Iga rida saab kontrolli: **OK** (täpselt paber), **puudu** / **kahjustatud** (vähem kui paberil, 0 lubatud; kahjustus vajab märkust), **üle** (rohkem). Pakendireal antakse saabunud pakkide arv.
3. Väärtus ilma eraldi summata = paberi ühikuhind × saabunud kogus (`half_up`); 0 saabunud ⇒ 0 €.
4. Kontrollid on **ainult lisatavad** (andmebaasis rakenduse rollil ainult SELECT/INSERT); meelemuutus = uus rida, kehtib uusim, mõlemad auditis (`stock.line_checked`, ka mis oli enne).
5. Kinnitamine on lubatud alles siis, kui **iga rida on kontrollitud**; lattu läheb saabunu (0-rida ei tekita liikumist), transport jaotub saabunu järgi; kui midagi ei saabunud, transporti ei broneerita.
6. Paberi read jäävad muutmata. Vahe (saabunu − paber) on rea `difference` ja kontori arvete loendis **pretensiooni** rida.
7. Tagastus tarnijale on piiratud saabunuga; hilisem arve saatelehele arvutab hinnavahe saabunu pealt; arve, mis viitab saatelehele, ei saa ise kontrollitav olla (kontrollitakse saatelehte).
8. Mutatsioonid `tools/mutate_checks.py`: 19/19 tapetud.

## 4c. Viil G1 – laokaupade rühmad (AION 18.12 20:21, ARCHITECT-kavand)

**Olemasolev seis enne G1 (kontrollitud koodist):** müügitoodetel on rühmapuu `product_groups` (P1-1a: tsüklikeeld, aktiivsete toodetega rühma ei saa deaktiveerida) ja eraldi kassamenüü tekst `products.category`. Laokaupadel (`items`) rühma polnud, ainult `kind`.

**Kavand: kolm eraldi telge, mida ei segata.**
1. **Laoklassifikatsioon** (`item_groups`, G1): kust ladu, inventuur ja ost kaupa leiavad.
2. **Müügi/aruandlusklassifikatsioon** (`product_groups`, olemas) ja **kassamenüü paigutus** (`category`, hiljem menüüd): G2.
3. **Asendatavus** retseptis: eraldi reeglid, mitte rühma omadus (S4, **[OTSUS]**).

**G1 reeglid (deterministlik):**
- nimi 1–100 märki; sama vanema all ei tohi olla sama nimega rühma (tõstutundetu);
- rühm ei saa olla iseenda ega oma alampuu all; puu sügavus on kuni 6 taset, ka koos tõstetava alampuuga;
- rühma ei kustutata, vaid arhiveeritakse, ja ainult siis, kui seal pole aktiivseid kaupu ega alamrühmi;
- arhiveeritud vanema alla ei saa luua ega taastada rühma, lisada kaupa ega kaupa tõsta;
- kaup kuulub ühte rühma. Ümberpaigutus muudab ainult rühma: laokannet ei teki, väärtus ja SKU jäävad samaks (test võrdleb liikumiste arvu ja saldosid);
- eelvaade tagastab täpselt sama muudatuste nimekirja ega kirjuta midagi (ka teenuse tasemel);
- audit `stock.item_group_saved` (was/now) ja `stock.items_regrouped` (iga kauba eelmine rühm). Eelvaade auditikirjet ei tee;
- PG: RLS, rakenduse rollil puudub DELETE ja tenant_id muutmise õigus.

**Kasutus:** Ladu → Kaubad. Vasakul puu loendusega, paremal otsitav tabel. Alamrühm ja uus kaup luuakse valitud rühma. Hulgi ümberpaigutusel näeb enne kinnitust eelvaadet („Kartul: rühmata → Kuivained › Jahu“).

**Mõõtmine** (`tools/bench_groups.py`, 100 000 kaupa, 410 rühma, SQLite, 1 protsess, 30 kordust):

| Päring | p50 | p95 | p99 | read |
|---|---|---|---|---|
| puu koos loendustega | 34,1 ms | 36,7 ms | 38,9 ms | 410 |
| ülemise taseme alampuu | 10,9 ms | 11,5 ms | 11,7 ms | 9 608 |
| lehtrühm | 0,6 ms | 0,7 ms | 0,7 ms | 291 |
| nimeotsing | 14,9 ms | 15,6 ms | 15,6 ms | 920 |
| 500 kauba ümberpaigutuse eelvaade | 4,3 ms | 6,5 ms | 56,9 ms | 498 |

Brauser joonistab korraga kuni 500 rida. Suurema loendi korral otsib server (Enter), et 100k kaupa ei läheks DOM-i.

**Teadaolevad piirid:**
- SQLite `lower()` ei muuda täpitähti väiketäheks (Õ/Ä/Ö/Ü), PG muudab. Tootmises on PG.
- Hiirega lohistamist ja kiirklahve veel pole; rühma vaikeseadeid (asukoht, printer) ei ole (G2).
- Klikkide ja aja võrdlus CC4000/CC5-ga pole tehtud. See vajab avalike juhendite teekondade kaardistust (PRIME/SCOUT maatriks), mitte oletust.

Mutatsioonid `tools/mutate_groups.py`: 14/14 tapetud.

## 5. Mõõtmised (sünteetilised andmed, `tools/bench_receiving.py`, SQLite, 1 protsess)

100 000 kaupa, 10 000 pakendit tarnija koodiga, 1 000 kinnitatud nimetust. Read: 25 % tarnija kood,
20 % kinnitatud nimetus (teises kirjas), 30 % kirjaviga, 15 % sõnad teises järjekorras, 10 % tundmatu.

| | enne parandust (L12) | pärast |
|---|---|---|
| 10 rida: dokument p50 / p95 / p99 | 2,36 / 2,51 / 2,55 s | 0,07 / 0,17 / 2,63 s (p99 = indeksi esmaehitus) |
| 100 rida: p50 / p95 / p99 | 2,59 / 2,76 / 2,84 s | 0,52 / 0,58 / 0,62 s |
| 1000 rida: p50 / p95 | 4,75 / 5,08 s | 5,11 / 5,55 s (~5 ms rea kohta) |
| vale „tuntud“ vaste | 2 / 6000 → uuritud: 1 päris viga (L11), 1 kirjaviga = teise kauba kinnitatud nimi | **0** |
| kirjaviga: õige kaup top-3-s | 0–2 % | 67–69 % |
| teine sõnajärjekord: top-3 | 0–7 % | 82–97 % |

Tähendus: tuntud read on alati õiged (0 viga), soovitused on abiks, aga **ei ole** usaldusväärsed üksi –
seepärast ei kinnitata neid kunagi automaatselt. 1000-realise dokumendi ~5 s on vastuvõetav ühekordseks
sobitamiseks, mitte iga klahvivajutuse jaoks (UI sobitab rida korraga, välja lahkumisel).

## 6. Teadmata / riskid

- Sarnasuse lävi 0,55 ja trahv 0,15 on valitud sünteetiliste andmete järgi, mitte päris tarnijadokumentide järgi. Vaja anonüümitud näidiseid (omaniku arvutist, ainult koondina).
- 100 000 kauba korral ehitatakse soovituste indeks päringu ajal (mõõtmine: `tools/bench_receiving.py`); suurematel registritel vajab vahemälu.
- Ostuhinnad ajaloona (S3) ja toorainegrupid (S4) puuduvad veel – “hinnamuutuse mõju retseptile” ei ole veel võimalik.
