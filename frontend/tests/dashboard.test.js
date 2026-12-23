import assert from 'node:assert/strict';
import { mkdtemp, mkdir, readFile, readdir, rm, writeFile } from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { JSDOM } from 'jsdom';
import { loadResearchAssets } from '../vite.config.js';
import { resolveResearchPath } from '../src/lib/research.js';

test('built site contains the indexed research sessions and excludes the retired prototype', async () => {
  const dist = new URL('../dist/', import.meta.url);
  assert.ok(!(await readdir(dist)).includes('prototype'));
  const root = new URL('research/v1/', dist);
  const tickers = await readdir(root);
  assert.ok(tickers.includes('AAPL'));
  for (const ticker of tickers) {
    const index = JSON.parse(await readFile(new URL(`${ticker}/index.json`, root), 'utf8'));
    assert.equal(index.ticker, ticker);
    const expectedBundles = [];
    for (const session of index.sessions) {
      const asset = resolveResearchPath(ticker, session.path).slice(1);
      const report = JSON.parse(await readFile(new URL(asset, dist), 'utf8'));
      assert.equal(report.ticker, ticker, asset);
      assert.equal(report.bundle_id, session.bundle_id, asset);
      assert.equal(report.session_date, session.session_date, asset);
      assert.equal(report.collection_at ?? null, session.collection_at, asset);
      expectedBundles.push(path.posix.basename(asset));
    }
    const actualBundles = (await readdir(new URL(`${ticker}/bundles/`, root))).sort();
    assert.deepEqual(actualBundles, expectedBundles.sort(), ticker);
  }
});

function makeObservations(ticker, startPrice, endPrice) {
  const dates = [
    '2026-11-05', '2026-11-06', '2026-11-09', '2026-11-10', '2026-11-11',
    '2026-11-12', '2026-11-13', '2026-11-16', '2026-11-17', '2026-11-18',
    '2026-11-19', '2026-11-20', '2026-11-23', '2026-11-24', '2026-11-25',
    '2026-11-27', '2026-11-30', '2026-12-01', '2026-12-02', '2026-12-03',
    '2026-12-04',
  ];
  return dates.map((sessionDate, idx) => {
    let close = startPrice + idx * 0.5;
    if (sessionDate === '2026-11-27') close = 100;
    if (sessionDate === '2026-12-04') close = endPrice;
    return {
      id: `px:${ticker}:${sessionDate}:close`,
      observed_at: `${sessionDate}T16:00:00-05:00`,
      fetched_at: `${sessionDate}T16:15:00-05:00`,
      session_date: sessionDate,
      close,
      currency: 'USD',
      basis: 'split_adjusted_close',
      provider: 'fixture',
    };
  });
}

