# Playwright MCP — brauser kõigile AXAR-i agentidele

Üks käivitaja, mida kasutavad **Claude Code, Codex (AION), Gemini CLI ja inimesed**, Windowsis, Ubuntus, macOS-is ja
Claude'i pilvekeskkonnas. Ühiskonfiguratsioonis pole ühegi masina failiteed: brauser leitakse käivitamisel.

| Fail | Mida teeb |
|---|---|
| [`mcp-launch.mjs`](mcp-launch.mjs) | käivitab `@playwright/mcp` (versioon kinnitatud, praegu `0.0.86`) ja leiab brauseri; `--doctor` näitab otsust |
| [`mcp-smoke.mjs`](mcp-smoke.mjs) | **tõend**: MCP-protokolli kaudu avab lehe, liigub menüüs, vajutab nuppe, täidab ja saadab vormi, teeb ekraanipildi |
| [`mcp-launch.test.mjs`](mcp-launch.test.mjs) | brauseri leidmise testid Windowsi, Ubuntu, macOS-i ja pilve kaustastruktuuriga (`node --test`) |
| [`fixture/demo-app.html`](fixture/demo-app.html) | väike võrguta proovirakendus: menüü, 3 ekraani, vorm, tabel, dialoog |

## Agentide konfiguratsioon (kõik hoidlas)

| Agent | Fail | Märkus |
|---|---|---|
| Claude Code | [`/.mcp.json`](../../.mcp.json) | projekti server; esimesel käivitusel küsib Claude Code kinnitust |
| Gemini CLI | [`/.gemini/settings.json`](../../.gemini/settings.json) | `mcpServers.playwright` |
| Codex / AION | [`/.codex/config.toml`](../../.codex/config.toml) | Codex loeb projekti faili ainult usaldatud projektis; muidu kopeeri plokk `~/.codex/config.toml`-i |

Kõik käivitavad sama käsu **hoidla juurest**: `node tools/playwright/mcp-launch.mjs`. GitHubi töövoogudes
(`gemini.yml`, `claude.yml`) MCP-d ei ole; seal kasutavad agendid SCOUT-i käsurida (`products/axar-scout`) ja CI-d.

## Brauseri valik (järjekorras)

1. `AXAR_BROWSER_EXECUTABLE` — käsitsi määratud fail (iga OS).
2. Playwrighti Chromium: `PLAYWRIGHT_BROWSERS_PATH`, muidu OS-i vaikekaust
   (Windows `%LOCALAPPDATA%\ms-playwright`, Ubuntu `~/.cache/ms-playwright`, macOS `~/Library/Caches/ms-playwright`); uusim versioon.
3. Paigaldatud Google Chrome / Chromium / Microsoft Edge tavapärases kohas.
4. Muidu Playwrighti vaikimisi brauser (siis: `npx playwright install chromium`).

Ilma ekraanita Linuxis (pilv, CI) käib brauser nähtamatult (`--headless`); `AXAR_MCP_HEADED=1` / `AXAR_MCP_HEADLESS=1`
sunnivad. `--no-sandbox` ainult siis, kui protsess töötab Linuxis root-kasutajana (konteiner). Ekraanipildid ja
lehe hetktõmmised lähevad kausta `.playwright-mcp/` (git ignoreerib). `AXAR_MCP_ALLOWED_ORIGINS` piirab lubatud saite.

## Esmane seadistus

**Windows** (PowerShell) või **Ubuntu** (bash), hoidla juurest:

```bash
node --version                         # 20+ (22 soovitatud)
npx -y playwright@1.63.0 install chromium   # Ubuntu: lisa --with-deps (vajab sudo)
node tools/playwright/mcp-launch.mjs --doctor
node tools/playwright/mcp-smoke.mjs    # peab lõppema: "passed":7,"failed":0
```

Esimene `npx` laadib MCP paketi alla (umbes 30 s); kui agent annab käivitamisel ajalõpu, käivita enne
`npx -y @playwright/mcp@0.0.86 --version`. Claude'i pilvekeskkonnas on Chromium juba olemas (`/opt/pw-browsers`).

## Tõendid

- Pilvekonteiner (Linux, root, ilma ekraanita), 08.12.2026: `mcp-smoke.mjs` → 7/7 sammu läbitud, Playwright MCP 0.0.86 /
  Playwright 1.66 alpha, Chromium 1243; ekraanipilt 30 KB. Käivitaja testid: 5/5.
- Windows ja Ubuntu: CI töö `axar-scout / scout-test` (`windows-2025`, `ubuntu-24.04`) käivitab samad käsud igal PR-il.
  Kohaliku Windowsi/Ubuntu masina tulemust ei ole siin veel nähtud — käivita ülal olev neljarealine kontroll.
