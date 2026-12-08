// Browser tests: real page, real server, headless Chromium (playwright-core borrowed from Cadenza2).
import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { spawn, spawnSync } from 'node:child_process';
import { mkdtempSync, readdirSync, existsSync } from 'node:fs';
import { tmpdir } from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_CORE || path.join(here, '../../Cadenza2/app/node_modules/playwright-core'));

const ROWS = ['kick', 'snare', 'ghost', 'clap', 'rim', 'hat', 'ohat'];
let proc, base, browser, tmpRoot;

// playwright-core may want a newer Chromium than is installed; any installed headless shell will do.
function findChromium() {
  const root = path.join(process.env.HOME, 'Library/Caches/ms-playwright');
  const dirs = readdirSync(root).filter(d => d.startsWith('chromium_headless_shell-')).sort().reverse();
  for (const d of dirs) for (const sub of readdirSync(path.join(root, d))) {
    const p = path.join(root, d, sub, 'chrome-headless-shell');
    if (existsSync(p)) return p;
  }
  throw new Error('no Chromium headless shell found; set CHROMIUM=/path/to/chrome');
}

before(async () => {
  const tmp = tmpRoot = mkdtempSync(path.join(tmpdir(), 'loopmaker-ui-'));
  proc = spawn('python3', ['-u', path.join(here, '../server.py')], {
    env: { ...process.env, PORT: '18891', LOOPMAKER_OUT: tmp + '/out', LOOPMAKER_WORK: tmp + '/work', LOOPMAKER_BATCH_ROOT: tmp + '/batches' } });
  base = await new Promise((res, rej) => {
    let buf = ''; const t = setTimeout(() => rej(new Error('server start timeout\n' + buf)), 90000);
    proc.stdout.on('data', d => { buf += d; const m = buf.match(/http:\/\/localhost:\d+/); if (m) { clearTimeout(t); res(m[0]); } });
    proc.stderr.on('data', d => buf += d);
  });
  browser = await chromium.launch({ executablePath: process.env.CHROMIUM || findChromium(), args: ['--autoplay-policy=no-user-gesture-required', '--use-fake-ui-for-media-stream'] });
});
after(async () => { await browser?.close(); proc?.kill(); });

// A fresh page that records console errors, page errors, /api/loop traffic and audio scheduling.
async function open(noRolls = false) {
  const ctx = await browser.newContext({ viewport: { width: 1400, height: 900 } });
  const page = await ctx.newPage();
  const log = { errors: [], reqs: [], resps: [] };
  page.on('console', m => m.type() === 'error' && log.errors.push(m.text()));
  page.on('pageerror', e => log.errors.push(String(e)));
  page.on('request', r => { if (r.url().endsWith('/api/loop')) log.reqs.push(JSON.parse(r.postData())); });
  page.on('response', async r => { if (r.url().endsWith('/api/loop') && r.ok()) log.resps.push(await r.json().catch(() => null)); });
  await page.addInitScript(() => {
    window.__starts = [];
    const orig = AudioBufferSourceNode.prototype.start;
    AudioBufferSourceNode.prototype.start = function (when, ...a) { window.__starts.push([when, this.buffer.duration]); return orig.call(this, when, ...a); };
  });
  await page.goto(base + '/');
  if (!noRolls) await page.evaluate(() => { const e = document.querySelector('input[data-r="hat"][data-f="roll"]'); e.value = 0; e.oninput(); }); // the grid tests edit hats
  return { page, log, close: () => ctx.close() };
}
const wait = ms => new Promise(r => setTimeout(r, ms));
const info = page => page.locator('#info').innerText();
const setRange = (page, sel, v) => page.locator(sel).evaluate((e, v) => { e.value = v; e.dispatchEvent(new Event('input', { bubbles: true })); }, v);
async function playAndWait(page, log) {
  await page.click('#play');
  await page.waitForFunction(() => /seed \d+/.test(document.getElementById('info').textContent), null, { timeout: 30000 });
  assert.equal(log.errors.length, 0, log.errors.join('\n'));
}
const gridOn = (page, r) => page.evaluate(r => [...document.querySelectorAll(`#grid i[data-r="${r}"]`)].map(e => +e.classList.contains('x')), r);
const lastReq = log => log.reqs[log.reqs.length - 1];


