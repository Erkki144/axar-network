"""Column-level correctness on hand-labelled synthetic fixtures (AION 18.12). Precision and recall
are separate for writes and reads; dynamic SQL is counted as unknown, not scored."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
import column_gold as G  # noqa: E402
import evaluate_columns as E  # noqa: E402


@pytest.mark.parametrize("name", ["GOLD", "HELD_OUT"])
def test_every_labelled_column_is_found_and_nothing_is_invented(name):
    r = E.evaluate(getattr(G, name))
    misses = [x for x in r["rows"] if any(x.get(k, {}).get("fp") or x.get(k, {}).get("fn") for k in ("writes", "reads"))]
    assert misses == []
    for kind in ("writes", "reads"):
        assert r[kind]["precision"] == 1.0 and r[kind]["recall"] == 1.0


def test_dynamic_sql_is_unknown_and_flagged_not_scored():
    r = E.evaluate(G.GOLD)
    assert r["unknown"] == {"fixtures": 1, "flagged_dynamic": 1}
    assert r["scored"] == r["fixtures"] - 1
    row = next(x for x in r["rows"] if x.get("unknown"))
    assert row["invented"] == []                      # no guessed table from the string


def test_ambiguous_unqualified_columns_are_counted_not_guessed():
    assert E.evaluate(G.GOLD)["ambiguous"] == {"expected": 1, "counted": 1}


def test_first_held_out_score_stays_on_record():
    """The pre-fix held-out result is evidence; it must not be overwritten by later runs."""
    assert G.HELD_OUT_FIRST_RUN["writes"]["recall"] == 0.7
    assert G.HELD_OUT_FIRST_RUN["reads"]["recall"] == 0.824
