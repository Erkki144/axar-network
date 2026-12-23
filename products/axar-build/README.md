# AXAR BUILD — CONTROL CENTER (esimene samm)

Arenduse juhtpaneel ühes kohas: käsk → püsiv järjekord → GitHubi issue → worker → olek.
See on **arenduse juhtkiht** ja on POS-ist/OFFICE-ist lahus: oma andmebaas, oma tõendid, ei näe ühegi firma andmeid
(`db.py` keeldub POS-i andmebaasist).

## Mis töötab (testidega tõestatud)

| Võimekus | Kus | Tõend |
|---|---|---|
| Käsuaken: tekst, manused (≤5 × 1 MB, sha256), dikteerimine kui brauser toetab | `static/`, `POST /api/commands` | `tests/`, `tests_e2e/` |
| Püsiv ülesande ID `AXB-0001`, idempotentsusvõti | `queue.submit_command` | `test_same_idempotency_key…` |
| Sõltuvuste järjekord, tsükli keeld | `queue.add_dependency`, `lease_next` | `test_dependencies_block…` |
| Töö broneerimine (lease) + heartbeat, aegumine, piiratud kordused (3) | `queue.lease_next/heartbeat/fail` | `test_lease_expiry…`, `test_postgres_concurrent_lease…` (PostgreSQL `SKIP LOCKED`) |
| GitHubi issue sidumine: vaikimisi **kuiv käivitus**, päris ainult lipu + tõendiga | `adapters.DryRunGitHub/RestGitHub` | `test_live_github_mapper…` |
| Mudeliühendused näitavad **päris olekut**: seadistamata / hind määramata / eelarve 0 / väljakõned keelatud / valmis | `gateway.connection_states` | `test_model_connections…` |
| **Mudelivärav**: iga kõne (Claude, Gemini, OpenAI, Ollama, mock-local) läheb ühest uksest — peatamislüliti, ülesande `paid_model` luba, eelarve **broneering enne kõnet** (halvim juht), pärast tegelik hind; ebaõnnestunud kõne broneering jääb kuluks | `gateway.Gateway.call` | `tests/test_gateway.py` |
| Adapterid vormistavad päringu ja loevad vastuse iga pakkuja formaadis — tõestatud **salvestatud vastustega**, juhtpaneeli vaikerežiim ei kasuta võrku | `gateway.PROVIDERS` | „each paid provider…“ |
| Hind ja mudeli ID tulevad omanikult (`AXAR_BUILD_PRICE_CLAUDE="sisend,väljund"` senti miljoni tokeni kohta, `AXAR_BUILD_CLAUDE_MODEL`), mitte koodist | `gateway.price` | „price must be set…“ |
| Marsruutimine eesmärgi järgi (classify / implement / review / architecture_review); ülevaataja ei ole kunagi sama mudel, mis ülesande tegi | `gateway.route`, `GET /api/models/route` | „review never goes…“ |
| Kõnede pearaamat: prompt läheb välja ainult redigeeritult, salvestatakse ainult räsi, kulu ja tokenid | `ModelCall` | „prompt is redacted…“ |
| Eelarve vaikimisi 0 €, tasuline mudel välja lülitatud | `Control.budget_cents/spent_cents` | sama |
| **Agendid GitHubis**: nupp „Gemini: ülevaatus / audit“, „Claude: tee ära“ postitab ülesande PR-ile või issue'le `/gemini …` / `/claude …`; agentide relee (`docs/agents/COLLABORATION.md`) teeb ülejäänu | `POST /api/tasks/{key}/agents`, `queue.dispatch_agent` | `tests/test_agents.py` |
| Saatmine on püsiv ja idempotentne (AION #108): kavatsus salvestatakse enne postitust (`Idempotency-Key`, üks avatud koht ülesande+agendi kohta, 10 min jahtumine), kommentaaris marker `axar-dispatch:<id>`; ebaselge vastus (aegumine, krahh enne salvestust) lahendatakse markeri otsimisega, mitte uue postitusega; peatamislüliti ja ülesande olek kontrollitakse vahetult enne saatmist; nupp on päringu ajal keelatud. **Päris-GitHubi postitus on vaikimisi väljas** (`AXAR_BUILD_AGENT_DISPATCH=1` = omaniku luba) | `AgentDispatch`, `RestGitHub.find_comment` | `tests/test_agent_dispatch.py` |
| Agentide vastused tulevad webhookiga tagasi ülesande juurde (väljavõte, järgmine agent, „ootab sind“), loevad agendi heartbeat'iks; **ei muuda ülesande olekut** (seda teevad CI, ülevaatus ja omanik). Marker kehtib ainult selle agendi enda botilt (`AXAR_BUILD_AGENT_BOTS="gemini:github-actions[bot],claude:claude[bot],aion:chatgpt-codex-connector[bot]"`); vale saatja, vigane või liiga suur `hop`, võltsitud markerid ja võõrad kommentaarid ignoreeritakse ja auditeeritakse | `github_events._agent_comment`, `AgentMessage` | sama, e2e |
| **AXAR SCOUT paneel**: viimane analüüs iga rakenduse kohta (ekraanid, nupud, väljad, töövood ✅/❌) ja võrdlus AXAR ONE-ga (puudub / mõlemas / parem kasutus mujal); ainult loeb `docs/discovery/scout/index.json` (`AXAR_BUILD_SCOUT_INDEX`), brauserit ei käivita | `GET /api/scout`, `static/` | `tests/test_scout_panel.py`, e2e `test_viewer_sees_scout_analyses…` |
| Peatamislüliti (põhjusega) peatab järjekorra ja workeri | `PUT /api/control/stop` | `test_kill_switch…`, e2e |
| Rollid: vaataja / operaator / omanik, keeldumised auditeeritud | `auth.py` | `test_rbac…` |
| Saladuste eemaldus enne salvestust, GitHubi ja kuvamist | `redact.py` | `test_secrets_are_redacted…` |
| Kinnitused (merge / deploy / tasuline mudel) — **ainult salvestatakse**, midagi ei ühendata ega avaldata | `POST /api/tasks/{key}/approvals` | `test_approval_is_recorded_once…` |
| Ainult lisatav auditilogi | `models._append_only` | `test_cancel_and_audit_log…` |
| Null-kuluga kohalik worker (klassifitseerib käsu, tulemus märgitud **simuleeritud**, ülesanne jääb olekusse „ootab jooksutajat“ haruga `claude/axb-NNNN`) | `worker.py` | `test_end_to_end…` |
| **GitHubi webhook** (allkirjastatud, iga delivery üks kord, ainult seadistatud repo ja `main`): olek **arvutatakse iga kord uuesti** kõigest, mis on salvestatud PR-i **praeguse head SHA** kohta — sündmuste järjekord ei loe | `github_events.py`, `POST /api/github/webhook` | `tests/test_github_webhook.py` (21 testi), e2e |
| Nõutud kontrollid (`AXAR_BUILD_REQUIRED_CHECKS`): ükskõik milline punane → tagasi parandusse (üks katse SHA kohta, piiri järel FAILED); puuduv või `skipped` **ei ole roheline**; uuesti käivitatud kontroll asendab varasema | `ci_status` | „green A then red B“, „red B then green A“, „missing/skipped“, „rerun“, „out of order“ |
| Ülevaatus: kehtib ainult `approved` **praegusele commit'ile**, volitatud ülevaatajalt (`AXAR_BUILD_REVIEWERS`), mitte PR-i autorilt, tagasi võtmata; `changes_requested` saadab tagasi | `review_status` | „stale approval after synchronize“, „unauthorised“, „dismissed“ |
| Ühendamine: `DONE` ainult omaniku merge-loaga, mis on seotud **selle PR-i ja SHA-ga**; muidu `QUARANTINED` (sõltuvad ülesanded jäävad ootele) | `MergeBinding` | „merge without approval for this SHA“ |

## Käivitamine (kohalik)

```bash
cd products/axar-build
pip install -r requirements-dev.txt
AXAR_BUILD_DEV=1 uvicorn axar_build.api:app --host 127.0.0.1 --port 8090
# brauseris http://127.0.0.1:8090  → tõend dev-owner | dev-operator | dev-viewer
python -m axar_build.worker --once          # või nupp „Käivita kohalik worker üks kord“
python -m pytest                            # SQLite
AXAR_BUILD_TEST_PG=postgresql+psycopg://…/axar_build_test python -m pytest   # PostgreSQL (row locks)
python -m pytest tests_e2e                  # brauser, telefoni- ja lauaarvuti ekraanipildid tests_e2e/shots/
```

Päris kasutuses: `AXAR_BUILD_DATABASE_URL=postgresql+psycopg://…` ja `AXAR_BUILD_TOKENS="nimi:roll:sha256(tõend)"`
(ainult räsid; `AXAR_BUILD_DEV` välja).

## GitHubi webhooki seadistus (kui juhtpaneel on kuskil avalikult kättesaadav)

1. `AXAR_BUILD_WEBHOOK_SECRET` = juhuslik pikk väärtus (ainult keskkonnamuutujas, mitte hoidlas);
   `AXAR_BUILD_GITHUB_REPO=Erkki144/axar-network`, `AXAR_BUILD_BASE_BRANCH=main`,
   `AXAR_BUILD_REQUIRED_CHECKS=build-test,build-e2e,secret-scan,sast-python` (projekti nõutud kontrollid),
   `AXAR_BUILD_REVIEWERS=<volitatud GitHubi kasutajad>`.
2. GitHub → repo Settings → Webhooks → Payload URL `https://<host>/api/github/webhook`, Content type `application/json`,
   sama secret, sündmused: **Pull requests, Check runs, Pull request reviews, Issue comments** (viimane toob agentide vastused).
3. Ilma secretita vastab endpoint 503 ja juhtpaneel näitab „Webhook: seadistamata“.

## Kohalik päris koodiettepaneku worker (opt-in)

[`LOCAL_PATCH_WORKER.md`](LOCAL_PATCH_WORKER.md) kirjeldab eraldi `python -m axar_build.local_worker`
käsku: üks valitud READY ülesanne, üks kinnitatud Git commit ja fail, kohalik Ollama päring olemasoleva
Gateway kaudu, kontrollitud patch ja HANDOFF. Ei käivita genereeritud koodi ega ava PR-i. Simuleeritud
worker ja juhtpaneeli nupp jäävad eraldi; UI mudeliseis kirjeldab jätkuvalt UI enda transporti.

## Mis EI tööta veel (ausalt)

- **Päris pilvemudelid ei ole ühendatud.** Ainult eraldi opt-in kohaliku Ollama workeri loopback-transport
  on lisatud; daemon peab olema omaniku kontrollitud local-only režiimis. Tegeliku mudeli kvaliteet ja
  omaniku Ubuntu ühendus vajavad praktilist kinnitamist.
- Marsruutimise järjekord on ajutine, kuni mudeleid on meie endi ülesannetel võrreldud.
- **Worker ei ava PR-i ega käivita genereeritud koodi.** Kohalik patch on esimene päris väljund, mitte
  läbitud toote test ega väljalaskeluba. Mitme faili arendus, isoleeritud test/PR runner ja püsitsükkel on veel lahti.
- GitHubi issue'd luuakse ainult siis, kui `AXAR_BUILD_GITHUB_LIVE=1` + `AXAR_BUILD_GITHUB_TOKEN` + `AXAR_BUILD_GITHUB_REPO` on seatud.
- Juhtpaneel ei ole kuskil avaldatud — ainult kohalik käivitus. Avaldamine vajab omaniku luba ja majutust.
- Notioni peeglit pole (valikuline, hiljem ainult lugemiseks).

## Järgmised sammud (issue #60 omaniku kommentaarid 07.12)

1. ~~CI tulemuste ja PR-ide sidumine ülesandega~~ — tehtud (webhook).
2. ~~Mudeliadapterite liides mock-transpordiga ja eelarvevalvur~~ — tehtud (`gateway.py`). Järgmiseks: võrdlustest
   (sama ülesannete komplekt igale mudelile) ja päris transport — mõlemad alles pärast omaniku luba.
3. AXAR BLUEPRINT: olemasolevate arhitektuuridokumentide üks indekseeritud allikas (ilma dubleerimiseta).
4. Turuvõrdlus (CompuCash, Square, Odoo POS, Lavu, TouchBistro) avalikest dokumentidest, ilma kopeerimiseta.
