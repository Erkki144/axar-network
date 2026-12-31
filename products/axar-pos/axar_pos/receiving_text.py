"""Conservative text-only extraction pilot for local OCR output.

This does not call an OCR model, pick stock items, approve a document or post.
Only explicit labeled header fields and a few strict row shapes are recognized.
Unrecognized source lines and contradictory values remain visible. Exact
arithmetic is followed by the existing human-reviewed receiving workflow.
"""
from datetime import date
import re
from .receiving import UNITS

MAX_TEXT = 128_000
MAX_ROWS = 500
AMOUNT = r"[0-9]{1,7}(?:[.,][0-9]{1,2})?"
QTY = r"(?:[0-9]{1,12}|[0-9]{1,3}(?:[ \u00a0][0-9]{3}){1,3})(?:[.,][0-9]{1,6})?"
# Keep even an unrecognized unit token as evidence. Never turn 1/I into l automatically.
UNIT = r"(?:[A-Za-zÕÄÖÜõäöü]{1,12}|\[?1\]?)"
SEP = r"\s*[|;]\s*"
HEADER_NR = re.compile(r"^(?:(?:saateleht|arve)\s+)?(?:nr\.?|number)\s*[:#]?\s*([\w./-]{1,64})$", re.I)
HEADER_DATE = re.compile(r"^(?:kuupäev|kuupaev|date)\s*:?\s*(\d{4}-\d{2}-\d{2}|\d{1,2}[.]\d{1,2}[.]\d{4})$",re.I)
TOTAL = re.compile(rf"^(?:neto\s+kokku|kokku\s+neto|summa\s+km[- ]ta)\s*:?\s*(?:eur\s*)?({AMOUNT})\s*(?:€|eur)?$",re.I)
FREIGHT = re.compile(rf"^(?:transport|veokulu)\s+(?:neto|km[- ]ta)\s*:?\s*({AMOUNT})\s*(?:€|eur)?$",re.I)
ROW_TAIL = re.compile(rf"^(?P<name>.+?)\s+(?P<qty>{QTY})\s+(?P<unit>{UNIT})\s+(?P<net>{AMOUNT})\s*(?:€\s*)?(?P<vat>{AMOUNT})\s*%$",re.I)
ROW_COMPACT = re.compile(rf"^(?P<name>.+?)\s+(?P<qty>{QTY})(?P<unit>kg|g|gr|l|ltr|dl|cl|ml|tk|pcs|kpl)\s+(?P<net>{AMOUNT})\s*(?:€\s*)?(?P<vat>{AMOUNT})\s*%$",re.I)
WRAPPED_TAIL = re.compile(rf"^{QTY}\s+{UNIT}\s+{AMOUNT}\s*(?:€\s*)?{AMOUNT}\s*%$",re.I)
ROW_DELIM = re.compile(rf"^(?:(?P<code>[^|;]{{1,64}}){SEP})?(?P<name>[^|;]{{1,200}}){SEP}(?P<qty>{QTY})(?:{SEP}|\s+)(?P<unit>{UNIT}){SEP}(?P<net>{AMOUNT})\s*(?:€)?{SEP}(?P<vat>{AMOUNT})\s*%$",re.I)
ROW_FUSED = re.compile(rf"^(?:(?P<code>[^|;]{{1,64}}){SEP})?(?P<name>[^|;]{{1,200}}){SEP}(?P<qty>{QTY}){SEP}(?P<net>{AMOUNT})\s*(?:€)?{SEP}(?P<vat>{AMOUNT})\s*%$",re.I)
HEADER_PAIR = re.compile(r"^(?P<n>(?:(?:saateleht|arve)\s+)?(?:nr\.?|number)\s*[:#]?\s*[\w./-]{1,64})\s+(?P<d>(?:kuupäev|kuupaev|date)\s*:?\s*(?:\d{4}-\d{2}-\d{2}|\d{1,2}[.]\d{1,2}[.]\d{4}))$",re.I)
COLUMN = re.compile(r"^(?:(?:kood|sku)[\s|;]+)?(?:nimi|kauba nimetus|toode)[\s|;]+(?:kogus)[\s|;]+(?:ühik|uhik)[\s|;]+(?:neto)[\s|;]+(?:km|vat)\s*%?$",re.I)


def exact_cents(text):
    if not re.fullmatch(AMOUNT,text):
        return None
    a, _, b = text.replace(",",".").partition(".")
    n=int(a)*100+int(b.ljust(2,"0") or "0")
    return n if n<=100_000_000 else None


def iso_day(text):
    try:
        if "." in text:
            d,m,y=map(int,text.split("."))
            return date(y,m,d).isoformat()
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return None


