"""PostgreSQL backup, restore and restore verification (SEC-2, #34).

    python -m axar_pos.backup dump    --out /backups/axar-20261125.dump
    python -m axar_pos.backup restore --dump /backups/axar-20261125.dump   # into an EMPTY database
    python -m axar_pos.backup verify  --dump /backups/axar-20261125.dump   # restored == backed up?
    python -m axar_pos.backup newkey                                       # a key for AXAR_POS_BACKUP_KEY

The first three use the OWNER (admin) connection from ``AXAR_POS_ADMIN_DATABASE_URL``
(the target database for restore/verify). Credentials go to ``pg_dump`` /
``pg_restore`` through libpq environment variables, never on the command line
(where any local user could read them with ``ps``).

A dump is three files: ``X.dump`` (pg_dump custom format, includes RLS policies
and grants), ``X.dump.sha256`` and ``X.dump.manifest.json`` (alembic revision +
a content fingerprint of every table). ``restore`` refuses a dump whose
checksum does not match, and a target that is not empty. ``verify`` proves the
restored database has exactly the same content as the original at backup time.

With ``AXAR_POS_BACKUP_KEY`` set, the dump and its manifest are written only
encrypted (F202): AES-256-GCM in chunks, a key of its own for every file, so a
copied backup folder tells nothing and a changed, shortened or swapped file is
refused before anything is restored. Several keys may be given, separated by
commas: the first one encrypts, all of them open. WITHOUT THE KEY AN ENCRYPTED
BACKUP IS LOST; keep a copy of it apart from the backups (see
docs/OPERATIONS_BACKUP.md). This module never uploads anything.
"""

from __future__ import annotations

import argparse
import base64
import binascii
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess  # nosec B404
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

APP_ROLE = "axar_app"
_IDENT = re.compile(r"[a-z_][a-z0-9_]{0,62}")
# Row count + md5 of all rows (as text, in a stable order) of one table.
_FINGERPRINT_SQL = ("SELECT count(*), md5(coalesce(string_agg(x::text, E'\\n' ORDER BY x::text), '')) "
                    'FROM public."{table}" x')


# An encrypted file: MAGIC, 8 bytes that name the key, 16 random bytes, then the content in chunks of CHUNK
# bytes, each with its 16-byte GCM tag. The nonce is the chunk's number plus "this is the last one", so a chunk
# can not be moved, dropped or added; the header and the file's purpose are authenticated with every chunk.
MAGIC = b"AXARBK1\n"                           # update.sh looks for this name: does a version know encrypted backups
KEY_ENV = "AXAR_POS_BACKUP_KEY"
CHUNK = 1 << 20
_TAG = 16
HEADER = len(MAGIC) + 8 + 16


class BackupError(RuntimeError):
    pass


def new_key() -> str:
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


def _keys() -> list[bytes]:
    """The keys of ``AXAR_POS_BACKUP_KEY``, [] when it is not set. A bad key is never repeated in the message."""
    raw = os.environ.get(KEY_ENV, "").strip()
    if not raw:
        return []
    keys = []
    for part in raw.split(","):
        try:
            k = base64.b64decode(part.strip().encode("ascii"), altchars=b"-_", validate=True)
        except (binascii.Error, UnicodeEncodeError):
            k = b""
        if len(k) != 32:
            raise BackupError(f"{KEY_ENV} is not a backup key; make one with `python -m axar_pos.backup newkey`")
        keys.append(k)
    return keys


def _derive(key: bytes, salt: bytes | None, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=SHA256(), length=length, salt=salt, info=info).derive(key)


def _key_name(key: bytes) -> bytes:
    return _derive(key, None, b"axar backup key name v1", 8)


def _nonce(n: int, last: bool) -> bytes:
    return n.to_bytes(11, "big") + (b"\1" if last else b"\0")


class _Sealer:
    """Encrypts what is written to it into ``out``. Without ``finish`` the file has no last chunk and never opens."""

    def __init__(self, out, key: bytes, purpose: bytes):
        salt = secrets.token_bytes(16)
        head = MAGIC + _key_name(key) + salt
        self._out, self._aad, self._n, self._buf = out, head + purpose, 0, bytearray()
        self._box = AESGCM(_derive(key, salt, b"axar backup file v1", 32))
        out.write(head)

    def _put(self, data: bytes, last: bool) -> None:
        self._out.write(self._box.encrypt(_nonce(self._n, last), data, self._aad))
        self._n += 1

    def write(self, data: bytes) -> None:
        self._buf += data
        while len(self._buf) > CHUNK:                     # the last chunk waits for ``finish``
            self._put(bytes(self._buf[:CHUNK]), False)
            del self._buf[:CHUNK]

    def finish(self) -> None:
        self._put(bytes(self._buf), True)


