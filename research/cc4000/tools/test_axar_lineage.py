"""Synthetic tree: one button -> api() -> route -> measured writes -> event -> consumer."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import axar_lineage as A  # noqa: E402


def tree(tmp_path):
    pkg = tmp_path / "axar_pos"
    (pkg / "static" / "one").mkdir(parents=True)
    (pkg / "api.py").write_text('@app.post("/api/v1/sales/cash")\n@app.get("/api/v1/products")\n'
                                '@app.post("/api/v1/orders/{order_id}/void")\n', encoding="utf-8")
    (pkg / "static" / "one" / "app.mjs").write_text("""
async function pay(o) {
  await api('/api/v1/sales/cash', { method: 'POST', body: {} });
}
function render() {
  const b = el('button', 'primary-btn', 'Maksa');
  b.addEventListener('click', () => pay(o));
}
async function voidLine(o) {
  const x = el('button', null, 'Tühista');
  await api(`/api/v1/orders/${o.id}/void`, { method: 'POST' });
}
async function list(q) { return api(`/api/v1/products${q}`); }
async function ghost() { return api('/api/v1/nowhere', { method: 'DELETE' }); }
""", encoding="utf-8")
    elupuu = {"commit": "x", "actions": [
        {"action": "POST /api/v1/sales/cash", "calls": 5, "realm": "till", "permission": "sell", "roles": ["cashier"],
         "writes": {"sales": {"op": "+", "share": 1.0}}, "events": ["pos.sale.completed"]},
        {"action": "CONSUMER books.export < pos.sale.completed", "calls": 5,
         "writes": {"export_queue": {"op": "+", "share": 1.0}}, "events": []}]}
    colmap = {"catalog": {"sales": ["id", "total_cents", "note"], "export_queue": ["id", "payload"]},
              "writes": [["sales", "total_cents", "+", "app", 5], ["sales", "note", "~", "test", 1],
                         ["export_queue", "payload", "+", "app", 5]],
              "deletes": [["sales", "test", 1], ["export_queue", "app", 1]]}
    return A.build(tmp_path, elupuu, colmap)


def test_button_to_books_export(tmp_path):
    r = tree(tmp_path)
    n = {x["route"]: x for x in r["nodes"]}["POST /api/v1/sales/cash"]
    assert n["ui"][0]["buttons"] == ["Maksa"] and n["ui"][0]["function"] == "pay"
    assert n["writes"] == {"sales": {"op": "+", "cols": ["total_cents"]}}
    assert n["downstream"][0]["consumer"] == "books.export" and n["downstream"][0]["writes"] == ["export_queue"]


def test_template_paths_and_query_strings_match_routes(tmp_path):
    r = tree(tmp_path)
    n = {x["route"]: x for x in r["nodes"]}
    assert n["POST /api/v1/orders/{order_id}/void"]["ui"][0]["buttons"] == ["Tühista"]
    assert n["GET /api/v1/products"]["ui"]
    assert r["ui_calls_without_route"] == ["DELETE /api/v1/nowhere"]


def test_tamper_test_writes_and_generated_ids_are_not_product_behaviour(tmp_path):
    r = tree(tmp_path)
    c = r["coverage"]
    assert r["columns_never_written"] == {"sales": ["note"]}   # written only by a test, id is generated
    assert c["columns_generated_ids"] == 2 and c["columns_written_in_unit_suite"] == 2
    assert r["app_hard_deletes"] == ["export_queue"]
    assert c["write_routes_declared"] == 2 and c["write_routes_measured_by_tests"] == 1
    assert r["unmeasured_write_routes"] == ["POST /api/v1/orders/{order_id}/void"]
    json.dumps(r)
