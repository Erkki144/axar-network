"""F204: a till's own files are unreadable without a key that does not lie beside them.

A till that sells without the centre keeps its sales, the PIN hashes of the people who used it, its device token and
its signing key on its own disk. With ``AXAR_POS_LOCAL_KEY_FILE`` the SQLite database is encrypted whole (SQLCipher,
AES-256) and so is the identity file (``edge_setup``).

    python -m axar_pos.cli new-local-key --out /etc/axar/till.key     # once; keep a copy elsewhere
    python -m axar_pos.cli encrypt-local-db                           # a database from before the key; the till is stopped

What it is worth depends on where the key file is. On the same disk it protects a copied database, not a stolen disk;
handed over by the system from a security chip (systemd credentials with a TPM) it protects the disk too. A database in
the key's own folder would protect nothing, so that is refused. WITHOUT THE KEY THE FILES ARE LOST, with every sale
that was not sent yet; the till then refuses to start and never makes an empty database in their place.
"""

from __future__ import annotations

import base64
import binascii
import os
import secrets
import stat
from pathlib import Path

from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from sqlalchemy.engine import make_url

ENV = "AXAR_POS_LOCAL_KEY_FILE"
_PLAIN = b"SQLite format 3\0"


class LocalKeyError(RuntimeError):
    """In words for whoever starts the till; never with the key in it."""


def derived(key: bytes, purpose: str) -> bytes:
    return HKDF(algorithm=SHA256(), length=32, salt=None, info=f"axar till {purpose} v1".encode()).derive(key)


def database_file(url: str) -> Path | None:
    """The file of a SQLite URL; None for a database in memory or on a server."""
    u = make_url(url)
    if not u.drivername.startswith("sqlite") or not u.database or u.database == ":memory:":
        return None
    return Path(u.database)


def create(out: Path) -> None:
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(base64.urlsafe_b64encode(secrets.token_bytes(32)) + b"\n")
        f.flush()
        os.fsync(f.fileno())


