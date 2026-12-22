# SCOUT: AXAR ONE kassa (/one/) · 20261208T221929Z

Sihtmärk `axar-one-till` · keskkond **local** · alus: own (AXAR (own system), products/axar-pos demo seed; started by `python -m axar_scout self-scan`) · režiim `demo_writes`

Ekraane 5, menüüpunkte 25, nuppe 60, välju 2, tabeleid 0; töövooge 3 (läbis 3, kukkus 0).

Valvur: 404 päringut, blokeeritud 0. Ekraanipildid: `docs/discovery/scout/axar-one-till/20261208T221929Z/screens`.

## Navigatsioonikaart

```mermaid
graph LR
  s01["s01: Kiirmüük"]
  s02["s02: Lauad"]
  s03["s03: Köök"]
  s04["s04: Väljastus"]
  s05["s05: Vahetus"]
  s01 -->|Lauad| s02
  s01 -->|Köök| s03
  s01 -->|Väljastus| s04
  s01 -->|Vahetus| s05
```

## Ekraanid

| id | ekraan | tee | pealkirjad | menüü | nupud | väljad | tabelid |
|---|---|---|---|---|---|---|---|
| s01 | Kiirmüük | /one/ | Kassamüük | 5 | Ava kassa, Jaga arve · osa sularahas, osa kaardiga, Joogid, Kaart, Kohv, Kõik, Lisa ostukorvi: Cappuccino, 3,30 €, Lisa ostukorvi: Kaneelisaiake, 2,95 €, Lisa ostukorvi: Kohv, 2,50 €, Lisa ostukorvi: Latte, 3,80 €, Lisa ostukorvi: Mineraalvesi 0,5 l, 1,80 €, Lisa ostukorvi: Päevasupp, 5,90 € | Otsi toodet |  |
| s02 | Lauad | Lauad | Vali laud | 5 | Ava kassa, Jaga arve · osa sularahas, osa kaardiga, Joogid, Kaart, Kohv, Kõik, Laud 01 Vaba, Laud 02 Vaba, Laud 03 Vaba, Laud 04 Vaba, Lisa ostukorvi: Cappuccino, 3,30 €, Lisa ostukorvi: Kaneelisaiake, 2,95 € | Otsi toodet |  |
| s03 | Köök | Köök |  | 5 | Ava kassa, Baar, Kõik, Köök |  |  |
| s04 | Väljastus | Väljastus | Valmistamisel; Valmis – tule järele | 5 | Ava kassa |  |  |
| s05 | Vahetus | Vahetus |  | 5 | Ava kassa, Sulge vahetus ja loe raha |  |  |

## Töövood

| töövoog | võimekus | tulemus | interaktsioone | ms | viga |
|---|---|---|---|---|---|
| Kassasahtli avamine | drawer.shift | ✅ | 3 | 1061 |  |
| Sularahamüük (kohv, 10 €, tagastusraha) | sale.pay_cash | ✅ | 5 | 2056 |  |
| Köögivaade | kitchen.display | ✅ | 1 | 719 |  |
