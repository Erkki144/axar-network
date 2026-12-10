# AXAR SCOUT — veebirakenduste analüüs ja automaattestimine Playwrightiga

SCOUT avab päris brauseris veebirakenduse **lubatud demo- või testkeskkonnas**, kaardistab selle ekraanid, menüüd,
nupud, vormid, tabelid ja dialoogid, läbib mõõdetud kasutaja töövood ning salvestab tulemused AXAR-i ühisesse
teadmistehoidlasse [`docs/discovery/scout/`](../../docs/discovery/scout/README.md). Seejärel võrdleb automaatselt
AXAR ONE-ga: mis puudub, mis on mõlemas ja kus on teine lahendus kasutajale lühem.

Sama tööriist testib **AXAR ONE-d ennast** (kassa + kontor) brauseritestide osana
(`products/axar-pos/tests_e2e/test_scout_self_scan.py`).

## Käsud (iga agent ja inimene, Windows ja Ubuntu)

```bash
cd products/axar-scout
pip install -r requirements-dev.txt && python -m playwright install chromium

python -m axar_scout run --target targets/<sihtmärk>.json [--base-url URL] [--keep 1]
python -m axar_scout self-scan [--keep 1]          # käivitab AXAR ONE demo-serveri ja kaardistab kassa + kontori
python -m axar_scout compare --target-id <sihtmärk> # võrdlus viimase AXAR ONE kaardiga
python -m axar_scout index                          # index.json uuesti
python -m pytest                                    # 25 testi (11 päris brauseris)
```

Väljundkood: 0 = korras, 1 = mõni töövoog kukkus, 2 = sihtmärk keelduti (vt allpool).

## Sihtmärk (`targets/*.json`) ja kaitsed

| Väli | Tähendus | Kaitse (kood) |
|---|---|---|
| `authorization` | `basis` (own / tootja demo / kirjalik luba), `granted_by`, `environment`, `reference` | puudub → **ei käivitu**; `environment` ainult `local/demo/test/staging`, **production keelatud** (`target.py`) |
| `allowed_origins` | vaikimisi ainult `base_url` päritolu | iga muu päritolu päring katkestatakse brauseris ja logitakse (`explore.Guard`) |
| `mode` | `read_only` (vaikimisi) või `demo_writes` | `read_only`: iga POST/PUT/PATCH/DELETE katkestatakse; `demo_writes` ainult local/demo/test |
| `login`, `flows[].steps` | `goto / click / fill / select / check / press / expect / screenshot / wait` | paroolid ainult `${ENV:NIMI}` kujul, väärtus ei jõua ühtegi faili (`***`) |
| `skip_names` | lisaks vaikimisi ohtlikele nuppudele | kaardistamisel vajutatakse **ainult menüüsid, sakke ja sama saidi linke**; „Kustuta“, „Maksa“, „Salvesta“, „Logi välja“ jms mitte kunagi |
| `publish` | ekraanipildid/ARIA hoidlasse | lubatud **ainult oma süsteemile** (`basis: own`): hoidla on avalik. Teiste süsteemide pildid jäävad `.scout-private/` (git ignoreerib) |
| `limits` | ekraanide, sügavuse, aja piirid | `max_states`, `max_depth`, `max_seconds`, `step_timeout_ms` |

Kaardile salvestatakse **ainult struktuur** (nimed, sildid, tüübid, loendid): mitte väljade väärtusi, tabelite ridu
ega vabateksti. See järgib `docs/discovery` põhimõtet „ümber sõnastatud, mitte kopeeritud“.

## Ekraani tuvastus (kohandub rakendusega)

SCOUT ei nõua rakenduselt midagi uut. Ekraani nimi ja identiteet tulevad sellest, mis kasutajaliideses juba on: valitud
menüüpunkt või sakk (`aria-current`, `aria-selected`, aktiivne klass), `data-testid`-d, `aria-label`-iga piirkonnad,
siis pealkiri, siis klikitee. Ekraan ilma nähtava pealkirjata ei ole SCOUT-i jaoks viga. Test
`products/axar-pos/tests_e2e/test_scout_self_scan.py::test_scout_names_every_screen_from_the_existing_ui` kontrollib, et
iga AXAR ONE ekraan saab nii unikaalse nime. AXAR ONE rakenduse koodi (`products/axar-pos/axar_pos/`) SCOUT-i pärast ei muudeta.

## Võrdlus AXAR ONE-ga

`axar_scout/taxonomy.json` on üks võimekuste sõnastik (eesti + inglise mustrid, moodulid samad mis AXAR ONE testides).
Mõlemad pooled lähevad läbi sama sõnastiku, nii et tulemus ei sõltu sõnastusest ega paigutusest:

- **puudub AXAR-is** — teises süsteemis nähtav, AXAR ONE ekraanidel mitte; lisaks kontroll, kas termin on AXAR-i koodis
  (siis on tugi serveris olemas, aga ekraan puudub);
- **mõlemas** — sügavus (mitu menüüvajutust) ja sama võimekusega töövoo tegevuste arv; kui teisel on vähem →
  **parem kasutuslahendus mujal**;
- **ainult AXAR-is**.

Võrdlus on nõuandev: iga puudujääk on küsimus #60 tööjärjekorrale, mitte otsus. Mudelit ei kutsuta.

## Uue süsteemi analüüs (protsess)

1. Omanik kinnitab issue's, et süsteemi tohib analüüsida (tootja avalik demo või kirjalik luba) ja milline keskkond.
2. Agent loob `targets/<id>.json` (`mode: read_only`, `publish` välja), paroolid keskkonnamuutujates.
3. `python -m axar_scout run --target … --keep 1` → `python -m axar_scout compare --target-id …`.
4. PR: `docs/discovery/scout/<id>/` + `comparisons/<id>--vs--axar-one.md` + kokkuvõte issue'sse (#60). Puuduvad
   võimekused lähevad olemasolevate issue'de alla, mitte uude backlog'i.

## Mis on tõendatud ja mis mitte

- Tõendatud (08.12.2026, pilvekonteiner): 25/25 SCOUT testi; AXAR ONE kassa 5 ekraani + kontor 11 ekraani kaardistatud,
  6/6 töövoogu läbitud; võrdlus kirjutatud; AXAR BUILD näitab tulemusi (`/api/scout`).
- **Kolmanda osapoole süsteemi pole veel analüüsitud**: selleks on vaja omaniku luba ja demo-keskkonna aadressi.
  „Teise süsteemi“ rollis on praegu kohalik proovirakendus (`tools/playwright/fixture`).
- Sisselogimisega sihtmärgi samm (`login`) on testitud ainult vormitäitmise tasemel, mitte päris MFA-ga.
