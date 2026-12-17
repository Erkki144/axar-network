# UX-5b: kassa taastub ühenduse katkemisest ise (17.12.2026)

UX-värava samm 4b (omanik 15.12, #60; #176 „tegemata“: laadimise ja ühenduseta olekud).
Kassa 1024×768, päris server (uvicorn, SQLite, demoandmed), Chromium. Alus `main` @ `691552e`.

Kordamine (kaustast `products/axar-pos`):

```bash
python docs/ux/2026-12-15-till/ux5b-recovery/probe_boot_down.py /tmp/out   # A: server ei vasta käivitusel
python docs/ux/2026-12-15-till/ux5b-recovery/probe_recovery.py /tmp/out    # A3–A4, D: vaated ja hinnapäring
```

## Leiud

| # | P | Leid enne | Pärast |
|---|---|---|---|
| L1 | **P1** | Kui hinnapäring (`/sales/quote`) kaotati võrgu või serveri vea tõttu, jäi „Hinda ei saanud serverist“ ja **Sularaha/Kaart jäid keelatuks ka 12 s pärast serveri taastumist**. Ainus tee edasi oli korvi muuta (toode juurde/ära) – ehk kassapidaja pidi tellimust muutma, et maksta. | Kassa küsib hinda ise uuesti iga 3 s järel (ainult võrgu- ja 5xx-vea korral) ning kohe brauseri `online` sündmusel. Korv jääb puutumata, viga jääb ekraanile kuni serveri vastuseni (ei vilgu). Ühenduse märk läheb tagasi „Server ühendatud“. |
| L2 | **P1** | Kui server ei vastanud kassa laadimisel, kustutas puudutus mis tahes vaatele (Kiirmüük, Lauad, Köök, Väljastus, Vahetus) veateate ja „Proovi uuesti“ nupu. Kiirmüük näitas tühja menüüd tekstiga **„Tooteid ei leitud. Proovi teist otsingut.“** – vale põhjus – ning kassa ei laadinud end enam ilma lehe uuesti laadimiseta. | Enne laadimist jääb põhjus ja „Proovi uuesti“ alles, vaate nupp ütleb ekraanilugejale põhjuse ja viib fookuse nupule. Kassa proovib ise iga 5 s järel; korraga käib üks katse (nupp näitab „Ühendun…“). Pärast serveri taastumist ilmus menüü ilma puudutuseta < 9 s jooksul. Tavalise laadimise ajal (nt kohe pärast PIN-i) tehtud vaate puudutus jäetakse meelde ja see vaade avaneb pärast laadimist (esimene versioon jättis selle vahele – `test_server_auth` tabas). |
| L3 | P2 | Päises jäi vea ajal „Laadin kassat…“ (nagu laadiks veel). | „Serveriga ühendus puudub“. |

Pildid: [L1 enne](before-L1-server-back-12s.png) · [L1 pärast](after-L1-server-back-12s.png) ·
[L2/L3 enne](before-L2-boot-down.png) · [L2/L3 pärast](after-L2-boot-down.png).

## Mis ei muutunud

Server, raha, õigused ja migratsioonid jäid puutumata. Muudetud ainult `static/one/app.mjs`.
Hinnapäring on ainult arvutus (ei kirjenda midagi), seega selle kordamine ei saa luua topelttehingut.
Makse, tagastuse ja sahtli toimingute ebakindla tulemuse käsitlus (`LS_PENDING`, sama võti) on endine.

## Regressioonitest

`tests_e2e/test_till_recovery_ui.py` (moodulid `kassa`, `offline`), 3 testi; vana `app.mjs`-iga kukuvad kõik 3:

1. käivitusel server maas → iga vaate puudutus hoiab põhjust ja nuppu → server tagasi → menüü ilmub ise → müük 2,50 €, 1 müük serveris;
2. hinnapäring katkeb → 7 s jooksul 2–5 kordust (mitte rohkem), viga ei vilgu, müüki pole → ühendus tagasi → korv 3 rida puutumata, kokku 7,00 € serverist → makse 10,00, tagasi 3,00, 1 müük 700 senti;
3. brauser offline → online → hind tagasi < 2,5 s ilma korvi muutmata → 1 müük.

## Tegemata

- Ühenduse katkemine PIN-ekraanil serverirežiimis (`showPinLogin`) ja kontori (`/office`) laadimine.
- Elava voo (`/events/stream`) taasühenduse ooteaeg kasvab kuni 30 s; hinnapäringu taastumine sellest enam ei sõltu.
- Proov päris võrgukatkestusega (WiFi välja) ja inimproov.
