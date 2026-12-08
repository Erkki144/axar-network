# Võrdlus: AXAR proovirakendus (tools/playwright/fixture) ↔ AXAR ONE

Sihtmärgi käivitus `20261208T213510Z`; AXAR ONE: `axar-one-till` 20261208T213516Z, `axar-one-office` 20261208T213542Z.

Mõlemas 7 · **puudub AXAR-is 1** · ainult AXAR-is 19 · parem kasutus mujal 0. Nõuandev: iga puudujääk on küsimus #60 tööjärjekorrale, mitte otsus.

## Puudub AXAR ONE ekraanidel

| moodul | võimekus | tõend teises süsteemis | AXAR koodis (ilma ekraanita) |
|---|---|---|---|
| kontor | Abi / juhend kasutajaliideses (`help.docs`) | button: Abi | — |

## Mõlemas olemas

| moodul | võimekus | sügavus teisel / AXAR | töövoog teisel / AXAR |
|---|---|---|---|
| kassa | Toote otsing kassas | 1 / 0 | — / — |
| kontor | Tooted / kataloog | 0 / 0 | 2 / — |
| kontor | Hinnad ja hinnakirjad | 1 / 1 | — / — |
| kontor | Käibemaks | 1 / 0 | — / — |
| ladu | Laoseis | 1 / 0 | — / — |
| offline | Võrguühenduseta töö | 1 / 0 | — / 5 |
| kontor | Seaded | 0 / 0 | 5 / — |

## Ainult AXAR ONE-s

Kiirmüük / tootenupud (`sale.quick`), Ostukorv / aktiivne tellimus (`sale.basket`), Sularahamakse ja tagastusraha (`sale.pay_cash`), Kaardimakse (`sale.pay_card`), Jagatud makse / mitu makseviisi (`sale.split`), Tagastus / kreedit (`sale.refund`), Lauad ja saaliplaan (`order.tables`), Väljastus / ooteekraan (`order.pickup`), Kassasahtel ja vahetus (`drawer.shift`), Päeva sulgemine / Z-aruanne (`finance.day_close`), Kontroll / reconciliation (`finance.reconciliation`), Arved (kliendi/ostu) (`finance.invoices`), Retseptid ja koostis (`recipe.recipes`), Töötajad (`staff.people`), PIN / sisselogimine (`staff.pin`), Rollid ja õiguste grupid (`access.roles`), Seadmed ja kassade aktiveerimine (`access.devices`), Köögiekraan / KDS (`kitchen.display`), Köökide marsruutimine (`kitchen.routing`)
