const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
class Element {
  constructor(){this.textContent='';this.children=[];}
  append(...items){this.children.push(...items)}
  text(){return this.textContent+' '+this.children.map(c=>typeof c==='string'?c:c.text()).join(' ')}
}
const read=file=>fs.readFileSync(path.join(__dirname,file),'utf8');
const context={document:{createElement:()=>new Element(),documentElement:{lang:'ko'}},window:{}};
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
assert.match(box.text(),/소속을 알 수 없는 작업/);assert.doesNotMatch(box.text(),/0%|쓰지 않음/);
box=new Element();
ui.renderAccount(box,[{index:3,status:'ok',memory_mib:64,sm_max_percent:20,process_count:2}],{stale:true});
assert.match(box.text(),/재지 못함\(새 값을 받지 못함\)/);assert.doesNotMatch(box.text(),/0\.1 GB/);
box=new Element();ui.renderAccount(box,undefined);assert.match(box.text(),/재지 못함/);
// What else an account uses stands below its GPUs, or alone.
box=new Element();ui.renderAccount(box,[],{more:[['네트워크','받음 1 KB/s, 보냄 0 B/s']]});
assert.match(box.text(),/현재 사용량.*네트워크.*받음 1 KB\/s, 보냄 0 B\/s/);assert.doesNotMatch(box.text(),/배정된 GPU 없음/);
box=new Element();ui.renderAccount(box,[],{more:[['전송량(24시간)','3 GB','일부만 잼'],['최고 속도(24시간)','1 KB/s',false]]});
assert.match(box.text(),/전송량\(24시간\).*3 GB.*일부만 잼.*최고 속도\(24시간\).*1 KB\/s/);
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
// Work whose owner is unknown and a GPU that could not be read are told, a GPU nobody uses is not.
assert.deepEqual(['ok','unattributed','unavailable'].map(status=>ui.telling({status,memory_mib:null,process_count:0})),[false,true,true]);
assert.equal(ui.telling({status:'ok',memory_mib:0,process_count:1}),true);
// The same list is checked against templates/_units.html in test_ui_contracts.py.
const units=context.window.OrviaUnits;
// The time of a value stands alone only on the day it was measured.
const noon=new Date(new Date().setHours(12,34,56,0));
assert.equal(units.clock(+noon),'12:34:56');
assert.match(units.clock(+noon-86400000),/^(\d+년 )?\d+월 \d+일 12:34$/);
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
// The highest of the last day: the newest minute only where it is higher, or where nothing was measured before.
const drawn={};
context.window.OrviaViz={sheet:()=>({node:{isConnected:true,setAttribute(){}},draw(points){drawn.line=points},mark(p){drawn.dot=p}})};
const highest=(peak,points,off=false)=>{
  const at={classList:{toggle(){}}},when={},place={'[data-network-line]':{},'[data-network-peak]':at,'[data-network-when]':when};
  const root={dataset:{usageLab:'a',usageShared:'yes'},querySelector:s=>place[s]||null,querySelectorAll:()=>[]};
  const day={from_ts:0,to_ts:900,points,total:{network_peak:peak,network_peak_ts:peak==null?null:60}};
  return measured(root,{...day,shared:{running:!off,cpu:1,memory:'1GiB / 2GiB',rates:off?null:{rx:2e6,tx:0}}}).then(()=>[at.textContent,drawn.line,drawn.dot,when.textContent]);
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
  assert.match((await shown('yes',{shared:{running:true,cpu:250,memory:'4GiB / 64GiB'}})).join(),/^2\.5 .*4/);
  // Switched off it uses nothing, although nothing was measured.
  assert.deepEqual(await shown('yes',{shared:{running:false,cpu:null,memory:null,rates:null}},'cpu','memory','network'),['0 / 224 코어','0 / 2,048 GB','0 B/s']);
  assert.match((await shown('no',{})).join(),/^0 /);
  // Received and sent together: of the one container, or of all of them, those that are off with nothing.
  const network=(shared,sample)=>shown(shared,sample,'network').then(([text])=>text),rates={rx:2e6,tx:5e5};
  assert.equal(await network('yes',{shared:{running:true,cpu:1,memory:'1GiB / 2GiB',rates}}),'2.5 MB/s');
  assert.equal(await network('yes',{shared:{running:true,cpu:1,memory:'1GiB / 2GiB'},accounts:[{user:'u',running:true,rates}]}),'재지 못함');
  assert.equal(await network('no',{accounts:[{user:'u',running:true,rates},{user:'v',running:true,rates},{user:'w',running:false}]}),'5 MB/s');
  assert.equal(await network('no',{accounts:[{user:'u',running:true,rates},{user:'v',running:true,rates:null}]}),'재지 못함');
  const before=[{ts:60,network:1e6}];
  assert.deepEqual([await highest(9e6,before),await highest(1e6,before),await highest(null,[]),await highest(null,before)].map(([text])=>text),['9 MB/s','2 MB/s','2 MB/s','재지 못함']);
  // Its dot stands on the line, also where that is one of averages.
  const [,line,dot]=await highest(9e6,[{ts:30,network:1e6},{ts:900,network:2e6}]);
  assert.deepEqual([[...line].map(p=>[p.ts,p.value]),line.includes(dot)],[[[30,1e6],[60,9e6],[900,2e6]],true]);
  // A lab that is off uses nothing. Nothing has no time and no dot, also when nothing was measured all day.
  for(const [peak,points] of [[0,[{ts:60,network:0}]],[null,[]]]){
    const [text,,at,when]=await highest(peak,points,true);
    assert.deepEqual([text,at,when],['0 B/s',null,'']);
  }
  // A transfer that is over stays the highest one, although the day is read again after ten minutes only.
  const figure={classList:{toggle(){}}},asks=[1,90,2],opened={dataset:{usageLab:'a',usageShared:'yes'},querySelector:s=>({'[data-network-line]':{},'[data-network-peak]':figure,'[data-network-when]':{}})[s]||null,querySelectorAll:()=>[]};
  let next,first;
  vm.runInNewContext(read('../app/static/lab-usage.js'),{window:{...context.window,orviaTrReady:{finally(run){first=run()}}},document:{hidden:false,querySelector:s=>s==='[data-usage-lab]'?opened:null,addEventListener(){}},clearTimeout(){},setTimeout(run){next=run},
    fetch:async address=>({ok:true,json:async()=>address.includes('trend')?{from_ts:0,to_ts:900,points:before,total:{network_peak:5e6,network_peak_ts:60}}:{ts:Date.now()/1000,cpu_count:224,memory_total:2**41,accounts:[],shared:{running:true,cpu:1,memory:'1GiB / 2GiB',rates:{rx:1e6*asks.shift(),tx:0}}}})});
  await first;const told=[figure.textContent];
  while(asks.length){await next();told.push(figure.textContent)}
  assert.deepEqual(told,['5 MB/s','90 MB/s','90 MB/s']);
  // The same in the window of an account.
  const part=Object.assign(new Element(),{dataset:{accountUsage:'u',records:'/records'},replaceChildren(){this.children=[]},closest:s=>s==='dialog'?{open:true,addEventListener(){}}:{dataset:{usageLab:'a'}}}),own={...context.window};
  vm.runInNewContext(read('../app/static/account-gpu.js'),{window:own,document:{querySelectorAll:s=>s==='[data-account-usage]'?[part]:[],querySelector:()=>({replaceChildren(){}})},URLSearchParams,fetch:async()=>({ok:true,json:async()=>({total:{rx:3e9,tx:0,network_peak:5e6,network_peak_ts:60}})})});
  for(const mb of [1,90,2]){
    own.orviaLabUsage({ts:Date.now()/1000,accounts:[{user:'u',running:true,gpu_usage:[],rates:{rx:mb*1e6,tx:0}}]},false);
    await new Promise(setImmediate);
    assert.match(part.text(),new RegExp('받음 '+mb+' MB/s.*최고 속도\\(24시간\\).*'+(mb===1?5:90)+' MB/s'));
  }
  // A day without any traffic has no time either.
  own.orviaLabUsage({ts:Date.now()/1000,accounts:[{user:'u',running:false,gpu_usage:[]}]},false);
  assert.match(part.text(),/받음 0 B\/s, 보냄 0 B\/s/);
  const quiet=Object.assign(new Element(),{dataset:{accountUsage:'q',records:'/records'},replaceChildren(){this.children=[]},closest:part.closest}),still={...context.window};
  vm.runInNewContext(read('../app/static/account-gpu.js'),{window:still,document:{querySelectorAll:s=>s==='[data-account-usage]'?[quiet]:[],querySelector:()=>({replaceChildren(){}})},URLSearchParams,fetch:async()=>({ok:true,json:async()=>({total:{rx:0,tx:0,network_peak:0,network_peak_ts:60}})})});
  still.orviaLabUsage({ts:Date.now()/1000,accounts:[{user:'q',running:false,gpu_usage:[]}]},false);
  await new Promise(setImmediate);
  assert.match(quiet.text(),/최고 속도\(24시간\)\s+0 B\/s\s*$/);
  const later=Date.now()+60000;
  assert.equal(await state('',later),'실행 중');
  assert.equal(await state('stopped',later),'stopped');
  assert.equal(await state('stopped',0),'실행 중');
})().catch(e=>{console.error(e);process.exitCode=1});
console.log('GPU display: measured, idle, unavailable, unattributed, stale, lab filtering, amounts and English passed');
