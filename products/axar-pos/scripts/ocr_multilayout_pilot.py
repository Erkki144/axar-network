"""Opt-in synthetic benchmark, never parses user files or posts anything.

50 generated images: 10 genuinely different header/row layouts, 5 perturbations.
Local Tesseract English+Estonian, optional local PDF text later. This does not
claim a general-purpose invoice reader; exact false nonempty fields are measured.
"""
import argparse
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance
from axar_pos.receiving_text import parse

FIELDS=("doc_type","doc_no","doc_date","paper_net_cents","freight_cents")
LINE_KEYS=("name","code","quantity","unit","net_cents","vat_rate_bp")
FONTDIR=Path("/usr/share/fonts/truetype/dejavu")


def layout(n):
    no=f"SL-{1200+n}"
    header=["SAATELEHT",f"NR: {no}","Kuupäev: 10.03.2026"]
    letter=["Õun","Piim 2,5%"]
    names=["K-01","M-20"] if n in (0,1,3,5,8) else [None,None]
    q=["10000","2,5"]
    units=["g","l"]
    price=["25,00","5,00"]
    tail=["Transport neto: 1,00","Neto kokku: 31,00"]
    expected={"doc_type":"delivery_note","doc_no":no,"doc_date":"2026-03-10","paper_net_cents":3100,"freight_cents":100,
              "lines":[dict(name=letter[i],code=names[i],quantity=q[i],unit=units[i],net_cents=[2500,500][i],vat_rate_bp=2400) for i in range(2)]}
    if n==0:
        body=["Kood | Nimi | Kogus | Ühik | Neto | KM %"] + [f"{names[i]} | {letter[i]} | {q[i]} | {units[i]} | {price[i]} | 24%" for i in range(2)]
    elif n==1:
        header=[f"Saateleht nr {no}","Kuupäev: 2026-03-10"]
        body=[f"{names[i]}; {letter[i]}; {q[i]} {units[i]}; {price[i]}; 24%" for i in range(2)]
    elif n==2:
        body=["Nimi    Kogus    Ühik    Neto    KM %"]+[f"{letter[i]}    {q[i]}    {units[i]}    {price[i]}    24%" for i in range(2)]
    elif n==3:
        header=["Kuupäev: 10.03.2026","SAATELEHT",f"NR: {no}"]
        body=[f"{names[i]} | {letter[i]} | {q[i]} {units[i]} | {price[i]} € | 24%" for i in range(2)]
        tail=["Kokku neto: 31,00 EUR","Veokulu neto: 1,00"]
    elif n==4:
        header=[f"Saateleht nr {no}","KUUPAEV 2026-03-10"]
        body=[f"{letter[i]} | {q[i]} | {units[i]} | {price[i]} | 24%" for i in range(2)]
        tail=["Summa KM-ta: 31,00","Transport neto: 1,00"]
    elif n==5:
        header=["SAATELEHT",f"NUMBER: {no}","Date: 2026-03-10"]
        body=[f"{names[i]};{letter[i]};{q[i]};{units[i]};{price[i]};24%" for i in range(2)]
    elif n==6:
        # Same line contains two header fields: ambiguous for this strict parser.
        header=["SAATELEHT",f"NR: {no}          Kuupäev: 10.03.2026"]
        body=[f"{letter[i]}   {q[i]} {units[i]}   {price[i]}   24%" for i in range(2)]
    elif n==7:
        # Wrapped rows are deliberately unsupported; their source text must be held.
        body=[]
        for i in range(2):body.extend([letter[i],f"   {q[i]} {units[i]}    {price[i]}    24%"])
    elif n==8:
        header=[f"Saateleht nr {no}","Kuupäev: 10.03.2026"]
        body=[f"{names[0]} | {letter[0]} | 10 000 | g | 25,00 | 24%",
              f"{names[1]} | {letter[1]} | 2,5 | l | 5,00 | 24%"]
        tail=["Transport neto: 1,00 €","Neto kokku: EUR 31,00"]
    else:
        header=["ARVE",f"NR: {no}","Kuupäev: 10.03.2026"];expected["doc_type"]="invoice"
        body=[f"{letter[i]} | {q[i]} {units[i]} | {price[i]} | 24%" for i in range(2)]
    return header,body,tail,expected


