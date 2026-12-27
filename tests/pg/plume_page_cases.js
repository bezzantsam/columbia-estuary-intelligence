/* The satellite page's own script, run whole under node with made-up scenes (every date, number and note is invented).
   Called by test_plume_page_script.py: "node plume_page_cases.js" lists the cases, and "node plume_page_cases.js <case>"
   runs one, with {script, tree} of the template on stdin. test_scene_review.py adds what GET /scenes really answered,
   {script, tree, answer}, to the "scene" command, which prints what the page says about the review of that scene.

   page_browser.js is the small piece of a browser that the page uses. The cases look at what the page shows and asks, not
   at its functions, so they still hold when the code is rearranged. */
'use strict';
const assert = require('node:assert/strict');
const vm = require('node:vm');
const { Element, build } = require('./page_browser.js');

/* ---------- made-up scenes, and what the server says about them ---------- */

const MARKER = '/*__PLUME_DATA__*/null';
const MONTHS = ['January', 'February', 'March', 'April', 'May'];
const scene = (scene_id, i, more) => ({ scene_id, acquired_utc: `2030-0${i + 1}-15T19:00:00+00:00`, tiles: [scene_id],
  context: { tide_direction: 'rising', tide_change_m: 1, tide_lookback_hours: 3, water_level_m: 1, flow_m3s: 5000, flow_ft3s: 176573, wind_ms: null, wind_direction_deg: null },
  status: { image_rejected: false, image_failed: [], station_missing: [] },
  stats: { red_median_water: 0.03, red_p95_water: 0.05, water_pixels: 100, haze_pixels: 10, cloud_pixels: 5, data_pixels: 200 },
  true_colour: 'data:true-' + scene_id, water_colour: 'data:water-' + scene_id, review: null, ...more });
/* January to May, one each; the automated checks rejected February. */
const scenes = () => ['JAN', 'FEB', 'MAR', 'APR', 'MAY'].map((id, i) => scene(id, i, id !== 'FEB' ? {}
  : { status: { image_rejected: true, image_failed: ['a made-up haze'], station_missing: [] } }));
const payload = all => ({ width_km: 62, resolution_m: 30, haze_limit: 0.02, cloud_colour: '#767c86', haze_colour: '#777', proxy_range: [0, 0.06],
  proxy_ramp: [[0, '#081d3a'], [1, '#faf0b2']], places: [{ name: 'Astoria', x: 0.5, y: 0.5 }], scenes: all, attribution: 'Made up.' });

const NOBODY = { manual_review_status: 'pending', manual_review_note: 'pending: a made-up text of the record', manual_reviewed_at_utc: null };
const decided = (status, note = 'Made up: <b>haze</b> in the west') => ({ manual_review_status: status, manual_review_note: note, manual_reviewed_at_utc: '2030-06-07T08:09:10Z' });
/* The scenes as GET /scenes gives them, with the reviews in `known`; nobody reviewed the others. */
const stored = (all, known = {}) => all.map(s => ({ provider: 'sentinel-2-l2a', provider_scene_id: s.scene_id, ...NOBODY, ...known[s.scene_id] }));
function answer(url, items) {
  const { pathname, searchParams: q } = new URL(url, 'http://made.up');
  assert.equal(pathname, '/scenes');
  assert.ok(!q.has('manual_review_status') && !q.has('include_synthetic'), url);
  assert.equal(q.get('provider'), 'sentinel-2-l2a', url);
  const limit = +(q.get('limit') || 50), offset = +(q.get('offset') || 0);
  assert.ok(limit <= 200, 'the API refuses a larger page');
  return { total: items.length, limit, offset, items: items.slice(offset, offset + limit) };
}

/* ---------- the page ---------- */