function buildResearchFixtures() {
  const aaplObsDec4 = makeObservations('AAPL', 95, 102.5);
  const aaplObsDec3 = aaplObsDec4.slice(0, -1);

  const aaplDec3Bundle = {
    schema_version: 1,
    bundle_id: 'aapl-2026-12-03-v1',
    ticker: 'AAPL',
    session_date: '2026-12-03',
    issued_at: '2026-12-03T16:35:00-05:00',
    cutoff: '2026-12-03T16:30:00-05:00',
    collection_at: '2026-12-03T16:20:00-05:00',
    is_demo_sample: true,
    subsequent_outcome: null,
    market: {
      ticker: 'AAPL',
      session_date: '2026-12-03',
      as_of: '2026-12-03T16:30:00-05:00',
      status: 'ok',
      observations: aaplObsDec3,
      returns: {
        '5': { pct: 1.5, start_id: 'px:AAPL:2026-11-25:close', end_id: 'px:AAPL:2026-12-03:close' },
        '20': { pct: 9.47, start_id: 'px:AAPL:2026-11-05:close', end_id: 'px:AAPL:2026-12-03:close' },
      },
      gaps: [],
      revision: 'fixture-v1',
    },
    articles: [
      {
        id: '144331230',
        title: 'Apple expands domestic chip packaging commitments',
        summary: 'Day one supply chain update.',
        publisher: 'MarketWire',
        url: 'https://example.test/aapl-day1',
        published_at: '2026-12-03T10:15:00-05:00',
        sentiment: { label: 'Positive', score: 0.88, model: 'finbert', revision: 'v1' },
      },
    ],
    events: [
      { id: 'ev-1', text: 'Apple expanded domestic packaging capacity.', article_ids: ['144331230'] },
    ],
    assessment_status: 'published',
    assessment: {
      stance: 'Wait',
      horizon_sessions: 5,
      reasons: [{ text: 'Closing price rose over five sessions.', evidence_ids: ['px:AAPL:2026-12-03:close'] }],
      counterevidence: [{ text: 'Packaging expansion details remain early.', evidence_ids: ['144331230'] }],
      limitations: 'Single day coverage only.',
      reconsideration: 'Look for disclosed capital expenditure guidance.',
    },
    gaps: [],
  };

  const aaplDec4Bundle = {
    schema_version: 1,
    bundle_id: 'aapl-2026-12-04-v1',
    ticker: 'AAPL',
    session_date: '2026-12-04',
    issued_at: '2026-12-04T16:35:00-05:00',
    cutoff: '2026-12-04T16:30:00-05:00',
    collection_at: '2026-12-04T16:20:00-05:00',
    is_demo_sample: true,
    subsequent_outcome: null,
    market: {
      ticker: 'AAPL',
      session_date: '2026-12-04',
      as_of: '2026-12-04T16:30:00-05:00',
      status: 'ok',
      observations: aaplObsDec4,
      returns: {
        '5': { pct: 2.5, start_id: 'px:AAPL:2026-11-27:close', end_id: 'px:AAPL:2026-12-04:close' },
        '20': { pct: 7.89, start_id: 'px:AAPL:2026-11-05:close', end_id: 'px:AAPL:2026-12-04:close' },
      },
      gaps: [],
      revision: 'fixture-v1',
    },
    articles: [
      {
        id: '144332090',
        title: 'Apple quantifies iPhone component warranty cost on Dec 4',
        summary: 'Day two material follow-up filing.',
        publisher: 'MarketWire',
        url: 'https://example.test/aapl-day2',
        published_at: '2026-12-04T14:00:00-05:00',
        sentiment: { label: 'Negative', score: 0.74, model: 'finbert', revision: 'v1' },
      },
      ...aaplDec3Bundle.articles,
    ],
    events: [
      { id: 'ev-2', text: 'Material warranty follow-up disclosed on Dec 4.', article_ids: ['144332090'] },
      ...aaplDec3Bundle.events,
    ],
    assessment_status: 'published',
    assessment: {
      stance: 'Consider buying',
      horizon_sessions: 5,
      reasons: [
        { text: 'Five-session close rose 2.50%.', evidence_ids: ['px:AAPL:2026-12-04:close'] },
        { text: 'Packaging expansion supports margin resilience.', evidence_ids: ['144331230'] },
      ],
      counterevidence: [
        { text: 'Day-two warranty filing adds short-term cost.', evidence_ids: ['144332090'] },
      ],
      limitations: 'Limited to 7-day news archive window.',
      reconsideration: 'Reassess if warranty accruals exceed guidance.',
    },
    gaps: [],
  };

  const nvdaBundle = {
    schema_version: 1,
    bundle_id: 'nvda-2026-12-04-v1',
    ticker: 'NVDA',
    session_date: '2026-12-04',
    issued_at: '2026-12-04T16:35:00-05:00',
    cutoff: '2026-12-04T16:30:00-05:00',
    collection_at: '2026-12-04T16:20:00-05:00',
    subsequent_outcome: null,
    market: {
      ticker: 'NVDA',
      session_date: '2026-12-04',
      as_of: '2026-12-04T16:30:00-05:00',
      status: 'ok',
      observations: makeObservations('NVDA', 180, 175),
      returns: {
        '5': { pct: -2.5, start_id: 'px:NVDA:2026-11-27:close', end_id: 'px:NVDA:2026-12-04:close' },
        '20': { pct: -2.78, start_id: 'px:NVDA:2026-11-05:close', end_id: 'px:NVDA:2026-12-04:close' },
      },
      gaps: [],
      revision: 'fixture-v1',
    },
    articles: [
      {
        id: '144332105',
        title: 'Export license review continues for accelerator shipments',
        summary: 'Regulatory review update.',
        publisher: 'MarketWire',
        url: 'https://example.test/nvda',
        published_at: '2026-12-04T11:00:00-05:00',
        sentiment: { label: 'Negative', score: 0.81, model: 'finbert', revision: 'v1' },
      },
    ],
    events: [{ id: 'ev-nvda', text: 'Accelerator export review continued.', article_ids: ['144332105'] }],
    assessment_status: 'withheld',
    assessment: null,
    gaps: [],
  };

  const brkBundle = {
    schema_version: 1,
    bundle_id: 'brk-b-2026-12-04-v1',
    ticker: 'BRK-B',
    session_date: '2026-12-04',
    issued_at: '2026-12-04T16:35:00-05:00',
    cutoff: '2026-12-04T16:30:00-05:00',
    collection_at: '2026-12-04T16:20:00-05:00',
    subsequent_outcome: null,
    market: {
      ticker: 'BRK-B',
      session_date: '2026-12-04',
      as_of: '2026-12-04T16:30:00-05:00',
      status: 'ok',
      observations: makeObservations('BRK-B', 460, 470),
      returns: {
        '5': { pct: 1.2, start_id: 'px:BRK-B:2026-11-27:close', end_id: 'px:BRK-B:2026-12-04:close' },
        '20': { pct: 2.17, start_id: 'px:BRK-B:2026-11-05:close', end_id: 'px:BRK-B:2026-12-04:close' },
      },
      gaps: [],
      revision: 'fixture-v1',
    },
    articles: [],
    events: [],
    assessment_status: 'unavailable',
    assessment: null,
    gaps: [{ code: 'quiet_week', field: 'assessment', reason: 'No qualifying company news in the 7-day window.' }],
  };

  return {
    '/research/v1/AAPL/index.json': {
      schema_version: 1,
      sessions: [
        { session_date: '2026-12-04', bundle_id: aaplDec4Bundle.bundle_id, collection_at: aaplDec4Bundle.collection_at, path: 'sessions/2026-12-04.json' },
        { session_date: '2026-12-03', bundle_id: aaplDec3Bundle.bundle_id, collection_at: aaplDec3Bundle.collection_at, path: 'sessions/2026-12-03.json' },
      ],
    },
    '/research/v1/AAPL/sessions/2026-12-04.json': aaplDec4Bundle,
    '/research/v1/AAPL/sessions/2026-12-03.json': aaplDec3Bundle,
    '/research/v1/NVDA/index.json': {
      schema_version: 1,
      sessions: [{ session_date: '2026-12-04', bundle_id: nvdaBundle.bundle_id, collection_at: nvdaBundle.collection_at, path: 'sessions/2026-12-04.json' }],
    },
    '/research/v1/NVDA/sessions/2026-12-04.json': nvdaBundle,
    '/research/v1/BRK-B/index.json': {
      schema_version: 1,
      sessions: [{ session_date: '2026-12-04', bundle_id: brkBundle.bundle_id, collection_at: brkBundle.collection_at, path: 'sessions/2026-12-04.json' }],
    },
    '/research/v1/BRK-B/sessions/2026-12-04.json': brkBundle,
  };
}

