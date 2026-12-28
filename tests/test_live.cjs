// Runs the script behind the moving lines of 현황 with a clock and answers of its own.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const read = file => fs.readFileSync(path.join(__dirname, '../app/static', file), 'utf8');
class Element {
  constructor(tag) { Object.assign(this, { tagName: tag.toUpperCase(), children: [], style: { setProperty() {} }, on: {}, isConnected: true, offsetWidth: 80, offsetHeight: 40 }); }
  append(...items) { this.children.push(...items); }
  setAttribute(name, value) { this[name] = value; }
  addEventListener(name, run) { this.on[name] = run; }
  closest() { return null; }
  matches(list) { return list.split(', ').some(one => one === '.' + this.className || one === this.tagName.toLowerCase()); }
  getBoundingClientRect() { return { left: 0, right: 400, top: 0, bottom: 24, width: 400, height: 24 }; }
}
// NOW is the time of the first answer of the server. Records are one minute apart and end 30 seconds before it.
const NOW = 1_000_000_000;
const record = (count, value, every = 60) => {
  const ts = Array.from({ length: count }, (_, i) => NOW - 30 - every * (count - 1 - i));
  return { ts, 'gpu-0': ts.map(value), 'gpu-1': ts.map(() => null), 'cpu-lab': ts.map(value) };
};

function open() {
  const body = new Element('body'), clock = { ms: 0 }, answer = { lines: record(61, () => 50), unmounted: ['lab'] }, asked = [];
  const context = {
    URLSearchParams, AbortSignal, innerWidth: 1000, innerHeight: 800, performance: { now: () => clock.ms },
    document: { body, documentElement: { lang: 'ko' }, createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag), addEventListener() {} },
    window: { addEventListener() {} },
    fetch: async url => { asked.push(url); if (answer.down) throw Error('cut'); return { ok: true, json: async () => answer }; },
  };
  for (const file of ['units.js', 'visual-metrics.js', 'live.js']) vm.runInNewContext(read(file), context);
  const live = context.window.OrviaLive, tip = body.children.find(e => e.className === 'chart-value');
  // An answer of the server `seconds` after the first one. The processors of the server are busy for `busy` percent.
  let counted = 0, idle = 0;
  const status = (seconds, util, busy = 20) => {
    counted += 1000; idle += 1000 - 10 * busy; clock.ms = seconds * 1000;
    live.take({ ts: NOW + seconds, memory_used_gib: 100, cpu_ticks: { total: counted, idle }, gpus: [{ index: 0, util, used: 2048 }, { index: 1, util: null, used: 0 }] });
  };
  const drawn = (key, name, options) => {
    const [area, line, dot, guide] = live.line(key, name, options).children.slice(2);
    const pieces = line.d.split('M').filter(Boolean).map(piece => piece.split('L').map(p => p.split(' ').map(parseFloat)));
    return { pieces, dot: dot.d, guide };
  };
  return { live, clock, answer, asked, tip, status, drawn };
}

