import unittest
from odoo_catalog_preflight import compare


def o(oid=1, sku="WATER", bar="0012", active=True):
    return dict(id=oid, default_code=sku, barcode=bar, active=active)


def a(aid=10, sku="WATER", bars=("0012",), active=True):
    return dict(id=aid, sku=sku, barcodes=list(bars), active=active)


class CatalogPreflightTest(unittest.TestCase):
    def assert_status(self, odoo, axar, status):
        row, = compare(odoo, axar)["results"]
        self.assertEqual(row["status"], status)
        return row

    def test_sku_and_barcode_exact_and_leading_zero_preserved(self):
        row = self.assert_status([o()], [a()], "review_candidate")
        self.assertEqual(row["evidence"], ["sku", "barcode"])
        self.assertEqual(row["axar_candidates"], [10])
        self.assert_status([o(sku=False, bar="12")], [a()], "unmatched")

    def test_one_identifier_produces_review_not_approval(self):
        row = self.assert_status([o(bar=False)], [a()], "review_candidate")
        self.assertEqual(row["evidence"], ["sku"])
        self.assert_status([o(sku=False)], [a()], "review_candidate")

    def test_disagreeing_identifiers_are_not_a_match(self):
        self.assert_status([o(bar="002")], [a()], "conflict")
        self.assert_status([o(bar="002")], [a(), a(11, "COFFEE", ("002",))], "conflict")
        self.assert_status([o(sku="COFFEE")], [a()], "conflict")

    def test_duplicate_matches_are_conflicts(self):
        self.assert_status([o()], [a(), a(11)], "conflict")
        result = compare([o(), o(2, bar=False)], [a()])
        self.assertEqual(result["counts"], {"conflict": 2})

    def test_inactive_and_empty_are_separate(self):
        self.assert_status([o(active=False)], [a()], "inactive_odoo")
        self.assert_status([o()], [a(active=False)], "inactive_axar")
        self.assert_status([o(sku=False, bar=False)], [a()], "missing_identifiers")
        self.assert_status([o(sku="TEA", bar="99")], [a()], "unmatched")

    def test_rejects_numeric_barcode_duplicate_ids_and_implicit_active(self):
        for bad in ([o(bar=12)], [o(), o()], [{"id": 1, "barcode": "0012"}]):
            with self.assertRaises(ValueError):
                compare(bad, [a()])

    def test_no_case_guessing_and_deterministic_order(self):
        self.assert_status([o(sku="water", bar=False)], [a()], "unmatched")
        rows = [o(8, "UNKNOWN", False), o()]
        self.assertEqual(compare(rows, [a()]), compare(rows[::-1], [a()]))


if __name__ == "__main__":
    unittest.main()