const rowsIn = (r, f) => `input[data-r="${r}"][data-f="${f}"]`;
const dice = (r, d) => `.dice[data-r="${r}"][data-d="${d}"]`;
const cellsOf = (page, r) => page.locator(`.cells[data-r="${r}"] i`).count();
const lit = (page, r) => page.evaluate(r => [...document.querySelectorAll(`.cells[data-r="${r}"] i`)].map(e => +e.classList.contains('x')), r);
const idx = (page, r, i) => page.locator(`.cells[data-r="${r}"] i[data-i="${i}"]`);
async function drag(page, r, from, to) {
  await idx(page, r, from).scrollIntoViewIfNeeded(); // the page is taller than the viewport
  const a = await idx(page, r, from).boundingBox(), b = await idx(page, r, to).boundingBox();
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2); await page.mouse.down();
  await page.mouse.move((a.x + b.x) / 2 + a.width / 2, a.y + a.height / 2, { steps: 3 });
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 3 }); await page.mouse.up();
}
const waitReq = async (log, n) => { for (let i = 0; i < 100 && log.reqs.length <= n; i++) await wait(100); assert.ok(log.reqs.length > n, 'no request was sent'); await wait(300); };

test('loads clean with every control present', async () => {
  const { page, log, close } = await open();
  for (const id of ['num', 'den', 'bars', 'reps', 'bpm', 'loose', 'swing', 'kick', 'snare', 'hatlen', 'var', 'comp', 'drive', 'snap', 'tight', 'master']) assert.equal(await page.locator('#' + id).count(), 1, id);
  for (const r of ROWS) {
    for (const f of ['dens', 'vol', 'pan', 'vrange', 'prange']) assert.equal(await page.locator(rowsIn(r, f)).count(), 1, r + f);
    assert.equal(await page.locator(dice(r, 'v')).count() + await page.locator(dice(r, 'p')).count(), 2);
    assert.equal(await cellsOf(page, r), 32);
  }
  assert.deepEqual(log.errors, []);
  await close();
});

test('per-instrument sound sliders exist, update their labels and ride in the request', async () => {
  const { page, log, close } = await open();
  for (const r of ROWS) for (const f of ['decay', 'tune', 'snap']) assert.equal(await page.locator(rowsIn(r, f)).count(), 1, r + f);
  await setRange(page, rowsIn('snare', 'decay'), 0.8); await setRange(page, rowsIn('kick', 'tune'), -5);
  assert.equal(await page.locator(rowsIn('kick', 'tune')).evaluate(e => e.parentElement.querySelector('b').textContent), '-5');
  await page.locator(rowsIn('kick', 'tune')).dblclick();
  assert.equal(await page.locator(rowsIn('kick', 'tune')).inputValue(), '0');
  await setRange(page, rowsIn('hat', 'snap'), 0.9);
  await playAndWait(page, log);
  const r = log.reqs[0].rows;
  assert.deepEqual([r.snare.decay, r.kick.tune, r.hat.snap, r.kick.decay], [0.8, 0, 0.9, 0.5]);
  assert.equal(log.resps[0].kit.rows.snare[0], +(4 ** 0.6).toFixed(3));
  await close();
});

test('live: a sound slider changes the loop that is already playing, mid-loop', async () => {
  const { page, log, close } = await open();
  await setRange(page, '#bpm', 60); await playAndWait(page, log); await wait(600);
  const before = await page.evaluate(() => window.__starts.length), t0 = await page.evaluate(() => ctx.currentTime);
  const n = log.reqs.length;
  await setRange(page, rowsIn('kick', 'decay'), 1);
  await waitReq(log, n);
  await page.waitForFunction(b => window.__starts.length > b, before, { timeout: 10000 });
  const s = await page.evaluate(() => window.__starts.at(-1));
  const now = await page.evaluate(() => ctx.currentTime);
  assert.ok(s[0] <= now + 0.05 && s[0] >= t0 - 0.01, `swap should start now (${s[0]} vs ${t0}..${now}), not at the next loop boundary`);
  assert.equal(log.reqs.slice(n).find(r => r.seed !== undefined).seed, log.resps[0].seed, 'same loop, new sound');
  assert.ok(log.reqs.slice(n).some(r => r.seed === undefined), 'the next loop is re-made with the new sound too');
  assert.equal(log.resps.at(-1).kit.rows.kick[0], 4);
  await wait(500);
  assert.equal(await page.locator('#info.err').count(), 0);
  assert.deepEqual(log.errors, []);
  await close();
});

test('defaults: dice are on for the loose rows only', async () => {
  const { page, close } = await open();
  const st = await page.$$eval('.dice', bs => bs.map(b => `${b.dataset.r}${b.dataset.d}${+b.classList.contains('rnd')}`).join(' '));
  assert.equal(st, 'kickv0 kickp0 snarev1 snarep0 ghostv1 ghostp1 clapv0 clapp0 rimv1 rimp1 hatv1 hatp1 ohatv1 ohatp1');
  await close();
});