def row_value(raw):
    text=raw.strip()
    if not text or len(raw)>500:
        return None
    m=ROW_DELIM.fullmatch(text) or ROW_FUSED.fullmatch(text) or ROW_TAIL.fullmatch(text) or ROW_COMPACT.fullmatch(text)
    if not m:return None
    g=m.groupdict();name=g["name"].strip();code=g.get("code")
    if not name or len(name)>200 or not any(c.isalpha() for c in name):return None
    raw_qty=g["qty"].replace(" ","").replace("\u00a0","")
    seen=g.get("unit")
    unit=seen.casefold() if seen and seen.casefold() in UNITS and seen!="%" else None
    vat=exact_cents(g["vat"]);net=exact_cents(g["net"])
    if vat is None or vat>10000 or net is None:return None
    flags=[];hints=[]
    if not seen:flags.append("quantity_unit_fused_or_missing")
    elif unit is None:
        flags.append("unit_unresolved")
        if seen.strip("[]()").casefold() in ("1","i","|"):hints=["l"]
    return {"source_text":raw,"name":name,"code":code.strip() if code else None,"barcode":None,
            "quantity":raw_qty if seen else None,"unit":unit,"net_cents":net,"vat_rate_bp":vat,
            "unit_as_read":seen,"quantity_as_read":g["qty"],"unit_suggestions":hints,"review_flags":flags}


def parse(text):
    if not isinstance(text,str) or len(text)>MAX_TEXT:
        raise ValueError("OCR text exceeds the review limit")
    values={k:set() for k in ("doc_type","doc_no","doc_date","paper_net_cents","freight_cents")}
    rows=[];unparsed=[];issues=[]
    raw_lines=[]
    for raw in text.splitlines():
        pair=HEADER_PAIR.fullmatch(raw.strip())
        raw_lines.extend([pair["n"],pair["d"]] if pair else [raw])
    wrapped={}
    for i,raw in enumerate(raw_lines[:-1]):
        name=raw.strip();tail=raw_lines[i+1].strip()
        if (name and len(name)<=200 and any(c.isalpha() for c in name)
                and not any(m.fullmatch(name) for m in (HEADER_NR,HEADER_DATE,TOTAL,FREIGHT,COLUMN))
                and name.casefold() not in ("saateleht","arve","invoice","delivery note")
                and row_value(raw) is None and WRAPPED_TAIL.fullmatch(tail)):
            candidate=row_value(name+" "+tail)
            if candidate is not None and len(raw+"\n"+raw_lines[i+1])<=500:
                candidate["source_text"]=raw+"\n"+raw_lines[i+1]
                candidate["review_flags"].append("wrapped_source_row")
                wrapped[i]=candidate
    consumed=set()
    for i,raw in enumerate(raw_lines):
        if i in consumed:continue
        if i in wrapped and len(rows)<MAX_ROWS:
            rows.append(wrapped[i]);consumed.add(i+1);continue
        x=raw.strip()
        if not x or re.fullmatch(r"[-= _|]+",x):continue
        low=x.casefold()
        if low in ("saateleht","delivery note"):values["doc_type"].add("delivery_note");continue
        if low in ("arve","invoice","saateleht-arve","arve-saateleht"):values["doc_type"].add("invoice");continue
        m=HEADER_NR.fullmatch(x)
        if m:
            values["doc_no"].add(m[1])
            if low.startswith("saateleht "):values["doc_type"].add("delivery_note")
            elif low.startswith("arve "):values["doc_type"].add("invoice")
            continue
        m=HEADER_DATE.fullmatch(x)
        if m:
            day=iso_day(m[1])
            if day:values["doc_date"].add(day)
            else:unparsed.append(raw)
            continue
        m=TOTAL.fullmatch(x)
        if m:
            n=exact_cents(m[1])
            if n is not None:values["paper_net_cents"].add(n)
            else:unparsed.append(raw)
            continue
        m=FREIGHT.fullmatch(x)
        if m:
            n=exact_cents(m[1])
            if n is not None:values["freight_cents"].add(n)
            else:unparsed.append(raw)
            continue
        if COLUMN.fullmatch(x):continue
        r=row_value(raw)
        if r is not None and len(rows)<MAX_ROWS:rows.append(r)
        else:unparsed.append(raw)
    header={}
    for k,options in values.items():
        header[k]=next(iter(options)) if len(options)==1 else None
        if len(options)>1:issues.append(f"conflicting_{k}")
        elif not options:issues.append(f"missing_{k}")
    if header["doc_type"]=="invoice":issues.append("invoice_requires_existing_receipt_reconciliation")
    if not rows:issues.append("no_recognized_rows")
    if unparsed:issues.append("unparsed_source_lines")
    if any(row["review_flags"] for row in rows):issues.append("uncertain_row_fields")
    if header["paper_net_cents"] is not None and header["freight_cents"] is not None and rows:
        if sum(r["net_cents"] for r in rows)+header["freight_cents"]!=header["paper_net_cents"]:
            issues.append("total_mismatch")
    return {**header,"lines":rows,"unparsed_lines":unparsed,"issues":issues,
            "confirmed":False,"status":"human_review_required"}
