# RestaurantOS (omaniku Base44 rakendus): liidestus või inspiratsioon?

Omaniku küsimus 19.12: kas RestaurantOS-iga saab liidestuda või sellest inspiratsiooni võtta?
Nõue: kõik peab olema filigraanne, puhas, lihtne ja võimalikult mugav nii kassas kui ka juhtimiskeskuses.

**Allikas.** Base44 rakendus `RestaurantOS` (`69f382be2c9f59dc6df3b1dc`), omaniku enda konto.
- Loetud 19.12 MCP `read_file` / `list_entity_schemas` kaudu, ainult lugemisõigusega.
- Rakenduses ei muudetud midagi, kirjeid ei loetud ja krediite ei kulunud.
- Loetud failid:
  - `src/pages/POS.jsx`, `KDS.jsx`, `Admin.jsx`;
  - `src/components/pos/{MenuPanel,OrderPanel,PaymentModal,BillSplitModal}.jsx`;
  - `src/components/admin/{AdminMenu,DeliveryNoteEditor}.jsx`;
  - `src/components/layout/AppLayout.jsx`, `src/index.css`;
  - 9 olemi skeemi.

**Ulatus.** See on koodi kaardistus, mitte täielik analüüs. Rakendust ei käivitatud ja brauseriproovi ei tehtud.

## Otsus

**Käitusaja liidestust ei tee. Võtame UX-mustrid, äriloogikat mitte.**

- RestaurantOS arvutab raha ja laoseisu brauseris ning salvestab tulemuse mitme eraldi kirjutusega.
- See on vastuolus põhireegliga: raha, õigusi ja laoseisu kontrollib deterministlik serveriloogika.
- Andmemudel on AXAR-ist lihtsam. Liidestus tähendaks kahte tõe allikat.

## Võtame üle (AXAR-is veel puudu või nõrgem)

