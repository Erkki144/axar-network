"""F202: a copy of the backup folder (USB disk, second machine) must not give away what the database protects:
pay, people, PIN and password hashes. And only a finished backup may look like one."""

import os
import stat
import subprocess
import time

import pytest
from sqlalchemy import create_engine, text

from axar_pos import backup

from test_backup_restore import PG_BASE, empty_db  # noqa: F401  (fixture)

needs_pg = pytest.mark.skipif(not PG_BASE, reason="PostgreSQL only (set AXAR_TEST_PG)")
MARK = "Kohvik A kesklinn"                       # a name that is in every test database


@pytest.fixture
def key(monkeypatch):
    k = backup.new_key()
    monkeypatch.setenv(backup.KEY_ENV, k)
    return k


@pytest.fixture
def no_key(monkeypatch):
    monkeypatch.delenv(backup.KEY_ENV, raising=False)


def _sealed(tmp_path, data, *, name="x", purpose=b"dump", keys=None):
    p = tmp_path / name
    with p.open("wb") as f:
        w = backup._Sealer(f, (keys or backup._keys())[0], purpose)
        w.write(data)
        w.finish()
    return p


def _opened(path, purpose=b"dump"):
    return b"".join(backup._open_file(path, purpose))


def _tables(url):
    eng = create_engine(url)
    with eng.connect() as c:
        n = c.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'"))
    eng.dispose()
    return n


# --- the sealed file itself (no database) ----------------------------------------------------------------

@pytest.mark.parametrize("size", [0, 1, backup.CHUNK - 1, backup.CHUNK, backup.CHUNK + 1, 2 * backup.CHUNK])
def test_a_sealed_file_opens_to_the_same_bytes(tmp_path, key, size):
    data = os.urandom(size)
    p = _sealed(tmp_path, data)
    assert _opened(p) == data
    assert size < 16 or data[:16] not in p.read_bytes()


def test_the_same_content_is_never_sealed_the_same_way_twice(tmp_path, key):
    assert _sealed(tmp_path, b"a" * 100, name="1").read_bytes() != _sealed(tmp_path, b"a" * 100, name="2").read_bytes()


