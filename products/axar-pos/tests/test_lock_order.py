"""Two people who each hold what the other waits for: PostgreSQL throws one of them out. It cannot happen when
everybody takes the rows in the same order, so whoever locks a list of rows says which order that is."""

from __future__ import annotations

import ast
from pathlib import Path

CODE = Path(__file__).resolve().parents[1] / "axar_pos"


def _names(call: ast.AST) -> set[str]:
    return {n.func.attr for n in ast.walk(call) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}


def unordered(source: str) -> list[int]:
    return [n.lineno for n in ast.walk(ast.parse(source))
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr in ("scalars", "execute", "scalar")
            and {"with_for_update", "in_"} <= _names(n) and "order_by" not in _names(n)]


def test_a_list_of_rows_is_locked_in_a_stated_order():
    lists = sum(p.read_text().count(".in_(") for p in CODE.rglob("*.py"))
    assert lists > 20, "the code was not found"
    wrong = [f"{p.name}:{line}" for p in sorted(CODE.rglob("*.py")) for line in unordered(p.read_text())]
    assert wrong == [], f"add .order_by(<id>) before .with_for_update(): {wrong}"


def test_the_rule_sees_the_mistake():
    lock = "s.scalars(select(Item).where(Item.id.in_(ids)){}.with_for_update())"
    assert unordered(lock.format("")) == [1] and unordered(lock.format(".order_by(Item.id)")) == []
