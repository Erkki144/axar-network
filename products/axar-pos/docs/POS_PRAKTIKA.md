# Kuidas päris POS-süsteemid töötavad – ja kus AXAR POS on

Omanik 07.12: *„arve tasumise loogika ei toimi … kööki infot ei saa saata … nuppude struktuur on algeline.
Mine ja õpi, mida tehakse, kuidas ja miks.“*

See dokument võtab kokku, kuidas levinud restorani- ja jaemüügi-POS-id (Toast, Square for Restaurants,
Lightspeed Restaurant, LS Central, NCR Aloha, TouchBistro, Lavu) kassatööd korraldavad. Sellega
võrreldakse AXAR POS-i ja pannakse paika järgmised lõigud. Allikad on tootjate avalikud
abikeskused ja juhendid, need on loetletud lõpus. Kus allikas ei ütle midagi kindlat, on see märgitud
kui *tavapraktika*.

## 1. Kaks teenindusviisi – kaks erinevat voogu

| | Lauateenindus (*full service*) | Letiteenindus (*quick service*, kohvik, kiirtoit) |
|---|---|---|
| Järjekord | tellimus → **saada kööki** → (lisatellimused) → arve → maksmine | tellimus → **maksmine** → automaatselt kööki **tellimuse numbriga** |
| Arve | jääb avatuks kogu külastuse ajaks, laua küljes | kestab mõne sekundi, lauda pole |
| Köök | saab pileti kohe, kui ettekandja vajutab „Saada“ / „Fire“ | saab pileti siis, kui makse on kinnitatud |
| Klient ootab | lauas | leti juures, numbri järgi (ekraan või hüüd) |

**Miks:** lauas saab klient süüa enne maksmist. Letis pole kliendil hiljem maksmise kohustust,
seega makstakse kõigepealt. Toast ja Square lubavad mõlemat: valitakse, kas tellimus läheb kööki
„Saada“-nupust või makse järel. Pay-first on kiirtoidu vaikeseade.

**AXAR nüüd (see PR):** lauavoog jääb „saada kööki enne maksmist“. Kui arvel on veel saatmata
köögitooteid, saadab maksmise nupp need **enne makset ise ära**. Nii ei jää ükski toit tegemata, sest
tasutud arvelt kööki enam saata ei saa. Letimüük saadab pärast makset köögipileti tellimuse
numbriga. See on idempotentne müügi kohta: kordus ega taastamine ei tee teist piletit.

## 2. Valmistuskoht (*prep station*, *routing*)

Igal tootel on koht, kus seda valmistatakse: köök, baar, kohvimasin või grill. Valmis kaupa
(pudelijook, raamat) ei valmistata kuskil. POS jagab tellimuse ridade kaupa õigetele
ekraanidele/printeritele. Köök ei näe kohvi ja baar ei näe suppi. Ekspediitor (*expo*) näeb kogu
tellimust ja annab selle välja, kui kõik osad on valmis.

**AXAR nüüd:**
- Tootel on väli `prep_station`: köök / baar / ei kuhugi. Omanik valib selle tootekaardil.
- Pileti iga rida teab oma valmistuskohta.
- Köögiekraanil on filter **Kõik / Köök / Baar**. „Kõik“ on ekspediitori või juhataja vaade.
- Ridadel on sildid KÖÖK / BAAR ja letitellimused on märgitud „LETT · Tellimus #N“.
- Taimer läheb kollaseks 8 minuti ja punaseks 15 minuti järel. Läved on praegu koodis, hiljem
  peaksid need olema seadistatavad.
- Valmis kaup („ei kuhugi“) piletile ei lähe ja seda ei lukustata kui „köögis“.

## 3. Maksmine: mitu makseviisi ühel arvel (*split tender*)

Kõik uuritud süsteemid eristavad kahte asja:

1. **Makse jagamine** (*split payment / split tender*): üks arve, mitu makset. Näiteks 20 € sularahas
   ja ülejäänu kaardiga. Kassapidaja sisestab esimese makseviisi summa, POS arvutab jäägi ja küsib
   järgmise makseviisi. Arve sulgub ja tšekk tuleb siis, kui jääk on 0.
2. **Arve jagamine** (*split check*): üks laud, mitu arvet. See käib istekohtade (*by seat*), toodete
   (*by item*, toode tõstetakse teisele arvele) või võrdsete osade (*evenly*, nt 3 inimest) järgi. Iga
   osa makstakse eraldi.

Levinud nupud ja käitumine:
- Makseekraanil on **suured makseviisi nupud**: Sularaha, Kaart, (Kinkekaart, Ülekanne).
- **Kaart = üks puudutus**: summa läheb terminali, kassa ootab vastust. Keeldumine jätab jäägi
  alles.
- **Kiirsularaha nupud** pakuvad täpset summat ja järgmisi „ümmargusi“ rahatähti, mille klient
  tõenäoliselt annab (5 / 10 / 20 / 50 € üle jäägi). Tagastusraha on suurelt näha.
- **Jääk on alati kõige suurem number** ekraanil.
- **Võrdne jagamine** („Jaga 2 / 3 / 4“) pakub ühe osa summa.
- Osaliselt makstud arve ridu enam ei muudeta. Muutmiseks tuleb makse tühistada, mis on juhataja
  õigus.

**AXAR nüüd (see PR):**
- Ostukorvi all on kaks suurt nuppu, **Sularaha** ja **Kaart**. Nende all on **„Jaga arve · osa
  sularahas, osa kaardiga“**.
- Makseekraani ülaosas on suurelt „JÄÄK TASUDA“. Makseviisid on ikoonidega nupud.
- Saab valida „Kogu jääk“, jagada võrdselt või toodete kaupa (vt 4.6) või sisestada summa käsitsi.
- Sularaha all on kiirnupud (Täpne, 10, 20, 50 €) ja suur „Tagasi anda“.
- Kinnitusnupp ütleb, mis juhtub: „Võta sularaha 5,00 €“ ja selle all „tagasi 15,00 € · tasuda jääb 5,90 €“, „Saada terminali 8,60 €“.
- Pärast osamakset valib ekraan ülejäänule teise makseviisi ise (sularaha järel kaart ja vastupidi).
  Sõnum ütleb: „Sularaha 5,00 € registreeritud. Jääk 8,60 €“.
- Kaardi DEMO-vastus (kinnitatud / keeldus / side katkes) on väike rida, mis on mõeldud vaid
  testimiseks.

Mis jäi samaks, sest see töötas ja on testitud: server arvutab kõik summad; iga makse on
Idempotency-Key ja kassapäevikuga kaitstud; kaotatud vastus taastatakse; teadmata
kaardimakse kontrollitakse terminalist („Küsi terminalist“).

## 4. Mida päris süsteemid teevad, aga AXAR veel mitte (järgmised lõigud)

Järjestus mõju ja riski järgi. Iga lõik on väike PR, millel on negatiivsed testid.

