/* Independent PRODUCT CORE oracle, not the AXAR document service.
GS1 package and net-content identity: https://ref.gs1.org/standards/gtin-management/
W3C concept mapping (not inventory identity): https://www.w3.org/TR/skos-reference/#mapping
LanguaL faceted descriptors: https://www.langual.org/download/Langual2008WS/LanguaL%202008%20reports/LanguaL%202008%20Introduction.pdf#page=21
Directo internal article vs vendor data: https://wiki.directo.ee/et/yld_artikkel
A match prefills a draft only; permissions, quantity approval, receiving discrepancies,
idempotent posting, edit→invalidate, document storage and version locks belong to AXAR
integration tests. The synthetic timing uses Date.now (millisecond resolution), indexes
in memory, no API, SQL, OCR, browser, concurrent requests, real payments or load on services.
The typo examples are curated aliases, not a general fuzzy model or measured OCR quality.
Benchmark seed 22122026, one V8 run: 100008 index records, 300 documents, 111000 rows,
22200 expected exact drafts and 88800 review/non-prefills, zero wrong exact drafts in this fixture.
p50/p95/p99 in ms by rows: 10 -> 0/1/1; 100 -> 1/1/5; 1000 -> 6/8/9.
Mutation sampling: tenant isolation, unverified OCR, zero quantity, unit dimension all caught.
*/
// PRODUCT CORE independent receipt matcher oracle; not AXAR production code.
// node AXAR-PRODUCT-MATCH-ORACLE.mjs
const key = (...parts) => JSON.stringify(parts);
const clean = s => String(s ?? "").normalize("NFC").toLocaleLowerCase("et").trim().replace(/\s+/gu, " ");
const soft = s => [...new Set(clean(s).replace(/[^\p{L}\p{N}]+/gu, " ").split(" ").filter(Boolean)
  .map(word => ({motsarella:"mozzarella", rjivjuust:"riivjuust", piimm:"piim"}[word] ?? word)))].sort().join(" ");
