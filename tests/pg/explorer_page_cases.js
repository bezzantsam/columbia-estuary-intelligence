/* The explorer page's own script, run whole under node against an API that these cases control.
   Called by test_explorer_page_script.py: "node explorer_page_cases.js" lists the cases, and
   "node explorer_page_cases.js <case>" runs one, with {script, tree} on stdin.
   test_scene_review.py adds a scene as the real API answered it, {script, tree, scene}, to the "scene" command, which
   prints what the page shows of it.

   There is no browser here. The first part is the small piece of one that the page uses; the second is a made-up
   API (every name and number in it is invented) whose answers can be held back or made to fail; then the cases.
   They look at what the page shows and asks, not at its functions, so they still hold when the code is rearranged. */
'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');

/* ---------- the piece of a browser ---------- */

let scrolled = 0;                                                    // how often the page moved something into view
let focused = null;                                                  // what has the keyboard

class Node {
  constructor() { this.childNodes = []; this.parentNode = null; }
  remove() { if (this.parentNode) this.parentNode.childNodes = this.parentNode.childNodes.filter(c => c !== this); this.parentNode = null; }
  append(...nodes) {
    for (const n of nodes) { const node = n instanceof Node ? n : new Text(String(n)); node.remove(); node.parentNode = this; this.childNodes.push(node); }
  }
  replaceChildren(...nodes) { for (const c of [...this.childNodes]) c.remove(); this.append(...nodes); }
  get textContent() { return this.childNodes.map(c => c.textContent).join(''); }
  set textContent(text) { this.replaceChildren(...(text === '' ? [] : [String(text)])); }
}
class Text extends Node {
  constructor(text) { super(); this.text = text; }
  get textContent() { return this.text; }
}
class Element extends Node {
  constructor(tag) {
    super();
    Object.assign(this, { tag, attrs: {}, listeners: {}, style: {}, dirty: undefined, checked: false, clientWidth: 900, offsetWidth: 100 });
    const names = () => (this.attrs.class || '').split(' ').filter(Boolean);
    this.classList = { contains: n => names().includes(n), add: n => { if (!names().includes(n)) this.attrs.class = [...names(), n].join(' '); },
      remove: n => { this.attrs.class = names().filter(m => m !== n).join(' '); } };
  }
  setAttribute(k, v) { this.attrs[k] = String(v); }
  getAttribute(k) { return this.attrs[k] ?? null; }
  removeAttribute(k) { delete this.attrs[k]; }
  get children() { return this.childNodes.filter(c => c instanceof Element); }
  get all() { return this.children.flatMap(c => [c, ...c.all]); }
  get options() { return this.all.filter(e => e.tag === 'option'); }
  get selectedOptions() { return [this.options.find(o => o.value === this.dirty) || this.options[0]].filter(Boolean); }
  get value() {
    if (this.tag === 'select') return this.selectedOptions[0]?.value ?? '';
    return this.dirty ?? this.attrs.value ?? (this.tag === 'option' ? this.textContent : '');
  }
  set value(v) { this.dirty = String(v); }
  addEventListener(type, f) { (this.listeners[type] ||= []).push(f); }
  fire(type, event = {}) {                                          // the event goes up through the parents, as in a browser
    for (let e = this; e; e = e.parentNode) for (const f of e.listeners?.[type] || []) f({ target: this, preventDefault() {}, ...event });
  }
  click() {
    for (let e = this; e; e = e.parentNode) if (e.inert) return;
    if (!this.disabled) this.fire('click');
  }
  closest(tag) { for (let e = this; e; e = e.parentNode) if (e.tag === tag) return e; return null; }
  querySelectorAll(tag) { return this.all.filter(e => e.tag === tag); }
  querySelector(tag) { return this.all.find(e => e.tag === tag) || null; }
  getBoundingClientRect() { return { left: 0, top: 0 }; }
  reportValidity() { return true; }
  scrollIntoView() { scrolled += 1; }
  focus() { focused = this; }
}
for (const [name, attr] of [['id', 'id'], ['className', 'class'], ['name', 'name']])
  Object.defineProperty(Element.prototype, name, { get() { return this.attrs[attr] || ''; }, set(v) { this.attrs[attr] = String(v); } });
for (const name of ['hidden', 'disabled', 'inert'])
  Object.defineProperty(Element.prototype, name, { get() { return name in this.attrs; }, set(v) { if (v) this.attrs[name] = ''; else delete this.attrs[name]; } });

const build = ([tag, attrs, children]) => {
  const e = new Element(tag);
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v ?? '');
  e.append(...children.map(c => typeof c === 'string' ? c : build(c)));
  return e;
};

/* ---------- the made-up API ---------- */

/* `n` readings six minutes apart; `each` changes the ones a case is about. */
const rows = (n, each) => Array.from({ length: n }, (_, i) => ({ timestamp_utc: new Date(Date.UTC(2030, 0, 1) + i * 360000).toISOString().replace('.000', ''),
  time_basis: 'instant_utc', value: 1 + i % 3, unit: 'm', original_value: '1', original_unit: 'm', aggregation: 'instantaneous', vertical_datum: null,
  depth_m: null, quality_flag: null, qualifier: null, screen_flag: 'pass', data_origin: 'real', run_id: 'run-1', raw_sha256: 'c'.repeat(64),
  ingested_at_utc: '2030-02-02T12:00:05Z', ...each?.(i) }));
