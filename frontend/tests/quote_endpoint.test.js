import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';
import { createQuoteHandler, detectMarketSession } from '../lib/quote-handler.js';
import { onRequestGet } from '../functions/api/quote.js';

const securities = JSON.parse(
  readFileSync(new URL('../../data/reference/securities.json', import.meta.url), 'utf8'),
);

// 2026-12-04T11:00:00-05:00 (regular NY trading hours)
const REGULAR_MS = Date.parse('2026-12-04T16:00:00Z');

test('quote endpoint computes 100 -> 102.50 before rounding, plus down and flat moves', async () => {
  const cases = [
    { ticker: 'AAPL', c: 102.5, pc: 100, change: 2.5, changePct: 2.5, status: 'ok' },
    { ticker: 'NVDA', c: 96.25, pc: 100, change: -3.75, changePct: -3.75, status: 'ok' },
    { ticker: 'MSFT', c: 100, pc: 100, change: 0, changePct: 0, status: 'ok' },
    { ticker: 'GOOGL', c: 100.004, pc: 100, change: 0.004, changePct: 0.004, status: 'ok' },
  ];

  for (const item of cases) {
    const handler = createQuoteHandler({
      securities,
      nowFn: () => REGULAR_MS,
      fetchImpl: async () => new Response(JSON.stringify({ c: item.c, pc: item.pc, t: Math.floor(REGULAR_MS / 1000) }), { status: 200 }),
    });
    const res = await handler(
      new Request(`http://localhost/api/quote?ticker=${item.ticker}`),
      { FINNHUB_API_KEY: 'secret-token-never-echoed' },
    );
    assert.equal(res.status, 200);
    assert.equal(res.headers.get('x-content-type-options'), 'nosniff');
    assert.equal(res.headers.get('x-frame-options'), 'DENY');
    assert.equal(res.headers.get('referrer-policy'), 'no-referrer');
    const body = await res.json();
    assert.deepEqual(Object.keys(body).sort(), [
      'change', 'change_pct', 'currency', 'delay_minutes', 'fetched_at',
      'observed_at', 'previous_close', 'price', 'session', 'status', 'ticker',
    ]);
    assert.equal(body.ticker, item.ticker);
    assert.equal(body.status, item.status);
    assert.equal(body.change, item.change);
    assert.equal(body.change_pct, item.changePct);
    assert.equal(body.currency, 'USD');
    assert.equal(body.session, 'regular');
    assert.equal(body.delay_minutes, null);
    assert.ok(!JSON.stringify(body).includes('secret-token-never-echoed'));
  }
});

test('quote endpoint rejects unknown/oversized tickers with 400 without reflection and normalizes aliases', async () => {
  const seenUrls = [];
  const seenHeaders = [];
  const handler = createQuoteHandler({
    securities,
    nowFn: () => REGULAR_MS,
    fetchImpl: async (url, init) => {
      seenUrls.push(String(url));
      seenHeaders.push(init.headers);
      return new Response(JSON.stringify({ c: 472.5, pc: 470, t: Math.floor(REGULAR_MS / 1000) }), { status: 200 });
    },
  });

  const xssAttempt = '<script>alert(1)</script>';
  const badRes = await handler(
    new Request(`http://localhost/api/quote?ticker=${encodeURIComponent(xssAttempt)}`),
    { FINNHUB_API_KEY: 'top-secret-key' },
  );
  assert.equal(badRes.status, 400);
  const badBody = await badRes.json();
  assert.equal(badBody.status, 'unavailable');
  assert.equal(badBody.covered_tickers.length, 15);
  assert.ok(!JSON.stringify(badBody).includes('script'));
  assert.ok(!JSON.stringify(badBody).includes('top-secret-key'));

  const oversized = 'A'.repeat(200);
  const bigRes = await handler(
    new Request(`http://localhost/api/quote?ticker=${oversized}`),
    { FINNHUB_API_KEY: 'top-secret-key' },
  );
  assert.equal(bigRes.status, 400);

  const aliasRes = await handler(
    new Request('http://localhost/api/quote?ticker=BRK.B&cb=ignore-me'),
    { FINNHUB_API_KEY: 'top-secret-key' },
  );
  assert.equal(aliasRes.status, 200);
  const aliasBody = await aliasRes.json();
  assert.equal(aliasBody.ticker, 'BRK-B');
  assert.equal(aliasBody.status, 'ok');
  assert.equal(seenUrls[0], 'https://finnhub.io/api/v1/quote?symbol=BRK.B');
  assert.ok(!seenUrls[0].includes('top-secret-key'));
  assert.equal(seenHeaders[0]['X-Finnhub-Token'], 'top-secret-key');

  // Subsequent BRK-B with cache-busting param hits the same normalized cache without calling upstream again.
  const cachedRes = await handler(
    new Request('http://localhost/api/quote?ticker=BRK-B&cb=99999'),
    { FINNHUB_API_KEY: 'top-secret-key' },
  );
  assert.equal(cachedRes.status, 200);
  assert.equal(cachedRes.headers.get('x-quote-cache'), 'HIT');
  assert.equal(seenUrls.length, 1);
});

