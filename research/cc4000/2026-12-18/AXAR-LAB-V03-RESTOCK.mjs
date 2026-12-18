// Run adjacent to AXAR-LAB-V03.mjs: node AXAR-LAB-V03-RESTOCK.mjs.
import {run} from "./AXAR-LAB-V03.mjs";
const round=(cost,part,total)=>Number((2n*BigInt(cost)*BigInt(part)+BigInt(total))/(2n*BigInt(total)));
function* compositions(n){if(n===0){yield [];return;}for(let k=1;k<=n;k++)for(const p of compositions(n-k))yield [k,...p];}
const balanceKey=JSON.stringify(["A","P"]);
function check(){
 let cases=0,under=0,over=0;
 for(let qty=1;qty<=8;qty++)for(let cost=0;cost<=30;cost++)for(const parts of compositions(qty)){
   const r=run([
    {kind:"receipt",id:"R",warehouse:"A",item:"P",grams:qty,cents:cost},
    {kind:"sale",id:"S",warehouse:"A",item:"P",grams:qty,recipe:"synthetic",businessDate:"D1"},
    ...parts.map((grams,i)=>({kind:"restock",id:"F"+i,sale:"S",grams}))
   ]);
   if(r.cogs!==0||r.balances[balanceKey].cents!==cost||r.balances[balanceKey].grams!==qty)
     throw Error(JSON.stringify({qty,cost,parts,r}));
   const pointwiseCost=parts.reduce((s,p)=>s+round(cost,p,qty),0);
   if(pointwiseCost>cost)over++;
   if(pointwiseCost<cost)under++;
   cases++;
 }
 if(cases!==7905||!under||!over)throw Error("coverage/invariant");
 const examples=[
   {units:3,originalCostCents:1000,returns:[1,1,1],pointwise:[333,333,333],cumulative:[333,334,333]},
   {units:3,originalCostCents:1001,returns:[1,1,1],pointwise:[334,334,334],cumulative:[334,333,334]}
 ];
 for(const x of examples){
   if(JSON.stringify(x.returns.map(p=>round(x.originalCostCents,p,x.units)))!==JSON.stringify(x.pointwise))throw Error("negative control");
   let prior=0,q=0;
   const cum=x.returns.map(p=>{q+=p;const n=round(x.originalCostCents,q,x.units),c=n-prior;prior=n;return c;});
   if(JSON.stringify(cum)!==JSON.stringify(x.cumulative))throw Error("fixture");
 }
 return {cases,pointwiseUnder:under,pointwiseOver:over,exact:cases-under-over,examples,scope:"arithmetic model, not AXAR API/database execution"};
}
console.log(JSON.stringify(check()));