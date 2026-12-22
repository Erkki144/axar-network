"""Small deterministic CI mutation gate for exact money rules.

Copies just the money module and property tests to a throwaway directory.
Every mutant must fail its *specific* assertion, not a syntax/import/setup
error. The actual checkout is never modified. No extra dependencies or network.
"""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

POS = Path(__file__).resolve().parents[1]
MONEY = POS / "axar_pos" / "money.py"
TEST = POS / "tests" / "test_money_properties.py"

MUTATIONS = (
    ("half-down", "if 2 * r >= denominator:", "if 2 * r > denominator:",
     "test_vat_equals_exact_rational_vat_rounded_half_up"),
    ("lose-sign", "return sign * q", "return q",
     "test_cash_rounding_is_sign_symmetric_so_cash_back_mirrors_cash_in"),
    ("silently-coerce-float", "    _cents(gross_cents, rate_bp)",
     "    gross_cents = int(gross_cents)\n    _cents(gross_cents, rate_bp)",
     "test_float_amounts_are_not_silently_accepted[vat-gross-float]"),
)


def run(root, test, expected_failure):
    result_path = root / "result.xml"
    result_path.unlink(missing_ok=True)
    env = os.environ.copy()
    env.pop("PYTEST_ADDOPTS", None)
    env["PYTHONPATH"] = str(root)
    result = subprocess.run([sys.executable, "-m", "pytest", "-q", "-o", "addopts=",
                             f"test_money_properties.py::{test}", f"--junitxml={result_path}"],
                            cwd=root, env=env, text=True, capture_output=True, timeout=90)
    if not result_path.exists():
        raise RuntimeError(f"No test evidence for {test}: {result.stdout}\n{result.stderr}")
    tree = ET.parse(result_path)
    cases = tree.findall(".//testcase")
    if len(cases) != 1 or cases[0].get("name") != test:
        raise RuntimeError(f"Wrong test executed for {test}: {result.stdout}")
    case = cases[0]
    failure = case.find("failure")
    expected = (result.returncode == 1 and failure is not None
                if expected_failure else result.returncode == 0 and failure is None)
    if not expected or case.find("error") is not None or case.find("skipped") is not None:
        raise RuntimeError(f"Wrong outcome for {test}: {result.stdout}\n{result.stderr}")
    # Deliberately permit only assertion failures from the chosen test. A
    # mutation which merely causes TypeError/import failure is not killed proof.
    if expected_failure:
        message = failure.get("message", "")
        if not (message.startswith("assert ") or "AssertionError" in message or "DID NOT RAISE" in message):
            raise RuntimeError(f"Not an assertion failure for {test}: {message}")


def main():
    source = MONEY.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="axar-money-mutation-") as directory:
        root = Path(directory)
        pkg = root / "axar_pos"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        shutil.copyfile(TEST, root / TEST.name)
        for label, old, new, test in MUTATIONS:
            if source.count(old) != 1:
                raise RuntimeError(f"{label}: mutation target changed, review before claiming coverage")
            module = pkg / MONEY.name
            module.write_text(source, encoding="utf-8")
            shutil.rmtree(pkg / "__pycache__", ignore_errors=True)
            run(root, test, expected_failure=False)
            module.write_text(source.replace(old, new, 1), encoding="utf-8")
            shutil.rmtree(pkg / "__pycache__", ignore_errors=True)
            run(root, test, expected_failure=True)
            print(f"KILLED {label}: {test}", flush=True)
    print(f"{len(MUTATIONS)}/{len(MUTATIONS)} deliberate money mutants killed")


if __name__ == "__main__":
    main()