test('quote endpoint blocks cross-origin abuse with 403 and enforces per-IP limits & single-flight dedup', async () => {
  let upstreamCalls = 0;
  let releaseUpstream;
  const gate = new Promise(resolve => { releaseUpstream = resolve; });

  const handler = createQuoteHandler({
    securities,
    nowFn: () => REGULAR_MS,
    perIpRateLimitMax: 5,
    fetchImpl: async () => {
      upstreamCalls++;
      await gate;
      return new Response(JSON.stringify({ c: 150, pc: 148, t: Math.floor(REGULAR_MS / 1000) }), { status: 200 });
    },
  });

  // Cross-origin request rejected
  const crossRes = await handler(
    new Request('https://example.pages.dev/api/quote?ticker=AAPL', {
      headers: { Origin: 'https://evil.attacker' },
    }),
    { FINNHUB_API_KEY: 'k' },
  );
  assert.equal(crossRes.status, 403);
  assert.equal(crossRes.headers.get('access-control-allow-origin'), null);

  // 4 concurrent same-origin misses from different IPs share 1 upstream call
  const pList = [1, 2, 3, 4].map(i =>
    handler(
      new Request('https://example.pages.dev/api/quote?ticker=AAPL', {
        headers: { Origin: 'https://example.pages.dev', 'CF-Connecting-IP': `198.51.100.${i}` },
      }),
      { FINNHUB_API_KEY: 'k' },
    ),
  );
  releaseUpstream();
  const responses = await Promise.all(pList);
  assert.equal(upstreamCalls, 1);
  for (const res of responses) {
    assert.equal(res.status, 200);
    assert.equal((await res.json()).price, 150);
  }

  // Per-IP limiter blocks burst from a single IP (perIpRateLimitMax=5)
  for (let i = 0; i < 5; i++) {
    const r = await handler(
      new Request('https://example.pages.dev/api/quote?ticker=AAPL', {
        headers: { 'CF-Connecting-IP': '203.0.113.9' },
      }),
      { FINNHUB_API_KEY: 'k' },
    );
    assert.equal(r.status, 200);
  }
  const blocked = await handler(
    new Request('https://example.pages.dev/api/quote?ticker=AAPL', {
      headers: { 'CF-Connecting-IP': '203.0.113.9' },
    }),
    { FINNHUB_API_KEY: 'k' },
  );
  assert.equal(blocked.status, 200);
  const blockedBody = await blocked.json();
  assert.equal(blockedBody.status, 'stale');
  assert.equal(blockedBody.rate_limited, true);
  assert.match(blockedBody.notice, /Too many live quote requests/);
});