@pytest.mark.parametrize("change", ["flip", "cut_at_chunk", "cut_inside", "swap", "append", "header"])
def test_a_changed_sealed_file_is_refused(tmp_path, key, change):
    p = _sealed(tmp_path, os.urandom(3 * backup.CHUNK))
    head, box = backup.HEADER, backup.CHUNK + 16
    b = bytearray(p.read_bytes())
    if change == "flip":
        b[len(b) // 2] ^= 1
    elif change == "cut_at_chunk":               # whole chunks are missing from the end
        b = b[:head + 2 * box]
    elif change == "cut_inside":
        b = b[:-5]
    elif change == "swap":
        b[head:head + 2 * box] = b[head + box:head + 2 * box] + b[head:head + box]
    elif change == "append":
        b += b[head:head + box]
    else:
        b[head - 1] ^= 1
    p.write_bytes(bytes(b))
    with pytest.raises(backup.BackupError, match="altered or cut short"):
        _opened(p)


def test_a_manifest_can_not_stand_in_for_a_dump(tmp_path, key):
    with pytest.raises(backup.BackupError, match="altered or cut short"):
        _opened(_sealed(tmp_path, b"{}", purpose=b"manifest"))


def test_the_wrong_key_or_no_key_says_so_and_a_former_key_still_opens(tmp_path, key, monkeypatch):
    p = _sealed(tmp_path, b"hello")
    other = backup.new_key()
    monkeypatch.setenv(backup.KEY_ENV, other)
    with pytest.raises(backup.BackupError, match="another key") as e:
        _opened(p)
    assert key not in str(e.value) and other not in str(e.value)
    monkeypatch.delenv(backup.KEY_ENV)
    with pytest.raises(backup.BackupError, match="is encrypted; set"):
        _opened(p)
    monkeypatch.setenv(backup.KEY_ENV, f"{other},{key}")            # rotation: the first seals, all of them open
    assert _opened(p) == b"hello"
    q = _sealed(tmp_path, b"new", name="q")
    monkeypatch.setenv(backup.KEY_ENV, other)
    assert _opened(q) == b"new"


@pytest.mark.parametrize("bad", ["short", "AAAA", "õ" * 44, ",", "A" * 43 + "!"])
def test_a_bad_key_is_refused_and_not_repeated_in_the_message(monkeypatch, bad):
    monkeypatch.setenv(backup.KEY_ENV, bad)
    with pytest.raises(backup.BackupError) as e:
        backup._keys()
    assert bad == "," or bad not in str(e.value)


def test_newkey_needs_no_database(capsys, monkeypatch):
    monkeypatch.delenv("AXAR_POS_ADMIN_DATABASE_URL", raising=False)
    assert backup.main(["newkey"]) == 0
    monkeypatch.setenv(backup.KEY_ENV, capsys.readouterr().out.strip())
    assert len(backup._keys()) == 1


# --- a real database -------------------------------------------------------------------------------------

@needs_pg
def test_an_encrypted_backup_shows_nothing_and_restores_identical(a, app, settings, tmp_path, empty_db, key,  # noqa: F811
                                                                  monkeypatch):
    a.open_drawer()
    assert a.sell([("KOHV", 1)], 250).status_code == 201
    out = tmp_path / "bk" / "pos.dump"
    backup.dump(settings.admin_database_url, out)
    assert sorted(p.name for p in out.parent.iterdir()) == ["pos.dump", "pos.dump.manifest.json", "pos.dump.sha256"]
    for p in out.parent.iterdir():
        raw = p.read_bytes()
        assert b"PGDMP" not in raw and b"staff" not in raw and MARK.encode() not in raw, p.name
    # only the holder of the key gets in, and a refusal writes nothing
    monkeypatch.delenv(backup.KEY_ENV)
    with pytest.raises(backup.BackupError, match="is encrypted; set"):
        backup.restore(empty_db, out)
    monkeypatch.setenv(backup.KEY_ENV, backup.new_key())
    with pytest.raises(backup.BackupError, match="another key"):
        backup.restore(empty_db, out)
    assert _tables(empty_db) == 0
    monkeypatch.setenv(backup.KEY_ENV, key)
    backup.restore(empty_db, out)
    assert backup.verify(empty_db, out) == []


@needs_pg
def test_an_altered_encrypted_dump_is_refused_even_with_a_matching_checksum(a, app, settings, tmp_path, empty_db,  # noqa: F811
                                                                            key, monkeypatch):
    out = tmp_path / "pos.dump"
    backup.dump(settings.admin_database_url, out)
    b = bytearray(out.read_bytes())
    b[-1] ^= 1
    out.write_bytes(bytes(b))
    with pytest.raises(backup.BackupError, match="checksum mismatch"):
        backup.restore(empty_db, out)
    monkeypatch.setattr(backup, "_sha256", lambda p: backup._manifest(out)["sha256"])
    with pytest.raises(backup.BackupError, match="altered or cut short"):
        backup.restore(empty_db, out)
    assert _tables(empty_db) == 0


@needs_pg
def test_a_plain_backup_is_taken_only_on_request_where_backups_are_encrypted(a, app, settings, tmp_path, empty_db,  # noqa: F811
                                                                             no_key, monkeypatch):
    """Whoever can write to the backup disk could put an own plain file there; it must not pass as ours."""
    out = tmp_path / "old.dump"
    backup.dump(settings.admin_database_url, out)
    monkeypatch.setenv(backup.KEY_ENV, backup.new_key())
    with pytest.raises(backup.BackupError, match="is not encrypted"):
        backup.restore(empty_db, out)
    with pytest.raises(backup.BackupError, match="is not encrypted"):
        backup.verify(empty_db, out)
    assert _tables(empty_db) == 0
    backup.restore(empty_db, out, allow_plain=True)                  # a backup of before the key
    assert backup.verify(empty_db, out, allow_plain=True) == []


@needs_pg
@pytest.mark.parametrize("sealed", [False, True])
def test_only_the_owner_of_the_backup_can_read_its_files(a, app, settings, tmp_path, no_key, monkeypatch, sealed):
    if sealed:
        monkeypatch.setenv(backup.KEY_ENV, backup.new_key())
    before = os.umask(0o022)
    try:
        backup.dump(settings.admin_database_url, tmp_path / "bk" / "pos.dump")
    finally:
        os.umask(before)
    modes = {p.name: stat.S_IMODE(p.stat().st_mode) for p in (tmp_path / "bk").iterdir()}
    assert len(modes) == 3 and set(modes.values()) == {0o600}, modes


@needs_pg
def test_a_backup_that_breaks_off_leaves_no_file_that_looks_finished(a, app, settings, tmp_path, no_key, monkeypatch):
    fake = tmp_path / "bin"
    fake.mkdir()
    tool = fake / "pg_dump"
    tool.write_text('#!/bin/sh\n[ "$1" = --version ] && { echo "pg_dump (PostgreSQL) 16.0"; exit 0; }\n'
                    'printf PGDMPhalf\nls "$AXAR_TEST_DIR" > "$AXAR_TEST_DIR/../seen"\n'
                    'echo "disk is full" >&2\nexit 1\n')
    tool.chmod(0o755)
    out = tmp_path / "bk" / "pos.dump"
    monkeypatch.setenv("AXAR_TEST_DIR", str(out.parent))
    monkeypatch.setattr(backup, "pg_tool", lambda name, url: str(tool))
    with pytest.raises(backup.BackupError, match="disk is full"):
        backup.dump(settings.admin_database_url, out)
    assert "pos.dump\n" not in (tmp_path / "seen").read_text()        # not even while it was being written
    assert list(out.parent.iterdir()) == []


@needs_pg
def test_a_finished_backup_is_never_written_over(a, app, settings, tmp_path, no_key):
    out = tmp_path / "pos.dump"
    backup.dump(settings.admin_database_url, out)
    good = out.read_bytes()
    with pytest.raises(backup.BackupError, match="already exists"):
        backup.dump(settings.admin_database_url, out)
    assert out.read_bytes() == good


@needs_pg
def test_a_dump_without_its_manifest_is_refused_in_words(tmp_path, empty_db, no_key):  # noqa: F811
    (tmp_path / "x.dump").write_bytes(b"PGDMP")
    with pytest.raises(backup.BackupError, match="manifest"):
        backup.restore(empty_db, tmp_path / "x.dump")


@needs_pg
def test_the_key_reaches_no_command_and_no_output(a, app, settings, tmp_path, key, monkeypatch, capsys):
    seen = []
    real = subprocess.Popen

    class Spy(real):
        def __init__(self, cmd, *args, **kw):
            seen.append((list(cmd), kw.get("env")))
            super().__init__(cmd, *args, **kw)

    monkeypatch.setattr(backup.subprocess, "Popen", Spy)
    monkeypatch.setenv("AXAR_POS_ADMIN_DATABASE_URL", settings.admin_database_url)
    assert backup.main(["dump", "--out", str(tmp_path / "pos.dump")]) == 0
    text_out = "".join(capsys.readouterr())
    assert "encrypted" in text_out and key not in text_out
    dumps = [(c, e) for c, e in seen if "--version" not in c]
    assert len(dumps) == 1
    assert key not in " ".join(dumps[0][0]) and key not in (dumps[0][1] or {}).values()


@needs_pg
def test_a_restore_that_gives_up_early_says_why(a, app, settings, tmp_path, empty_db, key, monkeypatch):  # noqa: F811
    """pg_restore ends while the dump is still being handed to it: its words, not a broken pipe."""
    out = tmp_path / "pos.dump"
    backup.dump(settings.admin_database_url, out)
    tool = tmp_path / "pg_restore"
    tool.write_text('#!/bin/sh\necho "no space left" >&2\nexit 1\n')
    tool.chmod(0o755)
    real = backup._open_file

    def slow(path, purpose, **kw):
        if purpose == b"dump":
            yield b"x"                                                # waits in the buffer ...
            time.sleep(0.5)                                           # ... and the tool is gone when it is sent
        yield from real(path, purpose, **kw)

    monkeypatch.setattr(backup, "_open_file", slow)
    monkeypatch.setattr(backup, "pg_tool", lambda name, url: str(tool))
    with pytest.raises(backup.BackupError, match="nothing was restored.*no space left"):
        backup.restore(empty_db, out)
