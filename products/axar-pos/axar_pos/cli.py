"""Local admin CLI (owner database connection; run on the server, never exposed).

    python -m axar_pos.cli gen-secret-key
    python -m axar_pos.cli bootstrap --tenant demo --tenant-name "Demo kohvik" \
        --owner-name "Omanik" --login owner
    python -m axar_pos.cli enroll-code --tenant demo --location POOD1 --register KASSA1 --name "Kassa 1"
    python -m axar_pos.cli new-local-key --out /etc/axar/till.key
    python -m axar_pos.cli encrypt-local-db          (the till is stopped)

Passwords are read with getpass (or AXAR_POS_BOOTSTRAP_PASSWORD / _PIN for
automated test setups). Secrets are printed ONCE to this terminal only.
"""

from __future__ import annotations

import argparse
import base64
import getpass
import os
import secrets
import sys
from pathlib import Path

from sqlalchemy import select

from . import auth, authority, local_key
from .config import Settings
from .db import init_db, make_engine
from .models import Location, Register, StaffRole


def _factory(settings: Settings):
    return init_db(make_engine(settings.admin_database_url or settings.database_url, local_key=settings.local_key))


def _secret(prompt: str, env: str, required: bool = True) -> str | None:
    if os.environ.get(env):
        return os.environ[env]
    if not required:
        if not sys.stdin.isatty():  # non-interactive setup: optional secret skipped
            return None
        value = getpass.getpass(f"{prompt} (Enter = none): ")
        return value or None
    first = getpass.getpass(f"{prompt}: ")
    if getpass.getpass(f"{prompt} again: ") != first:
        sys.exit("values do not match")
    return first


def cmd_gen_secret_key(_args, _settings) -> None:
    print(base64.urlsafe_b64encode(secrets.token_bytes(32)).decode())


def cmd_new_local_key(args) -> None:
    try:
        local_key.create(args.out)
    except OSError as e:
        sys.exit(f"the key was not made: {e.strerror}: {args.out}")
    print(f"key written to {args.out}. Set {local_key.ENV} to it, and keep a copy in another place: without the key "
          "the till's database can not be opened by anyone.")


def cmd_encrypt_local_db(_args, settings: Settings) -> None:
    if settings.local_key is None:
        sys.exit(f"set {local_key.ENV} first (python -m axar_pos.cli new-local-key --out FILE)")
    file = local_key.database_file(settings.database_url)
    try:
        done = local_key.encrypt(file, settings.local_key)
    except local_key.LocalKeyError as e:
        sys.exit(str(e))
    print(f"{file} is encrypted now; every row was compared." if done else f"{file} was encrypted already.")


def cmd_authority_public_key(_args, settings: Settings) -> None:
    """For AXAR_POS_CENTRAL_PUBLIC_KEY on each till (not a secret)."""
    if not settings.secret_key:
        sys.exit("AXAR_POS_SECRET_KEY must be set")
    print(authority.public_key(settings.secret_key))


def cmd_bootstrap(args, settings: Settings) -> None:
    if not settings.secret_key:
        sys.exit("AXAR_POS_SECRET_KEY must be set (python -m axar_pos.cli gen-secret-key)")
    password = _secret("Owner password (min 12 characters)", "AXAR_POS_BOOTSTRAP_PASSWORD")
    pin = _secret("Owner till PIN (4 digits)", "AXAR_POS_BOOTSTRAP_PIN", required=False)
    with _factory(settings)() as s:
        st, secret = auth.bootstrap_owner(
            s, tenant_id=args.tenant, tenant_name=args.tenant_name or args.tenant, owner_name=args.owner_name,
            login=args.login, password=password, pin=pin, box=auth.SecretBox(settings.secret_key),
            now=settings.clock(), pepper=auth.pin_pepper(settings.secret_key))
    print(f"owner staff id: {st.id}")
    print(f"TOTP secret (add to an authenticator app now, shown once): {secret}")
    print(auth.provisioning_uri(secret, f"{args.tenant}:{args.login}"))


def cmd_enroll_code(args, settings: Settings) -> None:
    with _factory(settings)() as s:
        loc = s.scalar(select(Location).where(Location.tenant_id == args.tenant, Location.code == args.location))
        if loc is None:
            sys.exit("location not found")
        reg = None
        if args.register:
            reg = s.scalar(select(Register).where(Register.tenant_id == args.tenant, Register.code == args.register))
            if reg is None:
                sys.exit("register not found")
        owner_id = s.scalar(select(StaffRole.staff_id).where(StaffRole.tenant_id == args.tenant,
                                                             StaffRole.role == "owner"))
        if owner_id is None:
            sys.exit("bootstrap an owner first")
        who = auth.Principal(tenant_id=args.tenant, tenant_name="", staff_id=owner_id, staff_name="cli",
                             roles=frozenset({"owner"}), kind="admin", mfa=True)
        ec, code = auth.create_enrollment_code(s, who, location_id=loc.id, register_id=reg.id if reg else None,
                                               device_name=args.name, now=settings.clock())
    print(f"enrolment code (single use, until {ec.expires_at:%H:%M} UTC): {code}")


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="axar_pos.cli")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("gen-secret-key")
    sub.add_parser("authority-public-key")
    b = sub.add_parser("bootstrap")
    b.add_argument("--tenant", required=True)
    b.add_argument("--tenant-name")
    b.add_argument("--owner-name", required=True)
    b.add_argument("--login", required=True)
    e = sub.add_parser("enroll-code")
    e.add_argument("--tenant", required=True)
    e.add_argument("--location", required=True)
    e.add_argument("--register")
    e.add_argument("--name", required=True)
    k = sub.add_parser("new-local-key")
    k.add_argument("--out", required=True, type=Path)
    sub.add_parser("encrypt-local-db")
    args = p.parse_args(argv)
    if args.cmd == "new-local-key":                 # before the settings, which would look for the key
        return cmd_new_local_key(args)
    try:
        settings = Settings.from_env()
    except local_key.LocalKeyError as e:
        sys.exit(str(e))
    {"gen-secret-key": cmd_gen_secret_key, "bootstrap": cmd_bootstrap,
     "enroll-code": cmd_enroll_code, "authority-public-key": cmd_authority_public_key,
     "encrypt-local-db": cmd_encrypt_local_db}[args.cmd](args, settings)


if __name__ == "__main__":
    main()