(async () => {
  let page = open(), { live } = page;
  page.status(0, 10);
  // One answer alone does not say how busy the processors were, nor does an unmeasured GPU count as idle.
  assert.deepEqual([live.value('gpu-0'), live.value('held-0'), live.value('gpu-1'), live.value('gpu'), live.value('cpu')], [10, 2, null, 10, null]);
  page.status(5, 80, 35);
  assert.equal(Math.round(live.value('cpu')), 35);
  // The same answer twice, as when several people look at the page, changes nothing.
  live.take({ ts: NOW + 5, memory_used_gib: 0, cpu_ticks: { total: 0, idle: 0 }, gpus: [] });
  assert.equal(live.value('gpu-0'), 80);

  await live.load();
  assert.deepEqual(page.asked, ['/api/telemetry/live?hours=1']);
  assert.deepEqual([...live.state.unmounted], ['lab']);
  // The hour of records comes in from the left edge and goes on to the newest answer, where the dot stands.
  let { pieces, dot } = page.drawn('a', 'gpu-0');
  assert.equal(pieces.length, 1);
  assert.deepEqual([pieces[0][0], pieces[0].at(-1), dot], [[0, 50], [400, 20], 'M400.0 20.0h0']);
  // What only the records know counts as now while it is young.
  assert.equal(live.value('cpu-lab'), 50);
  assert.equal(live.value('gpu-1'), null);
  assert.deepEqual([page.drawn('b', 'gpu-1').pieces.length, page.drawn('b', 'gpu-1').dot], [0, '']);

  // No new answer: the line stays behind, the dot goes, and after three minutes old records are no longer "now".
  page.clock.ms = 100_000;
  ({ pieces, dot } = page.drawn('a', 'gpu-0'));
  assert.ok(pieces[0].at(-1)[0] < 390);
  assert.equal(dot, '');
  page.clock.ms = 200_000;
  assert.equal(live.value('cpu-lab'), null);

  // Minutes that were not measured are left empty.
  page = open(); ({ live } = page);
  page.answer.lines = record(61, (_, i) => (i > 20 && i < 30 ? null : 50));
  page.status(0, 50);
  await live.load();
  assert.equal(page.drawn('a', 'gpu-0').pieces.length, 2);

  // Records five minutes apart (기록 설정) are a line without holes, and the newest counts as "now" for longer.
  for (const [every, late] of [[300, 800_000], [60, 100_000]]) {
    page = open(); ({ live } = page);
    page.answer = Object.assign(page.answer, { interval: every, lines: record(3600 / every + 1, () => 50, every) });
    page.status(0, 50);
    await live.load();
    ({ pieces } = page.drawn('b', 'cpu-lab'));
    assert.deepEqual([pieces.length, pieces[0].length], [1, 3600 / every + 2]); // the records and now
    page.clock.ms = late;
    assert.equal(live.value('cpu-lab'), 50);
    page.clock.ms = late + 100_000;
    assert.equal(live.value('cpu-lab'), null);
  }

  // Ten minutes: the page's own answers where there are some, the records before them and in between.
  page = open(); ({ live } = page);
  live.minutes = 10;
  page.status(-600, 0); page.status(-595, 0); page.status(0, 100); page.status(5, 100);
  await live.load();
  pieces = page.drawn('a', 'gpu-0').pieces;
  assert.equal(pieces.length, 1);
  assert.deepEqual([0, 1, 2, -2, -1].map(i => pieces[0].at(i)[1]), [100, 100, 50, 0, 0]);
  assert.ok(pieces[0].length > 10);

  // Six hours are drawn as averages of five minutes, but the highest value is that of a minute.
  page = open(); ({ live } = page);
  live.minutes = 360;
  page.answer.lines = record(361, (_, i) => (i === 180 ? 100 : 0));
  page.status(0, 0);
  await live.load();
  assert.equal(page.asked.at(-1), '/api/telemetry/live?hours=6');
  pieces = page.drawn('a', 'gpu-0').pieces;
  assert.ok(pieces[0].length > 70 && pieces[0].length < 76);
  assert.equal(Math.min(...pieces[0].map(p => p[1])), 80);
  assert.equal(live.peak('gpu-0'), 100);

  // One pointer: every line marks the moment, and the words are those of the row the pointer is on.
  page = open(); ({ live } = page);
  page.answer.lines = record(61, (_, i) => i);
  page.status(0, 77);
  await live.load();
  const row = new Element('button'), first = page.drawn('a', 'gpu-0'), other = page.drawn('b', 'cpu-lab');
  live.follow(row, 'a', at => 'GPU ' + at('gpu-0') + ', ' + at('cpu-lab'));
  assert.equal(row.on.click, undefined);
  row.on.pointermove({ clientX: 200, clientY: 10 });
  assert.match(page.tip.textContent, /\d\d:\d\d\nGPU 30, 30$/);
  assert.deepEqual([page.tip.hidden, first.guide.visibility, other.guide.visibility], [false, 'visible', 'visible']);
  // Drawing the page anew is not the pointer leaving; leaving is.
  live.keep(() => row.on.pointerleave());
  assert.equal(page.tip.hidden, false);
  row.on.pointerleave();
  assert.deepEqual([page.tip.hidden, other.guide.visibility], [true, 'hidden']);
  // The arrow keys start at the newest value, and Escape takes the words away without closing anything else.
  const press = key => { const event = { key, preventDefault() { this.kept = true; }, stopPropagation() { this.kept = true; } }; row.on.keydown(event); return event.kept; };
  assert.equal(press('Escape'), undefined);
  assert.ok(press('ArrowLeft'));
  assert.match(page.tip.textContent, /GPU 77, 60$/);
  press('ArrowLeft'); press('ArrowLeft');
  assert.match(page.tip.textContent, /GPU 59, 59$/);
  press('Home'); press('ArrowLeft');
  assert.match(page.tip.textContent, /GPU 1, 1$/);
  assert.ok(press('Escape'));
  assert.equal(page.tip.hidden, true);
  // A window that opens over the lines takes the words away.
  row.on.pointermove({ clientX: 200, clientY: 10 });
  assert.equal(page.tip.hidden, false);
  live.leave();
  assert.deepEqual([page.tip.hidden, first.guide.visibility], [true, 'hidden']);
  // Where pressing leads somewhere it does only that; on anything else a finger asks for the values.
  const asks = (tag, className) => { const host = Object.assign(new Element(tag), { className }); live.follow(host, 'a', () => ''); return Boolean(host.on.click); };
  assert.deepEqual([asks('button'), asks('a'), asks('tr', 'row-link'), asks('div'), asks('svg')], [false, false, false, true, true]);

  // Records that cannot be read: what was read before stays, and nothing is missing while the page's own answers go on.
  page.answer.down = true;
  await live.load();
  assert.equal(live.state.failed, false);
  assert.equal(page.drawn('a', 'gpu-0').pieces[0].length, 62);
  page.clock.ms = 900_000;
  assert.equal(live.silence(), 900);
  await live.load();
  assert.equal(live.state.failed, true);
  page = open(); ({ live } = page);
  page.answer.down = true;
  page.status(0, 50);
  await live.load();
  assert.deepEqual([live.state.failed, live.value('gpu-0'), page.drawn('a', 'gpu-0').pieces.length], [true, 50, 1]);
  console.log('Live lines: first answer, records, newest value, silence, gaps, ten minutes, six hours, one pointer, keys, pressing, failed reading passed');
})().catch(e => { console.error(e); process.exitCode = 1; });
