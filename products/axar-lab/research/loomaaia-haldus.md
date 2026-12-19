# „Loomaaia Haldus“ (omaniku Base44 rakendus): mida AXAR-is rakendada

Omanik 19.12: „Loomaaia haldus on ka põnev asi, mida saaks rakendada.“

**Allikas.** Base44 rakendus `69d8ffab7a82caf2f5745b10`, omaniku enda konto.
- Loetud 19.12 ainult lugemisõigusega:
  - 12 olemi skeemi;
  - leheküljede loend;
  - `Kassa.jsx` (read 20–89);
  - `components/graafik/TanaVahetus.jsx`;
  - otsing tasu, ületundide, kinnituse ja ilma loogika järgi.
- Kirjeid (töötajad, summad) ei loetud. Midagi ei muudetud ja krediite ei kulunud.
- Müügipunktide nimed on omaniku äriandmed. Neid siin ei korrata: „10 müügipunkti ja keskladu“.

**Ulatus.** Kaardistus, mitte täielik analüüs. Rakendust ei käivitatud.

## Mis seal on
| Ala | Olemid / lehed | Sisu |
|---|---|---|
| Päeva kassa | `KassaKanne`, Kassa, Dashboard | Müügipunkti päevakäive (sularaha, kaart), klientide arv, foto, märkused. Ilm salvestatakse automaatselt (Base44 funktsioon `ilm`). |
| Graafik ja tööaeg | `GraafikKanne`, Graafik, `TanaVahetus` | Plaanitud vahetus müügipunktis. Töötaja vajutab „Alusta töö“ / „Lõpeta töö“. |
| Tunnid ja palk | `TunnidKanne`, `Tariif`, `PalgaMakse`, Tunnid, Palgad, Palgaleht | Tunnitasu, ületunnid päevanormist, juhataja kinnitus, kuu palgaleht, makstud-märge. |
| Taotlused | `Taotlus` | Puhkus, vaba päev, haigusleht; juhataja kinnitab või lükkab tagasi koos vastusega. |
| Ülesanded | `Ulesanne` | Määraja, täitja, tähtaeg, prioriteet, olek. |
| Sõnumid | `Sonum` | Kanalid: üldine, juhatajad, iga müügipunkt. |
| Ladu | `LaouToode`, `LaouKanne`, Ladu, Skanneeri | Laoseis müügipunkti kaupa; sisse, välja, inventuur; saatelehe skannimine AI-ga. |
| Finants | `Kulu`, Finansaruanne | Käive miinus palgakulu miinus kulud, müügipunkti ja kuu kaupa. |
| Rollid | `User.role`, `User.asukoht` | Admin, omanik, juhataja, töötaja; töötaja on seotud müügipunktiga. |

## Mida AXAR-il pole
- **AXAR-i koodis ei ole**:
  - tööajagraafikut ega tööaja registreerimist;
  - tunnilehte ega palgaeelset kinnitust;
  - puhkusetaotlusi, ülesandeid ega sõnumikanaleid;
  - ilmaandmeid.
- Kontrollitud otsinguga `axar_pos/*.py` failides: *schedule, timesheet, clock_in, payroll, weather* → 0 vastet.
- AXAR-is on töötajad, rollid, PIN ja kassaõigused (`Staff`, `StaffRole`, `StaffRegisterGrant`).
- Seega on see uus ala. See ei dubleeri ühtki olemasolevat moodulit.

## Mida rakendame (järjekorras väärtuse järgi)

1. **Graafik ja tööaeg kassas.**
   - Juhataja koostab müügipunkti graafiku kontoris.
   - Töötaja alustab ja lõpetab vahetuse kassas oma PIN-iga.
   - Kellaaja võtab server, mitte seade.
   - Öövahetus üle südaöö on üks vahetus.
