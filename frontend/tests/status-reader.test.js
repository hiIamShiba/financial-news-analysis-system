import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { createStatusReader, reasonText, STATUS_URL } from '../src/lib/status.js';

const fixture = JSON.parse(await readFile(new URL('./fixtures/status.json', import.meta.url), 'utf8'));
const observed = Date.parse(fixture.observed_at) + 1;
const expiry = Date.parse(fixture.expires_at) + 1;
const FIVE_MINUTES = 5 * 60 * 1000;

function success(payload = fixture) {
  return { ok: true, json: async () => structuredClone(payload) };
}

function setup(t, now = observed) {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now });
  globalThis.document = new EventTarget();
  document.visibilityState = 'visible';
  globalThis.window = new EventTarget();
  const states = [];
  const reader = createStatusReader(state => states.push(state));
  t.after(() => {
    reader.stop();
    delete globalThis.document;
    delete globalThis.window;
  });
  return { reader, states, current: () => states.at(-1) };
}

test('loads the sanitized v1 snapshot through the anonymous status endpoint', async t => {
  const { reader, states, current } = setup(t);
  t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, STATUS_URL);
    assert.equal(options.credentials, 'omit');
    assert.equal(options.cache, 'no-store');
    assert.equal(options.redirect, 'error');
    assert.ok(options.signal instanceof AbortSignal);
    return success();
  });

  await reader.start();
  assert.deepEqual(states[0], { snapshot: null, loading: true, failed: false, expired: false });
  assert.deepEqual(current(), { snapshot: fixture, loading: false, failed: false, expired: false });
  assert.match(reasonText('snapshot_unchanged'), /no change to publish/i);
  assert.match(reasonText('blocked_by_classification'), /waiting for classification/i);
  assert.match(reasonText('research_skipped'), /research was skipped/i);
  assert.equal(reasonText('<private field>'), 'No further details are available.');
});

test('rejects malformed or non-public data while retaining the last accepted snapshot', async t => {
  const { reader, current } = setup(t);
  let response = success();
  t.mock.method(globalThis, 'fetch', async () => response);
  await reader.start();
  const accepted = current().snapshot;

  const changes = [
    snapshot => { snapshot.schema_version = 2; },
    snapshot => { snapshot.expires_at = '2026-02-30T08:00:00Z'; },
    snapshot => { snapshot.observed_at = new Date(observed + 61_000).toISOString(); },
    snapshot => { snapshot.reasons = ['unexpected_private_details']; },
    snapshot => { snapshot.history.attempts[0].stages.collection.counts.private_log = 'private'; },
    snapshot => { snapshot.ranges['7'].scheduled.rate = 2; },
    snapshot => { snapshot.ranges['30'].classification.new_articles = -1; },
    snapshot => { snapshot.daily[0].latency = null; },
    snapshot => { snapshot.health = 'operational'; snapshot.stages.scheduler.state = 'failed'; },
  ];
  for (const change of changes) {
    const malformed = structuredClone(fixture);
    change(malformed);
    response = success(malformed);
    await reader.refresh();
    assert.equal(current().failed, true);
    assert.strictEqual(current().snapshot, accepted);
  }

  response = { ok: true, json: async () => { throw new SyntaxError('Unexpected HTML'); } };
  await reader.refresh();
  assert.equal(current().failed, true);
  assert.strictEqual(current().snapshot, accepted);

  response = success();
  const retry = reader.refresh();
  assert.equal(current().loading, true);
  assert.equal(current().failed, true);
  await retry;
  assert.deepEqual(current(), { snapshot: accepted, loading: false, failed: false, expired: false });
});

