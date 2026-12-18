"""Hand-labelled column lineage fixtures (AION review 18.12, #60 7826206278).

Every fixture is SYNTHETIC T-SQL (no CC4000 text) with the answer written by hand from T-SQL
semantics, NOT copied from the analyser's output. Labels:
  writes  - (table, column) the statement changes; INSERT without a column list = every column
  reads   - (table, column) the statement reads anywhere (select list, WHERE, JOIN ON, SET right
            side, GROUP BY, sub-queries, OUTPUT ... of a real table); targets of SET are NOT reads
  unknown - True when the text cannot tell (dynamic SQL): such a fixture counts in the
            'unresolved' denominator and must not be scored as if the answer were known
  ambiguous - number of unqualified column references that two tables in scope both have

Author caveat: the same agent wrote the analyser and these labels. They are independent of the
analyser's output but not of its author; other agents (AION, PRIME) should add their own
fixtures here - the evaluator scores whatever is in GOLD.
"""

CATALOG = {
    "sale": {"id", "total", "status", "shift_id", "paid", "customer_id"},
    "sale_line": {"id", "sale_id", "item_id", "qty", "price", "cost"},
    "item": {"id", "name", "stock", "avg_cost", "group_id"},
    "stock_move": {"id", "item_id", "qty", "kind", "ref_id"},
    "shift": {"id", "cash_total", "closed"},
    "customer": {"id", "name", "balance"},
    "audit": {"id", "msg", "at"},
}

