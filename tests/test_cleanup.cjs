// Runs the script of 컨테이너 > 디스크 정리: what is listed, what is chosen, and what is sent for it.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const read = file => fs.readFileSync(path.join(__dirname, '../app', file), 'utf8');
const settle = () => new Promise(done => setTimeout(done, 5));
const GB = 1e9;

class Element {
  constructor(tag = 'div') { Object.assign(this, { tagName: tag.toUpperCase(), children: [], own: '', value: '', className: '', dataset: {}, on: {}, isConnected: true }); }
  set textContent(text) { this.own = String(text); this.children = []; }
  get textContent() { return this.own + this.children.map(c => (typeof c === 'string' ? c : c.textContent)).join(''); }
  append(...items) { for (const item of items) this.children.push(...(item instanceof Element && item.tagName === 'FRAGMENT' ? item.children : [item])); }
  replaceChildren(...items) { this.children = []; this.append(...items); }
  setAttribute(name, value) { this[name] = value; }
  getAttribute(name) { return this[name] ?? null; }
  addEventListener(name, run) { this.on[name] = run; }
  contains(node) { return this === node || this.children.some(c => c instanceof Element && c.contains(node)); }
  querySelectorAll(tag) { return this.children.flatMap(c => (c instanceof Element ? [...(c.tagName === tag.toUpperCase() ? [c] : []), ...c.querySelectorAll(tag)] : [])); }
  querySelector(tag) { return this.querySelectorAll(tag)[0] || null; }
  focus() {} scrollIntoView() { Element.shown = this; }
}

const row = (kind, name, bytes, more = {}) => ({ kind, ids: [name + '0'.repeat(64 - name.length)], names: [name], key: 'key-' + name, why: '', way: '', state: 'exited', image: 'registry/team/tool:1', at: 1_790_000_000, bytes, lab: null, ...more });
const answer = (rows, more = {}) => ({
  disk: { path: '/var/lib/docker', system: true, total: 2000 * GB, used: 500 * GB },
  parts: [['image', 100, 40], ['container', 80, 80], ['volume', 20, 0], ['cache', 2, 1]].map(([kind, bytes, free]) => ({ kind, bytes: bytes * GB, free: free * GB })),
  rows, counts: { free: rows.filter(r => !r.why).length, stay: rows.filter(r => r.why).length }, measured: 1_800_000_000, measuring: false, ...more,
});
const LIST = [
  row('container', 'trial', 80 * GB),
  row('container', 'old-a', GB, { way: 'merge', ids: ['a', 'b'], names: ['old-a', 'old-b'], title: '영상처리 연구실', key: 'key-old' }),
  row('image', 'tool:2', 30 * GB, { names: ['tool:2', 'tool:3'], named: true, pulled: true, by: [], whole: 38 * GB }),
  row('image', 'made', 10 * GB, { names: [], named: false, pulled: false, by: [], ids: ['sha256:0123456789abcdef'], whole: 10 * GB }),
  row('cache', 'cache', GB, { names: [] }),
  row('network', 'n1', 0, { ids: ['1', '2'], names: ['net-1', 'net-2'], at: null }),
  row('container', 'vision', null, { why: 'lab', state: 'running' }),
  row('image', 'base:1', 5 * GB, { why: 'used', named: true, by: ['vision', 'a-very-long-name-of-a-container'], off: false, whole: 20 * GB }),
];

