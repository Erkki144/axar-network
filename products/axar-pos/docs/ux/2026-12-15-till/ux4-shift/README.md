# UX-4a: kassapidaja vahetus otsast lõpuni (UX-värav, samm 3a)

Omaniku nõue 15.12 (#60): rollipõhine töövoog PIN → kassa automaattuvastus → müük → kombineeritud makse →
tagastus → vahetuse sulgemine. Mõõdetud vajutused, aeg, eksimiskohad ja taastumine.

**Kuidas mõõdeti:** päris rakendus (uvicorn, SQLite), päris serveri identiteet (seade registreeritud, PIN-iga
sisselogimine, teise juhi PIN tagastusel), Chromium, 1024×768. Test:
`tests_e2e/test_shift_workflow_ui.py`. Iga inimese tegevus käib läbi `Op`-klassi, mis loeb **puudutusi**
(nupuvajutused) ja **klahve** (sisestatud märgid). Igal sammul on eelarve; kui muudatus lisab puudutuse,
kukub test. `AXAR_UX_REPORT=fail.json` salvestab mõõdu, `AXAR_SHOT_DIR=kaust` pildid.

Aeg (ms) on automaadi aeg serveri vastustega, mitte inimese aeg. Inimese ergonoomikat see lõplikult ei tõenda,
selleks on vaja päris kasutaja proovi.

## Mõõt (1024×768)

| Samm | Puudutusi | Klahve | Eelarve | Märkus |
|---|---|---|---|---|
| Vale PIN (eksimus 1) | 5 | 0 | – | „Vale PIN.“, kohe uus katse |
| PIN-iga sisse | 5 | 0 | 5 / 0 | kassat ei valita, see tuleb seadmest |
| Ava kassa | 2 | 0 | 2 / 0 | vahetusraha 50,00 eeltäidetud |
| 3 toodet korvi | 3 | 0 | 3 / 0 | |
| **Kombineeritud makse** 5,00 sularahas + 2,95 kaardiga | 3 | 1 | 3 / 1 | „Jaga arve“, summa „5“, „Võta sularaha“; jäägi jaoks on kaart ja summa juba valitud |
| Järgmine klient | 1 | 0 | 1 / 0 | |
| Sularahamüük, täpne summa | 4 | 0 | 4 / 0 | toode, Maksa (täpne summa eeltäidetud), Kinnita, Järgmine klient |
| Tagastus (1 rida, teise juhi PIN) | 4 | 13 | 4 / 13 | põhjus 9 märki + PIN 4 |
| Sulgemine, vale loetud summa (eksimus 4) | 3 | 5 | 3 / 5 | vahe näidatakse enne salvestamist, küsitakse juhi PIN-i |
| **Parandus ja sulgemine** | **5 → 3** | 5 | 3 / 5 | vt F3 |

Kogu vahetus (sisselogimisest sulgemiseni, koos ühe eksimusega sulgemisel): **35 → 33 puudutust**, 24 klahvi.

Eksimused ja taastumine, mida test läbib:
1. Vale PIN → veateade, õige PIN töötab.
2. **Topeltpuudutus** „Võta sularaha“ nupul → üks makse (serverisse läks täpselt 2 makset: sularaha ja kaart).
3. Tagastus ilma teise juhi PIN-ita → „Kinnita tagastus“ on keelatud.
4. Vale loetud summa (+10 €) → vahe ja juhi PIN-i nõue näidatakse enne salvestamist; parandus ühe puudutusega.

Raamatupidamise kontroll omaniku kontorisessiooniga (mitte kassa sessiooniga): müük 2 tšekki 10,45 €,
sularaha laekus 7,50 €, tagastus 2,50 € sularahas, neto 7,95 € / sularaha 5,00 €; vahetus suletud, oodatud =
loetud = 55,00 €, vahe 0.

## Leiud

| # | P | Leid | Seis |
|---|---|---|---|
| F1 | **P1** | **Kombineeritud maksega (sularaha + kaart) müüki ei saa kassas tagastada.** Server lubab tagastada ainult sularahamüüki (`services.py`: „only cash sales can be refunded in cash; card/transfer refunds are a later slice“). Kassa ütleb seda enne PIN-i sisestamist („Tagastus kassast pole võimalik (kaart/ülekanne)“), seega asjatut tööd pole, aga tagastust ei saa teha. | **Omaniku otsus vajalik**, vt allpool. Test kinnitab praeguse aususe (nuppu pole, selgitus on) |
| F2 | P1 | Pärast tagastust näitas vahetuse vaade taustal „Sularaha kassas (oodatud) 57,50 €“, ülariba aga 55,00 €, kui dialoog suleti ×-i või Esc-iga („Valmis“ asemel). Kaks erinevat oodatud summat samal ekraanil. | **Parandatud**: vaade uueneb kohe pärast tagastust. Vana koodiga test kukub (57,50 ≠ 55,00) |
| F3 | P2 | Sulgemisel vale summa sisestamise järel polnud teel tagasi: tuli dialoog sulgeda, avada „Kassa“ menüü, „Sulge vahetus“ ja summa uuesti sisestada (5 puudutust). | **Parandatud**: „← Paranda loetud summat“ viib ühe puudutusega tagasi, sisestatud summa säilib ja on valitud (3 puudutust). Vana koodiga test kukub eelarvel (5 > 3) |

### F1: mida omanik peab otsustama

Kombineeritud makse tagastamiseks on vaja ärireeglit. Pakutud vaikimisi reegel (ei ole tehtud):

- raha läheb tagasi **sama makseviisiga ja samas järjekorras tagurpidi**: kõigepealt kaardiosa (terminali
  tagastus, simuleeritud), siis sularahaosa, kumbki mitte üle algselt makstu;
- käibemaks ja ümardus nagu praegu (pro rata, kumulatiivne);
- kaardi tagastus nõuab terminali vastust nagu müügil (teadmata olek → „Küsi terminalist“, topelttagastust ei teki).

See muudab raha liikumist, seega teen selle alles pärast omaniku kinnitust ja eraldi PR-is.

## Pildid (pärast)

- [Jäägi maksmine: kaart ja summa eelvalitud](shift-2-split-rest.png)
- [Tagastus teise juhi PIN-iga](shift-4-refund.png)
- [Vale loetud summa: vahe, juhi PIN, „Paranda loetud summat“](shift-5-variance.png)
- [Vahetus suletud, vahe 0](shift-5-closed.png)

Mõõdud: [enne](measure-before.json), [pärast](measure-after.json).

## Tegemata selles lõigus

- 1280×800, 1920×1080 ja mobiil (sama töövoog, mõõtmata). Paigutust kontrollivad UX-1…UX-3 testid.
- Köök, ladu, kontori seadistus ja aruanded (plaani järgmised sammud).
- Päris seadmed, printer, makseterminal ja inimese proov.