const store = {
  sources: { tides: ['T1', 'T2'], sensors: ['S1', 'S2'], cmop_saturn: ['C1'] },
  series: { T1: ['tides', 'water_level', 't1_level'], T2: ['tides', 'water_level', 't2_level'], S1: ['sensors', 'salinity', 's1_salt'],
    S2: ['sensors', 'salinity', 's2_salt'], C1: ['cmop_saturn', 'salinity', 'c1_salt'] },
  rows: Object.fromEntries(['T1', 'T2', 'S1', 'S2', 'C1'].map(station => [station, rows(10)])),
  scenes: ['ONE', 'TWO'].map((id, i) => ({ provider: 'made-up', provider_scene_id: id, acquired_utc: `2030-0${i + 1}-01T19:00:00Z`, season: 'winter',
    data_origin: 'real', failed_checks: [], checks_recorded: 1, usable_by_automated_criteria: true, tide_changes: [],
    manual_review_status: 'pending', manual_review_note: 'pending: a made-up text of the record', manual_reviewed_at_utc: null,
    conditions: [{ variable: 'discharge_tidally_filtered', matched: true, value: 1000 * (i + 1), unit: 'm3/s', station_id: 'FLOW', source_id: 'sensors',
      offset_minutes: 1, matched_timestamp_utc: `2030-0${i + 1}-01T19:01:00Z` }] })),
  tows: [2030, 2031].flatMap(year => Array.from({ length: year - 2028 }, (_, i) => ({ trawl_id: `${year}-${i}`, tow_date: `${year}-05-0${i + 1}`,
    catch_status: 'zero_inferred', crab_count_filled: 0, crab_weight_kg_filled: 0, crab_cpue_kg_per_ha_filled: 0, depth_m: 50, performance: 'made up',
    data_origin: 'real' }))),
  runs: [{ run_id: 'run-1', source_id: 'tides', mode: 'update', status: 'succeeded', started_at_utc: '2030-02-02T12:00:00Z', finished_at_utc: '2030-02-02T12:01:00Z' }],
  /* Newest first, as the API gives them. */
  files: [{ sha256: 'c'.repeat(64), source_id: 'tides', dataset: 't1_level', request_url: 'https://made.up/data', request_params: { station: 'T1', days: 2 }, http_status: 200,
    retrieved_at_utc: '2030-02-02T12:00:04Z', bytes: 1234, observations: 10, run_id: 'run-1' }],
};
function answer(url) {
  const { pathname, searchParams: q } = new URL(url, 'http://made.up'), path = decodeURIComponent(pathname);
  const paged = (items, more) => {
    const offset = +(q.get('offset') || 0), limit = +(q.get('limit') || 200);
    return { total: items.length, limit, offset, items: items.slice(offset, offset + limit), ...more };
  };
  const station = q.get('station_id'), [source_id, variable, dataset] = store.series[station] || [];
  if (path === '/health') return { status: 'ok', database: { migrations_applied: 9 } };
  if (path === '/variables') return { total: 77, items: [] };
  if (path === '/sources') return { items: Object.entries(store.sources).map(([source, stations]) => ({ source_id: source, title: `Made-up ${source}`,
    stations: stations.length, observations: 1234, newest_reading_utc: null, data_origin: 'real' })) };
  if (path === '/stations') return paged((store.sources[q.get('source_id')] || Object.keys(store.series)).map(id => ({ station_id: id, name: 'Name of ' + id })));
  if (path === '/series') {
    const all = store.rows[station];
    return { items: [{ source_id, dataset, variable, unit: 'm', aggregation: all[0].aggregation, time_basis: 'instant_utc', depth_m: null, observations: all.length,
      first_timestamp_utc: all[0].timestamp_utc, last_timestamp_utc: all.at(-1).timestamp_utc, data_origin: 'real' }] };
  }
  if (path === '/observations') {
    const start = q.get('start') + 'T00:00:00Z', end = q.get('end') + 'T23:59:59Z';
    return paged(store.rows[station].filter(r => q.get('dataset') === dataset && q.get('source_id') === source_id && r.timestamp_utc >= start && r.timestamp_utc <= end)
      .map(r => ({ ...r, dataset, source_id })), { station_id: station, variable, unit: 'm', start, end });
  }
  if (path === '/dungeness-tows') {
    const tows = store.tows.filter(t => t.tow_date.startsWith(q.get('year') || ''));
    return paged(tows, { tows_by_catch_status: { zero_inferred: tows.length } });
  }
  if (path === '/runs') return paged(store.runs.filter(r => r.run_id === q.get('run_id')));
  if (path === '/raw-files') return paged(store.files.filter(f => f.sha256 === q.get('sha256')));
  if (path === '/scenes') return paged(store.scenes.filter(s => !q.get('manual_review_status') || s.manual_review_status === q.get('manual_review_status')));
  const scene = store.scenes.find(s => path === `/scenes/${s.provider}/${s.provider_scene_id}`);
  return { ...scene, provenance: { record_sha256: 'a'.repeat(64) }, scientific_caveat: `Caveat of ${scene.provider_scene_id}`, attribution: '', features: { values: {} },
    clear_water_fraction: { value: 0.7 }, usability_thresholds: { min_clear_water_fraction: { value: 0.05 } },
    checks: [{ check_name: 'clear_water_fraction_at_least_minimum', passed: true }], ...scene.detail };
}

