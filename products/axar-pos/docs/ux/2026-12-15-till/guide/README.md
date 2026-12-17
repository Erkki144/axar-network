# Kassa juhend („? Juhend“) — #32, omanik 17.12

Uus kassapidaja vajutab päises „? Juhend“ ja valib tegevuse. Juhend näitab kollase rõnga ja noolega nuppu, mida
järgmiseks vajutada. Ise ei vajuta ta midagi ega saada serverisse ühtegi päringut. Idee pärineb Freefalli
„Guide“-režiimist, kuid AXAR teeb sama ilma tehisaruta, ette kirjutatud sammudega.

| Juhend | Sammud | Millal on valikus |
|---|---|---|
| Sularahamüük | Ava kassa → Kiirmüük → toode → Sularaha → saadud summa → Järgmine klient | kassa vaade |
| Kaardimakse | Ava kassa → Kiirmüük → toode → Kaart → Saada terminali → Järgmine klient | kassa vaade |
| Tagastus | Vahetus → Tagasta… → kogus, põhjus, Kinnita tagastus → Valmis | alati |
| Lukusta kassa | Lukusta | ainult serverirežiimis (PIN-iga kassa) |

Reeglid:
- **Juhend liigub edasi kassa oleku järgi, mitte kliki järgi.** Näiteks: korvis on toode, dialoog avanes, tšekk
  on ekraanil. Tehtud samm jäetakse vahele: kui kassa on juba avatud, algab juhend tootest.
- **Kui kassapidaja läheb teist teed** (näiteks sulgeb dialoogi), naaseb juhend varaseima tegemata sammu juurde.
- **Escape:** kui dialoog on avatud, sulgeb Escape dialoogi nagu varem. Kui dialoogi pole, sulgeb Escape
  juhendi ja fookus läheb tagasi nupule „? Juhend“.
- **Paneel ei kata kunagi nuppu, millele juhend osutab.** Dialoogi ajal kinnitub paneel kitsa ribana
  dialoogi kohale.
- Telefonis (≤ 640 px) on päises ainult „?“ (48×48 px, nimi „Juhend…“ ekraanilugejale), sest „? Juhend“ ei mahtunud CI-s „Ava kassa“ kõrvale (paremserv 400 > 390 px, `test_ergonomics`).
- Kõik juhendi nupud on vähemalt 48×48 px ja tekst vastab WCAG AA kontrastinõudele. `prefers-reduced-motion`
  korral nool ei liigu.

## Juhendi nupu peitmine seadme kaupa (omanik 17.12)

Juhendi menüüs on linnuke **„Ära näita juhendi nuppu selles seadmes“**. Pärast linnukest kaob „? Juhend“ selle
kassa päisest. **Vahetus** vaates on linnuke **„Näita juhendi nuppu („? Juhend“) selles seadmes“**, millega nupu saab
tagasi (või uuesti peita). Valik jääb ainult sellesse brauserisse (`localStorage`, võti `axar.guide.hidden`):
teised kassad seda ei näe ja serverisse ei lähe midagi. Kui brauseri salvestus on keelatud, kehtib valik kuni
lehe uuesti laadimiseni.

| | |
|---|---|
| ![nupp peidetud](till-5-hidden.png) | ![Vahetus linnuke](till-6-vahetus-toggle.png) |

Pildid (1024×768 kassa ja 390×844 telefon):

| | |
|---|---|
| ![menüü](till-1-menu.png) | ![ava kassa](till-2-open-till.png) |
| ![Sularaha](till-3-pay.png) | ![summa, dialoog](till-4-tender.png) |
| ![telefon menüü](phone-1-menu.png) | ![telefon toode](phone-2-open-till.png) |

Testid: `tests_e2e/test_till_guide_ui.py`
- Sularahamüük kassal: juhend üksi 1,5 s → 0 kirjutavat päringut, kassa jääb suletuks. Escape dialoogis →
  dialoog sulgub ja juhend läheb tagasi sammule „Sularaha“. Lõpus on 1 müük 2,50 € ja kassas oodatud 52,50 €.
- Tagastus telefonis: juhend käib läbi Vahetus → Tagasta… → Kinnita → Valmis. Kohv tagastatakse 1 tk ja
  kassas on oodatud 55,00 − 2,50 = 52,50 €.
- Peitmine: linnuke → nupp kaob, püsib ka pärast lehe uuesti laadimist, teises brauseris (teine kassa) on nupp alles,
  Vahetus vaate linnuke toob nupu tagasi, ka pärast uuesti laadimist; 0 kirjutavat päringut.
- Kontrast ja puutealad 1024×768 ja 390×844 juures, nii menüüs kui ka sammul. Paneel ei kata rõngast.
- „Sularaha“ nupp on telefonis (390×844) ja portreetahvlil (768×1024) nähtav ja vajutatav: nupu keskpunktis
  on nupp ise, mitte alumine menüüriba, ostukorvi riba ega juhendi paneel.

Leitud ja parandatud arenduse käigus: esimene versioon kerimisega `block: 'nearest'` jättis telefonis
„Sularaha“ nupu alumise menüüriba alla. Rõngas osutas nupule, mida polnud näha. Nüüd keritakse
sihtnupp ekraani keskele ja test kontrollib `elementFromPoint`-iga, et nupp on päriselt pealmine.

Mutatsioonid (iga muudatus pidi testi kukutama):

| | Muudatus | Tulemus |
|---|---|---|
| G1 | juhend vajutab sihtnuppu ise | tapetud |
| G2 | tagasiminek puudub | tapetud |
| G3 | Escape sulgeb juhendi ka dialoogi ajal | tapetud |
| G4 | rõngas on eelmise sammu nupul | tapetud |
| G5 | paneel ei liigu sihtnupu eest ära | tapetud |
| G6 | juhendi nupud on 40 px | tapetud |
| G7 | samme jäetakse vahele oleku kontrollita | tapetud |
| G8 | kerimine `nearest` (nupp jääb alumise riba alla) | tapetud |
| H1 | peitmist ei salvestata | tapetud |
| H2 | käivitusel ei loeta salvestatud valikut | tapetud |
| H3 | Vahetus vaatest ei saa nuppu tagasi | tapetud |
| H4 | peitmine saadab päringu serverisse | tapetud |
