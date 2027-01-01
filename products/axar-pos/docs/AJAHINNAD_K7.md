# K7: ajahind (lõunahind, soodne tund, kampaania)

Seis: omanik kinnitas reeglid 30.12, ehitatud (migratsioon `0114`). Näide: päevasupp 5,90 €, tööpäeviti 11.00–14.00 hinnaga 4,90 €.

## Kes ja milleks

| Kes | Mida teeb | Sammud |
|---|---|---|
| Kassapidaja | müüb nagu alati | ühtegi lisavajutust: nupul on õige hind ja selle all „kuni 14.00“ |
| Juhataja kontoris | toode, hind, päevad, kellaajad, koht | üks vorm tootekaardil; tavahind kõrval, päevad eeltäidetud tööpäevadega |
| Teine inimene | kinnitab hinna | sama kinnitamine nagu igal hinnal |
| Raamatupidaja | käive ja käibemaks | rida on tootereal tegeliku hinnaga; käibemaks sellest hinnast |

## Otsus: ajahind on toote kinnitatud hind, millel on kellaaeg, mitte soodustus

Toote hinda leiab praegu üks koht (`catalog.resolve`): koha hind, muidu põhihind. Ajahind tuleb selle ette. Nii kasutavad kassa,
arve, komplekti jaotus, tagastus ja kontroll R14 sama vastust ning kassas midagi valida ei ole.
Kõrvale jäetud: automaatne protsent kassas. See annaks kahele samale hinnale kaks teed ja küsiks iga kord, kas soodustuse piir kehtib.

## Reeglid (omaniku kinnitus 30.12)

1. **Laua arve:** loeb hetk, mil toode arvele pandi. Kell 13.50 lisatud supp jääb 4,90 €, ka kui makstakse kell 15.00.
2. **Letimüük:** loeb maksmise hetk. Kui hind korvi täitmise ajal muutub, näitab kassa uut summat enne raha võtmist.
3. **Soodustus:** ajahinnaga reale teist soodustust ei tehta, ka mitte kogu arve oma. Sama reegel on komplektidel.
4. **Kattumine:** ühele tootele ei saa samas kohas samaks ajaks kahte ajahinda panna. Kontor keeldub ja nimetab olemasoleva.
5. **Kallim ajahind** (nt õhtune) on lubatud, aga kontor ütleb enne saatmist, et hind on tavahinnast kõrgem.
6. **Õigused:** juhataja seab oma koha ajahindu, kõigi kohtade omi ainult kogu ettevõtte juhataja või omanik (otsus 27.12).

## Tehnilised reeglid

- Ajavahemik on algus kaasa arvatud, lõpp mitte: 14.00 on juba tavahind. Üle südaöö (22.00–02.00) kuulub alguspäevale.
- Kell on ettevõtte ajavööndis, ka kellakeeramise ööl. Soovi korral algus- ja lõppkuupäev.
- Koha ajahind on enne kõigi kohtade ajahinda; mõlemad on enne tavahinda. Toode, mida kohas ei müüda, jääb müümata.
- Ühenduseta kassa arvutab oma kella järgi; keskus kontrollib müügi aja järgi ja lahknevus läheb ülevaatusele nagu praegu.
- Kassa vahetab hinnad täpsel ajal ise, ka siis, kui lehte ei uuendata.

## Testid

- 10.59 5,90 €; 11.00 4,90 €; 13.59 4,90 €; 14.00 5,90 €; laupäeval 5,90 €; üle südaöö; mõlemad kellakeeramise ööd.
- Laua arve üle piiri mõlemas suunas; sama toode kahe hinnaga ühel arvel; jagamine, liitmine, tagastus.
- Korv üle piiri: vana summa ei lähe makseks; kaks kassat korraga; ühenduseta müük enne ja pärast piiri.
- Kaks kohta eri ajahindadega; võõra koha juhataja saab keeldumise; kattuv aeg, neli silma, topeltvajutus.
- Komplekt, mille osa on ajahinnaga: komplekt ei ole kunagi kallim kui osad sel hetkel eraldi.
- R14 leiab müügi, mille hind sel hetkel ei kehtinud. Telefon, tahvel ja sülearvuti.

## Ei kuulu siia

Sooduskoodid, kliendikaart, „kaks ühe hinnaga“, laojäägi järgi muutuv hind.

## Kuidas see töötab

- **Kontor:** tootekaart, osa „Hinnad“, „Lisa ajahind“. Päevad E–R ja kell 11.00–14.00 on eeltäidetud; kirjutada on vaja ainult hind.
  Teine inimene kinnitab samas või toodete nimekirja kohal. „Muuda“ teeb uue ettepaneku, vana kehtib kuni kinnitamiseni.
- **Kassa:** nupul „4,90 € kuni 14.00“, real „ajahind“. Kui hind muutub, ütleb kassa uue summa enne maksmist. Vana summaga
  makset server vastu ei võta ja midagi ei salvestata.
- **Märkuse muutmine:** varem tellitud ühiku hind ei muutu, kui talle hiljem märkus lisatakse.
- **Osaliselt makstud letiarve** jääb hindade juurde, millega maksmist alustati.
- **Sama toode kahe hinnaga** on arvel kahel real ja ridu kokku ei liideta.
- **Ühenduseta kassa**, mis ei ole ajahinna lõpetamisest veel kuulnud, tohib vana hinda kasutada sama kaua kui muu hinna korral;
  hilisem müük jääb ülevaatusele.
