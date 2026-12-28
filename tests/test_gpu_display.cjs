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
// What else an account uses stands below its GPUs, or alone.
box=new Element();ui.renderAccount(box,[],{more:[['네트워크','받음 1 KB/s, 보냄 0 B/s']]});
assert.match(box.text(),/현재 사용량.*네트워크.*받음 1 KB\/s, 보냄 0 B\/s/);assert.doesNotMatch(box.text(),/배정된 GPU 없음/);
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
const measured=(root,sample,opened=0)=>{
  const page={hidden:false,querySelector:s=>s==='[data-usage-lab]'?root:null,addEventListener(){}};
  let done;const window={...context.window,orviaTrReady:{finally(run){done=run()}}};
  vm.runInNewContext(read('../app/static/lab-usage.js'),{window,document:page,performance:{timeOrigin:opened},clearTimeout(){},setTimeout(){},fetch:async()=>({ok:true,json:async()=>({ts:Date.now()/1000,cpu_count:224,memory_total:2**41,accounts:[],...sample})})});
  return done;
};
const shown=(shared,sample,...names)=>{
  const total={},root={dataset:{usageLab:'a',usageShared:shared},querySelector:()=>null,querySelectorAll(s){const key=/(?:total-detail="|usage-now="(?=network))(\w+)"/.exec(s)?.[1];return key?[total[key]??={classList:{toggle(){}}}]:[]}};
  return measured(root,sample).then(()=>(names.length?names:['cpu','memory']).map(name=>total[name].textContent));
};
// A line that waits for its state gets it from any measurement. One the page came with is kept until a newer measurement.
const state=(known,opened)=>{
  const node={textContent:known,dataset:{usageState:known},classList:{contains:()=>false}};
  const line={dataset:{usageUser:'u'},querySelectorAll:s=>s==='[data-usage-state]'?[node]:[]};
  const root={dataset:{usageLab:'a',usageShared:'no'},querySelector:()=>null,querySelectorAll:s=>s==='[data-usage-user]'?[line]:[]};
  return measured(root,{accounts:[{user:'u',running:true,cpu:100,memory:'4GiB / 64GiB'}]},opened).then(()=>node.textContent);
};
(async()=>{
  assert.deepEqual(await shown('yes',{shared:null}),['재지 못함','재지 못함']);
  assert.match((await shown('yes',{shared:{cpu:250,memory:'4GiB / 64GiB'}})).join(),/^2\.5 .*4/);
  assert.match((await shown('no',{})).join(),/^0 /);
  // Received and sent together: of the one container, or of all of them, those that are off with nothing.
  const network=(shared,sample)=>shown(shared,sample,'network').then(([text])=>text),rates={rx:2e6,tx:5e5};
  assert.equal(await network('yes',{shared:{cpu:1,memory:'1GiB / 2GiB',rates}}),'2.5 MB/s');
  assert.equal(await network('yes',{shared:{cpu:1,memory:'1GiB / 2GiB'},accounts:[{user:'u',running:true,rates}]}),'재지 못함');
  assert.equal(await network('no',{accounts:[{user:'u',running:true,rates},{user:'v',running:true,rates},{user:'w',running:false}]}),'5 MB/s');
  assert.equal(await network('no',{accounts:[{user:'u',running:true,rates},{user:'v',running:true,rates:null}]}),'재지 못함');
  const later=Date.now()+60000;
  assert.equal(await state('',later),'실행 중');
  assert.equal(await state('stopped',later),'stopped');
  assert.equal(await state('stopped',0),'실행 중');
})().catch(e=>{console.error(e);process.exitCode=1});
console.log('GPU display: measured, idle, unavailable, unattributed, stale, lab filtering, amounts and English passed');
