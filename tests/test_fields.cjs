// The two dates of a period, and the field that loads the page anew, as static/console.js handles them.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');

const heard = {}, stored = new Map(), focused = [];
const document = {
  activeElement: null, body: { classList: { contains: () => true } }, documentElement: { dataset: {} },
  querySelector: s => s.startsWith('main [name=') ? { focus: () => focused.push(s) } : null, querySelectorAll: () => [], getElementById: () => null, addEventListener() {},
};
const context = {
  document, setInterval() {}, setTimeout() {}, clearTimeout() {}, CSS: { escape: s => s }, location: { pathname: '/records' },
  window: { addEventListener: (name, run) => { heard[name] = run; }, dispatchEvent() {} },
  sessionStorage: { getItem: k => stored.get(k) ?? null, setItem: (k, v) => stored.set(k, v), removeItem: k => stored.delete(k) },
};
const run = () => vm.runInNewContext(fs.readFileSync(path.join(__dirname, '../app/static/console.js'), 'utf8'), { ...context });
run();

class Field {
  constructor(name, value) { Object.assign(this, { name, value, on: {}, told: 0, possible: true }); }
  addEventListener(name, run) { this.on[name] = run; }
  reportValidity() { this.told += !this.possible; return this.possible; }
  press(key, more) { this.on.keydown({ key, preventDefault() {}, ...more }); }
  type(...values) { for (const value of values) { this.press('1'); this.value = value; this.on.change(); } }
  pick(value) { this.on.pointerdown(); this.value = value; this.on.change(); }
  leave(to = null, active = to) { document.activeElement = active; this.on.focusout({ relatedTarget: to }); }
}
const open = (first = '2026-12-01', last = '2026-12-28') => {
  const start = new Field('start', first), end = new Field('end', last), asked = [];
  context.window.orviaDates(start, end, field => asked.push([start.value, end.value, field.name].join(' ')));
  return { start, end, asked };
};

// A day that is picked counts at once, also when the keyboard opened the calendar.
let { start, end, asked } = open();
start.pick('2026-12-10');
assert.deepEqual(asked, ['2026-12-10 2026-12-28 start']);
end.press(' '); end.value = '2026-12-20'; end.on.change();
assert.equal(asked[1], '2026-12-10 2026-12-20 end');

// While one is typed every key makes another date: 0002-12-05, 0020-12-05 and so on. It counts with Enter, once.
({ start, end, asked } = open());
start.type('0002-12-05', '0020-12-05', '0202-12-05', '2026-12-05');
assert.deepEqual(asked, []);
start.press('Enter'); start.press('Enter'); start.leave({ name: 'lab' });
assert.deepEqual(asked, ['2026-12-05 2026-12-28 start']);
// Or once both boxes are left. Going from one to the other, or to another program, leaves nothing.
start.type('2026-12-06'); start.leave(end);
end.type('2026-12-07'); end.leave(null, end);
assert.equal(asked.length, 1);
end.leave({ name: 'lab' });
assert.equal(asked[1], '2026-12-06 2026-12-07 lab');
end.leave({ name: 'lab' });
assert.equal(asked.length, 2);

// The first day never comes after the last one: the box that was not touched moves along.
({ start, end, asked } = open('2026-11-01', '2026-11-05'));
start.pick('2026-12-10');
assert.equal(asked[0], '2026-12-10 2026-12-10 start');
end.pick('2026-12-02');
assert.equal(asked[1], '2026-12-02 2026-12-02 end');

// A day that cannot be is told once and asks for nothing. It does not hold the keyboard.
({ start, end, asked } = open());
start.possible = false;
start.type('0202-12-05'); start.leave({ name: 'lab' }, { name: 'lab' }); start.leave({ name: 'lab' });
assert.deepEqual([start.told, asked.length], [1, 0]);
start.possible = true;
start.type(''); start.press('Enter');
assert.equal(asked.length, 0);

// A page that is loaded anew gives the keyboard back to the field that asked for it, but only where keys were used.
context.window.orviaKeepField({ name: 'lab' });
assert.equal(stored.size, 0);
heard.keydown(); context.window.orviaKeepField({ name: 'lab' });
run();
assert.deepEqual([focused, stored.size], [['main [name="lab"]'], 0]);
heard.keydown(); heard.pointerdown(); context.window.orviaKeepField({ name: 'lab' });
run();
assert.equal(focused.length, 1);
console.log('Fields: dates picked, typed, left, turned round and impossible, and the keyboard after a page was loaded anew: passed');
