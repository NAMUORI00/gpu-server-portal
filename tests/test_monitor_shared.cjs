// Runs the script of 기록 > 사용량 as it is, for a lab that shares one container and one that does not.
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
  text() { return [this.textContent, ...this.children.map(c => typeof c === 'string' ? c : c.text())].filter(Boolean).join(' '); }
}

const none = Object.fromEntries('rx tx read write cpu_avg cpu_peak_ts gpu_busy gpu_peak gpu_peak_ts memory_avg memory_peak memory_peak_ts storage_last storage_last_ts storage_change'.split(' ').map(k => [k, null]));
const member = (user, values) => ({ ...none, lab: 'shared', user, scope: 'shared_member', gpu_busy: 0, ...values });
const others = Array.from({ length: 9 }, (_, i) => 'user' + i);
const usage = {
  from_ts: 1, to_ts: 86401, span: 86400, complete: true,
  labs: [
    { ...none, lab: 'separate', rx: 2e6, tx: 1e6, cpu_avg: 400, memory_avg: 1e9, capacity: 1e12 },
    { ...none, lab: 'shared', rx: 5e6, tx: 1e6, cpu_avg: 250, memory_avg: 9e9, gpu_busy: 10800, used_last: 4e11, used_last_ts: 9, capacity: 1e12 },
  ],
  subjects: [
    { ...none, lab: 'separate', user: 'solo', scope: 'account', rx: 2e6, tx: 1e6, cpu_avg: 400, memory_avg: 1e9 },
    { ...none, lab: 'shared', user: '', scope: 'shared_container', rx: 5e6, tx: 1e6, cpu_avg: 250, memory_avg: 9e9 },
    member('short', { gpu_busy: 3600, gpu_peak: 90000, gpu_peak_ts: 9 }), member('long', { gpu_busy: 7200, gpu_peak: 100, gpu_peak_ts: 9 }),
    member('measured', { memory_avg: 4e9, memory_peak: 5e9, memory_peak_ts: 9 }), ...others.map(user => member(user)),
  ],
};
const point = { ts: 5, gpu: 1024, memory: 1e9, cpu: 250, network: 1000, io: 2000, storage: 1e9 };

async function open({ address = '', english = false, history: past = [], change = d => d, age = 0, cut = false } = {}) {
  const nodes = new Map(), get = id => nodes.get(id) || nodes.set(id, new Element()).get(id);
  const items = Object.fromEntries('gpu storage memory cpu network disk'.split(' ').map(m => [m, Object.assign(new Element('button'), { dataset: { metric: m } })]));
  get('monitor-window').value = '168';
  get('usage-body').querySelectorAll = () => Object.values(items);
  const account = (lab, user, values) => ({ lab, user, running: true, cpu: null, memory: null, memory_used: null, processes: [], gpu_usage: [], ...values });
  const data = change({
    latest: {
      ts: Date.now() / 1000 - age, cpu_count: 32, cpu_util: 20, memory_total: 8 * 1024 ** 3, memory_used: 1024 ** 3, gpus: [],
      accounts: [account('separate', 'solo', { cpu: 400, memory: '1GiB / 8GiB', rates: { rx: 2, tx: 3 } }), account('shared', 'long', { scope: 'shared_container', memory_used: 7e9 }), account('shared', 'short', { scope: 'shared_container' })],
      disks: ['shared', 'separate'].map(lab => ({ lab, title: lab + ' lab', mounted: true, used: 100, capacity: 1000, gpu_indices: [] })),
    },
    history: past, usage, network_usage: [], settings: { raw_days: 7, archive_days: 90 },
  });
  const charts = [], asked = [], shown = { address };
  const messages = english ? JSON.parse(read('locales/en.json')) : {};
  const context = {
    URLSearchParams, Date, setTimeout() {}, clearTimeout() {}, tr: text => messages[text] || text,
    location: { search: address, pathname: '/records', hash: '' },
    history: { replaceState: (a, b, url) => { shown.address = url; } },
    document: { body: new Element(), documentElement: { lang: english ? 'en' : 'ko' }, getElementById: get, createElement: tag => new Element(tag), addEventListener() {} },
    window: { orviaTrReady: Promise.resolve(messages), OrviaViz: { chart: (box, points, about) => charts.push({ ...about, values: points.map(p => p.value) }), hide() {} } },
    fetch: async url => cut ? Promise.reject(new TypeError('Failed to fetch')) : (asked.push(url), { ok: true, json: async () => url.includes('/trend?') ? { step: 5400, points: [point] } : data }),
  };
  for (const file of ['units.js', 'gpu-usage.js', 'monitor.js']) vm.runInNewContext(read('static/' + file), context);
  await settle();
  const choose = item => (items[item].onclick(), get('usage-rows').children.map(r => r.text()));
  const line = (id, name) => get(id).children.find(r => r.text().startsWith(name));
  const look = async row => { charts.length = 0; press(row); await settle(); return get('detail-body').text(); };
  return { get, choose, line, look, charts, asked, shown };
}

