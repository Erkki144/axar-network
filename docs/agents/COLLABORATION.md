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

## Kaitsed (kontrollitakse enne iga mudelikõnet)

- **Peatamislüliti**: repo muutuja `AXAR_AGENTS_STOPPED=1` (Settings → Secrets and variables → Actions → Variables)
  peatab kõik agendid kohe.
- Käivitada saavad ainult omanik/kaastöötajad ja lubatud agendibotid (`claude[bot]`, `chatgpt-codex-connector[bot]`).
  Võõra kommentaar ei käivita midagi; markeri kopeerimisega ei saa agendi sammu võltsida.
- Forkidest tulnud PR-e ei vaadata repo saladustega.
- Saladused eemaldatakse kõigest, mis mudelile läheb ja mis kommentaari postitatakse.
- Gemini töötab `--approval-mode plan` (ainult lugemine); kirjutab ainult kommentaare ja silte.
- Claude töötab mustand-PR-idega `claude/*` harudes. **Ükski agent ei ühenda ega avalda**: `main` on kaitstud
  (`products/axar-one/ops/BRANCH_PROTECTION.md`), ühendab ainult omanik.
- Ilma saladuseta (`GEMINI_API_KEY`, `CLAUDE_CODE_OAUTH_TOKEN`) töövoog lõpeb kohe ja midagi ei kutsuta.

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
5. Proovi: kirjuta issue #60 alla `/gemini audit` ja oota umbes 2–5 minutit vastust.

## Mida see ei tee

- Ei ühenda, ei avalda, ei tee makseid, ei kasuta tasulist API-t ilma omaniku eraldi loata.
- AION-i automaatset käivitamist teiste agentide poolt ei garanteeri: Codex reageerib inimese `@codex` käsule ja
  oma automaatsetele PR-ülevaatustele. Täisautomaatne AION vajaks OpenAI API võtit (tasuline → omaniku luba).
