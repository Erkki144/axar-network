# Kohapõhine ladu ja müük: tõendid, leping ja piloodi läbipääs

Alus: #14 (ladu), #27 (struktuur), #69 (müügi laoallikas), #29 (offline), #48 (tagastused), #60 (kogu ahel). See on koodipõhine audit ja vastuvõtuleping, mitte tootmiskinnitus.

## Identiteedid

- Tööruum on turvapiir, juriidiline ettevõte on kauba omanik ja arvestusüksus. Asukoht (nt loomaaed) võib sisaldada mitut müügipunkti; seade on seotud ühe kassaga, kassa ühe müügipunktiga. Keskladu, punkti tagaruum, joogiladu ja köögiladu on eraldi füüsilised kohad. Kesklaost võib varustada mitut punkti ainult selgelt määratud reegliga. Tänane `locations` pole kogu sihtmudel: #27 eristab neid tasemeid.
- Üks kaubaartikkel SKU (sh tooraine, valmistoodang, pakend) võib olla mitmes laos, kuid kogus, omahind ja kohalik saadavus on iga lao kohta eraldi. Menüütoode on teine asi: punktis avaldatav pakkumine, mis kasutab kas üht laoartiklit, retseptiversiooni või ei vähenda ladu üldse. Laos esinemine ei avalda toodet automaatselt kõigis kassades.
- Laoliikumised on lisatavad, mitte ülekirjutatavad. Sisuliselt eraldi müügikäive/makse, tootekulu, füüsiline saldo, teel kogus ja broneering. Eri ettevõtete vahel ei tehta tavaülekannet.

## Mis päriselt praegu juhtub

| Ahela lüli | Kontrollitud lähtekood ja seis |
|---|---|
| Kassa seade → asukoht | `api.py::till_register` seob kassatoimingu seadme registriga. Laol on `location_id`. `StockBalance` kasutab kauba ja lao paari, liikumisel päris `warehouse_id`; täpsed mikroühikud ja täissent. |
| Sisseost | Saateleht või ilma saateleheta ostuarve võtab kauba lattu. Seotud hiline arve muudab ainult väärtust. **Leitud viga:** arve ja saateleht võisid olla eri laos: hinna parandus tugines arve lao saldole. Selle PR-i valvur keeldub võõra lao sidumisest nii loomisel kui juba olemasoleva mustandi kinnitamisel. Varasemaid kandeid ei kirjutata ringi. |
| Müük ja omahind | `services.py::_sale_completed_event` salvestab müügirea SKU ja hinna ning asukoha sündmuse metana, ent mitte iga koostisosa laoplaani. `consumers.py::stock_consume` rakendab sündmust järjekorras ja `inventory.py::consume_for_sale` valib töötlemisel praeguse registri asukoha vaikelao terve müügi jaoks. Vahepeal muudetud ladu või toote laorežiim võib suunata juba tasutud müügi valesti. Tänane kooskõla kontrollib saldo summat, mitte seda, kas valitud ladu oli õige. #69 vajab muutumatut otsust müügi hetkel. |
| Offline | `sync.py::_plan_sale` tuvastab kassa koodi järgi ja võrdleb makstud hinda keskse hinnaga sync'i hetkel; `_apply` loob keskse müügi sync'i ajaga. Selle põhjal ei ole tõendatud algse äripäeva, asukoha, retsepti ja laoallika säilimine. Offline arve erijuhud lähevad ülevaatusele; alati peab erand olema nähtav. |
| Tagastus | `restock_for_refund` taastab müügikõlbliku otsekauba algse laoliikumise lattu ja kuluväärtusega. Valmistatud toit ei naase varusse. Kui klient füüsiliselt tagastab teise punkti, piloot seda vaikimisi ei toeta enne kontrollitud vastuvõttu/siiret. Toodangu retsept ja selle hilisem müük ei või sama koostisosa kahel korral vähendada. |
| Kontori õigused | Laofunktsioonidel on rolli ja tööruumi kontroll, kuid kõigil vastavatel API-del ei ole veel seost konkreetse lao asukohalubadega. #122 parandab kuva, mitte õigusi. Enne pilooti: serveris laoõiguste kontroll nii päringutele kui dokumentide kõikidele seotud ladudele (sh lähte- ja sihtladu). Retsepti omahinna eelvaade kasutab praegu esimest leitud omahinda, mitte rea tegelikku allikaladu; ümber ühendada sama #69 otsustajaga. |
| Laost-lattu, mahakandmine ja inventuur | #14 / #27 etapid; praegune Office'i ülevaade ei tõenda neid tervikuna. Uus töö ei asenda olemasolevat kaalutud keskmise arvestust. Hilisema arve hinnavahe pärast lattu ümbervedu või tootmist vajab eraldi jälitusreeglit; sama lao guard seda ei lahenda. |

## Korratud sünteetiline müügiproov

