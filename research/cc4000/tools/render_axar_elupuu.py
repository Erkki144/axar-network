"""Render axar-lineage.json as one self-contained interactive page (works offline, no libraries).

Layers left to right: button -> API route -> table -> column, and route -> event -> consumer ->
table. Click anything: what feeds it (upstream) and what it reaches (downstream) light up.

    python -I render_axar_elupuu.py axar-lineage.json axar-elupuu.html
"""

import json
import sys
from pathlib import Path


def graph(lin: dict) -> dict:
    nodes, down = {}, {}

    def node(kind, key, label, info=None):
        nid = f"{kind}:{key}"
        if nid not in nodes:
            nodes[nid] = {"k": kind, "l": label, "i": info or ""}
            down[nid] = set()
        return nid

    def edge(a, b):
        down[a].add(b)

    tables_cols = {}
    for n in lin["nodes"]:
        if n["route"].startswith("GET ") and not n["ui"]:
            continue
        perm = f"{n['realm'] or '?'} · {n['permission'] or 'avalik/sessioon'}" + (f" · {', '.join(n['roles'])}" if n["roles"] else "")
        r = node("R", n["route"], n["route"], f"{perm} · testides {n['calls']}×" if n["measured"] else ("lugemine" if n["route"].startswith("GET ") else "kirjutamist testides ei mõõdetud"))
        for u in n["ui"]:
            for b in u["buttons"] or [f"({u['function'] or '?'})"]:
                edge(node("B", b, b, f"{u['file']}:{u['line']}"), r)
        for t, w in n["writes"].items():
            tn = node("T", t, t)
            edge(r, tn)
            tables_cols[t] = w["cols"]
        for ev in n["events"]:
            edge(r, node("E", ev, ev))
    for ev, cons in lin["consumers"].items():
        e = node("E", ev, ev)
        for c in cons:
            k = node("K", c["consumer"] + "<" + ev, c["consumer"], f"< {ev} · {c['calls']}×")
            edge(e, k)
            for t in c["writes"]:
                edge(k, node("T", t, t))
    for t in list(tables_cols):
        for c in tables_cols[t]:
            edge(f"T:{t}", node("C", f"{t}.{c}", c, t))
    never = lin.get("columns_never_written", {})
    for t, cs in never.items():
        if f"T:{t}" in nodes:
            for c in cs:
                edge(f"T:{t}", node("C", f"{t}.{c}", c, f"{t} · ükski mõõdetud tegevus ei kirjuta"))
    ids = sorted(nodes)
    ix = {k: i for i, k in enumerate(ids)}
    return {"n": [[nodes[k]["k"], nodes[k]["l"], nodes[k]["i"]] for k in ids],
            "d": [[ix[a], ix[b]] for a in ids for b in sorted(down[a])]}