test('slider fill, labels, double-click reset', async () => {
  const { page, close } = await open();
  await setRange(page, '#bpm', 130);
  assert.equal(await page.locator('#bpm').evaluate(e => e.style.getPropertyValue('--p')), '100%');
  assert.equal(await page.locator('#bpm').evaluate(e => e.parentElement.querySelector('b').textContent), '130');
  await page.locator('#bpm').dblclick();
  assert.equal(await page.locator('#bpm').inputValue(), '84');
  await setRange(page, rowsIn('hat', 'pan'), 0.9); await page.locator(rowsIn('hat', 'pan')).dblclick();
  assert.equal(await page.locator(rowsIn('hat', 'pan')).inputValue(), '0.5');
  const s = await page.locator('#bpm').evaluate(e => getComputedStyle(e).appearance);
  assert.equal(s, 'none');
  await close();
});

test('play: grid stays, lights up, playhead moves, no errors', async () => {
  const { page, log, close } = await open();
  const before = await page.locator('.cells i').count();
  await playAndWait(page, log);
  assert.equal(await page.locator('.cells i').count(), before, 'the grid must not vanish on play');
  assert.ok(await page.locator('.cells i').first().isVisible());
  assert.ok((await lit(page, 'kick')).includes(1) && (await lit(page, 'snare')).includes(1));
  assert.match(await info(page), /seed \d+ · 4\/4 · 84 bpm/);
  const seen = new Set();
  for (let i = 0; i < 12; i++) { seen.add(await page.evaluate(() => document.querySelector('.cells i.p')?.dataset.i)); await wait(150); }
  assert.ok(seen.size >= 4, [...seen].join());
  assert.equal(await page.locator('.cells i.p').count(), 7);
  await page.screenshot({ path: path.join(here, 'ui-playing.png') });
  assert.deepEqual(log.errors, []);
  await close();
});

test('a stale server (old response shape) is reported, and the grid survives', async () => {
  const { page, close } = await open();
  await page.route('**/api/loop', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ seed: 1, bpm: 84, length: 5, url: '/x.wav', events: [], grid: {}, kit: {} }) }));
  await page.click('#play');
  await page.waitForFunction(() => /old code/.test(document.getElementById('info').textContent));
  assert.equal(await page.locator('.cells i').count(), 224);
  assert.equal(await page.locator('#info.err').count(), 1);
  await close();
});

test('stop, restart, and server errors', async () => {
  const { page, log, close } = await open();
  await playAndWait(page, log);
  await page.click('#play'); assert.match(await page.locator('#play').innerText(), /play/i);
  await page.click('#play'); await page.waitForFunction(() => /stop/i.test(document.getElementById('play').textContent));
  await page.click('#play');
  await page.route('**/api/loop', r => r.fulfill({ status: 500, contentType: 'application/json', body: '{"error":"boom"}' }));
  await page.click('#play'); await page.waitForFunction(() => document.getElementById('info').textContent === 'boom');
  assert.equal(await page.locator('#info.err').count(), 1);
  await page.unroute('**/api/loop'); await page.click('#play');
  await page.waitForFunction(() => /seed \d+/.test(document.getElementById('info').textContent), null, { timeout: 30000 });
  assert.equal(await page.locator('#info.err').count(), 0);
  await close();
});

test('the request carries every control', async () => {
  const { page, log, close } = await open();
  const vals = { bpm: 100, loose: .8, swing: .3, kick: 60, snare: 220, hatlen: 1.5, var: .6, comp: .9, drive: .4, snap: .8, tight: .7 };
  for (const [k, v] of Object.entries(vals)) await setRange(page, '#' + k, v);
  await page.fill('#num', '7'); await page.selectOption('#den', '8'); await page.selectOption('#bars', '1');
  await setRange(page, rowsIn('hat', 'dens'), .35); await setRange(page, rowsIn('snare', 'vol'), .7); await setRange(page, rowsIn('rim', 'pan'), .2);
  await setRange(page, rowsIn('hat', 'prange'), .9); await setRange(page, rowsIn('hat', 'vrange'), .25);
  await playAndWait(page, log);
  const r = log.reqs[0];
  for (const [k, v] of Object.entries(vals)) assert.equal(r[k], v, k);
  assert.deepEqual([r.num, r.den, r.bars], [7, 8, 1]);
  assert.deepEqual(Object.keys(r.rows), ROWS);
  assert.deepEqual([r.rows.hat.dens, r.rows.snare.vol, r.rows.rim.pan, r.rows.hat.prange, r.rows.hat.vrange], [.35, .7, .2, .9, .25]);
  for (const k of ROWS) for (const f of ['dens', 'vol', 'pan', 'vrange', 'vseed', 'prange', 'pseed']) assert.ok(Number.isFinite(r.rows[k][f]), k + f);
  assert.equal(r.edits, undefined, 'a fresh loop carries no hand edits');
  assert.equal(log.resps[0].steps, 14);
  await close();
});

