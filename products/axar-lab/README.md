# AXAR LAB — Base44 kui UX/UI prototüüpimise tööriist

**Staatus:** katse, 19.12. See ei ole toode ja ei ole ühegi AXAR toote sõltuvus.
**Põhimõte:** Base44 joonistab ja proovib kasutajaliidese ideid. AXAR hoiab raha-, lao- ja õigusreeglid.
Kasutusele võetud idee ehitatakse AXAR API peale ümber (`products/axar-pos/axar_pos/static/…`).
Base44 koodi tootesse ei kopeerita.

## 1. Mida kontrollisin (allikad)

| Allikas | Kuidas | Tulemus |
|---|---|---|
| npm `base44` CLI 0.3.13, `@base44/sdk` 0.8.67 | lähtekood loetud, CLI käivitatud isoleeritud kaustas | MIT; CLI vajab sisselogimist (`AUTH_REQUIRED`) |
| docs.base44.com (`llms.txt`, Apps API, billing, credits, PAT) | loetud 19.12 | allpool |
| Base44 MCP (omanik ühendas 19.12) | päris kasutus | töötab, vt §3 |
| github.com/base44/cli, /javascript-sdk, /skills | README-d | CLI, SDK ja agendioskused |

## 2. Faktid (tõendatud dokumentidest või koodist)

- **Ligipääsuviisid:** MCP (kasutusel), Apps API (`Authorization: Bearer <personal access token>`; PAT-i saab piirata ühe rakenduse ja *Read-only* õigusega), CLI (`base44 login` device-code OAuth, skoobid `apps:read apps:write sandbox:write`; CI-s `BASE44_ACCESS_TOKEN`).
- **Ülesande edastamine:** `edit_base44_app` / `POST /api/apps/{id}/chat/message`. Iga builder-AI käik maksab sõnumikrediidi.
- **Koodi lugemine ja testimine:** sandbox `read_file` / `run_command` / `grep`, `eject`; checkpoint'id on taastatavad.
- **GitHub:** kahesuunaline sünk (beeta) on alates **Builder** paketist (tasuline). Base44 vajaks sel juhul kirjutusõigust repole. **Seda ei kasuta.**
- **Tasuta pakett:** 25 sõnumikrediiti kuus, kuni 5 päevas, **kuni 5 rakendust** (piir on täis). Integratsioonikrediite 100.
- **Telemeetria:** CLI saadab PostHogi. Välja lülitamine: `BASE44_DISABLE_TELEMETRY=1`.
- **SDK `serverUrl` on seadistatav:** prototüüp töötab ka kohaliku asendusserveri vastu, ilma Base44 pilveta (§4).

## 3. Päris katse Base44-s (sünteetilised andmed)

- Uut rakendust luua ei saanud (tasuta paketi 5 rakenduse piir).
- Kasutasin tühja malli „untitled“ (`69d70363…`). Selles oli ainult mall ja `User`-olem. Teisi rakendusi ei puudutatud.
- Claude kirjutas failitööriistadega olemid `StockGroup`, `MenuGroup`, `MenuProduct` ja G2 lehe „Kassamenüüd ja müügitooted“. Builder-krediite see ei kulutanud.
  - sandboxis `npm run build` 0, `eslint` 0;
  - checkpoint `6b25e81f…`.
- Builder-AI-le saadeti üks ülesanne: „lisa otsinguväli“. Kulus **1 krediit**, checkpoint `6b25e8b2…`, commit `e2c610b`.
  - Builder muutis ainult `MenuLab.jsx` faili (+24/−2); build 0, lint 0.
- Kõik 6 faili toodi siia (`prototypes/menu-lab/`). Räsid on samad mis Base44 sandboxis (`SOURCE.md`).

**Sõltumatu ülevaatuse leid builderi koodis:**
- Otsing filtreerib ainult brauserisse laaditud lehte. Base44 enda reegel on, et otsing tehakse uue `filter()`-päringuga serveris.
- Suure kataloogi korral jääksid tooted leidmata. AXAR-is lahendas G1 sama probleemi serveriotsinguga (#200).
- Järeldus: Base44 väljund vajab alati sõltumatut kontrolli ega ole kohe tootevalmis.

**Kontrollimata:**
- Brauseriproov Base44 eelvaates. Eelvaade on `*.base44.app` alamdomeenis, nõuab sisselogimist ja see host pole siin lubatud.
- Omanik nägi eelvaadet Base44 kaardilt.

## 4. Kohalik ühilduvuskatse (kordamiseks, CI-s)

`npm ci && npm test` käivitab:

1. **compat** — päris `@base44/sdk` teeb samad päringud kui `MenuLab.jsx`, kuid kohaliku sünteetilise asendusserveri vastu (`lab/fake-base44.mjs`). Testid kontrollivad:
   - menüüd ja tooted loetakse õigesti;
   - üks tootekaart on mitmes menüüs ja koopiat ei teki;
   - AXAR-i laoseis ja müük on LAB-is **ainult loetavad**: kirjutus annab 403 ja andmed jäävad samaks;
   - tundmatu olem annab 404;
   - ilma LAB tokenita tuleb 401;
   - **kõik ühendused läksid ainult 127.0.0.1-le**.
2. **boundary**:
   - ükski `products/*` (v.a `axar-lab`) ei impordi Base44 paketti ega kutsu Base44 hosti;
   - prototüübid ei kasuta makseid, integratsioone, konnektoreid, service role'i ega saladusi;
   - negatiivne kontroll tõestab, et mõlemad reeglid tabavad istutatud rikkumise.

Mutatsioonid: „pearaamat kirjutatav“ → test 6 kukub; „Base44 impordi reegel kustutatud“ → negatiivne kontroll kukub. 2/2 tabatud.

## 5. Töövoog (ettepanek)

```
AION (ülesanne #60-s) → PRIME (prioriteet, vastuvõtutingimused)
  → Claude kirjutab LAB-ülesande ja sünteetilised andmed
  → Base44 (failitööriistad = 0 krediiti; builder-AI ainult siis, kui on vaja ideid; ≤ 5 krediiti päevas)
  → Claude toob koodi (räsid), käivitab boundary + compat + ülevaatuse
  → sõltumatu kontrollija (teine agent või PRIME) → draft PR, kus on ainult products/axar-lab/
  → kui idee võetakse kasutusele: eraldi AXAR PR, mis ehitab selle AXAR API peale, koos e2e testidega
```

**Mida Base44 ei saa:**
- kirjutusõigust GitHubi;
- pärisandmeid ega AXAR API-t;
- tootmiskeskkonda ega makseid;
- saladusi ega e-posti.

LAB rakendus ei tohi avaldada (`deploy`) ilma omaniku loata.

## 6. Omaniku otsused (valikulised)

1. Kas jätta Base44 MCP ühendus alles? Kui jah, on soovitatav **eraldi Base44 tööruum ainult AXAR LAB-ile**. Siis ei näe agent teisi rakendusi, näiteks „Rahva Toit POS“.
2. Kas lubada `untitled` nimetada ümber „AXAR LAB“-iks? Praegu nimi muutmata.
3. Tasuline pakett ei ole selle töövoo jaoks vajalik.