const asked = [], held = [];
let hold = () => false, fail = () => 0;                              // which requests wait for release(), and which fail with what status
let instead = url => url;                                            // answer another request than the one that was made
function fetch(url) {
  asked.push(url);
  const status = fail(url), body = status ? { error: { code: 'made_up', message: 'made up' } } : answer(instead(url));
  const response = { ok: !status, status: status || 200, json: async () => body };
  return hold(url) ? new Promise(resolve => held.push(() => resolve(response))) : Promise.resolve(response);
}
const settle = () => new Promise(resolve => setTimeout(resolve, 15));        // every answer that is not held has been used by then
const release = () => { hold = () => false; for (const go of held.splice(0)) go(); return settle(); };

/* ---------- the page ---------- */

let body, saved;                                                              // the page, and the text of the last CSV
const location = { hash: '' }, onWindow = {};
const byId = id => body.all.find(e => e.id === id);
Object.assign(globalThis, { Node, location, fetch,
  document: { getElementById: id => byId(id) || null, createElement: tag => new Element(tag), createElementNS: (_, tag) => new Element(tag),
    querySelectorAll: () => body.all.filter(e => e.tag === 'nav').flatMap(n => n.children) },
  getComputedStyle: () => ({ display: 'block' }),
  FormData: function (form) { return form.all.filter(e => e.name).map(e => [e.name, e.value]); },
  Blob: function (parts) { saved = parts.join(''); },
  window: { scrollTo() {}, addEventListener: (type, f) => { onWindow[type] = f; } } });
URL.createObjectURL = () => 'blob:made-up';
URL.revokeObjectURL = () => {};

const go = view => { location.hash = '#' + view; onWindow.hashchange(); return settle(); };
const choose = (id, value) => { byId(id).value = value; byId(id).fire('change'); return settle(); };
const reload = () => { byId('synthetic').checked = !byId('synthetic').checked; byId('synthetic').fire('change'); return settle(); };      // every view loads again
const text = id => byId(id).textContent;
const tableRows = id => byId(id).all.filter(e => e.tag === 'tr').slice(1);
const button = (id, label) => byId(id).all.find(e => e.tag === 'button' && e.textContent.startsWith(label));
const drawn = tag => byId('obsPlot').all.filter(e => e.tag === tag && e.attrs.visibility !== 'hidden');
const lines = () => drawn('path').filter(e => e.attrs.stroke !== 'var(--critical)').map(e => e.attrs.d);
const marks = () => drawn('path').filter(e => e.attrs.stroke === 'var(--critical)').length;
const pointAt = () => { drawn('svg')[0].fire('keydown', { key: 'ArrowLeft' }); return byId('obsPlot').all.find(e => e.attrs.class === 'tip').textContent; };

const pickScene = n => { tableRows('sceneList')[n].querySelector('button').click(); return settle(); };
/* What the page says about the review of one scene: in the list, in the detail, and the commands it offers. */
async function reviewOf(scene, review) {
  Object.assign(scene, review);
  await go('overview');
  await go('scenes');
  await reload();
  const n = store.scenes.indexOf(scene);
  await pickScene(n);
  const column = byId('sceneList').all.filter(e => e.tag === 'th').findIndex(e => e.textContent === 'Review');
  assert.ok(column >= 0, 'the list has a column "Review"');
  return { list: tableRows('sceneList')[n].children[column].textContent, detail: byId('sceneReview').textContent,
    commands: byId('sceneDetail').all.filter(e => e.tag === 'pre').map(e => e.textContent) };
}

/* Everything in the Observations view is about `station`, and about nothing else. */
function allAbout(station) {
  const [source, , dataset] = store.series[station], last = new URLSearchParams(asked.filter(u => u.startsWith('/observations')).pop().split('?')[1]);
  assert.equal(`${last.get('station_id')} ${last.get('dataset')} ${last.get('source_id')}`, `${station} ${dataset} ${source}`, 'the request');
  assert.match(text('obsReqs'), new RegExp(`station_id=${station}&`), 'the request shown');
  assert.equal(byId('oSource').value, source, 'the source chosen');
  assert.equal(byId('oStation').value, station, 'the station chosen');
  assert.deepEqual(byId('oStation').options.map(o => o.value), store.sources[source], 'the stations offered');
  assert.deepEqual(byId('oSeries').options.map(o => o.textContent), [`Depth not stated (${dataset})`], 'the depths offered');
  assert.ok(text('obsTitle').includes(`Name of ${station} (${station})`), 'the title: ' + text('obsTitle'));
  assert.equal(byId('obsResults').hidden, false, 'the results are shown');
  assert.equal(tableRows('obsTable').length, store.rows[station].length, 'the rows');
  assert.equal(text('obsState'), '', 'no message is left');
}
const FAILED = /could not complete this request/;

/* ---------- the cases ---------- */

const cases = {};
const test = (name, run) => { cases[name] = run; };

for (const late of ['/series', '/observations'])
  test(`a late ${late} answer for an earlier station changes nothing`, async () => {
    await go('observations');
    await choose('oStation', 'T2');
    hold = url => url.startsWith(late) && url.includes('station_id=T1');
    await choose('oStation', 'T1');
    assert.equal(held.length, 1);
    await choose('oStation', 'T2');
    allAbout('T2');
    await release();
    allAbout('T2');
  });

test('a late /stations answer for an earlier source changes nothing', async () => {
  await go('observations');
  hold = url => url === '/stations?source_id=sensors';
  await choose('oSource', 'sensors');
  await choose('oSource', 'cmop_saturn');
  allAbout('C1');
  await release();
  allAbout('C1');
  assert.ok(!asked.some(url => url.includes('station_id=S1')), 'nothing more is asked for the choice that was left');
});

