# Claude Code'i kaitsekonksud

Enne iga käsku, failimuudatust ja ühenduse (MCP) kutset käivitub `.claude/hooks/guard.mjs`
(seadistus: `.claude/settings.json`). Kui kutse on keelatud, siis seda ei tehta ja agent saab põhjuse.

| Keeld | Mida peatatakse | Mis on lubatud |
|---|---|---|
| Kirjutamine `main`-harusse | `git push` igal kujul; PR-i ühendamine `main`-i; GitHubi API kaudu haru või faili muutmine `main`-is | oma haru, mustand-PR, PR-i ühendamine mujale (kaitse küsib GitHubist PR-i sihtharu; omaniku luba on ikka vaja) |
| Tootmisse avaldamine | `vercel --prod`, `promote`, `rollback`, `redeploy`, `alias`, `tokens`; töövoo `deploy-production` käivitamine või kinnitamine; samad Verceli ühenduse kutsed | eelvaade, logid, loendid |
| Ühendatud migratsiooni muutmine | `migrations/versions/*.py`, mis on juba `main`-is või PRIME integratsiooniharus: faili muutmine, kustutamine, commit ja push | uus migratsioon; oma mustandi migratsioon; PRIME-i sama versiooni ületoomine |
| Võti või parool hoidlas | `git commit`, `git push`, `gh`: lisatud read, käsu tekst ja salajased failid (`.env`, `*.pem`, …) | `.env.example`, näidisväärtused |

Vastus nimetab faili ja võtme liigi, mitte kunagi võtit ennast.

## Mida see ei tee

- See on turvavöö eksimuste vastu, **mitte turvapiir**. Kaitse loeb kutse teksti. Ta ei näe, mida teeb käivitatud
  skript; migratsiooni ja võtme puhul on teine kontroll siis commit'i ja push'i ajal.
- Kehtib ainult Claude Code'i seanssides, mis algavad selle hoidla kaustast ja harust, kus `.claude/` olemas on.
  AION-it (Codex), Geminit ja inimesi see ei peata.
- Kui arvutis pole Node'i, siis konks ei käivitu ja Claude Code jätkab ilma kaitseta.
- Päris lukud on endiselt GitHubi haru kaitse, omaniku kinnitusega `deploy-production` ja CI `secret-scan`.

## Kui kaitse peatab õige töö

- Kirjuta PR-i number, haru ja töövoo failinimi käsku otse. Muutujat, mille väärtust käsus pole, kaitse ei usu.
- „Ühendatud migratsioon“, kuigi fail on uus: tee `git fetch origin`.
- Vale võtmeleid või muu viga: paranda reeglit ja lisa test. Agent ei hiili kaitsest mööda ega lülita seda välja.
- Keelatud toimingu teeb omanik ise GitHubis või Vercelis.

Test: `node --test .claude/hooks/guard.test.mjs` (CI: `security` → `guard-hooks`).
