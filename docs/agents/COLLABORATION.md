# AXAR agentide koostöö GitHubi kaudu

Eesmärk: omanik ei pea enam teksti agentide vahel kopeerima. **GitHub on ühine kanal**: iga ülesanne on
issue või PR, iga agent loeb sama lõime ja vastab samasse lõime, järgmise agendi käivitab selge
`HANDOFF:` rida. Omanik otsustab ainult ärilised küsimused ning ühendab ja avaldab.

## Rollid (marsruut on ajutine, kuni võrdlustest näitab muud — issue #60)

| Agent | Kuidas ta GitHubis töötab | Roll | Kulu |
|---|---|---|---|
| **Claude** | `.github/workflows/claude.yml` (Claude Code GitHub Action); käsk `/claude …` või Gemini handoff | teostus: haru `claude/*`, mustand-PR, testid | Claude'i tellimus (`CLAUDE_CODE_OAUTH_TOKEN`) — lisakulu pole; või API-võti (tasuline, vajab luba) |
| **Gemini** | `.github/workflows/gemini.yml` + `tools/agents/relay.py`; käsk `/gemini review\|audit\|ask …`, PR „ready for review“, silt `gemini-review`, või Claude'i handoff | sõltumatu arhitektuuri-, lähtekoodi- ja UI-ülevaatus; **ainult loeb koodi** (plan-režiim), kirjutab kommentaari | Google AI Studio võti tasuta tasemel (ilma arvelduseta projekt) — 0 €; piiratud päringute arv |
| **AION** | ChatGPT Codex GitHubi integratsioon: `@codex review` PR-is või automaatsed ülevaatused | äriinvariandid, koordineerimine, sõltumatu ülevaatus | ChatGPT tellimus — lisakulu pole |
| **Omanik** | issue'd, kinnitused, ühendamine | ärilised otsused, merge, deploy | — |

## Kuidas see käib

1. Omanik (või agent) kirjutab issue'sse: `/gemini audit vaata kassa autentimist` või `/claude paranda #81`.
2. Töövoog kontrollib kaitseid (allpool), käivitab agendi ja postitab vastuse samasse lõime.
   Vastuse esimene rida on peidetud märge `<!-- axar-agent:<agent> hop=<n> -->`.
3. Vastuse viimane rida on alati üks järgmistest:
   - `HANDOFF: claude <ülesanne>` → käivitub Claude (workflow_dispatch);
   - `HANDOFF: gemini <ülesanne>` → käivitub Gemini;
   - `HANDOFF: aion <ülesanne>` → issue saab sildi `agent:aion` (Codex vaatab PR-e ise, vt allpool);
   - `HANDOFF: owner <otsus>` → ootab omanikku.
4. Pärast `AXAR_AGENTS_MAX_HOPS` (vaikimisi 6) agendi vastust lõimes peatub ahel ja lisab sildi `needs-owner`.

## Kaitsed (AION P0 audit #107; kõik vaikimisi suletud, kontrollitakse `gate` sammus enne mudelit)