async function open(found, english = false) {
  const nodes = new Map(), get = id => nodes.get(id) || nodes.set(id, Object.assign(new Element(), { id })).get(id);
  const button = side => { const b = new Element('button'); b.dataset.side = side; b.append(new Element('span'), new Element('small')); return b; };
  const sides = [button('free'), button('stay')], root = get('cleanup');
  root.dataset.found = JSON.stringify(found);
  root.querySelectorAll = () => sides;
  root.querySelector = () => sides.find(b => b['aria-pressed'] === 'true');
  get('cleanup-form').elements = { picks: new Element('input') };
  get('pick-all').append(new Element('input'));
  get('picked').append(new Element('p'), new Element('button'), new Element('button'));
  get('items').parentElement = new Element('table');
  const messages = english ? JSON.parse(read('locales/en.json')) : {}, later = [], notice = new Element('p');
  const context = {
    Date, tr: text => messages[text] || (text[0] === '#' ? text.slice(1) : text), getSelection: () => '',
    setTimeout: run => later.push(run), clearTimeout: () => (later.length = 0),
    document: { hidden: false, documentElement: { lang: english ? 'en' : 'ko' }, getElementById: get, createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag), createDocumentFragment: () => new Element('fragment'), querySelector: () => null, addEventListener() {} },
    window: { orviaTrReady: Promise.resolve() },
    fetch: async url => { if (page.down) throw Error('cut'); return { ok: true, json: async () => (url.includes('/api/catalog') ? { jobs: page.jobs } : page.found) }; },
  };
  const page = { found, jobs: [], down: false, get, sides, later, form: get('cleanup-form') };
  for (const file of ['units.js', 'cleanup.js']) vm.runInNewContext(read('static/' + file), context);
  await settle();
  page.rows = () => get('items').children.map(tr => tr.children.map(td => td.textContent).filter(Boolean).join(' | '));
  page.boxes = () => get('items').querySelectorAll('input');
  page.pick = key => { const box = page.boxes().find(b => b.dataset.key === key); box.checked = !box.checked; get('items').on.change({ target: box }); };
  page.again = async change => { Object.assign(page, change); await later.pop()(); await settle(); };
  return page;
}