async function flushUi() {
  for (let i = 0; i < 15; i++) await new Promise(resolve => setTimeout(resolve, 10));
}

async function mountBuiltDashboard(url, customFetch, now = '2026-12-09T17:00:00Z') {
  const dist = new URL('../dist/', import.meta.url);
  const html = await readFile(new URL('index.html', dist), 'utf8');
  const dom = new JSDOM(html, { runScripts: 'outside-only', url });
  const script = dom.window.document.querySelector('script[type="module"]').getAttribute('src');
  dom.window.Date.now = () => Date.parse(now);
  dom.window.fetch = customFetch;
  dom.window.eval(await readFile(new URL(script.slice(1), dist), 'utf8'));
  await flushUi();
  return dom;
}

test('loadResearchAssets rejects shadow fields and credentials while loading valid public JSON', async () => {
  const tmpDir = await mkdtemp(path.join(os.tmpdir(), 'research-assets-'));
  try {
    await mkdir(path.join(tmpDir, 'AAPL', 'bundles'), { recursive: true });
    await writeFile(
      path.join(tmpDir, 'AAPL', 'bundles', 'current.json'),
      JSON.stringify({ bundle_id: 'current', collection_at: '2026-12-04T21:00:00Z' }),
    );
    await writeFile(
      path.join(tmpDir, 'AAPL', 'bundles', 'superseded.json'),
      JSON.stringify({ bundle_id: 'superseded', collection_at: '2026-12-04T20:00:00Z' }),
    );
    await writeFile(
      path.join(tmpDir, 'AAPL', 'index.json'),
      JSON.stringify({
        schema_version: 1,
        sessions: [{ session_date: '2026-12-04', bundle_id: 'current', path: 'bundles/current.json' }],
      }),
    );
    const loaded = loadResearchAssets(tmpDir);
    assert.ok(loaded.has('research/v1/AAPL/index.json'));
    assert.ok(loaded.has('research/v1/AAPL/bundles/current.json'));
    assert.ok(!loaded.has('research/v1/AAPL/bundles/superseded.json'));

    await writeFile(
      path.join(tmpDir, 'AAPL', 'bad.json'),
      JSON.stringify({ bundle_id: 'x', shadow_assessment: { stance: 'Wait' } }),
    );
    assert.throws(() => loadResearchAssets(tmpDir), /shadow_assessment/);

    await writeFile(
      path.join(tmpDir, 'AAPL', 'bad.json'),
      JSON.stringify({ bundle_id: 'x', note: 'leaked FINNHUB_API_KEY' }),
    );
    assert.throws(() => loadResearchAssets(tmpDir), /FINNHUB_API_KEY/);

    await rm(path.join(tmpDir, 'AAPL', 'bad.json'));
    await writeFile(
      path.join(tmpDir, 'AAPL', 'index.json'),
      JSON.stringify({
        schema_version: 1,
        sessions: [{ session_date: '2026-12-04', bundle_id: 'missing', path: 'bundles/missing.json' }],
      }),
    );
    assert.throws(() => loadResearchAssets(tmpDir), /Missing indexed research bundle/);
  } finally {
    await rm(tmpDir, { recursive: true, force: true });
  }
});

