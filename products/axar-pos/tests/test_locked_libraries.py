"""F206: a server is built from exactly the libraries that were tested, file by file.

requirements.txt names what AXAR uses itself. What those libraries need in turn is named, with the
hash of every file, in requirements.lock; the image installs that file and nothing else.
"""

import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

POS = Path(__file__).resolve().parents[1]
PIN = re.compile(r"^([A-Za-z0-9._-]+)(?:\[[^\]]*\])?==([^\s;\\]+)")


def name(raw: str) -> str:
    return re.sub(r"[-_.]+", "-", raw).lower()


def listed(file: str) -> dict[str, str]:
    """name -> version of a requirements file, with the files it includes. Every line must be an exact version."""
    out = {}
    for line in (POS / file).read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if line.startswith("-r "):
            out |= listed(line[3:].strip())
        elif line:
            pin = PIN.match(line)
            assert pin, f"{file}: not an exact version: {line}"
            out[name(pin[1])] = pin[2]
    return out


def locked(file: str) -> dict[str, tuple[str, int]]:
    """name -> (version, number of hashes) of a lock file."""
    out, current = {}, None
    for line in (POS / file).read_text(encoding="utf-8").splitlines():
        pin = PIN.match(line)
        if pin:
            current = name(pin[1])
            assert current not in out, f"{file}: {current} twice"
            out[current] = (pin[2], 0)
        elif re.match(r"^\s+--hash=sha256:[0-9a-f]{64}\b", line):
            out[current] = (out[current][0], out[current][1] + 1)
        else:
            assert not line.strip() or line.lstrip().startswith("#"), f"{file}: unexpected line: {line}"
    return out


@pytest.mark.parametrize("source, lock", [("requirements.txt", "requirements.lock"),
                                          ("requirements-e2e.txt", "requirements-test.lock")])
def test_the_lock_follows_the_list_and_every_library_has_a_hash(source, lock):
    have = locked(lock)
    for lib, version in listed(source).items():
        assert have.get(lib, ("missing", 0))[0] == version, f"{lib}: run scripts/update_locks.sh"
    assert [lib for lib, (_, hashes) in have.items() if not hashes] == []


def test_the_tests_run_on_the_versions_that_the_server_runs():
    server, tests = locked("requirements.lock"), locked("requirements-test.lock")
    assert {lib: v for lib, (v, _) in server.items()} == {lib: tests.get(lib, ("missing", 0))[0] for lib in server}


def test_the_image_takes_its_libraries_only_from_the_lock():
    text = (POS / "deploy/selfhost/Dockerfile").read_text(encoding="utf-8")
    installs = [line for line in text.splitlines() if "pip install" in line and not line.lstrip().startswith("#")]
    assert len(installs) == 1
    assert "--require-hashes" in installs[0] and "-r requirements.lock" in installs[0]
    assert not re.search(r"requirements\S*\.txt", text)


def swapped_wheel(folder: Path, lib: str, version: str) -> None:
    """A file with the right name and version and somebody else's content, as a taken-over index would serve it."""
    info = f"{lib}-{version}.dist-info"
    with zipfile.ZipFile(folder / f"{lib}-{version}-py3-none-any.whl", "w") as z:
        z.writestr(f"{lib}/__init__.py", "SWAPPED = True\n")
        z.writestr(f"{info}/METADATA", f"Metadata-Version: 2.1\nName: {lib}\nVersion: {version}\n")
        z.writestr(f"{info}/WHEEL", "Wheel-Version: 1.0\nGenerator: test\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        z.writestr(f"{info}/RECORD", "")


def test_a_swapped_library_is_not_installed(tmp_path):
    version = locked("requirements.lock")["h11"][0]
    shelf, target = tmp_path / "shelf", tmp_path / "target"
    shelf.mkdir()
    swapped_wheel(shelf, "h11", version)
    text = (POS / "requirements.lock").read_text(encoding="utf-8")
    block = re.search(rf"^h11=={re.escape(version)}.*\n(?:\s+--hash=.*\n)+", text, re.M)[0]
    (tmp_path / "with.lock").write_text(block, encoding="utf-8")
    (tmp_path / "without.txt").write_text(f"h11=={version}\n", encoding="utf-8")

    def install(file: str):
        return subprocess.run([sys.executable, "-m", "pip", "install", "--isolated", "--disable-pip-version-check",
                               "--no-index", "--find-links", str(shelf), "--no-deps", "--target", str(target),
                               "-r", str(tmp_path / file)], capture_output=True, text=True, timeout=120)

    refused = install("with.lock")
    assert refused.returncode != 0 and "DO NOT MATCH THE HASHES" in refused.stdout + refused.stderr
    assert not target.exists()
    # the same file goes in when only the version is named: the hash is what stops it
    assert install("without.txt").returncode == 0 and (target / "h11/__init__.py").read_text() == "SWAPPED = True\n"
