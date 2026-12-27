# AXAR ONE elupuu 2.0

Omaniku ülesanne 17.12.2026 (#60). See on BLUEPRINTi osa, **mitte uus backlog**: iga lünk viitab olemasolevale
sammule failis [`DELIVERY_ROADMAP.md`](../DELIVERY_ROADMAP.md). CORE invariandid on failis [`CORE.md`](CORE.md), CC5 uuring
kaustas [`docs/discovery/`](../discovery/README.md). Avastused, algpõhjused ja reeglid kogutakse faili
[`LEARNINGS.md`](LEARNINGS.md) (teadmistebaas).

## Tõendi tase

| Märk | Tähendus |
|---|---|
| **T** | Käivitatud ja testiga kontrollitud |
| **K** | Loetud AXAR-i lähtekoodist |
| **D** | CC4000 tootja avalikust juhendist (45 lehte), ümber sõnastatud |
| **O** | Oletus; vajab kinnitust |

**CC4000 failid on selle dokumendi koostajal läbi vaatamata.** Omaniku arvuti pole selle keskkonnaga ühendatud. Ekraanipildilt
on teada ainult kausta nimed ja failide loend. AXAR PRIME teatas 17.12 (#60) omaniku loal tehtud lugemisuuringust: kohalik
kontoriabi kinnitab tegevuste kataloogi ja varukoopia päis viitab SQL Serverile. Seda pole siin üle kontrollitud. Seega on kõik CC4000 väited tasemel D, tabeleid ja välju ei ole teada. Üheski tabelis
ei tohi neid esitada failidest tuvastatuna enne punkti 8 täitmist.

## 1. Mõõdetud kaart

[`elupuu.json`](elupuu.json) on masinaga tehtud, mitte käsitsi joonistatud. Iga kirjutava toimingu kohta on seal:
sessiooni liik (kassa või kontor), nõutud õigus ja rollid, tabelid kuhu kirjutati, tekkinud sündmused ja mitu korda
toiming testides õnnestus. Failis on ka commit, mille pealt see mõõdeti.

```
cd products/axar-pos
PYTHONPATH=scripts:. python -m pytest -p system_map --system-map ../../docs/blueprint/elupuu.json tests
```

`writes` sisaldab ainult kandeid, mille tehing **kinnitati** (commit). Mis käivitati, aga võeti tagasi (töötleja viga, kadunud
järjekorraõigus, tagasi võetud vahepunkt), on eraldi väljal `rolled_back`. `share` on nende kutsete osa, mis tabelit mis tahes
viisil puudutasid. Mõõtja enda testid: `products/axar-pos/tests/test_system_map.py`.

Piirid: kaart katab seda, mida testid teevad, mitte kõike võimalikku; osakaal ei ole tootmise statistika. `calls: 0` tähendab, et ükski test toimingut
edukalt ei teinud. Õigus loetakse koodist; lisapiirangud (oma koht, teine isik, ainult omanik) on käsitleja sees.
ATLAS (#79) saab kasutada sama faili allikana; kahte kaarti eraldi hooldada ei ole vaja.

## 2. Äriprotsess

```mermaid
flowchart LR
  F[Firma ja koht] --> K[Kassa ja seade]
  F --> I[Töötaja, roll, PIN]
  T[Toode] --> H[Hind: ettepanek ja teise inimese kinnitus]
  TA[Tarnija] --> OA[Ostuarve] --> L[(Ladu)]
  L --> TO[Tootmine] --> L
  T --> R[Retsept või laokaup] --> L
  K --> M[Müük või laua arve]
  I --> M
  H --> M
  M --> KO[Köök ja baar]
  M --> P[Makse] --> V[Vahetus] --> Z[Päeva sulgemine Z]
  M -- sündmus --> L
  M -- sündmus --> RP[Raamatupidamise järjekord]
  M --> TG[Tagastus] -- lattu või maha --> L
  TG --> V
  RP -. saatja puudub .-> X[Raamatupidamine]
```

### Raha ja kaup ühe müügi ajal (T)

| Hetk | Samas tehingus | Järgmises tehingus (töötleja) |
|---|---|---|
| Müük | müük, read, makse, sahtel, kassa päevik, köögipilet, sündmus | laoliikumine, laoseis, kulu; raamatupidamise järjekord |
| Tagastus | tagastus, read, loendurid, sahtel, päevik, sündmus | laotagastus, kui valiti „lattu“; raamatupidamise järjekord |
| Ostuarve kinnitus | dokument, laoliikumine, laoseis, sündmus | — |
| Tootmine | kulu ja toodang võrdse väärtusega, partii, tegija, sündmus | — |

Kui töötleja seisab, jääb müük alles ja ladu järele (R7 ja R9 hoiatavad). Müügirida ei muudeta kunagi: parandus on uus kirje.

## 3. Õigused ja vastutus (K)

Täpne vastavus toimingute kaupa on failis `elupuu.json`.

| Roll | Kassa | Kontor |
|---|---|---|
| Kokk | köögipiletid | — |
| Teenindaja | lauad, tellimused, müük, köögipiletite vaatamine | — |
| Kassapidaja | sama, lisaks sahtel ja tagastuse algatamine | — |
| Juht | kõik ülal, kinnitab teise inimese toimingu | oma koht: töötajad, seadmed, ladu; kogu ettevõtte juht ka hinnad |
| Omanik | kõik | kõik, sh uued kohad |

Neli silma: oma hinda ei saa ise kinnitada; raha väljamaksel ja tagastusel on kinnitaja nimi kirjas.

## 4. Kuidas tõrge käitub

| Olukord | Mis juhtub | Tõend (T) |
|---|---|---|
| Vastus kadus pärast müüki | sama võtmega kordus annab sama tšeki | `test_crash_recovery.py::test_lost_response_after_commit_never_sells_twice` |
| Topeltvajutus maksel | üks makse | `test_payments.py::test_parallel_same_key_records_one_payment` |
| Kaks seadet maksavad sama arvet | enam kui arve summa ei saa | `test_payments.py::test_parallel_devices_never_overpay_a_bill` |
| 72 h ilma võrguta | iga müük jõuab üks kord | `test_offline_sync.py::test_72h_offline_with_a_flaky_network_converges_exactly_once` |
| Võrguta kirje ei sobi | karantiin, mitte kadumine | `test_offline_sync.py::test_unappliable_sales_are_quarantined_not_lost_then_retried_once` |
| Töötleja sureb poole peal | mõju üks kord | `test_crash_recovery.py::test_worker_dies_after_the_effect_before_its_commit` |
| Teine ettevõte | ei näe ega muuda | `test_postgres.py::test_rls_hides_other_tenants_rows_even_without_where` |
| Saldorida kadus | R10 nimetab kauba ja lao | `test_stock_ledger_both_sides.py` (uus) |
| Auditit ei saa kirjutada | muudatust ei tehta | `test_change_trail.py` (uus) |
| Terve päev tühjast paigaldusest | arvud klapivad käsitsi arvutatuga | `tests_e2e/test_golden_journey_ui.py` |

## 5. Puudujääkide register

Prioriteet: **1** takistab pilooti või võib anda vale raha- või laoseisu · **2** igapäevane töö · **3** hiljem.

| # | Valdkond | CC4000 (D) | AXAR praegu | Risk | Parem lahendus | Regressioonitest | Samm | Pr |
|---|---|---|---|---|---|---|---|---|
| E1 | Inventuur | hetkeseis, varasem seis või müügi ajal | puudub (K) | laoseis triivib, viga ei paranda keegi | lugemine telefonis, pime loendus, müük loeb edasi, vahe kinnitab teine inimene | müük loenduse ajal ei muuda vahet; sulgemine kaks korda = üks liikumine | P1-7 | 1 |
| E2 | Mahakandmine | eraldi dokument | ainult tagastus ja köögi tühistus (K) | katkine kaup jääb lattu | põhjus ja kogus, foto valikuline, üle piiri kinnitus | kulu = kogus × keskmine; kordus ei kanna kaks korda | P1-7 | 1 |
| E3 | Millisest laost müük kulub | müügipunkt + toode või rühm | alati koha vaikeladu **töötlemise hetkel** (K) | baari lao seis vale; kui vaikeladu vahetatakse enne võrguta müügi saabumist, kulub kaup valest laost (tõendamata, #69) | reegel kohale ja rühmale, algusajaga; eelvaade enne salvestamist | baarijook baarilaost, roog köögilaost, vana müük ei muutu; laovahetus enne sünkroonimist jätab müügihetke lao | P1-7b | 1 |
| E3a | Mida müük laost võtab (retsepti versioon, laoviis) | tõendamata (vajab kohalikku K1–K3 kontrolli) | töötlemise hetkel: retsept 250→400 g enne töötlejat võttis 400 g (T: V03 reprodutseeritud) | hilinenud järjekord muudab juba tehtud müügi kulu | müük salvestab muutumatu tarbimisplaani (kaup, kogus, ladu, retsepti id+versioon); töötleja rakendab ainult seda; R9 võrdleb täpselt | `test_sale_consumption_plan.py` 9 testi, mutatsioonid 10/10; võrguta müük (V02) lahendatakse veel serveri sisestushetkel | #69 osa 2 | 1 |
| E4 | Koht ilma vaikelaota | vaikeladu kohustuslik | müük peatab laojärjekorra (K) | kõigi kohtade ladu jääb seisma | keela olukord: iga koht saab lao, viimast ei saa ära võtta | müük sellises kohas ei peata teist kohta | P1-10 | 1 |
| E5 | Raamatupidamine | liidesed olemas | järjekord ilma saatjata (T: R8) | päev jääb programmi sisse | fail raamatupidajale kinnitusega, hiljem liides | kordussaatmine ei tekita kahte kannet | P1-3 | 1 |
| E6 | Varukoopia | asukoht ja intervall seadetes | käsurealt, ainult PostgreSQL (K) | ühe arvuti kassa andmed kaovad | automaatne koopia, kontrollitud taastamine, hoiatus kui koopia on vana | taastatud fail läbib kõik kontrollid | P0-4, P2-1 | 1 |
| E7 | Vale ostuarve | kreediteeri, kopeeri, paranda | ainult koguse tagastus (K) | omahind jääb valeks | „Paranda“: kreedit ja uus mustand ühe nupuga | kreedit + uus = ladu nagu õige arve järel | P1-7 | 1 |
| E8 | Vöötkood | otsing ja skanner | salvestub, kassa ei leia (T) | skanneriga müüa ei saa | skanner lisab toote korvi; otsing ka numbri ja lühinime järgi | skann = üks toode; tundmatu kood = selge teade | P1-1 | 2 |
| E9 | Müük toote ja müüja kaupa | 11 aruannet | päeva-, X-, Z- ja kaoaruanne (K) | juht ei näe, mis müüb | üks filtreeritav aruanne, summa = Z | aruande summa = Z-aruande summa | P1-6 | 2 |
| E10 | Retsepti kadu | % ning bruto ja neto | eraldi väljata (K) | omahind liiga väike | kadu real, näita mõlemat kogust | 10% kaoga kulub bruto, hind arvestab seda | P1-1c | 2 |
| E11 | Alamretsept | kuni 8 taset | ainult tootmispartii kaudu (K) | käsitööd rohkem | tasemed ringikontrolliga | ring keelatud; kulu = osade summa | P1-1c | 2 |
| E12 | Ostutellimus ja miinimum | tellimus, e-post, piirid | puudub (K) | kaup saab otsa | ettepanek müügikiiruse järgi, inimene kinnitab | alla piiri = üks mustand tarnija kohta | P2-7 | 2 |
| E13 | Hinnatõus ostul | kolm viimast ostu | puudub (K) | kate kahaneb märkamata | hoiatus arvet kinnitades koos mõjuga menüü kattele | +20% annab hoiatuse, +2% mitte | P1-7 | 2 |
| E14 | Soodustused | aeg, kogus, summa, kaart | käsitsi protsent laua arvel (K) | kampaaniat teha ei saa | reegel eelvaatega, kaks soodustust ei liitu kogemata | happy hour algab ja lõpeb minutil | P1-5 | 2 |
| E15 | Lisandid | kohustuslik küsimus, hind | ainult variandid (K) | erisoov vabatekstina, ladu ei tea | lisand oma hinna ja retseptiga | „lisajuust“ muudab hinda ja laoseisu | P1-5 | 2 |
| E16 | Müügipiirang | kellaaeg ja koht | puudub (K) | alkoholi müük keelatud ajal | reegel serveris, mitte nupus | 22:01 müük keelatud ka võrguta | P2-6 | 2 |
| E17 | Õigused | kümned õigused ametile | 5 rolli (K) | liiga palju või liiga vähe õigusi | õiguste grupid, vaikimisi praegused rollid | iga õigus: lubatud ja keelatud test | P1-8 | 2 |
| E18 | Kliendid | register, kaardid, ettemaks | nimi ainult arvel (K) | püsiklienti ei tunne | register väheste andmetega, nõusolek ja kustutamine | teise firma klient ei paista | P2-6 | 2 |
| E19 | Serveri logi | kassa ja kontori logi, u 3 kuud | tehniline logi ei jää alles (T) | viga ei saa hiljem uurida | pöörlev fail piiranguga, PIN-e ei kirjutata | logis pole PIN-i ega paroole | P0-4 | 2 |
| E20 | Logide kasv | arhiveerimine lisatööna | kustutamise reeglit pole, u 7 kB müügi kohta (T) | ketas täitub aastatega | säilitusaeg liigi kaupa; raha- ja laokirjeid ei kustutata | pärast arhiivi klapivad kõik kontrollid | P0-4 | 3 |
| E21 | Tööaeg ja tasu | tunnihind, protsent müügist | puudub (K) | eraldi tabel | vahetus PIN-iga, parandus jätab jälje | öövahetus üle kuupäeva | P1-9 | 3 |
| E22 | Hinnasildid | kujundus ja trükk | puudub (K) | käsitöö poes | pärast printeri silda | hind sildil = kehtiv hind | P2-3 | 3 |
| E23 | Koondarve, pakkumine | olemas | puudub (K) | hulgimüük väljaspool | pärast kliendiregistrit | arve ei lähe kahte koondarvesse | P2-11 | 3 |
| E24 | Vana andmete üleviimine | O: andmebaas või eksport | importi pole (K) | tooted käsitsi uuesti | kuivkäivitus, eelvaade, algseis | korduv import ei loo topelt | P2-8 | 2 |

## 6. Milles AXAR on juba kindlam

Väide kehtib ainult selle kohta, mida juhend kirjeldab; CC4000 sisemist tööd me ei tea.

- 15 automaatset registrite võrdlust (R1–R15).
- Makseviisi ega müüki ei muudeta tagantjärele; CC4000 juhend lubab makseviisi hiljem parandada ja see muudab aruandeid (D).
- Risktoimingu kinnitab teine inimene oma PIN-iga just selle toimingu jaoks.
- Kordus ega topeltvajutus ei tekita teist raha- või laokirjet.

## 7. Ennetav juhtimine

AI ainult pakub (ADR-0007, `proposals.py`); otsustab inimene, kirjutab server. Esimesed kolm ei vaja keelemudelit.

1. **Hommikune erandite leht:** ainult see, mis vajab otsust (kassavahe, miinusladu, ootel hind, peatunud järjekord).
2. **Katte valve:** ostuhind tõusis → millised road langesid alla sihi → valmis hinnaettepanek.
3. **Tellimuse ettepanek:** müügikiirus, laoseis, tarneaeg → mustand tarnijale.
4. **Kao muster:** sama toode, sama vahetus, korduv tühistus; küsimus juhile, mitte süüdistus.
5. **Arve pildilt mustandiks:** alles pärast tasulise AI luba; kinnitab inimene.

## 8. CC4000 failide uurimine: mida on vaja

1. Omanik ühendab kausta `CC4000` koopia Claude'i töölauarakenduses („Add folder“) arvutis, kus failid on.
2. Uuritakse ainult lugemiseks: failide loend, versioonid, andmebaasi liik, avatud vormingus mallid ja ekspordid.
3. Skeem ja andmed loetakse ainult seaduslikult avaneva ühenduse või tarnija antud väljavõtte kaudu. Parooli ega
   litsentsi kaitsest ei minda mööda; programmi koodi ei lammutata.
4. `Connection.dat`, paroolid, litsentsivõtmed, kliendi- ja töötajaandmed ei lähe GitHubi. Siia jõuab ainult üldistatud
   skeem ja tööloogika.
5. Seejärel muudetakse punkti 5 veerus tase D tegelikuks ja lisatakse leitud seosed.

## 9. Tööjärjekord

Kõik mustanditena, üks viil korraga, regressioonitest veerust „Regressioonitest“.

1. E2 ja E1 (mahakandmine, siis inventuur)
2. E4 ja E3 (laoallikas)
3. E6 (ühe arvuti varukoopia)
4. E8 (skanner ja otsing)
5. E9 (müügiaruanne)
6. E7 ja E13 (ostuarve parandus ja hinnatõus)
7. E5 (fail raamatupidajale; vormingu otsustab omanik koos raamatupidajaga)
8. E10, E11, seejärel ülejäänud veeru „Pr“ järgi