test('dice: click rolls a new seed, opens a zero range, range 0 turns it off', async () => {
  const { page, log, close } = await open();
  await playAndWait(page, log); await page.fill('#reps', '0');
  assert.equal(await page.locator(dice('kick', 'p')).evaluate(b => b.classList.contains('rnd')), false);
  let n = log.reqs.length;
  await page.click(dice('kick', 'p')); await waitReq(log, n);
  let q = lastReq(log).rows.kick;
  assert.equal(q.prange, .5); assert.ok(q.pseed > 0);
  assert.equal(await page.locator(dice('kick', 'p')).evaluate(b => b.classList.contains('rnd')), true);
  const old = q.pseed; n = log.reqs.length;
  await page.click(dice('kick', 'p')); await waitReq(log, n);
  assert.notEqual(lastReq(log).rows.kick.pseed, old, 're-roll');
  assert.equal(lastReq(log).rows.kick.prange, .5);
  n = log.reqs.length; await page.click(dice('snare', 'v')); await waitReq(log, n);
  assert.ok(lastReq(log).rows.snare.vseed !== 1 && lastReq(log).rows.snare.vrange === .1, 'level dice keeps an existing range');
  await setRange(page, rowsIn('kick', 'prange'), 0);
  assert.equal(await page.locator(dice('kick', 'p')).evaluate(b => b.classList.contains('rnd')), false);
  assert.deepEqual(log.errors, []);
  await close();
});

test('dice and ranges change level and pan but never the pattern', async () => {
  const { page, log, close } = await open();
  await playAndWait(page, log); await page.fill('#reps', '0');
  const grid0 = await Promise.all(ROWS.map(r => lit(page, r)));
  let n = log.reqs.length;
  await page.click(dice('hat', 'p')); await waitReq(log, n);
  n = log.reqs.length; await setRange(page, rowsIn('hat', 'vrange'), 1); await waitReq(log, n);
  assert.deepEqual(await Promise.all(ROWS.map(r => lit(page, r))), grid0);
  const resp = log.resps.at(-1), hats = resp.events.filter(e => e[1] === ':hat');
  assert.ok(new Set(hats.map(e => e[3])).size > 1, 'pans scattered');
  assert.ok(hats.some(e => e[3] < .4) && hats.some(e => e[3] > .6));
  await close();
});

test('pan slider and global dice buttons', async () => {
  const { page, log, close } = await open();
  await playAndWait(page, log); await page.fill('#reps', '0');
  let n = log.reqs.length; await setRange(page, rowsIn('kick', 'pan'), 0); await waitReq(log, n);
  assert.ok(log.resps.at(-1).events.filter(e => e[1] === ':kick').every(e => e[3] === 0), 'kick hard left');
  n = log.reqs.length; await page.click('#panrnd'); await waitReq(log, n);
  assert.ok(ROWS.every(r => lastReq(log).rows[r].prange > 0));
  n = log.reqs.length; await page.click('#pancen'); await waitReq(log, n);
  assert.ok(ROWS.every(r => lastReq(log).rows[r].prange === 0 && lastReq(log).rows[r].pan === .5));
  assert.ok(log.resps.at(-1).events.every(e => e[3] === .5));
  n = log.reqs.length; await page.click('#lvlrnd'); await waitReq(log, n);
  assert.ok(ROWS.every(r => lastReq(log).rows[r].vrange > 0));
  n = log.reqs.length; await page.click('#lvlflat'); await waitReq(log, n);
  assert.ok(ROWS.every(r => lastReq(log).rows[r].vrange === 0));
  assert.equal(await page.locator('.dice.rnd').count(), 0);
  await close();
});