let source;                                                                    // {script, tree} of the template
const settle = () => new Promise(resolve => setTimeout(resolve, 15));          // every answer that is not held has been used by then
/* The page as a browser opens it. `server(url)` returns a body, or throws when there is no answer. */
async function open({ all = scenes(), reviews = {}, server = url => answer(url, stored(all, reviews)), status = 200, protocol = 'http:', search = '', hold = false } = {}) {
  const body = build(source.tree), keys = [], asked = [];
  let tick = null, release;
  const held = new Promise(resolve => { release = resolve; });
  const byId = id => body.all.find(e => e.id === id) || null;
  const fetch = async url => {
    asked.push(url);
    if (hold) await held;
    const answered = server(url);
    return { ok: status === 200, status, json: async () => { if (typeof answered === 'string') throw new SyntaxError('not JSON'); return answered; } };
  };
  const context = { document: { getElementById: byId, createElement: tag => new Element(tag), addEventListener: (type, f) => { if (type === 'keydown') keys.push(f); },
      querySelectorAll: selector => { assert.equal(selector, '#mode button'); return byId('mode').children; } },
    location: { protocol, search }, fetch, URLSearchParams, setInterval: f => { tick = f; return 1; }, clearInterval: () => { tick = null; } };
  assert.ok(source.script.includes(MARKER));
  vm.runInNewContext(source.script.replace(MARKER, () => JSON.stringify(payload(all))), context, { filename: 'plume_template.html' });
  await settle();
  const text = id => byId(id).textContent;
  const buttons = box => box.all.filter(e => e.tag === 'button');
  const fact = name => byId('checks').all.find(e => e.classList.contains('fact') && e.children[0].textContent === name);
  return { asked, text, byId,
    release: () => { release(); return settle(); },
    list: () => buttons(byId('scenes')).map(b => b.children[0].textContent),
    folded: () => byId('failed').hidden ? [] : buttons(byId('failed')).map(b => b.textContent),
    summary: () => byId('failed').querySelector('summary').textContent,
    shown: () => byId('imgTop').src.replace('data:true-', ''),
    banner: () => byId('rejected').hidden ? '' : text('rejected'),
    play: () => byId('play').hidden ? '' : text('play'),
    choose: month => [...buttons(byId('scenes')), ...buttons(byId('failed'))].find(b => b.textContent.startsWith(month)).click(),
    key: key => keys.forEach(f => f({ key })),
    tick: () => tick(), playing: () => tick !== null,
    review: () => fact('Human review').children[1].textContent,
    /* the paragraphs after the row "Human review" */
    words: () => { const lines = byId('checks').children; return lines.slice(lines.indexOf(fact('Human review')) + 1).map(e => e.textContent).join(''); } };
}
/* The pictures that the slideshow goes through, once around. */
function around(page) {
  const seen = [];
  page.byId('play').click();
  for (; !seen.includes(page.shown()); page.tick()) seen.push(page.shown());
  page.byId('play').click();
  return seen.sort().join(' ');
}
const NOT_KNOWN = /Reviews are kept in the database\. The page \/app shows them under "Scenes" while the system runs \(scripts\/cei start\)\./;

/* ---------- the cases ---------- */

const cases = {};
const test = (name, run) => { cases[name] = run; };

for (const [status, word] of [['accepted', 'Accepted'], ['rejected', 'Rejected']])
  test(`the page asks its own server for the reviews and shows what a person ${status}, with note and date`, async () => {
    const page = await open({ reviews: { MAR: decided(status) } });
    assert.equal(page.asked.length, 1);
    page.choose('Mar');
    assert.equal(page.review(), word);
    assert.equal(page.words(), `A person reviewed this image and ${status} it, on 2030-06-07 08:09 UTC.` + 'Their note: Made up: <b>haze</b> in the west');
    assert.equal(page.byId('checks').querySelector('b').textContent.startsWith('Passed'), true);
    assert.equal(page.byId('checks').all.filter(e => e.textContent === 'haze').length, 0, 'the note is text, not markup');
    page.choose('Apr');
    assert.equal(page.review() + ': ' + page.words(), 'Not yet: No person has reviewed this image yet.');
    assert.match(page.text('sub'), /4 passed the automated image checks, 1 did not\. 1 of 5 reviewed by a person\.$/);
  });

test('what a person rejected is not in the slideshow, the arrow keys or the count, and is folded away with its reason', async () => {
  const page = await open({ reviews: { MAR: decided('rejected'), JAN: decided('accepted') } });
  assert.equal(page.play(), '▶ Play these 3 images in order');
  assert.deepEqual(page.list(), ['Jan 15, 2030', 'Apr 15, 2030', 'May 15, 2030']);
  assert.equal(page.folded().join(' | '), 'Feb 15, 2030Image rejected | Mar 15, 2030Rejected by a person');
  assert.equal(page.summary(), '2 rejected images, not in the slideshow: 1 by automated checks, 1 more by a person');
  assert.equal(page.shown(), 'MAY');
  assert.equal(around(page), 'APR JAN MAY');
  page.choose('May');
  const keys = ['ArrowLeft', 'ArrowUp', 'ArrowUp', 'ArrowRight'].map(key => { page.key(key); return page.shown(); });
  assert.equal(keys.join(' '), 'APR JAN JAN APR');
  page.choose('Mar');                                                           // it can still be looked at
  assert.equal(page.shown(), 'MAR');
  assert.equal(page.banner(), 'Rejected by a person.');
  page.choose('Feb');
  assert.equal(page.banner(), 'Rejected by automated checks: a made-up haze. Its water is not put on the colour scale.');
});

