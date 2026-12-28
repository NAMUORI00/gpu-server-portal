// Runs the script of 기록 > 사용량 and 장치 상태 as it is, for a lab that shares one container and one that does not.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const read = file => fs.readFileSync(path.join(__dirname, '../app', file), 'utf8');
const settle = () => new Promise(done => setTimeout(done, 5));
const press = row => row.children[0].children[0].onclick(); // the name in the first cell of a line
class Element {
  constructor(tag = 'div') { Object.assign(this, { tagName: tag.toUpperCase(), children: [], textContent: '', value: '', className: '', dataset: {}, on: {} }); }
  append(...items) { this.children.push(...items); }
  replaceChildren(...items) { this.children = items; this.textContent = ''; }
  setAttribute(name, value) { this[name] = value; }
  addEventListener(name, run) { this.on[name] = run; }
  showModal() { this.open = true; }
  close() { this.open = false; this.on.close?.(); }
  // Everything in it with a space between, but none before a bracket that is only kept in one piece (class "part").
  text() {
    return this.children.reduce((said, c) => {
      const next = typeof c === 'string' ? c : c.text();
      return said + (said && next && c.className !== 'part' ? ' ' : '') + next;
    }, this.textContent);
  }
}
const hangul = /[가-힣]/;

const none = Object.fromEntries('rx tx network_peak network_peak_ts read write io_peak io_peak_ts cpu_avg cpu_peak cpu_peak_ts gpu_busy gpu_peak gpu_peak_ts memory_avg memory_peak memory_peak_ts storage_last storage_last_ts storage_change'.split(' ').map(k => [k, null]));
const member = (user, values) => ({ ...none, lab: 'shared', user, scope: 'shared_member', gpu_busy: 0, ...values });
const others = Array.from({ length: 9 }, (_, i) => 'user' + i);
const usage = {
  from_ts: 1, to_ts: 86401, span: 86400, complete: true,
  labs: [
    { ...none, lab: 'separate', rx: 2e6, tx: 1e6, network_peak: 3000, network_peak_ts: 9, cpu_avg: 400, memory_avg: 1e9, capacity: 1e12 },
    { ...none, lab: 'shared', rx: 5e6, tx: 1e6, network_peak: 7000, network_peak_ts: 9, cpu_avg: 250, memory_avg: 9e9, gpu_busy: 10800, gpu_peak: 2048, gpu_peak_ts: 9, used_last: 4e11, used_last_ts: 9, capacity: 1e12 },
  ],
  subjects: [
    { ...none, lab: 'separate', user: 'solo', scope: 'account', rx: 2e6, tx: 1e6, network_peak: 3000, network_peak_ts: 9, cpu_avg: 400, memory_avg: 1e9 },
    { ...none, lab: 'shared', user: '', scope: 'shared_container', rx: 5e6, tx: 1e6, cpu_avg: 250, memory_avg: 9e9 },
    member('short', { gpu_busy: 3600, gpu_peak: 90000, gpu_peak_ts: 9, rx: 0, tx: 0, network_s: 86400, seconds: 86400 }), member('long', { gpu_busy: 7200, gpu_peak: 100, gpu_peak_ts: 9, rx: 3e6, tx: 1e6, network_peak: 6000, network_peak_ts: 9, network_s: 86400, seconds: 86400 }),
    member('measured', { memory_avg: 4e9, memory_peak: 5e9, memory_peak_ts: 9 }), ...others.map(user => member(user)),
  ],
};
const point = { ts: 5, gpu: 1024, memory: 1e9, cpu: 250, network: 1000, io: 2000, storage: 1e9 };