GOLD = [
    {"id": "G01 alias in UPDATE ... FROM with aggregate sub-query",
     "sql": """CREATE PROC p AS
        UPDATE s SET s.cash_total = x.t, closed = 1
        FROM shift s JOIN (SELECT shift_id, SUM(total) t FROM sale WHERE paid = 1 GROUP BY shift_id) x
          ON x.shift_id = s.id WHERE s.id = @shift""",
     "writes": {("shift", "cash_total"), ("shift", "closed")},
     "reads": {("sale", "shift_id"), ("sale", "total"), ("sale", "paid"), ("shift", "id")}},
    {"id": "G02 INSERT ... SELECT with join and expression",
     "sql": """CREATE PROC p AS
        INSERT INTO stock_move (item_id, qty, kind, ref_id)
        SELECT l.item_id, -l.qty, 'sale', s.id FROM sale_line l JOIN sale s ON s.id = l.sale_id
        WHERE s.status = 'done'""",
     "writes": {("stock_move", "item_id"), ("stock_move", "qty"), ("stock_move", "kind"), ("stock_move", "ref_id")},
     "reads": {("sale_line", "item_id"), ("sale_line", "qty"), ("sale_line", "sale_id"), ("sale", "id"),
               ("sale", "status")}},
    {"id": "G03 INSERT without column list",
     "sql": "CREATE PROC p AS INSERT audit VALUES (1, 'x', GETDATE())",
     "writes": {("audit", "id"), ("audit", "msg"), ("audit", "at")},
     "reads": set()},
    {"id": "G04 compound assignment and self read",
     "sql": "CREATE PROC p AS UPDATE item SET stock -= @q, avg_cost = avg_cost * 1 WHERE id = @i",
     "writes": {("item", "stock"), ("item", "avg_cost")},
     "reads": {("item", "avg_cost"), ("item", "id")}},
    {"id": "G05 DELETE with alias and join",
     "sql": """CREATE PROC p AS
        DELETE l FROM sale_line l JOIN sale s ON s.id = l.sale_id WHERE s.status = 'void'""",
     "writes": {("sale_line", "*delete*")},
     "reads": {("sale_line", "sale_id"), ("sale", "id"), ("sale", "status")}},
    {"id": "G06 trigger reads inserted and writes parent-related table",
     "sql": """CREATE TRIGGER trg ON sale_line AFTER INSERT AS
        UPDATE item SET stock = stock - i.qty FROM item JOIN inserted i ON i.item_id = item.id""",
     "writes": {("item", "stock")},
     "reads": {("item", "stock"), ("item", "id"), ("sale_line", "qty"), ("sale_line", "item_id")}},
    {"id": "G07 CTE feeding an UPDATE",
     "sql": """CREATE PROC p AS
        WITH t AS (SELECT customer_id, SUM(total) amt FROM sale WHERE paid = 0 GROUP BY customer_id)
        UPDATE c SET balance = t.amt FROM customer c JOIN t ON t.customer_id = c.id""",
     "writes": {("customer", "balance")},
     "reads": {("sale", "customer_id"), ("sale", "total"), ("sale", "paid"), ("customer", "id")}},
    {"id": "G08 sub-query in WHERE (IN / EXISTS)",
     "sql": """CREATE PROC p AS
        UPDATE sale SET status = 'held' WHERE id IN (SELECT sale_id FROM sale_line WHERE cost > price)
          AND EXISTS (SELECT 1 FROM shift sh WHERE sh.id = sale.shift_id AND sh.closed = 0)""",
     "writes": {("sale", "status")},
     "reads": {("sale", "id"), ("sale", "shift_id"), ("sale_line", "sale_id"), ("sale_line", "cost"),
               ("sale_line", "price"), ("shift", "id"), ("shift", "closed")}},
    {"id": "G09 MERGE update + insert",
     "sql": """CREATE PROC p AS
        MERGE item AS t USING (SELECT item_id, SUM(qty) q FROM stock_move GROUP BY item_id) AS s
          ON t.id = s.item_id
        WHEN MATCHED THEN UPDATE SET stock = s.q
        WHEN NOT MATCHED THEN INSERT (id, stock) VALUES (s.item_id, s.q);""",
     "writes": {("item", "stock"), ("item", "id")},
     "reads": {("stock_move", "item_id"), ("stock_move", "qty"), ("item", "id")}},
    {"id": "G10 CASE and window function in INSERT ... SELECT",
     "sql": """CREATE PROC p AS
        INSERT INTO audit (msg, at)
        SELECT CASE WHEN s.total > 100 THEN 'big' ELSE 'small' END,
               MAX(s.id) OVER (PARTITION BY s.shift_id)
        FROM sale s""",
     "writes": {("audit", "msg"), ("audit", "at")},
     "reads": {("sale", "total"), ("sale", "id"), ("sale", "shift_id")}},
    {"id": "G11 SELECT INTO a temp table then UPDATE from it",
     "sql": """CREATE PROC p AS
        SELECT item_id, SUM(qty) q INTO #t FROM sale_line GROUP BY item_id
        UPDATE item SET stock = stock - #t.q FROM item JOIN #t ON #t.item_id = item.id""",
     "writes": {("item", "stock")},
     "reads": {("sale_line", "item_id"), ("sale_line", "qty"), ("item", "stock"), ("item", "id")}},
    {"id": "G12 SQL inside a string literal is not lineage",
     "sql": """CREATE PROC p AS
        INSERT INTO audit (msg) VALUES ('UPDATE item SET stock = 0')""",
     "writes": {("audit", "msg")},
     "reads": set()},
    {"id": "G13 dynamic SQL: unknown",
     "sql": """CREATE PROC p @t sysname AS
        DECLARE @s nvarchar(max) = N'UPDATE ' + @t + N' SET closed = 1'
        EXEC sp_executesql @s""",
     "unknown": True, "writes": set(), "reads": set()},
    {"id": "G14 ambiguous unqualified column",
     "sql": """CREATE PROC p AS
        UPDATE sale SET status = 'x' FROM sale JOIN customer ON customer.id = sale.customer_id
        WHERE name = @n""",
     "writes": {("sale", "status")},
     "reads": {("customer", "id"), ("sale", "customer_id"), ("customer", "name")},
     "ambiguous": 0},
    {"id": "G15 unqualified id with two tables in scope is ambiguous",
     "sql": """CREATE PROC p AS
        UPDATE sale SET paid = 1 FROM sale JOIN shift ON shift.id = sale.shift_id WHERE id = @x""",
     "writes": {("sale", "paid")},
     "reads": {("shift", "id"), ("sale", "shift_id")},
     "ambiguous": 1},
    {"id": "G16 unqualified column found only in the OUTER scope (correlated)",
     "sql": """CREATE PROC p AS
        UPDATE customer SET balance = 0
        WHERE EXISTS (SELECT 1 FROM sale WHERE sale.customer_id = customer.id AND name = @n)""",
     "writes": {("customer", "balance")},
     "reads": {("customer", "id"), ("customer", "name"), ("sale", "customer_id")}},
]