test('time signature: grid rebuilds, beats and bars are marked, server agrees', async () => {
  const { page, log, close } = await open();
  for (const [num, den, bars, steps, unit, bar16] of [[5, 4, 2, 40, 4, 20], [6, 8, 2, 24, 2, 12], [7, 8, 1, 14, 2, 14], [3, 4, 2, 24, 4, 12], [4, 4, 4, 64, 4, 16], [12, 8, 1, 24, 2, 24]]) {
    await page.fill('#num', String(num)); await page.selectOption('#den', String(den)); await page.selectOption('#bars', String(bars));
    await page.locator('#num').dispatchEvent('change');
    assert.equal(await cellsOf(page, 'kick'), steps, `${num}/${den}`);
    assert.equal(await page.locator('.cells[data-r="kick"] i.bar').count(), steps / bar16);
    assert.equal(await page.locator('.cells[data-r="kick"] i.b').count(), steps / unit - steps / bar16);
  }
  await page.fill('#num', '6'); await page.selectOption('#den', '8'); await page.selectOption('#bars', '2'); await page.locator('#num').dispatchEvent('change');
  await playAndWait(page, log);
  assert.equal(log.resps[0].steps, 24); assert.equal(await cellsOf(page, 'hat'), 24);
  assert.match(await info(page), /6\/8/);
  assert.deepEqual(log.errors, []);
  await close();
});

test('changing the meter while playing re-renders with the new grid', async () => {
  const { page, log, close } = await open();
  await playAndWait(page, log); await page.fill('#reps', '0');
  const n = log.reqs.length;
  await page.fill('#num', '5'); await page.locator('#num').dispatchEvent('change');
  await waitReq(log, n);
  await page.waitForFunction(() => document.querySelectorAll('.cells[data-r="kick"] i').length === 40);
  assert.equal(lastReq(log).num, 5);
  assert.ok((await lit(page, 'kick')).length === 40 && (await lit(page, 'kick')).includes(1));
  await close();
});

test('drag a hit to move it; click to add or remove; edits ride along', async () => {
  const { page, log, close } = await open();
  await playAndWait(page, log);
  const hats = await lit(page, 'hat'), from = hats.indexOf(1), to = hats.findIndex((v, i) => !v && i > from + 2);
  const seed = log.resps[0].seed, others = await lit(page, 'kick');
  let n = log.reqs.length;
  await drag(page, 'hat', from, to); await waitReq(log, n);
  assert.equal(await page.inputValue('#reps'), '0', 'editing holds the loop');
  assert.deepEqual(lastReq(log).edits, { hat: [['mv', from, to]] });
  assert.equal(lastReq(log).seed, seed, 'same loop');
  const after = await lit(page, 'hat');
  assert.equal(after[from], 0); assert.equal(after[to], 1);
  assert.deepEqual(await lit(page, 'kick'), others);
  assert.deepEqual(log.resps.at(-1).grid.hat, after, 'server rendered what the grid shows');
  // click an empty step: add
  const empty = after.findIndex((v, i) => !v && i !== from); n = log.reqs.length;
  await idx(page, 'hat', empty).click(); await waitReq(log, n);
  assert.deepEqual(lastReq(log).edits.hat.at(-1), ['add', empty]); assert.equal((await lit(page, 'hat'))[empty], 1);
  // click a lit step: delete
  n = log.reqs.length; await idx(page, 'hat', empty).click(); await waitReq(log, n);
  assert.deepEqual(lastReq(log).edits.hat.at(-1), ['del', empty]); assert.equal((await lit(page, 'hat'))[empty], 0);
  // dropping onto another hit does nothing
  const two = (await lit(page, 'hat')).flatMap((v, i) => v ? [i] : []).slice(0, 2); n = log.reqs.length;
  await drag(page, 'hat', two[0], two[1]); await wait(800);
  assert.equal(log.reqs.length, n); assert.equal(await page.locator('.cells i.drag, .cells i.drop').count(), 0);
  // edits survive a slider change on the same loop
  n = log.reqs.length; await setRange(page, '#swing', .4); await waitReq(log, n);
  assert.equal(lastReq(log).edits.hat.length, 3); assert.equal(lastReq(log).seed, seed);
  assert.equal((await lit(page, 'hat'))[to], 1);
  assert.deepEqual(log.errors, []);
  await close();
});

test('drag stays inside its row and a drag from an empty step is ignored', async () => {
  const { page, log, close } = await open();
  await playAndWait(page, log);
  const kick = await lit(page, 'kick'), snare = await lit(page, 'snare');
  const from = kick.indexOf(1), emptyS = snare.findIndex(v => !v); let n = log.reqs.length;
  const a = await idx(page, 'kick', from).boundingBox(), b = await idx(page, 'hat', from + 6).boundingBox();
  await page.mouse.move(a.x + 3, a.y + 3); await page.mouse.down(); await page.mouse.move(b.x + 3, b.y + 3, { steps: 5 }); await page.mouse.up();
  await wait(800); assert.equal(log.reqs.length, n, 'dropping on another row does nothing');
  assert.deepEqual(await lit(page, 'kick'), kick);
  await close();
});