test('undated dashboard selects post-close research and dated archive links still work', async () => {
  const fixtures = buildResearchFixtures();
  const sessions = fixtures['/research/v1/AAPL/index.json'].sessions;
  const postClose = { ...sessions[0], collection_at: '2026-12-04T21:02:00Z' };
  const premature = { ...sessions[1], session_date: '2026-12-08', collection_at: '2026-12-08T14:00:00Z' };
  const weekend = { ...sessions[1], session_date: '2026-12-06', bundle_id: 'sunday', collection_at: '2026-12-06T22:00:00Z' };
  sessions.splice(0, sessions.length, premature, weekend, postClose);
  const fetchFixture = async url => ({
    ok: true, status: 200, json: async () => fixtures[url] || { status: 'unavailable' },
  });
  const dom = await mountBuiltDashboard('http://dashboard.test/', fetchFixture);
  try {
    const doc = dom.window.document;
    assert.equal(doc.getElementById('session-date').value, postClose.session_date);
    assert.equal(new URL(dom.window.location.href).searchParams.has('date'), false);
    assert.match(doc.querySelector('option[value="2026-12-06"]').textContent, /Archived/);
  } finally {
    dom.window.close();
  }
  const empty = await mountBuiltDashboard('http://dashboard.test/', fetchFixture, '2026-12-04T20:59:00Z');
  try {
    assert.match(empty.window.document.querySelector('main').textContent, /No post-close research/);
    assert.equal(empty.window.document.getElementById('session-date').disabled, false);
  } finally {
    empty.window.close();
  }
});