def _open_file(path: Path, purpose: bytes, *, allow_plain: bool = False):
    """Yields the content, decrypted if the file is encrypted. Where backups are encrypted, a plain file is refused
    unless asked for: anyone who can write to the backup disk could have put it there."""
    keys = _keys()
    with path.open("rb") as f:
        head = f.read(HEADER)
        if not head.startswith(MAGIC):
            if keys and not allow_plain:
                raise BackupError(f"{path.name} is not encrypted, but this server encrypts its backups; if it is your "
                                  "own backup of before the key, add --allow-plain")
            yield head
            while block := f.read(CHUNK):
                yield block
            return
        if not keys:
            raise BackupError(f"{path.name} is encrypted; set {KEY_ENV} to the key it was made with")
        name = head[len(MAGIC):len(MAGIC) + 8]
        key = next((k for k in keys if _key_name(k) == name), None)
        if key is None:
            raise BackupError(f"{path.name} was encrypted with another key than {KEY_ENV}, or it was damaged")
        box = AESGCM(_derive(key, head[-16:], b"axar backup file v1", 32))
        n, block = 0, f.read(CHUNK + _TAG)
        while True:
            following = f.read(CHUNK + _TAG)
            try:
                data = box.decrypt(_nonce(n, not following), block, head + purpose)
            except (InvalidTag, ValueError):
                raise BackupError(f"{path.name} was altered or cut short; refusing to use it") from None
            yield data
            if not following:
                return
            n, block = n + 1, following