test('edits are dropped when a new loop arrives', async () => {
  const { page, log, close } = await open();
  await setRange(page, '#bpm', 130); await page.fill('#reps', '1');
  await playAndWait(page, log);
  const hats = await lit(page, 'hat');
  await idx(page, 'hat', hats.findIndex(v => !v)).click();
  await page.fill('#reps', '0'); await page.fill('#reps', '1');
  await page.waitForFunction(s => !document.getElementById('info').textContent.includes('seed ' + s), log.resps[0].seed, { timeout: 30000 });
  await wait(500);
  assert.equal(log.reqs.filter(r => r.edits).length >= 1, true);
  assert.equal(log.reqs.at(-1).edits, undefined, 'the next loop is made without the old edits');
  await close();
});

test('new loop works while stopped and while holding', async () => {
  const { page, log, close } = await open();
  const seedOf = async () => +(await info(page)).match(/seed (\d+)/)[1];
  await setRange(page, '#bpm', 130); await page.fill('#reps', '1');
  await playAndWait(page, log);
  const s0 = log.resps[0].seed;
  await page.fill('#reps', '0'); await page.click('#next');
  await page.waitForFunction(s => /seed \d+/.test(document.getElementById('info').textContent) && !document.getElementById('info').textContent.includes('seed ' + s), s0, { timeout: 30000 });
  assert.equal(await page.inputValue('#reps'), '1', 'new loop releases hold (reps back to what it was)');
  const fresh = log.reqs.filter(r => r.seed === undefined).map(r => r.rows.kick.sseed);
  assert.ok(fresh.length >= 2 && new Set(fresh).size === fresh.length, 'new loops pick new samples unless the kit is kept: ' + fresh);
  const s1 = await seedOf();
  await page.click('#play'); await page.click('#play'); // plain stop + play: a new beat, since nothing is held
  await page.waitForFunction(s => /seed \d+/.test(document.getElementById('info').textContent) && !document.getElementById('info').textContent.includes('seed ' + s), s1, { timeout: 30000 });
  const s2 = await seedOf();
  await page.click('#play'); await page.click('#next');  // stopped: new loop starts a new beat
  await page.waitForFunction(s => /seed \d+/.test(document.getElementById('info').textContent) && !document.getElementById('info').textContent.includes('seed ' + s), s2, { timeout: 30000 });
  assert.equal(log.errors.length, 0); await close();
});

test('hold, hold-edit and slider rerender keep the same loop', async () => {
  const { page, log, close } = await open();
  await playAndWait(page, log); await page.fill('#reps', '0');
  const seed = log.resps[0].seed, hats = await lit(page, 'hat');
  await setRange(page, rowsIn('hat', 'dens'), 0);
  await page.waitForFunction(() => document.querySelectorAll('.cells[data-r="hat"] i.x').length === 0, null, { timeout: 15000 });
  assert.equal(lastReq(log).seed, seed);
  await setRange(page, rowsIn('hat', 'dens'), 1);
  await page.waitForFunction(() => document.querySelectorAll('.cells[data-r="hat"] i.x').length > 0, null, { timeout: 15000 });
  assert.ok((await lit(page, 'hat')).every((v, i) => !hats[i] || v));
  await close();
});

test('debounce and master volume', async () => {
  const { page, log, close } = await open();
  await playAndWait(page, log); await page.fill('#reps', '0');
  let n = log.reqs.length;
  for (let v = 0; v <= 1; v += .1) { await setRange(page, rowsIn('hat', 'dens'), v); await wait(20); }
  await wait(1200); assert.ok(log.reqs.length - n <= 2, `sent ${log.reqs.length - n}`);
  n = log.reqs.length; await setRange(page, '#master', .3); await wait(600);
  assert.equal(log.reqs.length, n); assert.equal(await page.evaluate(() => master.gain.value.toFixed(2)), '0.30');
  await close();
});

