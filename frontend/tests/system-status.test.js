import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { setTimeout as delay } from 'node:timers/promises';
import test from 'node:test';
import { JSDOM } from 'jsdom';

const dist = new URL('../dist/', import.meta.url);
const origin = 'https://dashboard.test';
const feed = 'https://financial-news-status.tuthephong4629.workers.dev/status.json';
const fixture = JSON.parse(await readFile(new URL('fixtures/status.json', import.meta.url), 'utf8'));
const phase4 = JSON.parse(await readFile(new URL('fixtures/status-phase4.json', import.meta.url), 'utf8'));
const freshAt = Date.parse(fixture.observed_at) + 60_000;
const operational = { ...fixture, health: 'operational', reasons: [] };
const browserClock = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'Asia/Ho_Chi_Minh', day: '2-digit', month: 'short', year: 'numeric',
  hour: '2-digit', minute: '2-digit', hourCycle: 'h23',
});

function json(payload) {
  return { ok: true, status: 200, json: async () => structuredClone(payload) };
}

async function mountStatus(t, fetchStatus, { path = '/?view=status', fakeTimers = false, start = freshAt } = {}) {
  const html = await readFile(new URL('index.html', dist), 'utf8');
  const { window } = new JSDOM(html, { runScripts: 'outside-only', url: origin + path, pretendToBeVisual: true });
  t.after(() => window.close());

  const { document } = window;
  const script = document.querySelector('script[type="module"]').getAttribute('src');
  const requests = [];
  let now = start;
  const timers = new Map();
  window.Date.now = () => now;
  if (fakeTimers) {
    let nextId = 0;
    window.setTimeout = (callback, ms) => {
      const id = ++nextId;
      timers.set(id, { callback, at: now + ms });
      return id;
    };
    window.clearTimeout = id => timers.delete(id);
  }
  window.fetch = async (rawUrl, options) => {
    const url = new URL(rawUrl, window.location.href);
    requests.push({ url, options });
    if (url.href === feed) return fetchStatus();
    if (url.origin === origin && url.pathname === '/api/quote') return json({ status: 'unavailable' });
    if (url.origin === origin && /^\/(news|research)\//.test(url.pathname)) {
      return json(JSON.parse(await readFile(new URL(url.pathname.slice(1), dist), 'utf8')));
    }
    return { ok: false, status: 404 };
  };
  window.eval(await readFile(new URL(script.slice(1), dist), 'utf8'));
  function advanceTo(value) {
    now = value;
    for (const [id, timer] of timers) {
      if (timer.at > now) continue;
      timers.delete(id);
      timer.callback();
    }
  }
  return { window, document, requests, advanceTo };
}

async function waitFor(read, message) {
  for (let attempt = 0; attempt < 100; attempt++) {
    const value = read();
    if (value) return value;
    await delay(10);
  }
  assert.fail(message);
}

function button(root, label) {
  return [...root.querySelectorAll('button')].find(node => node.textContent.trim() === label);
}

function health(document, state) {
  return waitFor(() => document.querySelector('h2.health-state')?.textContent.trim() === state,
    `Expected the current health to be ${state}`);
}

function assertTime(document, label, stamp) {
  const term = [...document.querySelectorAll('main dt')].find(node => node.textContent.trim() === label);
  const time = term?.nextElementSibling.querySelector('time');
  assert.ok(time, `Expected a timestamp for ${label}`);
  assert.equal(time.getAttribute('datetime'), stamp);
  assert.equal(time.textContent.trim(), `${browserClock.format(new Date(stamp))} ICT`);
}