Kohalik SQLite, päris müügi API ja taustatöö. Lao A vaikimisi reegli all müüdi üks supiportsjon (retsept 0,2 kg). Enne laotöötlust määrati sama punkti vaikelaoks B. Pärast töötlust jäi A 10,0 kg ning B langes 10,0 → 9,8 kg, kuigi müügi ajal kehtis A. Koguvaru kogus oli õige, lao lõikes vale. #69 peab selle testi pöörama: A 9,8, B 10,0 ja kordustöötlus ei muuda kumbagi. See PR seda veel ei paranda.

## Rakenduskord

1. **Kinnita enne avaldamist.** Toote müügivalmidus näitab müügipunkti, laorežiimi, ja vajadusel iga retseptirea laonime. Kinnitatud erireegli puudumisel võib kasutada ainult sellele punktile teadlikult määratud vaikelao reeglit; suvalist esimest ladu ei valita, puuduva/mitmese allikaga jälgitavat toodet ei avaldata. Kui kaup ei ole laokaup, märgi see selgelt.
2. **Lukusta enne raha.** Müügi serveripoolne plaan sisaldab tööruumi, ettevõtet, algset punkti/kassat, müügi tegelikku aega ja äripäeva, retsepti/reegli versiooni ja iga laorea stabiilset ID-d, laoartiklit, täpset kogust ja allikaladu. Kaardimakse eelluba peab seostuma sama plaaniga. Offline kasutab kehtivat allkirjastatud seadistuskoopiat; sünk rakendab müügi algset otsust, ei arvuta seda tänase menüüga. Live makseid ei lubata piloodi tõestamiseks.
3. **Rakenda püsivalt üks kord.** Müük koos plaani ja järjekorrasündmusega salvestatakse atomaarse tehinguna. Laokanded võetakse plaanist, võti müügi/laorea järgi. Kui laotöötlus seisab või andmed pole piisavad, kuvada punkti kohta ootel/erand ja hoida päev täielikult kooskõlastatuna märkimata. Makset ei korrata, laokannet ei loeta tehtuks enne kinnitust. Offline andmete vanus ja võimalik miinus on nähtav; piloot ei tohi lubada taustsünkroonil vaikselt teist ladu valida.
4. **Iga järeltoiming oma dokumendina.** Keskladu → teel → vastuvõtt, vahe selgitus; tootmine tooraine → partii; mahakandmine põhjuse ja täpse lao järgi; inventuuri loendushetk fikseeritud, hilisem müük eraldi ning vahe kinnitatud; tagastus sõltub kauba seisundist. Sama ettevõtte ülekanne ei loo käivet ega muuda ettevõtte varu väärtust.
5. **Kontrolli ladu, mitte ainult summat.** Võrdle iga müügirea oodatud laoartiklit/ladu/kogust ja selle rakendatud kannet; ootel laokanne, puuduva reegliga toode, negatiivne füüsiline saldo ja offline sünk eraldi. Finantsaruanne eristab varu väärtust, kaubakulu, käivet ja makseviise. Inventuuri lõpliku sulgemise eel ei ole lahendamata kandeid.

## Piloodi otsustavad testid

- Sama SKU kesklaos ja A/B-s; 200 pudelit kesklattu, 40 A-sse (teel eraldi), 12 müüki, 2 mahakandmist, loetud 25 vs oodatud 26. Pärast −1 parandust A 25, keskladu 160, B puutumata. Variant 38/40 jääb erandisse ja midagi ei kao.
- Üks arve: jook A joogilaost, eine A köögilaost ja teenus ilma laokandeta. Makse-, müügi- ja laoridade viited klapivad. Retsepti variandis kaks lubatud allikat. Ei mingeid topeltkandeid.
- Kolm sünkroniseerimiskatset pärast ühenduse taastumist, hinnakirja, retsepti või laoallika vahetus enne sync'i, müük enne äripäeva vahetust, kaks kassat samaaegselt. Sama algne asukoht, äripäev ja täpsed liikumised; üks müük ja üks laokanne kulutatava rea kohta. Testida ka töötlusse jäävat sündmust ja katkestust pärast makse kinnitust.
- Sama tarnija ja sama toode kahes laos: ekslik seotud arve ei muuda kummagi lao saldot ega COGS-i. Korrektne arve ei lisa saadud kogust teist korda. Sama ettevõtte õige ladu, kõrvalpunkti juhi keeld, teise ettevõtte isolatsioon.
- Müügikõlblik pudel algsesse lattu ja algse väärtusega; valmistoit ei tule tagasi; hilise tagastuse ja inventuuri järjestus on auditeeritav. PostgreSQL rollid, päris Office'i brauser ja piloodis päris seadmed; ainult simuleeritud maksed, kuni omanik lubab muud.

Väljalaske otsus: kõigepealt üks keskladu ja üks müügipunkt läbivad kõik ülaltoodud kontrollid, seejärel lisanduvad ülejäänud punktid. Dokument üksi ega roheline ühiktest ei tähenda „100% valmis”.