test('company research dashboard supports alias search, deep links, date switching, citations, and withheld/unavailable states', async () => {
  const fixtures = buildResearchFixtures();
  const quotes = {
    AAPL: {
      ticker: 'AAPL', price: 102.5, previous_close: 100, change: 2.5, change_pct: 2.5,
      currency: 'USD', observed_at: '2026-12-04T15:59:00-05:00', fetched_at: '2026-12-04T16:00:00-05:00',
      session: 'regular', delay_minutes: 0, status: 'ok',
    },
    NVDA: {
      ticker: 'NVDA', price: 175, previous_close: 180, change: -5, change_pct: -2.777778,
      currency: 'USD', observed_at: '2026-12-04T15:59:00-05:00', fetched_at: '2026-12-04T16:00:00-05:00',
      session: 'regular', delay_minutes: 0, status: 'ok',
    },
    'BRK-B': {
      ticker: 'BRK-B', price: null, previous_close: null, change: null, change_pct: null,
      currency: 'USD', observed_at: null, fetched_at: '2026-12-04T16:00:00-05:00',
      session: 'regular', delay_minutes: null, status: 'unavailable',
    },
  };

  const mockFetch = async rawUrl => {
    const u = new URL(String(rawUrl), 'http://dashboard.test');
    if (u.pathname === '/api/quote') {
      const t = u.searchParams.get('ticker');
      const payload = quotes[t] || { ...quotes['BRK-B'], ticker: t };
      return { ok: true, status: 200, json: async () => payload };
    }
    if (Object.hasOwn(fixtures, u.pathname)) {
      return { ok: true, status: 200, json: async () => fixtures[u.pathname] };
    }
    return { ok: false, status: 404, json: async () => ({ error: 'Not found' }) };
  };

  // 1. Deep-link reload to AAPL on 2026-12-03
  const deepDom = await mountBuiltDashboard('http://dashboard.test/?ticker=AAPL&date=2026-12-03', mockFetch);
  try {
    const doc = deepDom.window.document;
    assert.equal(doc.getElementById('company').textContent, 'Apple Inc.');
    assert.equal(doc.getElementById('session-date').value, '2026-12-03');
    assert.equal(doc.getElementById('article-144332090'), null);
    assert.ok(doc.getElementById('article-144331230'));
  } finally {
    deepDom.window.close();
  }

  // 2. Full interactive walkthrough starting from default /
  const dom = await mountBuiltDashboard('http://dashboard.test/', mockFetch);
  try {
    const { document, Event } = dom.window;
    assert.equal(document.getElementById('live-price').textContent, '$102.50');
    assert.match(document.getElementById('live-change').textContent, /Up \$2\.50 \(\+2\.50%\)/);
    assert.match(document.getElementById('change').textContent, /Up 2\.50%/);

    // Toggle 20-session chart return
    const rangeSel = document.getElementById('range');
    rangeSel.value = '20';
    rangeSel.dispatchEvent(new Event('change', { bubbles: true }));
    await flushUi();
    assert.match(document.getElementById('change').textContent, /20-session return:.*Up 7\.89%/);

    // Click citation for #article-144332090 and verify details opens
    const storyDetails = document.getElementById('article-144332090');
    assert.equal(storyDetails.open, false);
    document.querySelector('a[href="#article-144332090"]').click();
    assert.equal(storyDetails.open, true);

    // Verify #obs- anchor exists with full provenance and citation click opens enclosing details
    const obsNode = document.getElementById('obs-px:AAPL:2026-12-04:close');
    assert.ok(obsNode);
    assert.match(obsNode.textContent, /split_adjusted_close/);
    assert.match(obsNode.textContent, /fixture/);
    const obsDetails = obsNode.closest('details');
    assert.ok(obsDetails);
    assert.equal(obsDetails.open, false);
    document.querySelector('a[href="#obs-px:AAPL:2026-12-04:close"]').click();
    assert.equal(obsDetails.open, true);
    assert.equal(document.activeElement, obsNode);

    // Switch session date back to 2026-12-03 -> day-2 story disappears
    const daySel = document.getElementById('session-date');
    daySel.value = '2026-12-03';
    daySel.dispatchEvent(new Event('change', { bubbles: true }));
    await flushUi();
    assert.equal(document.getElementById('article-144332090'), null);
    assert.ok(document.getElementById('article-144331230'));
    assert.equal(new URL(dom.window.location.href).searchParams.get('date'), '2026-12-03');

    // Alias search BRK.B selects BRK-B (unavailable quote & unavailable assessment still render price & news)
    const search = document.getElementById('search');
    search.value = 'BRK.B';
    search.dispatchEvent(new Event('input', { bubbles: true }));
    await flushUi();
    const companyBtns = [...document.querySelectorAll('#companies button')];
    assert.equal(companyBtns.length, 1);
    assert.match(companyBtns[0].textContent, /BRK-B/);
    companyBtns[0].click();
    await flushUi();
    assert.equal(document.getElementById('company').textContent, 'Berkshire Hathaway Inc.');
    assert.equal(document.getElementById('live-price').textContent, 'Unavailable');
    assert.match(document.getElementById('stance').textContent, /Assessment unavailable/);
    assert.match(document.getElementById('brief').textContent, /Quiet week/);

    // Unsupported search offers all 15 covered securities
    search.value = 'NO_SUCH_CO';
    search.dispatchEvent(new Event('input', { bubbles: true }));
    await flushUi();
    assert.equal(document.querySelectorAll('#companies button').length, 15);

    // Withheld assessment panel for NVDA keeps price and news visible
    search.value = 'NVDA';
    search.dispatchEvent(new Event('input', { bubbles: true }));
    await flushUi();
    document.querySelector('#companies button').click();
    await flushUi();
    assert.match(document.getElementById('stance').textContent, /Assessment withheld/);
    assert.ok(document.getElementById('article-144332105'));
    assert.match(document.getElementById('change').textContent, /Down 2\.78%/);
  } finally {
    dom.window.close();
  }
});

