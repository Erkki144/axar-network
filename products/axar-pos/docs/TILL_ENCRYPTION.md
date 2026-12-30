# Kassa andmete krüpteerimine (F204, #212)

Kehtib kassale, millel on **oma andmebaas** ja mis müüb ka ilma keskserverita (`AXAR_POS_EDGE_STATE`). Mitme kassaga kohapealse serveri andmebaas on PostgreSQL; seal krüpteeri serveri ketas (nt LUKS).

## Mida see annab

| Olukord | Kaitse |
|---|---|
| Keegi kopeerib andmebaasi faili või kausta | ei saa midagi lugeda |
| Varastatakse ketas, võti on **samal** kettal | kaitset ei ole |
| Varastatakse ketas, võti on **arvuti turvakiibis (TPM)** | ei saa midagi lugeda |
| Varastatakse terve töötav või ise käivituv kassa | failid avanevad; kaitsevad PIN ja seadme tühistamine kontoris |

Seepärast: võta kassa vargusel **kohe** seade kontoris maha ja anna selle kassa kasutajatele uued PIN-id.

Krüpteeritud on kogu SQLite'i andmebaas (SQLCipher, AES-256) ja identiteedifail, milles on seadme tõend ja kassa võti.

## Reeglid

- Võti on eraldi failis (`AXAR_POS_LOCAL_KEY_FILE`). Kui see on andmebaasi kaustas või selle alamkaustas, kassa ei käivitu.
- **Võtme kaotamisel on kassa andmed kadunud**, ka müügid, mis ei jõudnud veel keskserverisse. Hoia võtme koopiat mujal, mitte kassas.
- Puuduva või vale võtmega kassa ei käivitu, ütleb põhjuse ega muuda ühtki faili. Tühja andmebaasi asemele ei teki.
- Ilma selle seadistuseta töötab kassa nagu varem, krüpteerimata.

## Uus kassa

```sh
python -m axar_pos.cli new-local-key --out /etc/axar/till.key
export AXAR_POS_LOCAL_KEY_FILE=/etc/axar/till.key
```

Edasi käib seadistus nagu ikka: kood kontorist ja PIN.

## Kassa, mis juba töötab

1. Vaata, et kõik müügid on keskserverisse jõudnud, ja **peata kassa**.
2. Tee kassa kaustast koopia. See koopia on krüpteerimata: kustuta see pärast 5. sammu.
3. Loo võti ja määra `AXAR_POS_LOCAL_KEY_FILE` nagu uues kassas.
4. Käivita `python -m axar_pos.cli encrypt-local-db`. See võrdleb kõik read ja vahetab faili alles siis, kui koopia on täpselt sama. Katkestuse korral jääb vana fail alles ja käsku võib korrata.
5. Käivita kassa ja tee proovimüük.

Kui kassa jäi kogemata tööle, ei lähe müük vaikselt kaduma: kas käsk keeldub või saab vana protsess vea.

SSD-kettale võib vana faili jälgi alles jääda. Kui see on oluline, krüpteeri kogu ketas või alusta uue kettaga.

## Võti turvakiibis (Linux, systemd)

```sh
systemd-creds encrypt --with-key=tpm2 --name=till.key /etc/axar/till.key /etc/axar/till.cred
```

Teenuse failis:

```ini
[Service]
LoadCredentialEncrypted=till.key:/etc/axar/till.cred
Environment=AXAR_POS_LOCAL_KEY_FILE=%d/till.key
```

Kontrolli, et kassa käivitub, vii `till.key` koopia hoiukohta ja kustuta see kassast.

**Seda jaotist ei ole päris seadmes proovitud.** Windowsis TPM-i ega DPAPI tuge veel ei ole; seal kasuta BitLockerit ja hoia võti teises kaustas, mida loeb ainult kassa kasutaja.

## Tagasi krüpteerimata andmebaasile

Käsku selleks ei ole. Vana versioon krüpteeritud faili ei ava. Kui on vaja tagasi minna, saada müügid keskserverisse, tühista seade kontoris ja seadista kassa uuesti koodiga.

## Kontrollid

`tests/test_local_encryption.py` ja `tests_e2e/test_edge_encryption_ui.py`.
