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

test('quote endpoint rejects unknown tickers with 400 and normalizes aliases without credential leakage', async () => {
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

  const badRes = await handler(
    new Request('http://localhost/api/quote?ticker=UNKNOWN'),
    { FINNHUB_API_KEY: 'top-secret-key' },
  );
  assert.equal(badRes.status, 400);
  const badBody = await badRes.json();
  assert.equal(badBody.status, 'unavailable');
  assert.equal(badBody.covered_tickers.length, 15);
  assert.ok(!JSON.stringify(badBody).includes('top-secret-key'));

  const aliasRes = await handler(
    new Request('http://localhost/api/quote?ticker=BRK.B'),
    { FINNHUB_API_KEY: 'top-secret-key' },
  );
  assert.equal(aliasRes.status, 200);
  const aliasBody = await aliasRes.json();
  assert.equal(aliasBody.ticker, 'BRK-B');
  assert.equal(aliasBody.status, 'ok');
  assert.equal(seenUrls[0], 'https://finnhub.io/api/v1/quote?symbol=BRK.B');
  assert.ok(!seenUrls[0].includes('top-secret-key'));
  assert.equal(seenHeaders[0]['X-Finnhub-Token'], 'top-secret-key');

  // Subsequent BRK-B hits the same normalized cache without calling upstream again.
  const cachedRes = await handler(
    new Request('http://localhost/api/quote?ticker=BRK-B'),
    { FINNHUB_API_KEY: 'top-secret-key' },
  );
  assert.equal(cachedRes.status, 200);
  assert.equal(seenUrls.length, 1);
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

  const cfRes = await onRequestGet({
    request: new Request('https://example.pages.dev/api/quote?ticker=AAPL'),
    env: {},
  });
  assert.equal(cfRes.status, 200);
  const body = await cfRes.json();
  assert.equal(body.ticker, 'AAPL');
  assert.equal(body.status, 'unavailable');
});