test('rapid ticker switching discards stale responses from an earlier ticker', async () => {
  const fixtures = buildResearchFixtures();
  let releaseAapl;
  const slowAaplGate = new Promise(resolve => { releaseAapl = resolve; });

  const raceFetch = async rawUrl => {
    const u = new URL(String(rawUrl), 'http://dashboard.test');
    if (u.pathname.includes('/AAPL/') || u.searchParams.get('ticker') === 'AAPL') {
      await slowAaplGate;
    }
    if (u.pathname === '/api/quote') {
      const t = u.searchParams.get('ticker');
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ticker: t,
          price: t === 'AAPL' ? 999.99 : 175.0,
          previous_close: 180.0,
          change: t === 'AAPL' ? 819.99 : -5.0,
          change_pct: t === 'AAPL' ? 455.55 : -2.78,
          currency: 'USD',
          observed_at: '2026-12-04T15:59:00-05:00',
          fetched_at: '2026-12-04T16:00:00-05:00',
          session: 'regular',
          delay_minutes: 0,
          status: 'ok',
        }),
      };
    }
    return { ok: true, status: 200, json: async () => fixtures[u.pathname] };
  };

  const dom = await mountBuiltDashboard('http://dashboard.test/?ticker=AAPL', raceFetch);
  try {
    const { document } = dom.window;
    // Immediately switch to NVDA while AAPL requests are still pending
    const nvdaBtn = [...document.querySelectorAll('#companies button')].find(b => b.textContent.includes('NVDA'));
    nvdaBtn.click();
    await flushUi();
    assert.equal(document.getElementById('company').textContent, 'NVIDIA Corporation');
    assert.equal(document.getElementById('live-price').textContent, '$175.00');

    // Now resolve the slow AAPL promises and verify NVDA stays displayed
    releaseAapl();
    await flushUi();
    assert.equal(document.getElementById('company').textContent, 'NVIDIA Corporation');
    assert.equal(document.getElementById('live-price').textContent, '$175.00');
    assert.equal(document.getElementById('article-144332090'), null);
  } finally {
    dom.window.close();
  }
});

