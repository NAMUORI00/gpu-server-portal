// Runs the script of 기록 > 기록 설정 with the bar and the window it works with: what is said, asked and sent.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const read = file => fs.readFileSync(path.join(__dirname, '../app', file), 'utf8');

class Element {
  constructor(tag = 'div', more = {}) {
    const names = new Set();
    Object.assign(this, { tagName: tag.toUpperCase(), children: [], own: '', className: '', dataset: {}, on: {}, elements: {}, disabled: false, classList: { toggle: (name, on) => (on ? names.add(name) : names.delete(name)), contains: name => names.has(name) } }, more);
  }
  set textContent(text) { this.own = String(text); this.children = []; }
  get textContent() { return this.own + this.children.map(c => (typeof c === 'string' ? c : c.textContent)).join(''); }
  append(...items) { this.children.push(...items); for (const item of items) if (item instanceof Element) item.parentElement = this; }
  replaceChildren(...items) { this.children = []; this.own = ''; this.append(...items); }
  setAttribute(name, value) { this[name] = value; }
  getAttribute(name) { return this[name] ?? null; }
  addEventListener(name, run) { (this.on[name] ||= []).push(run); }
  fire(name, event = {}) { for (const run of this.on[name] || []) run({ target: this, currentTarget: this, preventDefault() { this.kept = true; }, ...event }); }
  all() { return this.children.flatMap(c => (c instanceof Element ? [c, ...c.all()] : [])); }
  getBoundingClientRect() { return { top: this.y || 0, bottom: (this.y || 0) + 32 }; } focus() {} showModal() { this.open = true; } close() { this.open = false; this.fire('close'); } remove() {}
}

const NAMES = { interval: '측정 간격', disk: '디스크 사용량', cpu: '서버 CPU 사용률', raw_days: '상세 기록', archive_days: '요약 기록', event_days: '서버 알림' };
// What the page offers: three choices or fewer stand side by side, more are a list.
const OFFERED = { interval: [['60', '1분'], ['120', '2분'], ['300', '5분']], disk: [['80', '80% 이상'], ['85', '85% 이상'], ['90', '90% 이상'], ['95', '95% 이상']], cpu: [['80', '80% 이상'], ['85', '85% 이상'], ['90', '90% 이상'], ['95', '95% 이상']], raw_days: [['1', '1일'], ['3', '3일'], ['7', '7일']], archive_days: [['30', '30일'], ['60', '60일'], ['90', '90일'], ['180', '180일']], event_days: [['30', '30일'], ['60', '60일'], ['90', '90일'], ['180', '180일']] };

function open({ sample = 60000, quarter = 40000, english = false } = {}) {
  const set = { interval: '60', disk: '85', cpu: '85', raw_days: '3', archive_days: '90', event_days: '90' }, rooms = { 'raw-room': new Element('p'), 'archive-room': new Element('p') };
  const words = english ? JSON.parse(read('locales/en.json')) : {}, body = new Element('body'), sent = [];
  const say = text => words[text] || text;
  const controls = Object.entries(OFFERED).map(([key, offered]) => {
    const group = offered.length <= 3, control = new Element(group ? 'div' : 'select', { 'aria-label': say(NAMES[key]) });
    // The values come from the server with their words in the language of the reader.
    const written = text => (english ? text.replace('분', ' min').replace('일', ' days').replace(' 이상', ' or higher') : text);
    const choices = offered.map(([value, text]) => (group ? new Element('input', { name: key, value, checked: value === set[key], defaultChecked: value === set[key], parentElement: { textContent: written(text) } }) : { value, text: written(text), selected: value === set[key], defaultSelected: value === set[key] }));
    if (group) control.querySelectorAll = () => choices;
    else Object.assign(control, { name: key, options: choices });
    return { key, group, control, choices };
  });
  const bar = new Element('div', { y: 1000 }), [text, undo, save] = [new Element('p'), new Element('button', { disabled: true }), new Element('button', { disabled: true })];
  bar.append(text, undo, save);
  const form = new Element('form', { dataset: { review: 'none', submitLabel: '설정 저장', sample: String(sample), quarter: String(quarter) }, action: '/records/settings' });
  form.querySelector = what => (what === '.apply-bar' ? bar : null);
  form.querySelectorAll = what => (what === 'select, .switch' ? controls.map(one => one.control) : []);
  form.reset = () => { for (const { group, choices } of controls) for (const choice of choices) choice[group ? 'checked' : 'selected'] = choice[group ? 'defaultChecked' : 'defaultSelected']; };
  class FormData {
    constructor() {
      this.fields = new Map([['csrf', 'x'], ['action', 'telemetry_retention'], ...controls.map(({ key, group, choices }) => [key, choices.find(choice => choice[group ? 'checked' : 'selected']).value])]);
      form.fire('formdata', { formData: this });
    }
    delete(name) { this.fields.delete(name); }
    get(name) { return this.fields.get(name) ?? null; }
    getAll(name) { return this.fields.has(name) ? [this.fields.get(name)] : []; }
  }
  // As a browser does it: whoever listens may stop it, and what goes then is what the form holds.
  form.requestSubmit = () => { let stopped = false; form.fire('submit', { preventDefault: () => (stopped = true) }); if (!stopped) sent.push(Object.fromEntries(new FormData().fields)); };
  const scrolled = [], context = {
    FormData, WeakSet, scrollBy: (x, y) => scrolled.push(y), tr: say, location: { search: '' }, URLSearchParams,
    document: { body, documentElement: { lang: english ? 'en' : 'ko' }, getElementById: id => (id === 'record-settings' ? form : rooms[id]), createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag), querySelector: () => null, querySelectorAll: () => [form] },
    window: {},
  };
  context.window.window = context.window;
  for (const file of ['units.js', 'lab-configuration.js', 'record-settings.js', 'review.js']) {
    vm.runInNewContext(read('static/' + file), context);
    Object.assign(context, { OrviaUnits: context.window.OrviaUnits });
  }
  const choose = (key, value) => {
    const { group, choices, control } = controls.find(one => one.key === key);
    for (const choice of choices) choice[group ? 'checked' : 'selected'] = choice.value === value;
    form.fire('change', { target: control });
  };
  const said = () => [text.children.map(line => line.textContent), undo.disabled, save.disabled], room = () => Object.values(rooms).map(node => node.textContent);
  // Where the setting that is changed next lies in the window, and where the bar begins then.
  const lie = (key, y, edge) => { controls.find(one => one.key === key).control.y = y; bar.y = edge; };
  return { form, choose, said, room, undo, sent, scrolled, lie, window: () => body.children.at(-1), press: () => form.requestSubmit() };
}