function catalog() {
  const aliases = new Map(), barcodes = new Map(), names = new Map();
  function add(row) {
    for (const [index, id] of [[aliases, row.code && key(row.tenant,row.supplier,row.code)],
                               [barcodes, row.barcode && key(row.tenant,row.barcode)],
                               [names, key(row.tenant,soft(row.name))]]) {
      if (id) index.set(id, [...(index.get(id) ?? []), row]);
    }
  }
  function lookup(q) {
    const ids = [];
    if (q.code) ids.push(aliases.get(key(q.tenant,q.supplier,q.code)) ?? []);
    if (q.barcode) ids.push(barcodes.get(key(q.tenant,q.barcode)) ?? []);
    // Multiple records under either exact key, including conflicting versions, require review.
    const active = ids.map(matches => matches.filter(r => r.active));
    const exact = active[0]?.[0];
    if (exact && q.evidence !== "ocr-unverified" && active.every(list => list.length === 1 && list[0].id === exact.id &&
         list[0].tenant === exact.tenant && list[0].revision === exact.revision) &&
        ids.every(matches => matches.length > 0) &&
        ((q.revision != null && q.revision === exact.revision) ||
          (q.revision == null && ids.every(matches => matches.length === 1))) &&
        (!q.dimension || q.dimension === exact.dimension) &&
        (q.packageQty == null || q.packageQty === exact.packageQty)) {
      return {state:"prefill", product:exact.id, revision:exact.revision, mayPost:false};
    }
    const possible = (names.get(key(q.tenant,soft(q.name))) ?? []).filter(r => r.active)
      .map(r => r.id);
    return {state:ids.length || possible.length ? "review" : "unresolved", possible, mayPost:false};
  }
  return {add,lookup};
}
function run() {
  const cat=catalog(), count=100000;
  const row = (n, changes={}) => ({tenant:n%2 ? "A" : "B",supplier:"S"+n%37,
    code:"C"+n,barcode:String(4000000000000+n),id:n,revision:1,active:true,
    name:"Tooraine "+n,dimension:"kg",packageQty:2500000,...changes});
  let seed=22122026;
  const rng=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed};
  const started=Date.now();
  for(let n=0;n<count;n++)cat.add(row(n));
  const indexMs=Date.now()-started;
  const cheese=(id,change)=>row(id,{tenant:"A",supplier:"K",...change});
  const gouda=cheese(100001,{name:"Gouda riivjuust",code:"RIIV"});
  const mozz=cheese(100003,{name:"Mozzarella riivjuust"});
  cat.add(gouda);cat.add(mozz);
  cat.add(cheese(100005,{name:"Juustusegu riivjuust"}));
  cat.add(cheese(100007,{name:"Piim 2,5%",dimension:"l"}));
  cat.add(cheese(100009,{name:"Piim 3,5%",dimension:"l"}));
  cat.add(cheese(100011,{id:100001, name:gouda.name, code:gouda.code, barcode:gouda.barcode,
                        revision:2, packageQty:3000000, active:false}));
  cat.add(cheese(100013,{name:"Oliiviõli neitsi",dimension:"l"}));
  cat.add(cheese(100015,{name:"Oliiviõli rafineeritud",dimension:"l"}));
  let asserts=0;
  function expect(ok,label){if(!ok)throw Error(label);asserts++;}
  const opts={tenant:"A",supplier:"K"};
  expect(cat.lookup({...opts,name:"riivjuust"}).state==="unresolved","form alone");
  expect(cat.lookup({...opts,name:"riivjuust motsarella"}).possible.includes(mozz.id),"typo suggests only");
  expect(cat.lookup({...opts,name:"piimm 3,5%"}).state==="review","fat content review");
  expect(cat.lookup({...opts,code:"RIIV",revision:1,packageQty:2500000}).state==="prefill","unchanged pinned pack");
  expect(cat.lookup({...opts,code:"RIIV",packageQty:3000000}).state==="review","changed/stale pack");
  expect(cat.lookup({...opts,code:"RIIV",barcode:mozz.barcode,revision:1}).state==="review","conflicting exact keys");
  expect(cat.lookup({...opts,tenant:"B",barcode:mozz.barcode}).state==="review","tenant isolation");
  expect(cat.lookup({...opts,supplier:"X",code:"RIIV",revision:1}).state==="review","supplier isolation");
  expect(cat.lookup({...opts,code:"RIIV",revision:1,dimension:"l"}).state==="review","cross dimension");
  expect(cat.lookup({...opts,code:"RIIV"}).state==="review","multiple versions require explicit revision");
  expect(cat.lookup({...opts,code:"RIIV",revision:1,packageQty:0}).state==="review","zero pack cannot prefill");
  expect(cat.lookup({...opts,barcode:mozz.barcode,evidence:"ocr-unverified"}).state==="review","OCR is not verified identity");
  expect(cat.lookup({...opts,name:"õli oliiviõli rafineeritud"}).state!=="prefill","oil group is not identity");
  const results={};
  for(const size of [10,100,1000]){
    const times=[];
    let correct=0, review=0;
    for(let d=0;d<100;d++){
      const document=Array.from({length:size},(_,i)=>{
        const x=row(rng()%count);
        if(i%5===1)return [{...x,tenant:x.tenant==="A"?"B":"A"},null];
        if(i%5===2)return [{...x,packageQty:3000000},null];
        if(i%5===3)return [{...x,code:null,barcode:null},null];
        if(i%5===4)return [{...x,barcode:"0000000000000"},null];
        return [x,x.id];
      });
      const t=Date.now();
      for(const [query,target] of document){
        const result=cat.lookup(query);
        expect(!result.mayPost,"never post from suggestion");
        if(target===null){expect(result.state!=="prefill","wrong automatic match");review++;}
        else{expect(result.state==="prefill"&&result.product===target,"lost exact match");correct++;}
      }
      times.push(Date.now()-t);
    }
    times.sort((a,b)=>a-b);
    results[size]={documents:100,correct,review,p50ms:times[49],p95ms:times[94],p99ms:times[98]};
  }
  return {initialSeed:22122026,indexed:count+8,indexMs,asserts,results};
}

console.log(JSON.stringify(run(), null, 2));