| # | Võimekus | Miks oluline | Kuidas tehakse (tavapraktika) |
|---|---|---|---|
| 1 | **Modifikaatorid ja märkused** (variandid tehtud, vt 4.10; märkus 07.12; lisandid 4.14) („ilma sibulata“, „kaerapiim +0,50“, küpsusaste) | ilma nendeta helistab ettekandja kööki või kirjutab paberile | toote juures on modifikaatorite grupid. Kohustuslikud (*forced*: vali 1) avanevad kohe toote lisamisel, valikulised (*optional*) on nupu taga. Hind võib muutuda. Rida läheb piletile koos modifikaatoritega |
| 2 | **Käigud: hoia / saada** (*course, hold & fire*) (tehtud 08.12, vt 4.11) | eelroog ja pearoog ei tohi tulla korraga | real on käigu number. „Saada“ saadab 1. käigu, teised jäävad ootele („HOIA“). Ettekandja vajutab „Fire käik 2“ |
| 3 | **Istekohad ja arve jagamine toodete järgi** (jagamine teise lauda tehtud, vt 4.6) | seltskond maksab „igaüks oma“ | rida saab istekoha numbri. „Jaga arve“ teeb istekohtade kaupa eraldi arved või lohistab tooteid arvete vahel |
| 4 | **Tühistus vs kompensatsioon põhjusega** (tühistus tehtud, vt 4.1) (*void* enne kööki, *comp* pärast) | kao- ja pettusekontroll | void saadetud real nõuab juhataja PIN-i ja põhjust, köök saab „TÜHISTATUD“ pileti. Comp jätab rea alles 0-hinnaga ja läheb aruandesse eraldi |
| 5 | **Laua üleviimine / arvete ühendamine** (tehtud, vt 4.3) | laudu vahetatakse pidevalt | „Tõsta“ viib kogu arve või read teise lauda, „Ühenda“ liidab kaks arvet |
| 6 | **Köögiekraani tagasikutsumine ja olekud** (tehtud: tagasikutsumine 4.7, „töös“ ja taimer 4.9) | köök vajutab kogemata „valmis“ | olekud: uus → töös → valmis → välja antud. „Kutsu tagasi“ (*recall*) toob viimased valmis piletid tagasi. Taimeri läved seadistatakse |
| 7 | **Saalikaart** (tehtud 09.12, vt 4.12) | ettekandja näeb, kus mis toimub | lauad joonistatakse nagu saalis, värviga (vaba / tellinud / söövad / ootab arvet) ja ajaga |
| 8 | **Allahindlused** (protsent / summa, real / arvel) (lauas tehtud, vt 4.2) | sooduskampaaniad, töötajahind | eelseadistatud allahindlused ja õigused, suurem allahindlus nõuab juhatajat |
| 9 | **Jootraha** | Eestis väiksem, aga kaardiga sage | terminal küsib jootraha, see läheb eraldi kontole ja vahetuse aruandesse |
| 10 | **Tellimuse number kliendiekraanile** (tehtud, vt 4.8) | letis on number kõige olulisem | „valmis“ olekus number kuvatakse ootajate ekraanil |

### 4.1 Tühistus pärast kööki saatmist (07.12, PR pos-void)

- Laua arvel on köögis olevat toodet enam „−“ nupuga vähendada ei saa. Real on nupp **„⊘ Tühista“**.
- Tühistamise aken küsib koguse (kuni köögile saadetud kogus) ja põhjuse: *Klient loobus*, *Köök tegi
  vea*, *Vale toode* või *Muu põhjus*. „Muu“ puhul tuleb põhjus kirja panna.
- Kui tühistab ettekandja või kassapidaja, kinnitab selle **teine juht oma PIN-iga**. Kinnitus kehtib
  just sellele tootele, kogusele ja põhjusele ning ainult üks kord. Juht ise tühistab ilma teise
  inimeseta.
- Köögiekraanile tuleb punane **TÜHISTUS** kaart läbi kriipsutatud ridadega („Selge, ei tee“).
- Iga tühistus salvestub tabelisse `order_voids`: kes, kes kinnitas, põhjus ja aeg. Kirjeid muuta ega
  kustutada ei saa. Kontroll R11 nõuab, et iga tühistuspilet vastaks tühistuskirjele ja köögi
  netokogus võrduks saadetud kogusega.
- **Veel tegemata:** kompensatsioon (*comp*), kus rida jääb arvele 0-hinnaga, ja tühistuste aruanne
  päeva lõpus.

### 4.2 Soodustused (07.12, PR pos-discounts)

- Laua arve igal real on nupp **„% Soodustus“**. Valid protsendi (5 / 10 / 15 / 20 / 25 / 50 % või
  **Tasuta 100 %**) ja põhjuse: *Töötaja*, *Püsiklient*, *Heastamine*, *Kampaania* või *Muu põhjus*.
  „Muu“ puhul tuleb põhjus kirja panna.
- Soodustuse piiri seab omanik kontoris (Seaded → Soodustused, vaikimisi 10 %). Kuni selle piirini
  annab ettekandja soodustuse ise. Suurema kinnitab **teine juht oma PIN-iga** ja kinnitus kehtib
  just sellele reale, protsendile ja põhjusele. Piir 0 tähendab, et kinnitust küsitakse alati.
- „Tasuta (100 %)“ on sama, mis kompensatsioon: toode jääb arvele, aga hind on 0.
- Soodustus näidatakse ostukorvis („Soodustus −20 % · töötaja“) ja tšekil rea all eraldi reana.
  Summad arvutab alati server: rida = hind × kogus − soodustus (ümardatud sendini).
- Soodustusega rea tagastamisel makstakse tagasi täpselt see, mis maksti, mitte täishinda.
  Kontroll R2 nõuab, et iga müügirea summa võrduks hind × kogus − soodustus.
- **Leti müük ja kogu arve (29.12):** maksenuppude all on „% Soodustus“ (laual „% Kogu arvele“). Sama protsent ja põhjus
  läheb igale reale, mis on praegu arvel, ja asendab ridadel juba antud soodustused. Letis kehtib see kogu korvile ka siis,
  kui hiljem midagi lisatakse. Üle piiri antud soodustuse kinnitab juhataja **selle arve kohta, nagu see parajasti on**: kui
  korv muutub, kaob soodustus ja nupp palub uut kinnitust. Pooleli jäänud korvi soodustus ei jõua kunagi järgmise kliendini.
- **Veel tegemata:** soodustuste aruanne päeva lõpus.
- **Millised tooted soodustust saavad (30.12, omaniku otsus):** igal tootel ja tooterühmal on „Soodustus kassas“: piiranguta,
  kuni nii mitu protsenti või üldse mitte. Toode ilma oma valikuta järgib rühma, variant põhitoodet, tasuline lisand oma valikut.
  Kogu arve soodustus läheb ainult neile ridadele, mis seda taluvad; ülejäänud jäävad täishinnaga ja kassa ütleb, millised.
- **Nimega soodustused (30.12):** kontoris (Tooted ja retseptid → Soodustused) saab teha mitu, nt „Tudeng 10 %“, „Personal
  30 %“: kindel protsent või „kuni“, kõigile või valitud toodetele ja rühmadele, soovi korral alati juhataja PIN-iga. Kassas
  on need nupud. Nimi läheb müügireale ja tšekile; nime või protsendi hilisem muutus vana müüki ei muuda.
- **Mida veel ei ole:** summas (eurodes) antavad, kellaajalised, automaatsed ja sooduskoodiga soodustused; ühel real on üks
  soodustus; letis üks soodustus kogu ostule; soodustuste aruannet päeva lõpus ei ole.
- **Võrdlus:** Toast ja Lightspeed lubavad samuti määrata, millistele toodetele soodustus kehtib ja kas on vaja juhatajat
  (support.toasttab.com „Basic Discount Configuration“, k-series-support.lightspeedhq.com „Adding discounts“). CompuCash 5
  kohta on teada ainult otsingu väljavõtted (ektaco.ee „Soodustused“: toode, müügikoht, aeg, „protsent kuni“, sooduskood,
  aruanne); nende lehti ennast me ei avanud.

**Letimüügi üks rida (30.12).** „Arve soodustus“ → vali „Kogu müük“ või rida → nimega soodustus (üks vajutus) või protsent ja põhjus.

- Rea oma soodustus kehtib kogu müügi soodustuse asemel. „Eemalda soodustus“ real jätab selle rea ilma, teised read jäävad nii nagu olid.
- Kogu müügile antud soodustus asendab ridade omad; kassa ütleb seda enne.
- Kassa näitab iga rea all, mis soodustus tal on. Summa arvutab server ja sama summa on arvel, mida makstakse.
- Juhataja kinnitus kehtib müügile sellisena, nagu ta seda nägi. Kui korv muutub, küsitakse uus kinnitus; kassapidaja enda antud soodustused jäävad.
- Lehe uuesti avamine ja „Pane ootele“ hoiavad soodustused alles. Pärast ootele panekut vajab juhataja kinnitatud soodustus uut kinnitust.

