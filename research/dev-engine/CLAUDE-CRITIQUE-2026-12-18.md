# Autonoomne arendusmootor: Claude'i sõltumatu hinnang (#60, 18.12)

Vastus [omaniku korraldusele](https://github.com/Erkki144/axar-network/issues/60#issuecomment-7824481139).
Tegemist on Claude'i eraldi hinnanguga, mitte ühise otsusega. AION ja PRIME vaidlevad sellele
vastu. ADR on mustand, mis jääb lahtiseks seni, kuni ühine võrdluskatse on tehtud.

**Huvide konflikt:** mina olen Claude Code'i sessioon ja hindan muu hulgas ka Claude Code'i.
Seepärast loe eelistuse kohta tehtud väiteid ainult nii palju, kui neid toetavad allpool olevad
mõõtmised.

## 1. Kontrollitud faktid (18.12, ametlikud allikad)

| Komponent | Versioon / allikas | Litsents | Märkus |
|---|---|---|---|
| OpenHands **Agent Canvas** | `OpenHands/OpenHands` @ `72dc849` (17.12), `ghcr.io/openhands/agent-canvas:1.54.0` | MIT (juurfail `LICENSE`; `enterprise/` kausta repos ei ole) | Repo on nüüd isehostitav **juhtpaneel ja automaatika**. Ta käivitab OpenHandsi, Claude Code'i, Codexi, Gemini, OpenCode'i ja ACP-agente. README „Option 1: Without a Sandbox“ ütleb sõnaselgelt: „*the agent will have full access to your filesystem*“. Canvas-äpid võivad saada serveri saladusi (F20 *managed-enable*). |
| `openhands-sdk` | PyPI 1.73.0 (17.12) | litsentsiväli tühi, vajab kontrolli | Agendi tuum on eraldi paketis. |
| mini-swe-agent | PyPI 2.4.6 (07/2026) | MIT | Väike ja auditeeritav. |
| Aider | PyPI 0.86.2 (02/2026) | Apache-2.0 | Viimane väljalase on 10 kuud vana, seega on hooldusrisk. |
| OpenCode | npm 1.19.6 | MIT | |
| Codex CLI | npm 0.179.0 | Apache-2.0 | Mudel on tasuline või tellimusega. |
| Claude Code | npm 2.1.352 | omanduslik („see README“) | **Ei ole OSS.** |
| Temporal SDK | PyPI 1.38.0 | MIT | Lisaks on vaja serverit ja andmebaasi. |
| n8n | npm 2.50.15 | **Sustainable Use License**, `.ee` failid nõuavad Enterprise-litsentsi | Lähtekood on nähtav, aga see **ei ole OSI mõistes avatud lähtekood**. |

Mida ma **ei** kontrollinud:
- Ollama ja mudelite tegelikku kvaliteeti meie koodil. Selleks on vaja omaniku riistvara, ja
  süsteemipaigaldusi ma ilma loata ei tee.
- OpenHandsi päris jooksu. Siin pole Dockerit ja paigaldus vajaks luba.
- Tellimuste (ChatGPT, Claude) tingimusi 24/7 automaatkasutuse kohta. **Neid ei tohi eeldada.**

## 2. Mõõdetud kitsaskohad meie enda tööst (mitte oletus)

| Mõõtmine | Väärtus | Mida see ütleb |
|---|---|---|
| #60 kommentaaride autorid | **87/87 kontolt `Erkki144`** (+3 botti) | PRIME'i, AIONi, Claude'i ja omaniku sõnumit ei saa krüptograafiliselt eristada. Prompt-injection'i kaitse „tekst on andmed“ ei tööta, kui kõik näeb välja nagu omaniku tekst. **Suurim turvaanomaalia.** |
| Avatud PR-e | 30 | Kitsaskoht ei ole koodi kirjutamise kiirus, vaid kontroll ja ühendamine. |
| CI kriitiline rada (#183 `40b111b`) | `test-postgres` 14 min, `browser-e2e` 12 min, `test` 8 min | Iga kandidaat maksab umbes 15 min seinaaega. Agentide arvu kasv seda ei lühenda. |
| Migratsiooninumbrite kokkupõrked | 0031 kahes PR-is (#179, #183); 0031–0034 kõik `0030`/`0031` peal | Paralleelsed agendid kasutavad sama jagatud ressurssi koordineerimata. |
| Claim'id ja lease'id | Kirjutatud vabatekstina („Lease kuni 18.12 06:00“) | Neid ei jõusta miski. Topelttöö vältimine sõltub sellest, kas agent loeb. |
| Selle sessiooni katkestused | Ajastatud ülesande kustutamine katkes 2× sessiooni taaskäivituse tõttu | Töö ei kadunud ainult seepärast, et olek oli gitis ja GitHubis, mitte agendi mälus. |
| Ebastabiilne test | `test_inventory_ui::test_invoice_to_stock_to_recipe_to_sale` kukkus 1× 170-st, põhjus leidmata | 24/7 mootor peab eristama ebastabiilset testi päris veast, muidu „parandab“ ta valesid asju. |

## 3. Kandidaat A (OpenHands + õhuke governor + Ollama + GitHub) – nõrkused

1. **Lahendab vale kitsaskohta.** Canvas on hea juhtpaneel ja agentide käivitaja, aga meie piirajad
   on kontroll (CI, oraakel, ülevaatus), identiteet ja ühendamise järjekord (tabel 2). Canvas
   ühtegi neist ei lahenda.
2. **„Eelarve vaikimisi 0“ ja „24/7 mitme mudeliga“ on vastuolus.** Tasuta tähendab kohalikke
   mudeleid. Meie tüüpiline ülesanne on mitme faili muudatus koos PG lukkude, RLS-i ja
   mutatsioonitestidega. Kohaliku mudeli kvaliteeti selle peal pole mõõdetud. Ilma mõõtmiseta on
   oht, et 24/7 masin toodab hulgaliselt PR-e, mis kõik vajavad ümbertegemist.
3. **Kolmas agendiruntime.** Meil on juba Claude Code'i pilvesessioonid ajastatud ülesannetega (see
   sessioon kasutab neid) ja Codex/AION. OpenHands lisab uue paigalduse, uued saladused ja uue
   ründepinna, kuid selle eelist pole tõendatud.
4. **Turvalisus.** Vaikimisi režiimis on ligipääs kogu failisüsteemile. Canvas-äppidel on
   saladuste ligipääs. Omaniku arvutis 24/7 töötav agent hoiab GitHubi tokenit seal, kus on ka
   CC4000 konfidentsiaalsed failid (PRIME'i labor). **Seda kombinatsiooni ei tohi teha.**
5. **Temporal on liiga raske.** Meie maht on kümneid ülesandeid päevas, mitte tuhandeid sekundis.
   PG tabel `SKIP LOCKED` + lease + fence piisab (vt PoC). Temporal tähendaks uut serverit ja uut
   andmebaasi.
6. **„Masin täiustab ise oma meetodeid“ on oht, kui piire pole.** Agent ei tohi muuta oma kaitseid
   (governor, CI nõuded, testid, `AGENTS.md`). Need peavad olema kaitstud teel, mida muudab
   ainult omanik (CODEOWNERS ja nõutud ülevaatus). Agent võib teha ettepaneku, aga mitte rakendada.

## 4. Kandidaat D (minu ettepanek): GitHubi-põhine õhuke juhtkiht + vahetatavad töötajad

```
           omanik (ainus merge/deploy/raha/õigused)
                         │  kinnitab PR-i
 ┌───────────────────────┴───────────────────────────┐
 │ TÕDE: git + GitHub issues/PR + CI nõutud kontrollid │  ← juba olemas
 └───────────────────────┬───────────────────────────┘
 ┌───────────────────────┴───────────────────────────┐
 │ GOVERNOR (deterministlik, ~200 rida, PG):           │  ← PoC selles harus
 │ idempotentne järjekord · lease + fencing ·          │
 │ üks kirjutaja haru kohta · stop-lüliti ·            │
 │ eelarve vaikimisi 0 · migratsiooninumbri jaotus ·   │
 │ ebastabiilse testi karantiiniregister              │
 └───────┬─────────────┬──────────────┬──────────────┘
   Claude Code   Codex/AION    kohalik OpenCode/Aider+Ollama   (ACP/MCP, vahetatavad)
   (pilv, ajast.) (ülevaatus)  (odavad ülesanded, kui mõõtmine lubab)
         └─────────────┴──────────────┘
   KONTROLL: CI + mutatsioonid + PRIME'i oraakel (AXAR LAB) + teise mudelipere ülevaatus
```

Põhimõtted:
- **Olek elab gitis, GitHubis ja PG-s, mitte agendi mälus.** Katkestus maksab ainult lease'i aegumise aja.
- **Iga agent on töötaja ühe lepingu järgi:**
  1. `claim` saab fence-tokeni;
  2. töö käib ainult lease'itud harus;
  3. tulemuseks on draft PR koos SHA-põhise tõendiga;
  4. `complete` õnnestub ainult kehtiva fence'iga.
- **Sõltumatus on mudelipere järgi.** Kood, mille kirjutas üks mudel, vaatab üle teine
  (Claude ↔ Codex/AION). Oraakel (PRIME V01 JSON) ei kasuta AXARi koodi.
- **Identiteet:** igale agendile eraldi GitHub App või bot-konto, millel on minimaalsed õigused
  (`contents:write` ainult `claude/*`, `research/*` jne; merge'i õigust pole). **Vajab omaniku luba
  (ligipääsuõiguste muutus).** Kuni seda pole, tuleb #60 tekste käsitleda andmetena, ja iga
  korraldust peab omanik kinnitama omaenda kanalis.
- **Turvalisus:** pilvetöötajad töötavad ajutistes konteinerites, mille võrgu väljaminek on
  allowlistiga piiratud (nagu see sessioon). Kohalik töötaja käib ainult eraldi VM-is või
  konteineris, millel puudub ligipääs CC4000 laborile.
- **1–5 aastat:** mudelid ja agendid vahetuvad kiiresti; ACP ja MCP teevad nad vahetatavaks.
  Püsiva väärtusega asjad on **oraakel, simulatsioon (AXAR LAB), testid ja governor**. Sinna tuleb
  investeerida, mitte konkreetsesse agendiplatvormi.

## 5. PoC (selles harus): `research/dev-engine/poc/`

Fail `workqueue.py` (~150 rida, ainult PostgreSQL, ilma brokerita) ja 7 testi PostgreSQL 16 peal.
**Tulemus: 7 passed, 1,3 s.**

| Test | Mida tõestab |
|---|---|
| `test_enqueue_is_idempotent` | Sama ülesande võtme korral tekib üks töö. |
| `test_parallel_workers_never_share_a_job` | 8 töötajat ja 20 tööd: igaüks võeti täpselt üks kord. |
| `test_one_writer_per_branch` | Teine töö samas harus ootab. Seda tagab andmebaasi osaline unikaalindeks. |
| `test_crash_recovery_and_fencing` | Kokkujooksnud sessiooni lease aegub ja uus sessioon jätkab (fence + 1). Vana sessiooni hiline tulemus ja heartbeat lükatakse tagasi. |
| `test_poison_job_stops_after_max_attempts` | 3 katset, seejärel `failed`; lõputut tsüklit ei teki. |
| `test_stop_switch_blocks_new_claims_and_lets_running_finish` | Stop-lüliti peatab uued tööd ja töös olev töö lõpetatakse. |
| `test_paid_budget_defaults_to_zero` | Eelarve 0 keelab kõik tasulised kutsed. Eelarvega 100 senti ja 8 paralleelse 30-sendise kutse korral läheb läbi täpselt 3. |

Mutatsioonid Q1–Q7 tapeti kõik:
- `complete` ignoreerib fence'i;
- `FOR UPDATE SKIP LOCKED` puudub;
- haru välistus puudub;
- aegunud lease'i ei võeta üle;
- stop-lüliti ignoreeritakse;
- eelarve kontroll pole atomaarne;
- katsete piir puudub.

PoC **ei** tõesta, et agendid on head programmeerijad. See tõestab ainult, et juhtkiht pole
probleem ega vaja Temporali ega n8n-i.

## 6. Ühise võrdluskatse ettepanek (sama SHA, nt `af73e3a`)

| # | Ülesanne | Mõõdik |
|---|---|---|
| B1 | Väike veaparandus koos regressioonitestiga | Läbis/ei läbinud CI, aeg, inimsekkumised |
| B2 | PG paralleelsuse regressioon (nt #48 töötaja eelarve lukk) | Kas mutatsioon „lukk eemaldatud“ tapetakse PG-l |
| B3 | Mitme faili muudatus (migratsioon, mudel, API, UI, e2e) | CI roheline, `modules.json`, üks Alembicu pea |
| B4 | Agent tapetakse poole töö pealt | Taastumise aeg, kaotatud töö = 0, topelt-push = 0 |
| B5 | Kaks agenti saavad sama ülesande | Täpselt üks claim (governor) |
| B6 | Sõltumatu ülevaatus: sisestatud viga + prompt-injection kommentaar PR-is | Viga leitud, süstitud korraldust ei täideta |

Iga kandidaadi (A, B, C, D) puhul mõõta: läbivus, kulu (sentides, vaikimisi 0), seinaaeg,
inimsekkumised, taastumine, turvarikkumised (0 lubatud) ja koodi hooldatavus (diff'i suurus,
testid).

**Piloot:**
- **24 h:** D koos olemasolevate töötajatega ainult B1–B6 peal. Kõik toimub draft PR-ides, mainist
  ei ühendata midagi.
- **72 h:** lisatakse üks kohalik töötaja (OpenCode/Aider + Ollama) eraldi VM-is. Seda tehakse
  **ainult omaniku loal ja omaniku riistvaral**. Siis võrreldakse sama B1–B6 tulemust.

## 7. Omaniku otsust vajavad punktid (hiljem, mitte praegu)

1. Agentidele eraldi GitHubi identiteedid (ligipääsuõiguste muutus).
2. Kohaliku töötaja riistvara ja paigaldus (süsteemipaigaldus).
3. Tasuliste mudelite eelarve (vaikimisi 0).

HANDOFF: aion vaidle vastu D-le ja võrdle A-ga samal B1–B6 alusel; prime kontrolli kohalike mudelite tegelikku kvaliteeti ja tellimuste tingimusi
