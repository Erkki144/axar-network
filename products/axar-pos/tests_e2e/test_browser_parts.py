"""Here and not among the server tests: collecting the browser tests needs the browser library (CI, 30.12)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_parts_of_the_browser_suite_are_together_every_test_once():
    """CI runs the browser tests in three parts (30.12): none may fall between them, and the job that sums up reads all three."""
    import subprocess
    import sys
    from concurrent.futures import ThreadPoolExecutor

    def collected(*args):
        r = subprocess.run([sys.executable, "-m", "pytest", "tests_e2e", "--collect-only", "-q", "-p", "no:cacheprovider", "-o", "addopts=", *args],
                           cwd=ROOT, capture_output=True, text=True, timeout=100)
        assert r.returncode == 0, r.stdout[-500:] + r.stderr[-500:]
        return [x for x in r.stdout.splitlines() if "::" in x]

    with ThreadPoolExecutor(2) as pool:
        whole, *parts = pool.map(lambda a: collected(*a), [(), *((f"--axar-part={k}/3",) for k in (1, 2, 3))])
    assert sorted(x for p in parts for x in p) == sorted(whole) and all(parts) and len(whole) > 700
    flow = (ROOT.parents[1] / ".github/workflows/axar-pos.yml").read_text(encoding="utf-8")
    assert "part: [1, 2, 3]" in flow and "--axar-part=${{ matrix.part }}/3" in flow
    assert all(f"/axar-browser-{k}.xml" in flow for k in (1, 2, 3))