test('invalid optional evidence fails closed and retains the previous observation', async t => {
  const sample = JSON.parse(await readFile(new URL('./fixtures/status-phase4.json', import.meta.url), 'utf8'));
  const { reader, current } = setup(t, Date.parse(sample.observed_at) + 60_000);
  let payload = sample;
  t.mock.method(globalThis, 'fetch', async () => success(payload));
  await reader.start();
  assert.deepEqual(current().snapshot, sample);
  for (const alter of [
    row => { row.incidents[0].reference = 'private'; },
    row => { row.incidents[0].reason = 'research_failed'; },
    row => { row.incidents[0].recovered_at = '2026-12-13T00:00:00Z'; },
    row => { row.incidents.push(row.incidents[0]); },
    row => { row.resources.attempts[0].sequence = 999; },
    row => { row.resources.attempts[0].outcome = 'failed'; },
    row => { row.resources.account = 'private'; },
    row => { row.model.day = '2026-12-13'; },
    row => { row.model.revisions[0].state = 'review'; },
  ]) {
    payload = structuredClone(sample);
    payload.observed_at = '2026-12-12T23:52:30Z';
    payload.resources.period_end_at = payload.observed_at;
    alter(payload);
    await reader.refresh();
    assert.equal(current().failed, true);
    assert.deepEqual(current().snapshot, sample);
  }
});

test('preserves the observation and its original expiry after failed, older, and changed duplicate responses', async t => {
  const { reader, current } = setup(t);
  let response = success();
  t.mock.method(globalThis, 'fetch', async () => response);
  await reader.start();
  const accepted = current().snapshot;

  response = { ok: false, status: 503 };
  await reader.refresh();
  assert.equal(current().failed, true);
  assert.strictEqual(current().snapshot, accepted);

  response = success({ ...fixture, observed_at: new Date(observed - 60 * 1000).toISOString(),
    expires_at: new Date(expiry - 60 * 1000).toISOString() });
  await reader.refresh();
  assert.equal(current().failed, true);
  assert.strictEqual(current().snapshot, accepted);

  response = success({ ...fixture, expires_at: new Date(expiry - 1000).toISOString() });
  await reader.refresh();
  assert.equal(current().failed, true);
  assert.strictEqual(current().snapshot, accepted);

  document.visibilityState = 'hidden';
  document.dispatchEvent(new Event('visibilitychange'));
  t.mock.timers.tick(expiry - observed - 1);
  assert.equal(current().expired, false);
  t.mock.timers.tick(1);
  assert.equal(current().expired, true);
  assert.strictEqual(current().snapshot, accepted);
});

test('retains expired history and cannot revive it with a duplicate after the clock goes backward', async t => {
  const { reader, current } = setup(t, expiry);
  t.mock.method(globalThis, 'fetch', async () => success());
  await reader.start();
  assert.deepEqual(current(), { snapshot: fixture, loading: false, failed: false, expired: true });
  t.mock.timers.setTime(observed);
  await reader.refresh();
  assert.deepEqual(current(), { snapshot: fixture, loading: false, failed: false, expired: true });
});

test('validates the published expiry against the check cadence and New York startup deadline', async t => {
  const { reader, current } = setup(t, Date.parse('2027-03-15T02:30:00Z'));
  let response;
  t.mock.method(globalThis, 'fetch', async () => response);

  const beforeRun = { ...fixture, observed_at: '2027-03-14T22:00:00Z',
    expires_at: '2027-03-14T22:45:00Z', next_due_at: '2027-03-14T22:30:00Z' };
  response = success(beforeRun);
  await reader.start();
  assert.equal(current().failed, false);

  const runWindow = { ...fixture, observed_at: '2027-03-14T23:00:00Z',
    expires_at: '2027-03-14T23:30:01Z', next_due_at: '2027-03-15T22:30:00Z' };
  response = success(runWindow);
  await reader.refresh();
  assert.equal(current().failed, true);
  assert.equal(current().snapshot.observed_at, beforeRun.observed_at);

  const hourlyWindow = { ...runWindow, observed_at: '2027-03-15T00:00:00Z', expires_at: '2027-03-15T02:00:00Z' };
  response = success(hourlyWindow);
  await reader.refresh();
  assert.equal(current().failed, false);
  assert.equal(current().snapshot.observed_at, hourlyWindow.observed_at);
});