test('an image that the checks and a person rejected has both reasons and is counted once', async () => {
  const page = await open({ reviews: { FEB: decided('rejected') } });
  assert.equal(page.summary(), '1 rejected image, not in the slideshow: 1 by automated checks');
  page.choose('Feb');
  assert.equal(page.banner(), 'Rejected by automated checks: a made-up haze. Its water is not put on the colour scale.Rejected by a person.');
  assert.match(page.text('sub'), /1 of 5 reviewed by a person/);
});

test('a person who accepts an image does not take back what the automated checks said', async () => {
  const page = await open({ reviews: { FEB: decided('accepted') } });
  assert.equal(page.folded().join(), 'Feb 15, 2030Image rejected');
  page.choose('Feb');
  assert.equal(page.review(), 'Accepted');
  assert.match(page.banner(), /^Rejected by automated checks: a made-up haze\.[^.]*\.$/);
});

test('without a rejected image nothing is folded away', async () => {
  const page = await open({ all: scenes().filter(s => s.scene_id !== 'FEB') });
  assert.deepEqual(page.folded(), []);
  assert.equal(page.play(), '▶ Play these 4 images in order');
});

test('a review that is due again counts as not done and leaves the image in the slideshow', async () => {
  const outdated = { manual_review_status: 'pending', manual_reviewed_at_utc: '2030-06-07T08:09:10Z',
    manual_review_note: `pending: the record changed after this review: rejected, 2030-06-07T08:09:10Z, of record sha256 ${'b'.repeat(64)}: Made up: haze` };
  const page = await open({ reviews: { MAR: outdated, APR: { ...NOBODY, manual_review_note: null, manual_reviewed_at_utc: '2030-06-07T08:09:10Z' } } });
  assert.match(page.text('sub'), / 0 of 5 reviewed by a person\.$/);
  assert.equal(page.play(), '▶ Play these 4 images in order');
  page.choose('Mar');
  assert.equal(page.review(), 'Due again');
  assert.equal(page.words(), 'This image needs a new review: its record changed after a person reviewed it.'
    + 'The earlier review: rejected, on 2030-06-07 08:09 UTC.' + 'Its note: Made up: haze');
  assert.equal(page.banner(), '');
  page.choose('Apr');
  assert.equal(page.review(), 'Due again');
  assert.equal(page.words(), 'This image waits for a new review: a person set it to pending on 2030-06-07 08:09 UTC, which takes an earlier review back.');
});

test('until the answer is there the page says that it asks, and an image that was opened by itself makes way', async () => {
  const page = await open({ reviews: { MAY: decided('rejected') }, hold: true });
  assert.equal(page.shown(), 'MAY');
  assert.equal(page.review(), 'Asking the server');
  assert.match(page.text('sub'), / 1 did not\. Asking the server which images a person reviewed\.$/);
  assert.equal(page.play(), '▶ Play these 4 images in order');
  await page.release();
  assert.equal(page.shown(), 'APR');
  assert.equal(page.play(), '▶ Play these 3 images in order');
  assert.match(page.text('sub'), / 1 of 5 reviewed by a person\.$/);
});

for (const [how, search, choose] of [['clicked on', '', page => page.choose('May')], ['named in the address', '?scene=4', () => {}]])
  test(`an image that a person ${how} stays when the answer rejects it`, async () => {
    const page = await open({ reviews: { MAY: decided('rejected') }, hold: true, search });
    choose(page);
    await page.release();
    assert.equal(page.shown(), 'MAY');
    assert.equal(page.banner(), 'Rejected by a person.');
    assert.equal(page.byId('failed').open, true, 'and its place in the list can be seen');
  });

test('a slideshow that already plays leaves out a rejected image as soon as the answer is there', async () => {
  const page = await open({ reviews: { JAN: decided('rejected'), MAR: decided('rejected') }, hold: true });
  page.byId('play').click();
  assert.equal(page.shown(), 'JAN');
  await page.release();
  assert.ok(page.playing());
  assert.equal(page.play(), '❚❚ Pause');
  assert.notEqual(page.shown(), 'JAN');
  const seen = [1, 2, 3, 4].map(() => { page.tick(); return page.shown(); });
  assert.deepEqual([...new Set(seen)].sort(), ['APR', 'MAY']);
});

test('when a person rejected every image there is nothing to play', async () => {
  const page = await open({ reviews: Object.fromEntries(['JAN', 'MAR', 'APR', 'MAY'].map(id => [id, decided('rejected')])), hold: true });
  page.byId('play').click();
  await page.release();
  assert.equal(page.play(), '');
  assert.ok(!page.playing());
  assert.equal(page.folded().length, 5);
  page.key('ArrowLeft');
  assert.notEqual(page.banner(), '');
});