### 4.2b Kassa nupud (30.12)

- Kontoris „Kassamenüü“ on kassa pilt: vasakul lehed (rühmad), paremal selle lehe nupud. Tooteid saab lisada mitu
  korraga, nupp liigub lohistades või nuppudega „Ettepoole“ ja „Tahapoole“, igal lehel on oma värv. Muudatus on mustand, kuni
  see avaldatakse; kassad saavad selle siis ise.
- Müügirühm (aruanne, käibemaks, soodustus) ja kassa leht on eri asjad: üks toode võib olla mitmel lehel, rühm jääb samaks.
- Tooted, millel nuppu ei ole, leiab kassas otsinguga; need ei täida enam lehte.
- Võrdlus: Square laseb samuti kohtadel oma nuppude ruudustiku kokku panna (squareup.com/help/us/en/article/8334), Toast annab
  nuppudele värvid (doc.toasttab.com „platformButtonColors“). CompuCash 5 nupupaigutuse kohta me allikat ei leidnud.

### 4.2c Tootekaart ja muutmine nimekirjas (30.12)

- **Tootekaart** (Tooted ja retseptid → Tooted ja hinnad → toode) koondab ühe toote: üleval põhihind, toorainekulu, müügikate,
  laoseis ja 7 päeva müük; all plokid Üldine, Soodustused, Hinnad müügikohtades, Laoseis, Retsept, Müügikohad ja nupud,
  Variandid, Lisandid. Arvud on samad, mis marginaali, lao ja müügi vaates; teist arvutust ei ole.
- Laoseisu plokis saab kohe panna miinimumi ja kirja panna loetud koguse („Loendatud“): see on tavaline inventuur ja jääb
  inventuuride alla. Koha juhataja teeb seda oma laos, teiste kohtade seisu ta ainult näeb.
- **Muuda nimekirjas:** käibemaks, valmistamise koht, soodustuse piir ja kassas nähtavus muutuvad otse toodete nimekirjas, iga
  valik salvestub kohe. Hinda nimekirjas ei muudeta: selle kinnitab teine inimene.
- **Veel ei ole:** kassa teated toote kohta, müügipiirangud (nt kogus ostu kohta) ja vormi lahtrite peitmine.

### 4.3 Laua tõstmine ja arvete ühendamine (07.12, PR pos-table-transfer)

- Laua arve all on nupp **„⇄ Tõsta teise lauda / ühenda arved“**. See avab sama koha laudade valiku.
- **Vaba laud:** kogu arve liigub sinna koos köögiinfoga, ka osaliselt tasutud arve. Kui laual on
  ainult tühi arve (keegi puudutas lauda, ridu pole), suletakse see ja laud loetakse vabaks.
- **Laud, kus on arve:** selle laua read liidetakse sihtlaua arvele ja tasutakse ühe arvena. Sama
  toode liidetakse üheks reaks (kogused ja köögile saadetud kogused liituvad). Kui samal tootel on
  arvetel erinev märkus, soodustus või hind, keeldub server ühendamast ja ettekandja ühtlustab need
  enne. Osaliselt tasutud arvet ei ühendata, sest selle raha kuulub ühele arvele.
