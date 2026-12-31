// Dedicated browser worker only. Local, pinned OCR assets, no vendor API.
// Parent can terminate this entire worker (and its recognition child) at any time.
importScripts('/ocr-local/tesseract.min.js');
let busy=false;
self.onmessage=async({data})=>{
  if(busy)return;
  busy=true;
  let worker=null;
  try{
    if(!(data instanceof ArrayBuffer)||data.byteLength>8*1024*1024||!data.byteLength)throw Error('invalid image');
    worker=await self.Tesseract.createWorker('est+eng',1,{
      workerPath:'/ocr-local/worker.min.js',
      corePath:'/ocr-local/tesseract-core-lstm.wasm.js',
      langPath:'/ocr-local',workerBlobURL:false,cacheMethod:'none',
      logger:m=>{if(typeof m.progress==='number')self.postMessage({kind:'progress',value:Math.max(0,Math.min(1,m.progress))});}
    });
    const result=await worker.recognize(new Uint8Array(data));
    const text=result?.data?.text;
    if(typeof text!=='string'||text.length>128000)throw Error('output limit');
    self.postMessage({kind:'result',text});
  }catch(e){self.postMessage({kind:'error',message:'Kohalik tekstituvastus ei õnnestunud.'});}
  finally{if(worker)await worker.terminate();self.close();}
};
