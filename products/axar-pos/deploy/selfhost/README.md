# AXAR POS oma serveris

AXAR töötab sinu enda serveris. Pilveteenust ega Base44-t ei ole vaja.

Pakett sisaldab:
- PostgreSQL 16;
- AXAR-i (kassa, kontor, köök);
- varundust ja taastamise proovi.

Kõik on tasuta tarkvara.

## Mida on vaja
- Linuxi server või arvuti, kus on Docker ja Docker Compose.
  - Restoranis sobib väike arvuti kohtvõrgus.
  - Mitme koha keskserveriks sobib virtuaalserver.
- Soovitus: 2 protsessorituuma, 4 GB mälu ja 40 GB SSD.
  - Seda pole veel mõõdetud.
  - Koormustest tuleb teha enne pilooti.

## Esimene käivitus
```sh
cd products/axar-pos/deploy/selfhost
./setup.sh                      # loob .env juhuslike paroolide ja võtmega (õigus 600)
docker compose up -d --build    # andmebaas + AXAR, migratsioonid jooksevad käivitusel
docker compose run --rm app python -m axar_pos.cli bootstrap \
  --tenant minu --tenant-name "Minu Restoran OÜ" --owner-name "Omanik" --login omanik
```
- `bootstrap` küsib parooli ja näitab TOTP saladust ainult üks kord. Lisa see kohe autentimisrakendusse.
- Kontor avaneb aadressil `http://127.0.0.1:8000/office/`, kassa aadressil `http://127.0.0.1:8000/one/`.

## Ligipääs teistest seadmetest
Vaikimisi kuulab AXAR ainult serveri enda aadressi `127.0.0.1`. Teised seadmed pääsevad ligi kahel viisil.
- **Kohtvõrk või VPN (soovitatav restoranis):**
  - näiteks WireGuard või Tailscale;
  - kassad ühenduvad läbi VPN-i;
  - porti ei avata internetti.
- **Avalik HTTPS:**
  - lisa `.env` faili `AXAR_DOMAIN=kassa.sinudomeen.ee`;
  - suuna domeeni DNS serveri IP-le;
  - käivita `docker compose --profile public up -d`;
  - Caddy hangib Let's Encrypti sertifikaadi ise.
  - **Pole testitud:** vajab päris domeeni.

Porti 8000 ei avata kunagi otse internetti.

## Varundus
```sh
./backup.sh           # backups/axar-<aeg>.dump + .sha256 + .manifest.json
./backup.sh drill     # taastab viimase varukoopia proovibaasi, võrdleb tabel-tabelilt, kustutab proovibaasi
```
- Varundus on järjepidev ka siis, kui kassad samal ajal müüvad: pg_dump ja manifest loevad sama hetktõmmist.
- Kopeeri `backups/` ja `.env` teise masinasse või kettale. Samas serveris olev koopia ei ole varukoopia.
- Ilma `.env` failita (`AXAR_POS_SECRET_KEY`) ei saa salvestatud saladusi lugeda.
- Ajastamine, näiteks cron igal ööl: `15 3 * * * /tee/selfhost/backup.sh && /tee/selfhost/backup.sh drill`.

## Uuendamine
```sh
git pull && docker compose up -d --build   # uus versioon migreerib käivitusel
```
- Enne uuendamist käivita `./backup.sh`.
- Andmemigratsioonid vaatab inimene enne üle (`docs/MIGRATIONS.md`).

## Turvalisus
- Kõik saladused on ainult `.env` failis. See ei lähe gitti (`.gitignore`) ega Dockeri image'isse (`.dockerignore`).
- Rakendus töötab profiiliga `pilot`. Ebaturvalise seadistuse korral (sama andmebaasikasutaja, puuduv võti, demo-identiteet) keeldub see käivitumast.
- Päringud käivad rolliga `axar_app`:
  - see ei ole superkasutaja;
  - sellel puudub BYPASSRLS;
  - see ei oma ühtki tabelit.
  Seetõttu kehtib igale päringule PostgreSQL-i reataseme turve.
- Konteiner töötab tavakasutajana (uid 10001).
- Maksed on simuleeritud. Päris terminali ühendamine vajab omaniku eraldi luba.

## Kontroll: `./smoke.sh`
`./smoke.sh` ehitab ja käivitab eraldiseisva koopia (oma nimi, port 18000, ajutised saladused) ja kustutab selle lõpus.

| # | Kontroll |
|---|---|
| 1 | `/health` 200 |
| 2 | port on seotud ainult 127.0.0.1-ga |
| 3 | `axar_app`: pole superkasutaja, puudub BYPASSRLS, omab 0 tabelit |
| 4 | migratsioonid on ühel peal |
| 5 | `pilot` keeldub käivitumast, kui omaniku ja rakenduse ühendus on sama |
| 6 | omaniku loomine CLI-ga |
| 7 | andmed püsivad üle `down`/`up` |
| 8 | varundus kontrollsummaga |
| 9 | taastamisproov proovibaasi, tabel-tabelilt võrdlus |
| 10 | ükski saladus ei ilmu konteinerite logidesse |

Ettevõtte TLS-i kontrolliva puhverserveri taga anna pip-ile CA build-saladusena:
`docker build --secret id=pip_ca,src=/tee/ca.crt ...`. Saladus ei jää image'isse.
