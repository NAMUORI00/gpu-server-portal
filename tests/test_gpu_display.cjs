const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
class Element {
  constructor(){this.textContent='';this.children=[];}
  append(...items){this.children.push(...items)}
  text(){return this.textContent+' '+this.children.map(c=>c.text()).join(' ')}
}
const context={document:{createElement:()=>new Element()},window:{}};
vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../app/static/gpu-usage.js'),'utf8'),context);
const ui=context.window.OrviaGpuUsage;
let box=new Element();
ui.renderAccount(box,[{index:3,status:'ok',memory_mib:64,sm_max_percent:20,process_count:2}]);
assert.match(box.text(),/64.0 MiB/);assert.match(box.text(),/20.0%/);assert.match(box.text(),/프로세스.*2/);
box=new Element();
ui.renderAccount(box,[{index:3,status:'partial',memory_mib:64,sm_max_percent:null,process_count:2}]);
assert.match(box.text(),/측정 불가/);assert.doesNotMatch(box.text(),/0.0%/);
box=new Element();
ui.renderAccount(box,[{index:7,status:'unattributed',memory_mib:null,sm_max_percent:null,process_count:0}]);
assert.match(box.text(),/공용·귀속 미확인/);assert.doesNotMatch(box.text(),/0.0%/);
box=new Element();
ui.renderAccount(box,[{index:3,status:'ok',memory_mib:64,sm_max_percent:20,process_count:2}],{stale:true});
assert.match(box.text(),/측정 불가.*수집 지연/);assert.doesNotMatch(box.text(),/64.0/);
box=new Element();ui.renderAccount(box,undefined);assert.match(box.text(),/측정 불가/);
box=new Element();ui.renderAccount(box,[{index:3,status:'ok',memory_mib:0,sm_max_percent:0,process_count:0}]);
assert.match(box.text(),/0.0 MiB/);assert.match(box.text(),/0.0%/);
const meta={ts:100,status:'partial',unassigned:[{index:7,pid:101,memory_mib:58,sm_percent:null,reason:'mps',labs:['a']},{index:2,pid:202,memory_mib:12,sm_percent:5,reason:'account_unverified',labs:[]}]};
box=new Element();ui.renderUnassigned(box,meta);assert.match(box.text(),/MPS 공유/);assert.match(box.text(),/PID 202/);
box=new Element();ui.renderUnassigned(box,meta,{lab:'a'});assert.doesNotMatch(box.text(),/PID 202/);
const translations=JSON.parse(fs.readFileSync(path.join(__dirname,'../app/locales/en.json'),'utf8'));
box=new Element();ui.renderAccount(box,undefined,{translate:s=>translations[s]||s});assert.match(box.text(),/Measurement unavailable/);
console.log('GPU display: measured, idle, unavailable, unattributed, stale, lab filtering and English passed');
