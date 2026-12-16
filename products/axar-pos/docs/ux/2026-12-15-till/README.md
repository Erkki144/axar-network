# UX / ergonoomika kvaliteedivärav: kassa müügivaade (1. vaade)

Alus: omaniku nõue #60 (15.12.2026). Mõõdetud **päris rakendusest**: uvicorn, demoandmed, Chromium 158, `device_scale_factor` 1. Vaade: **Kiirmüük** (`/one/`), kassa avatud, ostukorvis 2 või 5 toodet.
Mõõdetud on `main` @ `ceec2df`. Kordamiseks (kaustast `products/axar-pos`):

```
python docs/ux/2026-12-15-till/measure_till.py <väljundkaust>
python docs/ux/2026-12-15-till/pay_buttons.py <väljundkaust> "Kohv,Päevasupp,Latte,Tee,Võileib"
```

Kitsendused:
- Demo-identiteet (ilma PIN-ita). PIN → kassa samm on eraldi vaade, mis tuleb järgmisena.
- Kontrast on arvutatud teksti arvutatud värvist ja lähimast läbipaistmatust taustast. See ei asenda inimese kontrolli.
- Automaattest ei tõenda ergonoomikat lõplikult. Vaja on päris kasutaja proovi.

## Tulemused

| # | Prioriteet | Leid | Kordusjuhis ja mõõt |
|---|---|---|---|
| T1 | **P0** | **Kogu leht kerib ühe tükina** (kassa ei ole kinnise kõrgusega rakenduskest). 1280×800 ekraanil on kahe tootega korvi puhul nupud **Sularaha/Kaart allpool nähtavat ala** (ülaserv 778 px, ekraani kõrgus 800). 1024×768 ekraanil **hüppab leht esimese toote puudutusel 198 px üles**: koha nimi, „Ava kassa“, serveri olek ja tellimuse pealkiri kaovad vaatest. 5 tootega 1280×800 ekraanil on „Jaga arve“ poolik. | Ava `/one/` → ava kassa → puuduta „Kohv“, „Päevasupp“. `pay_buttons.py`: `1280x800 scrollY=0 Sularaha top=778 inView=false`; `1024x768 scrollY=198`. Pildid `till-1280x800-4-open-basket.png`, `till-1024x768-4-open-basket.png` |
| T2 | P1 | Puuteala alla 48 px kõigis suurustes: **„Ava kassa“ 44 px**, otsing 46 px, „Märgi otsas“ 46 px | `measure.json` → `small_targets` |
| T3 | P1 | **Kontrast alla WCAG AA (4,5 : 1)**, kokku ~30 tekstielementi. Hinnad tootekaardil 3,4 : 1 (12 px), kategooriad 3,76 : 1, rea ühikuhind **2,9 : 1 (10 px)**, summade sildid 3,59 : 1, „Kassa 1“ 3,11 : 1, jaluse märkused **2,27–2,47 : 1 (10 px)**. Kassas on 10–12 px kiri ka liiga väike. | `measure.json` → `low_contrast` |
| T4 | P2 (OK) | Horisontaalset kerimist pole üheski suuruses; nimeta nuppe pole (0) | `measure.json` |
| T5 | P2 (OK) | Mobiilis (390×844) on kleepuv „Maksa →“ alati nähtaval (ülaserv 708 px); täismaksenupud on 1940 px juures | `pay_buttons.py` |

| Suurus | Juhtelemente | < 48 px | Kontrastiviga | Lehe kõrgus / ekraan |
|---|---|---|---|---|
| 1024×768 | 34 | 3 | 30 | 966 / 768 |
| 1280×800 | 34 | 3 | 30 | 966 / 800 |
| 1920×1080 | 34 | 3 | 31 | 1081 / 1080 |
| 390×844 | 36 | 3 | 30 | 2276 / 844 |

## Auditi plaan (järjekord)

1. **Kassa müük (see dokument)** → UX-1 PR: kinnise kõrgusega kest. Menüü ja ostukorv kerivad eraldi, makseplokk on alati nähtaval. Regressioonitest: Playwright kontrollib 1024×768, 1280×800, 1366×768 ja 1920×1080 suuruses, et `#pay-button`/`#card-button` on nähtaval ja `scrollY == 0` pärast 1, 5 ja 12 toodet. Lisaks pildid enne ja pärast samal SHA-l.
2. UX-2: puutealad ≥ 48 px ja kontrasti värvitokenid (ühes kohas `styles.css`-is). Test: `measure.json` lävendid.
3. Töövood koos vajutuste arvu, aja, eksimiskohtade ja taastumisega:
   - PIN → kassa automaatne tuvastus → müük → kombineeritud makse → tagastus → vahetuse sulgemine; → **UX-4a tehtud:** [ux4-shift/README.md](ux4-shift/README.md)
   - köök (KDS);
   - ladu: arve, tootmine, laod;
   - kontori seadistus ja aruanded.
4. Olekud: laadimine, ühenduseta, viga, topeltvajutus, modaalide kattumine, klaviatuur ja fookus.
5. Inimproov: üks päris kassapidaja, 10 müüki. Seda ei asenda ükski automaattest.

Piirangud: ärireegleid, õigusi ja turvasamme ei nõrgendata. Main-i, deploy'd ja tasulisi tegevusi ei puudutata.
