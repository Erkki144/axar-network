"""F204: the disk of a stolen till tells nothing without a key that does not lie beside the database, and neither a
lost key, an interrupted change-over nor a till left running by mistake costs a single sale."""

import os
import sqlite3
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import TimeoutError as SATimeoutError
from test_auth import open_drawer, settings, shop, world  # noqa: F401 - fixtures
from test_edge_login import KATI
from test_edge_setup import code_for, make_till  # noqa: F401 - fixture
from test_offline_device_binding import _documents

from axar_pos import cli, db, edge_setup, edge_sync, local_key
from axar_pos.config import Settings
from axar_pos.models import Sale, SyncOutbox

POS = Path(__file__).resolve().parents[1]


@pytest.fixture
def key_file(tmp_path):
    (tmp_path / "keys").mkdir()
    local_key.create(tmp_path / "keys" / "till.key")
    return tmp_path / "keys" / "till.key"


@pytest.fixture
def key(key_file):
    return local_key.read(str(key_file))


# Code and name of a product as they stand side by side in the file. The name alone is four bytes: in 2.6 MB of encrypted
# noise they turn up by chance once in some 1700 runs (it happened on 01.01).
GOODS = "KOHVKohv"


def readable(folder, *secrets):
    """Which of these a finder of the disk can read in any file of the folder."""
    raw = b"".join(p.read_bytes() for p in folder.iterdir() if p.is_file())
    return [s for s in secrets if s.encode() in raw]


def sells(till, shop, n=1):  # noqa: F811
    kati = till.unlock(KATI)
    for _ in range(n):
        r = kati.sell(shop["reg"])
        assert r.status_code == 201, r.text


def all_at_the_centre(till, shop):  # noqa: F811
    till.up = True
    assert edge_sync.Runner(till.app.state.request_factory, till.settings).round().state == "idle"
    assert {x.status for x in till.rows(SyncOutbox)} == {"acked"}
    return sorted(x.total_cents for x in _documents(shop["w"])[0] if x.idempotency_key.startswith("edge:"))


# ------------------------------------------------------------------ the till's work


def test_a_till_with_a_key_works_and_its_folder_tells_nothing(shop, make_till, key):  # noqa: F811
    plain, till = make_till("plain"), make_till("till", local_key=key)
    r = till.enroll(code_for(shop))
    assert r.status_code == 201, r.text
    open_drawer(till.unlock(KATI), shop["reg"], 10_000)
    till.up = False
    sells(till, shop)
    till.start()                                                   # the machine was restarted, no connection
    sells(till, shop)
    st = till.settings.edge_state
    secrets = [st.device_token, st.secret_key, GOODS, "argon2id", "CREATE TABLE", st.device_id]
    assert readable(till.folder, *secrets) == []
    assert all_at_the_centre(till, shop) == [250, 250]
    # the same search does find these things in a till without a key
    assert plain.enroll(code_for(shop, reg="R2")).status_code == 201
    st = plain.settings.edge_state
    assert readable(plain.folder, st.device_token, st.secret_key, GOODS, "CREATE TABLE") == \
        [st.device_token, st.secret_key, GOODS, "CREATE TABLE"]


def test_an_encrypted_till_waits_its_turn_like_any_other(tmp_path, key, monkeypatch):
    """SQLCipher has exception classes of its own; "busy" must still be the 503 that a till tries again."""
    url = f"sqlite:///{tmp_path / 'x.db'}"
    db.init_db(e := db.make_engine(url, local_key=key))
    monkeypatch.setattr(db, "SQLITE_WAIT_S", 0.3)
    other = local_key.driver().connect(str(tmp_path / "x.db"), isolation_level=None, factory=local_key.connection_class(key))
    other.execute("BEGIN IMMEDIATE")
    with pytest.raises(SATimeoutError, match="busy"):
        e.connect().begin()
    other.execute("ROLLBACK")
    other.close()
    with e.begin() as c:
        assert c.scalar(text("SELECT lower('ÕUN')")) == "õun"
    e.dispose()


# ------------------------------------------------------------------ without the right key


def test_without_its_key_the_till_refuses_and_touches_nothing(shop, make_till, key, tmp_path):  # noqa: F811
    till = make_till("till", local_key=key)
    till.enroll(code_for(shop))
    open_drawer(till.unlock(KATI), shop["reg"], 0)
    sells(till, shop)
    till.stop()
    before = {p.name: p.read_bytes() for p in till.folder.iterdir()}
    url, other = till.settings.database_url, local_key.derived(key, "another till")
    for wrong, says in ((None, "is encrypted"), (other, "does not open")):
        with pytest.raises(local_key.LocalKeyError, match=says) as e:
            db.make_engine(url, local_key=wrong)
        assert "not delete" in str(e.value).lower()
        with pytest.raises(local_key.LocalKeyError, match=says):
            edge_setup.load(str(till.file), wrong)
    assert {p.name: p.read_bytes() for p in till.folder.iterdir()} == before
    till.start()
    sells(till, shop)
    assert len(till.rows(Sale)) == 2