| Kaitse | Kuidas | Test (`tools/agents/test_relay.py`) |
|---|---|---|
| Võti üksi ei luba midagi | repo muutuja `AXAR_AGENT_GEMINI_ENABLED=1` / `AXAR_AGENT_CLAUDE_ENABLED=1` (omaniku eraldi luba) | `test_keys_alone_enable_nothing…`, `test_gate_says_no_when_not_enabled` |
| Eelarve | `AXAR_AGENTS_DAILY_RUNS` käivitust ööpäevas **kõigi agentide peale kokku** (vaikimisi 0 = mitte ühtegi); broneeritakse enne mudelit ledger-issue'sse (`AXAR_AGENTS_LEDGER_ISSUE`) ühe repo-ülese `concurrency` grupi all — kaks käivitust ei saa sama vaba kohta võtta | `test_daily_budget…`, `test_gate_think_post_end_to_end` |
| Iga päästik üks kord | ledgeri võti (kommentaari id / PR+SHA / dispatch+samm) | `test_duplicate_trigger_runs_once`, `test_ledger_entry_round_trips` |
| Sammude piir püsivalt | sammud loetakse lõimes olevatest agendivastustest; dispatch peab kandma täpselt järgmist sammu; piiri (`AXAR_AGENTS_MAX_HOPS`, vaikimisi 6) järel `needs-owner` | `test_durable_hops_direct_dispatch_beyond_limit_or_with_a_forged_hop` |
| PR-i kood ei käivitu kunagi | töövood käivituvad `issue_comment`, `pull_request_target` ja dispatch'iga ainult `main`-ist; checkout alati vaikeharu; PR-i diff loetakse API kaudu **andmena** | `test_workflows_never_run_pr_code…`, `test_dispatch_only_from_default_branch` |
| Mudel ei näe GitHubi tõendit | kolm tööd: `gate` (kirjutab ledgerisse, võtit pole) → `think` (ainult lugemisõigus, mudeli protsessi keskkonnas ainult mudeli võti) → `post` (kirjutab, võtit pole) | `test_model_process_never_sees…`, `test_gemini_key_lives_only…` |
| Ainult tellimus, mitte tasuline API | Claude ainult `CLAUDE_CODE_OAUTH_TOKEN`; `ANTHROPIC_API_KEY` teed pole | `test_workflows_never_run_pr_code…` |
| Võltsitud markerid ja võõrad | agendi markerit järgitakse ainult **selle agendi enda botilt** (Gemini = `github-actions[bot]`, Claude = `claude[bot]`, AION = Codex); vigane või liiga suur `hop` ei kehti; bot ei saa käsuga (`/claude …`) agenti käivitada; võõras või inimene ei võltsi sammu | `test_forged_marker…`, `test_a_marker_is_followed_only_from_that_agents_own_bot`, `test_bots_cannot_start_agents_with_a_bare_command`, `test_owner_command_and_strangers` |
| Peatamislüliti | `AXAR_AGENTS_STOPPED=1` | `test_kill_switch` |
| Saladused | eemaldatakse kõigest, mis mudelile läheb või postitatakse | `test_secrets_never_reach…` |

Ükski agent ei ühenda ega avalda: `main` on kaitstud, ühendab ainult omanik. AXAR BUILD mudelivärava eelarve (sentides)
on eraldi ja seal pole võrgutransporti; GitHubi agentide kulu piirab käivituste arv päevas.

Claude Code'i seansse peatavad lisaks kaitsekonksud: [GUARD_HOOKS.md](GUARD_HOOKS.md).

## Ühine mälu ja ülesannete register

- **Reeglid**: `AGENTS.md` (Codex ja Gemini loevad automaatselt, Claude `CLAUDE.md` → `@AGENTS.md` kaudu),
  tooteti `products/*/AGENTS.md`.
- **Kaart (AXAR BLUEPRINT)**: `docs/blueprint/README.md` — üks indeks kõigile arhitektuuridokumentidele, ilma dubleerimiseta.
- **Ülesannete register**: GitHubi issue'd. Sildid: `agent:claude`, `agent:gemini`, `agent:aion`, `needs-owner`,
  `gemini-review`. Võtmine (ADR-0008): kommentaar `claim: <agent> <haru>`.
- **Tõendid**: iga agent viitab commit SHA-le, CI lingile ja testide arvule. Agendi väide ilma tõendita ei ole tehtud töö.
- AXAR BUILD juhtpaneel (`products/axar-build`) näitab samu ülesandeid, CI-d, ülevaatusi **ja agentide vastuseid**
  GitHubi webhooki kaudu; ülesande juures on nupud „Gemini: ülevaatus / audit“ ja „Claude: tee ära“, mis postitavad
  käsu ülesande PR-ile või issue'le (live-režiimis), nii et ka juhtpaneelist ei pea midagi kopeerima.

## Omaniku ühekordne seadistus (umbes 15 minutit)

