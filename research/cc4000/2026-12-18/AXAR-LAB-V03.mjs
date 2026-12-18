// AXAR LAB V03 — independent reference model, not product code.
// Synthetic positive-stock moving-weighted-average examples. An input array
// declares the valuation order; this code does not choose AXAR's posting policy.
const integer = (n, what) => {
  if (!Number.isSafeInteger(n)) throw new Error(what + " must be a safe integer");
  return n;
};
const positive = (n, w) => { if (integer(n,w)<=0) throw new Error(w+" must be positive"); return n; };
const natural = (n, w) => { if (integer(n,w)<0) throw new Error(w+" must be nonnegative"); return n; };
const add = (a,b) => integer(a+b,"sum");
const halfUp = (a,b,c) => {
  const den=BigInt(positive(c,"divisor"));
  return integer(Number((2n*BigInt(natural(a,"value"))*BigInt(natural(b,"quantity"))+den)/(2n*den)),"rounded value");
};
const key = (warehouse,item) => JSON.stringify([warehouse,item]);
const nonempty = (id, name) => {
  if (typeof id!=="string"||!id.trim()) throw new Error("missing "+name);
  return id;
};
const rowKey = a => key(nonempty(a.warehouse,"warehouse"),nonempty(a.item,"item"));
const norm = e => {
  const id=nonempty(e.id,"operation id");
  if(e.kind==="receipt")return {id,kind:e.kind,warehouse:nonempty(e.warehouse,"warehouse"),item:nonempty(e.item,"item"),
      grams:positive(e.grams,"received quantity"),cents:natural(e.cents,"received value")};
  if(e.kind==="sale")return {id,kind:e.kind,warehouse:nonempty(e.warehouse,"captured warehouse"),item:nonempty(e.item,"captured item"),
      grams:positive(e.grams,"captured quantity"),recipe:nonempty(e.recipe,"captured recipe version"),
      businessDate:nonempty(e.businessDate,"captured business date")};
  if(e.kind==="restock")return {id,kind:e.kind,sale:nonempty(e.sale,"original sale id"),grams:positive(e.grams,"restock quantity")};
  throw new Error("unsupported operation kind");
};
function run(operations) {
  const balances=new Map(), seen=new Map(), saleState=new Map(), postings=[];
  const balance=k=>balances.get(k)??{grams:0,cents:0};
  let cogs=0,inputValue=0;
  for (const raw of operations) {
    const e=norm(raw), sig=JSON.stringify(e), prior=seen.get(e.id);
    if(prior!==undefined){if(prior!==sig)throw new Error("changed operation on replay");continue;}
    if(e.kind==="receipt"){
      const k=rowKey(e), b=balance(k);
      balances.set(k,{grams:add(b.grams,e.grams),cents:add(b.cents,e.cents)});
      inputValue=add(inputValue,e.cents);postings.push({id:e.id,kind:e.kind,warehouse:e.warehouse,grams:e.grams,value:e.cents,cogs:0});
    } else if(e.kind==="sale"){
      const k=rowKey(e), b=balance(k);
      if(e.grams>b.grams)throw new Error("positive-stock oracle cannot value a shortage");
      const cost=e.grams===b.grams?b.cents:halfUp(b.cents,e.grams,b.grams);
      balances.set(k,{grams:b.grams-e.grams,cents:b.cents-cost});
      saleState.set(e.id,{e,cost,gramsBack:0,costBack:0});
      cogs=add(cogs,cost);
      postings.push({id:e.id,kind:e.kind,warehouse:e.warehouse,grams:-e.grams,value:-cost,cogs:cost,
          recipe:e.recipe,businessDate:e.businessDate});
    } else {
      const state=saleState.get(e.sale);
      if(!state)throw new Error("no posted original sale");
      const cum=add(state.gramsBack,e.grams);
      if(cum>state.e.grams)throw new Error("restock exceeds original quantity");
      // Cumulative rounding gives the original cent total even over many partial restocks.
      const cumCost=halfUp(state.cost,cum,state.e.grams), reversal=cumCost-state.costBack;
      const k=rowKey(state.e),b=balance(k);
      balances.set(k,{grams:add(b.grams,e.grams),cents:add(b.cents,reversal)});
      state.gramsBack=cum;state.costBack=cumCost;cogs=add(cogs,-reversal);
      postings.push({id:e.id,kind:e.kind,warehouse:state.e.warehouse,grams:e.grams,value:reversal,cogs:-reversal,sale:e.sale});
    }
    seen.set(e.id,sig);
    const stockValue=[...balances.values()].reduce((s,b)=>add(s,b.cents),0);
    if(add(stockValue,cogs)!==inputValue)throw new Error("value is not conserved");
  }
  return {cogs,inputValue,balances:Object.fromEntries(balances),postings};
}
const sale=(id="S",grams=500,extra={})=>({id,kind:"sale",warehouse:"A",item:"P",grams,recipe:"v1",businessDate:"D1",...extra});
const receipt=(id,grams,cents,extra={})=>({id,kind:"receipt",warehouse:"A",item:"P",grams,cents,...extra});
const restock=(id,grams,sale="S")=>({id,kind:"restock",sale,grams});
function selfTest(){
  const R1=receipt("R1",2000,400), R2=receipt("R2",2000,1600), S=sale(), k=key("A","P");
  let checks=0;
  const eq=(got,want,label)=>{if(JSON.stringify(got)!==JSON.stringify(want))throw new Error(label+": "+JSON.stringify(got));checks++;};
  const rejects=(fn,msg)=>{let hit=false;try{fn();}catch(e){if(e.message.includes(msg))hit=true;else throw e;}if(!hit)throw new Error("not rejected: "+msg);checks++;};
  const a=run([R1,S,R2]),b=run([R1,R2,S]);
  eq([a.balances[k].grams,a.balances[k].cents,a.cogs],[3500,1900,100],"sale first");
  eq([b.balances[k].grams,b.balances[k].cents,b.cogs],[3500,1750,250],"receipt first");
  eq(a.balances[k].cents+a.cogs,b.balances[k].cents+b.cogs,"same value total");
  const frozen=run([R1,sale("S",250,{currentDefaults:{recipe:"v2",grams:400,warehouse:"B",businessDate:"D2"}})]);
  eq(frozen.postings[1],{id:"S",kind:"sale",warehouse:"A",grams:-250,value:-50,cogs:50,recipe:"v1",businessDate:"D1"},"immutable capture");
  eq(run([R1,S,S,R2,R2]),a,"duplicate posting no effect");
  rejects(()=>run([R1,S,sale("S",400)]),"changed operation");
  rejects(()=>run([R1,sale("S",250,{recipe:""})]),"missing captured recipe");
  rejects(()=>run([R1,sale("S",250,{warehouse:"B"})]),"cannot value a shortage");
  rejects(()=>run([R1,restock("B",1)]),"no posted original sale");
  const later=run([R1,S,R2,restock("B",500)]);
  eq([later.postings.at(-1).cogs,later.balances[k].grams,later.balances[k].cents,later.cogs],[-100,4000,2000,0],"returns at original sale cost even after later receipt");
  const partial=run([receipt("X",3,1),sale("S",3),restock("A",1),restock("B",1),restock("C",1)]);
  eq([partial.balances[k].cents,partial.cogs,partial.postings.slice(-3).map(p=>p.value)],[1,0,[0,1,0]],"partial rounding conserves original cent");
  eq(run([R1,S,restock("Z",50),restock("Z",50)]).postings.length,3,"duplicate partial restock");
  rejects(()=>run([R1,S,restock("Z",501)]),"exceeds original quantity");
  rejects(()=>run([receipt("R",1,-1)]),"must be nonnegative");
  const empty=run([R1,sale("S",2000)]);
  eq([empty.balances[k].cents,empty.balances[k].grams,empty.cogs],[0,0,400],"consume last quantity without stranded rounding");
  return {checks, scope:"synthetic reference, no AXAR integration", resultA:[3500,1900,100], resultB:[3500,1750,250]};
}
export {run,selfTest};
if(typeof process!=="undefined"&&process.argv.includes("--self-test"))console.log(JSON.stringify(selfTest()));
