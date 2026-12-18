/* Independent P1 oracle. Proposed behavior, not production implementation.
   Quantities: three decimal pack counts as integer milli-packs, six decimal
   base quantities as integer micro-units. Money on a document line is cents.
   Never round away a fractional base micro-unit; reject it at this boundary. */
const MAX=10n**15n;
const eq=(a,b)=>a===b;
const require=(ok,label)=>{if(!ok)throw Error(label);};
const whole=(s,scale)=>{
  require(typeof s==="string"&&/^(0|[1-9][0-9]*)(\.[0-9]+)?$/.test(s),"invalid decimal input");
  const [whole,fraction=""]=s.split(".");
  require(fraction.length<=scale,"precision exceeds pack precision");
  return BigInt(whole+fraction.padEnd(scale,"0"));
};
const snap=Object.freeze;
const mapIdentity=p=>JSON.stringify([p.tenant,p.supplier,p.code,p.version]);
function normalize(line,pack){
  require(pack.tenant===line.tenant&&pack.supplier===line.supplier&&pack.item===line.item,"pack scope mismatch");
  require(pack.version===line.version,"mapping changed since preview");
  require(pack.dim===line.dim,"dimension mismatch");
  const milli=whole(line.packs,3), ratio=BigInt(pack.qtyMicro);
  require(milli>0n&&ratio>0n,"quantity must be positive");
  require(pack.fractional||milli%1000n===0n,"whole packs only");
  const n=milli*ratio;
  require(n%1000n===0n,"not representable in base precision");
  const qty=n/1000n;
  require(qty<=MAX,"quantity exceeds API bound");
  require(Number.isSafeInteger(line.netCents)&&line.netCents>=0,"net cents must be nonnegative integer");
  return snap({tenant:line.tenant,supplier:line.supplier,item:line.item,baseDim:line.dim,
    identity:mapIdentity(pack),displayPack:pack.label,milliPack:milli.toString(),
    microPerPack:ratio.toString(),qtyMicro:qty.toString(),netCents:line.netCents});
}
function ledger(){
  const rows=new Map();
  return {post(id, line){
    const previous=rows.get(id);
    if(previous){require(JSON.stringify(previous)===JSON.stringify(line),"changed input on retry");return previous;}
    const stored=snap({...line});rows.set(id,stored);return stored;
  }, totals(){
    return [...rows.values()].reduce((s,r)=>[s[0]+BigInt(r.qtyMicro),s[1]+r.netCents],[0n,0]);
  }};
}
function selfTest(){
 const pack=snap({tenant:"T",supplier:"S",item:"P",code:"CASE",version:"V1",label:"Kott 2,5 kg",dim:"mass",qtyMicro:"2500000",fractional:false});
 const line={tenant:"T",supplier:"S",item:"P",version:"V1",dim:"mass",packs:"2",netCents:2500};
 let checks=0;
 const assert=(cond,label)=>{require(cond,label);checks++;};
 const rejects=(fn,label)=>{try{fn();}catch(e){if(e.message===label){checks++;return;}throw e;}throw Error("accepted "+label);};
 const a=normalize(line,pack);assert(a.qtyMicro==="5000000"&&a.netCents===2500,"2×2.5 = 5 kg, net unchanged");
 const later={...pack,version:"V2",qtyMicro:"3000000",label:"Kott 3 kg"};
 const l=ledger(), old=l.post("R1",a);assert(l.post("R1",a)===old,"exact retry");
 rejects(()=>normalize(line,later),"mapping changed since preview");
 const b=normalize({...line,version:"V2"},later);
 assert(b.qtyMicro==="6000000"&&old.qtyMicro==="5000000"&&old.displayPack==="Kott 2,5 kg","history frozen");
 rejects(()=>l.post("R1",b),"changed input on retry");
 assert(l.totals()[0]===5000000n&&l.totals()[1]===2500,"mismatch did not post");
 rejects(()=>normalize({...line,supplier:"X"},pack),"pack scope mismatch");
 rejects(()=>normalize({...line,item:"X"},pack),"pack scope mismatch");
 rejects(()=>normalize({...line,tenant:"X"},pack),"pack scope mismatch");
 rejects(()=>normalize({...line,dim:"volume"},pack),"dimension mismatch");
 rejects(()=>normalize({...line,packs:"1.2"},pack),"whole packs only");
 rejects(()=>normalize({...line,packs:"2.0001"},pack),"precision exceeds pack precision");
 rejects(()=>normalize({...line,packs:"0"},pack),"quantity must be positive");
 rejects(()=>normalize({...line,packs:"-1"},pack),"invalid decimal input");
 rejects(()=>normalize({...line,packs:"1000000000"},pack),"quantity exceeds API bound");
 rejects(()=>normalize({...line,netCents:25.5},pack),"net cents must be nonnegative integer");
 const p2={...pack,qtyMicro:"5",fractional:true};
 rejects(()=>normalize({...line,packs:"0.001"},p2),"not representable in base precision");
 assert(normalize({...line,packs:"0.2"},p2).qtyMicro==="1","exact fractional conversion");
 const other={...pack,supplier:"S2",qtyMicro:"4000000"};
 assert(normalize({...line,supplier:"S2"},other).qtyMicro==="8000000"&&mapIdentity(other)!==mapIdentity(pack),"same code on different supplier resolves independently");
 let partitions=0;
 for(let a=1;a<=32;a++)for(let b=1;b<=32;b++){
   const one=normalize({...line,packs:String(a+b),netCents:250*(a+b)},pack);
   const p=normalize({...line,packs:String(a),netCents:250*a},pack);
   const q=normalize({...line,packs:String(b),netCents:250*b},pack);
   require(BigInt(one.qtyMicro)===BigInt(p.qtyMicro)+BigInt(q.qtyMicro)&&one.netCents===p.netCents+q.netCents,"split cannot create stock or value");
   partitions++;
 }
 return {checks,partitions,scope:"reference model only; product integration pending"};
}
export {normalize,ledger,selfTest};
if(typeof process!=="undefined"&&process.argv.includes("--self-test"))console.log(JSON.stringify(selfTest()));
