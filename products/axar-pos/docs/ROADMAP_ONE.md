# AXAR ONE: mis on restorani päris päevast puudu

Seis 24.12.2026. Alus: viie lugemisagendi audit koodil `e2bee28` (saal ja köök; kassa, maksed ja
võrguta töö; tooted, ladu ja ostud; kontor ja raamatupidamine; käitus ja turvalisus).

**Kuidas seda lugeda.** Audit luges koodi, ta ei proovinud päris restoranis. Iga rida ütleb, kui
kindel leid on:

- **korratud** – viga tehti vanal koodil testiga järele
- **koodist** – kood on teisest sessioonist üle loetud ja kinnitab leidu, testi veel pole
- **agendi leid** – ainult auditi väide; enne tööd kontrolli üle

Kui rida saab tehtud, muuda selle olekut siin samas PR-is. „Tehtud“ tähendab ühendatud koodi koos testidega.

## 1. Ilma nendeta päris päeva teha ei saa

| # | Puudu | Kindlus | Mida vaja | Kes otsustab |
|---|---|---|---|---|
| 1 | Päris kaardimakse; terminal on simuleeritud. Eraldi seisva pangaterminali makset ei saa ausalt kirja panna | agendi leid | eraldi makseviis „kaart, eraldi terminal“ (väike töö); siis päris liides | omanik: terminali leping |
| 2 | Tšeki ja köögipileti trükk puudub | agendi leid | trükijärjekord ja printeri sild | omanik: printeri mudel |
| 3 | Tšekil on „SIMULEERITUD / DEMO“, puuduvad registrikood, KMKR ja aadress | koodist | ettevõtte andmed ja päris tšeki vorm | raamatupidaja: sisu |
| 4 | Arvel on toote kohta üks rida: „üks burger sibulata, teine tavaline“ ei mahu | koodist | eraldi read oma märkuse, käigu ja soodustusega. **Mustandis #323** (server #315 ja kassa ekraan koos); ühendamine ja jagamine lauda, kus sama toode on teise märkusega, mustandis `claude/nice-cray-fuhgkn` | – |
| 5 | Hinnaga lisandid ja kohustuslikud valikud puuduvad | agendi leid | lisandite rühmad hinna ja laomõjuga (vajab rida 4) | omanik: reeglid |
| 6 | Paigaldus ja uuendamine: mustand #203 (oma serveri pakett, varundus, uuendus tagasipööramisega); varundus katkes, kui andmebaas samal ajal muutus (F87) | varundus korratud ja parandatud, ühendatud #310 | päris arvutis proovimata | omanik: kus server asub |
| 7 | Üksi töötav omanik ei saa hinda kinnitada ega kaardimüüki tagastada, sest vaja on teist inimest | agendi leid | ühe inimese režiim, mis jätab jälje | omanik: kas lubada |

## 2. Vead, mis tuleb parandada

