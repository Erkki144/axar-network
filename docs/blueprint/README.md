# AXAR BLUEPRINT — indeks

Üks sisenemispunkt kõigile agentidele ja inimestele. **See fail ainult viitab**; sisu elab ühes kohas
(kanoniline allikas tabelis). Kui dokumendid on vastuolus, kehtib kood + testid, siis kanoniline dokument.
GitHub on kanoniline; Notion võib olla ainult lugemiseks peegel.

## 1. Reeglid agentidele

| Teema | Kanoniline allikas |
|---|---|
| Kõigi agentide reeglid, koostöö, handoff | [`AGENTS.md`](../../AGENTS.md), [`docs/agents/COLLABORATION.md`](../agents/COLLABORATION.md) |
| POS-i reeglid ja rahainvariandid | [`products/axar-pos/AGENTS.md`](../../products/axar-pos/AGENTS.md) |
| Agentide koordineerimine (claim, review, tõendid) | [ADR-0008](../../products/axar-one/architecture/adr/ADR-0008-agent-coordination.md) |
| AI on ainult nõuandev | [ADR-0007](../../products/axar-one/architecture/adr/ADR-0007-ai-advisory-only.md); teostus `products/axar-pos/axar_pos/proposals.py` |
| **Elupuu 2.0: mõõdetud nupu → õiguse → tabeli kaart, äriprotsess, puudujääkide register ja järjekord (#60)** | [`ELUPUU.md`](ELUPUU.md), andmed [`elupuu.json`](elupuu.json) (teeb `products/axar-pos/scripts/system_map.py`) |
| **CORE protokoll: P0/P1/P2 lünkade maatriks koodi ja testide tõenditega (#60)** | [`CORE.md`](CORE.md) |

## 2. Arhitektuur

| Teema | Kanoniline allikas |
|---|---|
| Süsteemi kontekst, moodulid, tarne-DAG | [`products/axar-one/architecture/`](../../products/axar-one/architecture/README.md) (01–13) |
| Otsused (ADR-0001…0016) | [`architecture/adr/`](../../products/axar-one/architecture/adr/); ADR-0001 = [`axar-pos/docs/ARCHITECTURE.md`](../../products/axar-pos/docs/ARCHITECTURE.md) |
| Ohumudel ja turvariskid | [`10-threat-model-sec0.md`](../../products/axar-one/architecture/10-threat-model-sec0.md) |
| Kassa olek: mis on tehtud vs plaanis, teekaart A–D | [`ARCHITECTURE_STATUS_2026-12-07.md`](../../products/axar-pos/docs/ARCHITECTURE_STATUS_2026-12-07.md) |
| Süsteemi inventuur, integratsioonimaatriks, tarneplaan | [`docs/AXAR_ONE_SYSTEM_INVENTORY.md`](../AXAR_ONE_SYSTEM_INVENTORY.md), [`INTEGRATION_MATRIX.md`](../INTEGRATION_MATRIX.md), [`DELIVERY_ROADMAP.md`](../DELIVERY_ROADMAP.md) |
| Kontori nõuded | [`BACKOFFICE_REQUIREMENTS_ET.md`](../BACKOFFICE_REQUIREMENTS_ET.md) |
| Turu-uuring (CompuCash jt), ilma kopeerimiseta | [`docs/discovery/`](../discovery/README.md) |
| **Rakenduste kaardid ja võrdlus AXAR ONE-ga (SCOUT teadmistehoidla)** | [`docs/discovery/scout/`](../discovery/scout/README.md) (`index.json`, `comparisons/`) |

## 3. Tooted

| Toode | Kood | Juhend |
|---|---|---|
| AXAR POS (kassa + kontor) | `products/axar-pos/` | [README](../../products/axar-pos/README.md), viilud `docs/SLICE_*.md` |
| AXAR BUILD (arenduse juhtpaneel, järjekord, mudelivärav) | `products/axar-build/` | [README](../../products/axar-build/README.md) |
| AXAR SCOUT (rakenduste analüüs, töövoogude mõõtmine, võrdlus AXAR ONE-ga; AXAR ONE iseskaneerimine) | `products/axar-scout/` | [README](../../products/axar-scout/README.md), [AGENTS](../../products/axar-scout/AGENTS.md) |
| AXAR ELAV (püsiv AI-olend arvutis: võimekuste kaart, südametunnistus, mälu, kompileeritud töövood; mudelist sõltumatu; #177) | `products/axar-elav/` | [README](../../products/axar-elav/README.md), [AGENTS](../../products/axar-elav/AGENTS.md) |
| Playwright MCP (brauser Claude'ile, Codexile, Geminile; Windows, Ubuntu, pilv) | `tools/playwright/`, `.mcp.json`, `.gemini/settings.json`, `.codex/config.toml` | [README](../../tools/playwright/README.md) |
| Agentide relee (Gemini/Claude/AION GitHubis) | `tools/agents/`, `.github/workflows/gemini.yml`, `claude.yml` | [COLLABORATION.md](../agents/COLLABORATION.md) |
| Veebileht (Next.js) | repo juur (`src/`, `package.json`) | juur-`AGENTS.md` (Next.js hoiatus) |

## 4. Operatsioonid ja turve

| Teema | Kanoniline allikas |
|---|---|
| `main` kaitse ja nõutud kontrollid | [`ops/BRANCH_PROTECTION.md`](../../products/axar-one/ops/BRANCH_PROTECTION.md) |
| Privaatseks muutmise mõju | [`ops/REPO_VISIBILITY_PRIVATE.md`](../../products/axar-one/ops/REPO_VISIBILITY_PRIVATE.md) |
| Varundus, migratsioonid, võtmete roteerimine | `products/axar-pos/docs/OPERATIONS_BACKUP.md`, `MIGRATIONS.md`, `runbooks/` |
| CI | `.github/workflows/` (axar-pos, axar-build, axar-scout, axar-elav, security, gemini, claude, agents) |
| Veebi keskkonnad (arendus / test = Preview / tootmine) ja tootmisjuurutus ainult omaniku kinnitusega | [`docs/deploy/README.md`](../deploy/README.md); `deploy-production.yml`; poliitika `tools/deploy/` (CI `security / deploy-policy`) |
| AXAR ONE brauseritestid moodulite kaupa (kassa, kontor, ladu, retseptuur, finantsid, töötajad, õigused, köök, offline) | [`tests_e2e/modules.json`](../../products/axar-pos/tests_e2e/modules.json); `pytest tests_e2e --axar-module=<moodul>`; `python tests_e2e/module_report.py` |

## 5. Ülesannete register ja otsused

- Ülesanded: GitHubi issue'd (omaniku suunised: **#60**, **#81**). Sildid vt [COLLABORATION.md](../agents/COLLABORATION.md).
- Omaniku avatud otsused: [`ARCHITECTURE_STATUS_2026-12-07.md`](../../products/axar-pos/docs/ARCHITECTURE_STATUS_2026-12-07.md) lõpp ja
  [`architecture/README.md`](../../products/axar-one/architecture/README.md) „Open owner decisions“.
