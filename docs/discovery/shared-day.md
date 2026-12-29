# Ühine tööpäev — üks andmebaas, kõik rollid (#410)

Test: `products/axar-pos/tests_e2e/test_shared_day_ui.py`. Päeva käik ja oodatavad summad:
`products/axar-pos/tests_e2e/shared_day_oracle.py` (oma arvutus täissentides, tootekoodi ei impordi).

## Mida test läbi teeb
Tühi paigaldus → omanik Mari seab üles kaks kohta (Kesklinn, Sadam), inimesed, õigused, seadmed, ohutusplaani ja menüü →
Anu kinnitab hinnad → Kesklinna juht Mart avaldab vahetused ja võtab kauba vastu → kokk Liis ja teenindaja Toomas
tulevad tööle → külmikute mõõtmine (üks piiridest väljas, tegevus, kordusmõõtmine) → letimüük ja laud, köök, sularaha
ja simuleeritud kaart → tagastus Mardi PIN-iga → inventuur (üks limonaad puudu) → töö lõpp, tundide kinnitamine →
kassa sulgemine → mõlema koha päeva sulgemine → omanik loeb tulemust → server käivitatakse samal andmebaasil uuesti
ja kõik loetakse uutes sessioonides üle.

| Kesklinn | € | | Sadam | € |
|---|---|---|---|---|
| Müük / tagastus / kokku | 41,00 / 6,20 / 34,80 | | Müük kokku | 10,00 |
| Käibemaks / müük käibemaksuta | 6,73 / 28,07 | | Käibemaks | 1,94 |
| Sahtlis lugemisel | 61,20 | | Sahtlis | 30,00 |
| Ost − müüdud kauba kulu − kadu = ladu | 59,20 − 8,20 − 0,80 = 50,20 | | Ladu | 6,00 |
| Tasustatud aeg / tööjõukulu | 13,5 h / 164,57 | | Tööjõukulu | Puudub |
| Üür, muu / päeva tulemus | 31,00, 5,00 / −181,50 | | Päeva tulemus | Puudub (mitte 0) |

Sama summa peab olema võrdne Tänases, Müügis, vahetuses, Z-aruandes ja päeva tulemuses. Topeltvajutus ja kadunud
vastus koos kordusega annavad ühe tulemuse: müük, kööki saatmine, töö algus, külmiku mõõtmine.

Et test tegeliku kella järgi tundideks ei veniks, käib server testi antud kella järgi (`Settings.clock`); muu on päris
rakendus. Kellaajad liiguvad ainult edasi ja inimesed logivad pärast pausi uuesti sisse.

## Vajutused ja väljad (mõõdetud testis, tavaline käik ilma kordusteta)
PIN-i iga number on vajutus. Rippvalik ja tekstiväli on kumbki üks väli. `AXAR_UX_REPORT=<fail>` kirjutab need JSON-ina.

| Roll | Töö | Vajutusi | Välju |
|---|---|---:|---:|
| Teenindaja | Letimüük: üks toode, täpne sularaha, järgmine klient | 4 | 0 |
| Teenindaja | Laua tellimus: laud, neli toodet, kööki | 7 | 0 |
| Teenindaja | Töö algus koos PIN-iga | 7 | 0 |
| Kokk | Töö algus | nuppu ei ole (viga 1) | – |
| Kokk | Külmiku mõõtmine, kui on juba sisse logitud | 2 | 1 |
| Kokk | Sisselogimine telefonis enne mõõtmist (parool ja 6-kohaline kood) | 1 | 2 |
| Kohajuht | Ühe vahetuse avaldamine | 2 | 5 |
| Kohajuht | Kahe inimese tundide kinnitamine | 6 | 2 |

## Kolm kõige kohmakamat sammu
1. **Koka tööpäeva algus.** Kella nuppu kokal ei ole ja mõõtmiseks on vaja eraldi telefoni sisselogimist parooli ja
   koodiga. *Ettepanek:* köögiekraanil kohe pärast PIN-i nupp „Alusta tööd 09:00–17:00“ ja samas „Täna mõõta: 2“,
   mõlemad sama PIN-i sessiooniga.
2. **Vahetuse avaldamine.** Iga inimese iga päeva kohta 5 välja ja 2 vajutust; avaldamine ise on üks rippvalik teiste
   väljade seas. 8 inimest × 5 päeva = 200 välja ja 80 vajutust. *Ettepanek:* „Kopeeri eelmine nädal“, amet inimese
   eelmisest vahetusest, kaks eraldi nuppu „Salvesta mustand“ ja „Avalda“.
3. **Tundide kinnitamine.** Iga inimese kohta valik „paus tasustatud / tasustamata“, siis „Loo tööaja mustand“ ja siis
   „Kinnita täpselt see tööaeg“. *Ettepanek:* pausi reegel tuleb töötingimustest, plaaniga klappivad päevad ühe nupuga
   „Kinnita kõik plaanipärased“; üksikult jäävad ainult erinevused.

## Leitud vead
1. **Kokk ei saa kassas ega köögiekraanil tööle tulekut märkida.** Kella paneel on ainult vaates „Vahetus“
   (`axar_pos/static/one/app.mjs`, `renderManager`), aga `MODE_PERMS.manager = ['drawer', 'sales.read']` (sama fail,
   rida 1307–1308) ja rollil `kitchen` neid õigusi ei ole (`axar_pos/auth.py`, `PERMISSIONS`). Server koka päringu
   `/api/v1/people/punches` võtab vastu, seega puudub ainult nupp. Test saadab koka eest sama päringu tema enda
   sessiooniga ja trükib selle välja (`clock_without_a_button`). Kui nupp tekib, kasutab test seda ise.

## Mida see test ei tõesta
- päris kaarditerminal (makse on simuleeritud), printer, sahtli avanemine, päris tahvlid, telefonid ja võrk;
- andmete jõudmine raamatupidamisse: kontroll `R8.books_export` jääb lahtiseks ja test nõuab, et süsteem seda ütleks;
- kutse e-kiri: kutsekood loetakse vastusest, kirja ei saadeta;
- inimkatse: seda päeva ei ole päris töötajad läbi teinud, vajutused on mõõdetud, kohmakus on testija hinnang;
- palk, üür ja muu kulu sisestatakse API kaudu, sest vaade „Töö ja kulud“ on ümberehitusel; ka omaniku päeva tulemus
  loetakse API-st, mitte ekraanilt;
- supipõhja kaubakaart luuakse API kaudu;
- toitlustustellimusi (CATERING) ja turundust (MARKETING) selles päevas ei ole;
- andmebaas on SQLite; PostgreSQL-i peal ei ole seda päeva käitatud;
- kööki saatmise kadunud vastuse proovimiseks lülitatakse kassa reaalajas uuendused hetkeks välja, sest muidu jõuab
  kassa enda tellimusest teada enne, kui keegi uuesti vajutada saab.