test('a late failure for an earlier station changes nothing', async () => {
  await go('observations');
  hold = url => url === '/series?station_id=T2';
  fail = url => hold(url) ? 503 : 0;
  await choose('oStation', 'T2');
  await choose('oStation', 'T1');
  await release();
  allAbout('T1');
});

test('while a list is on its way the lists of the earlier choice are gone', async () => {
  await go('observations');
  hold = url => url.startsWith('/stations');
  await choose('oSource', 'sensors');
  for (const id of ['oStation', 'oVariable', 'oSeries']) assert.equal(`${text(id)} ${byId(id).disabled}`, ' true', id);
  for (const id of ['oStart', 'oEnd']) assert.equal(`${byId(id).value} ${byId(id).disabled}`, ' true', id);
  assert.equal(text('obsExtent'), '');
  await release();
  allAbout('S1');
  for (const id of ['oStation', 'oVariable', 'oSeries', 'oStart', 'oEnd']) assert.equal(byId(id).disabled, false, id);
});

test('the page buttons of the earlier rows do nothing while new rows are on their way', async () => {
  store.rows.T1 = rows(2500);
  await go('observations');
  await choose('oStart', '2030-01-01');
  hold = url => url.startsWith('/series');
  await choose('oStation', 'T2');
  button('obsPager', 'Next').click();
  await release();
  allAbout('T2');
});

for (const [list, field, value, station] of [['/series', 'oStation', 'T2', 'T2'], ['/stations', 'oSource', 'sensors', 'S1'], ['/sources', null, null, 'T1']])
  test(`a failed ${list} request says so, and the list is asked for again`, async () => {
    fail = url => url.startsWith(list) ? 500 : 0;
    if (field) { fail = () => 0; await go('observations'); fail = url => url.startsWith(list) ? 500 : 0; await choose(field, value); } else await go('observations');
    const failed = () => {
      assert.match(text('obsState'), FAILED);
      assert.equal(byId('obsResults').hidden, true);
      assert.equal(byId('oSeries').disabled, true);
    };
    failed();
    const before = asked.length;
    await choose('oLimit', '5000');                                         // it fails again: another choice must not hide that
    failed();
    assert.ok(asked.length > before && asked.slice(before).every(url => url.startsWith(list)), 'no rows are asked for without the list they come from');
    fail = () => 0;
    button('obsState', 'Try again').click(); await settle();
    allAbout(station);
  });

test('the title names the station of the answer', async () => {
  await go('observations');
  instead = url => url.replace('station_id=T1&', 'station_id=T2&').replace('t1_level', 't2_level');
  await choose('oLimit', '5000');
  assert.match(text('obsTitle'), /Name of T2 \(T2\)/);
});

test('an empty window names the series that was asked for', async () => {
  await go('observations');
  await choose('oStation', 'T2');
  await choose('oEnd', '2031-12-31');
  await choose('oStart', '2031-01-01');
  assert.match(text('obsTable'), /^Nothing is stored between these dates\. Stored for this series: 10 rows from 2030-01-01 to 2030-01-01\.$/);
});

test('the scene detail is the scene chosen last', async () => {
  await go('scenes');
  const pick = pickScene;
  const holdOne = () => { hold = url => url.endsWith('/ONE'); };
  holdOne();
  await pick(0);
  await pick(1);
  await release();
  assert.match(text('sceneDetail'), /^Scene of 2030-02-01.*Caveat of TWO/);
  assert.ok(!text('sceneDetail').includes('ONE'));
  holdOne();
  await pick(0);
  await choose('fSeason', 'winter');                                         // a new list drops the scene that is still on its way
  const before = scrolled;
  await release();
  assert.ok(!text('sceneDetail').includes('ONE'));
  assert.equal(scrolled, before, 'the page does not jump to a scene that was dropped');
  fail = url => url.endsWith('/TWO') ? 500 : 0;
  await pick(1);
  assert.match(text('sceneDetail'), FAILED);
});

test('the crab survey shows the year chosen last, and asks again for a failed list of years', async () => {
  await go('crab');
  hold = url => url.includes('year=2030');
  await choose('cYear', '2030');
  await choose('cYear', '2031');
  await release();
  assert.equal(tableRows('crabTable').length, 3);
  fail = url => url.includes('limit=1') ? 500 : 0;
  await reload();
  assert.match(text('crabState'), FAILED);
  assert.equal(`${text('cYear')} ${byId('cYear').disabled}`, ' true');
  fail = () => 0;
  button('crabState', 'Try again').click(); await settle();
  assert.deepEqual(byId('cYear').options.map(o => o.value), ['2031', '2030']);
  assert.equal(tableRows('crabTable').length, 3);
});

test('each part of the overview appears with its own answer', async () => {
  hold = url => url.startsWith('/sources');
  await reload();
  assert.equal(byId('overviewResults').hidden, false);
  assert.match(text('health'), /The database is up, with 9 schema migrations applied/);
  assert.match(text('counts'), /Variables77/);
  assert.match(text('counts'), /Survey tows5/);
  assert.match(text('counts'), /Observation rowsLoading/);
  assert.match(text('sources'), /Loading/);
  await release();
  assert.match(text('counts'), /Observation rows3,702/);
  assert.equal(tableRows('sources').length, 3);
});