async function open({ address = '', hash = '', view = 'usage', english = false, history: past = [], change = d => d, age = 0, cut = false } = {}) {
  const nodes = new Map(), get = id => nodes.get(id) || nodes.set(id, new Element()).get(id);
  get('records-view').dataset.view = view;
  get('monitor-window').value = '168';
  const account = (lab, user, values) => ({ lab, user, running: true, cpu: null, memory: null, memory_used: null, processes: [], gpu_usage: [], ...values });
  const data = change({
    latest: {
      ts: Date.now() / 1000 - age, cpu_count: 32, cpu_util: 20, memory_total: 8 * 1024 ** 3, memory_used: 1024 ** 3, gpus: [],
      accounts: [account('separate', 'solo', { cpu: 400, memory: '1GiB / 8GiB', rates: { rx: 2, tx: 3 } }), account('shared', 'long', { scope: 'shared_container', memory_used: 7e9, sockets: { rx: 9, tx: 9, since: 1, rates: { rx: 4, tx: 5 } } }), account('shared', 'short', { scope: 'shared_container' })],
      disks: ['shared', 'separate'].map(lab => ({ lab, title: lab + ' lab', mounted: true, used: 100, capacity: 1000, gpu_indices: [] })),
    },
    history: past, usage, network_usage: [], interval: 60, settings: { raw_days: 7, archive_days: 90, disk: 85, temp: 85 },
  });
  const charts = [], asked = [], shown = { address };
  const messages = english ? JSON.parse(read('locales/en.json')) : {};
  const make = tag => new Element(tag);
  const context = {
    URLSearchParams, Date, setTimeout() {}, clearTimeout() {}, tr: text => messages[text] || text,
    location: { search: address, pathname: '/records', hash, replace: to => { shown.moved = to; } },
    history: { replaceState: (a, b, url) => { shown.address = url; } },
    document: { body: new Element(), documentElement: { lang: english ? 'en' : 'ko' }, getElementById: get, createElement: make, createElementNS: (_, tag) => make(tag), addEventListener() {} },
    window: { orviaTrReady: Promise.resolve(messages), OrviaViz: { chart: (box, points, about) => charts.push({ ...about, values: points.map(p => p.value) }), hide() {} }, orviaDates() {} },
    fetch: async url => cut ? Promise.reject(new TypeError('Failed to fetch')) : (asked.push(url), { ok: true, json: async () => url.includes('/trend?') ? { step: 5400, points: [point] } : data }),
  };
  for (const file of ['units.js', 'gpu-usage.js', 'monitor.js']) vm.runInNewContext(read('static/' + file), context);
  await settle();
  const rows = () => get('usage-rows').children.map(r => r.text());
  const set = (id, value) => { get(id).value = value; get(id).onchange(); return rows(); };
  const choose = item => set('usage-item', item);
  const line = name => get('usage-rows').children.find(r => r.text().startsWith(name)), notes = () => get('usage-note').text();
  const look = async row => { charts.length = 0; press(row); await settle(); return get('detail-body').text(); };
  return { get, rows, set, choose, line, notes, look, charts, asked, shown };
}

