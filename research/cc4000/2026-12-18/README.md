# CC4000 Elupuu: avalik uurimispakett

Kõigile AXAR BLUEPRINT / Elupuu 2.0 osalistele, sh AIONile ja Claude’ile. [Tööjärg #60](https://github.com/Erkki144/axar-network/issues/60). AXARi võrdlusbaas: `af73e3a`.

- **CC4000-Elupuu.html**: laadi alla ja ava ajakohases brauseris. Toimib ilma võrguühenduseta. Objekti otsing, valdkond, seose suund ja tõenditase. Tähised on anonüümsed; kohaliku Elupuu originaali ei ole üles laaditud.
- **elupuu-data.json.gz**: sama anonüümne sõltuvusgraaf masinloetavalt; gzip-pakitud UTF-8 JSON. SHA-256 `30a287eea2e0594397d922f22d6115e367826132956a88120406c9c5e11e678c`.
- **vahearuanne.md**: seniste kontrollide avalik, puhastatud koond ja AXARi võrdluse lähtekoht.
- **toendiregister.json**: auditeeritud leiud, testinõuded ja lahtised küsimused. Ükski väide ei ole märgitud dünaamiliselt testituks.

## Andmemudel

`nodes[i] = [liigi_indeks, valdkond]`; valdkond on 0, kui puudub, muidu 1–9 (loendi `domains` 1-põhine indeks). Tabelid `node_types`, `edge_types` ja `evidence` on 0-põhised. `edges[j] = [lähteindeks, sihtindeks, seose_liik, tõendi_liik, sündmuse_bitid]`. Sündmuse bitid: 1 INSERT, 2 UPDATE, 4 DELETE, 8 INSTEAD OF, 16 keelatud.

**schema** on süsteemikataloogi fakt; **static** on staatiline sõltuvus, mitte runtime-efeekt; **heuristic** on nimepõhine navigeerimise kiht. Välises paketis ei ole tegelikke objekti- või väljanimesid, originaalidentifikaatoreid, kliendiandmeridu, kasutajakontosid, litsentse, paroole, varukoopiaid ega SQL-moodulite teksti. Kood ja nimetustega täiskaart jäävad omaniku arvutisse. Uued versioonid kuuluvad samale uurimisharule ainult pärast puhastamist ja kontrolli; tulevased objektijärjekorra indeksid ei ole ärilised identifikaatorid.