test('System Status shows the verified evidence and reads only the anonymous public feed', async t => {
  const { document, requests } = await mountStatus(t, () => json(operational));
  await health(document, 'Operational');

  const main = document.querySelector('main.status-dashboard');
  assert.equal(main.querySelector('h1').textContent.trim(), 'System Status');
  assert.equal(button(document, 'System Status').getAttribute('aria-current'), 'page');
  assertTime(document, 'Last verified publication', fixture.last_verified.published_at);
  assertTime(document, 'Last check', fixture.observed_at);
  assertTime(document, 'Next scheduled run', fixture.next_due_at);
  assert.match(main.textContent, new RegExp(fixture.last_verified.archive_count.toLocaleString('en-US')));
  assert.match(main.textContent, /Tickers queried/);
  assert.match(main.textContent, /No new articles/);
  const stages = main.querySelector('ol[aria-label="Pipeline stages"]');
  assert.deepEqual([...stages.querySelectorAll('strong')].map(node => node.textContent.trim()),
    ['Scheduler', 'Collection', 'Classification', 'Research', 'Snapshot', 'Checks', 'Publication']);
  assert.match(stages.children[1].textContent, /1m 2s/);
  assert.match(stages.children[2].textContent, /Skipped/);
  assert.match(stages.children[3].textContent, /US markets were closed/);
  const research = main.querySelector('.research-summary');
  assert.match(research.textContent, /18 Dec 2026/);
  assert.equal(research.querySelectorAll('dd')[1].textContent.trim(), '15');
  assert.equal(research.querySelector('time').textContent, '22 Dec 2026, 06:30 ICT');
  assert.deepEqual([...main.querySelectorAll('button')].map(node => node.textContent.trim()), ['Refresh']);
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url.href, feed);
  assert.equal(requests[0].options.method ?? 'GET', 'GET');
  assert.equal(requests[0].options.credentials, 'omit');
  const headers = await readFile(new URL('_headers', dist), 'utf8');
  assert.ok(headers.split('\n').some(line => line.includes('connect-src') && line.includes(new URL(feed).origin)));
});

test('the observer fixture shows verified recovery, a new baseline and unpriced usage', async t => {
  const { document } = await mountStatus(t, () => json(phase4), { start: Date.parse(phase4.observed_at) + 1000 });
  await health(document, 'Degraded');
  const panel = [...document.querySelectorAll('section')].find(s => s.querySelector('h2')?.textContent.trim() === 'Incidents');
  assert.match(panel.textContent, /0 open at last check/);
  assert.match(panel.textContent, /6 min across 1 resolved/);
  panel.querySelector('summary').click();
  assert.ok(panel.querySelector('details').open);
  assert.match(panel.textContent, /Publication failed/);
  assert.match(panel.textContent, /Recovered in 6 min/);
  assert.match(document.querySelector('.model').textContent, /Building baseline/);
  assert.equal(document.querySelectorAll('.model .histogram li').length, 10);
  assert.match(document.querySelector('.resources').textContent, /Cost estimate unavailable/);
  assert.equal(document.querySelector('.resources tbody td').textContent, '4');
});

test('open duration stops at observation time and excludes unresolved incidents from the mean', async t => {
  const issue = { stage: 'monitoring', reason: 'monitor_source_unavailable', scheduled_at: null,
    detected_at: '2026-12-12T23:49:00Z', last_observed_at: phase4.observed_at, recovered_at: null };
  const feed = { ...phase4, incidents: [issue, ...phase4.incidents], health: 'unknown', reasons: [issue.reason] };
  const { document } = await mountStatus(t, () => json(feed), { start: Date.parse(phase4.observed_at) + 120_000 });
  await health(document, 'Unknown');
  const panel = [...document.querySelectorAll('section')].find(s => s.querySelector('h2')?.textContent.trim() === 'Incidents');
  assert.match(panel.textContent, /1 open at last check/);
  assert.match(panel.textContent, /Open for 3 min/);
  assert.match(panel.textContent, /6 min across 1 resolved/);
});

test('a loading status becomes Unknown on a first failure and can be retried in place', async t => {
  let rejectFirst;
  const pending = new Promise((_, reject) => { rejectFirst = reject; });
  let calls = 0;
  const { document, window } = await mountStatus(t, () => ++calls === 1 ? pending : json(operational));
  const main = document.querySelector('main.status-dashboard');
  await waitFor(() => calls === 1, 'Expected an initial public status request');
  assert.match(main.textContent, /Loading/i);
  assert.doesNotMatch(main.textContent, /Operational|Cached/);

  rejectFirst(new Error('fixture network failure'));
  await health(document, 'Unknown');
  assert.doesNotMatch(main.textContent, /Operational|Cached|fixture network failure/);
  const retry = button(main, 'Retry');
  assert.ok(retry);
  retry.focus();
  assert.equal(document.activeElement, retry);
  retry.click();
  await health(document, 'Operational');
  assert.equal(calls, 2);
  assert.equal(new URL(window.location.href).searchParams.get('view'), 'status');
  assert.equal(document.querySelector('main.status-dashboard'), main);
});