test('quote endpoint rotates backup keys on 429 and enters cooldown when all keys are rate-limited', async () => {
  let now = REGULAR_MS;
  const seenKeys = [];
  let force429 = false;

  const handler = createQuoteHandler({
    securities,
    nowFn: () => now,
    cacheTtlMs: 300_000,
    fetchImpl: async (_url, init) => {
      const key = init.headers['X-Finnhub-Token'];
      seenKeys.push(key);
      if (key === 'primary-key' || force429) {
        return new Response('rate limit', { status: 429, headers: { 'Retry-After': '45' } });
      }
      return new Response(JSON.stringify({ c: 210, pc: 200, t: Math.floor(now / 1000) }), { status: 200 });
    },
  });

  // Primary 429 automatically rotates to backup key
  const okRes = await handler(
    new Request('http://localhost/api/quote?ticker=AAPL'),
    { FINNHUB_API_KEY: 'primary-key', FINNHUB_API_KEY_BACKUP: 'backup-key' },
  );
  assert.equal(okRes.status, 200);
  assert.deepEqual(seenKeys, ['primary-key', 'backup-key']);
  const okBody = await okRes.json();
  assert.equal(okBody.price, 210);

  // When all keys return 429 on MSFT (uncached), return 429 with Retry-After and friendly notice
  force429 = true;
  const msft429 = await handler(
    new Request('http://localhost/api/quote?ticker=MSFT'),
    { FINNHUB_API_KEY: 'primary-key', FINNHUB_API_KEY_BACKUP: 'backup-key' },
  );
  assert.equal(msft429.status, 429);
  assert.equal(msft429.headers.get('retry-after'), '45');
  const msftBody = await msft429.json();
  assert.equal(msftBody.rate_limited, true);
  assert.equal(msftBody.retry_after_seconds, 45);
  assert.match(msftBody.notice, /rate limit reached/i);

  // Subsequent request during cooldown does NOT call upstream Finnhub again
  const callsBefore = seenKeys.length;
  const nvdaCooldown = await handler(
    new Request('http://localhost/api/quote?ticker=NVDA'),
    { FINNHUB_API_KEY: 'primary-key', FINNHUB_API_KEY_BACKUP: 'backup-key' },
  );
  assert.equal(nvdaCooldown.status, 429);
  assert.equal(seenKeys.length, callsBefore);
});

test('quote endpoint isolates cache by ticker, enforces rate limits, and handles nonpositive pc & timeouts', async () => {
  let now = REGULAR_MS;
  let fetchCount = 0;
  let failNext = false;

  const handler = createQuoteHandler({
    securities,
    nowFn: () => now,
    cacheTtlMs: 300_000,
    rateLimitMax: 2,
    rateLimitWindowMs: 60_000,
    perIpRateLimitMax: 20,
    timeoutMs: 50,
    fetchImpl: async (url, init) => {
      fetchCount++;
      if (failNext) {
        return new Promise((_, reject) => {
          init.signal.addEventListener('abort', () => reject(init.signal.reason || new Error('Aborted')));
        });
      }
      if (String(url).includes('AAPL')) {
        return new Response(JSON.stringify({ c: 102.5, pc: 100, t: Math.floor(now / 1000) }), { status: 200 });
      }
      if (String(url).includes('MSFT')) {
        return new Response(JSON.stringify({ c: 425, pc: 0, t: Math.floor(now / 1000) }), { status: 200 });
      }
      return new Response(JSON.stringify({ c: 175, pc: 180, t: Math.floor(now / 1000) }), { status: 200 });
    },
  });

  // Key-free request returns unavailable without erroring
  const noKey = await handler(new Request('http://localhost/api/quote?ticker=AAPL'), {});
  assert.equal(noKey.status, 200);
  assert.equal((await noKey.json()).status, 'unavailable');

  // Seed AAPL
  const aapl = await (await handler(new Request('http://localhost/api/quote?ticker=AAPL'), { FINNHUB_API_KEY: 'k' })).json();
  assert.equal(aapl.price, 102.5);
  assert.equal(aapl.status, 'ok');

  // Nonpositive pc for MSFT -> unavailable and NOT shared with AAPL cache
  const msft = await (await handler(new Request('http://localhost/api/quote?ticker=MSFT'), { FINNHUB_API_KEY: 'k' })).json();
  assert.equal(msft.ticker, 'MSFT');
  assert.equal(msft.status, 'unavailable');
  assert.equal(msft.price, null);

  // Third upstream fetch within 60s hits rateLimitMax=2 -> HTTP 429
  const nvdaRate = await handler(new Request('http://localhost/api/quote?ticker=NVDA'), { FINNHUB_API_KEY: 'k' });
  assert.equal(nvdaRate.status, 429);
  assert.equal(fetchCount, 2);

  // Advance past TTL and rate window, then simulate timeout -> AAPL returns stale, NVDA returns unavailable
  now += 400_000;
  failNext = true;
  const aaplStale = await (await handler(new Request('http://localhost/api/quote?ticker=AAPL'), { FINNHUB_API_KEY: 'k' })).json();
  assert.equal(aaplStale.status, 'stale');
  assert.equal(aaplStale.price, 102.5);

  const nvdaTimeout = await (await handler(new Request('http://localhost/api/quote?ticker=NVDA'), { FINNHUB_API_KEY: 'k' })).json();
  assert.equal(nvdaTimeout.status, 'unavailable');
  assert.equal(nvdaTimeout.price, null);
});

