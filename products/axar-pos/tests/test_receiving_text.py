"""Text parsing is a candidate, not an accepted stock document."""
import pytest
from axar_pos.receiving_text import parse

from test_inventory import inv  # noqa:F401
from test_people_admin import people  # noqa:F401

def test_estonian_multirow_original_and_exact_amounts():
    s="""SAATELEHT
NR: SL-123
Kuupäev: 10.03.2026
Kood | Nimi | Kogus | Ühik | Neto | KM %
K-01 | Õun | 10 000 | g | 25,00 | 24%
M-20 | Piim 2,5% | 2,5 | l | 5,00 | 24%
Transport neto: 1,00
NETO KOKKU: 31,00"""
    r=parse(s)
    assert r["issues"]==[] and not r["confirmed"]
    assert (r["doc_type"],r["doc_no"],r["doc_date"],r["paper_net_cents"],r["freight_cents"])==("delivery_note","SL-123","2026-03-10",3100,100)
    assert [(x["code"],x["name"],x["quantity"],x["unit"],x["net_cents"],x["vat_rate_bp"]) for x in r["lines"]]==[
        ("K-01","Õun","10000","g",2500,2400),("M-20","Piim 2,5%","2,5","l",500,2400)]
    assert r["lines"][0]["source_text"]=="K-01 | Õun | 10 000 | g | 25,00 | 24%"


@pytest.mark.parametrize("line",["Õun 2 kg 5,00","Õun 2 kg 5,00 1%0","Õun 2 kg 5.OO 24%","Õun 2 kg 5,00 124%"])
def test_unknown_or_corrupted_rows_are_not_fabricated(line):
    r=parse("Saateleht nr SL1\nKuupäev 2026-03-10\n"+line+"\nTransport neto 0,00\nNeto kokku 5,00")
    assert r["lines"]==[] and line in r["unparsed_lines"] and "unparsed_source_lines" in r["issues"]
    assert not r["confirmed"]


def test_conflicting_headers_and_invoice_held():
    r=parse("ARVE\nNR: 101\nNR: 102\nKuupäev 31.02.2026\nÕun 2 kg 5,00 24%\nKokku 6,20\nTransport 0,00")
    assert r["doc_no"] is None and r["doc_date"] is None and r["paper_net_cents"] is None and r["freight_cents"] is None
    assert "conflicting_doc_no" in r["issues"] and "invoice_requires_existing_receipt_reconciliation" in r["issues"]
    assert "Kokku 6,20" in r["unparsed_lines"]
    assert not r["confirmed"]


def test_missing_line_cannot_be_hidden_by_equal_total():
    r=parse("SAATELEHT nr A1\nKuupäev 2026-03-10\nÕun 2 kg 5,00 24%\n????\nTransport neto 0,00\nNeto kokku 5,00")
    assert r["paper_net_cents"]==500 and len(r["lines"])==1
    assert "unparsed_source_lines" in r["issues"] and not r["confirmed"]


def test_total_discrepancy_kept_not_rebalanced():
    r=parse("SAATELEHT nr A1\nKuupäev 2026-03-10\nÕun 2 kg 5,00 24%\nTransport neto 0,00\nNeto kokku 5,01")
    assert "total_mismatch" in r["issues"] and r["lines"][0]["net_cents"]==500 and r["paper_net_cents"]==501


def test_text_endpoint_and_suggestions_do_not_confirm(inv,people):
    from test_ai_receiving import extraction,preview
    owner=people[0]
    raw="SAATELEHT nr A1\nKuupäev 2026-03-10\nKartul 10000 g 50,00 24%\nTransport neto 0,00\nNeto kokku 50,00"
    r=owner.post("/api/v1/admin/ai/receiving/parse-text",{"text":raw})
    assert r.status_code==200,r.text
    result=r.json();assert not result["confirmed"] and result["lines"][0]["quantity"]=="10000"
    e=extraction(inv);e["ocr_text"]=raw
    p=preview(owner,e)
    row=p["rows"][0]
    assert not row["confirmed"] and row["prefill_item_id"] is None
    assert row["suggestions"][0]["item_id"]==inv["potato"] and row["suggestions"][0]["uom"]=="kg"
    assert row["suggestions"][0]["compatible_base_unit"]
    assert inv["m"].post("/api/v1/admin/ai/receiving/parse-text",{"text":raw}).status_code==403


