// Execute the actual dashboard renderer against shared and separate samples.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const press=row=>row.children[0].children[0].onclick(); // the name in the first cell of a row
class Element {
  constructor(tag='div') { this.tag=tag; this.children=[]; this.textContent=''; this.value=''; this.classList={toggle(){},remove(){}}; }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children=items; this.textContent=''; }
  setAttribute() {}
  addEventListener() {}
  showModal() { this.open=true; }
  close() { this.open=false; }
  querySelectorAll() { return []; }
  querySelector() { return this.note ||= new Element(); }
  text() { return this.textContent + this.children.map(c=>typeof c==='string'?c:c.text()).join(' '); }
}
const code=fs.readFileSync(path.join(__dirname,'../app/static/monitor.js'),'utf8');
async function render({missing=false,stopped=false,english=false,history=[],usage}={}) {
  const nodes=new Map();
  const get=id=>{if(!nodes.has(id))nodes.set(id,new Element());return nodes.get(id)};
  get('monitor-window').value='2';
  const metrics=Object.fromEntries(['network','gpu','memory','storage'].map(m=>[m,Object.assign(new Element('button'),{dataset:{metric:m}})]));
  get('usage-panel').querySelectorAll=()=>Object.values(metrics);
  const accounts=Array.from({length:12},(_,i)=>({lab:'shared',user:'user'+i,scope:'shared_container',running:!stopped,cpu:null,memory:null,memory_used:i?null:7e9,processes:[]}));
  accounts.push({lab:'separate',user:'solo',running:true,cpu:400,memory:'1GiB / 8GiB',processes:[],rates:{rx:2,tx:3}});
  const latest={ts:Date.now()/1000,accounts,shared_totals:missing?{}:{shared:{running:!stopped,cpu:250,memory:'64MiB / 8GiB',rates:{rx:1024,tx:2048}}},cpu_count:32,cpu_util:20,memory_total:8*1024**3,memory_used:1024**3,gpus:[],disks:['shared','separate'].map(lab=>({lab,title:lab,mounted:true,used:100,capacity:1000,gpu_indices:[]}))};
  const data={latest,history,usage,network_usage:[],settings:{archive_days:90},events:[]};
  const messages=english?JSON.parse(fs.readFileSync(path.join(__dirname,'../app/locales/en.json'),'utf8')):{};
  const viz={chart(){},hide(){}};
  const context={document:{documentElement:{lang:english?"en":"ko"},getElementById:get,createElement:tag=>new Element(tag),addEventListener(){}},window:{OrviaViz:viz},fetch:async url=>({ok:true,json:async()=>url==='/api/translations'?messages:data}),setTimeout(){},clearTimeout(){},Date};
  for(const file of ['units.js','gpu-usage.js']) vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../app/static/'+file),'utf8'),context);
  vm.runInNewContext(code,context);
  await new Promise(setImmediate);
  assert.equal(get('monitor-error').textContent,'');
  return {get,latest,metrics};
}
(async()=>{
  let {get}=await render();
  const labs=get('monitor-labs').children;
  assert.match(labs[0].text(),/2\.5 \/ 32 코어/);
  assert.match(labs[0].text(),/0\.1 \/ 8 GB/);
  assert.match(labs[0].text(),/받음 1 KB[/]s\s+보냄 2 KB[/]s/);
  assert.doesNotMatch(labs[0].text(),/30 \/ 32 코어/);
  // Accounts open under the lab that is pressed, once each.
  assert.equal(get('lab-users-panel').hidden,true);
  press(labs[0]);
  assert.equal(get('lab-users-panel').hidden,false);
  assert.equal(get('monitor-users').children.length,12);
  assert.match(get('lab-users-note').textContent,/컨테이너 하나를 함께 쓰므로 CPU와 네트워크는 연구실 합계만/);
  assert.doesNotMatch(get('monitor-users-head').text(),/CPU|네트워크/);
  // Memory is measured per account; an account without a value still says so.
  assert.match(get('monitor-users').children[0].text(),/메모리 6\.5 GB/);
  assert.match(get('monitor-users').children[1].text(),/메모리 재지 못함/);
  for(const c of get('monitor-users').children) {assert.doesNotMatch(c.text(),/N[/]A/);assert.doesNotMatch(c.text(),/CPU|코어|KB[/]s/);}
  assert.match(get('network-ranking').text(),/연구실 합계: 받음 1 KB[/]s, 보냄 2 KB[/]s/);
  press(get('monitor-users').children[0]);
  assert.match(get('detail-body').text(),/메모리 6\.5 GB/);
  assert.match(get('detail-body').text(),/연구실 합계만 잴 수 있습니다/);
  assert.doesNotMatch(get('detail-body').text(),/N[/]A|코어/);
  get('monitor-detail').close();
  press(get('monitor-labs').children[1]);
  assert.match(get('monitor-labs').children[1].text(),/4 \/ 32 코어/);
  assert.match(get('monitor-labs').children[1].text(),/1 \/ 8 GB/);
  assert.equal(get('monitor-users').children.length,1);
  assert.match(get('monitor-users').text(),/CPU 4 코어.*메모리 1 GB/);
  assert.match(get('lab-users-note').textContent,/그 계정의 컨테이너가 쓰는 양/);
  ({get}=await render({missing:true}));
  assert.match(get('monitor-labs').children[0].text(),/재지 못함 \/ 32 코어/);
  press(get('monitor-labs').children[0]);
  assert.match(get('lab-users-note').textContent,/연구실 합계만/);
  assert.match(get('network-ranking').text(),/연구실 합계: 재지 못함/);
  ({get}=await render({stopped:true}));
  assert.match(get('monitor-labs').children[0].text(),/0 \/ 32 코어/);
  // The network trend uses the server total; older archived points only have account rates.
  const shared=[{user:'user0',lab:'shared',cpu:null,rx:null,tx:null}];
  ({get}=await render({history:[{ts:1,rx:1024,tx:2048,accounts:shared}]}));
  assert.match(get('monitor-overview').text(),/네트워크 3\.1 KB[/]s/);
  ({get}=await render({history:[{ts:1,accounts:[{user:'solo',lab:'separate',cpu:1,rx:1024,tx:1024}]}]}));
  assert.match(get('monitor-overview').text(),/네트워크 2 KB[/]s/);
  ({get}=await render({history:[{ts:1,accounts:shared}]}));
  assert.match(get('monitor-overview').text(),/네트워크 재지 못함/);
  // GPU rows show and rank the time held, whatever the amount of memory.
  const member=(user,values)=>({lab:'shared',user,scope:'shared_member',rx:null,tx:null,gpu_busy:0,gpu_peak:null,memory_avg:null,memory_peak:null,storage_last:null,storage_change:null,...values});
  const usage={from_ts:1,to_ts:86401,span:86400,complete:true,labs:[{lab:'shared',rx:5e6,tx:0,gpu_busy:10800,memory_avg:9e9}],subjects:[
    member('short',{gpu_busy:3600,gpu_peak:90000,gpu_peak_ts:9}),member('long',{gpu_busy:7200,gpu_peak:100,gpu_peak_ts:9}),
    member('measured',{memory_avg:4e9,memory_peak:5e9,memory_peak_ts:9})]};
  let metrics;
  ({get,metrics}=await render({usage}));
  metrics.gpu.onclick();
  const rows=get('usage-rows').children.map(r=>r.text());
  assert.match(rows[0],/연구실 합계 3시간/);
  assert.match(rows[1],/long .*2시간, GPU 메모리 최고 0\.1 GB/);
  assert.match(rows[2],/short .*1시간, GPU 메모리 최고 87\.9 GB/);
  assert.match(get('usage-coverage').textContent,/GPU 메모리를 잡고 있던 시간/);
  metrics.memory.onclick();
  assert.match(get('usage-rows').text(),/연구실 합계 평균 8\.4 GB.*measured .*평균 3\.7 GB, 최고 4\.7 GB.*재지 못함: short, long/);
  assert.match(get('usage-coverage').textContent,/파일 캐시는 빼고/);
  ({get}=await render({english:true}));
  press(get('monitor-labs').children[0]);
  assert.match(get('monitor-users').text(),/Not measured/);
  assert.match(get('lab-users-note').textContent,/^The lab shares one container/);
  assert.match(get('network-ranking').text(),/^Lab total/);
  console.log('Shared totals, 12-account non-duplication, individual labels, network, separate labs, usage ranking, missing/stopped samples and English: passed');
})().catch(e=>{console.error(e);process.exitCode=1});