test('dashboard sanitizes unsafe external URLs, enforces quote cooldown on 429, and emits _headers', async () => {
  const headersRaw = await readFile(new URL('../dist/_headers', import.meta.url), 'utf8');
  assert.match(headersRaw, /Content-Security-Policy:/);
  assert.match(headersRaw, /X-Content-Type-Options:\s*nosniff/);
  assert.match(headersRaw, /X-Frame-Options:\s*DENY/);
  assert.match(headersRaw, /^\/research\/v1\/:ticker\/bundles\/\*$/m);
  assert.match(headersRaw, /^\/research\/v1\/:ticker\/index\.json$/m);
  for (const line of headersRaw.split(/\r?\n/)) {
    if (line.startsWith('/')) {
      const splats = (line.match(/\*/g) || []).length;
      assert.ok(splats <= 1, `Expected at most one splat in _headers rule: ${line}`);
    }
  }

  const fixtures = buildResearchFixtures();
  // Inject an unsafe javascript: URL into one article to verify safeExternalUrl blocks it.
  const injectedBundle = structuredClone(fixtures['/research/v1/AAPL/sessions/2026-12-04.json']);
  injectedBundle.articles[0].url = 'javascript:alert(1)';
  fixtures['/research/v1/AAPL/sessions/2026-12-04.json'] = injectedBundle;

  const rateLimitedFetch = async rawUrl => {
    const u = new URL(String(rawUrl), 'http://dashboard.test');
    if (u.pathname === '/api/quote') {
      return {
        ok: false,
        status: 429,
        json: async () => ({
          ticker: 'AAPL',
          price: null,
          previous_close: null,
          change: null,
          change_pct: null,
          currency: 'USD',
          observed_at: null,
          fetched_at: '2026-12-04T16:00:00-05:00',
          session: 'regular',
          delay_minutes: null,
          status: 'unavailable',
          rate_limited: true,
          retry_after_seconds: 42,
          notice: 'Live quote limit reached. Please wait before refreshing; the saved session close and news brief remain available.',
        }),
      };
    }
    return { ok: true, status: 200, json: async () => fixtures[u.pathname] };
  };

  const dom = await mountBuiltDashboard('http://dashboard.test/?ticker=AAPL&date=2026-12-04', rateLimitedFetch);
  try {
    const { document } = dom.window;
    assert.match(document.getElementById('live-change').textContent, /Live quote limit reached/);
    const refreshBtn = document.querySelector('.refresh-quote');
    assert.equal(refreshBtn.disabled, true);
    assert.match(refreshBtn.textContent, /^Wait \d+s$/);
    // Unsafe javascript: URL must NOT be rendered as an anchor href
    assert.equal(document.querySelector('#article-144332090 a'), null);
    // Saved session close and news brief remain usable
    assert.equal(document.getElementById('price').textContent, '$102.50');
    assert.ok(document.getElementById('article-144331230'));
  } finally {
    dom.window.close();
  }
});

test('non-demo published assessment renders dynamic Gate A/B pending and verified badges', async () => {
  const fixtures = buildResearchFixtures();
  const pendingBundle = structuredClone(fixtures['/research/v1/AAPL/sessions/2026-12-04.json']);
  pendingBundle.is_demo_sample = false;
  pendingBundle.gate_status = 'pending';

  const verifiedBundle = structuredClone(fixtures['/research/v1/AAPL/sessions/2026-12-03.json']);
  verifiedBundle.is_demo_sample = false;
  verifiedBundle.gate_status = 'verified';

  fixtures['/research/v1/AAPL/sessions/2026-12-04.json'] = pendingBundle;
  fixtures['/research/v1/AAPL/sessions/2026-12-03.json'] = verifiedBundle;

  const badgeFetch = async rawUrl => {
    const u = new URL(String(rawUrl), 'http://dashboard.test');
    if (u.pathname === '/api/quote') {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ticker: 'AAPL', price: 102.5, previous_close: 100, change: 2.5, change_pct: 2.5,
          currency: 'USD', observed_at: '2026-12-04T15:59:00-05:00', fetched_at: '2026-12-04T16:00:00-05:00',
          session: 'regular', delay_minutes: 0, status: 'ok',
        }),
      };
    }
    if (Object.hasOwn(fixtures, u.pathname)) {
      return { ok: true, status: 200, json: async () => fixtures[u.pathname] };
    }
    return { ok: false, status: 404, json: async () => ({ error: 'Not found' }) };
  };

  const dom = await mountBuiltDashboard('http://dashboard.test/?ticker=AAPL&date=2026-12-04', badgeFetch);
  try {
    const { document, Event } = dom.window;
    const pendingBadge = document.querySelector('.gate-badge.gate-pending');
    assert.ok(pendingBadge);
    assert.match(pendingBadge.textContent, /Research preview · Gate A\/B pending/);
    assert.equal(document.querySelector('.gate-badge.gate-verified'), null);

    const daySel = document.getElementById('session-date');
    daySel.value = '2026-12-03';
    daySel.dispatchEvent(new Event('change', { bubbles: true }));
    await flushUi();

    const verifiedBadge = document.querySelector('.gate-badge.gate-verified');
    assert.ok(verifiedBadge);
    assert.match(verifiedBadge.textContent, /Verified · Gate A & B passed/);
    assert.equal(document.querySelector('.gate-badge.gate-pending'), null);
  } finally {
    dom.window.close();
  }
});

