# Inventuur 29.12.2026: mida kassa ja kontor veel vajavad

Tellimus (omanik, 29.12): „Vaata mis osad vajavad veel arendust kassa ja kontor eraldi, tee täielik inventuur ja siis loo edasi“.

**Millele see toetub.** Koodist otsiti iga võime sõnu ja loeti asjassepuutuvaid mooduleid (`axar_pos/*.py`, `static/**/*.mjs`).
„Puudub“ tähendab, et koodi ei leitud. See ei ole proov päris seadmete, printeri, kaardimakse terminali ega päris kohvikuga.
Olek: **valmis harus** = programmeeritud ja testitud, põhiharus ei ole. **PRIME** = teise arendaja töös. **Omanik** = vajab otsust.

## Kassa

Töötab: letimüük, lauad (plaan, tõstmine, liitmine, jagamine), käigud, köögiekraan ja väljastusekraan, variandid, märkused,
rea soodustus, tühistus põhjuse ja PIN-iga, osa- ja segamaksed, tagastused, X/Z, võrguta töö, triipkood, „otsas“ ja „jääb N“, vaba summa.

| Nr | Mis puudub | Miks oluline | Seis |
|---|---|---|---|
| K1 | Tasulised lisandid | burger peekoniga, kohv topeltespressoga | valmis harus, vt `POS_PRAKTIKA.md` 4.14 |
| K2 | Päris tšeki- ja köögiprinter | praegu prindib brauser; köögil on ainult printeri nimi | omanik: printeri mudel |
| K3 | Päris kaarditerminal | praegu proovimaksed | omanik: leping ja mudel |
| K4 | Tšeki kohustuslikud andmed | ettevõtte andmed, juriidiline ülevaatus | #294, omanik ja PRIME |
| K5 | Kohapeal või kaasa | tehtud harus: korv, tšekk, köök, aruanne | kontroll ja ühendamine |
| K6 | Kombod ja päevapakkumine ühe hinnaga | supp + kohv ühe nupuga, käibemaks jaguneb õigesti | tehtud 30.12, mustandis (`KOMPLEKTID_K6.md`) |
| K7 | Ajahinnad ja kampaaniad | lõunahind, happy hour; praegu käsitsi soodustus | ehitatud 30.12 (`AJAHINNAD_K7.md`) |
| K8 | Soodustused | tehtud harus: leti müük ja kogu arve, toote ja rühma piir, kontoris tehtud nimega soodustused | kontroll ja ühendamine; aruanne tehtud 30.12 (Müügiaruanded → Soodustused); summas ja automaatsed puuduvad |
| K9 | Pooleli müügi ootele panek | järgmine klient, kui esimene otsib rahakotti | tehtud harus, vt `POS_PRAKTIKA.md` 4.18 |
| K10 | Jootraha | terminalil ja kassas, eraldi käibest | omaniku otsus maksustamise kohta |
| K11 | Kinkekaart ja vautšer jäägiga | praegu ainult tooteliik | hiljem |
| K12 | Püsiklient | praegu ainult soodustuse põhjus | hiljem, vajab andmekaitse otsust |
| K13 | Kliendi ekraan, e-tšekk, kaal, taara | sõltub seadmetest ja kaubast | hiljem |
| K14 | Broneeringud ja tarnekanalid (Wolt, Bolt) | välised lepingud | hiljem |
| K15 | Harjutusrežiim | uus inimene õpib ilma päris müügita | hiljem |
| K16 | Mitu keelt | personal ja klient | hiljem |
| K17 | Mitu arvet ühel laual | igaüks maksab oma toodete eest, võrdselt või summaga | tehtud harus, vt `POS_PRAKTIKA.md` 4.6 |
| K18 | Arve kliendile enne maksmist | ekraanil või paberil, „ei ole tšekk“ | tehtud harus |
| K19 | Kokk näeb retsepti pildi ja sammudega | telefonis ja köögiekraanil, kogus tellimuse järgi; ka kinnitatud catering | tehtud harus, vt `POS_PRAKTIKA.md` 4.16 |

## Kontor

Töötab: müügiaruanne (toode, rühm, tund, inimene, koht), arved ja laekumised pangaga, vahetused ja Z, kaod, tooted ja hinnad kohtade kaupa,
retseptid ja toorainekulu, ladu (tellimus, vastuvõtt, liikumine, inventuur, mahakandmine, tootmine, allergeenid), graafik, tööaeg ja
tööjõukulu, SAFE, kassamenüü, cateringi sündmused, menüüd ja pakkumised, printimine, seadmed, logi.

| Nr | Mis puudub | Miks oluline | Seis |
|---|---|---|---|
| T1 | Cateringi pakkumised ja printimine | klient saab lehe, köök oma lehe | valmis harus, vt `CATERING_C1.md` |
| T2 | Cateringi kalender ja mahutavus | kaks suurt sündmust samal päeval | järgmine, #408 |
| T3 | Kinnitatud sündmus → kaup, köök, inimesed | ostulist, ettevalmistus, graafik | järgmine, #408 |
| T4 | Sündmuse arve ja tegelik tulemus | ettemaks, lõpparve, plaan ja tegelik | pärast T3 |
| T5 | Müügiarve kohustuslikud andmed | arve teisele ettevõttele | #294, PRIME ja omanik |
| T6 | Käibemaksu kuu kokkuvõte | müügi pool määrade kaupa | müük tehtud 30.12 (Müügiaruanded → Käibemaks); müük ja kaubaostud koos 31.12 (Müük ja finantsid → Raamatupidaja kuu); muud arved, nt rent, puuduvad; vormi kontrollib raamatupidaja |
| T7 | Andmed raamatupidamisprogrammi | praegu ainult järjekord ja CSV | omanik: milline programm |
| T8 | Tarnija e-arve lugemine | vähem trükkimist vastuvõtul | omanik: operaator; otsus |
| T9 | Inventuur teksti ja häälega | kiirem lugemine, inimene kinnitab iga koguse | ehitatud 30.12 ilma tasulise AI-ta (`STOCKTAKE_WRITE_OFF.md`); fotolt lugemine ootab omaniku otsust |
| T10 | Inventuur fotolt | | omanik: tasulise AI luba |
| T11 | Kõlblikkusaeg ja partii | mis läheb enne vanaks | hiljem, koos SAFE-ga |
| T12 | Hinnasildid | pood ja vitriin | tehtud 01.01 (Tooted ja retseptid → Hinnasildid); ühikuhind puudub |
| T13 | Kohtade võrdlus kõrvuti, eelarve | omaniku ülevaade | hiljem |
| T14 | Tarnija hinna ajalugu ühes vaates | iga ost, ühiku hind ja muutus | tehtud 30.12 (Laoseis → kaup → Ostuhinnad) |
| T15 | Kirja saatmine programmist | pakkumine ja arve kliendile | omanik: teenus ja aadress |
| T16 | Puudumised, palgaandmed, lepingud | | PRIME (#398, #399) |

## Järjekord

1. K1 ja T1 põhiharu ette kontrolli. 2. K5 ja K8. 3. K6 ja K7. 4. T2 ja T3. 5. T6 ja T9. 6. K9.
K2, K3, K4, T5 ja T7 otsustavad, kas päris kohvikus saab alustada; need ootavad omaniku vastuseid.