2. **Tööjõukulu protsent reaalajas.**
   - Seda saab AXAR teha, aga Loomaaia Haldus mitte, sest müük on AXAR-is juba olemas.
   - Juhtimiskeskus näitab müügipunkti ja tunni kaupa müüki, tööjõukulu ja tööjõukulu protsenti.
3. **Tunnileht ja kinnitus.**
   - Juhataja kinnitab nädala.
   - Kinnitatud rida lukustub; parandus on uus kanne koos põhjusega, ajalugu ei muutu.
   - Väljund on eksport raamatupidamisse.
   - **AXAR ei arvuta netopalka ega makse.** Selleks on palgatarkvara või raamatupidaja.
4. **Taotlused** (puhkus, vaba päev, haigus):
   - kinnitatud taotlus näitab graafikus konflikti;
   - kinnitus ja tagasilükkamine vajavad õigust.
5. **Ülesanded ja müügipunkti teated.** Näiteks „Täna avame kell 10“ ja avamise või sulgemise kontrollnimekiri.
6. **Ilm ja külastajate arv päeva juurde.**
   - Need on prognoosi sisend.
   - Ilmateenus vajab võrguluba ja seda kasutatakse ainult serveris.
   - Prognoos soovitab, ei otsusta.

## Mida ei võta (koodist leitud)
| Leid | Mõju | AXAR |
|---|---|---|
| `TanaVahetus`: alguse ja lõpu kellaaeg võetakse seadme kellast (`format(new Date(),'HH:mm')`), ilma kuupäevata | vale seadmekell muudab tööaega; öövahetus üle südaöö ei arvutu; kellaaega saab muuta | serveri aeg ja täielik ajatempel |
| `Tunnid.jsx` read 71–73: tasu arvutatakse brauseris ujukomaarvudega (`toFixed`) | senditi vead; kasutaja saab summat muuta | serveris täisarvudes (sentides, minutites) |
| Ületund ainult päevanormi järgi (`Math.max(0, tunnid - normaaltunnid)`) | summeeritud tööaega ega öö- ja pühadetööd ei arvestata | reeglid seadistatavad; **seadusega vastavust peab kontrollima raamatupidaja või jurist, see pole tõendatud** |
| `kinnitatud` on ainult märge: kinnitatud kannet saab endiselt muuta | palgaalus võib pärast kinnitust muutuda | kinnitatud rida lukus; parandus on uus kanne |
| `KassaKanne`: päevakäive sisestatakse käsitsi | topelttöö ja vigade oht | AXAR-is tulevad summad Z-raportist automaatselt |
| `Skanneeri.jsx` rida 106: AI loeb saatelehe | AI oletus võib jõuda lattu | AI ainult soovitab; seos vajab inimese kinnitust (PRODUCT CORE S1/S2) |

## Kasutusmugavuse mustrid, mida võtame
- **Üks suur nupp vahetuse oleku järgi.** „Alusta töö“, siis „Lõpeta töö“, siis „Lõpetatud ✓“. Juures on plaanitud aeg ja tegelik aeg.
- **Vahetuse kaardi värv näitab olekut:** plaanis, käib või lõpetatud.
- **Müügipunkti filtrinupud** lehe ülaosas.
- **Rollipõhine avaleht.** Juhatajal on oma ülevaade, töötajal oma täna-vaade.

## Järgmine samm
- **ADR „AXAR TEAM“:**
  - andmemudel: graafik, vahetus, tööaja sündmus, tunnilehe kinnitus;
  - õigused;
  - serveri aeg.
- **Esimene viil:**
  - graafik kontoris;
  - vahetuse alustamine ja lõpetamine kassas PIN-iga;
  - tööjõukulu protsent juhtimiskeskuses.
- **Testid:**
  - negatiivne: kinnitatud kannet ei saa muuta;
  - öövahetus üle südaöö;
  - seadme kell ei mõjuta tööaega.
- Ilma andmed tulevad hiljem ja vajavad omaniku võrguluba.