/* Wherever the page cannot know the reviews, it says so and where they are. It never says that there is none. */
function notKnown(page, words = NOT_KNOWN) {
  assert.match(page.text('sub'), / 1 did not\. Which images a person reviewed is not known here\.$/);
  assert.equal(page.review(), 'Not known here');
  assert.match(page.words(), words);
  assert.doesNotMatch(page.text('sub') + page.review() + page.words(), /not done|not yet|no person|0 of/i);
}
test('a page opened as a file asks nobody and says that the reviews are not known here', async () => {
  const page = await open({ protocol: 'file:', reviews: { MAR: decided('rejected') } });
  assert.deepEqual(page.asked, []);
  notKnown(page);
  assert.equal(page.play(), '▶ Play these 4 images in order');
});
for (const [name, how] of [['the database is not reachable', { status: 503, server: () => ({ error: { code: 'database_unavailable', message: 'made up' } }) }],
  ['nobody answers', { server: () => { throw new TypeError('made up'); } }],
  ['the answer is not JSON', { server: () => '<html>' }],
  ['the database has none of the scenes', { server: url => answer(url, []), words: /^The database does not have this scene\. scripts\/cei start loads it\.$/ }],
  ['the answer is something else', { server: () => ({ made: 'up' }) }]])
  test(`when ${name}, the page says that the reviews are not known here`, async () => {
    const page = await open(how);
    assert.equal(page.asked.length, 1);
    notKnown(page, how.words);
    assert.equal(page.play(), '▶ Play these 4 images in order');
  });

const built = () => { const all = scenes(); all[2].review = decided('rejected'); all[3].review = decided('accepted', 'Made up: clear'); return all; };
test('a page opened as a file leaves out what a person had rejected when it was built, and says from when that is', async () => {
  const page = await open({ all: built(), protocol: 'file:' });
  assert.equal(page.play(), '▶ Play these 3 images in order');
  notKnown(page);
  page.choose('Mar');
  notKnown(page);
  assert.equal(page.banner(), 'Rejected by a person.');
  assert.match(page.words(), /When this page was built: A person reviewed this image and rejected it, on 2030-06-07 08:09 UTC\.Their note: Made up: <b>haze<\/b> in the west$/);
});

test('what the server says now counts, not what was known when the page was built', async () => {
  const page = await open({ all: built(), reviews: { MAR: decided('accepted', 'Made up: looked again'), JAN: decided('rejected') } });
  assert.deepEqual(page.list(), ['Mar 15, 2030', 'Apr 15, 2030', 'May 15, 2030']);
  assert.match(page.text('sub'), / 2 of 5 reviewed by a person\.$/);
  page.choose('Apr');
  assert.equal(page.review(), 'Not yet');
});

test('a scene that the database does not have is not called unreviewed', async () => {
  const all = built(), page = await open({ all, server: url => answer(url, stored(all).filter(s => !['MAR', 'MAY'].includes(s.provider_scene_id))) });
  assert.match(page.text('sub'), / 0 of 3 reviewed by a person; the database does not have the other 2\.$/);
  assert.equal(page.review(), 'Not known here');
  assert.equal(page.words(), 'The database does not have this scene. scripts/cei start loads it.');
  page.choose('Mar');                                                            // the reviews file had a rejection of it
  assert.match(page.words(), /^The database does not have this scene\..*When this page was built: A person reviewed this image and rejected it/);
  assert.equal(page.list().length, 3);
});

test('the reviews of more scenes than one answer holds are all asked for', async () => {
  const all = scenes(), more = Array.from({ length: 430 }, (_, i) => scene('OLD' + i, 0));
  const page = await open({ all, server: url => answer(url, stored([...more, ...all], { MAR: decided('rejected') })) });
  assert.equal(page.asked.length, 3);
  assert.equal(page.list().length, 3);
});

test('the data of a page that was built before this still fits', async () => {
  const all = scenes().map(({ review, ...s }) => ({ ...s, status: { ...s.status, review_pending: true } }));
  const page = await open({ all, reviews: { MAR: decided('rejected') } });
  assert.equal(page.list().length, 3);
  assert.match((await open({ all, protocol: 'file:' })).review(), /^Not known here$/);
});

/* ---------- run ---------- */

const name = process.argv[2];
if (!name) {
  console.log(Object.keys(cases).join('\n'));
} else {
  source = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
  cases.scene = async () => {
    const { items } = source.answer, page = await open({ all: items.map((s, i) => scene(s.provider_scene_id, i)), server: () => source.answer });
    console.log(JSON.stringify({ review: page.review(), words: page.words(), slideshow: page.list().length, sub: page.text('sub') }));
  };
  const stop = error => { console.error(error.message); process.exit(1); };
  process.on('unhandledRejection', stop);
  cases[name]().then(() => process.exit(0), stop);
}