- Ühendatud arve võlg on alati täpselt kahe arve summa. Soodustus ümardatakse rea kaupa: 2 × 1,99 €
  50 % soodustusega on eraldi 1,98 €, ühe reana 1,99 €. Sellist ühendamist server ei tee (AION #126) ja
  kassa soovitab arved eraldi tasuda. Käibemaks arvutatakse lõpliku rea pealt, täpselt nagu sama
  koguse otse sisestamisel.
- Raha ei liigu. Köögipiletid ja tühistused jäävad algse arve juurde ajalukku. Ühendatud arve saab
  oleku `merged` ja viite sihtarvele (`merged_into`). Kontroll R11 arvestab nende pileteid arve all,
  kus read nüüd on. R11 annab vea, kui ühendatud arvel on veel ridu.
- Mõlemad toimingud kasutavad arve versiooni. Kui arvet muudeti vahepeal teises seadmes, ei muutu
  midagi ja kassa palub uuesti proovida.
- **Veel tegemata:** üksikute toodete tõstmine teisele arvele (jagamine toodete kaupa).

### 4.4 Letimakse → köök on üks tehing (07.12, #68 P0, PR pos-counter-kitchen-atomic)

- Kiirmüügis (letis) tekib köögi- või baaripilet **serveris samas tehingus kui müük**. Kui makse on
  kinnitatud, on pilet ja tellimuse number juba olemas. Kui kassa brauser suletakse kohe pärast
  makset, ei kao tellimus köögist.
- **Pileti saavad ainult märkega tooted.** Kontoris tootekaardil on valik „Valmistuskoht“: köök,
  baar või puudub. Märkega „puudub“ toode (pudelivesi, raamat) piletile ei lähe. Kui müügis pole
  ühtegi märkega toodet, piletit ei tehta.
- Pileti ridadel on koguse kõrval ka rea märkused (näiteks „kaasa“, „ilma sibulata“).
- Iga müügi kohta on täpselt üks pilet. Makse kordus sama võtmega ega kassa päring pärast makset
  teist piletit ei tee. Kassa küsib pärast makset pileti numbri (`POST /sales/{id}/kitchen`) ja
  server tagastab olemasoleva.
- Lauaarve maksmine uut piletit ei tee, sest selle tooted läksid kööki avatud arvelt.
- **Ei ole veel kaetud:** võrguühenduseta tehtud ja hiljem sünkroniseeritud müük ei tee hilinenud
  piletit. Köök ei ole võrguühenduseta ajal piletit näinud ja hilinenud pilet võiks põhjustada
  topelttegemise. See otsus on omaniku teha.

### 4.5 Kontorist hallatavad köögid, printerid ja marsruudid (08.12, PR pos-kitchen-routing)

- Kontoris on vahekaart **„Köögid“**. Seal lisab juhataja iga müügikoha köögid ja baarid (nt
  Grill, Jäätis, Baar) koos printeri nimega. Köögi saab ümber nimetada ja välja lülitada.
- Sama vahekaardi tabel ütleb **millisest kassast millisesse kööki** lähevad köögitooted ja
  baaritooted. Rida „Vaikimisi“ kehtib lauaarvetele ja kassadele, millel oma rida pole.
- Klient saab ikka **ühe tellimuse numbri**. Tellimuse read jagunevad köökide vahel: iga köögi-
  ekraan valib, mis köök ta on, ning näeb ja märgib valmis ainult oma read. Baar ei saa grilli
  rida valmis märkida; tellimus on valmis alles siis, kui kõik read on valmis.
- Kui reale marsruuti pole (köök lülitati välja või marsruuti pole määratud), näevad seda rida
  **kõik selle koha köögiekraanid**. Midagi ei kao.
- Teise müügikoha köögiekraan teise koha piletit ei näe. Marsruutide muutmine mõjutab ainult
  uusi tellimusi; juba tehtud piletid jäävad sinna, kuhu nad läksid. Tühistus läheb samasse
  kööki, kuhu algne rida läks (ka ühendatud arvelt tulnud rida).
- Muudatused teeb ainult kontor (juhataja), kassa ei saa marsruute muuta. Iga muudatus on
  tegevuste logis.
- **Ei ole veel kaetud:** füüsiline printimine. Printeri nimi on köögi juures kirjas ja näha
  piletiridadel ning köögiekraanil; printeri riistvara ja ühendusviis on omaniku otsus.

### 4.6 Arve jagamine

**Letis (30.12).** Samad võimalused ilma lauata:

- **Sularahast ei piisa:** kassapidaja kirjutab, palju klient annab. Üks nupp võtab selle ja küsib ülejäänu kaardiga.
  Summa on sendi täpsusega; 5 sendini ümardatakse arve kogu sularaha, mitte iga osa eraldi.
- **Toodete kaupa:** klient valib oma tooted ja maksab, siis järgmine, kuni kõik on tasutud. Igal maksjal on oma tšekk ja
  köögi number. Kui kogu arvele on lubatud soodustus, saab seda jagada ainult summa järgi.
- **Komplekt** (`KOMPLEKTID_K6.md`) on kassas üks nupp; valik küsitakse ainult siis, kui on mida valida.

**Samas lauas, igaüks maksab oma (29.12).** Laua nupp „Jaga arve“ avab kolm viisi:

- **Summa:** osa sularahas, osa kaardiga, nagu varem.
- **Võrdselt:** vali inimeste arv (2–20). Kassa pakub iga maksja summa ja viimane maksab täpselt jäägi.
- **Toodete kaupa:** puuduta, mida inimene sõi ja jõi. Server näitab kohe tema summat ja lauale jäävat summat.
  „Võta tasu“ teeb nendest toodetest samas lauas eraldi arve ja avab makse. Pärast tšekki viib „Järgmine maksja
  samas lauas“ kohe järgmise valikuni.

Ühel laual võib olla mitu arvet korraga. Need on korvi kohal nuppudena, igaühel oma jääk; laua kaardil on kirjas
„2 arvet“. Maksta võib suvalises järjekorras: laud vabaneb alles siis, kui kõik arved on makstud. Laud liigub teise
kohta koos kõigi arvetega. Maksmata eraldi arve saab nupuga „Ühenda“ laua arvele tagasi panna. Köök toidu kohta midagi
uut ei saa ja „viidud“ märgib kogu laua toidu.

**„Arve kliendile“** näitab või prindib arve enne maksmist. Sellel on kirjas „EI OLE TŠEKK“; müüki see ei tee.

Reeglid: üks laua oma arve ja selle osad (`orders.part_of`, migratsioon 0107). Kui laua arve makstakse enne osi, saab
vanimast osast laua arve (`orders.hand_over`). Testid: `tests/test_bills_of_a_table.py`,
`tests_e2e/test_bills_of_a_table_ui.py`.

**Tooted teise lauda (08.12, PR pos-split-bill)**

- Laua nupp **„Tõsta / ühenda“** avab dialoogi, kus on kaks valikut: **„Kogu arve“** (nagu
  varem) ja **„Valitud tooted“**. Teise valikuga valib ettekandja + / − nuppudega, mitu tükki
  millestki teise lauda läheb (näiteks külaline, kes maksab eraldi), ja seejärel laua.
- Vabas lauas tekib nende toodetega uus arve. Kui laual on avatud arve, lisatakse tooted sinna
  samade reeglitega nagu ühendamisel: kui samal tootel on erinev märkus, soodustus või hind,
  siis keeldutakse.
- **Köögiinfo liigub kaasa.** Kõigepealt liiguvad tükid, mis on juba köögis. Piletid jäävad
  sinna, kus need prinditi, ja iga tõstmine salvestatakse muutumatu kirjena (`order_line_moves`:
  kes, millal, mida ja kui palju sellest oli köögis). Kontroll R11 arvestab selle kirjega ja
  hilisem tühistus läheb samasse kööki.
- **Raha ei liigu.** Osaliselt tasutud arvet ei jagata ja sellele ei lisata midagi. Kaks arvet
  kokku võlgnevad täpselt sama palju kui enne. Kui soodustuse ümardus muudaks summat (näiteks
  2 × 50 %), siis keeldutakse: tõsta kogu rida või maksa koos.
- Kõikide toodete valimine keelatakse: selleks on „Kogu arve“.

### 4.7 Köögiekraani tagasikutsumine (08.12, PR pos-kds-recall)

- Valmis pileti all on nupp **„Kutsu tagasi“**. Kui kokk vajutas „valmis“ kogemata, tuleb
  pilet ekraanile tagasi ja selle read on jälle avatud.
- Kui köögiekraanil on valitud köök, avab see ainult **oma** read. Baar ei saa grilli juba
  valmis märgitud toitu tagasi avada.
- Valmis pileti tagasikutsumine teeb sündmuse `kitchen.ticket.recalled` (leping
  `kitchen.ticket.recalled.v1`). Kui pilet uuesti valmis märgitakse, tuleb uus `ready`-sündmus
  suurema versiooniga. Pileti sündmuste versioonid on järjest: 1 loodud, 2 valmis, 3 tagasi,
  4 valmis.
- Lõpetamata pileti tagasikutsumine ei muuda midagi (kordus on ohutu). Teise ettevõtte piletit
  ei leita (404).
- **Ei ole veel tehtud:** vahepealne olek „töös“ ja „välja antud“ ning taimeri piiride
  seadistamine kontoris.

### 4.8 Väljastusekraan ja „Välja antud“ (08.12, PR pos-pickup-display)

- Kassas on uus vaade **„Väljastus“**. See on kliendiekraan leti juurde (eraldi tahvel või
  ekraan). Seal on kaks tulpa: **„Valmistamisel“** ja **„Valmis – tule järele“**. Ekraanil on
  ainult **suured tellimuse numbrid**, mitte nimed ega tooted.
- Ekraanil on ainult selle koha letitellimused viimase 4 tunni jooksul. Lauatellimusi ja teise
  ettevõtte tellimusi seal pole. Ekraan uueneb reaalajas, ühenduse katkemisel küsitluse kaudu.
- Köögiekraanil on valmis letitellimusel nupp **„Välja antud“**. Kui klient on tellimuse kätte
  saanud, kaob number väljastusekraanilt. Köögiekraanil jääb see ajalukku märkega
  „VÄLJA ANTUD“.
- „Välja antud“ on lubatud ainult valmis tellimusel (muidu `409 ticket_not_ready`) ja kordus
  ei muuda midagi. Välja antud tellimust tagasi ei kutsuta (`409 ticket_served`). Sündmus on
  `kitchen.ticket.served` (leping v1).

### 4.9 Olek „töös“ ja kontorist seatav taimer (08.12, PR pos-kds-in-progress)

- Köögiekraanil on uuel piletil nupp **„Alusta“**. Kokk vajutab seda, kui võtab pileti ette.
  Pilet saab sinise ääre ja märke **„TÖÖS“**. Olekud on nüüd: uus → töös → valmis → välja antud.
- Mitme köögiga kohas alustab iga köök ainult oma ridu. Kui baar alustab jooki, jääb grilli
  ekraanil sama tellimus olekusse „uus“. Tellimuse koondolek (`ticket_status`) on „töös“, kui
  mõni köök on alustanud. Sündmus `kitchen.ticket.started` (leping v1) tuleb pileti kohta
  ainult üks kord.
- **Toode tehtuks (30.12, 0110):** mitme tootega piletil on iga toote ees 48 px kast. Esimene linnuke viib pileti
  töösse, viimane on sama mis „Märgi valmis“. Seni kuni midagi on teha, teenindajat ei kutsuta (`crossed_at`, mitte
  `ready_at`). Eksituse võtab sama vajutus tagasi. Teine köögiekraan näeb linnukest kohe (`kitchen.ticket.crossed`).
  Eeskuju: Odoo köögiekraan (odoo.com/documentation/20.0/applications/sales/point_of_sale/extra/preparation.html).
- Valmis, välja antud ja tühistuspiletit alustada ei saa (`409 ticket_done`). Korduv vajutus
  ei muuda midagi. Väljastusekraanil on alustatud letitellimus endiselt „Valmistamisel“.
- „Kutsu tagasi“ viib pileti tagasi olekusse **„uus“** (nagu varem, leping
  `kitchen.ticket.recalled` ei muutunud). Kokk vajutab siis uuesti „Alusta“.
- **Taimer:** kontoris on vahekaardil „Köögid“ iga koha juures **„Köögiekraani taimer“**:
  „Kollane pärast (min)“ ja „Punane pärast (min)“. Vaikimisi on 8 ja 15 minutit, nagu varem.
  Kollane peab olema väiksem kui punane, lubatud vahemik on 1–240 minutit (muidu `422`).
  Muudatus läheb auditisse (`kitchen_timers.changed`). Taimerit seab ainult kontor, mitte
  kassa ega köögiseade (`403`). Iga köögiekraan loeb oma koha taimerit (`GET /api/v1/kitchen/timers`).
- Migratsioon 0025 lisab väljad `kitchen_ticket_lines.started_at` ja
  `locations.kds_warn_min/kds_late_min`. PostgreSQL-is saab rakenduse roll muuta piletireal
  ainult veerge `ready_at` ja `started_at`.

### 4.10 Variandid – kohustuslik valik (08.12, PR pos-product-variants)

Omaniku otsus: modifikaatorid tehakse kujul **„variandid + lisandid“**. Arve rea, köögipileti,
tšeki ja kontrollide (R11, R14) loogika jääb samaks: üks rida ühe toote kohta.

- **Kontor → Tooted → tootekaart → „Variandid“:** lisa nimi (nt „kaerapiim“) ja hind. Variant
  on eraldi toode nimega „Latte · kaerapiim“ ja tootenumbriga `KOHV-V1`. Käibemaksu, rühma ja
  köögi võtab see põhitootelt. **Hind on ettepanek ja hakkab kehtima alles siis, kui teine
  inimene selle kinnitab** (neli silma, nagu kõigil hindadel). Variandil võib olla oma
  vöötkood ja oma hind igas hinnakirjas.
- **Kassa:** kui põhitootel on vähemalt üks variant, mille hind selles kohas on kinnitatud,
  näitab nupp hinda „alates 4,50 €“ ja avab akna **„milline?“**. Variandid ise eraldi nuppudena
  ei ole. Kokk näeb piletil „Latte · kaerapiim“.
- **Server:** kui variant on olemas, keeldub server põhitoote lisamisest (`422 variant_required`),
  nii letimüügis kui ka lauaarvel. Arve, millel põhitoode juba oli, jääb makstavaks. Kinnitamata
  hinnaga variant ei muuda midagi: kuni hinna kinnitamiseni müüakse põhitoodet nagu varem.
- Keelatud on: sama nimega teine variant (`409`), tühi või üle 60 märgi pikk nimi (`422`),
  variandi variant (`422`) ja juba kasutusel olev tootenumber (`409`). Kassaseade varianti
  lisada ei saa (`wrong_realm`).
- **Lisandid** (nt „+ espresso 0,60“) on tavalised tooted eraldi real. Märkus („ilma sibulata“)
  töötab nagu varem.
- **Selle etapi piirangud ja käitumine:**
  - ainult üks valikutase, kombinatsioone (suurus × piim) pole;
  - põhitoote ümbernimetamine ei muuda variandi nime;
  - kassa režiimis „Märgi otsas“ avab põhitoote nupp sama akna ja puudutus märgib selle
    variandi otsas või jälle müüki.
- Migratsioon 0026 lisab väljad `products.variant_of_id` ja `variant_label`.
- **Laokulu (10.12, #60):** variant, millel pole oma retsepti ega laokaupa, kulutab **põhitoote**
  retsepti või laokaupa (nt „Latte · tavaline piim“ = Latte retsept). Kui variandile salvestada oma
  retsept (nt kaerajoogiga), kulub ainult see. Varem müüdi uus variant ilma laokuluta ja R9 seda ei
  märganud. Tagastusel on põhitoote retseptiga variant valmistoit: ainult „maha kanda“, mitte lattu.
  Muudatus kehtib edaspidistele müükidele; juba töödeldud müüke tagantjärele ei muudeta.

### 4.11 Käigud – hoia / saada (08.12, PR pos-courses)

Ettekandja võtab kogu tellimuse korraga. Supp läheb kööki kohe, pearoog ootab, kuni ta selle
välja kutsub.

- **Kassa, lauaarve:** iga köögi- või baaritoote real on nupp **„▶ Kohe“**. Puudutus muudab
  selle nupuks „⏸ Käik 2“, järgmine „⏸ Käik 3“ ja siis jälle „Kohe“. Ootel real on kirjas
  „ootab käiku 2“.
- **„Saada kööki“** saadab ainult kohe-tooted. Kui ootel on käik, ilmub nupp
  **„Saada käik 2 (n) ↗“**, mis kutsub välja selle käigu ja saadab selle kööki. Pärast seda
  lähevad selle käigu juurde lisatud tooted kohe. Käigu 3 väljakutsumine saadab kaasa ka
  unustatud käigu 2.
- **Köögiekraanil** on ootel käigu real silt **K2** / **K3**.
- **Maksmine:** enne makset lähevad kööki ka ootel käigud, sest makstud arvet enam saata ei saa.
- **Lukk:** kui rida on kööki saadetud, ei saa selle käiku muuta (`409 course_locked`). Ootel
  rida võib vabalt tagasi „Kohe“ peale panna.
- **Tühja käigu väljakutse** (`409 nothing_to_send`) ja vigane käik (`422`) ei muuda midagi:
  versioon ei kasva ja piletit ei teki.
- **Jagamine** viib rea koos käiguga uuele arvele, kus see jääb ootele. **Ühendamisel** jääb
  arvele kahest kaugem väljakutsutud käik. Sama toode eri käikudes keelatakse ära (`409`).
- **API:** `OrderLineIn.course` (1–4 või `null`), `POST /orders/{id}/kitchen {version, course}`
  (2–4). Arve vastuses on väljad `fired_course` ja iga rea `course` ning `held`; köögipileti
  real on `course`.
- Migratsioon 0027 lisab väljad `orders.fired_course` (vaikimisi 1), `order_lines.course` ja
  `kitchen_ticket_lines.course`. Uusi õigusi vaja ei ole.
- **Rühma käik (30.12, 0109):** kontoris määratakse tooterühmale käik ühe korra (*Laua arvel läheb kööki*:
  kohe, 2. või 3. käik). Laua arvele lisatud toode saab selle käigu ise; alamrühm järgib ülemrühma, kuni tal on oma.
  Teenindaja saab käiku real endiselt muuta, esimene vajutus paneb toote kohe minema. Letimüügis käike ei ole.
  Muuta saab ainult kogu ettevõtte õigusega. Võrguta kassa saab käigud koos toodetega; vanem kassa või vanem
  kontorileht ei kustuta neid. Eeskuju: Odoo tootekategooria käik
  (odoo.com/documentation/20.0/applications/sales/point_of_sale/restaurant.html).

### 4.12 Saalikaart (09.12, PR pos-floor-map)

- **Kontor → Lauad:** iga müügikoha saal on ruudustik, kuni 20 rida ja 12 veergu.
  - **Puuduta lauda ja siis tühja ruutu:** laud tõstetakse sinna.
  - **Puuduta tühja ruutu:** sinna lisatakse uus laud (nimi ja kohtade arv). Koodi võib tühjaks
    jätta, siis valib server selle ise (`P<koht>-<n>`).
  - **Valitud laual** saab muuta nime ja kohtade arvu (1–50), selle kaardilt eemaldada või
    välja lülitada.
  - Iga muudatus läheb tegevuste logisse (`table.created` / `table.changed`).
- **Kassa → Lauad:** paigutatud lauad on samas kohas nagu saalis. Paigutamata lauad on kaardi
  all. Kitsal ekraanil saab kaarti kerida külgsuunas. Laua kaart näitab olekut ja aega arve
  avamisest:
  - **Vaba · 4 kohta**;
  - **Arve avatud** – köögis pole midagi: tellitakse või juba süüakse;
  - **Köögis** (kollane) – kööki saadetud ja valmistamisel;
  - **Valmis – vii lauda** (roheline) – midagi on valmis ja ootab lauda viimist. Siia kuulub
    ka segatellimus: baari jook on valmis, aga grill alles teeb toitu. Siis lisandub tekst
    „köögis veel“;
  - **Osaliselt tasutud** (sinine), kui köögis midagi pole. Köögi olekut see ei varja: kui toit
    on valmis, on kaart roheline ja tekstis on lisaks „Osaliselt tasutud“ (AION-i ülevaatus 10.12).
- **Server keelab:**
  - kaks aktiivset lauda samal ruudul. Seda tagab andmebaas (osaline unikaalne indeks
    `uq_table_map_cell`), seega ka kaks samaaegset päringut ei saa ruutu kahekordselt võtta.
    Vastus on `409`, kus on kirjas, kes ruudul on;
  - sama koodiga teist lauda, tõstutundetult (`409`);
  - poolikut asukohta, kus on ainult rida või ainult veerg (`422`);
  - vigast koodi, nime või kohtade arvu (`422`). Ainult tühikutest koosnev nimi on samuti
    vigane;
  - **avatud arvega laua väljalülitamist** (`409 table_busy`). Väljalülitamine lukustab laua
    rea (`FOR UPDATE`), arve avamine, tõstmine ja jagamine võtavad sellele lugemisluku
    (`FOR SHARE`). Seega kas arve jõuab enne ja väljalülitamine keelatakse, või ootab kassa ja
    leiab laua väljalülitatuna. Väljalülitatud laual ei ole kunagi avatud arvet.
- **Kood ja nimi:**
  - nimi („Laud 1“) on see, mida töötajad näevad, ja võib teises kohas korduda;
  - kood on ettevõtte sisemine tunnus, mis on kogu ettevõttes unikaalne (viited, sünkroonimine)
    ja mida ei muudeta.

  Välja lülitatud laud vabastab oma ruudu. Kui see laud uuesti sisse lülitada, aga ruut on
  vahepeal hõivatud, vastab server `409`. Kassaseade laudu muuta ei saa (`403`).
- **API:**
  - `GET/POST /api/v1/admin/tables` ja `PUT /api/v1/admin/tables/{id}` (kontor, parool + TOTP);
  - `GET /api/v1/tables` tagastab nüüd ka `seats`, `map_row` ja `map_col` ning avatud arvel
    `state` ja `opened_at`.
- Migratsioon 0028 lisab tabelisse `dining_tables` väljad `seats`, `map_row` ja `map_col`.
  Uusi õigusi vaja ei ole.
- **Veel tegemata:** lohistamine, laua kuju ja suurus ning „ootab arvet“ (ettekandja märge).

### 4.13 Kuldne teekond tühjast paigaldusest (10.12, #60)
Brauseritest `tests_e2e/test_golden_journey_ui.py` teeb läbi terve päeva ilma SQL-i, demoandmete
ja käsureata: seadistus → omanik kontoris → töötajad → seade → tooted, variandid ja hinnad →
ostuarved ja retseptid → kassas sularaha- ja kaardimüük → köök valmis ja välja antud →
tagastus teise juhi PIN-iga → sahtli sulgemine → kontroll.
Teekonnal leitud ja parandatud lüngad:
- **Kontor → Töötajad → „Anna kontori ligipääs“** (ainult omanik): juhile kasutajanimi ja parool;
  autentimisrakenduse võti näidatakse üks kord. Varem sai seda teha ainult API kaudu, nii et uus
  ettevõte ei saanud hinda brauseris neljasilma-põhimõttel kinnitada.
- **Töötaja lisamisel „Kõik asukohad“**: juht kõigile müügikohtadele (põhihinna kinnitamiseks
  vajalik). Ainult omanik või teine kõigi asukohtade juht saab sellist rolli anda.
- Kinnitamist ootavas hinnas on esitaja **nimi**, mitte sisemine tunnus.
Kontrollitakse käsitsi arvutatud summadega: käive, käibemaks, sularaha, laojääk, omahind.
**Lahtine:** raamatupidamisse saatmine koos vastuvõtja kinnitusega (ACK) puudub main'is
(AXAR CONNECT #8); R8 näitab kirjeid ootel ja test kontrollib, et ootel on täpselt 3.

### 4.14 Lisandid – vabatahtlik ja tasuline (29.12)

Teine pool omaniku otsusest „variandid + lisandid“. Lisand on **oma toode** (hind nelja silmaga, käibemaks, laoseos, aruanne), liik
`extra`: kassas oma nuppu ei ole, müüakse ainult koos tootega. Ka tavaline toode (kaste, mida müüakse eraldi) võib olla lisand.
Kontoris öeldakse tootekaardil, millega seda pakutakse: ainult see toode või kogu rühm koos alamrühmadega. Variant saab ka põhitoote lisandid.

- **Kassas** lisab puudutus toote kohe, akent ette ei tule. Real on „+ Lisand“: puudutus lisab ühe, „−“ võtab ära, „Kõigile“ või
  „Ainult ühele“. Kuni 10 lisandit ühel tootel. Köögis oleval real lisandeid muuta ei saa.
- **Arvel** on lisand toote rea osa (`order_lines.extras`), mitte eraldi rida. Seepärast liigub see kaasa jagamisel, liitmisel, laua
  tõstmisel, tühistamisel ja kööki. Hind jääb arvele selliseks, nagu see lisamisel oli.
- **Müügil** saab iga lisand oma rea kohe toote järel (`sale_lines.extra_of`), sama soodustusega. Käibemaks, ladu, tagastus,
  aruanded ja võrguta kassa töötavad sellega nagu iga teise reaga. Tagastusel pakutakse toote lisandid kaasa; neid saab muuta.
- **Vanem kassa**, mis lisanditest ei tea, muudab kogust ja lisandid jäävad reale alles.

Ei ole veel: kohustuslik valik mitme hulgast lisandite rühmana („vali 2 lisandit“), tasuta lisandid kuni N tükini.

### 4.15 Kohapeal või kaasa (29.12)

Leti müügil on korvi peal „Kohapeal | Kaasa“ (telefonis ka maksenuppude kõrval). Uus klient algab alati „Kohapeal“. Valik läheb
müügile, tšekile ja köögi piletile („KAASA“) ning kontori müügiaruandes on mõlema summa eraldi; tagastus läheb algse müügi poolele.
Hinda ega käibemaksu see ei muuda. Laua arve on alati kohapeal.

### 4.16 Roakaart: pildid, sammud ja koka vaade (30.12)

- **Kontoris** on iga retsepti juures „Pildid ja valmistamine“: kuni 8 pilti, sammud (iga samm uuel real) ja aeg. Sama
  avaneb tootekaardil, pooltoote juures ja cateringi menüüs roa nupust „Retsept ja pildid“, nii et pooleli menüü jääb alles.
  Telefonis avab „+ Lisa pilt“ kaamera või galerii. Foto tehakse enne saatmist väiksemaks. Server võtab vastu ainult JPEG-i ja
  eemaldab telefoni lisatud andmed (asukoht, omanik).
- **Köögis** puudutab kokk piletil rooga ja näeb pilti, koostisosi tellitud koguse järgi, samme, allergeene ja tellimuse
  märkust. Portsjonite arvu saab muuta ja tehtud sammu maha tõmmata. Pooltoode avaneb samast loetelust.
- **„Retseptid ja üritused“** köögivaates: kõik retseptid otsinguga ja kinnitatud cateringi sündmused oma kohas, koos
  portsjonite arvuga.
- Reeglid: koostis tuleb alati kehtivast retseptist, kaart seda ei korda. Kokk ei näe hinda, omahinda ega kliendi andmeid.
  Kontrollimata kaubaga roog on „KONTROLLIMATA“. Kaart kehtib kõigis kohtades, seda muudab omanik või kõigi kohtade
  juhataja. Võrguühenduseta kassasse kaardid veel ei liigu.
- Kood: `dishes.py`, migratsioon 0108. Testid: `tests/test_dish_cards.py`, `tests/test_kitchen_events.py`,
  `tests_e2e/test_dish_cards_ui.py`.

### 4.17 Kontori menüü (#415, omanik 30.12)

- Üks menüü kogu kontorile; „Kontor / Ladu“ ülemine valik kadus. Rühmad on töö järgi: Ülevaade, AI-assistent, Müük ja
  finantsid, Catering, Tooted ja retseptid, Ladu, Personal, Enesekontroll, Müügikohad ja seadmed, Süsteem ja seadistused.
- Rühm avaneb oma nime all, korraga üks. Vaateni on kuni kaks vajutust; ühe vaatega rühm on kohe vaade.
- Arvutis seisab menüü vasakul, telefonis ja tahvlis avaneb see „☰“ alt üle lehe ning nupul on avatud vaate nimi.
- Vanad nimed jäid otsingusõnadeks, vaadete aadressid ja nuppude tunnused ei muutunud.
- Nimed ja rühmad on ühes failis `static/office/office-navigation.mjs`. Menüü ei anna õigusi: vaate näitab roll.
- Rühma avamine ei lae ega kaota midagi; pooleli laotööd näitab sõna „pooleli“ vaate või suletud rühma juures.

### 4.18 Tellimus ootele (30.12)

Kes: kassapidaja leti ääres. Millal: klient otsib rahakotti või läheb midagi juurde võtma, järgmine on valmis maksma.
„Pane ootele“ võtab korvi ekraanilt ühe vajutusega; „1 ootel“ toob selle tagasi. Kui praegu on korv täis, vahetavad kaks tellimust kohad.
Alles jäävad kogused, märkused, lisandid, soodustus ja „Kaasa“. Juhataja kinnitatud soodustus küsitakse uuesti, kui vahepeal on kassas tehtud teine arve.

* Midagi ei ole müüdud ega kööki saadetud, seega elab nimekiri ainult selles kassas (nagu korv ise), kuni 12 tundi ja kuni 12 tellimust.
* Hind ja laoseis küsitakse serverilt uuesti, kui tellimus tuleb tagasi.
* Osaliselt makstud arvet ootele panna ei saa. Kui server ei vasta, jääb arve ekraanile ja põhjus öeldakse.
* Vahetuse sulgemisel öeldakse, mitu maksmata tellimust on ootel.

## 5. Nupustruktuur – põhimõtted, mida järgime

1. **Üks peamine järgmine samm on alati kõige suurem nupp.** Ostukorvis on need Sularaha ja Kaart,
   makseekraanil kinnitusnupp koos summa ja tegevusega.
2. **Nupu tekst ütleb tulemuse, mitte tegevuse nime.** „Saada kööki ja baari (4)“, mitte „Saada“.
   „Saada terminali 8,60 €“, mitte „Registreeri“.
3. **Ohtlikud või harvad tegevused on teisejärgulised.** Ülekanne ja DEMO-terminali valik on
   väiksemad.
4. **Iga tegevus annab nähtava tulemuse.** Näiteks tšekil on „Tellimus #12 saadeti kööki“ ja
   osamakse järel „registreeritud, jääk X“.
5. **Ühe käega ja puutega:** nupud on vähemalt 48 px ning olulised summad ja jääk on loetavad ka
   eemalt.

## 6. Allikad

- Toast: *Split payments and checks*; *Kitchen Display System: routing, expediting, fire times*;
  *Order Ready/Fire courses*; *Void vs comp reasons*. Allikas: support.toasttab.com.
- Square for Restaurants: *Split a check*, *Course firing*, *Kitchen Display: station routing*,
  *Quick-service order numbers*. Allikas: squareup.com/help.
- Lightspeed Restaurant (K-series): *Split bill by seat/item/evenly*, *Production centers (routing)*.
  Allikas: k-series-support.lightspeedhq.com.
- LS Central (Microsoft Dynamics 365 BC): *Hospitality – KDS, production sections, courses*.
  Allikas: help.lscentral.lsretail.com.
- NCR Aloha: *Split check, comp/void with manager approval, hold & fire*. Allikas: NCR Aloha
  kasutajajuhendid.
- TouchBistro, Lavu: *Floor plan, seat numbers, split by seat*. Allikas: tootjate abikeskused.

Need allikad kirjeldavad üldlevinud funktsioone. Ühtegi tootjate disaini, nime ega koodi ei
kopeeritud.

### 4.19 Külalised laual ja laud numbriga (30.12)

Eeskuju: [Odoo restoran](https://www.odoo.com/documentation/20.0/applications/sales/point_of_sale/restaurant.html).

- **Kes ja millal:** ettekandja laua avamisel või hiljem. Kassa ei küsi arvu ise ega peata tellimust.
- **Klikid:** „Külalisi: –“ → number (1–9 või 10+ lahter). Kaks vajutust; „Eemalda“ võtab arvu maha.
- **Kus arvu näeb:** laua kaardil, köögipiletil, makseaknas („4 külalist, igaüks 3,58 €“) ja arvel enne maksmist. „Võrdselt“ algab sellest arvust; kassapidaja muudetud arv jääb kehtima.
- **Raha:** arv ei muuda ühtegi summat. Osa ühe külalise kohta arvutab server, ümardatud üles terve sendini. Pärast esimest makset või kui kellelgi on oma arve, seda ei näidata.
- **Laua tõstmisel** liigub arv arvega. **Kaks lauda kokku:** arvud liidetakse, kui mõlemad on loetud, muidu on arv teadmata. Külalise oma arve näitab laua arvu, aga ei muuda seda.
- **Kaks kassat korraga:** üks jääb kehtima, teine näeb värsket arvet ja valib uuesti.
- **Laud numbriga:** kui laudu on vähemalt 12, on laudade kohal lahter: number ja Enter avab laua. Kui sama number on mitmel laual (Laud 01, Terrass 01), pakub kassa need nuppudena.
- **Müügiaruandes** (31.12): külalisi laudades ja müük külalise kohta, arvutatud ainult nende laudade järgi, kus külalised on loetud.

### 4.20 Numbriklahvid iga summa juures (31.12)

- **Kellele:** puuteekraaniga kassa ilma klaviatuurita. Enne olid klahvid ainult vabal summal ja PIN-il; mujal katsid tahvli oma klahvid akna.
- **Kus:** saadud sularaha, osamakse mõlemad summad, vahetusraha, loetud kassa, sissemakse ja väljamakse. Uus aken saab klahvid ise.
- **Kuidas:** pakutud summa on valitud, esimene number asendab selle. Klahvid kirjutavad raamiga lahtrisse. Summa on suurelt.
- **Kes ei näe:** telefon (seal on süsteemi numbrid) ja hiirega arvuti. Kes sisestab PIN-i ekraanil, saab klahvid ka siis, kui arvuti puuteekraanist ei teata.
- **Skanner** ei muuda ka siin ühtegi summat.

### 4.21 Makse aken: mis võtta ja mis tagasi anda (31.12)

- **Kõige suuremalt** on „Tasuda“ ja „Tagasi“, kõrvuti ühel tumedal ribal. Enne oli tagastusraha akna kõige väiksem rida.
- **Osamakse:** tagastus on ka nupul („Võta sularaha 5,00 € · tagasi 15,00 €“), sest pikas aknas võib rida olla keritud.
- **Kupüürid:** pakutud summa, mis on üks rahatäht, on selle tähe värvi (5, 10, 20, 50, 100, 200 €). 15 € ei ole.
- **Makse kinnitatud:** tagastus suurelt, linnuke, tellimuse number nagu pilet, tšekk nagu paber. „Järgmine klient“ ei liigu.

### 4.22 Roa pilt müüginupul (31.12)

- **Pilt tuleb retsepti kaardilt:** esimene pilt, mille kontor roale pani, seisab ka kassa nupul. Eraldi sisestada pole midagi. Variant ilma oma pildita saab põhitoote pildi.
- **Pildita toode** jääb värviliseks nupuks nagu enne. Väikestel nuppudel pilte ei ole: seal loeb, et palju mahub.
- **Kiri** on tumedal jalusel, mis on täpselt teksti kõrgune. Loetavust mõõdab test päris pikslitelt ka üleni valge foto peal.
- **Müük ei oota pilti:** nupp on kohe õiges suuruses ja töötab, pilte küsitakse kaks korraga ja ainult nähtavale tulevatele nuppudele.
- **Avatud kassa** saab uue pildi ise, ilma uuesti laadimata; korv jääb alles. „Otsas“ toote pilt on hall.
- **Piirang:** kohaliku serveriga (võrguta) kassasse retseptikaarte veel ei saadeta, seal on nupud pildita.

### 4.23 Kiire vajutus makse ees ei lähe kaduma (31.12)

- Letimüügil kirjutab server enne soodustust, kaarti ja osamakseid arve üles. Kui aken suletakse kohe ja vajutatakse teist makseviisi, ootab kassa eelmise kirjutamise ära, näitab seda ja avab siis selle, mida viimasena küsiti.
- Aken, mis suletakse ootamise ajal, ei avane hiljem ise. Kui summa vahepeal muutus, vaatab kassapidaja selle enne üle.

### 4.24 Osamakse aken mahub ekraanile (01.01)

- **Ilma kerimata:** aken oli 1145 px kõrge ja nähtaval oli 714. Nüüd mahub sularaha, kaardi ja ülekande osamakse tervikuna tahvli, sülearvuti ja telefoni ekraanile.
- **Kaks summat kõrvuti:** kui palju klient sularahas maksab ja kui palju ta andis. Rahatähed on selle lahtri all, millesse nad kirjutavad.
- **„Tagasi“** on „Jääk tasuda“ kõrval tumedal ribal, nagu tavalises sularaha aknas.
- **Väike telefon (360×640) ja „Võrdselt“** mahuvad samuti kerimata. Rahatähed on ühes reas mõlema lahtri all, „Arve kokku“ ja „Tasutud“ tulevad nähtavale siis, kui midagi on juba makstud.
- **Nupp ütleb, mis edasi saab:** „tagasi 15,00 € · tasuda jääb 5,90 €“. Enne sai sealt lugeda „jääk jääb tagasi“.

### 4.25 Juhataja PIN (omaniku otsus 31.12)

- **Juhataja PIN-i muudab ainult omanik või juhataja ise.** Teine juhataja, ka kõigi kohtade oma, ei saa seda teha. Tema nimekirjas on nupu asemel selgitus.
- **Tagasi tööle toob juhataja ainult omanik**, sest tagasitulek annab alati uue PIN-i.
- **Oma PIN:** kontoris oma nime juures „Minu PIN“. Uus PIN on näha kuni akna sulgemiseni. Vana PIN-iga avatud kassad lukustuvad kohe, ühenduseta kassa siis, kui ühendus taastub; kontor jääb avatuks.
- Kassapidaja, teenindaja ja koka PIN-i annab juhataja nagu enne.
- **Juhataja rolli annab ja võtab ainult omanik**, ka koha muutmisel. Muidu saaks PIN-i reeglist mööda (roll ära, uus PIN, roll tagasi) või lisada endale teise juhataja. Nime, muid rolle ja kassasid muudab juhataja oma koha inimestel nagu enne.
- **Kui omanik teeb kassapidajast juhataja,** tuleb talle teha ka uus PIN: vana võib teada see, kes selle andis. Vorm ütleb seda.
- **Juhataja märgib töölt lahkunuks ainult omanik** (omaniku otsus 01.01). Kassapidaja, teenindaja ja koka lahkumise märgib juhataja nagu enne.

### 4.26 Telefonis üks makserida korraga (01.01)

- Toodete vahel seisab all riba summa ja makseviisidega. Kui päris maksenupud on ekraanil, riba kaob: enne olid „Sularaha“ ja „Kaart“ korraga kaks korda ja riba kattis „Osamaksed“ ja „Arve soodustus“.
- Riba ei kao vajutava sõrme alt: ta ootab, kuni sõrm tõuseb, ja vajutus loeb.

### 4.27 Hoone: mitu müügikohta koos (#32, 01.01)

- **Kus määrata:** Müügikohad ja kassad → koha juures „Määra hoone“. Kirjuta nimi või vali olemasolev; suur- ja väiketäht ei loe. Tühi lahter võtab koha hoonest välja. Hoone nime saab muuta ühe korraga loendis „Hooned“.
- **Kus näha:** Müügiaruanded → „Hoone või müügikoht“. Hoone summa on tema kohtade summa, iga koht loetakse üks kord. Sama valik kehtib jaotustele, CSV failile, võrdlusele ja hoiatusele kassa kohta, mis pole ühendust võtnud. Müügiarved → „Hoone või müügikoht“ näitab samamoodi hoone arveid, kreeditarveid ja nende CSV faili; numbri järgi otsing otsib siis ainult selle hoone arveid.
- **Kes muudab:** omanik või kõigi kohtade juhataja. Ühe koha juhataja näeb hoone koondit ainult siis, kui kõik hoone kohad on tema omad; osa hoonest ei näidata hoone nime all.
- **Mida teada:** koht on korraga ühes hoones ja seosel ei ole kuupäeva. Kui koht viiakse teise hoonesse, lähevad hoone koondis kaasa ka varasemad päevad. Koha enda müük, tšekid ja Z ei muutu. Muudatus jääb logisse.
- **Veel puudu (#32):** vabalt valitud kohtade koond, hoone filter raamatupidaja kuu vaates, seose ajalugu kuupäevadega.

### 4.28 Müük makseviiside kaupa (#32, 01.01)

- **Kus:** Müügiaruanded → „Makseviis“, ka CSV failina. Kehtib sama ajavahemik, koht ja hoone mis teistel jaotustel.
- **Mida näitab:** sularaha, kaart ja arvega müük, tagastused maha arvatud. Summad on samad mis päeva sulgemises (Z).
- **Sularaha ümardus on eraldi real,** et read annaksid kokku müügi: sularahas võetakse 4,50, aga müük on 4,49.
- **Mitmes osas makstud müük** on iga oma makseviisi juures, kokku-real üks kord.
- **„Praegu laekumata“** on see osa arvetest, mida kliendid ei ole tänaseks maksnud, ka siis, kui vaatad vana kuud. Kreeditarve vähendab seda.

### 4.29 Hinnasildid (01.01)

- Kontoris Tooted ja retseptid → Hinnasildid. Vali müügikoht, päev ja sildi suurus (A4 lehel 21, 8 või 2 silti) ja prindi. Lehel on ainult sildid.
- Hind tuleb samast kohast, kust kassa selle võtab, ja iga müügikoht saab oma hinna. Uued ja viimase 7 päeva jooksul muutunud hinnad on ette valitud.
  Pärast hinna kinnitamist viib „Prindi hinnasildid“ otse siia.
- Tulevase päeva sildi saab printida ette. Kinnitamata hinda sildil ei ole. Ajahinnaga tootel on sildil tavahind ja nimekiri ütleb seda.
- Allergeenid tulevad retseptist. Kui mõni koostisosa on kontrollimata, on sildil „küsi teenindajalt“; silt ei väida kunagi, et toode on allergeenivaba.
  Programm ei tea, mis ei ole toit: raamatule võta linnuke „Allergeenid sildile“ maha või prindi sellised sildid eraldi.
- Koha juhataja prindib oma koha silte.
- **Veel tegemata:** ühikuhind (€/kg, €/l), sest tootel ei ole netokogust kirjas, seepärast ei sobi sildid veel kaubale, millel ühikuhind on
  kohustuslik; komplektide sildid; triipkood sildil; etiketiprinter. Päris printeriga proovimata.
