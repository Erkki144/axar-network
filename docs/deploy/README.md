# Veebilehe keskkonnad ja tootmisse juurutamine

Kehtib juurkausta Next.js veebilehele (Verceli projekt). AXAR ONE (`products/axar-pos`) ja teised tooted
Vercelisse ei lähe.

| Keskkond | Kus | Kuidas sinna jõuab | Kinnitus |
|---|---|---|---|
| **Arendus** | oma masin: `npm run dev` (vajadusel `vercel env pull` → Verceli *Development* muutujad) | ise | — |
| **Test** | Verceli *Preview* (iga haru ja PR, SSO-kaitsega URL) | automaatselt push'iga, kui veebi failid muutusid | — |
| **Tootmine** | Verceli *Production* | **ainult** töövoog `deploy-production` | **omanik**, GitHubi keskkond `production` |

Hobby paketis eraldi Verceli keskkondi (custom environments) luua ei saa (limiit 0), seepärast on test = Preview.

## Kuidas see on tagatud

1. `vercel.json` → `git.deploymentEnabled.main: false`: push või merge `main`-i **ei juuruta** enam tootmisse.
   Teiste harude Preview jääb alles.
2. `vercel.json` → `ignoreCommand` on lubatud failide nimekiri (`src`, `public`, `data`, `package*.json`,
   Next/TS/PostCSS/ESLint konfig, `vercel.json`): kui need ei muutunud, Preview'd ei ehitata (`products/`, `docs/`,
   `tools/`, `.github/` jt muudatused ei käivita Verceli ehitust).
3. `.github/workflows/deploy-production.yml`:
   - käivitub ainult käsitsi (*Run workflow*, haru `main`) ja vajab täielikku commit'i SHA-d;
   - `production-verify` kontrollib, et SHA on `main`-is, et `vercel.json` poliitika kehtib selles commit'is ja et
     **kõik** selle commit'i CI kontrollid on rohelised (`tools/deploy/check_green.py`);
   - `production-deploy` kasutab GitHubi keskkonda `production` → jääb ootama **omaniku kinnitust**; alles siis
     `vercel pull` → `vercel build --prod` → `vercel deploy --prebuilt --prod` täpselt sellest SHA-st.
   - `VERCEL_TOKEN` on ainult `production` keskkonna saladus; ükski teine töövoog seda kätte ei saa.
4. `security` CI töö `deploy-policy` (`tools/deploy/check_policy.py` + testid) kukub, kui keegi lülitab automaatse
   tootmisjuurutuse tagasi sisse, lisab mõnda teise töövoogu `vercel --prod`/`promote`/`VERCEL_TOKEN` või muudab
   tootmise töövoo automaatseks või kinnituseta.
5. Agentidele (`AGENTS.md`): ei käivita `deploy-production`-it, `vercel --prod`-i, promote'i ega rollback'i; ei loo
   Verceli tokeneid.

## Omaniku ühekordne seadistus (~10 min, pärast selle PR-i ühendamist)

1. **GitHub → Settings → Environments → New environment** `production`:
   - *Required reviewers*: Erkki144 (ainult omanik);
   - *Deployment branches and tags*: *Selected branches* → `main`.
2. **Vercel → Account Settings → Tokens**: loo token (aegumisega), lisa see `production` keskkonda
   **Environment secret** `VERCEL_TOKEN`. Mitte repo saladuseks.
3. Samasse keskkonda **Environment variables**: `VERCEL_ORG_ID` ja `VERCEL_PROJECT_ID`
   (Vercel → projekt → Settings → General; või `vercel link` järel `.vercel/project.json`).
4. Soovituslik: Vercel → projekt → Settings → Environments → Production → *Auto-assign Custom Production Domains*
   välja — siis ka käsitsi tehtud tootmisjuurutus läheb domeenile alles pärast **Promote** nuppu.

## Tootmisse juurutamine

1. GitHub → Actions → **deploy-production** → *Run workflow* (haru `main`) → kleebi SHA.
2. `production-verify` peab olema roheline; `production-deploy` ootab → **Review deployments → Approve**.
3. Tulemuse URL on töö kokkuvõttes. Tagasivõtt: Vercel → Deployments → eelmine tootmisjuurutus → *Instant Rollback*
   (ainult omanik).

## Kontroll pärast ühendamist

Järgmine `main`-i merge ei tohi Vercelis tekitada *Production* juurutust (Vercel → Deployments, filter
Production). Kui tekib, on `vercel.json` poliitika rikutud — anna teada issue's.
