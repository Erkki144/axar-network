import assert from 'node:assert/strict';
import {test} from 'node:test';
import {readdirSync,readFileSync} from 'node:fs';
import {join} from 'node:path';
import {legacyMarketplaceGate} from '../../src/lib/legacy-gate.ts';

test('legacy API always fails closed, independent of configured environment', async () => {
  const prior=process.env.AXAR_LEGACY_MARKETPLACE_ENABLED;
  for(const flag of [undefined,'0','1','true']){
    if(flag===undefined)delete process.env.AXAR_LEGACY_MARKETPLACE_ENABLED;
    else process.env.AXAR_LEGACY_MARKETPLACE_ENABLED=flag;
    const r=legacyMarketplaceGate();
    assert.equal(r.status,410);
    assert.deepEqual(await r.json(),{error:'Legacy marketplace is disabled'});
    assert.equal(r.headers.get('cache-control'),'no-store');
  }
  if(prior===undefined)delete process.env.AXAR_LEGACY_MARKETPLACE_ENABLED;else process.env.AXAR_LEGACY_MARKETPLACE_ENABLED=prior;
});
test('all legacy exported route handlers deny before side effects',()=>{
  function paths(dir){return readdirSync(dir,{withFileTypes:true}).flatMap(e=>e.isDirectory()?paths(join(dir,e.name)):[join(dir,e.name)]);}
  const files=paths('src/app/api').filter(f=>f.endsWith('/route.ts'));
  assert.equal(files.length,4);
  let count=0;
  for(const f of files){
    const t=readFileSync(f,'utf8');
    for(const match of t.matchAll(/export async function (?:GET|POST)\([\s\S]*?\)\s*\{([^}]*)}/g)){
      assert.match(match[1],/^\s*return legacyMarketplaceGate\(\)\s*$/);
      assert.doesNotMatch(t,/@\/lib\/(db|stripe|agents|email|web-search)/);
      count++;
    }
  }
  assert.equal(count,6);
});

test('root deployment disabled and legacy app separate from AXAR ONE',()=>{
  const config=JSON.parse(readFileSync('vercel.json','utf8'));
  assert.equal(config.git.deploymentEnabled,false);
  assert.match(readFileSync('README.md','utf8'),/products\/axar-pos/);
});