def test_a_plain_database_is_not_opened_as_if_it_were_encrypted(tmp_path, key):
    url = f"sqlite:///{tmp_path / 'x.db'}"
    e = db.make_engine(url)
    db.init_db(e)
    e.dispose()
    with pytest.raises(local_key.LocalKeyError, match="encrypt-local-db"):
        db.make_engine(url, local_key=key)


def test_a_key_that_would_protect_nothing_is_refused():
    for url in ("sqlite://", "postgresql+psycopg://x@127.0.0.1/x"):
        with pytest.raises(ValueError, match="stay unencrypted"):
            db.make_engine(url, local_key=b"k" * 32)


# ------------------------------------------------------------------ a till from before the key


def test_a_till_in_use_changes_over_and_loses_nothing(shop, make_till, key):  # noqa: F811
    till = make_till("till")
    device = till.enroll(code_for(shop)).json()["device"]["id"]
    open_drawer(till.unlock(KATI), shop["reg"], 0)
    till.up = False
    sells(till, shop, 3)
    token, labels = till.token, [x.receipt_label for x in till.rows(Sale)]
    till.stop()
    assert local_key.encrypt(till.folder / "till.db", key) is True
    till.local_key = key
    till.start()                                                   # the identity file changes over by itself
    assert (till.settings.edge_device_id, till.token) == (device, token)
    assert readable(till.folder, token, "Kohv", "CREATE TABLE") == []
    assert sorted(p.name for p in till.folder.iterdir()) == ["till.db", "till.json"]
    sells(till, shop)
    after = [x.receipt_label for x in till.rows(Sale)]
    assert set(labels) < set(after) and len(set(after)) == 4       # the numbers go on
    assert all_at_the_centre(till, shop) == [250] * 4              # each once
    till.stop()
    assert local_key.encrypt(till.folder / "till.db", key) is False    # once more does no harm


@pytest.fixture
def plain_db(tmp_path):
    (tmp_path / "till").mkdir()
    file = tmp_path / "till" / "till.db"
    e = db.make_engine(f"sqlite:///{file}")
    db.seed_demo(db.init_db(e))
    e.dispose()
    return file


@pytest.mark.parametrize("where", ["compare", "check", "replace"])
def test_an_interrupted_change_over_changes_nothing(plain_db, key, monkeypatch, where):
    before = plain_db.read_bytes()

    def stop(*_a, **_k):
        raise OSError("the power went")
    with monkeypatch.context() as m:
        m.setattr(*{"compare": (local_key, "_differences"), "check": (local_key, "check"),
                    "replace": (local_key.os, "replace")}[where], stop)
        with pytest.raises(OSError, match="the power went"):
            local_key.encrypt(plain_db, key)
    assert plain_db.read_bytes() == before and [p.name for p in plain_db.parent.iterdir()] == ["till.db"]
    plain_db.with_name("till.db.encrypting").write_bytes(b"left by a till that was switched off")
    assert local_key.encrypt(plain_db, key) is True
    assert [p.name for p in plain_db.parent.iterdir()] == ["till.db"]


@pytest.mark.parametrize("damage", ["DELETE FROM enc.products WHERE id = (SELECT min(id) FROM enc.products)",
                                    "UPDATE enc.products SET price_cents = price_cents + 1 WHERE id = 1",
                                    "DROP INDEX enc.uq_one_open_order_per_table"])
def test_a_copy_that_differs_is_not_taken(plain_db, key, monkeypatch, damage):
    before, real = plain_db.read_bytes(), local_key._differences

    def damaged(c):
        c.execute(damage)
        return real(c)
    monkeypatch.setattr(local_key, "_differences", damaged)
    with pytest.raises(local_key.LocalKeyError, match="not the same"):
        local_key.encrypt(plain_db, key)
    assert plain_db.read_bytes() == before