(async () => {
  let page = await open(answer(LIST)), { get, form } = page;
  // The disk: what is on it, by size, and what else lies there.
  assert.equal(get('disk-amount').textContent, '0.5 / 2.0 TB');
  assert.deepEqual(get('disk-parts').children.map(tr => tr.children[0].children[0].textContent + ' ' + tr.children[2].textContent), ['images 100 GB', 'containers 80 GB', 'volumes 20 GB', '빌드 캐시 2 GB', '그 밖의 파일(Docker 제외) 298 GB']);
  // Only what nothing needs can be chosen, the largest first. The rest says why it stays.
  assert.deepEqual(page.boxes().map(b => b.dataset.key), ['key-trial', 'key-tool:2', 'key-made', 'key-old', 'key-cache', 'key-n1']);
  assert.match(page.rows()[0], /^trialtool:1 \| 컨테이너 \| .*\(꺼짐\) \| 안의 파일도 삭제 \| 80 GB$/);
  assert.match(page.rows()[2], /^0123456789ab \| 이미지/);
  assert.match(page.rows()[3], /^합치기 전 컨테이너 2개영상처리 연구실/);
  assert.match(page.rows()[5], /^쓰지 않는 네트워크 2개net-1, net-2/);
  // Each line says what is lost with it before anything is chosen.
  assert.deepEqual(get('items').children.map(tr => tr.children[3].textContent), ['안의 파일도 삭제', '다시 내려받을 수 있음', '다시 내려받을 수 없음', '이전 상태로 되돌릴 수 없음', '다음 빌드가 느려짐', '영향 없음']);
  assert.equal(get('disk-free').textContent, '정리 가능 121 GB');
  page.sides[1].on.click();
  assert.equal(page.boxes().length, 0);
  assert.equal(get('picked').hidden, true);
  assert.deepEqual(page.rows(), ['base:1 | 이미지 | 컨테이너에서 사용vision 외 1개 | 20 GB', 'visiontool:1 | 컨테이너 | 연구실 컨테이너 | 재지 못함']);

  // What is chosen is sent, no more and no less, and said once more before it goes.
  page.sides[0].on.click();
  const [line, none, remove] = get('picked').children;
  assert.deepEqual([form.elements.picks.value, none.disabled, remove.disabled, form.dataset.kinds], ['', true, true, '']);
  for (const key of ['key-trial', 'key-old', 'key-made', 'key-n1']) page.pick(key);
  // The bar has come up at the lower edge: the first line that was pressed does not stay behind it.
  assert.equal(Element.shown.dataset.key, 'key-trial');
  assert.equal(form.elements.picks.value, 'key-trial.key-old.key-made.key-n1');
  assert.equal(form.dataset.kinds, 'container before own_image');
  assert.deepEqual(JSON.parse(form.dataset.facts), [['#containers', 3, ['trial', 'old-a', 'old-b']], ['이미지', '0123456789ab'], ['#networks', 2, ['net-1', 'net-2']], ['확보 용량', '약 91 GB']]);
  // Six things in four lines.
  assert.deepEqual([line.textContent, none.disabled, remove.disabled], ['선택 6개, 약 91 GB', false, false]);
  const all = get('pick-all').querySelector('input');
  assert.deepEqual([all.checked, all.indeterminate], [false, true]);
  all.checked = true;
  all.on.change();
  assert.equal(form.elements.picks.value.split('.').length, 6);
  assert.equal(form.dataset.kinds, 'container before own_image image cache');
  // An image counts once, whatever number of names go with it.
  for (const key of ['key-trial', 'key-old', 'key-made', 'key-n1', 'key-cache']) page.pick(key);
  assert.deepEqual([line.textContent, JSON.parse(form.dataset.facts)], ['선택 1개, 약 30 GB', [['이미지', 'tool:2, tool:3'], ['확보 용량', '약 30 GB']]]);
  all.checked = true;
  all.on.change();

  // The server says something else a moment later: what is no longer offered is no longer chosen.
  await page.again({ found: answer(LIST.map(r => (r.names[0] === 'trial' ? { ...r, why: 'running' } : r)).filter(r => r.kind !== 'cache')) });
  assert.equal(form.elements.picks.value, 'key-old.key-tool:2.key-made.key-n1');
  // An answer that does not come leaves the page as it is and says so.
  await page.again({ down: true });
  assert.equal(get('disk-time').textContent, '새 값을 받지 못함');
  assert.equal(form.elements.picks.value.split('.').length, 4);
  none.on.click();
  assert.deepEqual([form.elements.picks.value, remove.disabled], ['', true]);

  // While something is removed only that shows. At its end the list comes back with a word about it.
  await page.again({ down: false, found: { job: { id: 'j', total: 4, done: 1, freed: 80 * GB } } });
  assert.deepEqual([get('cleanup-view').hidden, get('cleanup-work').hidden, get('work-done').textContent, get('work-bar').value], [true, false, '1/4 완료, 확보 80 GB', 25]);
  // How far it is comes from the last answer. When the next one does not come, that is said there, too.
  await page.again({ down: true });
  assert.equal(get('work-done').textContent, '1/4 완료, 확보 80 GB, 새 값을 받지 못함');
  await page.again({ down: false, found: { job: { id: 'j', total: 4, done: 2, freed: 80 * GB, more: true } } });
  assert.equal(get('work-done').textContent, '2/4 완료, 확보 80 GB 이상');
  await page.again({ found: answer([]), jobs: [{ id: 'j', state: 'complete', said: '삭제 4개, 확보 91 GB' }] });
  assert.deepEqual([get('cleanup-view').hidden, get('cleanup-work').hidden, get('no-items').hidden], [false, true, false]);
  assert.match(get('cleanup-notice').textContent, /정리 완료 삭제 4개, 확보 91 GB/);

  // Sizes that are not known yet are never shown as nothing.
  page = await open(answer([row('container', 'trial', null), LIST[2]], { measured: null, measuring: true }));
  assert.match(page.rows()[1], /재는 중$/);
  assert.deepEqual(page.get('disk-parts').children.map(tr => tr.children[2].textContent), ['100 GB', '재는 중', '재는 중', '2 GB', '재는 중']);
  const freed = () => [page.get('picked').children[0].textContent, JSON.parse(page.form.dataset.facts).at(-1)[1]];
  page.pick('key-trial');
  assert.deepEqual(freed(), ['선택 1개', '재는 중']);
  page.pick('key-tool:2');
  assert.deepEqual(freed(), ['선택 2개, 30 GB 이상', '30 GB 이상']);
  page.pick('key-trial');
  assert.deepEqual(freed(), ['선택 1개, 약 30 GB', '약 30 GB']);
  // Less than the smallest amount that is written is no estimate.
  page = await open(answer([row('container', 'small', 2e6), row('network', 'n1', 0, { at: null }), row('container', 'new', null)]));
  page.pick('key-small');
  assert.deepEqual(freed(), ['선택 1개, 0.1 GB 미만', '0.1 GB 미만']);
  page.pick('key-new');
  assert.deepEqual(freed(), ['선택 2개', '재지 못함']);
  for (const key of ['key-small', 'key-new', 'key-n1']) page.pick(key);
  assert.deepEqual(freed(), ['선택 1개', '0 GB']);

  // In English no Korean is left but the names that people gave.
  page = await open(answer(LIST), true);
  for (const button of page.sides) {
    button.on.click();
    assert.doesNotMatch(page.rows().join(' ').replace('영상처리 연구실', ''), /[가-힣]/);
  }
  console.log('Disk cleanup: what is listed, chosen, sent and followed, sizes that are not known, lost answers, English: passed');
})().catch(error => { console.error(error); process.exit(1); });