| Viga | Kindlus | Olek |
|---|---|---|
| Baari vaade märkis valmis ka köögi toidu (F55) | korratud | ühendatud #277 |
| Vastuseta müük märkusega või tagastus kauba käitlusega oli taastamisel „loetamatu“ (F56) | korratud | ühendatud #277 |
| Kaarditšekil oli „Sularaha 0,00“ (F57) | korratud | ühendatud #277 |
| Saatelehte ei saanud kontoris sisestada (F54) | koodist | ühendatud #276 |
| Mustandi parandamine võis kaotada numbri või jätta arve kustutatud saatelehe külge (F58) | korratud | ühendatud |
| Omahinna eelvaade võis näidata varasema sisestuse hilinenud vastust (F59) | korratud | ühendatud |
| Avatud arve hind arvutatakse uuesti praeguse hinnaga; hinna langus pärast osamakset jätab miinusjäägi ja arvet ei saa lõpuni maksta | korratud | ühendatud (F62) |
| Asukoha juht ei pääse päeva sulgemise, töötajate ja seadmete vaatesse | koodist | ootab omaniku luba (õiguste muudatus) |
| Saalis jääb laud pärast toidu viimist olekusse „valmis“, kuni arve makstakse (F67) | korratud | ühendatud #289 |
| Arvete ühendamine ja jagamine kaotab köögi oleku; tõstetud arve pilet kannab vana laua nime (F66) | korratud | ühendatud #288 |
| Tühja lauda puudutades tekib arve, mida ei saa tühistada (F63) | korratud | ühendatud |
| Pärast südaööd (kui päeva lõpp on seatud hilisemaks) salvestatud esimene retsept võib peatada kogu lao mahakandmise; sama teeb võrguta müük enne esimest retsepti (F70) | korratud | ühendatud #292 |
| Variandi võrguta müük enne variandi oma retsepti peatas kogu lao mahakandmise, kui põhitoode oli juba laos arvel (F103) | korratud | mustandis `claude/nice-cray-ogg95m` |
| Kooskõlakontroll andis valehäire, kui ühel võrguta tšekil olid laos arvel kaup ja hiljem retsepti saanud toode (F104) | korratud | mustandis `claude/nice-cray-ogg95m` |
| Hilinenud võrguta müük võttis laost praegu seotud kauba, mitte selle, mis oli seotud müügi hetkel (F107) | korratud | mustandis `claude/nice-cray-ogg95m` (#334) |
| Retsepti hinnaeelvaade võib võtta vale lao hinna (F71) | korratud | ühendatud #295 |
| Kassa andmebaasi uuendus jätab uued veerud lisamata (enne 0042 tehtud andmebaasid, F73) | korratud | ühendatud #297 |
| Üle päevapiiri kestnud vahetuse sahtliraha loeti kahes Z-aruandes; pärast südaööd avatud vahetus oli vale päeva Z-s (F74) | korratud | ühendatud #298 |
| Brauseril puudus keeld käivitada kassa lehel võõrast koodi või näidata kassat teise saidi sees (F78) | korratud | ühendatud #302 |
| Kassa menüü näitas vana hinda, kuni viimati puudutatud toode oli valitud, ja laua juures alati; teise kassa märge „OTSAS“ jõudis kohale alles vaate vahetamisel (F79) | korratud | ühendatud #309 |
| Mitme protsessiga serveris oli igal protsessil oma seadistuskood, ja pärast seadistamist suunas osa neist ikka seadistuse lehele (F81) | korratud | ühendatud #305 |
| Pilootrežiim luges simuleeritud kaardimakse pärisrahaks (F82) | korratud | ühendatud #305 |
| Kassa jäi lukku, kui teine seade samal hetkel sama arvet muutis või maksis (F83) | korratud | ühendatud #305 |
| Kontoris tegi teine vajutus aeglase võrguga laokauba, tooterühma või PIN-i kaks korda (F86) | korratud | ühendatud #307 |
| Võlgade kokkuvõte loeb ainult 200 viimast arvet (F61) | korratud | mustand `claude/nice-cray-x7lqut` (sisaldab #293) |
| Valesti viidatud makset ja ülemakset ei saanud kontoris arvega siduda ega üle vaadatuks märkida (F106) | korratud | mustand `claude/nice-cray-4s2w74` (alus #338) |
| Perioodi CSV ja arvete kokkuvõte panid tagastuse algse müügi perioodi (F76) | korratud | ühendatud #300 |
| Tootekaardi triipkood ei tööta kassas; skanneri Enter vajutas viimati puudutatud nuppu ja lisas vale toote (F80) | korratud | ühendatud #309 |
| Makseaknas või muul summa väljal skaneeritud kood muutis summat: lühike kood sai saadud rahaks või lisas vaba summana 471,00 €, pikk kood jättis välja vigaseks (F84) | korratud | ühendatud #309 |
| Palju kassasid korraga: üks jäi andmebaasi ühendust ootama ja sai „server hõivatud“, kuigi teised müüsid (F88) | korratud | ühendatud #311 |
| Koormuse all ootas üksik kassa tšekinumbrit kuni 5–8 s, sest teised said vahele (F89) | korratud | ühendatud #312 |
| Inventuuris tõi hilinenud vastus vana vaate tagasi (laoseis jälle peidus või loendus nimekirja asemel, F85) | korratud | ühendatud #309 |
| Tarnija arvet ei saanud kinnitada, kui sellel muutus sama müüdud roa kahe koostisosa hind (F146) | korratud | mustandis `claude/late-cost-parts` |

## 3. Et igapäevane töö oleks mugav

1. Toodete, retseptide ja hindade sisselugemine failist; hindade kinnitamine mitmekaupa.
   Ühendatud #314: tooted ja põhihinnad CSV-failist eelvaatega ja tagasi, mitme hinna kinnitamine
   korraga.
   Ühendatud #316: tootekaardil valitakse, mida müük laost võtab, ja lisatakse sealsamas uus
   laokaup koos lao rühmaga (F90). 
   Ühendatud #317: uus toode saab käibemaksu ja köögi või baari oma rühmalt, tootenumber tuleb ise,
   Enter ja skanner töötavad, trükitu ei kao (F92).
   Ühendatud #318: laokaubad, lao rühmad ja menüütoodete retseptid failist ja tagasi, sama eelvaatega.
   Ühendatud #320: laovormides viib Enter edasi, viga on oma lahtri juures ja eesti keeles, pooleli töö ei kao
   vahelehe vahetamisel ja uue kauba kood tuleb ise (F94).
   Ühendatud #324: sama mugavus töötajate, kohtade, kassade, seadmete, laudade, köökide ja kassa seadete
   vormides (F98); väljalogimine ei jäta järgmisele inimesele PIN-i ega võtit nähtavale (F97).
   Ühendatud #325: müügikoha hinnakirjad failist ja tagasi.
   Ühendatud #337: partii retseptid failist ja tagasi; fail ei kirjuta üle samal hetkel käsitsi
   salvestatud retsepti (F105).
   G2 / #40 MS1a–i: eraldi müügikoha menüüpuu, sama toote mitu kuvamisnuppu, mustand ja muutmatu väljaanne,
   allkirjastatud offline-transport, tegelik kassavaade, seadme püsiva salvestuse kinnitus ja müügihetke rühmatee koos rühmaaruandega.
   Mahukas offline-rühmatõend jõuab eraldi algse räsiga kontrollitud tõendina; raha ja tšekk ei muutu.
   Teise koha avaldatud versiooni saab kopeerida ainult teadlikult sihtkoha mustandiks; valikuline ühine alusversioon, kohalikud erandid ja kontrollitud uuendus; eraldi nimega mallide register, tegeliku ekraanikuva tõend ja nupupaigutuse ajalooline viide veel lahti; vt MENU_STUDIO_MS1.md.
   Veel puudu: partii retseptid ja müügikoha hinnakirjad failist.
2. Müügiaruanne toote, tunni, inimese ja koha kaupa; vahemiku võrdlus.
   Ühendatud #313: kontori vaade „Müük“, võrdlus samade nädalapäevadega, CSV.
   Avaleht „Täna“: tänane müük eelmise nädala sama päeva sama kellaajaga, mis ootab inimest, mis on otsas
   ja iga koha seis; iga ootel rida avab vaate, kus see otsustatakse.
   Kontori menüü seisab rühmades (müük ja raha, tooted, kohad ja inimesed, kontroll ja seaded), arvutis vasakul.
   Üks otsing üle kontori ja lao: vaated (ka märksõna järgi), tooted, kaubad, triipkood, inimesed, kohad, kassad, arve number.
3. Retsepti kaoprotsent: koostisosa juures kadu %, laost võetav kogus arvutatakse (`claude/recipe-loss`, mustand). Allergeenid: kauba juures märgib inimene 14 ELi allergeeni, toote oma arvutatakse retseptist
   (`claude/allergens`, mustand); kassas ja tšekil neid veel ei näe.
4. E-arve faili lugemine: originaal jääb alles, inimene kinnitab read.
5. Koondarve mitmele saatelehele: programmeeritud ja testitud (`claude/collective-invoice`, migratsioon 0077), sõltumatult kontrollimata. Tarnija võlg ja kreeditarve tagastatud ning puudu tulnud kauba eest: programmeeritud ja testitud (`claude/supplier-credit`, migratsioon 0078). Hilisem allahindlus kreeditarvega (muudab omahinda, ADR-0011 järgi): programmeeritud ja testitud (`claude/supplier-discount`, migratsioon 0081). Teha: taara ja teenuse read.
   Mida valmis teha (Ladu → Tootmine): partiide arv tänaseks või homseks sama nädalapäeva kulu ja laoseisu järgi, puuduvad koostisosad;
   programmeeritud ja testitud (`claude/prep-plan`), sõltumatult kontrollimata.
   Toorainekulu piir: omanik ütleb, kui suure osa hinnast võib tooraine võtta (kõik, rühm või toode); kontor näitab, mis on üle, milline ost selle
   tegi ja mis hinnast piisab; uus hind läheb tavalise kinnituse teed: programmeeritud ja testitud (`claude/margin-guard`, migratsioon 0082), sõltumatult kontrollimata.
   Kassa näitab toote nupul, mitu veel saab („Jääb 4“): programmeeritud ja testitud (`claude/portions-left`), sõltumatult kontrollimata.
   Ühendatud #340: kontori ja lao vormid täidetakse ühtemoodi, ka telefonis.
   Ühendatud #343: ostuarve vorm näitab täitmise ajal kogusummat ja võrdleb seda paberiga.
   Ühendatud #344: rida näitab ühiku hinda eelmise ostu kõrval ja hoiatab, kui see erineb palju.
   Ühendatud #346: eelmise ostu hind on see, mis päriselt saabus (F108); hilinenud vastus ei too reale
   teise kauba pakendit ega vana veateadet (F109).
   Ühendatud #348: lao tabelid on telefonis kaardid, kus ükski veerg ei kao (F110).
   Ühendatud #349 (F111): ostudokumentide ja hinnaviidete asukohapõhine õigus; vastuvõtul ainult lubatud ladu.
   Ühendatud #352: hinnavahede loend järgib sama õigust (F115); uus pakend ei muutu tõrke järel kiloks (F113);
   lao vormid pakuvad ainult oma koha ladusid (F114).
   Ühendatud #353: kadunud vastuse järel uuesti vajutamine ei tee tööd kaks korda (F116);
   koha juhile ei pakuta vormi ega vaadet, mille server lõpus keelab (F117); koha juht näeb ja sulgeb oma koha
   vahetusi ja päeva (F118). Test teeb 31 kontoritööd algusest lõpuni omaniku ja koha juhina.
   Mustand `claude/own-place-costs`: koha juht näeb teiste kohtade koguseid, aga mitte omahindu (F119).
6. Tellimus tarnijale ja miinimumkogused.
   Ühendatud #345: miinimum ja soovitud kogus lao kaupa, tellimisnimekiri tarnijate kaupa.
   #355: tellimus on dokument (teel, osaliselt saabunud, lõpetatud); teel olevat kaupa ei
   pakuta uuesti; saabunud kauba arve või saateleht on tellimusest ette täidetud.
   Mustand `claude/order-any-goods`: tellida saab ka kaupa, mis ei ole alla miinimumi, ja teha tellimuse ilma puuduseta.
   Mustand `claude/nice-cray-xbdsrh`: teel olevat kaupa ei saa kasutusest võtta (F120); tellimata kaup tellimuse
   mustandil on tellimisnimekirjas näha (F121); kauba nupp „Muuda“ mahub telefoni ekraanile (F122).
   Veel puudu: saatmine programmist.
7. Arve dokument firmakliendile (PDF, saatmine).
8. Raamatupidamise väljund valitud programmi.
9. Kaubakaardi ja tarnija andmete parandamine; vanade ostuarvete otsing.
   Ühendatud #329: laokauba nimi, kood, liik ja rühm ning tarnija nimi ja kood on parandatavad (ainult kogu
   firma õigusega; ühik jääb); vana dokumendi leiab numbri, tarnija, kauba ja kuupäeva järgi (F100–F102).
   Ühendatud #339: kauba saab kasutusest võtta ja tagasi tuua; seda ei lubata, kui kaupa on laos või
   midagi seda kasutab. Veel puudu: kahe sama kauba kokkupanek.
   Mustand `claude/goods-used-in`: kauba juures on näha, millistes retseptides seda kasutatakse ja kui palju; seal saab
   koguse parandada või kauba kõigis või osas retseptides teise vastu vahetada (uued versioonid, müüdu ei muutu).
   Mustand `claude/swap-cost`: enne salvestamist on iga retsepti juures näha senine ja uus omahind.
   Mustand `claude/recipes-whole-company`: ühe koha juht näeb retsepte, aga ei muuda neid (F125, omaniku otsus 27.12).

## 4. Suuremad otsused hiljemaks

Laudade ja köögi töö ilma keskserverita (kohapealne arvuti), partiid ja kõlblikkusajad, kaalukaup,
broneeringud, QR- ja veebitellimus, püsikliendid ja kinkekaardid, tööaeg, teised keeled.

## 5. Mida vajame omanikult

- printeri mudel, terminali pakkuja ja proovikoht
- raamatupidamisprogramm ning raamatupidaja kinnitus tšeki ja kreeditarve sisule
- kas üksi töötav omanik tohib oma hinna ja tagastuse ise kinnitada
- kas mõni tarnija saadab e-arveid (päris arveid GitHubi ega vestlusesse mitte panna)

## 6. Mida audit ei kontrollinud

Päris seadmed, kiirus koormuse all, Eesti õiguse nõuded, teiste kassade praegused funktsioonid. Väidet
„parem kui maailma parimad kassad“ saab tõendada ainult päris restoranis, mõõdetud proovipäevaga.

### G2 eristus – 25.12 PRIME sõltumatu kontroll
- Laorühm (`item_groups`) klassifitseerib füüsilist kaupa; retsept ja laoarvestus viitavad kauba ID-le.
- Müügitoodete rühm (`product_groups`) on põhiklassifikatsioon ja uue toote soovituslike maksu-/jaamaväärtuste allikas. Olemasolevat maksu ega valmistuskohta rühma muutus ei kirjuta üle. Arhiveerimise kaitsed peavad vastama laorühmadele.
- Kassamenüü kolmas puu on seni **LÜNK**: `catalog.py` annab kassale `groups.get(p.group_id) or p.category`; `app.mjs` filtreerib üht category väärtust. Müügi põhirühma muutus muudab täna menüüd. #40 on olemasolev töö, mitte uus dubleeriv moodul.
- #40 vastuvõtt: toote üks püsiv ID, kaks kuvamisrühma samal kassal ja kaks müügikohta (nt Illu Kuumad joogid, Vihmametsa Hommik), eraldi nuputekst/järjekord, avaldatud menüü versioon, offline viimane kinnitatud versioon. Rühma ümbertõstmine ei muuda kassamenüüd ega ajaloolist aruannet/laoväärtust; asukohale määratud menüü ei anna müügiõigust teise asukoha eest. Eelvaade enne avaldamist. Kassa sorteerimine ja otsing jäävad lihtsaks. Ei uut migratsiooni enne ühise 0053/0054/0055 järjekorra kontrolli.
- Võrdlus: [Odoo 19 POS categories](https://www.odoo.com/documentation/19.0/applications/sales/point_of_sale/products.html) eraldi POS-kategooriad ja kassaspetsiifiline piirang. AXARi ärireeglid ja lojaalne tehinguajalugu jäävad eraldatuks; konkurendi koodi ei kopeerita.
