const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
class Element {
  constructor(){this.textContent='';this.children=[];}
  append(...items){this.children.push(...items)}
  text(){return this.textContent+' '+this.children.map(c=>c.text()).join(' ')}
}
const read=file=>fs.readFileSync(path.join(__dirname,file),'utf8');
const context={document:{createElement:()=>new Element()},window:{}};
for(const file of ['units.js','gpu-usage.js']) vm.runInNewContext(read('../app/static/'+file),context);
const ui=context.window.OrviaGpuUsage;
let box=new Element();
ui.renderAccount(box,[{index:3,status:'ok',memory_mib:64,sm_max_percent:20,process_count:2}]);
assert.match(box.text(),/0\.1 GB/);assert.match(box.text(),/20%/);assert.match(box.text(),/작업 수 2/);
box=new Element();
ui.renderAccount(box,[{index:3,status:'partial',memory_mib:64,sm_max_percent:null,process_count:2}]);
assert.match(box.text(),/사용률 재지 못함/);assert.match(box.text(),/실제보다 적을 수/);assert.doesNotMatch(box.text(),/0%/);
box=new Element();
ui.renderAccount(box,[{index:7,status:'unattributed',memory_mib:null,sm_max_percent:null,process_count:0}]);
assert.match(box.text(),/누구의 작업인지 알 수 없음/);assert.doesNotMatch(box.text(),/0%|쓰지 않음/);
box=new Element();
ui.renderAccount(box,[{index:3,status:'ok',memory_mib:64,sm_max_percent:20,process_count:2}],{stale:true});
assert.match(box.text(),/재지 못함.*3분 넘게/);assert.doesNotMatch(box.text(),/0\.1 GB/);
box=new Element();ui.renderAccount(box,undefined);assert.match(box.text(),/재지 못함/);
// Nothing running, a job that holds nothing yet, and a GPU that could not be read are three different things.
box=new Element();ui.renderAccount(box,[{index:3,status:'ok',memory_mib:0,sm_max_percent:0,process_count:0}]);
assert.match(box.text(),/쓰지 않음/);assert.doesNotMatch(box.text(),/재지 못함/);
box=new Element();ui.renderAccount(box,[{index:3,status:'ok',memory_mib:0,sm_max_percent:0,process_count:1}]);
assert.match(box.text(),/메모리 0 GB/);assert.match(box.text(),/사용률 0%/);
box=new Element();ui.renderAccount(box,[{index:3,status:'unavailable',memory_mib:null,sm_max_percent:null,process_count:null}]);
assert.match(box.text(),/재지 못함/);assert.doesNotMatch(box.text(),/쓰지 않음/);
const meta={ts:100,status:'partial',unassigned:[{index:7,pid:101,memory_mib:58,sm_percent:null,reason:'mps',labs:['a']},{index:2,pid:202,memory_mib:12,sm_percent:5,reason:'account_unverified',labs:[]}]};
box=new Element();ui.renderUnassigned(box,meta);assert.match(box.text(),/MPS/);assert.match(box.text(),/PID 202/);
box=new Element();ui.renderUnassigned(box,meta,{lab:'a'});assert.match(box.text(),/PID 101/);assert.doesNotMatch(box.text(),/PID 202/);
// No such work means no box at all; not knowing is still said.
box=new Element();ui.renderUnassigned(box,{ts:100,status:'ok',unassigned:[]});assert.equal(box.children.length,0);
box=new Element();ui.renderUnassigned(box,{ts:100,status:'unavailable',unassigned:[]});assert.match(box.text(),/재지 못함/);
const translations=JSON.parse(read('../app/locales/en.json'));
box=new Element();ui.renderAccount(box,undefined,{translate:s=>translations[s]||s});assert.match(box.text(),/Not measured/);
// The same list is checked against templates/_units.html in test_ui_contracts.py.
const units=context.window.OrviaUnits;
for(const [name,rows] of Object.entries(JSON.parse(read('amounts.json'))))
  for(const row of rows)
    assert.equal(units[name.replace(/_(.)/,(m,c)=>c.toUpperCase())](...row.slice(0,-1)),row.at(-1),name+' '+row);
// A shared lab whose total is not in the sample yet is unknown; its members' rows alone must not add up to zero.
const shown=(shared,sample)=>{
  const total={},root={dataset:{usageLab:'a',usageShared:shared},querySelectorAll(s){const key=/total-detail="(\w+)"/.exec(s)?.[1];return key?[total[key]??={}]:[]}};
  const page={hidden:false,querySelector:s=>s==='[data-usage-lab]'?root:null,addEventListener(){}};
  let done;const window={...context.window,orviaTrReady:{finally(run){done=run()}}};
  vm.runInNewContext(read('../app/static/lab-usage.js'),{window,document:page,clearTimeout(){},setTimeout(){},fetch:async()=>({ok:true,json:async()=>({ts:Date.now()/1000,cpu_count:224,memory_total:2**41,accounts:[],...sample})})});
  return done.then(()=>[total.cpu.textContent,total.memory.textContent]);
};
(async()=>{
  assert.deepEqual(await shown('yes',{shared:null}),['재지 못함','재지 못함']);
  assert.match((await shown('yes',{shared:{cpu:250,memory:'4GiB / 64GiB'}})).join(),/^2\.5 .*4/);
  assert.match((await shown('no',{})).join(),/^0 /);
})().catch(e=>{console.error(e);process.exitCode=1});
console.log('GPU display: measured, idle, unavailable, unattributed, stale, lab filtering, amounts and English passed');