test('polls every five minutes while visible and coalesces foreground and manual refreshes', async t => {
  const { reader } = setup(t);
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => success());
  await reader.start();

  t.mock.timers.tick(FIVE_MINUTES - 1);
  assert.equal(fetchMock.mock.callCount(), 1);
  t.mock.timers.tick(1);
  await Promise.resolve();
  assert.equal(fetchMock.mock.callCount(), 2);
  await reader.refresh();

  document.visibilityState = 'hidden';
  document.dispatchEvent(new Event('visibilitychange'));
  window.dispatchEvent(new Event('focus'));
  t.mock.timers.tick(FIVE_MINUTES);
  await Promise.resolve();
  assert.equal(fetchMock.mock.callCount(), 2);

  document.visibilityState = 'visible';
  document.dispatchEvent(new Event('visibilitychange'));
  window.dispatchEvent(new Event('focus'));
  await reader.refresh();
  assert.equal(fetchMock.mock.callCount(), 3);

  window.dispatchEvent(new Event('focus'));
  await reader.refresh();
  assert.equal(fetchMock.mock.callCount(), 4);
});

test('reports an unavailable initial request and retries after the request times out', async t => {
  const { reader, current } = setup(t);
  let requests = 0;
  const fetchMock = t.mock.method(globalThis, 'fetch', async (_url, { signal }) => {
    requests += 1;
    if (requests > 1) return success();
    await new Promise((_, reject) => signal.addEventListener('abort', () => reject(signal.reason), { once: true }));
  });

  const start = reader.start();
  await Promise.resolve();
  t.mock.timers.tick(15 * 1000);
  await start;
  assert.equal(fetchMock.mock.calls[0].arguments[1].signal.aborted, true);
  assert.deepEqual(current(), { snapshot: null, loading: false, failed: true, expired: false });
  await reader.refresh();
  assert.deepEqual(current(), { snapshot: fixture, loading: false, failed: false, expired: false });
});

test('aborts requests on stop and discards their late responses after restarting', async t => {
  const { reader, states, current } = setup(t);
  let resolveFirst;
  let requests = 0;
  const fetchMock = t.mock.method(globalThis, 'fetch', async () => {
    requests += 1;
    if (requests === 1) return new Promise(resolve => { resolveFirst = resolve; });
    return success();
  });

  const first = reader.start();
  await Promise.resolve();
  reader.stop();
  assert.equal(fetchMock.mock.calls[0].arguments[1].signal.aborted, true);
  window.dispatchEvent(new Event('focus'));
  document.dispatchEvent(new Event('visibilitychange'));
  t.mock.timers.tick(FIVE_MINUTES);
  assert.equal(fetchMock.mock.callCount(), 1);
  await reader.start();
  const accepted = current().snapshot;
  const count = states.length;
  resolveFirst({ ok: false });
  await first;
  assert.strictEqual(current().snapshot, accepted);
  assert.equal(states.length, count);
});

test('allows up to 60 seconds of lagging browser clock skew and rejects larger future timestamps', async t => {
  const skewStart = Date.parse(fixture.observed_at) - 30_000;
  const { reader, current } = setup(t, skewStart);
  t.mock.method(globalThis, 'fetch', async () => success());
  await reader.start();
  assert.equal(current().failed, false);
  assert.deepEqual(current().snapshot, fixture);
});

test('rejects snapshots more than 60 seconds ahead of the browser clock', async t => {
  const { reader, current } = setup(t, Date.parse(fixture.observed_at) - 61_000);
  t.mock.method(globalThis, 'fetch', async () => success());
  await reader.start();
  assert.equal(current().failed, true);
  assert.equal(current().snapshot, null);
});