1. **Gemini** — https://aistudio.google.com/apikey → *Create API key* (vali projekt, millel **pole** arveldust,
   siis on kasutus tasuta tasemel). GitHub → repo *Settings → Secrets and variables → Actions → New repository
   secret*: nimi `GEMINI_API_KEY`, väärtus = võti. Võtit ei kirjutata kunagi vestlusesse ega faili.
2. **Claude** — oma arvutis `npm install -g @anthropic-ai/claude-code`, siis `claude setup-token`
   (logib sisse sinu Claude'i tellimusega ja annab tõendi). Lisa saladus `CLAUDE_CODE_OAUTH_TOKEN`.
   Paigalda Claude GitHub App: https://github.com/apps/claude → *Configure* → ainult `axar-network`.
3. **AION (Codex)** — ChatGPT → Codex → *Settings → Code review / Connectors → GitHub*: ühenda ainult
   `Erkki144/axar-network` ja lülita sisse automaatsed ülevaatused või kasuta PR-is `@codex review`.
4. **Sildid** (juba loodud): `agent:claude`, `agent:gemini`, `agent:aion`, `needs-owner`, `gemini-review`.
5. **Luba ja eelarve** (repo *Settings → Secrets and variables → Actions → Variables*) — alles siis hakkab midagi tööle:
   `AXAR_AGENT_GEMINI_ENABLED=1`, `AXAR_AGENT_CLAUDE_ENABLED=1` (kumbki eraldi), `AXAR_AGENTS_DAILY_RUNS=5`
   (näiteks), `AXAR_AGENTS_LEDGER_ISSUE=109` (issue #109 „AXAR agentide ledger“ on loodud).
6. Proovi: kirjuta issue #60 alla `/gemini audit` ja oota umbes 2–5 minutit vastust.
7. Mudel (valikuline): repo muutuja `GEMINI_MODEL`. Kui see puudub, kasutatakse tasuta võtmega töötavat Flash
   mudelit (`gemini-flash-latest`; kui see on üle koormatud, kvoot täis või puudub, proovitakse `gemini-flash-lite-latest`, siis `gemini-3.5-flash-lite`). Pro mudelil on tasuta võtmel sageli null kvooti.
   Relay kutsub Gemini REST API-t otse (CLI-d ei paigaldata). Kui kutse ebaõnnestub (vale võti, kvoot täis,
   mudelit pole), postitab relay lõime selgituse ja sildi `needs-owner` – vaikset punast töövoogu ei jää.

## Brauser ja rakenduste analüüs (kõik agendid)

- **Interaktiivselt**: Playwright MCP server, sama käivitaja kõigil (`node tools/playwright/mcp-launch.mjs`):
  Claude `.mcp.json`, Gemini CLI `.gemini/settings.json`, Codex `.codex/config.toml`. Juhend ja tõendid: `tools/playwright/README.md`.
- **Korduvalt ja võrreldavalt**: AXAR SCOUT (`products/axar-scout`, `python -m axar_scout …`) — tulemused lähevad
  `docs/discovery/scout/`-i ja AXAR BUILD juhtpaneelile. GitHubi töövoogudes (`gemini.yml`, `claude.yml`) MCP-d pole;
  seal on tõend CI töö `axar-scout` (Ubuntu + Windows).
- Uue süsteemi analüüs ainult omaniku kinnitusega issue's (luba, keskkond); vt `products/axar-scout/AGENTS.md`.

## Mida see ei tee

- Ei juuruta tootmisse: veebileht läheb tootmisse ainult `deploy-production` töövooga omaniku kinnitusel
  (`docs/deploy/README.md`).
- Ei ühenda, ei avalda, ei tee makseid, ei kasuta tasulist API-t ilma omaniku eraldi loata.
- AION-i automaatset käivitamist teiste agentide poolt ei garanteeri: Codex reageerib inimese `@codex` käsule ja
  oma automaatsetele PR-ülevaatustele. Täisautomaatne AION vajaks OpenAI API võtit (tasuline → omaniku luba).
