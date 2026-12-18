"""pytest plugin: which table COLUMNS the AXAR test suite writes, from which origin (app code or test SQL).
Run from products/axar-pos: PYTHONPATH=<tools> COLMAP_OUT=colmap.json python -m pytest tests -p colmap
Hooks every SQLAlchemy engine; parses INSERT column lists and UPDATE SET lists;
rows only for committed-or-not statements (writes attempted). Output: JSON at session end."""
import json, os, re, collections
import sqlalchemy as sa
from sqlalchemy import event

INS = re.compile(r'^\s*INSERT\s+INTO\s+"?(\w+)"?\s*\(([^)]*)\)', re.I | re.S)
UPD = re.compile(r'^\s*UPDATE\s+"?(\w+)"?\s+SET\s+(.*?)(?:\s+WHERE\s|\s+RETURNING\s|$)', re.I | re.S)
DEL = re.compile(r'^\s*DELETE\s+FROM\s+"?(\w+)"?', re.I)
SEL = re.compile(r'"?(\w+)"?\."?(\w+)"?')
import sys
W = collections.Counter(); R = collections.Counter(); D = collections.Counter()

def origin():
    f = sys._getframe(2)
    while f:
        fn = f.f_code.co_filename
        if "/axar_pos/" in fn and "/migrations/" not in fn:
            return "app"
        if "/tests/" in fn or "/tests_e2e/" in fn:
            return "test"
        f = f.f_back
    return "other"

@event.listens_for(sa.engine.Engine, "before_cursor_execute")
def _x(conn, cur, stmt, params, ctx, many):
    m = INS.match(stmt)
    if m:
        for c in m.group(2).split(","):
            W[(m.group(1), c.strip().strip('"'), "+", origin())] += 1
        return
    m = UPD.match(stmt)
    if m:
        for part in re.split(r",(?![^(]*\))", m.group(2)):
            c = part.split("=")[0].strip().strip('"')
            if c:
                W[(m.group(1), c.split(".")[-1], "~", origin())] += 1
        return
    m = DEL.match(stmt)
    if m:
        D[(m.group(1), origin())] += 1
        return
    if stmt.lstrip()[:6].upper() in ("SELECT", "WITH R", "WITH ") :
        for t, c in SEL.findall(stmt):
            R[(t, c)] += 1

def pytest_sessionfinish(session):
    from axar_pos import models
    cat = {t.name: [c.name for c in t.columns] for t in models.Base.metadata.sorted_tables}
    out = os.environ.get("COLMAP_OUT", "colmap.json")
    json.dump({"catalog": cat,
               "writes": [[t, c, op, o, n] for (t, c, op, o), n in sorted(W.items())],
               "reads": [[t, c, n] for (t, c), n in sorted(R.items())],
               "deletes": [[t, o, n] for (t, o), n in sorted(D.items())]}, open(out, "w"), indent=0)
