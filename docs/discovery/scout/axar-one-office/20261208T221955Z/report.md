# SCOUT: AXAR ONE kontor (/office/) · 20261208T221955Z

Sihtmärk `axar-one-office` · keskkond **local** · alus: own (AXAR (own system), products/axar-pos demo seed; started by `python -m axar_scout self-scan`) · režiim `demo_writes`

Ekraane 11, menüüpunkte 95, nuppe 50, välju 26, tabeleid 1; töövooge 3 (läbis 3, kukkus 0).

Valvur: 1392 päringut, blokeeritud 0. Ekraanipildid: `docs/discovery/scout/axar-one-office/20261208T221955Z/screens`.

## Navigatsioonikaart

```mermaid
graph LR
  s01["s01: Kontor › Kooskõla"]
  s02["s02: Ladu › Arved"]
  s03["s03: Kontor › Vahetused"]
  s04["s04: Kontor › Tooted ja hinnad"]
  s05["s05: Kontor › Töötajad"]
  s06["s06: Kontor › Seadmed"]
  s07["s07: Kontor › Köögid"]
  s08["s08: Kontor › Kassa seaded"]
  s09["s09: Kontor › Võrguühenduseta kirjed"]
  s10["s10: Ladu › Laoseis"]
  s11["s11: Ladu › Retseptid"]
  s01 -->|Ladu| s02
  s01 -->|Vahetused| s03
  s01 -->|Tooted ja hinnad| s04
  s01 -->|Töötajad| s05
  s01 -->|Seadmed| s06
  s01 -->|Köögid| s07
  s01 -->|Kassa seaded| s08
  s01 -->|Võrguühenduseta kirjed| s09
  s02 -->|Laoseis| s10
  s02 -->|Retseptid| s11
```

## Ekraanid

| id | ekraan | tee | pealkirjad | menüü | nupud | väljad | tabelid |
|---|---|---|---|---|---|---|---|
| s01 | Kontor › Kooskõla | /office/ |  | 10 | Jälgi müüki, Kontrolli, Logi välja | Müük |  |
| s02 | Ladu › Arved | Ladu |  | 5 | Logi välja, Uus ostuarve |  |  |
| s03 | Kontor › Vahetused | Vahetused |  | 10 | Eelmine päev, Eelvaade, Järgmine päev, Logi välja, Sulge päev (Z) | Päev |  |
| s04 | Kontor › Tooted ja hinnad | Tooted ja hinnad |  | 10 | CAPPU · Cappuccino, CROISSANT · Võicroissant, KOHV · Kohv, LATTE · Latte, Lisa hinnakiri, Lisa rühm, Lisa toode, Logi välja, MAHL · Õunamahl, RAAMAT · Raamat, SAIAKE · Kaneelisaiake, SUPP · Päevasupp | Otsing, Tootenumber, Nimi, Põhihind (KM-ga), Vaba summa – kassapidaja sisestab hinna, Rühm, Käibemaks, Valmistatakse, Nimi, Ülemrühm |  |
| s05 | Kontor › Töötajad | Töötajad |  | 10 | Lisa ja genereeri PIN, Logi välja | Nimi, Roll, Asukoht |  |
| s06 | Kontor › Seadmed | Seadmed |  | 10 | Logi välja, Loo sidumiskood | Seadme nimi, Kassa |  |
| s07 | Kontor › Köögid | Köögid | Kesklinna kohvik | 10 | Lisa, Logi välja, Salvesta taimer | Nimi, Printer, Kollane pärast (min), Punane pärast (min) |  |
| s08 | Kontor › Kassa seaded | Kassa seaded |  | 10 | Logi välja, Salvesta | Piirang (tundi), Ülempiir (€), Ilma juhita kuni (%) |  |
| s09 | Kontor › Võrguühenduseta kirjed | Võrguühenduseta kirjed |  | 10 | Logi välja |  |  |
| s10 | Ladu › Laoseis | Ladu › Laoseis |  | 5 | Logi välja |  |  |
| s11 | Ladu › Retseptid | Ladu › Retseptid |  | 5 | Cappuccino laoga sidumata, Kaneelisaiake laoga sidumata, Kohv laoga sidumata, Latte laoga sidumata, Logi välja, Mineraalvesi 0,5 l laoga sidumata, Päevasupp laoga sidumata, Raamat laoga sidumata, Tee laoga sidumata, Vaba summa (KM 24%) laoga sidumata, Võicroissant laoga sidumata, Võileib laoga sidumata |  |  |

## Töövood

| töövoog | võimekus | tulemus | interaktsioone | ms | viga |
|---|---|---|---|---|---|
| Võrguühenduseta piiri muutmine (72 h → 24 h) | offline.mode | ✅ | 5 | 1437 |  |
| Retseptid laos | recipe.recipes | ✅ | 2 | 1079 |  |
| Töötajate nimekiri | staff.people | ✅ | 1 | 722 |  |