PAGE = """<title>AXAR elupuu</title>
<meta name="claude:search" content="Interactive multi-layer map of the AXAR ONE point-of-sale system: tap a button, API route, database table, column, event or background consumer to light up everything that feeds it and everything it reaches. Columns of chips on a deep navy ground with a search field and coverage figures, like a lineage or dependency explorer.">
<meta name="claude:viewport-fit-sides" content="cover">
<link rel="preconnect" href="https://fonts.googleapis.com"><link href="https://fonts.googleapis.com/css2?family=Red+Hat+Display:wght@800&family=Red+Hat+Text:wght@400;600&display=swap" rel="stylesheet">
<style>
:root{color-scheme:dark;--bg:#0b1433;--ink:#eef1ff;--mute:#9aa6d6;--line:#1f2b5c;--b:#3b4fd8;--r:#4fc1c6;--t:#f7e463;--c:#f0b36a;--e:#e8452c;--k:#c48df2}
*{box-sizing:border-box;min-width:0}
body{background:var(--bg);color:var(--ink);font:16px/1.5 "Red Hat Text",system-ui,sans-serif;overflow-x:clip;margin:0}
.band{padding-block:clamp(20px,3vw,40px);padding-left:max(5vw,16px,env(safe-area-inset-left,0px));padding-right:max(5vw,16px,env(safe-area-inset-right,0px))}
h1{font:800 clamp(32px,5vw,48px)/1.05 "Red Hat Display",system-ui,sans-serif;margin:0 0 8px}
p{margin:0 0 12px;max-width:70ch;color:var(--mute)}
.figs{display:flex;flex-wrap:wrap;gap:8px 28px;margin:16px 0}
.figs div{font-size:14px;color:var(--mute)}.figs b{display:block;font:800 26px/1.1 "Red Hat Display",sans-serif;color:var(--ink)}
.bar{display:flex;flex-wrap:wrap;gap:10px;align-items:center;margin:8px 0 16px}
input{font:16px "Red Hat Text",sans-serif;padding:10px 12px;border-radius:8px;border:1px solid var(--line);background:#111c45;color:var(--ink);width:min(100%,360px);min-height:44px}
button{font:600 14px "Red Hat Text",sans-serif;min-height:44px;padding:0 16px;border-radius:8px;border:1px solid var(--line);background:#111c45;color:var(--ink);cursor:pointer}
input:focus-visible,button:focus-visible,.chip:focus-visible{outline:2px solid var(--t);outline-offset:2px}
.cols{display:grid;grid-template-columns:repeat(6,minmax(0,1fr));gap:12px}
@media(max-width:1000px){.cols{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:520px){.cols{grid-template-columns:minmax(0,1fr)}}
.col h2{font:800 15px "Red Hat Display",sans-serif;margin:0 0 8px;display:flex;justify-content:space-between}
.col h2 span{color:var(--mute);font-weight:400}
.list{max-height:62vh;overflow-y:auto;display:flex;flex-direction:column;gap:4px;padding-right:2px}
.chip{flex:none;border:0;border-left:4px solid var(--x);background:#121d48;color:var(--ink);text-align:left;font:14px/1.3 "Red Hat Text",sans-serif;padding:8px 10px;border-radius:6px;min-height:40px;cursor:pointer;overflow-wrap:anywhere}
.chip small{display:block;color:var(--mute);font-size:13px}
.chip.up{background:#1d2f6b}.chip.down{background:#2a2550}.chip.sel{background:var(--x);color:#0b1433}.chip.sel small{color:#0b1433}
.chip.dim{opacity:.28}
.note{font-size:13px;color:var(--mute);margin-top:16px}
.legend{display:flex;gap:16px;flex-wrap:wrap;font-size:13px;color:var(--mute)}
.legend i{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:6px;vertical-align:-1px}
@media(prefers-reduced-motion:no-preference){.chip{transition:opacity .15s,background .15s}}
</style>
<section class="band">
<h1>AXAR elupuu</h1>
<p>Nupust andmeväljani ja raamatupidamise ekspordini – ning tagasi. Vajuta ükskõik millele: helesinine näitab, mis seda toidab, lilla, kuhu see edasi jõuab.</p>
<div class="figs" id="figs"></div>
<div class="bar"><input id="q" type="search" placeholder="Otsi: nupp, marsruut, tabel, väli…" aria-label="Otsi"><button id="clr" type="button">Tühjenda valik</button></div>
<div class="legend"><span><i style="background:#1d2f6b"></i>toidab valitut (ülesvoolu)</span><span><i style="background:#2a2550"></i>valitu mõjutab (allavoolu)</span></div>
</section>
<section class="band" style="padding-top:0"><div class="cols" id="cols"></div>
<p class="note" id="note"></p></section>
<script>
{
const G=__DATA__, META=__META__;
const L=[["B","Nupp","--b"],["R","API ja õigus","--r"],["E","Sündmus","--e"],["K","Tarbija","--k"],["T","Tabel","--t"],["C","Väli","--c"]];
const down=G.n.map(()=>[]),up=G.n.map(()=>[]);
for(const [a,b] of G.d){down[a].push(b);up[b].push(a)}
const esc=s=>String(s).replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
let sel=null;
const reach=(s,adj)=>{const seen=new Set([s]),st=[s];while(st.length){for(const y of adj[st.pop()])if(!seen.has(y)){seen.add(y);st.push(y)}}seen.delete(s);return seen};
function draw(){
  const q=document.getElementById('q').value.trim().toLowerCase();
  const U=sel==null?new Set():reach(sel,up),D=sel==null?new Set():reach(sel,down);
  document.getElementById('cols').innerHTML=L.map(([k,name,v])=>{
    const ids=G.n.map((x,i)=>i).filter(i=>G.n[i][0]===k&&(!q||(G.n[i][1]+' '+G.n[i][2]).toLowerCase().includes(q)));
    const rank=i=>i===sel?2:(U.has(i)||D.has(i))?1:0;
    ids.sort((a,b)=>(rank(b)-rank(a))||G.n[a][1].localeCompare(G.n[b][1]));
    return `<div class="col"><h2>${name}<span>${ids.length}</span></h2><div class="list">`+ids.map(i=>{
      const c=i===sel?'sel':U.has(i)?'up':D.has(i)?'down':sel!=null?'dim':'';
      return `<button type="button" class="chip ${c}" style="--x:var(${v})" data-i="${i}">${esc(G.n[i][1])}${G.n[i][2]?`<small>${esc(G.n[i][2])}</small>`:''}</button>`}).join('')+'</div></div>'}).join('');
}
document.getElementById('cols').addEventListener('click',e=>{const b=e.target.closest('.chip');if(!b)return;const i=+b.dataset.i;sel=sel===i?null:i;draw()});
document.getElementById('q').addEventListener('input',draw);
document.getElementById('clr').addEventListener('click',()=>{sel=null;document.getElementById('q').value='';draw()});
const c=META.coverage;
document.getElementById('figs').innerHTML=[
 [`${c.write_routes_measured_by_tests}/${c.write_routes_declared}`,'kirjutavat API-t testides mõõdetud'],
 [`${c.ui_call_sites_with_button_label}/${c.ui_call_sites}`,'kasutajaliidese kutset seotud nupuga'],
 [`${c.columns_written_in_unit_suite}/${c.columns-c.columns_generated_ids}`,'välja kirjutab rakendus testides'],
 [`${c.tables_written_by_measured_actions}/${c.tables}`,'tabelit kirjutatud']].map(([n,t])=>`<div><b>${esc(n)}</b>${esc(t)}</div>`).join('');
document.getElementById('note').textContent=`Tõend: API → tabel ja sündmus → tarbija on mõõdetud (#186 süsteemikaart, commit ${META.system_map_commit}); väljad mõõdetud ühiktestide SQL-ist, tabeli kaupa, mitte veel tegevuse kaupa; nupp → API on staatiline heuristika kasutajaliidese koodist. Kood: ${META.code}.`;
draw();
}
</script>
"""


def main():
    lin = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    g = graph(lin)
    meta = {"coverage": lin["coverage"], "system_map_commit": (lin.get("system_map_commit") or "")[:7],
            "code": sys.argv[3] if len(sys.argv) > 3 else "?"}
    html = PAGE.replace("__DATA__", json.dumps(g, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")) \
               .replace("__META__", json.dumps(meta, ensure_ascii=False).replace("</", "<\\/"))
    Path(sys.argv[2]).write_text(html, encoding="utf-8")
    print(len(g["n"]), "nodes", len(g["d"]), "edges", len(html), "bytes")


if __name__ == "__main__":
    main()
