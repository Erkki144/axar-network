# Raamatupidaja kuu

Kontor → Müük ja finantsid → **Raamatupidaja kuu**. Avaneb eelmise kuuga. Ainult lugemiseks; näevad omanik ja kogu ettevõtte juhataja, mitte ühe koha juhataja ega kassa.

Vaade annab alusandmed. Deklaratsiooni koostab ja kontrollib raamatupidaja.

| Osa | Mida arvestab |
|---|---|
| Enne kuu lõpetamist | kinnitamata ostudokumendid, arveta saatelehed, sulgemata vahetused, lõpetamata päevad (Z), kassa kirjed, mis ootavad ülevaatust, kassad, mis ei ole pärast kuu lõppu ühendust võtnud (nende müügid võivad puududa). Iga rida viib kohta, kus see lahendatakse. |
| Müük määrade kaupa | sama arvutus mis müügiaruandes: tšekile trükitud määr, tagastus oma päeval maha |
| Laoostud määrade kaupa | kinnitatud kaubaarved **arve kuupäeva** järgi, nii nagu paber nõudis; tarnija kreeditarve oma kuupäeval miinusega |
| Failid | ostuarved (rida iga arve ja määra kohta), müügiarved, müügi käibemaks |

Kui mõni kassa ei ole pärast perioodi lõppu ühendust võtnud, on müügiarvete ja müügi käibemaksu faili nime lõpus `-poolik`. Read ja veerud on samad. Kui kassa on ühendust võtnud, laadi fail uuesti: siis tuleb see ilma märketa. Ostuarvete faili see ei puuduta.

## Mida programm ei tea ja ütleb välja

- **Transpordil** ei ole arvel määra kirjas. Summa seisab real „Määr teadmata" ega ole üheski käibemaksu summas.
- **Kreeditarve kaubale, mis osteti kahe määraga,** jääb samuti teadmata määraga. Määra ei oletata.
- Ostu käibemaks on arvutatud ridadest. Paberil võib ümardus erineda mõne sendi võrra.
- Rendi, elektri ja muid mittekauba arveid siin ei ole.
- Mitte tagasi saadav käibemaks on eraldi ega ole ostude käibemaksu sees.