test('a failed refresh labels last-known evidence as cached and a focus refresh can recover', async t => {
  let response = json(operational);
  const { document, window, requests } = await mountStatus(t, () => response);
  await health(document, 'Operational');

  response = { ok: false, status: 503 };
  button(document, 'Refresh').click();
  await health(document, 'Unknown');
  const main = document.querySelector('main');
  assert.match(main.textContent, /Cached/i);
  assertTime(document, 'Last check', fixture.observed_at);
  assertTime(document, 'Last verified publication', fixture.last_verified.published_at);
  assert.match(main.textContent, new RegExp(fixture.last_verified.archive_count.toLocaleString('en-US')));
  assert.equal(requests.length, 2);

  response = json(operational);
  window.dispatchEvent(new window.Event('focus'));
  await health(document, 'Operational');
  assert.doesNotMatch(main.textContent, /Cached/i);
  assert.equal(requests.length, 3);
});

test('a previously operational observation expires in an open status view', async t => {
  const { document, window, requests, advanceTo } = await mountStatus(t, () => json(operational), { fakeTimers: true });
  await health(document, 'Operational');
  Object.defineProperty(document, 'visibilityState', { value: 'hidden' });
  document.dispatchEvent(new window.Event('visibilitychange'));
  advanceTo(Date.parse(fixture.expires_at) + 1);
  await health(document, 'Unknown');
  const main = document.querySelector('main');
  assert.match(main.textContent, /Expired/i);
  assertTime(document, 'Last check', fixture.observed_at);
  assert.match(main.textContent, /Historical performance/);
  assert.equal(requests.length, 1);
});

test('the five-minute refresh pauses while hidden and resumes when visible', async t => {
  const { document, window, requests, advanceTo } = await mountStatus(t, () => json(operational), { fakeTimers: true });
  await health(document, 'Operational');

  advanceTo(freshAt + 299_999);
  await delay(0);
  assert.equal(requests.length, 1);
  advanceTo(freshAt + 300_000);
  await waitFor(() => requests.length === 2 && button(document, 'Refresh'), 'Expected a poll after five minutes');

  let visibility = 'hidden';
  Object.defineProperty(document, 'visibilityState', { get: () => visibility });
  document.dispatchEvent(new window.Event('visibilitychange'));
  advanceTo(freshAt + 600_000);
  await delay(0);
  assert.equal(requests.length, 2);

  visibility = 'visible';
  document.dispatchEvent(new window.Event('visibilitychange'));
  await waitFor(() => requests.length === 3 && button(document, 'Refresh'), 'Expected a refresh on return to the status view');
});

test('a failed publication preserves the separately verified baseline', async t => {
  const failed = structuredClone(fixture);
  failed.health = 'failed';
  failed.reasons = ['publication_failed'];
  failed.latest_attempt.state = 'failed';
  failed.stages.publication = { ...failed.stages.publication, state: 'failed', reason: 'publication_failed' };
  failed.history.attempts[0].state = 'failed';
  failed.history.attempts[0].stages.publication = failed.stages.publication;
  failed.last_verified.published_at = failed.history.attempts[1].stages.publication.finished_at;
  failed.last_verified.collection_finished_at = failed.history.attempts[1].stages.collection.finished_at;
  const { document } = await mountStatus(t, () => json(failed));
  await health(document, 'Failed');
  assert.match(document.querySelector('main').textContent, /Publication failed/i);
  assertTime(document, 'Last verified publication', failed.last_verified.published_at);
  assert.ok(button(document, 'Refresh'));
});

test('malformed status data cannot block company research or archive replay', async t => {
  const malformed = { ...operational, expires_at: fixture.observed_at, reasons: ['fixture unpublished data'] };
  const { document, window, requests } = await mountStatus(t, () => json(malformed), { path: '/' });
  await waitFor(() => document.querySelector('#company')?.textContent === 'Apple Inc.', 'Expected company research');
  assert.equal(requests.some(({ url }) => url.href === feed), false);

  button(document, 'System Status').click();
  await health(document, 'Unknown');
  assert.equal(new URL(window.location.href).searchParams.get('view'), 'status');
  assert.ok(button(document, 'Retry'));
  assert.doesNotMatch(document.querySelector('main').textContent, /fixture unpublished data|Operational/);

  button(document, 'Archive replay').click();
  await waitFor(() => document.querySelector('article a[href^="https:"]'), 'Expected links from the built replay archive');
  assert.equal(new URL(window.location.href).searchParams.get('view'), 'replay');
  assert.match(document.querySelector('h1').textContent, /Historical news replay/);

  button(document, 'Company research').click();
  await waitFor(() => document.querySelector('#market #price'), 'Expected a rendered saved company research session');
  assert.equal(document.querySelector('#company').textContent, 'Apple Inc.');
  assert.equal(new URL(window.location.href).searchParams.has('view'), false);
  assert.equal(requests.filter(({ url }) => url.href === feed).length, 1);
});

