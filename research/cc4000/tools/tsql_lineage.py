"""Static column-level lineage of T-SQL modules (CC4000 nervous system, #60).

Runs on the owner's computer, next to the restored copy. Input is what SQL Server already has:
module definitions (one ``.sql`` file per procedure, function or trigger, or a JSON list) and the
column catalogue (``table,column`` CSV). Output, per module: which tables and COLUMNS it reads,
inserts, updates, deletes or merges; which procedures and functions it calls; trigger parent,
events and ``UPDATE(col)`` guards; transaction, TRY/CATCH, RAISERROR/THROW, @@ERROR,
XACT_ABORT, cursor, lock hints and dynamic SQL. From that it builds an event-matched trigger
cascade: a trigger only continues a chain if it WRITES the next table with an operation that
table's triggers fire on, and an UPDATE trigger guarded by ``UPDATE(col)`` only if that column is
written.

What it is and what it is not:
- static parse of the text, evidence level "static-parsed". It is not runtime behaviour: nested
  and recursive trigger settings, data-dependent branches and dynamic SQL decide what really runs;
- a deliberately small T-SQL reader (no full grammar). Everything it cannot resolve is COUNTED,
  never guessed (``unresolved_columns``, ``dynamic_sql``), so coverage can be reported honestly;
- ``--validate-deps`` measures it against ``sys.sql_expression_dependencies`` (precision/recall at
  table level), so its quality is a number, not a claim.

Confidentiality: ``--public`` prints only aggregate numbers (no object names, no SQL text). With
``--node-map`` (a local name -> anonymous node index file, the same indexing as PRIME's public
graph) it also prints edges by index. Names and definitions never leave the owner's computer.

    python -I tsql_lineage.py modules/ columns.csv --out lineage.local.json
    python -I tsql_lineage.py modules/ columns.csv --public --node-map nodes.local.json > lineage.public.json
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

FORMAT = "cc4000-lineage/1"

# --------------------------------------------------------------------------------------------
# Lexer: comments, strings, [bracketed] and "quoted" identifiers, multipart names.
# --------------------------------------------------------------------------------------------

_PUNCT = set("(),;=.*+-/<>!%&|^~")


def _strip(sql: str) -> list[tuple[str, str]]:
    """Tokens as (kind, value). kind: name, var, str, num, op. Names are lower-cased and dotted
    parts are kept joined ("dbo.t.c"); comments vanish; string contents vanish (value "")."""
    out: list[tuple[str, str]] = []
    i, n = 0, len(sql)
    while i < n:
        c = sql[i]
        if c.isspace():
            i += 1
        elif sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
        elif sql.startswith("/*", i):  # T-SQL block comments nest
            depth, i = 1, i + 2
            while i < n and depth:
                if sql.startswith("/*", i):
                    depth, i = depth + 1, i + 2
                elif sql.startswith("*/", i):
                    depth, i = depth - 1, i + 2
                else:
                    i += 1
        elif c == "'" or (c in "nN" and sql.startswith("'", i + 1)):
            i += 2 if c != "'" else 1
            while i < n:
                if sql[i] == "'":
                    if sql.startswith("''", i):
                        i += 2
                        continue
                    i += 1
                    break
                i += 1
            out.append(("str", ""))
        elif c in "[\"" or c.isalpha() or c in "_#@":
            name, i = _name(sql, i)
            if name.startswith("@"):
                out.append(("var", name))
            else:
                out.append(("name", name))
        elif c.isdigit():
            j = i
            while j < n and (sql[j].isalnum() or sql[j] == "."):
                j += 1
            out.append(("num", sql[i:j]))
            i = j
        elif c in _PUNCT:
            two = sql[i:i + 2]
            if two in ("<>", "!=", ">=", "<=", "+=", "-=", "*=", "/="):
                out.append(("op", two))
                i += 2
            else:
                out.append(("op", c))
                i += 1
        else:
            i += 1
    return out


def _part(sql: str, i: int) -> tuple[str, int]:
    n = len(sql)
    if i >= n:
        return "", n
    if sql[i] == "[":
        j = sql.find("]", i + 1)
        while j >= 0 and sql.startswith("]]", j):
            j = sql.find("]", j + 2)
        j = n if j < 0 else j
        return sql[i + 1:j].replace("]]", "]"), j + 1
    if sql[i] == '"':
        j = sql.find('"', i + 1)
        j = n if j < 0 else j
        return sql[i + 1:j], j + 1
    j = i
    while j < n and (sql[j].isalnum() or sql[j] in "_#@$"):
        j += 1
    return sql[i:j], j


def _name(sql: str, i: int) -> tuple[str, int]:
    parts = []
    while True:
        p, i = _part(sql, i)
        parts.append(p.lower())
        k = i
        while k < len(sql) and sql[k] in " \t":
            k += 1
        if k < len(sql) and sql[k] == "." and k + 1 < len(sql) and (sql[k + 1] in "[\"_#" or sql[k + 1].isalpha()):
            i = k + 1
            continue
        if k < len(sql) and sql[k] == "." and sql.startswith("..", k):  # db..table
            parts.append("")
            i = k + 2
            continue
        return ".".join(parts), i


# --------------------------------------------------------------------------------------------
# Module reader
# --------------------------------------------------------------------------------------------

_STMT = {"insert", "update", "delete", "merge", "select", "exec", "execute", "set", "if", "while",
         "begin", "end", "declare", "return", "commit", "rollback", "fetch", "open", "close",
         "deallocate", "print", "raiserror", "throw", "goto", "else", "truncate", "with"}
_CLAUSE = {"where", "group", "order", "having", "on", "set", "output", "option", "union", "except",
           "intersect", "values", "when", "then", "inner", "left", "right", "full", "cross", "outer",
           "join", "apply", "from", "into", "as", "using", "select", "top", "with", "and", "or",
           "not", "is", "null", "in", "exists", "case", "else", "end", "between", "like"}
_LOCK_HINTS = {"nolock", "readuncommitted", "updlock", "holdlock", "serializable", "rowlock",
               "tablock", "tablockx", "xlock", "readpast", "paglock", "repeatableread"}
_PSEUDO = {"inserted", "deleted"}


def _bare(name: str) -> str:
    """dbo.Table -> table; db..table -> table; the last non-empty part."""
    parts = [p for p in name.split(".") if p]
    return parts[-1] if parts else name


class Module:
    def __init__(self, name: str, kind: str):
        self.name, self.kind = name, kind
        self.parent: str | None = None
        self.events: set[str] = set()
        self.instead_of = False
        self.writes: dict[str, dict] = {}
        self.reads: dict[str, set[str]] = defaultdict(set)
        self.calls: set[str] = set()
        self.update_guards: set[str] = set()
        self.flags: Counter = Counter()
        self.lock_hints: set[str] = set()
        self.temp_tables: set[str] = set()
        self.unresolved_columns = 0

    def write(self, table: str, op: str, cols=None, implicit_all=False):
        w = self.writes.setdefault(table, {"ops": set(), "cols": set(), "implicit_all": False})
        w["ops"].add(op)
        if cols:
            w["cols"].update(cols)
        if implicit_all:
            w["implicit_all"] = True

    def to_json(self) -> dict:
        return {
            "name": self.name, "kind": self.kind, "parent": self.parent,
            "events": sorted(self.events), "instead_of": self.instead_of,
            "writes": {t: {"ops": sorted(w["ops"]), "cols": sorted(w["cols"]), "implicit_all": w["implicit_all"]}
                       for t, w in sorted(self.writes.items())},
            "reads": {t: sorted(c) for t, c in sorted(self.reads.items())},
            "calls": sorted(self.calls), "update_guards": sorted(self.update_guards),
            "flags": dict(sorted(self.flags.items())), "lock_hints": sorted(self.lock_hints),
            "temp_tables": sorted(self.temp_tables), "unresolved_columns": self.unresolved_columns,
        }


class Catalog:
    def __init__(self, columns: dict[str, set[str]]):
        self.columns = {t.lower(): {c.lower() for c in cs} for t, cs in columns.items()}

    def has(self, table: str) -> bool:
        return table in self.columns


def _header(toks, m: Module):
    """CREATE|ALTER PROCEDURE|FUNCTION|TRIGGER name [ON table {FOR|AFTER|INSTEAD OF} events AS]."""
    for i, (k, v) in enumerate(toks[:12]):
        if k == "name" and v in ("procedure", "proc", "function", "trigger"):
            if i + 1 < len(toks):
                m.name = _bare(toks[i + 1][1])
            if v == "trigger":
                m.kind = "trigger"
                j = i + 2
                if j < len(toks) and toks[j][1] == "on":
                    m.parent = _bare(toks[j + 1][1])
                    j += 2
                while j < len(toks) and not (toks[j][1] == "as" and toks[j - 1][1] != "execute"):
                    t = toks[j][1]
                    if t == "instead":
                        m.instead_of = True
                    if t in ("insert", "update", "delete"):
                        m.events.add(t)
                    j += 1
                return j + 1
            m.kind = "function" if v == "function" else "procedure"
            return i + 2
    return 0


def analyse(sql: str, catalog: Catalog, name: str = "", kind: str = "procedure") -> Module:
    toks = _strip(sql)
    m = Module(name, kind)
    start = _header(toks, m)
    toks = toks[start:]
    # Pass 1: statement chunks by top-level statement keywords. INSERT ... SELECT and MERGE ... WHEN
    # stay one chunk; UPDATE(...) is the trigger guard function, not a statement.
    chunks: list[list[tuple[str, str]]] = []
    cur: list[tuple[str, str]] = []
    depth = 0
    case_depth = 0  # CASE ... ELSE ... END is one expression: its ELSE / END start no statement
    for idx, tok in enumerate(toks):
        k, v = tok
        if k == "op" and v == "(":
            depth += 1
        elif k == "op" and v == ")":
            depth = max(0, depth - 1)
        in_case = case_depth > 0
        if k == "name" and v == "case":
            case_depth += 1
        elif k == "name" and v == "end" and case_depth:
            case_depth -= 1
        nxt = toks[idx + 1] if idx + 1 < len(toks) else ("", "")
        prev = toks[idx - 1][1] if idx else ""
        starts = (k == "name" and depth == 0 and v in _STMT and not (v == "update" and nxt == ("op", "("))
                  and not (in_case and v in ("else", "end"))
                  and prev not in ("for", "then", "union", "all", "except", "intersect")
                  and not (v == "select" and cur and _eff_head(cur)[0] in ("insert", "with")
                           and _no_select_yet(cur[_eff_head(cur)[1]:]))
                  and not (v in ("update", "delete", "insert", "select") and cur and _eff_head(cur)[0] in ("merge", "with"))
                  and not (v == "set" and cur and _eff_head(cur)[0] in ("update", "merge"))
                  and not (v == "with" and (prev == ")" or nxt == ("op", "("))))
        if starts and cur:
            chunks.append(cur)
            cur = []
        cur.append(tok)
    if cur:
        chunks.append(cur)
    for ch in chunks:
        _chunk(ch, m, catalog)
    # whole-module flags
    words = [v for k, v in toks if k == "name"]
    vars_ = [v for k, v in toks if k == "var"]
    wc = Counter(words)
    for i, w in enumerate(words):
        nx = words[i + 1] if i + 1 < len(words) else ""
        if w == "begin" and nx in ("tran", "transaction", "distributed"):
            m.flags["begin_tran"] += 1
        if w == "begin" and nx == "try":
            m.flags["try_catch"] += 1
        if w == "set" and nx == "xact_abort":
            m.flags["xact_abort"] += 1
        if w == "save" and nx in ("tran", "transaction"):
            m.flags["savepoint"] += 1
        if w == "cursor":
            m.flags["cursor"] += 1
    for f in ("commit", "rollback", "raiserror", "throw", "getdate", "sysdatetime", "newid",
              "scope_identity", "ident_current"):
        if wc[f]:
            m.flags[f] += wc[f]
    m.flags["error_check"] += sum(1 for v in vars_ if v in ("@@error", "@@rowcount", "@@trancount"))
    m.flags["identity_global"] += sum(1 for v in vars_ if v == "@@identity")
    for i, (k, v) in enumerate(toks):
        if k == "name" and v in ("exec", "execute") and i + 1 < len(toks):
            k2, v2 = toks[i + 1]
            if (k2 == "op" and v2 == "(") or (k2 == "name" and _bare(v2) == "sp_executesql"):
                m.flags["dynamic_sql"] += 1
            elif k2 == "var" and i + 2 < len(toks) and toks[i + 2] == ("op", "="):
                k3, v3 = toks[i + 3] if i + 3 < len(toks) else ("", "")
                if k3 == "name":
                    m.calls.add(_bare(v3))
            elif k2 == "var":
                m.flags["dynamic_sql"] += 1  # EXEC @procname
            elif k2 == "name":
                m.calls.add(_bare(v2))
        if k == "name" and v == "update" and i + 1 < len(toks) and toks[i + 1] == ("op", "(") and m.kind == "trigger":
            if i + 2 < len(toks) and toks[i + 2][0] == "name":
                m.update_guards.add(_bare(toks[i + 2][1]))
        if k == "name" and v == "columns_updated":
            m.flags["columns_updated"] += 1
    return m


def _cur_head(cur):
    for k, v in cur:
        if k == "name":
            return v
    return ""


def _no_select_yet(cur):
    return not any(k == "name" and v == "select" for k, v in cur[1:])


def _table_ref(toks, i):
    """At toks[i] a table source: returns (table, alias, next index) or None."""
    if i >= len(toks):
        return None
    k, v = toks[i]
    if k != "name" or v in _CLAUSE:
        return None
    table = v
    j = i + 1
    if j < len(toks) and toks[j] == ("op", "("):  # table-valued function call
        return ("()" + table, None, j)
    alias = None
    if j < len(toks) and toks[j][1] == "as":
        j += 1
    if j < len(toks) and toks[j][0] == "name" and toks[j][1] not in _CLAUSE and toks[j][1] not in _STMT \
            and toks[j][1] not in ("with",):
        alias = toks[j][1]
        j += 1
    return (table, alias, j)


def _eff_head(cur) -> tuple[str, int]:
    """Statement keyword of a chunk being built, looking past WITH cte AS (...)."""
    i = _main_stmt(cur)
    return (cur[i][1], i) if i else (_cur_head(cur), 0)


def _main_stmt(ch) -> int:
    """Index of the statement keyword: 0, or for WITH cte AS (...) the first top-level statement
    keyword after the CTE definitions."""
    if _cur_head(ch) != "with":
        return 0
    depth = 0
    for i, (k, v) in enumerate(ch):
        if k == "op" and v == "(":
            depth += 1
        elif k == "op" and v == ")":
            depth -= 1
        elif i and depth == 0 and k == "name" and v in ("select", "insert", "update", "delete", "merge"):
            return i
    return 0


def _groups(ch) -> tuple[list[int], dict[int, int]]:
    """Sub-query scopes: for each token the id of the innermost parenthesised SELECT around it
    (0 = the statement itself), and each scope's parent. Unqualified columns resolve in their own
    scope first, then outwards - as SQL does."""
    gid, parent, stack, out, nxt_id = 0, {0: 0}, [], [], 1
    for i, (k, v) in enumerate(ch):
        if k == "op" and v == "(":
            stack.append(gid)
            if i + 1 < len(ch) and ch[i + 1] == ("name", "select"):
                parent[nxt_id] = gid
                gid, nxt_id = nxt_id, nxt_id + 1
            out.append(gid)
            continue
        if k == "op" and v == ")":
            out.append(gid)
            gid = stack.pop() if stack else 0
            continue
        if k == "name" and v in ("union", "except", "intersect"):  # each branch is its own scope
            parent[nxt_id] = parent[gid] if gid else 0
            gid, nxt_id = nxt_id, nxt_id + 1
        out.append(gid)
    return out, parent


def _chunk(ch, m: Module, cat: Catalog):
    h0 = _main_stmt(ch)
    head = ch[h0][1] if h0 else _cur_head(ch)
    grp, gparent = _groups(ch)
    declared: dict[int, list[str]] = defaultdict(list)   # scope -> tables named in its FROM / JOIN
    aliases: dict[str, str] = {}
    sources: list[str] = []
    target = None
    target_alias = None
    set_cols: set[str] = set()
    ins_cols: list[str] = []
    op = None
    tvfs = []

    def resolve(t):
        b = _bare(t)
        if b in _PSEUDO and m.parent:
            return m.parent
        return b

    # table sources: FROM/JOIN/USING/APPLY + target forms
    output_at, out_into, out_lhs = None, [], set()
    i = 0
    while i < len(ch):
        k, v = ch[i]
        if k == "name" and v in ("from", "join", "using"):
            if v == "from" and head == "delete" and target is None:
                r = _table_ref(ch, i + 1)
                if r and not r[0].startswith("()"):
                    target, target_alias = r[0], r[1]
                    i = r[2]
                    continue
            r = _table_ref(ch, i + 1)
            if r:
                t, a, j = r
                if t.startswith("()"):
                    tvfs.append(_bare(t[2:]))
                else:
                    sources.append(t)
                    declared[grp[i]].append(t)
                    aliases[a or _bare(t)] = t
                    aliases[_bare(t)] = t
                    _hints(ch, j, m)
                i = j
                continue
        if k == "name" and v == "into" and i + 1 < len(ch) and ch[i + 1][0] == "name" and output_at is not None \
                and i > output_at:
            t = ch[i + 1][1]
            cols, j = [], i + 2
            if j < len(ch) and ch[j] == ("op", "("):
                j += 1
                while j < len(ch) and ch[j] != ("op", ")"):
                    if ch[j][0] == "name":
                        cols.append(_bare(ch[j][1]))
                        out_lhs.add(j)
                    j += 1
            out_into.append((t, cols))
            i = j
            continue
        if k == "name" and v == "output" and output_at is None:
            output_at = i
        if k == "name" and v == "into" and i + 1 < len(ch) and ch[i + 1][0] == "name":
            t = ch[i + 1][1]
            if head == "select":
                if t.startswith("#"):
                    m.temp_tables.add(t)
                else:
                    target, op = t, "insert"
            elif head in ("insert", "merge") and target is None:
                target = t
                r = _table_ref(ch, i + 1)
                if r and r[1]:
                    target_alias = r[1]
        i += 1

    t1 = h0 + 1  # the token after the statement keyword
    if t1 < len(ch) and ch[t1] == ("name", "top") and head in ("update", "delete", "insert"):
        j = t1 + 1
        if j < len(ch) and ch[j] == ("op", "("):
            while j < len(ch) and ch[j] != ("op", ")"):
                j += 1
            j += 1
        else:
            j += 1
        t1 = j
        if head == "update":
            _hints(ch, t1 + 1, m)
    if head == "insert" and target is None and len(ch) > t1 and ch[t1][0] == "name":
        target = ch[t1][1]
        if target == "into" and len(ch) > t1 + 1:
            target = ch[t1 + 1][1]
    if head == "update" and len(ch) > t1 and ch[t1][0] == "name":
        target = ch[t1][1]
        _hints(ch, t1 + 1, m)
    if head == "delete" and target is None and len(ch) > t1 and ch[t1][0] == "name":
        target = ch[t1][1]
    if head == "merge" and target is None:
        r = _table_ref(ch, t1)
        if r:
            target, target_alias = r[0], r[1]
    if head == "truncate" and len(ch) > t1 + 1:
        target, op = ch[t1 + 1][1], "delete"
    if target and target in aliases and head in ("update", "delete"):  # UPDATE a SET .. FROM t a
        target = aliases[target]
    for t in tvfs:
        m.calls.add(t)

    tgt = resolve(target) if target else None
    if tgt and target_alias:
        aliases[target_alias] = target
    if tgt:
        aliases.setdefault(_bare(target), target)
    if tgt and tgt.startswith("#"):
        m.temp_tables.add(tgt)
        tgt = None

    # SET list (UPDATE and MERGE ... UPDATE SET)
    lhs_idx = set(out_lhs)
    for i, (k, v) in enumerate(ch):
        if k == "name" and v == "set" and head in ("update", "merge"):
            j, depth = i + 1, 0
            expect_lhs = True
            while j < len(ch):
                kj, vj = ch[j]
                if kj == "op" and vj == "(":
                    depth += 1
                elif kj == "op" and vj == ")":
                    depth -= 1
                    if depth < 0:
                        break
                elif depth == 0 and kj == "name" and vj in ("from", "where", "output", "option", "when"):
                    break
                elif depth == 0 and kj == "op" and vj == ",":
                    expect_lhs = True
                elif expect_lhs and kj == "name" and j + 1 < len(ch) and ch[j + 1][0] == "op" \
                        and ch[j + 1][1] in ("=", "+=", "-=", "*=", "/="):
                    set_cols.add(_bare(vj))
                    lhs_idx.add(j)
                    expect_lhs = False
                elif expect_lhs and kj == "var" and j + 1 < len(ch) and ch[j + 1] == ("op", "="):
                    lhs_idx.add(j)
                    expect_lhs = False
                j += 1
    # INSERT column lists: INSERT [INTO] t (a, b) / MERGE .. WHEN NOT MATCHED THEN INSERT (a, b)
    for i, (k, v) in enumerate(ch):
        if k == "name" and v == "insert":
            j = i + 1
            if j < len(ch) and ch[j][1] == "into":
                j += 1
            if head == "insert":
                j += 1  # table name
            if j < len(ch) and ch[j] == ("op", "("):
                j += 1
                while j < len(ch) and ch[j] != ("op", ")"):
                    if ch[j][0] == "name":
                        ins_cols.append(_bare(ch[j][1]))
                        lhs_idx.add(j)
                    j += 1

    for t, cols in out_into:  # OUTPUT ... INTO t (cols): rows of the DML go into another table
        b = resolve(t)
        if b.startswith("#") or b.startswith("@"):
            m.temp_tables.add(b) if b.startswith("#") else None
        else:
            m.write(b, "insert", cols, implicit_all=not cols)
    if tgt:
        if head == "insert" or (head == "select" and op == "insert"):
            m.write(tgt, "insert", ins_cols, implicit_all=not ins_cols)
        elif head == "update":
            m.write(tgt, "update", set_cols)
        elif head in ("delete", "truncate"):
            m.write(tgt, "delete")
        elif head == "merge":
            words = [v for k, v in ch if k == "name"]
            m.flags["merge"] += 1
            for a, b in zip(words, words[1:]):
                if a == "then" and b == "update":
                    m.write(tgt, "update", set_cols)
                if a == "then" and b == "delete":
                    m.write(tgt, "delete")
                if a == "then" and b == "insert":
                    m.write(tgt, "insert", ins_cols, implicit_all=not ins_cols)

    # column reads in this chunk
    scope = [resolve(t) for t in sources]
    if tgt and head in ("update", "delete", "merge"):
        scope.append(tgt)
    scope = [t for t in scope if not t.startswith("#")]
    for t in scope:
        m.reads[t]  # the table itself is read (row lookup)
    for i, (k, v) in enumerate(ch):
        if k != "name" or i in lhs_idx:
            continue
        if "." in v:
            q, c = v.rsplit(".", 1)
            q = q.split(".")[-1]
            if q in _PSEUDO and not m.parent and tgt:   # OUTPUT inserted.x / deleted.x of the DML target
                if c in cat.columns.get(tgt, ()) :
                    m.reads[tgt].add(c)
                continue
            if q in aliases:
                t = resolve(aliases[q])
                if not t.startswith("#") and (not cat.has(t) or c in cat.columns[t] or c == "*"):
                    m.reads[t].add(c)
            continue
        if v in _CLAUSE or v in _STMT or (i + 1 < len(ch) and ch[i + 1] == ("op", "(")):
            continue
        if v in aliases or v in _LOCK_HINTS:
            continue
        g, owners = grp[i], []
        while True:  # innermost scope that has the column wins; then its parent
            local = {resolve(t) for t in declared.get(g, [])} | ({tgt} if g == 0 and tgt and tgt in scope else set())
            owners = [t for t in local if cat.has(t) and v in cat.columns[t]]
            if owners or g == 0:
                break
            g = gparent[g]
        if len(owners) == 1:
            m.reads[owners[0]].add(v)
        elif len(owners) > 1:
            m.unresolved_columns += 1


def _hints(ch, j, m):
    if j < len(ch) and ch[j][1] == "with" and j + 1 < len(ch) and ch[j + 1] == ("op", "("):
        j += 2
        while j < len(ch) and ch[j] != ("op", ")"):
            if ch[j][1] in _LOCK_HINTS:
                m.lock_hints.add(ch[j][1])
            j += 1


# --------------------------------------------------------------------------------------------
# Whole-database model: per column, triggers and event-matched cascades.
# --------------------------------------------------------------------------------------------

def model(modules: list[Module], cat: Catalog) -> dict:
    col_writers: dict[tuple, set] = defaultdict(set)
    col_readers: dict[tuple, set] = defaultdict(set)
    trig_by_table: dict[str, list[Module]] = defaultdict(list)
    for m in modules:
        if m.kind == "trigger" and m.parent:
            trig_by_table[m.parent].append(m)
        for t, w in m.writes.items():
            cols = cat.columns.get(t, set()) if w["implicit_all"] else w["cols"]
            for c in cols:
                col_writers[(t, c)].add(m.name)
        for t, cs in m.reads.items():
            for c in cs:
                if c != "*":
                    col_readers[(t, c)].add(m.name)

    def fires(writer: Module, table: str) -> list[Module]:
        w = writer.writes.get(table)
        if not w:
            return []
        out = []
        for trg in trig_by_table.get(table, []):
            if trg is writer:
                continue
            for op in w["ops"]:
                if op not in trg.events:
                    continue
                if op == "update" and trg.update_guards and not trg.flags.get("columns_updated"):
                    written = cat.columns.get(table, set()) if w["implicit_all"] else w["cols"]
                    if written and not (written & trg.update_guards):
                        continue
                out.append(trg)
                break
        return out

    edges: dict[str, set[str]] = defaultdict(set)
    for m in modules:
        for t in m.writes:
            for trg in fires(m, t):
                edges[m.name].add(trg.name)
        # a trigger on table A that writes A again with an event it listens to: direct recursion
        if m.kind == "trigger" and m.parent in m.writes and (set(m.writes[m.parent]["ops"]) & m.events):
            edges[m.name].add(m.name)
    trig_names = {m.name for m in modules if m.kind == "trigger"}
    cycles = _sccs({n: edges.get(n, set()) for n in trig_names})
    depth = {}

    def d(n, stack):
        if n in depth:
            return depth[n]
        if n in stack:
            return 0
        stack.add(n)
        best = 0
        for x in edges.get(n, ()):
            if x != n:
                best = max(best, 1 + d(x, stack))
        stack.discard(n)
        depth[n] = best
        return best

    for n in sorted(edges):
        d(n, set())
    return {"col_writers": col_writers, "col_readers": col_readers, "cascade": edges,
            "cascade_depth": depth, "cycles": cycles, "trig_by_table": trig_by_table}


def _sccs(g: dict[str, set[str]]) -> list[list[str]]:
    index, low, on, st, out, c = {}, {}, set(), [], [], [0]

    def strong(v):
        index[v] = low[v] = c[0]
        c[0] += 1
        st.append(v)
        on.add(v)
        for w in g.get(v, ()):
            if w not in g:
                continue
            if w not in index:
                strong(w)
                low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = st.pop()
                on.discard(w)
                comp.append(w)
                if w == v:
                    break
            if len(comp) > 1 or v in g.get(v, ()):
                out.append(sorted(comp))

    sys.setrecursionlimit(max(10000, sys.getrecursionlimit()))
    for v in sorted(g):
        if v not in index:
            strong(v)
    return sorted(out, key=lambda x: (-len(x), x))


# --------------------------------------------------------------------------------------------
# Reports
# --------------------------------------------------------------------------------------------

def coverage(modules: list[Module], cat: Catalog, mdl: dict) -> dict:
    all_cols = {(t, c) for t, cs in cat.columns.items() for c in cs}
    written = set(mdl["col_writers"]) & all_cols
    read = set(mdl["col_readers"]) & all_cols
    trig_written = {k for k, ws in mdl["col_writers"].items() if k in all_cols and any(
        m.kind == "trigger" and m.name in ws for m in modules)}
    tables_touched = {t for m in modules for t in list(m.writes) + list(m.reads) if cat.has(t)}
    writers = [m for m in modules if m.writes]
    return {
        "modules": len(modules),
        "modules_by_kind": dict(Counter(m.kind for m in modules)),
        "tables": len(cat.columns),
        "tables_touched_by_modules": len(tables_touched),
        "columns": len(all_cols),
        "columns_written_by_a_module": len(written),
        "columns_read_by_a_module": len(read),
        "columns_written_by_a_trigger": len(trig_written),
        "columns_with_2plus_module_writers": sum(1 for k in written if len(mdl["col_writers"][k]) >= 2),
        "columns_untouched_by_modules": len(all_cols - written - read),
        "writing_modules": len(writers),
        "writing_modules_without_tran_or_try": sum(1 for m in writers if m.kind != "trigger" and not (
            m.flags.get("begin_tran") or m.flags.get("try_catch") or m.flags.get("xact_abort"))),
        "modules_with_dynamic_sql": sum(1 for m in modules if m.flags.get("dynamic_sql")),
        "modules_with_cursor": sum(1 for m in modules if m.flags.get("cursor")),
        "modules_with_nolock": sum(1 for m in modules if m.lock_hints & {"nolock", "readuncommitted"}),
        "modules_with_rollback_in_trigger": sum(1 for m in modules if m.kind == "trigger" and m.flags.get("rollback")),
        "modules_using_at_at_identity": sum(1 for m in modules if m.flags.get("identity_global")),
        "triggers_with_update_guard": sum(1 for m in modules if m.kind == "trigger" and m.update_guards),
        "unresolved_column_refs": sum(m.unresolved_columns for m in modules),
        "cascade_edges_event_matched": sum(len(v) for v in mdl["cascade"].values()),
        "cascade_depth_histogram": dict(sorted(Counter(mdl["cascade_depth"].values()).items())),
        "cascade_cycles_sizes": [len(c) for c in mdl["cycles"]],
    }


def validate(modules: list[Module], deps: list[tuple[str, str]], cat: Catalog) -> dict:
    """Table-level agreement with sys.sql_expression_dependencies rows (module, referenced)."""
    truth = defaultdict(set)
    for mod, ref in deps:
        b = _bare(ref.lower())
        if cat.has(b):
            truth[_bare(mod.lower())].add(b)
    tp = fp = fn = 0
    for m in modules:
        mine = {t for t in list(m.writes) + list(m.reads) if cat.has(t)}
        if m.kind == "trigger" and m.parent:
            mine.discard(m.parent)
            truth[m.name].discard(m.parent)
        t = truth.get(m.name, set())
        tp += len(mine & t)
        fp += len(mine - t)
        fn += len(t - mine)
    p = tp / (tp + fp) if tp + fp else 1.0
    r = tp / (tp + fn) if tp + fn else 1.0
    return {"true_pos": tp, "false_pos": fp, "false_neg": fn, "precision": round(p, 4), "recall": round(r, 4)}


def public(modules, cat, mdl, node_map: dict | None) -> dict:
    out = {"format": FORMAT, "evidence": "static-parsed", "coverage": coverage(modules, cat, mdl)}
    if node_map:
        nm = {k.lower(): v for k, v in node_map.items()}

        def idx(*parts):
            return nm.get(".".join(parts))
        edges = []
        for m in modules:
            mi = idx(m.name)
            if mi is None:
                continue
            for t, w in m.writes.items():
                cols = cat.columns.get(t, set()) if w["implicit_all"] else w["cols"]
                for op in w["ops"]:
                    if op != "update" or not cols:
                        ti = idx(t)
                        if ti is not None:
                            edges.append([mi, ti, op])
                for c in cols:
                    ci = idx(t, c)
                    if ci is not None:
                        edges.append([mi, ci, "write"])
            for t, cs in m.reads.items():
                for c in cs:
                    ci = idx(t, c)
                    if ci is not None:
                        edges.append([mi, ci, "read"])
        for a, bs in mdl["cascade"].items():
            for b in bs:
                if idx(a) is not None and idx(b) is not None:
                    edges.append([idx(a), idx(b), "fires"])
        out["edges"] = sorted(edges)
    return out


def load_modules(path: Path) -> list[tuple[str, str]]:
    if path.is_file() and path.suffix == ".json":
        rows = json.loads(path.read_text(encoding="utf-8"))
        return [(r["name"], r["definition"]) for r in rows]
    out = []
    for f in sorted(path.rglob("*.sql")):
        raw = f.read_bytes()
        text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig", "replace")
        out.append((f.stem.split(".")[-1].lower(), text))
    return out


def load_columns(path: Path) -> Catalog:
    cols: dict[str, set[str]] = defaultdict(set)
    with path.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.reader(fh):
            if len(row) >= 2 and row[0] and row[0].lower() != "table":
                cols[_bare(row[0].lower())].add(row[1].lower())
    return Catalog(cols)


def run(defs: list[tuple[str, str]], cat: Catalog) -> list[Module]:
    return [analyse(sql, cat, name=n.lower()) for n, sql in defs]


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("modules", type=Path, help="folder of .sql definitions or a JSON list {name, definition}")
    ap.add_argument("columns", type=Path, help="CSV table,column (INFORMATION_SCHEMA.COLUMNS)")
    ap.add_argument("--out", type=Path, help="full LOCAL report with names (never publish)")
    ap.add_argument("--public", action="store_true", help="print anonymous aggregates only")
    ap.add_argument("--node-map", type=Path, help="LOCAL JSON name -> anonymous node index")
    ap.add_argument("--validate-deps", type=Path, help="CSV module,referenced_object from sys.sql_expression_dependencies")
    a = ap.parse_args(argv)
    cat = load_columns(a.columns)
    mods = run(load_modules(a.modules), cat)
    mdl = model(mods, cat)
    report: dict = {}
    if a.validate_deps:
        with a.validate_deps.open(encoding="utf-8-sig", newline="") as fh:
            deps = [(r[0], r[1]) for r in csv.reader(fh) if len(r) >= 2]
        report["validation_vs_catalog"] = validate(mods, deps, cat)
    if a.out:
        full = {"format": FORMAT, "evidence": "static-parsed", "modules": [m.to_json() for m in mods],
                "cascade": {k: sorted(v) for k, v in sorted(mdl["cascade"].items())},
                "cycles": mdl["cycles"], "coverage": coverage(mods, cat, mdl), **report}
        a.out.write_text(json.dumps(full, indent=1, ensure_ascii=False), encoding="utf-8")
    if a.public:
        nm = json.loads(a.node_map.read_text(encoding="utf-8")) if a.node_map else None
        print(json.dumps({**public(mods, cat, mdl, nm), **report}, indent=1, sort_keys=True))
    elif not a.out:
        print(json.dumps({"coverage": coverage(mods, cat, mdl), **report}, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