test('market session detection and Cloudflare Pages Function wrapper work cleanly', async () => {
  assert.equal(detectMarketSession(Date.parse('2026-12-04T13:00:00Z')), 'pre_market');  // 08:00 ET
  assert.equal(detectMarketSession(Date.parse('2026-12-04T16:00:00Z')), 'regular');     // 11:00 ET
  assert.equal(detectMarketSession(Date.parse('2026-12-04T22:00:00Z')), 'after_hours'); // 17:00 ET
  assert.equal(detectMarketSession(Date.parse('2026-12-05T02:00:00Z')), 'closed');      // 21:00 ET Fri
  assert.equal(detectMarketSession(Date.parse('2026-11-26T16:00:00Z')), 'closed');      // Thanksgiving
  assert.equal(detectMarketSession(Date.parse('2026-12-05T16:00:00Z')), 'weekend');     // Saturday

  assert.equal(detectMarketSession(Date.parse('2026-11-27T17:59:00Z')), 'regular');
  assert.equal(detectMarketSession(Date.parse('2026-11-27T18:00:00Z')), 'after_hours');
  assert.equal(detectMarketSession(Date.parse('2027-12-31T16:00:00Z')), 'regular');

  const cfRes = await onRequestGet({
    request: new Request('https://example.pages.dev/api/quote?ticker=AAPL'),
    env: {},
  });
  assert.equal(cfRes.status, 200);
  const body = await cfRes.json();
  assert.equal(body.ticker, 'AAPL');
  assert.equal(body.status, 'unavailable');

  // Empty string input must not coerce to 0
  const { computeDailyMove } = await import('../lib/quote-handler.js');
  assert.equal(computeDailyMove('', 100).status, 'unavailable');
  assert.equal(computeDailyMove(' ', 100).status, 'unavailable');
});