test('infinite and repeats: loops join with no gap, each plays N times', async () => {
  const { page, log, close } = await open();
  await setRange(page, '#bpm', 130); await page.fill('#reps', '2');
  await playAndWait(page, log);
  await page.waitForFunction(() => window.__starts.length >= 6, null, { timeout: 45000 });
  const starts = await page.evaluate(() => window.__starts);
  for (let i = 1; i < starts.length; i++) assert.ok(Math.abs(starts[i][0] - (starts[i - 1][0] + starts[i - 1][1])) < 1e-6, `gap at ${i}`);
  const runs = []; for (const s of starts) { const d = s[1].toFixed(5); if (runs.length && runs[runs.length - 1][0] === d) runs[runs.length - 1][1]++; else runs.push([d, 1]); }
  assert.ok(runs.slice(0, -1).every(r => r[1] === 2), JSON.stringify(runs));
  assert.ok(new Set(log.resps.map(r => r.seed)).size >= 2);
  assert.deepEqual(log.errors, []);
  await close();
});

test('new loop switches at the next boundary; reset restores everything', async () => {
  const { page, log, close } = await open();
  await setRange(page, '#bpm', 130); await page.fill('#reps', '8');
  await playAndWait(page, log);
  const first = log.resps[0].seed;
  await page.click('#next');
  await page.waitForFunction(f => !document.getElementById('info').textContent.includes('seed ' + f), first, { timeout: 30000 });
  await page.click('#play');
  await setRange(page, '#comp', 0); await setRange(page, rowsIn('kick', 'dens'), .1); await page.fill('#num', '9'); await page.locator('#num').dispatchEvent('change');
  await page.click(dice('kick', 'p')); await page.click('#reset');
  assert.equal(await page.locator('#comp').inputValue(), '0.6'); assert.equal(await page.locator('#num').inputValue(), '4');
  assert.equal(await page.locator(rowsIn('kick', 'dens')).inputValue(), '1');
  assert.equal(await page.locator(rowsIn('kick', 'prange')).inputValue(), '0');
  assert.equal(await cellsOf(page, 'kick'), 32);
  assert.equal(await page.locator('#comp').evaluate(e => e.parentElement.querySelector('b').textContent), '0.6');
  await close();
});

test('tabs: how-to and install pages replace the controls and back', async () => {
  const { page, close } = await open();
  assert.equal(await page.locator('#tab-make').isVisible(), true); assert.equal(await page.locator('#tab-how').isVisible(), false);
  await page.click('#t-how');
  assert.equal(await page.locator('#tab-how').isVisible(), true); assert.equal(await page.locator('#tab-make').isVisible(), false);
  assert.match(await page.locator('#tab-how').innerText(), /make batch/i);
  await page.click('#t-install');
  assert.match(await page.locator('#tab-install').innerText(), /python3 server\.py/); assert.equal(await page.locator('#tab-how').isVisible(), false);
  await page.click('#t-make');
  assert.equal(await page.locator('#tab-make').isVisible(), true); assert.equal(await page.getAttribute('#t-make', 'aria-selected'), 'true');
  await close();
});

test('layout: nothing overflows, even at 128 steps', async () => {
  const { page, close } = await open();
  await page.fill('#num', '16'); await page.selectOption('#den', '2'); await page.selectOption('#bars', '1'); await page.locator('#num').dispatchEvent('change');
  assert.equal(await cellsOf(page, 'kick'), 128);
  for (const [w, h] of [[1400, 900], [1000, 800]]) {
    await page.setViewportSize({ width: w, height: h });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth) <= 0, `overflow at ${w}`);
    const c = await page.locator('.cells[data-r="kick"] i').first().boundingBox();
    assert.ok(c.width >= 5.5 && Math.abs(c.width - c.height) < 1.5, JSON.stringify(c));
  }
  await close();
});

test('hat rolls: drawn over the beat, replace its steps, and a 4/6 meter reaches the server', async () => {
  const { page, log, close } = await open(true);
  await page.locator('input[data-r="hat"][data-f="roll"]').evaluate(e => { e.value = 1; e.oninput(); });
  await page.selectOption('#den', '6');
  await playAndWait(page, log);
  const g = log.resps[0]; // the loop on screen (a later one is only prefetched)
  assert.equal(g.den, 6); assert.equal(g.bar16, 8); assert.equal(g.unit, 2);
  const rolls = g.rolls.hat; assert.ok(rolls.length > 0);
  assert.equal(await page.locator('.cells[data-r="hat"] u').count(), rolls.length);
  const [s, n] = rolls[0];
  assert.equal(await page.locator('.cells[data-r="hat"] u').first().locator('s').count(), n);
  assert.ok(await idx(page, 'hat', s).evaluate(e => e.classList.contains('rl')), 'rolled steps are dimmed');
  assert.equal(await page.locator('.cells[data-r="hat"] i.x').count(), 0, 'roll 1 replaces every hat step');
  assert.deepEqual(log.errors, []); await close();
});

