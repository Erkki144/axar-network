"""CI runs the suites in several processes (``pytest -n``). The guard "every write endpoint is exercised by a test"
counts calls in memory, so it must add up what all processes saw. Before: with -n it never failed."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent

ONE = """
import conftest

def test_one():
    conftest._ALL_WRITES.update({("POST", "/api/a"), ("POST", "/api/b")})
    conftest._CALLED.add(("POST", "/api/a"))
"""
OTHER = """
import conftest

def test_other():
    conftest._ALL_WRITES.update({("POST", "/api/a"), ("POST", "/api/b")})
    %s
"""


@pytest.mark.parametrize("processes", ["0", "2"])
@pytest.mark.parametrize("covered", [True, False])
def test_an_endpoint_no_test_exercises_fails_the_run(tmp_path, processes, covered):
    pytest.importorskip("xdist")
    tests = tmp_path / "tests"
    tests.mkdir()
    shutil.copy(HERE / "conftest.py", tests)
    shutil.copy(HERE / "roworder.py", tests)
    (tests / "test_one.py").write_text(ONE)
    (tests / "test_other.py").write_text(OTHER % ('conftest._CALLED.add(("POST", "/api/b"))' if covered else "pass"))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "AXAR_"))}
    r = subprocess.run([sys.executable, "-m", "pytest", "tests", "-n", processes, "--dist", "loadfile", "-p", "no:cacheprovider"],
                       cwd=tmp_path, env={**env, "PYTHONPATH": str(HERE.parent)}, capture_output=True, text=True, timeout=120)
    assert "2 passed" in r.stdout, r.stdout + r.stderr
    assert r.returncode == (0 if covered else 1), r.stdout
    assert ("POST /api/b" in r.stdout) is not covered and "POST /api/a" not in r.stdout


@pytest.mark.parametrize("covered", [True, False])
def test_parts_of_the_suite_are_added_up(tmp_path, covered):
    """CI runs the suite in two parts: neither fails for what the other one may have called; together they do."""
    tests = tmp_path / "tests"
    tests.mkdir()
    for f in ("conftest.py", "roworder.py"):
        shutil.copy(HERE / f, tests)
    (tests / "test_one.py").write_text(ONE)
    (tests / "test_other.py").write_text(OTHER % ('conftest._CALLED.add(("POST", "/api/b"))' if covered else "pass"))
    env = {k: v for k, v in os.environ.items() if not k.startswith(("PYTEST_", "AXAR_"))}
    seen = [tmp_path / f"{k}.json" for k in (1, 2)]
    for k, report in enumerate(seen, 1):
        r = subprocess.run([sys.executable, "-m", "pytest", "tests", f"--axar-server-part={k}/2", "-p", "no:cacheprovider"], cwd=tmp_path,
                           env={**env, "PYTHONPATH": str(HERE.parent), "AXAR_INPUT_COVERAGE_REPORT": str(report)}, capture_output=True, text=True, timeout=120)
        assert r.returncode == 0 and "1 passed" in r.stdout, r.stdout + r.stderr
    if not covered:                                              # a part that called something else, but not this one
        seen[1].write_text(seen[1].read_text().replace('"called": []', '"called": [["POST", "/api/a"]]'))

    def check(*reports):
        return subprocess.run([sys.executable, HERE.parent / "scripts/check_input_paths.py", *reports], capture_output=True, text=True, timeout=60)
    r = check(*seen)
    assert r.returncode == (0 if covered else 1), r.stdout + r.stderr
    assert ("POST /api/b" in r.stderr) is not covered and "POST /api/a" not in r.stderr
    empty = tmp_path / "empty.json"
    empty.write_text('{"writes": [], "called": []}')
    assert check(*seen, empty).returncode == 1 and check(seen[0], tmp_path / "gone.json").returncode == 1
