# Odoo × AXAR: arendusotsus ja kataloogi eelkontroll

## Otsus

**CompuCashist töövoo selgus, Odoo Inventory'st laoreeglid, AXARis meie enda POS ja laokanded.** Ära tee Odoost POS-i reaalajas sõltuvust ega ühenda ühtki laosaldot kahes suunas. Kui ettevõttel on Odoo juba kasutusel, alusta valikulise liidesega AXAR CONNECTi kaudu (#8); esimene suund on kinnitatud tooteidentiteetide kaardistus, mitte saldo import. Ilma juba kasutatava Odoota pole vaja osta ega paigaldada ERP-d üksnes inspiratsiooni pärast.

| Allikas | Mida rakendada | Kus |
|---|---|---|
| Odoo kahe etapiga vastuvõtt ja ladudevaheline taastäitmine | Lähtevaru, teel kogus ja tegelik vastuvõtt on eraldi; 40 saadetud ja 38 vastu võetud ei ole suletud ülekanne | AXAR #14 / #27 |
| Odoo partiid, FEFO ja tsükliline loendus | Kui partiid on usaldusväärselt jälgitavad, soovita esmalt aeguv kaup; loe kiirelt riknevat või kallist kaupa sagedamini. FEFO on füüsilise väljastuse järjekord, mitte finants-omahinna meetod; AXARi kinnitatud liikuv kaalutud keskmine säilib | AXAR #14 |
| Odoo tootmisretseptid ja partiid | Tootmise tegelik saagis/kaod, valmistoodangu hilisem müük vähendab valmistoodet; sama toorainet ei kulutata kaks korda | AXAR #14 |
| Odoo restoranikassa | Saaliplaan ja töövood on võrdlusmaterjal; AXARi PIN, offline, kohalikud maksed ja Amici/Zoo eri teekonnad jäävad iseseisvaks | AXAR ONE #81 / #60 |
| OCA lisad | Paigaldatavad Odoo süsteemi, mitte otse AXARi; vaata näiteks OCA stock-logistics-workflow sobiva versiooni mooduleid ja nende manifeste | Valikuline Odoo pool, eraldi sobivuskontroll |
| Eesti lokaliseerimine | Odoo lähtekoodis on `l10n_ee`; sellest üksi ei piisa tootmisvalmiduse kinnitamiseks. Käibemaks, deebet/kreedit, sendid, tagastused, Eesti deklaratsioonid ja e-arved kontrollida eraldi raamatupidajaga | AXAR CONNECT #8 |

**Kood/litsents.** Avalik [odoo/odoo](https://github.com/odoo/odoo) sisaldab [stock](https://github.com/odoo/odoo/tree/19.0/addons/stock), [mrp](https://github.com/odoo/odoo/tree/19.0/addons/mrp), [point_of_sale](https://github.com/odoo/odoo/tree/19.0/addons/point_of_sale) ja [l10n_ee](https://github.com/odoo/odoo/blob/19.0/addons/l10n_ee/__manifest__.py). Community põhilitsents on LGPL-3; kontrolli konkreetse mooduli manifesti, Enterprise'i tingimused on eraldi. OCA moodulite litsentsi ja versiooni vaata moodulipõhiselt. Need moodulid sõltuvad Odoo raamistikust, mudelitest ja õigustest. See PR ei kopeeri ega kasuta Odoo/OCA koodi käitusajal.

## Esimene katse: kõrvuta, ära impordi

Offline skript kontrollib kohalikke JSON-andmeid ühe AXARi ettevõtte ja ühe Odoo andmebaasi/ettevõtte kohta. Käivita ainult sinu loal eksporditud toodete loenditega. Arvesta Odoo **tootevarianti** `product.product`, mitte ainult mallikirjet `product.template`. Võrdleme täpset sisemist tootekoodi/SKU-d ja triipkoodi. Triipkood on tekst (sh algusnullid). AXARi detailvaates on `barcodes` massiiv. Sobivad seosed lähevad endiselt inimesele kinnitamiseks; duplikaadid, vastuolud, puuduvad ID-tunnused ning passiivsed tooted kuvatakse eraldi. Skript ei ava võrku, ei kirjuta toodet, saldot, hinda, retsepti ega raamatupidamiskannet. Ei ole täielik Odoo adapter.

Näidis `odoo.json`:
```json
[{"id":21,"default_code":"WATER","barcode":"0012","active":true}]
```
Näidis `axar.json`:
```json
[{"id":5,"sku":"WATER","barcodes":["0012"],"active":true}]
```
```sh
cd tools/odoo
python3 odoo_catalog_preflight.py odoo.json axar.json
python3 -m unittest -v
```

Hiljem: kirjuta kinnitatud ID seos koos Odoo instantsi ja ettevõttega; kontrolli ühikuid ja pakendi teisendust (nt kast 24 tk), KM-liike ja tootevariatsioone eraldi enne kirjutamise lubamist. Kasuta ainult lubatud Odoo ettevõtte testandmebaasi ja vähimate õigustega kasutajat, tee esmalt lugemisproov. Odoo 19 JSON-2 jaoks kontrolli kasutadaoleva instantsi `/doc`, teenusepaketti ja õiguseid. Odoo ametlik dokumentatsioon piirab majutatud välis-API kasutust Custom-paketiga; ise majutatud instantsi versiooni ja võimalusi kontrollida eraldi, mitte lubada tasuta ühendust. Iga JSON-2 kutse on eraldi tehing: AXARi kinnitatud sündmus → püsiv väljuvate sündmuste järjekord → sama sündmuse võtmega duplikaaditõke vastuvõtjal → vastuvõtukinnitus → kooskõla. Otse andmebaasitabelitesse kirjutamist ei tehta. Odoo maasolek ei tohi AXARi kassamüüki peatada.

Enne rahalist või laoseisu mõjutavat liidest: kinnita omaniku otsusega andmete autoriteet igas suunas; testid ühes ettevõttes, 10–20 sünteetilist toodet, sh kattuvad koodid ja pakendiühikud, null summade või saldode kirjutamist. Seejärel proovikeskkonnas üks müük ja tagastus, katkestus ja kordussaatmine. Võrdle summasid sentides ja välista topeltarvestus. Ära anna luba makseteks, tootmisesse juurutamiseks või paketi ostuks.

Viited: [Odoo ladudevaheline taastäitmine](https://www.odoo.com/documentation/19.0/applications/inventory_and_mrp/inventory/warehouses_storage/replenishment/resupply_warehouses.html), [kahe sammuga vastuvõtt](https://www.odoo.com/documentation/19.0/applications/inventory_and_mrp/inventory/shipping_receiving/daily_operations/receipts_delivery_two_steps.html), [FEFO](https://www.odoo.com/documentation/19.0/applications/inventory_and_mrp/inventory/shipping_receiving/removal_strategies/fefo.html), [tsüklilised loendused](https://www.odoo.com/documentation/19.0/applications/inventory_and_mrp/inventory/warehouses_storage/inventory_management/cycle_counts.html), [toote mudel](https://github.com/odoo/odoo/blob/19.0/addons/product/models/product_product.py), [Odoo litsentsid](https://www.odoo.com/documentation/19.0/legal/licenses.html), [OCA workflow](https://github.com/OCA/stock-logistics-workflow), [JSON-2](https://www.odoo.com/documentation/19.0/developer/reference/external_api.html).
