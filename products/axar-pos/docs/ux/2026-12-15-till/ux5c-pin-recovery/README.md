# UX-5c: PIN-ekraan taastub ühenduse katkemisest ise (17.12.2026)

UX-värava samm 4c (omanik 15.12, #60; #180 „tegemata“: ühenduse katkemine PIN-ekraanil serverirežiimis).
Kassa 1024×768, päris server päris identiteediga (seadme registreerimine + ainult PIN), SQLite, Chromium.
Alus `main` @ `691552e`.

Kordamine (kaustast `products/axar-pos`):

```bash
PYTHONPATH=tests_e2e UX_OUT=/tmp UX_TAG=now \
  python -m pytest docs/ux/2026-12-15-till/ux5c-pin-recovery/probe_pin_down.py -p conftest -s
```

## Leiud

| # | P | Leid enne | Pärast |
|---|---|---|---|
| P1 | **P1** | Kui kassapidaja lukustas kassa (või sessioon lõppes) ajal, mil server ei vastanud, näitas PIN-ekraan ainult „Serveriga ei saanud ühendust: Võrguühendus puudub.“ – **ei klaviatuuri, ei nuppu, ei kordust**. Ka 8 s pärast serveri taastumist oli ekraan sama. Kassa tuli tagasi ainult lehe uuesti laadimisega, mida kioskirežiimis kassal teha ei saa. | Pealkiri „Sisselogimine“, põhjus ja „Proovi uuesti“ (48 px). Kassa proovib ise iga 5 s järel ja kohe brauseri `online` sündmusel; korraga käib üks katse (nupp näitab „Ühendun…“). Pärast serveri taastumist ilmus PIN-klaviatuur ilma puudutuseta < 9 s jooksul (`online` korral < 2,5 s). |
| P2 | P2 | PIN-i sisestus ühenduse katkemise ajal ütles ainult „Võrguühendus puudub.“ – polnud selge, kas PIN oli vale või kas see jõudis serverisse. | „Võrguühendus puudub. PIN-i ei kontrollitud – sisesta see uuesti, kui ühendus on tagasi.“ Väli on tühi ja fookuses järgmise katse jaoks. Teadet „Vale PIN“ ei näidata. |
| OK | – | Aeglase sisselogimise ajal kolm puudutust (✓, ✓, „Logi sisse“) saatsid ühe päringu – olemasolev kaitse töötas. | Regressioonitest hoiab selle. |

Pildid: [enne – lukustus ühenduseta](before-lock-down.png) · [enne – 8 s pärast serveri taastumist](before-server-back-8s.png) ·
[pärast – lukustus ühenduseta](after-lock-down.png) · [pärast – 8 s pärast serveri taastumist](after-server-back-8s.png).

## Mis ei muutunud

Server, raha, õigused ja migratsioonid jäid puutumata. Muudetud ainult `static/one/app.mjs` (`showPinLogin` ja selle
veaolek). Tühistatud või tundmatu seadme (401) korral viib kassa endiselt registreerimisele – seda ei korrata.
Kordus küsib ainult `/auth/device` (lugemine), seega ei saa see luua sessiooni ega tehingut. PIN-i ei logita ega
salvestata; testides ja piltidel on ainult testi-PIN-id.

## Regressioonitest

`tests_e2e/test_pin_screen_recovery_ui.py` (moodulid `oigused`, `offline`), 4 testi; vana `app.mjs`-iga kukuvad 1–3:

1. müük → lukustus ühenduseta → põhjus + „Proovi uuesti“ (≥ 48 px) → puudutus, ikka maas → 11 s jooksul 1–4 iseseisvat katset → server tagasi → klaviatuur < 9 s ilma puudutuseta → teine töötaja logib sisse, müük 2,50 €, serveris 1 müük 250 senti;
2. brauser offline → lukustus → online → klaviatuur < 2,5 s → sisselogimine;
3. PIN ühenduseta → teade „PIN-i ei kontrollitud“, mitte „Vale PIN“, väli tühi ja fookuses, 1 päring → ühendus tagasi → sisselogimine (kokku 2 päringut);
4. aeglane sisselogimine, kolm puudutust → 1 päring (valvetest, läbis ka enne).

## Tegemata

- Kontori (`/office`) laadimise ja ühenduseta olekud.
- Elava voo (`/events/stream`) taasühenduse ooteaeg (kuni 30 s).
- Proov päris võrgukatkestusega (WiFi välja) ja inimproov päris kassapidajaga.