test('quote endpoint rotates backup keys on 401/500 and edge cache hit enforces Origin check', async () => {
  const seenKeys = [];
  const handler = createQuoteHandler({
    securities,
    nowFn: () => REGULAR_MS,
    fetchImpl: async (_url, init) => {
      const key = init.headers['X-Finnhub-Token'];
      seenKeys.push(key);
      if (key === 'revoked') return new Response('unauthorized', { status: 401 });
      if (key === 'flaky') return new Response('err', { status: 502 });
      return new Response(JSON.stringify({ c: 120, pc: 100, t: Math.floor(REGULAR_MS / 1000) }), { status: 200 });
    },
  });
  const ok = await handler(
    new Request('http://localhost/api/quote?ticker=AAPL'),
    { FINNHUB_API_KEYS: 'revoked,flaky,good' },
  );
  assert.equal(ok.status, 200);
  assert.deepEqual(seenKeys, ['revoked', 'flaky', 'good']);

  // Simulate Cloudflare caches.default HIT: cross-origin MUST still receive 403
  const prevCaches = globalThis.caches;
  const store = new Map();
  globalThis.caches = {
    default: {
      match: async req => store.get(req.url)?.clone(),
      put: async (req, res) => { store.set(req.url, res.clone()); },
    },
  };
  try {
    store.set(
      'https://quote-cache.internal/api/quote?ticker=AAPL',
      new Response(JSON.stringify({ ticker: 'AAPL', price: 120, status: 'ok' }), { status: 200 }),
    );
    const blocked = await onRequestGet({
      request: new Request('https://example.pages.dev/api/quote?ticker=AAPL', {
        headers: { Origin: 'https://evil.attacker' },
      }),
      env: {},
    });
    assert.equal(blocked.status, 403);

    const allowed = await onRequestGet({
      request: new Request('https://example.pages.dev/api/quote?ticker=AAPL', {
        headers: { Origin: 'https://example.pages.dev' },
      }),
      env: {},
    });
    assert.equal(allowed.status, 200);
    assert.equal(allowed.headers.get('x-quote-cache'), 'EDGE-HIT');
  } finally {
    globalThis.caches = prevCaches;
  }
});

test('edge cache miss charges per-IP rate limit only once', async () => {
  const limited = createQuoteHandler({
    securities,
    nowFn: () => REGULAR_MS,
    perIpRateLimitMax: 1,
    perIpWindowMs: 60_000,
    fetchImpl: async () => new Response(JSON.stringify({ c: 120, pc: 100, t: Math.floor(REGULAR_MS / 1000) }), { status: 200 }),
  });
  const req1 = new Request('https://example.pages.dev/api/quote?ticker=AAPL', {
    headers: { 'CF-Connecting-IP': '198.51.100.42' },
  });
  assert.equal(limited.checkAccess(req1, {}), null);
  const res1 = await limited(req1, { FINNHUB_API_KEY: 'ok' }, { skipAccessCheck: true });
  assert.equal(res1.status, 200);

  const req2 = new Request('https://example.pages.dev/api/quote?ticker=MSFT', {
    headers: { 'CF-Connecting-IP': '198.51.100.42' },
  });
  const denied = limited.checkAccess(req2, {});
  assert.equal(denied?.status, 429);

  // Also test with perIpRateLimitMax: 2: two requests allowed, third denied.
  const limited2 = createQuoteHandler({
    securities,
    nowFn: () => REGULAR_MS,
    perIpRateLimitMax: 2,
    perIpWindowMs: 60_000,
    fetchImpl: async () => new Response(JSON.stringify({ c: 120, pc: 100, t: Math.floor(REGULAR_MS / 1000) }), { status: 200 }),
  });
  for (let i = 0; i < 2; i++) {
    const req = new Request('https://example.pages.dev/api/quote?ticker=MSFT', {
      headers: { 'CF-Connecting-IP': '198.51.100.43' },
    });
    assert.equal(limited2.checkAccess(req, {}), null);
    const res = await limited2(req, { FINNHUB_API_KEY: 'ok' }, { skipAccessCheck: true });
    assert.equal(res.status, 200);
  }
  const denied3 = limited2.checkAccess(
    new Request('https://example.pages.dev/api/quote?ticker=NVDA', {
      headers: { 'CF-Connecting-IP': '198.51.100.43' },
    }),
    {},
  );
  assert.equal(denied3?.status, 429);

  // Also exercise onRequestGet end-to-end on an edge cache miss.
  const prevCaches = globalThis.caches;
  globalThis.caches = {
    default: {
      match: async () => undefined,
      put: async () => {},
    },
  };
  try {
    const missRes = await onRequestGet({
      request: new Request('https://example.pages.dev/api/quote?ticker=AAPL', {
        headers: { 'CF-Connecting-IP': '198.51.100.99' },
      }),
      env: {},
    });
    assert.equal(missRes.status, 200);
  } finally {
    globalThis.caches = prevCaches;
  }
});
