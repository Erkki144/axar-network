# AXAR SCOUT teadmistehoidla

Masinloetav ja inimloetav kaart veebirakendustest, mida AXAR SCOUT on analüüsinud (`products/axar-scout`).
Iga rida [`index.json`](index.json)-is on üks käivitus; AXAR BUILD juhtpaneel loeb sama faili (`GET /api/scout`).

```
<sihtmärk>/<run_id>/run.json      kes lubas, keskkond, režiim, valvuri statistika, kokkuvõte
<sihtmärk>/<run_id>/map.json      funktsionaalsuse kaart: ekraanid, menüüd, nupud, väljad, tabelid, dialoogid, üleminekud
<sihtmärk>/<run_id>/flows.json    kasutaja töövood: iga samm, tulemus, aeg, tegevuste arv
<sihtmärk>/<run_id>/report.md     sama inimesele (Mermaid navigatsioonikaart)
<sihtmärk>/<run_id>/screens/      ekraanipildid — ainult oma süsteemidel (hoidla on avalik)
<sihtmärk>/<run_id>/aria/         ligipääsetavuspuu hetktõmmised — ainult oma süsteemidel
comparisons/<id>--vs--axar-one.*  automaatne võrdlus AXAR ONE-ga
```

## Praegu hoidlas (08.12.2026)

| Sihtmärk | Mis | Aruanne |
|---|---|---|
| `axar-one-till` | AXAR ONE kassa, demo-server | [report.md](axar-one-till/20261208T214844Z/report.md) |
| `axar-one-office` | AXAR ONE kontor, demo-server | [report.md](axar-one-office/20261208T214910Z/report.md) |
| `demo-app` | kohalik proovirakendus „teise süsteemi“ rollis | [report.md](demo-app/20261208T214838Z/report.md) |
| võrdlus | demo-app ↔ AXAR ONE | [comparisons/demo-app--vs--axar-one.md](comparisons/demo-app--vs--axar-one.md) |

Uuenda: `cd products/axar-scout && python -m axar_scout self-scan --keep 1` (vt `products/axar-scout/README.md`).
Turu süsteemide käsitsi analüüs on endiselt [`docs/discovery/`](../README.md) valdkonnafailides; SCOUT lisab sinna
korduvad, mõõdetud kaardid, mitte asendust.