test('quote cooldown resets on ticker switch, array limitations render as list, and title restores across views', async () => {
  const fixtures = buildResearchFixtures();
  const aapl = fixtures['/research/v1/AAPL/sessions/2026-12-04.json'];
  aapl.assessment.limitations = ['First limitation sentence.', 'Second limitation sentence.'];
  aapl.subsequent_outcome = { horizon_sessions: 5, return_pct: 1.25 };

  const customFetch = async rawUrl => {
    const u = new URL(String(rawUrl), 'http://dashboard.test');
    if (u.pathname === '/api/quote') {
      return {
        ok: true, status: 200,
        json: async () => ({
          ticker: u.searchParams.get('ticker'), price: 100, previous_close: 99, change: 1, change_pct: 1.01,
          currency: 'USD', observed_at: '2026-12-04T15:59:00-05:00', fetched_at: '2026-12-04T16:00:00-05:00',
          session: 'regular', delay_minutes: 0, status: 'ok',
        }),
      };
    }
    if (Object.hasOwn(fixtures, u.pathname)) {
      return { ok: true, status: 200, json: async () => fixtures[u.pathname] };
    }
    return { ok: false, status: 404, json: async () => ({ error: 'Not found' }) };
  };

  const dom = await mountBuiltDashboard('http://dashboard.test/?ticker=AAPL&date=2026-12-04#article-144364843', customFetch);
  try {
    const { document } = dom.window;
    assert.equal(document.title, 'Company Research · Market Desk');
    const items = [...document.querySelectorAll('.limitations-list li')].map(el => el.textContent);
    assert.deepEqual(items, ['First limitation sentence.', 'Second limitation sentence.']);
    assert.doesNotMatch(document.querySelector('.subsequent-outcome').textContent, /"horizon_sessions"/);
    assert.match(document.querySelector('.subsequent-outcome').textContent, /1\.25/);

    const refreshBtn = document.querySelector('.refresh-quote');
    refreshBtn.click();
    await flushUi();
    assert.equal(refreshBtn.disabled, true);
    assert.match(refreshBtn.textContent, /Wait /);

    // Switching ticker resets cooldown and clears stale hash
    const nvdaBtn = [...document.querySelectorAll('#companies button')].find(b => b.textContent.includes('NVDA'));
    nvdaBtn.click();
    await flushUi();
    assert.equal(refreshBtn.disabled, false);
    assert.equal(refreshBtn.textContent.trim(), 'Refresh quote');
    assert.equal(new URL(dom.window.location.href).hash, '');

    // Switching to System Status and back restores title
    const navBtns = [...document.querySelectorAll('nav.view-switcher button')];
    navBtns.find(b => b.textContent.includes('System Status')).click();
    await flushUi();
    assert.equal(document.title, 'System Status · Market Desk');
    navBtns.find(b => b.textContent.includes('Company research')).click();
    await flushUi();
    assert.equal(document.title, 'Company Research · Market Desk');
  } finally {
    dom.window.close();
  }
});

test('loadResearchAssets rejects shadow and case-variant private keys', async () => {
  const tmpDir = await mkdtemp(path.join(os.tmpdir(), 'research-sec-'));
  try {
    await mkdir(path.join(tmpDir, 'AAPL'), { recursive: true });
    await writeFile(
      path.join(tmpDir, 'AAPL', 'shadow.json'),
      JSON.stringify({ bundle_id: 'x', shadow: { raw: 1 } }),
    );
    assert.throws(() => loadResearchAssets(tmpDir), /shadow/);

    await rm(path.join(tmpDir, 'AAPL', 'shadow.json'));
    await writeFile(
      path.join(tmpDir, 'AAPL', 'cap.json'),
      JSON.stringify({ bundle_id: 'x', API_KEY: 'hidden' }),
    );
    assert.throws(() => loadResearchAssets(tmpDir), /API_KEY/);
  } finally {
    await rm(tmpDir, { recursive: true, force: true });
  }
});
