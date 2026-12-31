# AXAR POS oma serveris

AXAR töötab sinu enda serveris. Pilveteenust ega Base44-t ei ole vaja.

Pakett sisaldab:
- kohtvõrgu HTTPS-i kohapealsele arvutile;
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

## Kohapealne arvuti restoranis (omaniku valik 19.12)

Server on väike arvuti restoranis. Kassad ja kontor ühenduvad sellega kohtvõrgus.
Interneti katkemine müüki ei peata.

**Kumb seadistus valida:**

| | Kohapealne arvuti (see juhend) | Kassa oma andmebaasiga (`AXAR_POS_EDGE_STATE`) |
|---|---|---|
| Sobib | lauad, mitu kassat, köögiekraan | üks iseseisev letikassa |
| Ilma internetita | kõik kassad näevad sama lauaarvet, tellimus jõuab kööki | ainult selle kassa enda müük; laudu ja teisi seadmeid ei näe |
| Vaja on | et kohtvõrk ja kohapealne arvuti töötaksid | et see kassa töötaks |

Kontrollitud brauseris nii, et iga ühendus väljapoole on kinni (`tests_e2e/test_venue_without_internet.py`, SQLite-iga): kaks kassat,
köök, makse ja serveri järsk seiskumine. Kaarditerminal vajab oma ühendust; seda see proov ei kata.

**Riistvara.** Soovitus, mitte mõõtmistulemus:
- minikompuuter;
- SSD;
- 8 GB mälu;
- juhtmega võrguühendus ruuterisse;
- UPS (katkematu toide). Elektrikatkestuse korral jõuab andmebaas siis korrektselt seiskuda.
- Varunduseks väline USB-ketas.

**Paigaldus:**
1. Paigalda Linux (nt Ubuntu Server LTS), Docker ja Docker Compose.
2. Käivita `sudo systemctl enable docker`, et AXAR tõuseks pärast voolukatkestust ise üles. Teenustel on `restart: unless-stopped`.
3. Anna arvutile ruuteris püsiv IP-aadress (DHCP-reserveering), näiteks `192.168.1.10`.
4. Käivita `./setup.sh`. Seejärel lisa `.env` faili rida `AXAR_LAN_NAMES=axar.lan 192.168.1.10`.
5. Käivita `docker compose --profile lan up -d --build`.
6. Käivita `./lan-cert.sh`. See loob faili `axar-kohtvork-root.crt` (avalik, mitte salajane).
7. Paigalda see sertifikaat igasse kassasse ja kontoriarvutisse usaldusväärse juursertifikaadina:
   - Android: Seaded → Turvalisus → Sertifikaadi installimine;
   - iPad: profiil, seejärel Üldine → Teave → Sertifikaatide usaldus;
   - Windows: `certmgr` → Usaldusväärsed juursertifitseerimisasutused.
8. Kassa avaneb aadressil `https://192.168.1.10/one/`, kontor aadressil `https://192.168.1.10/office/`.

**Miks HTTPS kohtvõrgus.** Kassa saadab sisselogimise ja seansi võtme igas päringus. Ilma HTTPS-ita saaks sama WiFi kasutaja need pealt kuulata.
Kontroll: `smoke.sh` kontrollid 13 ja 14. HTTPS töötab paigaldatud juursertifikaadiga ja seda ei usaldata ilma selleta.

**Kellaaeg.** Tšekid ja vahetuse sulgemine sõltuvad kellast. Hoia ajasünkroonimine sees (`timedatectl set-ntp true`).

**Öine varundus USB-kettale ja teise kohta:**
```sh
# crontab -e
15 3 * * * cd /opt/axar/products/axar-pos/deploy/selfhost && ./backup.sh && ./backup.sh drill && rsync -a backups/ /mnt/usb/axar/
```
- Kopeeri ainult kausta `backups/`. Fail `.env` samale kettale ei käi: see avab koopiad.
- Vähemalt kord nädalas vii koopia ka restoranist välja (teine USB-ketas koju või pilvekoopia).
- Tulekahju või varguse korral ei aita sama ruumi ketas.

**Kui arvuti läheb rikki:**
1. Võta uus arvuti ja tee paigaldussammud 1–5.
2. Too vana `.env` hoiukohast (seda hoiad koopiatest eraldi). Ilma võtmeta `AXAR_BACKUP_KEY` koopia ei avane.
3. Kopeeri viimane varukoopia (`.dump`, `.sha256`, `.manifest.json`) kausta `backups/`.
4. Käivita `./restore.sh backups/<fail>.dump`. See taastab andmed, võrdleb need tabel-tabelilt ja käivitab AXAR-i.
- Taastamist harjutab iga öö `drill`.