test('a failed part of the overview says so, and the others stay', async () => {
  fail = url => url.startsWith('/sources') ? 500 : 0;
  await reload();
  assert.match(text('overviewState'), FAILED);
  assert.match(text('counts'), /Observation rowsNot available/);
  assert.match(text('counts'), /Variables77/);
  assert.match(text('sources'), /Not available/);
  fail = () => 0;
  button('overviewState', 'Try again').click(); await settle();
  assert.equal(text('overviewState'), '');
  assert.match(text('counts'), /Observation rows3,702/);
});

test('an answer from before the synthetic box was ticked is not shown', async () => {
  hold = url => url.startsWith('/sources');
  await reload();
  store.sources = { tides: ['T1', 'T2'] };
  hold = () => false;
  await reload();
  await release();
  assert.match(text('counts'), /Observation rows1,234/);
  assert.equal(tableRows('sources').length, 1);
});

test('readings the provider calls bad are marked, left out of the line, counted and kept', async () => {
  const odd = { 3: { value: 41.5, quality_flag: '5' }, 4: { value: 77.25, quality_flag: '4' }, 6: { value: 88.125, quality_flag: '5', screen_flag: 'out_of_plausible_range' } };
  store.rows.C1 = rows(10, i => ({ value: 30, quality_flag: '1', ...odd[i] }));
  await go('observations');
  await choose('oSource', 'cmop_saturn');
  assert.deepEqual(lines().join('').split('M').slice(1).map(part => part.split('L').length), [3, 1, 3], 'the line runs 0 to 2, 5, and 7 to 9');
  assert.equal(marks(), 4, 'one for each reason; the last reading has both');
  assert.match(text('obsLegend'), /Outside the plausible range.*Marked bad by the provider/);
  assert.match(text('obsNote'), /3 readings here are marked, left out of the line and kept in the table: 1 outside the plausible range, 3 that the provider's own quality flag calls bad \(flag 4 or 5\), 1 for both reasons\./);
  const table = tableRows('obsTable');
  assert.deepEqual(table.map(row => row.classList.contains('flagged')), [0, 0, 0, 1, 1, 0, 1, 0, 0, 0].map(Boolean));
  assert.match(table[3].textContent, /41\.5.*5, bad/);
  assert.ok(!table[2].textContent.includes('bad'));
  button('observations', 'Download').click();
  for (const { value, quality_flag } of Object.values(odd)) assert.match(saved, new RegExp(`,${value},.*,${quality_flag},`));
});

test('the same flag of another source is not called bad', async () => {
  store.rows.S1 = rows(10, () => ({ quality_flag: '5' }));
  await go('observations');
  await choose('oSource', 'sensors');
  assert.equal(marks(), 0);
  assert.ok(!/bad/.test(text('obsNote') + text('obsTable') + text('obsLegend')));
});

test('the line breaks at missing values, long silences and implausible readings', async () => {
  store.rows.T1 = rows(12, i => i === 2 ? { value: null, screen_flag: 'null_value' } : i === 5 ? { value: 99, screen_flag: 'out_of_plausible_range' }
    : i > 8 ? { timestamp_utc: `2030-01-01T1${i - 8}:00:00Z` } : {});
  await go('observations');
  assert.deepEqual(lines().join('').split('M').slice(1).map(part => part.split('L').length), [2, 2, 3, 1, 1, 1], '0-1, 3-4, 6-8, then three an hour apart');
  assert.equal(marks(), 1);
  assert.match(text('obsNote'), /The line breaks where a value is missing or more than 15 minutes pass without a reading\. Nothing is filled in\. 1 row here has no value\./);
  assert.equal(tableRows('obsTable').length, 12);
});

test('events are points without a line', async () => {
  store.rows.T1 = rows(9, i => ({ aggregation: ['event_max_ebb', 'event_max_flood', 'event_slack'][i % 3], value: [-2, 1, 0][i % 3] }));
  await go('observations');
  assert.deepEqual(lines(), []);
  assert.equal(drawn('circle').length, 9);
  assert.match(text('obsNote'), /Each point is one event\. No line joins them, because nothing is stored for the time between\./);
  assert.ok(!text('obsNote').includes('The line breaks'));
  assert.match(text('obsLegend'), /Event max ebb.*Event max flood.*Event slack/);
});

const pickRow = n => { tableRows('obsTable')[n].querySelector('button').click(); return settle(); };

test('a chosen row shows the run and the raw file it came from, and the requests for them', async () => {
  store.rows.T1 = rows(10, () => ({ value: 7.5, unit: 'm3/s', original_value: '265', original_unit: 'ft^3/s' }));
  await go('observations');
  assert.match(text('obsOrigin'), /^Choose a row/);
  await pickRow(3);
  const shown = text('obsOrigin');
  assert.match(shown, /^Origin of the row of 2030-01-01 00:18 UTC/);
  assert.match(shown, /265 ft\^3\/s/);                                       // as sent, beside what is stored
  assert.match(shown, /7\.5 m³\/s/);
  assert.match(shown, /run-1.*fetched the newest days.*2030-02-02 12:00.*succeeded/i);
  assert.match(shown, /https:\/\/made\.up\/data.*station = T1.*days = 2.*2030-02-02 12:00:04 UTC.*200.*c{64}/);
  assert.ok(!/null|undefined|NaN/.test(shown), shown);
  assert.match(shown, /GET \/runs\?run_id=run-1.*GET \/raw-files\?sha256=c{64}/);
  assert.deepEqual(tableRows('obsTable').map(row => row.attrs['aria-selected']), Array.from({ length: 10 }, (_, i) => String(i === 3)));
});

test('of a file that was received several times, the one before the row was stored is shown', async () => {
  const at = (time, days) => ({ ...store.files[0], retrieved_at_utc: time, request_params: { days } });
  store.files = [at('2030-02-05T00:00:00Z', 5), at('2030-02-02T12:00:05Z', 4), at('2030-02-01T00:00:00Z', 3)];
  await go('observations');
  await pickRow(0);
  assert.match(text('obsOrigin'), /days = 4/);
  assert.ok(!/days = [35]/.test(text('obsOrigin')));
  assert.match(text('obsOrigin'), /received 3 times/);
});

/* The row was stored at 12:00:05. A run stores the rows of an answer before it asks again, and a time has whole seconds. */
const receipt = (time, observations, more) => ({ ...store.files[0], retrieved_at_utc: `2030-02-${time}Z`, observations, ...more });

test('a fetch that the row cannot have come from is never named', async () => {
  store.runs.push({ ...store.runs[0], run_id: 'run-2' });
  store.files = [receipt('02T12:00:05', 0, { http_status: 206 }), receipt('02T12:00:04', 7, { source_id: 'sensors' }), receipt('02T12:00:04', 8, { run_id: 'run-2' }),
    receipt('02T12:00:03', 9)];
  await go('observations');
  await pickRow(0);
  assert.match(text('obsOrigin'), /Received2030-02-02 12:00:03 UTC/);
  assert.match(text('obsOrigin'), /9 rows read from it/);
  assert.ok(!/12:00:04|206|[078] rows/.test(text('obsOrigin')));
});

test('after a copy, whose run is not the one that fetched, the time alone decides', async () => {
  store.runs[0].mode = 'sqlite_copy';
  store.files = [receipt('09T12:00:00', 3, { run_id: 'run-9' }), receipt('02T12:00:03', 9, { run_id: 'run-8' }), receipt('01T12:00:03', 3, { run_id: 'run-7' })];
  await go('observations');
  await pickRow(0);
  assert.match(text('obsOrigin'), /Received2030-02-02 12:00:03 UTC.*9 rows read from it.*received 3 times/);
});

test('fetches that cannot be told apart are said to be several', async () => {
  store.files = [receipt('02T12:00:05', 6), receipt('02T12:00:05', 5), receipt('02T12:00:04', 4), receipt('02T12:00:03', 3)];
  await go('observations');
  await pickRow(0);
  assert.match(text('obsOrigin'), /Received3 times with the same content; the first at 2030-02-02 12:00:04 UTC, the last at 2030-02-02 12:00:05 UTC\./);
  assert.match(text('obsOrigin'), /Which of them the row was read from is not recorded\./);
  assert.ok(!/rows read from it|12:00:03/.test(text('obsOrigin')));
  assert.equal(text('obsOrigin').match(/https:\/\/made\.up\/data/g).length, 1);
  store.files[1].request_params = { days: 9 };                                  // the same answer to two questions
  await pickRow(1);
  assert.match(text('obsOrigin'), /days = 2.*days = 9/);
});

test('when no fetch fits the row, no time is claimed', async () => {
  store.files = [receipt('05T00:00:00', 10), receipt('02T12:00:04', 0), receipt('01T00:00:00', 10)];      // later; empty; a day before
  await go('observations');
  await pickRow(0);
  assert.match(text('obsOrigin'), /https:\/\/made\.up\/data.*station = T1.*ReceivedNot known.*c{64}/);
  assert.ok(!/2030-02-05|2030-02-01|12:00:04|rows read from it/.test(text('obsOrigin')));
});

test('the right fetch is found behind hundreds of later ones', async () => {
  store.files = [...Array.from({ length: 450 }, () => receipt('09T00:00:00', 10)), ...store.files, ...Array.from({ length: 400 }, () => receipt('01T00:00:00', 10))];
  await go('observations');
  await pickRow(0);
  assert.match(text('obsOrigin'), /Received2030-02-02 12:00:04 UTC.*received 851 times/);
  assert.equal(asked.filter(url => url.startsWith('/raw-files')).length, 3, 'and older ones are not asked for');
});

test('a stored value is shown as it is stored, not rounded', async () => {
  store.rows.T1 = rows(2, () => ({ value: 3058.219431936, unit: 'm3/s', original_value: '108000', original_unit: 'ft^3/s' }));
  await go('observations');
  await pickRow(0);
  assert.match(text('obsOrigin'), /As it is stored3058\.219431936 m³\/s/);
});

test('a synthetic row is not described as fetched, and has no file', async () => {
  const note = 'SYNTHETIC: no request was made';
  Object.assign(store.runs[0], { mode: 'backfill', data_origin: 'synthetic' });
  store.files = [receipt('02T12:00:04', 10, { data_origin: 'synthetic', request_url: 'synthetic://seed/one', note })];
  store.rows.T1 = rows(2, () => ({ data_origin: 'synthetic' }));
  await go('observations');
  await pickRow(0);
  const shown = text('obsOrigin');
  assert.match(shown, /Synthetic/);
  assert.ok(shown.includes(note) && shown.includes('synthetic://seed/one'), shown);
  assert.ok(!/fetched a|fetched the|data\/raw|provider sent|received|HTTP status/i.test(shown), shown);
});

test('the keyboard goes to the origin and back to its row', async () => {
  await go('observations');
  hold = url => url.startsWith('/runs');
  await pickRow(4);
  assert.notEqual(focused?.parentNode?.id, 'obsOrigin', 'only when there is something to read');
  await release();
  assert.equal(focused.parentNode.id, 'obsOrigin');
  assert.match(focused.textContent, /^Origin of the row/);
  assert.equal(focused.attrs.tabindex, '-1');
  byId('obsOrigin').all.find(e => e.tag === 'button' && e.textContent === 'Back to the row').click();
  assert.equal(focused, tableRows('obsTable')[4].querySelector('button'));
});

test('a row whose raw file is not recorded says so', async () => {
  store.rows.T1 = rows(3, i => [{ raw_sha256: null }, { raw_sha256: 'd'.repeat(64) }, { original_value: null, value: null }][i]);
  await go('observations');
  await pickRow(0);
  assert.match(text('obsOrigin'), /run-1.*No raw file is recorded for this row\./);
  assert.ok(!asked.some(url => url.startsWith('/raw-files')), 'there is nothing to ask for');
  await pickRow(1);
  assert.match(text('obsOrigin'), /d{64}.*not recorded in this database/);
  await pickRow(2);
  assert.match(text('obsOrigin'), /As the provider sent itNo value/);
});

test('the origin is that of the row chosen last, and new rows take it away', async () => {
  store.rows.T1 = rows(3, i => ({ run_id: `run-${i}` }));
  store.runs = [0, 1, 2].map(i => ({ ...store.runs[0], run_id: `run-${i}` }));
  await go('observations');
  hold = url => url.includes('run-0');
  await pickRow(0);
  await pickRow(1);
  await release();
  assert.match(text('obsOrigin'), /run-1/);
  assert.ok(!text('obsOrigin').includes('run-0'));
  hold = url => url.includes('run-2');
  await pickRow(2);
  await choose('oLimit', '5000');
  const before = [scrolled, focused];
  await release();
  assert.match(text('obsOrigin'), /^Choose a row/);
  assert.deepEqual([scrolled, focused], before, 'the page does not jump to an origin that was dropped');
  fail = url => url.startsWith('/raw-files') ? 500 : 0;
  await pickRow(0);
  assert.match(text('obsOrigin'), FAILED);
});

test('synthetic rows are named in the title and beside the pointer', async () => {
  await go('observations');
  assert.ok(!/synthetic/i.test(text('obsTitle') + pointAt()));
  store.rows.T2 = rows(5, () => ({ data_origin: 'synthetic' }));
  await choose('oStation', 'T2');
  assert.match(text('obsTitle'), /synthetic/i);
  assert.match(pointAt(), /synthetic/i);
});

test('the scene view names the filtered discharge and calls no water clear', async () => {
  await go('scenes');
  assert.match(text('sceneList'), /Tidally filtered discharge \(m³\/s\)/);
  tableRows('sceneList')[0].querySelector('button').click(); await settle();
  assert.match(text('sceneDetail'), /Passed: enough of the area is water seen without cloud.*Cloud-free water fraction 0\.7, minimum 0\.05\./);
  assert.ok(!/clear(er)? (offshore )?water/i.test(text('scenes')));
});

const lastScenes = () => Object.fromEntries(new URLSearchParams(asked.filter(url => url.startsWith('/scenes?')).pop().split('?')[1]));
const field = name => byId('sceneForm').all.find(e => e.name === name);
const setField = (name, value) => { field(name).value = value; field(name).fire('change'); return settle(); };

test('scenes can be chosen by their review', async () => {
  store.scenes[1].manual_review_status = 'accepted';
  await go('scenes');
  assert.deepEqual(field('manual_review_status').options.map(o => o.value), ['', 'pending', 'accepted', 'rejected']);
  await setField('manual_review_status', 'accepted');
  assert.equal(lastScenes().manual_review_status, 'accepted');
  assert.equal(tableRows('sceneList').length, 1);
});

test('the folded filters reach the request, and the fold says how many are set', async () => {
  await go('scenes');
  const more = byId('moreFilters'), names = ['max_cloud_cover_fraction', 'wind_speed_min', 'wind_speed_max', 'water_level_min', 'water_level_max',
    'discharge_min', 'discharge_max'];
  assert.deepEqual(more.all.filter(e => e.name).map(e => e.name).sort(), [...names].sort());
  assert.ok(!('open' in more.attrs));
  assert.equal(more.querySelector('summary').textContent, 'More filters');
  for (const [i, name] of names.entries()) await setField(name, String(i / 10));
  assert.deepEqual(names.map(name => lastScenes()[name]), names.map((_, i) => String(i / 10)));
  assert.equal(more.querySelector('summary').textContent, 'More filters (7 set)');
  field('wind_speed_min').fire('invalid');                                  // the browser cannot show its message on a folded field
  assert.ok('open' in more.attrs);
});

test('the overview counts the scenes that a person has reviewed', async () => {
  await reload();
  assert.match(text('counts'), /Scenes reviewed0 of 2by a person/);
  store.scenes[1].manual_review_status = 'rejected';
  await reload();
  assert.match(text('counts'), /Scenes reviewed1 of 2by a person/);
  fail = url => url.includes('manual_review_status') ? 500 : 0;
  await reload();
  assert.match(text('counts'), /Satellite scenes2.*Scenes reviewedNot available/);
});

const OUTDATED = 'pending: the record changed after this review: ', SHA = 'b'.repeat(64);
const NOBODY = { manual_review_status: 'pending', manual_review_note: 'pending: a made-up text of the record', manual_reviewed_at_utc: null };

test('a scene that nobody reviewed says so, and the text of its record is not taken for a review', async () => {
  const shown = await reviewOf(store.scenes[0], NOBODY);
  assert.equal(shown.list, 'Not yet');
  assert.equal(shown.detail, 'No person has reviewed this image yet.');
});

for (const [status, list] of [['accepted', 'Accepted'], ['rejected', 'Rejected']])
  test(`a scene that was ${status} shows the decision, its time and the note`, async () => {
    const shown = await reviewOf(store.scenes[1], { manual_review_status: status, manual_review_note: 'Made up: <b>haze</b> in the west', manual_reviewed_at_utc: '2030-03-04T05:06:07Z' });
    assert.equal(shown.list, list);
    assert.equal(shown.detail, `A person reviewed this image and ${status} it, on 2030-03-04 05:06 UTC.` + 'Their note: Made up: <b>haze</b> in the west');
    assert.equal((await reviewOf(store.scenes[1], { manual_reviewed_at_utc: null })).detail,
      `A person reviewed this image and ${status} it, at a time that is not recorded.` + 'Their note: Made up: <b>haze</b> in the west');
  });

test('a review of a record that changed later does not count, and its words stay', async () => {
  const again = 'This image needs a new review: its record changed after a person reviewed it.';
  const outdated = (text, time = '2030-03-04T05:06:07Z') => reviewOf(store.scenes[0],
    { manual_review_status: 'pending', manual_review_note: OUTDATED + text, manual_reviewed_at_utc: time });
  let shown = await outdated(`accepted, 2030-03-04T05:06:07Z, of record sha256 ${SHA}: Made up: clear, of record`);
  assert.equal(shown.list, 'Due again');
  assert.equal(shown.detail, again + 'The earlier review: accepted, on 2030-03-04 05:06 UTC.' + 'Its note: Made up: clear, of record');
  shown = await outdated(`rejected, time not recorded, of record sha256 ${SHA}: Made up`, null);          // set by hand, before the time was kept
  assert.equal(shown.list, 'Due again');
  assert.equal(shown.detail, again + 'The earlier review: rejected, at a time that is not recorded.' + 'Its note: Made up');
  shown = await outdated(`pending, 2030-03-04T05:06:07Z, of record sha256 ${SHA}: Made up: look again`);   // it had been taken back
  assert.equal(shown.list, 'Due again');
  assert.equal(shown.detail, 'This image waits for a new review: a person set it to pending on 2030-03-04 05:06 UTC, which takes an earlier review back. '
    + 'Its record changed after that.' + 'Their note: Made up: look again');
  shown = await outdated('in words that this page does not know');                                        // then as it is stored
  assert.equal(shown.detail, again + 'The earlier review was on 2030-03-04 05:06 UTC.' + `Its note: ${OUTDATED}in words that this page does not know`);
});

test('a review that was taken back is not called a changed record, nor a scene that nobody reviewed', async () => {
  const back = { manual_review_status: 'pending', manual_review_note: null, manual_reviewed_at_utc: '2030-03-04T05:06:07Z' };
  const text = 'This image waits for a new review: a person set it to pending on 2030-03-04 05:06 UTC, which takes an earlier review back.';
  let shown = await reviewOf(store.scenes[0], back);
  assert.equal(shown.list, 'Due again');
  assert.equal(shown.detail, text);
  shown = await reviewOf(store.scenes[0], { ...back, manual_review_note: 'Made up: look at the haze again' });
  assert.equal(shown.detail, text + 'Their note: Made up: look at the haze again');
});

test('under a scene stand the two commands that record a review of it', async () => {
  const command = status => `CEI_DATABASE_URL="$(scripts/pg_local.sh url)" .venv/bin/python -m estuary_intelligence.pg review made-up TWO --status ${status}`;
  assert.deepEqual((await reviewOf(store.scenes[1], NOBODY)).commands, [command('accepted'), command('rejected')]);
  assert.match(text('sceneDetail'), /It asks what you saw/);
  store.scenes[1].provider_scene_id = "T'WO $(x)";                        // a shell must read it as one word
  assert.match((await reviewOf(store.scenes[1], NOBODY)).commands[0], / review made-up 'T'\\''WO \$\(x\)' --status accepted$/);
});

test('a scene without a record file gets no command, because the command would refuse', async () => {
  store.scenes[0].detail = { provenance: { record_sha256: null } };
  assert.deepEqual((await reviewOf(store.scenes[0], NOBODY)).commands, []);
  assert.match(text('sceneDetail'), /This scene has no record file, so there is nothing to review\./);
});

/* ---------- run ---------- */

const name = process.argv[2];
if (!name) {
  console.log(Object.keys(cases).join('\n'));
} else {
  const { script, tree, scene } = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
  if (scene) {
    store.scenes = [{ ...scene, detail: scene }];
    cases.scene = async () => console.log(JSON.stringify(await reviewOf(store.scenes[0], {})));
  }
  body = build(tree);
  const stop = error => { console.error(error.message); process.exit(1); };
  process.on('unhandledRejection', stop);
  vm.runInThisContext(script, { filename: 'explorer_template.html' });
  settle().then(cases[name]).then(() => process.exit(0), stop);
}