def test_unparsed_ocr_requires_explicit_resolution(inv,people):
    from test_ai_receiving import extraction,preview,preparation
    owner=people[0];e=extraction(inv)
    e["ocr_text"]="SAATELEHT nr A1\nKuupäev 2026-03-10\nKartul 10000 g 50,00 24%\n???\nTransport neto 0,00\nNeto kokku 50,00"
    p=preview(owner,e)
    assert "unparsed_text_needs_resolution" in p["issues"]
    assert preparation(owner,e,p,inv["potato"]).status_code==422
    e["ocr_resolution_note"]="Kontrollisin originaali, tundmatu tekst oli ainult tarnija aadress."
    p=preview(owner,e)
    assert "unparsed_text_needs_resolution" not in p["issues"]
    assert preparation(owner,e,p,inv["potato"]).status_code==200


def test_explicit_learning_only_after_archiving_and_next_known_prefill(inv,people):
    from test_receiving_source import request_body, ARCHIVE, PNG
    from test_ai_receiving import extraction,preview
    owner=people[0]
    body=request_body(inv,owner)
    body["review"]["choices"][0]["remember_name"]=True
    r=owner.post("/api/v1/admin/ai/receiving/prepare",body["review"])
    assert r.status_code==200,r.text
    # Prepare has not learned anything.
    names=f"/api/v1/inventory/suppliers/{inv['sup']}/names"
    assert owner.get(names).json()==[]
    body["selection_hash"]=r.json()["selection_hash"]
    archived=owner.post(ARCHIVE,body)
    assert archived.status_code==201,archived.text
    result=archived.json()
    assert result["evidence"]["learned_changes"][0]["name"]=="Kartul"
    assert len(owner.get(names).json())==1
    e=extraction(inv);e["doc_no"]="NEXT"
    p=preview(owner,e)
    row=p["rows"][0]
    assert row["match"]["status"]=="matched" and row["prefill_item_id"]==inv["potato"]
    assert row["confirmed"] is False

@pytest.mark.parametrize("line,qty,hint",[
    ("Piim | 2,5 | 1 | 5,00 | 24%","2,5",["l"]),
    ("Piim 2,5 1 5,00 24%","2,5",["l"]),
    ("Õun 2 kast 5,00 24%","2",[]),
    ("Piim | 2,51 | 5,00 | 24%",None,[])])
def test_unreadable_unit_preserves_other_fields_without_guess(line,qty,hint):
    r=parse("Saateleht nr A1\nKuupäev 2026-03-10\n"+line+"\nTransport neto 0,00\nNeto kokku 5,00")
    row=r["lines"][0]
    assert row["quantity"]==qty and row["unit"] is None and row["unit_suggestions"]==hint
    assert row["net_cents"]==500 and row["vat_rate_bp"]==2400
    assert "uncertain_row_fields" in r["issues"] and not r["confirmed"]


def test_wrapped_and_compact_rows_kept_without_inventing_product():
    r=parse("Saateleht nr A1\nKuupäev 2026-03-10\nÕun\n10000 g 25,00 24%\nPiim 2,5l 5,00 24%\nTransport neto 0,00\nNeto kokku 30,00")
    assert len(r["lines"])==2 and r["lines"][0]["source_text"]=="Õun\n10000 g 25,00 24%"
    assert r["lines"][1]["name"]=="Piim" and r["lines"][1]["unit"]=="l"
    assert "wrapped_source_row" in r["lines"][0]["review_flags"] and not r["confirmed"]
