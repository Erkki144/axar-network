"""Install optional, pinned Apache-2.0 browser-local OCR assets.

Run once on a development/deployment computer; no external request is made
by the application at runtime. Downloaded archives are verified before
extracting only the named files. No install scripts or external model calls.
"""
import argparse
import base64
import gzip
import hashlib
import io
import json
from pathlib import Path
import tarfile
import urllib.request

PACKAGES={
 "tesseract.tgz":("https://registry.npmjs.org/tesseract.js/-/tesseract.js-6.0.1.tgz",
 "sha512-/sPvMvrCtgxnNRCjbTYbr7BRu0yfWDsMZQ2a/T5aN/L1t8wUQN6tTWv6p6FwzpoEBA0jrN2UD2SX4QQFRdoDbA==",
 {"package/dist/tesseract.min.js":"tesseract.min.js","package/dist/worker.min.js":"worker.min.js",
  "package/LICENSE.md":"LICENSE-tesseract.md","package/dist/tesseract.min.js.LICENSE.txt":"LICENSE-tesseract-bundle.txt",
  "package/dist/worker.min.js.LICENSE.txt":"LICENSE-worker-bundle.txt"}),
 "core.tgz":("https://registry.npmjs.org/tesseract.js-core/-/tesseract.js-core-6.0.0.tgz",
 "sha512-1Qncm/9oKM7xgrQXZXNB+NRh19qiXGhxlrR8EwFbK5SaUbPZnS5OMtP/ghtqfd23hsr1ZvZbZjeuAGcMxd/ooA==",
 {"package/tesseract-core-lstm.wasm.js":"tesseract-core-lstm.wasm.js",
  "package/tesseract-core-lstm.wasm":"tesseract-core-lstm.wasm","package/LICENSE":"LICENSE-core"}),
}
LANGS={"eng":"7d4322bd2a7749724879683fc3912cb542f19906c83bcc1a52132556427170b2",
       "est":"515d4a773682b286369511e83fe412bcff16a92a886f99c761c1d760a7e30456"}
MODEL="https://raw.githubusercontent.com/tesseract-ocr/tessdata_fast/65727574dfcd264acbb0c3e07860e4e9e9b22185/"

def get(url,name,local):
    if local and (local/name).is_file():return (local/name).read_bytes()
    with urllib.request.urlopen(url,timeout=60) as r:
        data=r.read(32*1024*1024+1)
    if len(data)>32*1024*1024:raise RuntimeError("asset too large")
    return data

def install(out,local=None):
    files={}
    for name,(url,integrity,members) in PACKAGES.items():
        raw=get(url,name,local)
        if "sha512-"+base64.b64encode(hashlib.sha512(raw).digest()).decode()!=integrity:
            raise RuntimeError("package integrity mismatch: "+name)
        with tarfile.open(fileobj=io.BytesIO(raw),mode="r:gz") as t:
            for src,dst in members.items():
                member=t.getmember(src)
                if not member.isfile() or member.size>16*1024*1024:raise RuntimeError("invalid package member")
                files[dst]=t.extractfile(member).read()
    for lang,want in LANGS.items():
        raw=get(MODEL+lang+".traineddata",lang+".traineddata",local)
        if hashlib.sha256(raw).hexdigest()!=want:raise RuntimeError("language integrity mismatch: "+lang)
        files[lang+".traineddata.gz"]=gzip.compress(raw,mtime=0)
    # Model repository is Apache-2.0; include its exact pinned license.
    license_data=get(MODEL+"LICENSE","LICENSE-tessdata",local)
    if hashlib.sha256(license_data).hexdigest()!="cfc7749b96f63bd31c3c42b5c471bf756814053e847c10f3eb003417bc523d30":
        raise RuntimeError("model license integrity mismatch")
    files["LICENSE-tessdata"]=license_data
    out.mkdir(parents=True,exist_ok=True)
    (out/"manifest.json").unlink(missing_ok=True)
    for name,data in files.items():(out/name).write_bytes(data)
    manifest={"version":"6.0.1/core6.0.0","languages":["est","eng"],"source":"pinned local files",
              "files":{n:hashlib.sha256(b).hexdigest() for n,b in sorted(files.items())}}
    (out/"manifest.json").write_text(json.dumps(manifest,indent=2))
    print("Installed",sum(map(len,files.values())),"bytes; no runtime network dependency.")

if __name__=="__main__":
    p=argparse.ArgumentParser();p.add_argument("--source-dir",type=Path);p.add_argument("--output",type=Path,
        default=Path(__file__).resolve().parents[1]/"axar_pos/ocr_assets");a=p.parse_args()
    install(a.output,a.source_dir)