| Muster | RestaurantOS-is | AXAR-is praegu | Kuidas võtame |
|---|---|---|---|
| „Vähe“ märk tootenupul | `MenuPanel`: punane „Otsas“ ja kollane „Vähe“ märk | ainult „otsas“ (`one/app.mjs` `sold_out`) | „Vähe“ arvutatakse laoseisust ja retseptist, mitte käsitsi |
| Käigu „Valmis“ KDS-is | `KDS`: igal käigul oma Valmis-nupp, valmis read kriipsutatakse läbi | käigud kassas olemas (`one/app.mjs` `nextHeldCourse`), KDS-is käigupõhist valmisolekut pole | KDS-i pilet rühmitatakse käigu järgi, „Valmis“ käigu kaupa |
| Külalise värv arve jagamisel | `BillSplitModal`: iga külaline saab oma värvi ja iga ühik koputatakse külalisele | toodete järgi jagamine on olemas (PR #129) | värvikood ainult visuaalseks eristuseks; summad arvutab server |
| Allergeenikiibid tootekaardil | `AdminMenu`: allergeenid valitakse kiipidena | allergeenid on tootekaardi mudelis (PRODUCT CORE) | sama kiibivaade kontoris |
| Päevaajahind | `Product.evening_price` | puudub | ainult menüü või müügikoha hinnareeglina koos kehtivusajaga, mitte tootekaardi väljana |
| Rahulik tume kassavaade | `index.css`: tume taust, üks merevaigukarva aktsent, numbrid püsilaiusega kirjas | AXAR ONE-l oma teema | võtame põhimõtte: üks aktsentvärv ja värv ainult oleku tähistamiseks |

## Ei võta üle (vead või riskid, mida AXAR juba väldib)

| Leid (koodist) | Mõju | AXAR |
|---|---|---|
| `OrderPanel`: KM lisatakse hinnale peale (`beforeVat * vatRate`); arvutus on ujukomaarvudega ja `toFixed` abil | menüühind ei võrdu tšekisummaga; senditi ümardusvead | hinnad sisaldavad KM-i (`money.vat_from_gross`), sendid on täisarvud ja arvutus toimub serveris |
| `POS.handleConfirmPayment`: `Payment.create` ja `Order.update` on kaks eraldi kirjutust brauserist | katkestuse korral jääb makse ilma suletud arveta või vastupidi | makse ja arve suletakse ühes tehingus (#68, PR #127) |
| `PaymentModal`: jagatud makse summasid ei kontrollita arve summa vastu | arve võib jääda alamakstuks või ülemakstuks | jagatud makse peab täpselt summa katma |
| `BillSplitModal`: „Maksa“ ainult märgib külalise makstuks ja kogu arve salvestatakse ühe `split`-maksena | külaliste makseid ei salvestata eraldi, Z-raport on vale | iga osamakse on eraldi tender |
| `POS.handleAddItem` / `handleUpdateItem`: read on võtmestatud `product_id` järgi | sama toode erineva märkuse või käiguga liidetakse üheks reaks | eraldi read |
| `DeliveryNoteEditor.handleSave(confirm)`: laoseis loetakse, liidetakse brauseris ja kirjutatakse tagasi | kaks samaaegset vastuvõttu kaotavad koguse; hinda ja kaalutud keskmist ei uuendata | laoliikumiste pearaamat, kaalutud keskmine omahind |
| `DeliveryNoteEditor.handleScan`: AI loeb saatelehe ja read lähevad kinnitusse ilma tarnija artikli seoseta | AI oletus võib jõuda lattu | AI ainult soovitab; seos vajab inimese kinnitust (PRODUCT CORE S1/S2) |
| `AdminMenu`: kategooria ja toote kustutamine ühe klõpsuga, ilma kinnituse ja kasutuskontrollita | ajaloolised arved viitavad kustutatud tootele | arhiveerimine, ajalugu ei muutu |
| `AdminMenu`: laoseis on käsitsi rippmenüü (Laos/Vähe/Otsas) | ei vasta tegelikule laole | arvutatakse liikumistest |
| `OrderPanel`: märkuse ja kustutamise nupud on nähtavad ainult hiirega üle liikudes (`opacity-0 group-hover`) | puutetahvlil on need peaaegu leidmatud | kõik tegevused on nähtavad, puutesihtmärk vähemalt 44 px |
| `OrderPanel`: allahindlus % on vaba väli, õigusi ei kontrollita | iga kasutaja saab anda 100% allahindluse | allahindlus vajab õigust või juhataja PIN-i |
| Iga koputus salvestab kogu tellimuse (`saveOrderMutation` igal muudatusel) | kiirel koputamisel võivad salvestused üksteist üle kirjutada | serveri ridade API |

## AXAR-i kasutusmugavuse kaanon

Omaniku nõue „filigraanne, puhas, lihtne“ tähendab mõõdetavalt järgmist. Need on edasiste UX-auditite ja e2e-testide aktsepteerimiskriteeriumid.

1. Igal vaatel on üks põhitegevus, mis näitab summat või tulemust („Maksa 12,40 €“). Teised tegevused on teisejärgulised.
2. Sagedane töö võtab kassas kuni 2 koputust: toode arvele, makse kaardiga. Klikkide arv mõõdetakse e2e-testis.
3. Hover-only tegevusi ei ole. Puutesihtmärk on vähemalt 44 px.
4. Värv tähistab ainult olekut: otsas, vähe, hilinemine, viga. Aktsentvärv on ainult põhitegevusel.
5. Pärast iga tegevust on järgmine loogiline samm nähtav. Tühjad olekud ütlevad, mida teha.
6. Pöördumatu tegevus (kustutamine, tühistamine) vajab kinnitust või põhjust ja õigust. Arhiveerimine on eelistatud kustutamisele.
7. Kontor ehk juhtimiskeskus: sama tootekaart kõikjal, üks koht muutmiseks, muutus kehtib kõigis menüüdes ja müügikohtades.
8. Raha, laoseis ja õigused arvutatakse alati serveris. Kasutajaliides ainult kuvab.

## Mis edasi

- **Viil UX-1** (AXAR-is, mitte Base44-s): „Vähe“ märk tootenupul laoseisust ja käigupõhine „Valmis“ KDS-is. Testidena:
  - negatiivne test: käsitsi „vähe“ ei ole võimalik;
  - e2e-test: koputuste arv.
- **Kaanon** viiakse `docs/blueprint` UX-osasse, kui PRIME selle kinnitab.
- **Base44 LAB-is** saab kaanonit visuaalselt proovida (sünteetilised andmed). Tootesse läheb ainult AXAR-i koodina.
