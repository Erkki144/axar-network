"""Start AXAR POS on this computer as a REAL till (not the demo).

    python scripts/start_real_till.py          (Windows: python scripts\\start_real_till.py)

Unlike the demo, nobody is trusted by a header. Instead:

* the office (http://127.0.0.1:8000/office/) needs the owner's password and
  a one-time code from an authenticator app;
* a till (http://127.0.0.1:8000/one/) is bound to ONE place and register by
  a one-time enrolment code from the office: the cashier never chooses it;
* staff sign in at the till with their own PIN.

First start: the owner account is created here (you type the password; the
TOTP secret is shown once - add it to Google Authenticator / Microsoft
Authenticator). Later starts reuse everything in the .axar-local folder next
to this project (secret key + database). Keep that folder private and never
commit it. Payments stay SIMULATED; nothing here talks to a bank or terminal.
"""

from __future__ import annotations

import base64
import os
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".axar-local"
KEY_FILE = LOCAL / "secret.key"
DB_FILE = LOCAL / "kassa.db"
HOST, PORT = "127.0.0.1", 8000


def secret_key() -> str:
    LOCAL.mkdir(exist_ok=True)
    if not KEY_FILE.exists():
        KEY_FILE.write_text(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())
    return KEY_FILE.read_text().strip()


def main() -> None:
    env = {k: v for k, v in os.environ.items() if k != "AXAR_POS_DEMO_IDENTITY"}
    env.update({"AXAR_POS_SECRET_KEY": secret_key(), "AXAR_POS_DATABASE_URL": f"sqlite:///{DB_FILE.as_posix()}",
                "AXAR_POS_SEED_DEMO": "1"})          # sample place, registers and menu to start with
    os.environ.clear(); os.environ.update(env)
    sys.path.insert(0, str(ROOT))
    from sqlalchemy import select

    from axar_pos.config import Settings
    from axar_pos.db import init_db, make_engine, seed_demo
    from axar_pos.models import StaffRole

    factory = init_db(make_engine(env["AXAR_POS_DATABASE_URL"], local_key=Settings.from_env().local_key))
    seed_demo(factory)
    with factory() as s:
        has_owner = s.scalar(select(StaffRole.id).where(StaffRole.tenant_id == "demo", StaffRole.role == "owner"))
    if not has_owner:
        print("\n=== Esimene käivitus: loome omaniku konto ===")
        print("Parool vähemalt 12 märki. Kassa PIN-i võib jätta tühjaks (Enter).\n")
        subprocess.run([sys.executable, "-m", "axar_pos.cli", "bootstrap", "--tenant", "demo",
                        "--tenant-name", "Demo kohvik", "--owner-name", "Omanik", "--login", "omanik"],
                       cwd=ROOT, env=env, check=True)
        print("\nLisa ülal näidatud TOTP saladus autentimisrakendusse KOHE - seda ei näidata uuesti.")
    print(f"""
=== AXAR POS töötab (päris sisselogimine, maksed simuleeritud) ===
Kontor: http://{HOST}:{PORT}/office/   ettevõte: demo · kasutaja: omanik · parool · kood rakendusest
  1. Töötajad -> Lisa töötaja: nimi, roll ja PIN (või lase PIN luua) ning kassad, kus ta töötab.
  2. Seadmed -> Seo uus seade: nimi (nt "Kassa 1 arvuti") ja kassa -> Loo sidumiskood.
Kassa:  http://{HOST}:{PORT}/one/      sisesta sidumiskood üks kord; edaspidi ainult teenindaja PIN.
Peatamiseks: Ctrl+C
""")
    import uvicorn
    uvicorn.run("axar_pos.main:app", host=HOST, port=PORT)


if __name__ == "__main__":
    main()
