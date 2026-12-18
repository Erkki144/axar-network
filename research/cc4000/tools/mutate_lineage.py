"""Mutation check for tsql_lineage.py: each mutant must make test_tsql_lineage.py fail.
Run: python mutate_lineage.py <tools dir>. Uses -B / no bytecode: mutants written within one second
would otherwise load the previous mutant's stale .pyc and report false results."""
import subprocess, shutil, sys, pathlib
d = pathlib.Path(sys.argv[1]); src = d / "tsql_lineage.py"; orig = src.read_text()
M = {
 "L1 nested comments off": ('if sql.startswith("/*", i):\n                    depth, i = depth + 1, i + 2', 'if False:\n                    depth, i = depth + 1, i + 2'),
 # L2 (drop the '' escape) is an EQUIVALENT mutant: 'a''b' then lexes as two adjacent strings, same names.
 "L3 pseudo inserted->parent": ('if b in _PSEUDO and m.parent:', 'if False:'),
 "L4 update alias->table": ('if target and target in aliases and head in ("update", "delete"):', 'if False:'),
 "L5 SET lhs not read": ('if k != "name" or i in lhs_idx:', 'if k != "name":'),
 "L6 insert implicit all": ('implicit_all=not ins_cols)\n        elif head == "update"', 'implicit_all=False)\n        elif head == "update"'),
 "L7 update guard ignored": ('if written and not (written & trg.update_guards):', 'if False:'),
 "L8 event match ignored": ('if op not in trg.events:\n                    continue', 'pass'),
 "L9 ambiguity guessed": ('elif len(owners) > 1:\n            m.unresolved_columns += 1', 'elif len(owners) > 1:\n            m.reads[owners[0]].add(v)'),
 "L10 dynamic sql missed": ('if (k2 == "op" and v2 == "(") or (k2 == "name" and _bare(v2) == "sp_executesql"):', 'if False:'),
 "L11 temp tables as real": ('if tgt and tgt.startswith("#"):', 'if False:'),
 "L12 merge then-delete": ('if a == "then" and b == "delete":', 'if False:'),
 "L13 delete-from target as read": ('if v == "from" and head == "delete" and target is None:', 'if False:'),
 "L14 trigger self recursion": ('if m.kind == "trigger" and m.parent in m.writes', 'if False and m.parent in m.writes'),
 "L15 hint split": ('or nxt == ("op", "("))))', '))))'),
 "L16 tran flag": ('if w == "begin" and nx in ("tran", "transaction", "distributed"):', 'if False:'),
 "L17 validate drops parent": ('mine.discard(m.parent)\n', '\n'),
 "L19 execute-as header": ('and toks[j - 1][1] != "execute")', ')'),
 # column gold (AION 18.12): killed by test_column_gold.py
 "L20 CASE ELSE splits": ('and not (in_case and v in ("else", "end"))', ''),
 "L21 CTE head ignored": ('    h0 = _main_stmt(ch)\n', '    h0 = 0\n'),
 "L22 no sub-query scopes": ('            if owners or g == 0:\n                break', '            if True:\n                break'),
 "L23 union one scope": ('if k == "name" and v in ("union", "except", "intersect"):', 'if False:'),
 "L24 UPDATE TOP target": ('if t1 < len(ch) and ch[t1] == ("name", "top")', 'if False and t1 < len(ch)'),
 "L25 OUTPUT INTO dropped": ('            m.write(b, "insert", cols, implicit_all=not cols)\n', '            pass\n'),
 "L26 OUTPUT pseudo read": ('if q in _PSEUDO and not m.parent and tgt:', 'if False:'),
 "L18 public leaks names": ('out = {"format": FORMAT, "evidence": "static-parsed", "coverage": coverage(modules, cat, mdl)}', 'out = {"format": FORMAT, "names": [m.name for m in modules], "coverage": coverage(modules, cat, mdl)}'),
}
res = {}
import atexit
atexit.register(lambda: src.write_text(orig))  # never leave a mutant behind
for k, (a, b) in M.items():
    assert orig.count(a) == 1, (k, orig.count(a))
    src.write_text(orig.replace(a, b))
    r = subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "-o", "addopts=", str(d / "test_tsql_lineage.py"), str(d / "test_column_gold.py")], capture_output=True, text=True)
    res[k] = "KILLED" if r.returncode else "SURVIVED"
    print(k, res[k], flush=True)
src.write_text(orig)
print(sum(v == "KILLED" for v in res.values()), "/", len(res))