(async () => {
  let page = await open(), { get } = page;
  assert.equal(get('monitor-error').textContent, '');
  assert.equal(page.asked[0], '/api/telemetry?hours=168');
  // First the GPUs of the last seven days, ranked by the time held, whatever the amount of memory.
  let rows = get('usage-rows').children.map(r => r.text());
  assert.match(rows[0], /^long .*shared lab.*2시간.*0\.1 GB/);
  assert.match(rows[1], /^short .*1시간.*87\.9 GB/);
  // Measured and unused is not the same as not measured, and every account is named once.
  assert.equal(rows[2], '쓰지 않음: measured, ' + others.join(', '));
  assert.equal(rows[3], '재지 못함: solo');
  assert.equal(rows.length, 4);
  assert.match(get('usage-coverage').textContent, /GPU 메모리를 잡고 있던 시간.*쉬고 있던 시간도/);
  assert.match(page.line('usage-labs', 'shared lab').text(), /3시간/);

  rows = page.choose('memory');
  assert.match(rows[0], /^measured .*평균 3\.7 GB.*4\.7 GB/);
  assert.match(rows.at(-1), /^재지 못함: short, long, user0/);
  assert.match(page.line('usage-labs', 'shared lab').text(), /평균 8\.4 GB/);
  assert.match(get('usage-coverage').textContent, /프로그램이 실제로 쓴 양/);

  // What a shared container used is said once, for the lab, and never handed out to its accounts.
  assert.equal(get('usage-reason').hidden, true);
  for (const [item, total, own] of [['cpu', /평균 2\.5 코어/, /평균 4 코어/], ['network', /받음 5 MB, 보냄 1 MB/, /받음 2 MB, 보냄 1 MB/]]) {
    rows = page.choose(item);
    assert.equal(rows.length, 1);
    assert.match(rows[0], /^solo /);
    assert.match(rows[0], own);
    assert.equal(get('usage-reason').hidden, false);
    assert.match(page.line('usage-labs', 'shared lab').text(), total);
    assert.match(page.line('usage-labs', 'separate lab').text(), own);
  }
  // A lab without a value is unknown, not zero.
  page.choose('disk');
  assert.match(page.line('usage-labs', 'shared lab').text(), /재지 못함/);
  assert.doesNotMatch(get('usage-labs').text(), /\b0 /);
  page.choose('storage');
  assert.match(page.line('usage-labs', 'shared lab').text(), /400 \/ 1,000 GB|0\.4 \/ 1\.0 TB/);

  // One account: how it went over the same period, only with what can be measured for it.
  page.choose('memory');
  let words = await page.look(page.line('usage-rows', 'measured'));
  assert.equal(get('detail-title').textContent, 'measured');
  assert.equal(page.asked.at(-1), '/api/telemetry/trend?hours=168&lab=shared&user=measured');
  assert.deepEqual(page.charts.map(c => c.label), ['메모리', 'GPU 메모리', '저장 공간']);
  assert.match(words, /CPU, 네트워크, 디스크 읽기와 쓰기는 연구실 합계만 잴 수 있습니다/);
  assert.doesNotMatch(words, /코어|KB\/s/);
  get('monitor-detail').close();
  page.choose('gpu');
  assert.match(await page.look(page.line('usage-rows', 'long')), /지금 쓰는 양.*메모리 6\.5 GB/);
  assert.match(await page.look(page.line('usage-rows', 'short')), /지금 쓰는 양.*메모리 재지 못함/);
  // An account with its own container, and a whole lab, have all six.
  page.choose('cpu');
  words = await page.look(page.line('usage-rows', 'solo'));
  assert.equal(page.charts.length, 6);
  assert.match(words, /CPU 4 코어.*받음 2 B\/s, 보냄 3 B\/s/);
  assert.doesNotMatch(words, /연구실 합계만/);
  await page.look(page.line('usage-labs', 'shared lab'));
  assert.equal(page.asked.at(-1), '/api/telemetry/trend?hours=168&lab=shared');
  assert.deepEqual(page.charts.map(c => [c.label, c.values[0]]), [['CPU', 2.5], ['GPU 메모리', 1], ['저장 공간', 1], ['메모리', 1e9 / 1024 ** 3], ['네트워크', 1000], ['디스크 읽기와 쓰기', 2000]]);

  // The choices are kept in the address and read back from it; anything unknown there is ignored.
  assert.equal(page.shown.address, '/records?metric=cpu');
  page = await open({ address: '?hours=24&metric=cpu&lab=shared' });
  assert.equal(page.asked[0], '/api/telemetry?hours=24');
  assert.equal(page.shown.address, '/records?hours=24&metric=cpu&lab=shared');
  assert.equal(page.get('usage-table').hidden, true);
  assert.equal(page.get('usage-reason').hidden, false);
  assert.equal(page.get('usage-labs').children.length, 1);
  page = await open({ address: '?hours=9&metric=constructor&lab=gone' });
  assert.equal(page.asked[0], '/api/telemetry?hours=168');
  assert.equal(page.shown.address, '/records');
  assert.match(page.get('usage-rows').children[0].text(), /^long/);
  // One day is asked for from its first to its last minute.
  page = await open({ address: '?start=2026-12-17&end=2026-12-17' });
  const [, start, end] = /start=(\d+)&end=(\d+)$/.exec(page.asked[0]);
  assert.equal(new Date(start * 1000).toString(), new Date('2026-12-17T00:00:00').toString());
  assert.equal(new Date(end * 1000).toString(), new Date('2026-12-18T00:00:00').toString());
  page = await open({ address: '?start=2026-10-01&end=2026-12-17' });
  assert.match(page.get('monitor-error').textContent, /최대 31일/);
  assert.equal(page.get('usage-body').hidden, true);

  // The trend of the server uses its own total; older points only have the rates of the accounts.
  const network = async p => (page = await open({ history: [{ ts: 1, ...p }] }), page.get('monitor-overview').text());
  const unknown = [{ user: 'long', lab: 'shared', cpu: null, rx: null, tx: null }];
  assert.match(await network({ rx: 1024, tx: 2048, accounts: unknown }), /네트워크 3\.1 KB\/s/);
  assert.match(await network({ accounts: [{ user: 'solo', lab: 'separate', cpu: 1, rx: 1024, tx: 1024 }] }), /네트워크 2 KB\/s/);
  assert.match(await network({ accounts: unknown }), /네트워크 재지 못함/);

  // The server has older records than its accounts. Then there is one sentence instead of empty tables.
  const parts = ['usage-items', 'usage-csv', 'usage-coverage', 'usage-table', 'usage-by-lab'];
  const early = [{ ts: 100, gpu: 1, accounts: [] }, { ts: 1000, gpu: 2, accounts: [] }];
  page = await open({ history: early, change: d => ({ ...d, usage: { ...usage, to_ts: 1, complete: false, labs: [], subjects: [] } }) });
  assert.deepEqual([page.get('usage-none').hidden, page.get('server-trend').open, ...parts.map(id => page.get(id).hidden)], [false, true, true, true, true, true, true]);
  assert.deepEqual(page.charts[0].values, [1, 2]);
  page = await open({ history: early });
  assert.deepEqual([page.get('usage-none').hidden, page.get('server-trend').open, ...parts.map(id => page.get(id).hidden)], [true, undefined, false, false, false, false, false]);

  // A lab that got one container per account in the middle of the period: its accounts are measured now.
  const before = { ...none, lab: 'separate', user: '', scope: 'shared_container', cpu_avg: 100, cpu_peak: 900, cpu_peak_ts: 9 };
  page = await open({ address: '?metric=cpu&lab=separate', change: d => ({ ...d, usage: { ...usage, subjects: [before, ...usage.subjects] } }) });
  assert.equal(page.get('usage-reason').hidden, true);
  words = await page.look(page.line('usage-rows', 'solo'));
  assert.equal(page.charts.length, 6);
  assert.match(words, /CPU 4 코어/);
  assert.doesNotMatch(words, /연구실 합계만/);
  // The highest value of the container it had before is not that of the lab.
  assert.doesNotMatch(await page.look(page.line('usage-labs', 'separate lab')), /9 코어/);

  // Old values are not shown as if they were new, and an empty period says so.
  page = await open({ age: 600 });
  assert.match(page.get('monitor-error').textContent, /3분 넘게 새 값이 오지 않았습니다/);
  assert.doesNotMatch(await page.look(page.line('usage-rows', 'long')), /지금 쓰는 양/);
  page = await open({ change: d => ({ ...d, latest: null }) });
  assert.match(page.get('monitor-error').textContent, /기록이 없습니다/);
  assert.equal(page.get('usage-body').hidden, true);

  // A cut line is told in our own words, not in those of the browser.
  page = await open({ cut: true });
  assert.equal(page.get('monitor-error').textContent, '기록을 불러오지 못했습니다.');
  assert.equal(page.get('usage-body').hidden, true);

  page = await open({ english: true });
  assert.match(page.get('usage-rows').text(), /long .*2 h.*Not used: measured.*Not measured: solo/);
  words = await page.look(page.line('usage-rows', 'long'));
  assert.doesNotMatch([words, page.get('usage-coverage').textContent, page.get('usage-top').textContent, page.get('hardware').text()].join(), /[가-힣]/);
  assert.match(words, /Because one container is shared/);

  // The chart itself: what is told to be the period is widened rather than drawing beside the frame.
  const canvas = { Infinity, document: { body: new Element(), documentElement: { lang: 'ko' }, createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag), addEventListener() {} }, window: { addEventListener() {} } };
  vm.runInNewContext(read('static/visual-metrics.js'), canvas);
  const drawn = more => {
    const box = canvas.window.OrviaViz.chart(new Element(), [100, 200, 300].map(ts => ({ ts, value: ts })), { label: 'x', format: String, ...more });
    return box.children[1].children.find(e => e.class === 'chart-line').d.slice(1).split('L').map(p => +p.split(' ')[0]);
  };
  assert.deepEqual([drawn({}), drawn({ from: 200, to: 200 }), drawn({ from: 0, to: 400 }), drawn({ from: 100, to: 250 })], [[0, 200, 400], [0, 200, 400], [100, 200, 300], [0, 200, 400]]);
  console.log('Usage records: ranking, shared totals said once, not measured, one account and one lab over time, kept choices, dates, server trend, days before the records of accounts, changed containers, old and empty data, charts, English: passed');
})().catch(e => { console.error(e); process.exitCode = 1; });
