# AXAR ELAV — tuum

Püsiv AI-olend arvutis, mis töötab **võimekuste kaudu**, mitte ekraani ja hiirega. Mudel on vahetatav:
olendi saab elustada Claude'i, OpenAI, Gemini või kohaliku mudeliga. Kavand ja otsused: issue **#177**.

See on **etapi 0–1 tuum**: kõik kihid, mis ei sõltu platvormist ega mudelist. Ainult Pythoni standardteek,
töötab Windowsis ja Linuxis. Päris mudeleid siin veel ei kutsuta (testides on mock-mudel, 0 €).

## Mis on tuumas

| Kiht (#177) | Moodul | Mida teeb |
|---|---|---|
| Võimekuste kaart, odavaima tee redel | `capabilities.py` | võimekus = üks asi, mida tööriist oskab; kanalid `api → cli → keys → structure → pixels`, odavaim enne, järgmine ainult siis, kui eelmine ei tööta |
| Südametunnistus | `conscience.py` | omaniku reeglid (`fs.*` → luba / küsi / keela); **kõva põrand**: maksed, saatmine, jäädav kustutamine ja tasuline AI vajavad alati kinnitust ega ole reegliga mahavõetavad; peatamislüliti (`STOP` fail) võidab kõike |
| Kaks aju, eelarve | `models.py`, `budget.py` | ühtne `Model` liides; `Router` eelistab tasuta aju, tasuline ainult eelarve piires (vaikimisi 0 senti); `MockModel` testidele |
| Mälu | `memory.py` | üks SQLite fail omaniku kettal: kavatsused, iga toiming sündmusena, kompileeritud töövood, vigade raamatukogu, ootel toimingud |
| Tahe ja öövahetus | `being.py` | omanik ütleb kavatsuse (`want`), olend viib selle ise edasi (`run`, `run_open`) |
| Mõtle üks kord, tee tuhat korda | `being.py` | kui kavatsus õnnestus, saavad sammudest **kompileeritud töövoog**; järgmine kord korratakse ilma mudelikutseta (iga samm läbib ikka südametunnistuse); kui töövoog takerdub, õppetund salvestatakse ja olend mõtleb uuesti |
| Kaitse ekraanil oleva teksti eest | `being.py`, `models.py` | loetud sisu läheb mudelile märgiga `untrusted`; ettepanek, mis ei viita omaniku kavatsusele, lükatakse tagasi; ohtlik toiming jääb omanikku ootama |
| Tagasikerimine | `being.py`, `fs_tools.py` | iga toiming salvestab oma vastupidise sammu; `rewind(n)` töötab ka peatatuna |
| Liivakast | `fs_tools.py` | failivõimekused ainult `sandbox/` kaustas; `..`, absoluutsed ja Windowsi kettateed keelatud |

## Proovi

```
cd products/axar-elav
python -m axar_elav --home <kaust> demo      # kord 1: mõtleb (3 mudelikutset); kord 2: töövoog, 0 kutset
python -m axar_elav --home <kaust> status
python -m axar_elav --home <kaust> log       # mida tehti ja miks
python -m axar_elav --home <kaust> stop      # peatamislüliti
python -m axar_elav --home <kaust> rewind 1
python -m pytest -rA
```

## Järgmised sammud (#177)

1. Esimene päris ülesanne (omaniku otsus) → selle võimekused (nt Excel/CSV, veebivorm Playwrightiga).
2. Päris mudeliadapterid (kohalik Ollama; Claude/OpenAI ainult omaniku loa ja eelarvega).
3. Halduspaneel, ajastaja (öövahetus), Windows UI Automation, ressursijuht.
