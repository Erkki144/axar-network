# SCOUT: AXAR proovirakendus (tools/playwright/fixture) · 20261208T213510Z

Sihtmärk `demo-app` · keskkond **local** · alus: own (AXAR (own test fixture), tools/playwright/fixture/demo-app.html) · režiim `demo_writes`

Ekraane 3, menüüpunkte 9, nuppe 4, välju 4, tabeleid 1; töövooge 2 (läbis 2, kukkus 0).

Valvur: 10 päringut, blokeeritud 0. Ekraanipildid: `docs/discovery/scout/demo-app/20261208T213510Z/screens`.

## Navigatsioonikaart

```mermaid
graph LR
  s01["s01: Avaleht"]
  s02["s02: Tooted"]
  s03["s03: Seaded"]
  s01 -->|Tooted| s02
  s01 -->|Seaded| s03
```

## Ekraanid

| id | tee | pealkirjad | menüü | nupud | väljad | tabelid |
|---|---|---|---|---|---|---|
| s01 | /demo-app.html | Proovirakendus; Avaleht | 3 | Abi |  |  |
| s02 | Tooted | Proovirakendus; Tooted | 3 | Kustuta valitud, Lisa toode | Otsi toodet | Toode/Hind/Laoseis |
| s03 | Seaded | Proovirakendus; Seaded | 3 | Salvesta | Poe nimi, Käibemaks, Luba võrguühenduseta müük |  |

## Töövood

| töövoog | võimekus | tulemus | interaktsioone | ms | viga |
|---|---|---|---|---|---|
| Seadete salvestamine | settings.general | ✅ | 5 | 493 |  |
| Toote otsing | catalog.products | ✅ | 2 | 278 |  |
