"""Opt-in local-only OCR measurement, NO operational extraction or posting.
Run with system Python, Pillow, Tesseract 5 and DejaVu fonts.
50 synthetic images (10 font/layout variations x 5 perturbations); no real files.
"""
import json
import re
import subprocess
import tempfile
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance

FIELDS = {"doc_no": "TEST-1234", "doc_date": "2026-03-10", "paper_net": "50,00",
          "code": "POTATO", "name": "Kartul", "quantity": "10", "unit": "kg",
          "net": "50,00", "vat": "24%"}
PATTERNS = {"doc_no":r"NR:\s*(TEST-\d{4})\s*$", "doc_date":r"KUUPAEV:\s*(\d{4}-\d{2}-\d{2})\s*$",
            "paper_net":r"NETO KOKKU:\s*(\d+,\d{2})\s*$"}
ROW = re.compile(r"^([A-Z]+)\s+(\w+)\s+(\d+)\s+(kg|g|l|pcs)\s+(\d+,\d{2})\s+(\d+%)\s*$",re.M)
FONTDIR=Path("/usr/share/fonts/truetype/dejavu")


def sample(layout, severity):
    im=Image.new("L",(1200,540),255);d=ImageDraw.Draw(im)
    base=["DejaVuSans.ttf","DejaVuSansMono.ttf","DejaVuSerif.ttf"][layout%3]
    f=ImageFont.truetype(str(FONTDIR/base),32+layout%5*2)
    x=50+layout*9;y=25
    for line in ["SAATELEHT","NR: TEST-1234","KUUPAEV: 2026-03-10",
                 "KOOD  NIMI  KOGUS  UHIK  NETO  KM",
                 "POTATO  Kartul  10  kg  50,00  24%","NETO KOKKU: 50,00"]:
        d.text((x,y),line,font=f,fill=0);y+=70
    if severity==1: im=im.rotate(2.5,resample=Image.Resampling.BICUBIC,fillcolor=255)
    if severity==2: im=im.filter(ImageFilter.GaussianBlur(1.7))
    if severity==3: im=ImageEnhance.Contrast(im).enhance(.25)
    if severity==4: im=im.resize((450,203),Image.Resampling.LANCZOS).resize((1200,540),Image.Resampling.BICUBIC)
    return im


def parse(text):
    got={}
    for name,pat in PATTERNS.items():
        matches=re.findall(pat,text,re.M)
        got[name]=matches[0] if len(matches)==1 else None
    rows=ROW.findall(text)
    got.update(dict(zip(("code","name","quantity","unit","net","vat"), rows[0] if len(rows)==1 else [None]*6)))
    return got


def main():
    report={"scope":"synthetic one-row template, 10 style variations, 5 perturbations; English OCR only",
            "engine":subprocess.check_output(["tesseract","--version"],text=True).splitlines()[0],
            "samples":[]}
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"synthetic.png"
        for layout in range(10):
            for severity in range(5):
                sample(layout,severity).save(path)
                text=subprocess.check_output(["tesseract",str(path),"stdout","-l","eng","--psm","6"],
                                             text=True,stderr=subprocess.DEVNULL,timeout=20)
                got=parse(text)
                correct=sum(got[k]==v for k,v in FIELDS.items())
                report["samples"].append({"layout":layout,"perturbation":severity,"correct_fields":correct,
                  "missing_fields":[k for k in FIELDS if got[k] is None],
                  "incorrect_nonempty_fields":[k for k in FIELDS if got[k] is not None and got[k]!=FIELDS[k]],
                  "exact_document":correct==len(FIELDS),"auto_confirmed":False})
    rows=report["samples"];report.update(document_count=len(rows),exact_documents=sum(r["exact_document"] for r in rows),
      correct_fields=sum(r["correct_fields"] for r in rows),total_fields=len(rows)*len(FIELDS),
      incorrect_nonempty=sum(len(r["incorrect_nonempty_fields"]) for r in rows),auto_confirmed=0)
    print(json.dumps(report,indent=2))


if __name__=="__main__":
    main()