// Nothing changed: nothing is said, and the buttons are off. The room is worked out from what the newest records take.
let page = open();
assert.deepEqual(page.said(), [[], true, true]);
assert.deepEqual(page.room(), ['1분 간격, 약 0.3 GB', '15분 간격, 약 0.4 GB']);

// A change is said as it was and as it will be, and goes back as a whole.
page.choose('interval', '300');
page.choose('archive_days', '180');
assert.deepEqual(page.said(), [['측정 간격 1분 → 5분', '요약 기록 90일 → 180일'], false, false]);
assert.deepEqual(page.room(), ['5분 간격, 약 0.1 GB', '15분 간격, 약 0.7 GB']);
page.undo.fire('click');
assert.deepEqual([...page.said(), ...page.room()], [[], true, true, '1분 간격, 약 0.3 GB', '15분 간격, 약 0.4 GB']);

// The bar grows with every change. It must not come to lie over what was just changed, and nothing moves while it does not.
page.lie('disk', 600, 700);
page.choose('disk', '90');
assert.deepEqual(page.scrolled, []);
page.lie('cpu', 660, 670);
page.choose('cpu', '90');
assert.deepEqual(page.scrolled, [38]);
page.lie('disk', 660, 670);
page.undo.fire('click');
assert.deepEqual(page.scrolled, [38]);

// Nothing is lost by it: no window, and only what was changed is sent.
page.choose('disk', '90');
page.choose('raw_days', '7');
page.press();
assert.equal(page.window(), undefined);
assert.deepEqual(page.sent, [{ csrf: 'x', action: 'telemetry_retention', disk: '90', raw_days: '7' }]);

// A shorter period deletes records. The window says all that changes and what goes, and nothing is sent before its button.
page = open();
page.choose('interval', '120');
page.choose('raw_days', '1');
page.press();
const [title, facts, effects, buttons] = page.window().children;
assert.equal(title.textContent, '설정 저장');
assert.deepEqual(facts.children.map(row => row.children.map(cell => cell.textContent)), [['측정 간격', '1분 → 2분'], ['상세 기록', '3일 → 1일']]);
assert.match(effects.textContent, /새 보관 기간보다 오래된 기록을 영구 삭제합니다\./);
assert.deepEqual([buttons.children[1].className, page.sent.length], ['danger', 0]);
buttons.children[1].fire('click');
assert.deepEqual(page.sent, [{ csrf: 'x', action: 'telemetry_retention', interval: '120', raw_days: '1' }]);
// A field that has the name of a limit of a lab is none here: the window says what the page says, and nothing else.
page.choose('interval', '60');
page.choose('cpu', '90');
page.press();
assert.deepEqual(page.window().children[1].children.map(row => row.children.map(cell => cell.textContent)), [['서버 CPU 사용률', '85% 이상 → 90% 이상'], ['상세 기록', '3일 → 1일']]);
// Back at the period of before there is nothing to ask any more.
page.choose('raw_days', '3');
assert.equal(page.form.dataset.review, 'none');

// Before the first record nobody knows how much room they take.
assert.deepEqual(open({ sample: 0, quarter: 0 }).room(), ['1분 간격', '15분 간격']);

// Little room is said without "about".
page = open({ sample: 40000, english: true });
page.choose('interval', '300');
page.choose('event_days', '30');
page.press();
assert.deepEqual([page.room()[0], page.said()[0][0]], ['Every 5 min, under 0.1 GB', 'Measurement interval 1 min → 5 min']);
assert.doesNotMatch([page.window(), ...page.said()[0]].map(part => part.textContent || part).join(), /[가-힣]/);
console.log('History settings: room, changes said and taken back, nothing behind the bar, only changes sent, the window before records go, no records yet, English: passed');