(async () => {
  let page = await open(), { get } = page;
  assert.equal(get('monitor-error-text').textContent, '');
  assert.equal(page.asked[0], '/api/telemetry?hours=168');
  // First the GPUs of the last seven days: a lab, then its accounts, ranked by the time held, whatever the amount of memory.
  let rows = page.rows();
  assert.match(rows[0], /^shared lab .*3시간/);
  assert.match(rows[1], /^long .*2시간.*0\.1 GB/);
  assert.match(rows[2], /^short .*1시간.*87\.9 GB/);
  // Measured and unused is not the same as not measured, and every account is named once.
  assert.match(rows[3], RegExp('^사용 없음: +measured, ' + others.join(', ') + ' *$'));
  assert.match(rows[4], /^separate lab .*재지 못함/);
  assert.match(rows[5], /^재지 못함: +solo *$/);
  assert.equal(rows.length, 6);
  assert.match(page.notes(), /사용 시간\(계산 없이 메모리만 잡은 시간 포함\).*연구실\(계정별 시간의 합\)/);

  rows = page.choose('memory');
  assert.match(get('usage-head').text(), /평균 사용량 최대 사용량/);
  assert.match(rows[0], /^shared lab .*8\.4 GB/);
  assert.match(rows[1], /^measured .*3\.7 GB.*4\.7 GB/);
  assert.match(rows[2], /^재지 못함: +short, long, user0/);

  // What a shared container used is said once, for the lab, and never handed out to its accounts.
  assert.equal(get('usage-note').hidden, true);
  rows = page.choose('cpu');
  assert.equal(rows.length, 3);
  assert.match(page.line('shared lab').text(), /2\.5 코어/);
  for (const name of ['separate lab', 'solo']) assert.match(page.line(name).text(), /4 코어/);
  assert.match(page.notes(), /공용 컨테이너\(연구실 합계만\)/);
  // The network is counted for each of them, with the highest speed and its time. What was not counted says so.
  rows = page.choose('network');
  assert.match(get('usage-head').text(), /전송량 최고 속도 최고 속도 시각/);
  assert.match(rows[0], /^shared lab .*6 MB 최고 속도 7 KB\/s .*1월 1일/);
  assert.match(rows[1], /^long .*4 MB 최고 속도 6 KB\/s .*1월 1일/);
  assert.match(rows[2], /^사용 없음: +short *$/);
  assert.match(rows[3], /^재지 못함: +measured, user0/);
  assert.match(page.line('solo').text(), /3 MB 최고 속도 3 KB\/s/);
  assert.match(page.notes(), /전송량\(받음 \+ 보냄\) 최고 속도\(1분 평균\) 공용 컨테이너의 계정\(TCP만, 시스템과 아주 짧은 연결 제외\)/);
  assert.doesNotMatch(page.notes(), /재지 못함|합계만/);
  // A lab without a value is unknown, not zero.
  rows = page.choose('disk');
  assert.match(page.line('shared lab').text(), /재지 못함/);
  assert.doesNotMatch(rows.join(' '), /\b0 /);
  page.choose('storage');
  assert.match(page.line('shared lab').text(), /400 \/ 1,000 GB|0\.4 \/ 1\.0 TB/);

  // One account: how it went over the same period, only with what can be measured for it.
  page.choose('memory');
  let words = await page.look(page.line('measured'));
  assert.equal(get('detail-title').text(), 'measured');
  assert.equal(page.asked.at(-1), '/api/telemetry/trend?hours=168&lab=shared&user=measured');
  assert.deepEqual(page.charts.map(c => c.label), ['메모리', 'GPU 메모리', '디스크', '네트워크']);
  assert.match(words, /그래프\(1\.5시간 평균\) 점\(1분 최고값\) CPU와 디스크 입출력\(연구실 합계만\)/);
  assert.doesNotMatch(words, /코어|입출력량/);
  get('monitor-detail').close();
  page.choose('gpu');
  assert.match(await page.look(page.line('long')), /현재 .*메모리 6\.5 GB.*네트워크 받음 4 B\/s, 보냄 5 B\/s/);
  // The chart marks the highest minute, written in the unit of the line.
  assert.deepEqual(page.charts.map(c => [c.label, c.peak?.value]), [['GPU 메모리', 100 / 1024], ['디스크', undefined], ['메모리', undefined], ['네트워크', 6000]]);
  assert.match(await page.look(page.line('short')), /현재 .*메모리 재지 못함.*네트워크 재지 못함/);
  // An account with its own container, and a whole lab, have all six.
  page.choose('cpu');
  words = await page.look(page.line('solo'));
  assert.equal(page.charts.length, 6);
  assert.match(words, /네트워크 받음 2 B\/s, 보냄 3 B\/s.*CPU 4 코어/);
  assert.doesNotMatch(words, /연구실 합계만/);
  await page.look(page.line('shared lab'));
  assert.equal(page.asked.at(-1), '/api/telemetry/trend?hours=168&lab=shared');
  assert.deepEqual(page.charts.map(c => [c.label, c.values[0]]), [['CPU', 2.5], ['GPU 메모리', 1], ['디스크', 1], ['메모리', 1e9 / 1024 ** 3], ['네트워크', 1000], ['디스크 입출력', 2000]]);

  // The choices are kept in the address and read back from it; anything unknown there is ignored.
  assert.equal(page.shown.address, '/records?metric=cpu');
  page = await open({ address: '?hours=24&metric=cpu&lab=shared' });
  assert.equal(page.asked[0], '/api/telemetry?hours=24');
  assert.equal(page.shown.address, '/records?hours=24&metric=cpu&lab=shared');
  assert.deepEqual([page.rows().length, page.get('usage-note').hidden, page.get('usage-reset').hidden], [1, false, false]);
  assert.equal(page.get('usage-reset').href, '/records?metric=cpu');
  page = await open({ address: '?hours=9&metric=constructor&lab=gone' });
  assert.equal(page.asked[0], '/api/telemetry?hours=168');
  assert.equal(page.shown.address, '/records');
  assert.equal(page.get('usage-reset').hidden, true);
  assert.match(page.rows()[1], /^long/);
  // One day is asked for from its first to its last minute.
  page = await open({ address: '?start=2026-12-17&end=2026-12-17' });
  const [, start, end] = /start=(\d+)&end=(\d+)$/.exec(page.asked[0]);
  assert.equal(new Date(start * 1000).toString(), new Date('2026-12-17T00:00:00').toString());
  assert.equal(new Date(end * 1000).toString(), new Date('2026-12-18T00:00:00').toString());
  // Days that cannot be asked for are told, and no values of other days are shown in their place.
  for (const [address, message] of [['?start=2026-10-01&end=2026-12-17', /최대 31일/], ['?start=2026-12-17&end=2026-12-01', /종료 날짜가 시작 날짜보다 빠릅니다/]]) {
    page = await open({ address });
    assert.match(page.get('monitor-error-text').textContent, message);
    assert.deepEqual([page.asked.length, page.get('records-view').hidden, page.get('usage-csv').hidden, page.get('usage-reset').hidden], [0, true, true, false]);
  }

  // A long row of accounts is cut after the first ones and says how many follow; one press shows all, and so does choosing the lab.
  const crowd = { ...usage, subjects: Array.from({ length: 30 }, (_, i) => member('a' + (i + 10), { gpu_busy: i < 9 ? 3600 * (9 - i) : 0 })) };
  page = await open({ change: d => ({ ...d, usage: crowd }) });
  rows = page.rows();
  assert.deepEqual(rows.slice(1, 6).map(r => r.slice(0, 3)), ['a10', 'a11', 'a12', 'a13', 'a14']);
  assert.match(rows[6], /^외 4개 계정/);
  assert.match(rows[7], /^사용 없음: +a19, .*a28 +외 11개/);
  get = page.get;
  get('usage-rows').children[6].children[0].children[0].onclick();
  assert.match(page.rows()[10], /^접기/);
  assert.equal(page.set('usage-lab', 'shared').filter(r => /^a\d\d /.test(r)).length, 9);
  assert.match(page.rows().at(-1), /a39 *$/);

  // The trend of the server uses its own total; older points only have the rates of the accounts.
  const network = async p => (page = await open({ history: [{ ts: 1, ...p }] }), page.get('monitor-overview').text());
  const unknown = [{ user: 'long', lab: 'shared', cpu: null, rx: null, tx: null }];
  assert.match(await network({ rx: 1024, tx: 2048, accounts: unknown }), /네트워크 3\.1 KB\/s/);
  assert.match(await network({ accounts: [{ user: 'solo', lab: 'separate', cpu: 1, rx: 1024, tx: 1024 }] }), /네트워크 2 KB\/s/);
  assert.match(await network({ accounts: unknown }), /네트워크 재지 못함/);

  // The server has older records than its accounts. Then there is one sentence instead of an empty table.
  const about = () => [page.get('usage-none').hidden, page.get('usage-table').hidden, page.get('usage-csv').hidden, page.get('usage-lab').disabled, page.get('usage-item').disabled];
  const early = [{ ts: 100, gpu: 1, accounts: [] }, { ts: 1000, gpu: 2, accounts: [] }];
  page = await open({ history: early, change: d => ({ ...d, usage: { ...usage, to_ts: 1, complete: false, labs: [], subjects: [] } }) });
  assert.deepEqual(about(), [false, true, true, true, true]);
  assert.match(page.get('usage-none-text').textContent, /서버 전체 추이만/);
  assert.equal(page.get('usage-none-way').href, '/records');
  assert.equal(page.get('records-view').hidden, false);
  assert.deepEqual(page.charts[0].values, [1, 2]);
  // A server without any lab says so and leads to the first one.
  page = await open({ change: d => ({ ...d, latest: { ...d.latest, accounts: [], disks: [] }, usage: { ...d.usage, labs: [], subjects: [] } }) });
  assert.deepEqual(['usage-none-text', 'usage-none-way'].map(id => page.get(id).textContent), ['등록된 연구실이 없습니다.', '연구실 추가']);
  assert.deepEqual([page.get('usage-none').hidden, page.get('usage-none-way').href], [false, '/labs/add']);
  page = await open({ history: early });
  assert.deepEqual(about(), [true, false, false, false, false]);
  page = await open({ change: d => ({ ...d, usage: { ...usage, complete: false } }) });
  assert.match(page.notes(), /기간 앞부분 빠짐\(보관 기간 지남\)/);
  page = await open({ change: d => ({ ...d, usage: { ...usage, from_ts: Date.now() / 1000 - 604800, complete: false } }) });
  assert.match(page.notes(), /기간 앞부분 빠짐\(계정별 기록 시작 전\)/);

  // A lab that got one container per account in the middle of the period: its accounts are measured now.
  const before = { ...none, lab: 'separate', user: '', scope: 'shared_container', cpu_avg: 100, cpu_peak: 900, cpu_peak_ts: 9 };
  page = await open({ address: '?metric=cpu&lab=separate', change: d => ({ ...d, usage: { ...usage, subjects: [before, ...usage.subjects] } }) });
  assert.equal(page.get('usage-note').hidden, true);
  words = await page.look(page.line('solo'));
  assert.equal(page.charts.length, 6);
  assert.match(words, /CPU 4 코어/);
  assert.doesNotMatch(words, /연구실 합계만/);
  // The highest value of the container it had before is not that of the lab, which the server knows.
  assert.doesNotMatch(page.line('separate lab').text() + await page.look(page.line('separate lab')), /9 코어/);

  // Nothing in the few minutes that were counted does not say that nothing was used in the week.
  const few = usage.subjects.map(s => (s.user === 'short' ? { ...s, network_s: 300, network_missed: 604500 } : s));
  page = await open({ address: '?metric=network', change: d => ({ ...d, usage: { ...usage, subjects: few } }) });
  assert.match(page.rows().join('\n'), /^재지 못함: .*short/m);
  assert.doesNotMatch(page.rows().join('\n'), /^사용 없음: .*short/m);
  // Accounts whose connections were counted for a part of the time only.
  const late = usage.subjects.map(s => (s.user === 'long' ? { ...s, network_s: 40000, network_partly: true } : s));
  page = await open({ address: '?metric=network', change: d => ({ ...d, usage: { ...usage, subjects: late } }) });
  assert.match(page.notes(), /일부 시간 재지 못함\(계정별 값이 실제보다 적을 수 있음\)/);
  page = await open({ address: '?metric=network&lab=separate', change: d => ({ ...d, usage: { ...usage, subjects: late } }) });
  assert.doesNotMatch(page.notes(), /재지 못함/);

  // Nothing used: the time of a highest value of nothing is left out, in the line, in the window and in the chart.
  const idle = usage.labs.map(l => (l.lab === 'shared' ? { ...l, gpu_busy: 0, gpu_peak: 0 } : l));
  page = await open({ change: d => ({ ...d, usage: { ...usage, labs: idle } }) });
  assert.match(page.line('shared lab').text(), /0시간.*0 GB *$/);
  assert.doesNotMatch(await page.look(page.line('shared lab')), /최대 사용 시각/);
  assert.equal(page.charts.find(c => c.label === 'GPU 메모리').peak, null);
  // What is off uses nothing. It is not unknown.
  page = await open({ change: d => ({ ...d, latest: { ...d.latest, accounts: d.latest.accounts.map(a => ({ ...a, running: false, cpu: null, memory: null, memory_used: null, rates: null, sockets: null })) } }) });
  words = await page.look(page.line('long'));
  assert.match(words, /현재 .*꺼져 있음.*메모리 0 GB.*네트워크 받음 0 B\/s, 보냄 0 B\/s/);

  // Folders that could not be measured are told beside the sizes, on the page and in the window.
  const unseen = /일부 폴더 재지 못함\(계정별 크기가 실제보다 작을 수 있음\)/;
  const small = usage.subjects.map(s => (s.user === 'long' ? { ...s, storage_last: 5e9, storage_last_ts: 5, storage_partly: true } : s));
  page = await open({ address: '?metric=storage', change: d => ({ ...d, usage: { ...usage, subjects: small } }) });
  assert.match(page.notes(), unseen);
  assert.match(await page.look(page.line('long')), unseen);
  page = await open({ address: '?metric=storage' });
  assert.doesNotMatch(page.notes(), unseen);

  // Old values are not shown as if they were new, and an empty period says so.
  page = await open({ age: 600 });
  assert.match(page.get('monitor-error-text').textContent, /\d\d:\d\d(:\d\d)? 기준\(새 값을 받지 못함\)$/);
  assert.doesNotMatch(await page.look(page.line('long')), /현재/);
  // How old a value may be, and what it is the average of, goes by the interval that was chosen (기록 설정).
  const slow = intervals => d => ({ ...d, interval: 300, usage: { ...usage, intervals } });
  page = await open({ address: '?metric=network', age: 600, change: slow([300]) });
  assert.equal(page.get('monitor-error-text').textContent, '');
  assert.match(page.notes(), /최고 속도\(5분 평균\)/);
  assert.match(await page.look(page.line('long')), /점\(5분 최고값\)/);
  page = await open({ address: '?metric=disk', change: slow([60, 120, 300]) });
  assert.match(page.notes(), /최고 속도\(1분~5분 평균\)/);
  assert.deepEqual(page.charts.map(chart => chart.pace), [300, 300, 300, 300]);
  page = await open({ change: d => ({ ...d, latest: null }) });
  assert.match(page.get('usage-none-text').textContent, /기록이 없습니다/);
  assert.deepEqual([page.get('usage-none').hidden, page.get('records-view').hidden, page.get('usage-csv').hidden], [false, true, true]);

  // A cut line is told in our own words, not in those of the browser.
  page = await open({ cut: true });
  assert.equal(page.get('monitor-error-text').textContent, '기록을 불러오지 못했습니다.');
  assert.equal(page.get('records-view').hidden, true);

  page = await open({ english: true });
  assert.match(page.get('usage-rows').text(), /long .*2 h.*No usage: +measured.*Not measured: +solo/);
  words = await page.look(page.line('long'));
  assert.doesNotMatch([words, ...['usage-head', 'usage-rows', 'usage-note', 'usage-lab', 'monitor-overview', 'overview-time'].map(id => page.get(id).text())].join(), hangul);
  assert.match(words, /Chart \(1\.5 h average\) Dot \(1 min peak\) CPU and disk I\/O \(lab total only\)/);

  // 장치 상태: who has a GPU and who uses it now. Work of nobody known is a warning, and what was not measured is not zero.
  const machine = d => {
    const [solo, long] = d.latest.accounts;
    solo.gpu_usage = [{ index: 0, status: 'ok', memory_mib: 2048, process_count: 1, sm_max_percent: 50 }];
    long.gpu_usage = [{ index: 1, status: 'ok', memory_mib: 0, process_count: 0, sm_max_percent: 0 }];
    d.latest.gpus = [{ index: 0, util: 50, used: 2048, total: 81920, temperature: 60, power: 300 }, { index: 1, util: 0, used: 0, total: 81920, temperature: 90, power: null },
      { index: 2, util: 3, used: 1024, total: 81920, temperature: 40, power: 80, external_containers: [{ name: 'ollama', active: true }, { name: 'asleep', active: false }] }];
    d.latest.disks[0].gpu_indices = [0, 1];
    d.latest.disks[1].mounted = false;
    d.latest.disks.push({ lab: 'full', title: 'full lab', mounted: true, used: 930, capacity: 1000, gpu_indices: [] });
    d.latest.gpu_attribution = { unassigned: [{ index: 2, pid: 4242, memory_mib: 512, sm_percent: null, reason: 'mps' }] };
    return d;
  };
  page = await open({ view: 'state', change: machine });
  assert.equal(page.asked[0], '/api/telemetry?hours=2');
  let gpus = page.get('state-gpus').children.map(r => r.text());
  assert.match(gpus[0], /^GPU 0 shared lab solo 사용률 *50% 2 \/ 80 GB 60 °C 300 W/);
  assert.match(gpus[1], /^GPU 1 shared lab 없음 사용률 *0% 0 \/ 80 GB 90 °C 재지 못함/);
  assert.match(gpus[2], /^GPU 2 ollama ,  asleep ollama ,  알 수 없음 /);
  assert.equal(page.get('state-gpus').children[1].children[5].children[0].className, 'state is-warn');
  assert.match(page.get('state-disks').children[0].text(), /^shared lab 정상/);
  assert.match(page.get('state-disks').children[1].text(), /^separate lab 연결 끊김 *$/);
  assert.match(page.get('state-disks').children[2].text(), /^full lab 빠듯함/);
  assert.equal(page.get('gpu-attribution').hidden, false);
  assert.match(page.get('unassigned').text(), /GPU 2, PID 4242, GPU 메모리 0\.5 GB, 사용률 재지 못함, 작업별로 재지 못함\(MPS로 함께 쓰는 GPU\)/);
  page = await open({ view: 'state', english: true, change: machine });
  assert.doesNotMatch(['state-gpus', 'state-disks', 'unassigned', 'state-time'].map(id => page.get(id).text()).join(), hangul);
  // Values that are too old say so, and no longer accuse anybody.
  page = await open({ view: 'state', age: 600, change: machine });
  assert.match(page.get('monitor-error-text').textContent, /새 값을 받지 못함/);
  assert.equal(page.get('gpu-attribution').hidden, true);
  // From when on a disk or a GPU is told goes by what was chosen (기록 설정).
  page = await open({ view: 'state', change: d => ({ ...machine(d), settings: { ...d.settings, disk: 95, temp: 60 } }) });
  assert.match(page.get('state-disks').children[2].text(), /^full lab 정상/);
  assert.deepEqual([page.get('state-disks').children[2].children[2].children[0].children[1].className, page.get('state-gpus').children[0].children[5].children[0].className], ['bar', 'state is-warn']);
  page = await open({ view: 'state', change: d => ({ ...d, latest: null }) });
  assert.match(page.get('monitor-error-text').textContent, /최근 2시간 동안 잰 값이 없습니다/);
  assert.equal(page.get('records-view').hidden, true);
  // Older addresses of these parts lead on.
  for (const hash of ['#server-state', '#gpu-attribution']) assert.equal((await open({ hash })).shown.moved, '/records/state' + hash);

  // The chart itself: what is told to be the period is widened rather than drawing beside the frame.
  const canvas = { Infinity, document: { body: new Element(), documentElement: { lang: 'ko' }, createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag), addEventListener() {} }, window: { addEventListener() {} } };
  vm.runInNewContext(read('static/visual-metrics.js'), canvas);
  const line = (times, more) => canvas.window.OrviaViz.chart(new Element(), times.map(ts => ({ ts, value: 100 })), { label: 'x', format: String, ...more }).children[1].children.find(e => e.class === 'chart-line').d;
  const drawn = more => line([100, 200, 300], more).slice(1).split('L').map(p => +p.split(' ')[0]);
  assert.deepEqual([drawn({}), drawn({ from: 200, to: 200 }), drawn({ from: 0, to: 400 }), drawn({ from: 100, to: 250 })], [[0, 200, 400], [0, 200, 400], [100, 200, 300], [0, 200, 400]]);
  // Taken every minute, then every five: one line. A longer silence leaves a hole.
  const changed = [60, 120, 180, 240, 300, 600, 900, 1200], pieces = (times, more) => line(times, more).split('M').length - 1;
  assert.deepEqual([pieces(changed, { pace: 300 }), pieces([...changed, 2400], { pace: 300 }), pieces([60, 120, 180, 600, 660], { pace: 60 })], [1, 2, 2]);
  // The highest minute lies above the averages: it widens the scale and is marked at its own time and height.
  const marked = canvas.window.OrviaViz.chart(new Element(), [100, 200, 300].map(ts => ({ ts, value: ts })), { label: 'x', format: String, peak: { ts: 150, value: 900 } });
  assert.deepEqual([marked.children[0].children[0].children[0], marked.children[1].children.find(e => e.class === 'chart-end').d], ['1000', 'M100.0 10.0h0']);
  console.log('Usage records: ranking, shared totals said once, not measured, one account and one lab over time, long lists, kept choices, dates, server trend, days before the records of accounts, changed containers, old and empty data, devices, charts, English: passed');
})().catch(e => { console.error(e); process.exitCode = 1; });