def _another_process(file, *steps):
    """SQLite's locks are between processes; ``steps`` run one by one, each after a line on stdin."""
    code = "import sqlite3, sys\nc = sqlite3.connect(sys.argv[1], isolation_level=None, timeout=1)\n" + "".join(
        textwrap.dedent(f"""
            try:
                c.execute({s!r}).fetchall(); print("ok", flush=True)
            except sqlite3.Error as e:
                print("error", e, flush=True)
            sys.stdin.readline()
            """) for s in steps)
    return subprocess.Popen([sys.executable, "-c", code, str(file)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)


def _go_on(p):
    p.stdin.write("\n")
    p.stdin.flush()


def test_a_till_in_the_middle_of_a_sale_stops_the_change_over(plain_db, key):
    before = plain_db.read_bytes()
    with _another_process(plain_db, "BEGIN IMMEDIATE") as p:
        assert p.stdout.readline() == "ok\n"
        with pytest.raises(local_key.LocalKeyError, match="in use"):
            local_key.encrypt(plain_db, key)
        _go_on(p)
    assert plain_db.read_bytes() == before


@pytest.mark.parametrize("moment", ["while it copies", "after it compared"])
def test_nobody_sells_into_the_old_file_during_the_change_over(plain_db, key, monkeypatch, moment):
    """A sale between the copy and the exchange would be lost, so there can be none."""
    module, name = {"while it copies": (local_key, "_differences"), "after it compared": (local_key, "check")}[moment]
    real, said = getattr(module, name), []

    def meanwhile(*args):
        with _another_process(plain_db, "UPDATE products SET price_cents = 987654") as p:
            said.append(p.stdout.readline())
            _go_on(p)
        return real(*args)
    monkeypatch.setattr(module, name, meanwhile)
    assert local_key.encrypt(plain_db, key) is True
    assert said == ["error database is locked\n"]


@pytest.mark.skipif(os.name != "posix", reason="Windows does not replace a file that is open")
def test_a_till_left_running_gets_an_error_and_not_a_sale_that_vanishes(plain_db, key):
    with _another_process(plain_db, "SELECT count(*) FROM products",
                          "UPDATE products SET price_cents = 987654", "SELECT count(*) FROM products") as p:
        assert p.stdout.readline() == "ok\n"
        assert local_key.encrypt(plain_db, key) is True
        for _ in range(2):
            _go_on(p)
            assert p.stdout.readline().startswith("error")
        _go_on(p)
    e = db.make_engine(f"sqlite:///{plain_db}", local_key=key)
    with e.connect() as c:
        assert c.scalar(text("SELECT count(*) FROM products WHERE price_cents = 987654")) == 0
    e.dispose()


# ------------------------------------------------------------------ the key file and the commands


def test_the_key_file_must_be_a_private_key_that_lies_apart(tmp_path, key_file):
    folder = tmp_path / "till"
    (folder / "sub").mkdir(parents=True)
    for beside in (folder / "till.key", folder / "sub" / "till.key"):
        local_key.create(beside)
        with pytest.raises(local_key.LocalKeyError, match="must not be in the folder"):
            local_key.read(str(beside), folder / "till.db", None)
    (tmp_path / "link.key").symlink_to(folder / "till.key")
    with pytest.raises(local_key.LocalKeyError, match="must not be in the folder"):
        local_key.read(str(tmp_path / "link.key"), folder / "till.db")
    assert len(local_key.read(str(key_file), folder / "till.db")) == 32
    with pytest.raises(FileExistsError):
        local_key.create(key_file)                                 # never over a key that is in use
    if os.name == "posix":
        assert key_file.stat().st_mode & 0o777 == 0o600
        key_file.chmod(0o604)
        with pytest.raises(local_key.LocalKeyError, match="chmod 600"):
            local_key.read(str(key_file))
        key_file.chmod(0o440)                                      # as systemd hands it over
        assert len(local_key.read(str(key_file))) == 32
    with pytest.raises(local_key.LocalKeyError, match="can not be read"):
        local_key.read(str(tmp_path / "none.key"))
    (tmp_path / "bad.key").write_text("kassa1234")
    (tmp_path / "bad.key").chmod(0o600)
    with pytest.raises(local_key.LocalKeyError, match="does not hold a key") as e:
        local_key.read(str(tmp_path / "bad.key"))
    assert "kassa1234" not in str(e.value)


def test_the_commands_from_the_guide(tmp_path, plain_db, monkeypatch, capsys):
    for k in [k for k in os.environ if k.startswith("AXAR_POS_")]:
        monkeypatch.delenv(k)
    state = plain_db.with_name("till.json")
    monkeypatch.setenv("AXAR_POS_DATABASE_URL", f"sqlite:///{plain_db}")
    monkeypatch.setenv("AXAR_POS_CENTRAL_URL", "https://pos.example.test")
    monkeypatch.setenv("AXAR_POS_EDGE_STATE", str(state))
    token = Settings.from_env().edge_state.device_token
    file = tmp_path / "till.key"
    with pytest.raises(SystemExit, match="new-local-key"):
        cli.main(["encrypt-local-db"])
    monkeypatch.setenv(local_key.ENV, str(file))
    with pytest.raises(SystemExit, match="can not be read"):
        cli.main(["encrypt-local-db"])
    cli.main(["new-local-key", "--out", str(file)])
    with pytest.raises(SystemExit, match="File exists"):
        cli.main(["new-local-key", "--out", str(file)])
    cli.main(["encrypt-local-db"])
    said = capsys.readouterr().out
    assert "every row was compared" in said and file.read_text().strip() not in said
    s = Settings.from_env()
    assert s.edge_state.device_token == token and token not in state.read_text()
    assert file.read_text().strip() not in repr(s) and repr(s.local_key) not in repr(s)
    e = db.make_engine(s.database_url, local_key=s.local_key)
    with e.connect() as c:
        assert c.scalar(select(func.count()).select_from(text("products"))) > 0
    e.dispose()
    with pytest.raises(sqlite3.DatabaseError):
        sqlite3.connect(plain_db).execute("SELECT * FROM products")
    monkeypatch.setenv("AXAR_POS_DATABASE_URL", "postgresql+psycopg://x@127.0.0.1/x")
    with pytest.raises(ValueError, match="encrypted disk"):
        Settings.from_env()