def read(path: str, *beside: Path | None) -> bytes:
    """The key, if it is one and lies apart from the files it protects."""
    file = Path(path)
    try:
        raw, mode = file.read_bytes(), file.stat().st_mode
    except OSError as e:
        raise LocalKeyError(f"{ENV}: the key file {path} can not be read ({type(e).__name__}). Without it this till's "
                            "database can not be opened. Put the key back; do not delete the database") from None
    for other in beside:
        if other is not None and file.resolve().is_relative_to(other.resolve().parent):
            raise LocalKeyError(f"{ENV}: the key file must not be in the folder of {other.name}: whoever copies the "
                                "folder would have both")
    # Only "others": systemd hands credentials over with an access list, which shows as group rights.
    if os.name == "posix" and stat.S_IMODE(mode) & 0o007:
        raise LocalKeyError(f"{ENV}: every user of this computer can read {path}; chmod 600")
    try:
        key = base64.b64decode(raw.strip(), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        key = b""
    if len(key) != 32:
        raise LocalKeyError(f"{ENV}: {path} does not hold a key; make one with `python -m axar_pos.cli new-local-key`")
    return key


def _pragma(key: bytes) -> str:
    return f"\"x'{derived(key, 'database').hex()}'\""          # a raw key: nothing to stretch, so opening stays fast


def driver():
    try:
        from sqlcipher3 import dbapi2
    except ImportError as e:
        raise LocalKeyError(f"{ENV} needs the package sqlcipher3 (requirements.txt)") from e
    return dbapi2


def connection_class(key: bytes):
    """A connection that gives its key before anybody can ask it anything."""
    pragma = _pragma(key)

    class Keyed(driver().Connection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.execute(f"PRAGMA key = {pragma}")

    return Keyed


def check(file: Path, key: bytes | None) -> None:
    """Before the first use: does this key belong to this file? Nothing is written."""
    if not file.exists() or file.stat().st_size == 0:
        return
    with file.open("rb") as f:
        plain = f.read(16) == _PLAIN
    if key is None:
        if not plain:
            raise LocalKeyError(f"{file} is encrypted or damaged. If it is encrypted, set {ENV} to its key file. "
                                "Do not delete it: it may hold sales that were not sent yet")
        return
    if plain:
        raise LocalKeyError(f"{file} is not encrypted yet. Stop every AXAR process of this till and run "
                            "`python -m axar_pos.cli encrypt-local-db`")
    d = driver()
    c = d.connect(str(file), factory=connection_class(key), timeout=10)
    try:
        c.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except d.DatabaseError as e:
        if getattr(e, "sqlite_errorcode", 0) & 0xFF != d.SQLITE_NOTADB:
            raise
        raise LocalKeyError(f"the key in {ENV} does not open {file}: it is another till's key, or the file is damaged. "
                            "Do not delete the file: it may hold sales that were not sent yet") from None
    finally:
        c.close()


def _q(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _differences(c) -> list[str]:
    """What the encrypted copy ("enc") lacks or has more than the database itself: tables, rules and every row."""
    ours = set(c.execute("SELECT type, name, tbl_name, coalesce(sql, '') FROM main.sqlite_master"))
    theirs = set(c.execute("SELECT type, name, tbl_name, coalesce(sql, '') FROM enc.sqlite_master"))
    out = [f"{kind} {name}" for kind, name, *_ in sorted(ours ^ theirs)]
    if out:
        return out
    tables = sorted(name for kind, name, *_ in ours if kind == "table")
    for t in tables:
        a, b = f"main.{_q(t)}", f"enc.{_q(t)}"                                  # names from the catalogue, quoted
        query = f"""SELECT (SELECT count(*) FROM {a}) = (SELECT count(*) FROM {b})
                    AND NOT EXISTS (SELECT * FROM {a} EXCEPT SELECT * FROM {b})
                    AND NOT EXISTS (SELECT * FROM {b} EXCEPT SELECT * FROM {a})"""  # nosec B608
        same = c.execute(query).fetchone()[0]
        if not same:
            out.append(f"table {t}")
    if c.execute("PRAGMA enc.integrity_check").fetchone()[0] != "ok":
        out.append("integrity")
    return out


def _sync_folder(folder: Path) -> None:
    if os.name == "posix":
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def encrypt(file: Path, key: bytes) -> bool:
    """Turns a plain database into an encrypted one, in place. False = it is encrypted already.

    The plain file stays untouched until a complete copy was compared with it row by row and is safe on the disk;
    an interruption before that changes nothing. Nobody can sell meanwhile: the database is locked. A till that was
    left running by mistake must not go on writing into the replaced file, where its sales would vanish, so that
    file is made unreadable before the lock is released: such a till gets errors, not lost sales."""
    if not file.exists():
        raise LocalKeyError(f"{file} does not exist")
    with file.open("rb") as f:
        if f.read(16) != _PLAIN:
            check(file, key)                                       # ours already, or refused in words
            return False
    d, new = driver(), file.with_name(file.name + ".encrypting")
    new.unlink(missing_ok=True)                                    # left by an interrupted try
    os.close(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
    c = d.connect(str(file), isolation_level=None, timeout=5)
    old = None
    try:
        try:
            c.execute("PRAGMA locking_mode = EXCLUSIVE")           # kept after COMMIT, until the connection closes
            c.execute("PRAGMA journal_mode = DELETE")
            c.execute("BEGIN EXCLUSIVE")
            c.execute("COMMIT")
        except d.OperationalError as e:
            raise LocalKeyError(f"{file} is in use; stop every AXAR process of this till first") from e
        c.execute(f"ATTACH DATABASE ? AS enc KEY {_pragma(key)}", (str(new),))
        c.execute("SELECT sqlcipher_export('enc')").fetchone()
        c.execute(f"PRAGMA enc.user_version = {int(c.execute('PRAGMA main.user_version').fetchone()[0])}")
        wrong = _differences(c)
        if wrong:
            raise LocalKeyError("the encrypted copy is not the same; nothing was changed: " + ", ".join(wrong[:5]))
        c.execute("DETACH DATABASE enc")
        with new.open("rb+") as f:
            os.fsync(f.fileno())
        check(new, key)                                            # as the till will open it
        if os.name == "posix":
            # Any close of this file in this process would drop SQLite's lock: ``old`` is closed after ``c``.
            old = os.open(file, os.O_WRONLY)
        else:
            c.close()                                              # Windows replaces no open file, so a running till stops us here
        os.replace(new, file)
        _sync_folder(file.parent)
        if old is not None:
            _blank(old)
    except BaseException:
        c.close()
        new.unlink(missing_ok=True)
        raise
    finally:
        c.close()
        if old is not None:
            os.close(old)
    return True


def _blank(fd: int) -> None:
    left, zeros = os.fstat(fd).st_size, bytes(1 << 20)
    while left > 0:
        left -= os.write(fd, zeros[:left])
    os.fsync(fd)
