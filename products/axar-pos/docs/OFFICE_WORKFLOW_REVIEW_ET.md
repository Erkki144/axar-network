# AXAR OFFICE: CompuCash5 võrdlus ja tööjärjekord

## Vaatluse piirid

[Ektaco avalikud CompuCash5 juhendid](https://ektaco.ee/helpcenter/compucash5/) olid moodulite ja töövoogude põhiallikas. Sisselogitud vaatluses kontrolliti, kuidas nähtavad moodulid on jaotatud. Nähtav kassanuppude vaade oli märgisega **CC4000**; see ei tõenda CC5 puutekassa paneeliredaktori ülesehitust. Vaadeldud kontot ei muudetud. Konto andmeid, organisatsiooni, hindu ega ekraanipilte ei avaldata. Juhendid näitavad kasutusloogikat, mitte mõõdetud ärilist mõju ega Ektaco sisemist arendusprotsessi.

## Kontori kaart ja otsused AXARile

| Valdkond | Mida avalikud juhendid kirjeldavad | AXAR: olemas ja järgmine samm |
|---|---|---|
| Müügikoha käivitamine | [Kuus sammu](https://ektaco.ee/helpcenter/compucash5/uldine-compucash-5/6-sammu-alustamiseks-cc5/): rühmad → komponendid/retsept → ostud/omahind → hinnad → kiirnupud → kasutajad/õigused; lisaks seadistatakse seadmed. | Seadme sidumine ja PIN on olemas. Tühjast paigaldusest iseteeninduslik seadistusviisard on mustand [#89](https://github.com/Erkki144/axar-network/pull/89), koha/kassa loomise järgmine töö [#27](https://github.com/Erkki144/axar-network/issues/27). Üks kontrollnimekiri, mis näitab esimese testmüügi takistust. |
| Toode ja hind | [Tootekaart](https://ektaco.ee/helpcenter/compucash5/tootehaldus/tooted/) koondab muu hulgas retsepti ja laoinfo. [Hinnakirjad](https://ektaco.ee/helpcenter/compucash5/muuk/hinnakirjad/) seovad hinna müügikoha ja ajaga. | AXARis toode, müügikohapõhine hind, hinnamuudatuse ajaloo säilimine ja teise inimese kinnitus olemas. Selle muudatuse eelvaade näitab tegelikult kehtivat hinda, mitte ootel mustandit. |
| Kassa, menüü ja lisandid | [CC5 paneelid](https://ektaco.ee/helpcenter/compucash5/tootehaldus/kassa-nupud/) eristavad toote-, alam- ja tegevuspaneele. [Lisandid ja erisoovid](https://ektaco.ee/helpcenter/compucash5/tootehaldus/lisandid-erisoovid/) on eraldi. | Kassa tootevalik ja reamärkus olemas; hinnastatud ning retsepti mõjutav lisand ei ole vaba tekst. [#81](https://github.com/Erkki144/axar-network/issues/81) paneeli eelvaade täpsel seadmel; [#40](https://github.com/Erkki144/axar-network/issues/40) ühe menüüversiooni kinnitatud avaldamine kassas, TV-s ja QR-is. Sidumata lisand ei rakendu vaikimisi kõigile. |
| Köök ja väljastus | [KDS ja printerite seadistus](https://ektaco.ee/helpcenter/compucash5/seaded/kds-ja-koogiprinterid/) on eraldi seadme- ja jaamatöö. | AXARis köögi/baari suunamine ning letitellimuse number; veel vaja püsivat üleandmist pärast makset, jaamade eraldi valmisolekut ning „valmis” ja „väljastatud” eristust. |
| Füüsiline ladu | [Ladu–Toode](https://ektaco.ee/helpcenter/compucash5/laohaldus/ladu-toode/) seob allika müügikoha ja tootega ning kirjeldab vaikelao kasutust. Eraldi ost, liikumine, mahakandmine, tootmine ja inventuur. | AXARis ostud, retseptid, kulukanded ja vaikimisi ladu. [#69](https://github.com/Erkki144/axar-network/issues/69) toote/retsepti laoallikas ning [#14](https://github.com/Erkki144/axar-network/issues/14) liikumine/inventuur. Näita muutuse mõju enne kinnitamist; ära suuna vaikides teise lattu. |
| Rollid ja vahetus | [Õiguste grupid](https://ektaco.ee/helpcenter/compucash5/personal/oiguste-grupid/) eraldavad kassa- ja kontoriõigused; [vahetuste aruanne](https://ektaco.ee/helpcenter/compucash5/muuk/vahetuste-aruanne/) aitab lahus vaadata tegijat ja rahasahtlit. | PIN tuvastab tegija; seade määrab kassa. Vahetuse ja Z-aruande põhi on olemas; võrdle oodatud ja loetud summat ning näita erinevuse algtehingut. |
| Raamatupidamine | [Merit Aktiva juhend](https://ektaco.ee/helpcenter/compucash5/liidesed/merit-aktiva/) kirjeldab ostu- ja müügiarvete eksporti. | AXARi järjekord ja eelnõu [#8](https://github.com/Erkki144/axar-network/pull/8) ei tõenda vastuvõttu. Erista ootel, saadetud, kinnitatud, tõrge; kordus ei tee topeltkannet. |

## Esimene viil: müügivalmiduse eelvaade

OFFICE → Tooted ja hinnad → tootekaart → **Müügivalmiduse eelvaade**. Kasutaja valib nähtava müügikoha. Vaade näitab salvestatud seadistuse põhjal hetkel kehtivat hinda ja allikat, kassanähtavust ning eraldi „otsas” olekut, valmistusjaama, aktiivseid kassasid, laoartikli/retsepti olemasolu ja müügikoha vaikimisi ladu. Eristatakse hinnakirja otsust „ei müüda”, kinnitatud hinna puudumist ja vaba summat; „laokannet ei tehta” pole sama mis „vaikimisi ladu puudub”.

See on lugemisvaade, mitte „Avalda” ega piloodivalmiduse luba. Kataloogis nähtav ei tähenda, et tootel on füüsilise kassa paneelil nupp. Aktiivne kassa ei tõenda seadme ühendust. Retsepti olemasolu ei tõenda koostisosade jääki. Vaade ei muuda hindu ega tee müügi- või laokannet.

## Mis järjekorras edasi

1. **Tihe vahetus peab jääma terveks (#60, #29).** Makse järel brauseri sulgumine ei tohi teha teist müüki ega jätta esimest köögita. Säilita märkus sünkroonis, kinnita iga jaam eraldi, näita väljastust. Mõõda tellimise algus, makse, jaama kinnitus, valmis ja väljastus eraldi.
2. **Laoallikas (#69) ning päris lisand.** Sama kassa müüb joogi baarilaost ja toidu köögilaost. Kontrolli nii raha kui kogust, versiooni ja sama sündmuse kordust.
3. **Paneeli ja menüü avaldamine (#81 / #40).** Juhataja näeb enne avaldamist kassaseadme eelvaadet ning pärast avaldamist kassa, QR-i ja TV vastuvõtustaatust. Ühe koha „otsas” ei peata teisi. Vana tšeki nimi ja hind jäävad samaks.
4. **Ühe koha katse (#60 / #44).** Seadista koht, roll, kassa, hind ja toode ning läbi PIN → müük → köök → tagastus → sulgemine → prooviekspordi kinnitus. Võrdle vaikset aega ja tipptundi, tegelikku rahasahtlit ja laokandeid. Riistvara ning tootmiskasutus on eraldi otsus. Käibe- ja ajavõitu saab väita alles pärast algtaseme ja piloodi mõõtmist.

Täiendavad töötajate kogemused ja rahvusvaheline võrdlus on [#60 märkuses](https://github.com/Erkki144/axar-network/issues/60#issuecomment-7493768295).