class _NewFile:
    """A file only its owner can read, which gets its real name when it is complete and not before."""

    def __init__(self, path: Path):
        self.path, self.part = path, Path(f"{path}.part")
        self.part.unlink(missing_ok=True)                 # left by a backup that was killed
        self.f = os.fdopen(os.open(self.part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")

    def close(self) -> None:
        self.f.flush()
        os.fsync(self.f.fileno())
        self.f.close()

    def publish(self) -> None:
        os.replace(self.part, self.path)

    def discard(self) -> None:
        self.f.close()
        self.part.unlink(missing_ok=True)


def _write(path: Path, data: bytes, key: bytes | None = None) -> None:
    new = _NewFile(path)
    try:
        if key:
            w = _Sealer(new.f, key, b"manifest")
            w.write(data)
            w.finish()
        else:
            new.f.write(data)
        new.close()
        new.publish()
    except BaseException:
        new.discard()
        raise


def _libpq_env(sqlalchemy_url: str) -> dict[str, str]:
    u = make_url(sqlalchemy_url)
    if not u.drivername.startswith("postgresql"):
        raise BackupError("backup/restore is for PostgreSQL deployments")
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG") and k != KEY_ENV}
    for key, val in (("PGHOST", u.host), ("PGPORT", u.port), ("PGUSER", u.username),
                     ("PGPASSWORD", u.password), ("PGDATABASE", u.database)):
        if val is not None:
            env[key] = str(val)
    return env


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _server_major(admin_url: str) -> int:
    eng = create_engine(admin_url)
    try:
        with eng.connect() as c:
            return int(c.scalar(text("SHOW server_version_num"))) // 10000
    finally:
        eng.dispose()


def _tool_major(path: str) -> int | None:
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r"\(PostgreSQL\) (\d+)", out)
    return int(m.group(1)) if m else None


def pg_tool(name: str, admin_url: str) -> str:
    """The pg_dump/pg_restore whose MAJOR version equals the server's.

    A newer client writes commands an older server does not know (e.g.
    pg_dump 17 emits ``SET transaction_timeout`` that PostgreSQL 16 rejects),
    so a mismatched tool is refused instead of producing an unrestorable
    backup. Search order: $AXAR_POS_PG_BIN, /usr/lib/postgresql/<major>/bin, PATH.
    """
    major = _server_major(admin_url)
    candidates = []
    if os.environ.get("AXAR_POS_PG_BIN"):
        candidates.append(os.path.join(os.environ["AXAR_POS_PG_BIN"], name))
    candidates += [f"/usr/lib/postgresql/{major}/bin/{name}", shutil.which(name) or name]
    seen = []
    for c in candidates:
        v = _tool_major(c)
        seen.append(f"{c} -> {v}")
        if v == major:
            return c
    raise BackupError(f"no {name} for PostgreSQL {major} found ({'; '.join(seen)}); install the "
                      f"version-{major} client tools or set AXAR_POS_PG_BIN")


def fingerprint(admin_url: str) -> dict:
    """Row count + content hash of every table in ``public`` (owner connection:
    the table owner is not subject to RLS, so all tenants are covered)."""
    eng = create_engine(admin_url)
    try:
        with eng.connect() as c:
            return _fingerprint(c)
    finally:
        eng.dispose()


def _fingerprint(c) -> dict:
    tables = list(c.scalars(text(
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename")))
    out = {}
    for t in tables:
        # Names come from the pg_tables catalog, not from users; still
        # refuse anything that is not a plain identifier before quoting.
        if not _IDENT.fullmatch(t):
            raise BackupError(f"unexpected table name {t!r}")
        query = _FINGERPRINT_SQL.format(table=t)  # nosec B608
        n, digest = c.execute(text(query)).one()
        out[t] = {"rows": int(n), "md5": digest}
    rev = c.scalar(text("SELECT version_num FROM alembic_version")) if "alembic_version" in tables else None
    return {"alembic_revision": rev, "tables": out}


def dump(admin_url: str, out: Path) -> dict:
    """Dump a LIVE database consistently: the manifest fingerprint and pg_dump
    read the very same snapshot (exported from one REPEATABLE READ transaction
    and passed to ``pg_dump --snapshot``), so writes by tills or the worker
    during the backup neither break it nor make the manifest disagree.

    pg_dump writes into a pipe, so with a key nothing unencrypted ever reaches
    the disk. The dump gets its name last: a file called ``X.dump`` is whole."""
    keys = _keys()
    if out.exists():
        raise BackupError(f"{out.name} already exists; a finished backup is never written over")
    out.parent.mkdir(parents=True, exist_ok=True)
    tool = pg_tool("pg_dump", admin_url)
    new = _NewFile(out)
    try:
        eng = create_engine(admin_url)
        try:
            with eng.connect() as c:
                c = c.execution_options(isolation_level="REPEATABLE READ")
                with c.begin():
                    c.execute(text("SET TRANSACTION READ ONLY"))
                    snapshot = c.scalar(text("SELECT pg_export_snapshot()"))
                    fp = _fingerprint(c)
                    # The snapshot stays importable only while this transaction is open.
                    _run_dump([tool, "--format=custom", "--compress=6", f"--snapshot={snapshot}"], admin_url, new.f,
                              keys[0] if keys else None)
        finally:
            eng.dispose()
        new.close()
        digest = _sha256(new.part)
        manifest = {"format": "axar-pos-backup/1", "created_at": datetime.now(timezone.utc).isoformat(),
                    "sha256": digest, **fp}
        _write(Path(f"{out}.sha256"), f"{digest}  {out.name}\n".encode())
        _write(Path(f"{out}.manifest.json"), json.dumps(manifest, indent=1, sort_keys=True).encode(),
               keys[0] if keys else None)
        new.publish()
    except BaseException:
        new.discard()
        raise
    return manifest


def _run_dump(cmd: list[str], admin_url: str, out, key: bytes | None) -> None:
    sealer = _Sealer(out, key, b"dump") if key else None
    with tempfile.TemporaryFile() as err:
        with subprocess.Popen(cmd, env=_libpq_env(admin_url), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=err) as proc:
            try:
                while block := proc.stdout.read(CHUNK):
                    (sealer or out).write(block)
            except BaseException:
                proc.kill()
                raise
        if proc.returncode != 0:
            raise BackupError(f"pg_dump failed: {_said(err)}")
    if sealer:
        sealer.finish()


def _said(err) -> str:
    err.seek(0)
    return err.read().decode(errors="replace").strip()[:500]


def _manifest(dump_path: Path, *, allow_plain: bool = False) -> dict:
    path = Path(f"{dump_path}.manifest.json")
    if not path.exists():
        raise BackupError(f"{path.name} (the manifest) is missing; copy all three files of the backup")
    try:
        return json.loads(b"".join(_open_file(path, b"manifest", allow_plain=allow_plain)))
    except ValueError:
        raise BackupError(f"{path.name} (the manifest) is damaged") from None


def restore(admin_url: str, dump_path: Path, *, allow_plain: bool = False) -> dict:
    manifest = _manifest(dump_path, allow_plain=allow_plain)
    if _sha256(dump_path) != manifest["sha256"]:
        raise BackupError("dump checksum mismatch: file is corrupted or was altered; refusing to restore")
    for _ in _open_file(dump_path, b"dump", allow_plain=allow_plain):
        pass                                              # every chunk is genuine before the first one is restored
    eng = create_engine(admin_url)
    try:
        with eng.connect() as c:
            if c.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")):
                raise BackupError("target database is not empty; restore only into a new, empty database")
            if c.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": APP_ROLE}) is None:
                raise BackupError(f"role {APP_ROLE} does not exist on the target server; create it first "
                                  "(roles are per server, not part of a database dump)")
    finally:
        eng.dispose()
    cmd = [pg_tool("pg_restore", admin_url), "--exit-on-error", "--single-transaction", "--no-owner",
           "--dbname", make_url(admin_url).database]
    with tempfile.TemporaryFile() as err:
        with subprocess.Popen(cmd, env=_libpq_env(admin_url), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                              stderr=err) as proc:
            try:
                for block in _open_file(dump_path, b"dump", allow_plain=allow_plain):
                    proc.stdin.write(block)
                proc.stdin.close()
            except BrokenPipeError:                       # pg_restore gave up; its exit code and words say why
                with contextlib.suppress(BrokenPipeError):
                    proc.stdin.close()
            except BaseException:
                proc.kill()                               # one transaction: nothing stays
                with contextlib.suppress(BrokenPipeError):
                    proc.stdin.close()
                raise
        if proc.returncode != 0:
            raise BackupError(f"pg_restore failed (nothing was restored): {_said(err)}")
    return manifest


def verify(admin_url: str, dump_path: Path, *, allow_plain: bool = False) -> list[str]:
    """Differences between the restored database and the manifest (empty = identical)."""
    expected = _manifest(dump_path, allow_plain=allow_plain)
    actual = fingerprint(admin_url)
    diffs = []
    if actual["alembic_revision"] != expected["alembic_revision"]:
        diffs.append(f"alembic revision {actual['alembic_revision']} != {expected['alembic_revision']}")
    for t in sorted(set(expected["tables"]) | set(actual["tables"])):
        if expected["tables"].get(t) != actual["tables"].get(t):
            diffs.append(f"{t}: {actual['tables'].get(t)} != {expected['tables'].get(t)}")
    return diffs


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m axar_pos.backup")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("dump").add_argument("--out", required=True, type=Path)
    for cmd in ("restore", "verify"):
        c = sub.add_parser(cmd)
        c.add_argument("--dump", required=True, type=Path)
        c.add_argument("--allow-plain", action="store_true",
                       help=f"take an unencrypted backup although {KEY_ENV} is set (one made before the key)")
    sub.add_parser("newkey")
    args = p.parse_args(argv)
    if args.cmd == "newkey":
        print(new_key())
        return 0
    url = os.environ.get("AXAR_POS_ADMIN_DATABASE_URL")
    if not url:
        print("set AXAR_POS_ADMIN_DATABASE_URL (owner connection)", file=sys.stderr)
        return 2
    try:
        if args.cmd == "dump":
            m = dump(url, args.out)
            print(f"backup written: {args.out} sha256={m['sha256']} revision={m['alembic_revision']} "
                  f"{'encrypted' if _keys() else 'NOT ENCRYPTED'}")
            if not _keys():
                print(f"warning: anyone who gets this file can read it; set {KEY_ENV}", file=sys.stderr)
        elif args.cmd == "restore":
            m = restore(url, args.dump, allow_plain=args.allow_plain)
            print(f"restore completed: the data of {m['created_at']}; run `verify` next")
        else:
            diffs = verify(url, args.dump, allow_plain=args.allow_plain)
            if diffs:
                print("VERIFY FAILED:\n" + "\n".join(diffs), file=sys.stderr)
                return 1
            print("verify OK: restored content is identical to the backup")
    except BackupError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