test('changing the history window updates charts, reliability and attempts together', async t => {
  const { document } = await mountStatus(t, () => json(fixture));
  await health(document, 'Degraded');

  const radios = [...document.querySelectorAll('main input[type="radio"]')];
  assert.deepEqual(radios.map(radio => radio.labels[0].textContent.trim()), ['7 days', '30 days', '90 days']);
  assert.equal(radios[1].checked, true);
  const summaries = [...document.querySelectorAll('main details > summary')];
  const volume = summaries.find(node => node.textContent.trim() === 'View volume table');
  const latency = summaries.find(node => node.textContent.trim() === 'View latency table');
  const attempts = () => [...document.querySelectorAll('details[data-attempt]')];
  volume.click();
  latency.click();
  function checkWindow(days) {
    const range = fixture.ranges[days];
    const expectedDaily = fixture.daily.filter(day => range.start_date <= day.date && day.date <= range.end_date);
    for (const summary of [volume, latency]) {
      assert.equal(summary.parentElement.open, true);
      const dates = [...summary.parentElement.querySelectorAll('tbody time')].map(node => node.getAttribute('datetime'));
      assert.deepEqual(dates, expectedDaily.map(day => day.date));
    }
    assert.equal(volume.parentElement.parentElement.querySelectorAll('svg rect').length,
      expectedDaily.filter(day => day.new_articles !== null).length);
    assert.equal(latency.parentElement.parentElement.querySelectorAll('svg circle').length,
      expectedDaily.flatMap(day => [day.latency.median_s, day.latency.p95_s]).filter(value => value !== null).length);
    assert.equal(document.querySelector('h2.health-state').textContent.trim(), 'Degraded');
  }
  checkWindow(30);
  const classification = () => document.querySelectorAll('.metric-grid .metric')[2].textContent;
  assert.match(classification(), /Partial history/);
  assert.match(classification(), /3,717 of 3,717 new articles scored/);
  assert.match(volume.parentElement.textContent, /Not available/);
  assert.match(attempts()[0].querySelector('summary').textContent, /Attempt #22/);
  assert.ok(attempts().some(node => /Manual/i.test(node.querySelector('summary').textContent)));
  attempts()[0].querySelector('summary').click();
  assert.equal(attempts()[0].open, true);
  assert.match(attempts()[0].textContent, /Retries/);

  radios[0].focus();
  assert.equal(document.activeElement, radios[0]);
  radios[0].click();
  await waitFor(() => attempts().length === 6, 'Expected only attempts from the last seven New York dates');
  checkWindow(7);
  assert.doesNotMatch(classification(), /Partial history/);
  assert.match(classification(), /2,953 of 2,953 new articles scored/);
  assert.match(document.querySelector('main').textContent, /6 of 6/);

  radios[2].click();
  await waitFor(() => attempts().length === 22, 'Expected all available attempts within 90 days');
  checkWindow(90);
  assert.match(classification(), /Partial history/);
  assert.match(document.querySelector('main').textContent, /11 of 18/);
});

test('empty history has an explicit explanation while the current status remains visible', async t => {
  const empty = {
    ...fixture, daily: [], history: { attempts: [], slots: [] }, latest_attempt: null,
    health: 'unknown', reasons: ['verified_baseline_unavailable'],
    last_verified: { collection_finished_at: null, published_at: null, unchanged_checked_at: null, archive_count: null },
  };
  const { document } = await mountStatus(t, () => json(empty));
  await health(document, 'Unknown');
  assert.match(document.querySelector('main').textContent, /No refresh attempts or scheduled slot records/i);
  assert.ok(button(document, 'Refresh'));
});