**Kontrollimata:** päris riistvara, UPS-iga seiskamine, sertifikaadi paigaldus päris tahvlitele ja WiFi koormus.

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
- Kopeeri `backups/` teise masinasse või kettale. Samas serveris olev koopia ei ole varukoopia.
- **Koopiad on krüpteeritud** võtmega `AXAR_BACKUP_KEY` (`.env`). Leitud või varastatud USB-kettalt ei saa andmeid lugeda. Muudetud, pooliku või võõra koopia taastamisest AXAR keeldub.
- **Võtme kaotamisel on koopiad kadunud**, neid ei ava keegi. Hoia `.env` koopiat koopiatest eraldi (nt paberil seifis või paroolihalduris).
- `.env` failis on ka `AXAR_POS_SECRET_KEY`. Ilma selleta ei saa salvestatud saladusi lugeda.
- Krüpteerimine ei kaitse serverit ennast: seal on andmebaas ja võti koos. Selleks krüpteeri serveri ketas (nt LUKS).

**Varem paigaldatud serveril** võtit veel ei ole ja koopiad on krüpteerimata. Võta see kasutusele nii:
1. Uuenda enne AXAR (`./update.sh`). Võti lisa alles pärast õnnestunud uuendust.
2. Käivita `docker compose --profile tools run --rm --no-deps backup newkey` ja lisa tulemus `.env` faili reana `AXAR_BACKUP_KEY=...`.
3. Käivita `./backup.sh && ./backup.sh drill` ja vii `.env` uus koopia hoiukohta.
4. Vanu koopiaid saab taastada käsuga `AXAR_PLAIN_BACKUP=1 ./restore.sh backups/<fail>.dump`. Kustuta need, kui neid enam vaja ei ole.

**Võtme vahetamine:** pane uus võti ette ja jäta vana alles: `AXAR_BACKUP_KEY=uus,vana`. Uued koopiad tehakse uuega, vanad avanevad vanaga.
- Ajastamine, näiteks cron igal ööl: `15 3 * * * /tee/selfhost/backup.sh && /tee/selfhost/backup.sh drill`.

## Uuendamine
```sh
git pull && ./update.sh
```
- Uus versioon ehitatakse valmis, kuni vana veel töötab. Seejärel AXAR peatub, tehakse varukoopia ja käivitub uus versioon.
- Kui uus versioon ei käivitu, pannakse vana versioon ja varukoopia andmed ise tagasi. Senine andmebaas jääb alles nimega `axar_before_<aeg>`.
- Tee uuendus siis, kui restoran on kinni: peatumise ajal kassad serverit ei kasuta.
- Ära uuenda käsuga `docker compose up -d --build`: see ei tee varukoopiat ega oska tagasi minna.
- Teegid paigaldatakse ainult faili `requirements.lock` järgi: iga teegi versioon ja faili räsi on kirjas. Kui allalaaditud fail erineb, jääb ehitamine pooleli ja vana versioon müüb edasi.
- Räsi ei kaitse selle eest, kui keegi muudab AXAR-i enda koodi GitHubis: uuendus ei ole veel allkirjastatud.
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
- Logid (`docker compose logs`): iga konteiner hoiab kuni 5 × 20 MB, vanem kustub ise. Säilitusaeg päevades ei ole määratud.
- Kui `Caddyfile` või `compose.yaml` uuendusega muutub, käivita pärast `./update.sh` ka
  `docker compose --profile lan up -d --force-recreate caddy-lan` (avaliku aadressi korral `--profile public` ja `caddy`).
  `update.sh` ise Caddyt ei uuenda.
  Uus konteiner alustab tühja logiga: vana logi, kus võis olla kassa seadmevõti, kustub.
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
| 9 | taastamisproov proovibaasi, tabel-tabelilt võrdlus; koopia on krüpteeritud, failid õigusega 600, ilma võtmeta ei avane |
| 10 | uuendamine: uus versioon töötab ja andmed on alles; ei alga, kui vana versioon ei oskaks krüpteeritud koopiat avada |
| 11 | vigane uus versioon, mis rikub ka andmeid: vana versioon ja õiged andmed on tagasi |
| 12 | asendatud andmebaas jääb alles |
| 13 | kohtvõrgu HTTPS töötab eksporditud juursertifikaadiga |
| 14 | kohtvõrgu HTTPS-i ei usaldata ilma juursertifikaadita |
| 15 | ükski saladus ei ilmu konteinerite logidesse |
| 16 | andmebaas ei kirjuta tagasi lükatud rida oma logisse |
| 17–18 | kui AXAR ei vasta, ei kirjuta Caddy logisse kassa seadmevõtit ega otsitut (kohtvõrk ja avalik) |
| 19 | image'is on täpselt need teegid ja versioonid, mis failis `requirements.lock` |

Ettevõtte TLS-i kontrolliva puhverserveri taga anna pip-ile CA build-saladusena:
`docker build --secret id=pip_ca,src=/tee/ca.crt ...`. Saladus ei jää image'isse.