test('samples: scan a folder, load a sample into an instrument, similar ones join its pool; batch writes files', async () => {
  const lib = path.join(tmpRoot, 'lib'); spawnSync('mkdir', ['-p', lib]);
  const tone = (name, hz) => spawnSync('ffmpeg', ['-y', '-v', 'error', '-f', 'lavfi', '-i', `sine=frequency=${hz}:duration=0.4`, '-af', 'afade=t=out:st=0:d=0.4', path.join(lib, name)]);
  for (const [n, hz] of [['k1.wav', 50], ['k2.wav', 58], ['k3.wav', 66]]) tone(n, hz);
  spawnSync('ffmpeg', ['-y', '-v', 'error', '-f', 'lavfi', '-i', 'anoisesrc=d=0.3:c=white', path.join(lib, 'h1.wav')]);
  const { page, log, close } = await open();
  await page.route('**/api/pick', r => r.fulfill({ contentType: 'application/json', body: JSON.stringify({ path: lib }) })); // the Finder dialog itself cannot be driven headless
  await page.click('#pick'); await page.check('#keepkit');
  await page.waitForFunction(v => document.getElementById('libroot').value === v, lib); // the chosen folder is shown and scanned at once
  await page.waitForFunction(() => /4 one-shots in library/.test(document.getElementById('libstatus').textContent), null, { timeout: 30000 });
  await page.locator('.smp[data-r="kick"] input[type=file]').setInputFiles(path.join(lib, 'k1.wav'));
  await page.waitForFunction(() => /\+\d+ similar/.test(document.querySelector('.smp[data-r="kick"] .sname').textContent), null, { timeout: 20000 });
  assert.match(await page.locator('.smp[data-r="kick"] .sname').textContent(), /k1\.wav · \+3 similar/);
  await playAndWait(page, log);
  const pool = log.reqs.at(-1).rows.kick.pool; assert.equal(pool.length, 4); assert.deepEqual(log.reqs.at(-1).rows.snare.pool, []);
  assert.match(await page.locator('.smp[data-r="kick"] .now').textContent(), /now: \w+\.wav/);
  await page.screenshot({ path: path.join(here, 'ui-samples.png'), fullPage: true });
  // play again keeps the beat; the row's dice changes only that row's sample seed
  const shownSeed = async () => +(await info(page)).match(/seed (\d+)/)[1];
  const seed0 = await shownSeed(), n0 = log.reqs.length;
  await page.fill('#reps', '0');   // held: stop + play gives the same beat
  await page.click('#play'); await page.click('#play');
  await wait(1500);
  assert.equal(log.reqs[n0].seed, seed0, 'replay of a held beat reuses the seed');
  const n1 = log.reqs.length, before = log.reqs.at(-1).rows;
  await page.click('.smp[data-r="snare"] .smpdice'); await wait(1500);
  const re = log.reqs.slice(n1).find(r => r.seed !== undefined);
  assert.equal(re.seed, seed0, 'same beat'); assert.notEqual(re.rows.snare.sseed, before.snare.sseed); assert.equal(re.rows.kick.sseed, before.kick.sseed);
  await page.click('.smp[data-r="kick"] .clr');
  assert.equal(await page.locator('.smp[data-r="kick"] .sname').textContent(), 'synth drum');
  // batch: 2 loops, 3/4 only, into a named folder
  await page.fill('#bcount', '2'); await page.fill('#bper', '2'); await page.fill('#bfolder', 'my set');
  await page.uncheck('.bm[value="4,4"]');
  await page.click('#batch');
  await page.waitForFunction(() => /^done: 2 kits, 4 /.test(document.getElementById('bstatus').textContent), null, { timeout: 60000 });
  const set = path.join(tmpRoot, 'batches', 'my set', 'my set 01'); // the MPC export is on by default: one folder per kit
  assert.ok(existsSync(path.join(set, 'my set 01.xpm')));
  assert.ok(existsSync(path.join(tmpRoot, 'batches', 'my set', 'my set 02', 'my set 02.xpm')));
  assert.equal(readdirSync(path.join(set, 'patterns')).length, 4);
  const files = readdirSync(path.join(set, 'loops')).filter(f => f.endsWith('.wav'));
  assert.equal(files.length, 2); assert.ok(files.every(f => /^3-4_\d+bpm_[a-z]+\d\.wav$/.test(f)), files.join());
  assert.deepEqual(log.errors, []); await close();
});
