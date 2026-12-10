# AXAR SCOUT — reeglid agentidele (Claude, Codex/AION, Gemini)

Loe enne: juur-`AGENTS.md`, [`README.md`](README.md), [`docs/agents/COLLABORATION.md`](../../docs/agents/COLLABORATION.md).

1. **Ainult lubatud süsteemid.** Uue sihtmärgi jaoks peab omanik issue's kinnitama aluse (oma süsteem, tootja avalik demo,
   kirjalik luba) ja keskkonna. Ilma `authorization`-ita või production-keskkonnas SCOUT ei käivitu — ära muuda seda kontrolli.
2. **Vaikimisi ainult lugemine** (`read_only`). `demo_writes` ainult local/demo/test keskkonnas ja ainult kirjeldatud töövoogudes.
3. **Paroolid ainult keskkonnamuutujates** (`${ENV:NIMI}`), mitte sihtmärgi failis, issue's, PR-is ega promptis.
4. **Ära kopeeri teise süsteemi sisu**: kaardil on ainult struktuur. Teiste süsteemide ekraanipildid ei lähe avalikku hoidlasse
   (`publish` ainult `basis: own`).
5. **Tõendid**: viita `docs/discovery/scout/<id>/<run>/run.json`-ile, commit SHA-le, CI lingile ja testide arvule.
6. Interaktiivseks uurimiseks on Playwright MCP (`tools/playwright/README.md`); korduvaks ja võrreldavaks tööks kasuta
   SCOUT-i käsurida, et tulemus jääks teadmistehoidlasse.
7. **SCOUT kohandub AXAR ONE-ga, mitte vastupidi** (omanik 08.12). Testimise pärast ei looda uusi kassa- ega kontorivaateid
   ega muudeta disaini; kasutajale nähtavaid pealkirju või nuppe ei lisata. Ekraan tuvastatakse olemasolevatest tunnustest:
   valitud menüüpunkt/sakk (`aria-current`, `aria-selected`), `data-testid`, `aria-label`-iga piirkonnad, `id`. Kui tehnilist
   tunnust tõesti napib, lisa nähtamatu `data-testid` eraldi väikeses PR-is koos põhjendusega — mitte nähtavat elementi.
8. Puuduvad võimekused → olemasolevad issue'd (#60 tööjärjekord), mitte uus paralleelne backlog.