# Held-out set: written AFTER the analyser fixes for G07/G08/G10 and scored before any further
# change; their first result is recorded in HELD_OUT_FIRST_RUN below, whatever it was.
HELD_OUT = [
    {"id": "H01 IF / ELSE around statements still splits; CASE inside does not",
     "sql": """CREATE PROC p AS
        IF @x = 1
            UPDATE item SET stock = CASE WHEN stock < 0 THEN 0 ELSE stock END WHERE id = @i
        ELSE
            UPDATE shift SET closed = 1 WHERE id = @s""",
     "writes": {("item", "stock"), ("shift", "closed")},
     "reads": {("item", "stock"), ("item", "id"), ("shift", "id")}},
    {"id": "H02 OUTPUT inserted.* INTO a real table",
     "sql": """CREATE PROC p AS
        UPDATE sale SET status = 'done' OUTPUT inserted.id, deleted.status INTO audit (id, msg) WHERE id = @id""",
     "writes": {("sale", "status"), ("audit", "id"), ("audit", "msg")},
     "reads": {("sale", "id"), ("sale", "status")}},
    {"id": "H03 INSERT ... SELECT ... UNION ALL SELECT",
     "sql": """CREATE PROC p AS
        INSERT INTO stock_move (item_id, qty) SELECT item_id, qty FROM sale_line
        UNION ALL SELECT id, stock FROM item""",
     "writes": {("stock_move", "item_id"), ("stock_move", "qty")},
     "reads": {("sale_line", "item_id"), ("sale_line", "qty"), ("item", "id"), ("item", "stock")}},
    {"id": "H04 CROSS APPLY with correlated sub-query",
     "sql": """CREATE PROC p AS
        UPDATE s SET total = x.t FROM sale s
        CROSS APPLY (SELECT SUM(l.price * l.qty) t FROM sale_line l WHERE l.sale_id = s.id) x""",
     "writes": {("sale", "total")},
     "reads": {("sale", "id"), ("sale_line", "price"), ("sale_line", "qty"), ("sale_line", "sale_id")}},
    {"id": "H05 unqualified column of the OUTER table inside a sub-query",
     "sql": """CREATE PROC p AS
        UPDATE customer SET balance = 0
        WHERE NOT EXISTS (SELECT 1 FROM sale WHERE sale.customer_id = customer.id AND paid = 0)""",
     "writes": {("customer", "balance")},
     "reads": {("customer", "id"), ("sale", "customer_id"), ("sale", "paid")}},
    {"id": "H06 UPDATE TOP (n) with table hint",
     "sql": """CREATE PROC p AS
        UPDATE TOP (1) stock_move WITH (ROWLOCK) SET kind = 'x' WHERE ref_id = @r""",
     "writes": {("stock_move", "kind")},
     "reads": {("stock_move", "ref_id")}},
]

# First score of HELD_OUT, before any fix for it (18.12 ~01:40 UTC, analyser after the G07/G08/G10
# fixes). Kept as evidence of generalisation; later fixes do not rewrite it.
HELD_OUT_FIRST_RUN = {
    "writes": {"tp": 7, "fp": 0, "fn": 3, "precision": 1.0, "recall": 0.7},
    "reads": {"tp": 14, "fp": 0, "fn": 3, "precision": 1.0, "recall": 0.824},
    "missed": ["H02 OUTPUT ... INTO (target + deleted.* read)", "H03 second UNION branch scope",
               "H06 UPDATE TOP (n) target"],
}