def generate(n,p):
    header,body,tail,truth=layout(n)
    im=Image.new("L",(1400,800),255);d=ImageDraw.Draw(im)
    family=["DejaVuSans.ttf","DejaVuSansMono.ttf","DejaVuSerif.ttf"][n%3]
    f=ImageFont.truetype(str(FONTDIR/family),32+n%3*3)
    title=ImageFont.truetype(str(FONTDIR/"DejaVuSans.ttf"),40)
    y=30
    for j,line in enumerate(header):
        d.text((40+(j%2)*n*3,y),line,font=title if j==0 else f,fill=0);y+=65
    d.line((40,y,1360,y),fill=96,width=2);y+=24
    for j,line in enumerate(body):
        d.text((40+(n%3)*15,y),line,font=f,fill=0);y+=58
    d.line((40,y,1360,y),fill=96,width=2);y+=20
    for j,line in enumerate(tail):
        d.text((40 if n%2==0 else 350,y),line,font=f,fill=0);y+=60
    if p==1:im=im.rotate(2.5,resample=Image.Resampling.BICUBIC,fillcolor=255)
    if p==2:im=im.filter(ImageFilter.GaussianBlur(1.7))
    if p==3:im=ImageEnhance.Contrast(im).enhance(.25)
    if p==4:im=im.resize((520,300),Image.Resampling.LANCZOS).resize((1400,800),Image.Resampling.BICUBIC)
    return im,truth


def comparable(k,v):
    if k=="quantity" and v is not None:
        try:return Decimal(v.replace(",","."))
        except Exception:return v
    return v


def compare(got,truth):
    pairs=[(k,got.get(k),truth[k]) for k in FIELDS]
    for i,expected in enumerate(truth["lines"]):
        line=got["lines"][i] if len(got["lines"])>i else {}
        pairs.extend((f"{i+1}.{k}",line.get(k),expected[k]) for k in LINE_KEYS)
    right=[];missing=[];wrong=[]
    for k,a,b in pairs:
        if comparable(k.split(".")[-1],a)==comparable(k.split(".")[-1],b):right.append(k)
        elif a is None:missing.append(k)
        else:wrong.append(k)
    return {"correct_fields":len(right),"total_fields":len(pairs),"missing_fields":missing,
            "wrong_nonempty_fields":wrong,"exact_document":len(right)==len(pairs) and len(got["lines"])==len(truth["lines"]),
            "unparsed_lines":got["unparsed_lines"],"issues":got["issues"],"confirmed":got["confirmed"]}


def main():
    arg=argparse.ArgumentParser();arg.add_argument("--tessdata",required=True);a=arg.parse_args()
    tess=Path(a.tessdata)
    report={"scope":"10 distinct synthetic document layouts, two rows each, 5 distortions; no operational OCR or real data",
            "engine":subprocess.check_output(["tesseract","--version"],text=True).splitlines()[0],
            "est_sha256":hashlib.sha256((tess/"est.traineddata").read_bytes()).hexdigest(),"samples":[]}
    with tempfile.TemporaryDirectory() as tmp:
        path=Path(tmp)/"synthetic.png"
        for n in range(10):
            for p in range(5):
                im,truth=generate(n,p);im.save(path)
                text=subprocess.check_output(["tesseract",str(path),"stdout","--tessdata-dir",str(tess),"-l","est+eng","--psm","6"],
                    text=True,stderr=subprocess.DEVNULL,timeout=25)
                row=compare(parse(text),truth);report["samples"].append({"layout":n,"perturbation":p,**row})
    rs=report["samples"]
    report.update(documents=len(rs),exact_documents=sum(r["exact_document"] for r in rs),
      correct_fields=sum(r["correct_fields"] for r in rs),total_fields=sum(r["total_fields"] for r in rs),
      wrong_nonempty_fields=sum(len(r["wrong_nonempty_fields"]) for r in rs),
      missing_fields=sum(len(r["missing_fields"]) for r in rs),documents_with_issues=sum(bool(r["issues"]) for r in rs),
      auto_confirmed=sum(r["confirmed"] for r in rs))
    print(json.dumps(report,indent=2,ensure_ascii=False))


if __name__=="__main__":
    main()
