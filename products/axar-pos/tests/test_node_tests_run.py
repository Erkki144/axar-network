"""The small tests of the browser modules (tests/*.mjs) run with the others, so none of them is forgotten (30.12)."""
import shutil
import subprocess
from pathlib import Path

import pytest

HERE = Path(__file__).parent


@pytest.mark.parametrize("file", sorted(x.name for x in HERE.glob("*.mjs")))
def test_a_browser_module_test_passes(file):
    node = shutil.which("node")
    assert node, "node is needed: the browser modules are tested with it"
    got = subprocess.run([node, "--test", str(HERE / file)], capture_output=True, text=True, timeout=60)
    assert got.returncode == 0, got.stdout + got.stderr
