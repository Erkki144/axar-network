// Run independently: node --test products/axar-pos/tests/test_office_navigation.mjs
import assert from 'node:assert/strict';
import test from 'node:test';
import { MENU, officeLabel, matchesOfficeView } from '../axar_pos/static/office/office-navigation.mjs';

const original = ['today','intelligence','sales','invoices','open-bills','receivables','shifts','month','losses','catering','catalog','combos','discounts','margins','menu','labels','places','tables','kitchens','devices','staff','team-board','people-costs','safe','recon','quarantine','log','settings',
  // the store's views stand in the same menu
  ...['invoices','stock','recipes','counts','production','transfers','writeoffs','items','warehouses','allergens'].map(k=>'inventory:'+k)];
const all = MENU.flatMap(([group, , views]) => views.map(([key,label]) => ({group,key,label})));
test('every existing destination occurs exactly once and has a consistent title', () => {
  assert.deepEqual(all.map(v=>v.key).sort(), original.slice().sort());
  assert.equal(new Set(all.map(v=>v.label)).size, original.length);
  for(const v of all) assert.equal(officeLabel(v.key),v.label);
  assert.throws(()=>officeLabel('made-up-menu'));
});
test('existing and new terminology lead to same destinations, including Estonian case', () => {
  for(const [key,old] of [['catering','Menüümeister'],['people-costs','Töö ja kulud'],['recon','Kooskõla'],['quarantine','Võrguühenduseta kirjed'],['receivables','Ülekanded'],['places','Kohad ja kassad'],['settings','Kassa seaded'],['today','Täna'],['margins','Toorainekulu'],['intelligence','AI abiline']]){
    const v=all.find(x=>x.key===key);
    assert.ok(matchesOfficeView(v,old),old);
    assert.ok(matchesOfficeView(v,v.label.toLocaleUpperCase('et-EE')));
  }
  assert.ok(matchesOfficeView(all.find(v=>v.key==='catering'),'PEOTEENINDUS'));
  assert.ok(matchesOfficeView(all.find(v=>v.key==='sales'),'Müük ja raha'));
  assert.ok(matchesOfficeView(all.find(v=>v.key==='staff'),'töötaja'.normalize('NFD'),'Töötaja'));
  assert.equal(matchesOfficeView(all[0],''),false);
});
test('only caller-provided visible descriptors are eligible; no hidden destination generated',()=>{
  const allowed=all.filter(v=>!['people-costs','staff','safe'].includes(v.key));
  assert.deepEqual(allowed.filter(v=>matchesOfficeView(v,'palgaarvestus')),[]);
  assert.deepEqual(allowed.filter(v=>matchesOfficeView(v,'enesekontroll')),[]);
  assert.equal(matchesOfficeView({key:'inventory:counts',label:'Inventuur',group:'Ladu'},'loendus','loendus'),true);
});
test('manifest is immutable at all grouping levels',()=>{
  assert.throws(()=>MENU.push(['x',[]]));
  assert.throws(()=>MENU[0][2].push(['x','X']));
  assert.throws(()=>{MENU[0][2][0][1]='changed';});
});
