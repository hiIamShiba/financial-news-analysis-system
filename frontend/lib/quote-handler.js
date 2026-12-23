/**
 * Pure ESM server-side handler for GET /api/quote?ticker=...
 * Works in Node.js (Vite dev/preview + unit tests) and Cloudflare Pages Functions.
 */

import { detectMarketSession, formatNyTimestamp } from './market-calendar.js';
export { detectMarketSession, formatNyTimestamp, getUsMarketHolidays } from './market-calendar.js';

const MAX_TICKER_INPUT_LENGTH = 64;

const SECURITY_HEADERS = {
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'no-referrer',
  'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
};

export function normalizeSymbolToken(value) {
  let token = String(value ?? '').trim().toUpperCase();
  for (const prefix of ['NASDAQ:', 'NYSE:', '$']) {
    if (token.startsWith(prefix)) token = token.slice(prefix.length).trim();
  }
  return token.replaceAll('.', '-').replaceAll('/', '-');
}

export function buildSecurityLookup(catalog) {
  const list = Array.isArray(catalog) ? catalog : (catalog?.securities ?? []);
  const byKey = new Map();
  for (const entry of list) {
    const candidates = [
      entry.ticker,
      entry.name,
      ...(entry.aliases || []),
      ...Object.values(entry.provider_symbols || {}),
    ];
    for (const candidate of candidates) {
      const lower = String(candidate).trim().toLowerCase();
      if (lower && !byKey.has(lower)) byKey.set(lower, entry);
      const norm = normalizeSymbolToken(candidate).toLowerCase();
      if (norm && !byKey.has(norm)) byKey.set(norm, entry);
    }
  }
  return { list, byKey };
}

export function resolveSecurity(lookup, query) {
  if (typeof query !== 'string') return null;
  const trimmed = query.trim();
  if (!trimmed || trimmed.length > MAX_TICKER_INPUT_LENGTH) return null;
  return lookup.byKey.get(trimmed.toLowerCase()) ?? lookup.byKey.get(normalizeSymbolToken(trimmed).toLowerCase()) ?? null;
}

export function computeDailyMove(price, previousClose) {
  if (typeof price === 'boolean' || typeof previousClose === 'boolean') {
    return { change: null, change_pct: null, status: 'unavailable' };
  }
  if (typeof price === 'string' && !price.trim()) {
    return { change: null, change_pct: null, status: 'unavailable' };
  }
  if (typeof previousClose === 'string' && !previousClose.trim()) {
    return { change: null, change_pct: null, status: 'unavailable' };
  }
  const p = Number(price);
  const pc = Number(previousClose);
  if (price == null || previousClose == null || !Number.isFinite(p) || !Number.isFinite(pc) || p < 0 || pc <= 0) {
    return { change: null, change_pct: null, status: 'unavailable' };
  }
  const rawChange = p - pc;
  const rawPct = (100 * rawChange) / pc;
  return {
    change: Number(rawChange.toFixed(6)),
    change_pct: Number(rawPct.toFixed(6)),
    status: 'ok',
  };
}

function jsonResponse(body, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      'Content-Type': 'application/json; charset=utf-8',
      'Cache-Control': 'no-store',
      ...SECURITY_HEADERS,
      ...extraHeaders,
    },
  });
}

function unavailablePayload(ticker, currency, fetchedAt, session) {
  return {
    ticker,
    price: null,
    previous_close: null,
    change: null,
    change_pct: null,
    currency,
    observed_at: null,
    fetched_at: fetchedAt,
    session,
    delay_minutes: null,
    status: 'unavailable',
  };
}

function resolveFinnhubKeys(env) {
  const keys = [];
  const listRaw = env?.FINNHUB_API_KEYS;
  if (typeof listRaw === 'string' && listRaw.trim()) {
    for (const part of listRaw.split(',')) {
      const cleaned = part.trim();
      if (cleaned && !keys.includes(cleaned)) keys.push(cleaned);
    }
  }
  for (const name of ['FINNHUB_API_KEY', 'FINNHUB_API_KEY_BACKUP']) {
    const val = typeof env?.[name] === 'string' ? env[name].trim() : '';
    if (val && !keys.includes(val)) keys.push(val);
  }
  return keys;
}

function getClientIp(request, env = {}) {
  const cfIp = request.headers?.get?.('cf-connecting-ip');
  if (cfIp && cfIp.trim()) return cfIp.trim();
  if (env?.TRUST_PROXY === 'true') {
    const xff = request.headers?.get?.('x-forwarded-for');
    if (xff && xff.trim()) return xff.split(',')[0].trim() || 'local';
  }
  return 'local';
}

export function isOriginAllowed(request, url, env) {
  const origin = request.headers?.get?.('origin');
  if (!origin) return true;
  if (origin === url.origin) return true;
  const allowedRaw = env?.ALLOWED_ORIGINS;
  if (typeof allowedRaw === 'string' && allowedRaw.trim()) {
    const allowed = allowedRaw.split(',').map(v => v.trim()).filter(Boolean);
    if (allowed.includes(origin)) return true;
  }
  return false;
}

function parseRetryAfterSeconds(headerValue, fallbackSec = 60) {
  const num = Number(headerValue);
  if (Number.isFinite(num) && num > 0) return Math.min(300, Math.ceil(num));
  return fallbackSec;
}

export function createQuoteHandler({
  securities,
  fetchImpl = globalThis.fetch,
  cacheTtlMs = 300_000,
  rateLimitMax = 30,
  rateLimitWindowMs = 60_000,
  perIpRateLimitMax = 20,
  perIpWindowMs = 60_000,
  upstreamCooldownMs = 60_000,
  timeoutMs = 5_000,
  nowFn = () => Date.now(),
} = {}) {
  const lookup = buildSecurityLookup(securities);
  const coveredTickers = lookup.list.map(entry => entry.ticker);
  const cache = new Map();
  const inFlight = new Map();
  const ipHistory = new Map();
  let fetchHistory = [];
  let upstreamCooldownUntilMs = 0;
  let lastCooldownSec = Math.max(1, Math.ceil(upstreamCooldownMs / 1000));

  function rateLimitedResponse({ cached, canonical, currency, fetchedAt, session, retryAfterSec, notice }) {
    if (cached) {
      return jsonResponse(
        {
          ...cached.payload,
          fetched_at: fetchedAt,
          session,
          status: 'stale',
          rate_limited: true,
          retry_after_seconds: retryAfterSec,
          notice,
        },
        200,
        { 'X-Quote-Cache': 'STALE', 'Retry-After': String(retryAfterSec) },
      );
    }
    return jsonResponse(
      {
        ...unavailablePayload(canonical, currency, fetchedAt, session),
        rate_limited: true,
        retry_after_seconds: retryAfterSec,
        error: 'Live quote rate limit reached.',
        notice,
      },
      429,
      { 'Retry-After': String(retryAfterSec) },
    );
  }

  const MAX_IP_ENTRIES = 2_000;

  function pruneIpHistory(nowMs) {
    for (const [ip, timestamps] of ipHistory) {
      const fresh = timestamps.filter(ts => nowMs - ts < perIpWindowMs);
      if (fresh.length === 0) ipHistory.delete(ip);
      else if (fresh.length !== timestamps.length) ipHistory.set(ip, fresh);
    }
    while (ipHistory.size >= MAX_IP_ENTRIES) {
      const oldestKey = ipHistory.keys().next().value;
      ipHistory.delete(oldestKey);
    }
  }

  function consumeIpBudget(request, env, nowMs) {
    if (ipHistory.size > 500) pruneIpHistory(nowMs);
    const clientIp = getClientIp(request, env);
    const prevIpHits = (ipHistory.get(clientIp) || []).filter(ts => nowMs - ts < perIpWindowMs);
    if (prevIpHits.length >= perIpRateLimitMax) {
      const retryAfterSec = Math.max(1, Math.ceil((perIpWindowMs - (nowMs - prevIpHits[0])) / 1000));
      ipHistory.set(clientIp, prevIpHits);
      return { allowed: false, retryAfterSec };
    }
    if (!ipHistory.has(clientIp) && ipHistory.size >= MAX_IP_ENTRIES) pruneIpHistory(nowMs);
    prevIpHits.push(nowMs);
    ipHistory.set(clientIp, prevIpHits);
    return { allowed: true, retryAfterSec: 0 };
  }

  function checkAccess(request, env = {}) {
    const method = (request.method || 'GET').toUpperCase();
    if (method !== 'GET') {
      return jsonResponse({ error: 'Method not allowed.', status: 'unavailable' }, 405, { Allow: 'GET' });
    }
    const url = new URL(request.url, 'http://localhost');
    if (!isOriginAllowed(request, url, env)) {
      return jsonResponse(
        { error: 'Cross-origin requests are not allowed.', status: 'unavailable' },
        403,
      );
    }
    const rawTicker = url.searchParams.get('ticker');
    const security = resolveSecurity(lookup, rawTicker);
    if (!security) {
      return jsonResponse(
        {
          error: rawTicker ? 'Unsupported ticker.' : 'Missing required "ticker" query parameter.',
          covered_tickers: coveredTickers,
          status: 'unavailable',
        },
        400,
      );
    }
    const nowMs = nowFn();
    const budget = consumeIpBudget(request, env, nowMs);
    if (!budget.allowed) {
      const canonical = security.ticker;
      const currency = security.currency || 'USD';
      const fetchedAt = formatNyTimestamp(nowMs);
      const session = detectMarketSession(nowMs);
      return rateLimitedResponse({
        cached: cache.get(canonical),
        canonical,
        currency,
        fetchedAt,
        session,
        retryAfterSec: budget.retryAfterSec,
        notice: 'Too many live quote requests from this connection. Please wait before refreshing; the saved session close and news brief remain available.',
      });
    }
    return null;
  }

  async function handleQuoteRequest(request, env = {}, { skipAccessCheck = false } = {}) {
    const method = (request.method || 'GET').toUpperCase();
    if (method !== 'GET') {
      return jsonResponse({ error: 'Method not allowed.', status: 'unavailable' }, 405, { Allow: 'GET' });
    }

    const url = new URL(request.url, 'http://localhost');
    if (!isOriginAllowed(request, url, env)) {
      return jsonResponse(
        { error: 'Cross-origin requests are not allowed.', status: 'unavailable' },
        403,
      );
    }

    const rawTicker = url.searchParams.get('ticker');
    const security = resolveSecurity(lookup, rawTicker);
    if (!security) {
      return jsonResponse(
        {
          error: rawTicker ? 'Unsupported ticker.' : 'Missing required "ticker" query parameter.',
          covered_tickers: coveredTickers,
          status: 'unavailable',
        },
        400,
      );
    }

    const canonical = security.ticker;
    const currency = security.currency || 'USD';
    const nowMs = nowFn();
    const fetchedAt = formatNyTimestamp(nowMs);
    const session = detectMarketSession(nowMs);
    const cached = cache.get(canonical);

    if (!skipAccessCheck) {
      const budget = consumeIpBudget(request, env, nowMs);
      if (!budget.allowed) {
        return rateLimitedResponse({
          cached,
          canonical,
          currency,
          fetchedAt,
          session,
          retryAfterSec: budget.retryAfterSec,
          notice: 'Too many live quote requests from this connection. Please wait before refreshing; the saved session close and news brief remain available.',
        });
      }
    }

    if (cached && cacheTtlMs > 0 && nowMs - cached.cachedAtMs < cacheTtlMs) {
      return jsonResponse(cached.payload, 200, {
        'X-Quote-Cache': 'HIT',
        'Cache-Control': 'public, max-age=60, s-maxage=300, stale-while-revalidate=900',
      });
    }

    const apiKeys = resolveFinnhubKeys(env);
    if (apiKeys.length === 0) {
      if (cached) {
        return jsonResponse(
          { ...cached.payload, fetched_at: fetchedAt, session, status: 'stale' },
          200,
          { 'X-Quote-Cache': 'STALE' },
        );
      }
      return jsonResponse(unavailablePayload(canonical, currency, fetchedAt, session), 200, { 'X-Quote-Cache': 'BYPASS' });
    }

    if (nowMs < upstreamCooldownUntilMs) {
      const retryAfterSec = Math.max(1, Math.ceil((upstreamCooldownUntilMs - nowMs) / 1000));
      return rateLimitedResponse({
        cached,
        canonical,
        currency,
        fetchedAt,
        session,
        retryAfterSec,
        notice: `Live quote provider is temporarily rate-limited. Wait ~${retryAfterSec}s before refreshing; the saved session close and news brief remain available.`,
      });
    }

    fetchHistory = fetchHistory.filter(ts => nowMs - ts < rateLimitWindowMs);
    if (fetchHistory.length >= rateLimitMax) {
      const retryAfterSec = Math.max(1, Math.ceil((rateLimitWindowMs - (nowMs - fetchHistory[0])) / 1000));
      return rateLimitedResponse({
        cached,
        canonical,
        currency,
        fetchedAt,
        session,
        retryAfterSec,
        notice: `Live quote quota budget reached. Wait ~${retryAfterSec}s before refreshing; the saved session close and news brief remain available.`,
      });
    }

    // Single-flight deduplication: share one upstream fetch across concurrent misses for the same ticker.
    if (!inFlight.has(canonical)) {
      fetchHistory.push(nowMs);
      const providerSymbol = security.provider_symbols?.finnhub || canonical;
      const upstreamUrl = `https://finnhub.io/api/v1/quote?symbol=${encodeURIComponent(providerSymbol)}`;

      const promise = (async () => {
        let sawUpstream429 = false;
        let cooldownSec = lastCooldownSec;

        for (const apiKey of apiKeys) {
          const controller = new AbortController();
          const timer = setTimeout(() => controller.abort(new Error('Quote upstream timeout')), timeoutMs);
          try {
            const upstreamRes = await fetchImpl(upstreamUrl, {
              method: 'GET',
              headers: {
                Accept: 'application/json',
                'X-Finnhub-Token': apiKey,
              },
              signal: controller.signal,
            });
            if (upstreamRes.status === 429) {
              sawUpstream429 = true;
              cooldownSec = parseRetryAfterSeconds(upstreamRes.headers?.get?.('retry-after'), lastCooldownSec);
              continue;
            }
            if (upstreamRes.status === 401 || upstreamRes.status === 403 || upstreamRes.status >= 500) {
              continue;
            }
            if (!upstreamRes.ok) {
              throw new Error(`Quote upstream returned HTTP ${upstreamRes.status}`);
            }
            const raw = await upstreamRes.json();
            const price = Number(raw?.c);
            const previousClose = Number(raw?.pc);
            const move = computeDailyMove(raw?.c, raw?.pc);
            if (move.status !== 'ok' || !(price > 0)) {
              return { kind: 'unavailable' };
            }

            const rawEpochSec = Number(raw?.t);
            const observedAt = Number.isFinite(rawEpochSec) && rawEpochSec > 0
              ? formatNyTimestamp(rawEpochSec * 1000)
              : fetchedAt;
            const delayMinutes = Number.isFinite(raw?.delay_minutes) ? Number(raw.delay_minutes) : null;

            const payload = {
              ticker: canonical,
              price: Number(price.toFixed(6)),
              previous_close: Number(previousClose.toFixed(6)),
              change: move.change,
              change_pct: move.change_pct,
              currency,
              observed_at: observedAt,
              fetched_at: fetchedAt,
              session,
              delay_minutes: delayMinutes,
              status: 'ok',
            };
            cache.set(canonical, { cachedAtMs: nowMs, payload });
            return { kind: 'ok', payload };
          } finally {
            clearTimeout(timer);
          }
        }

        if (sawUpstream429) {
          lastCooldownSec = cooldownSec;
          upstreamCooldownUntilMs = nowFn() + cooldownSec * 1000;
          return { kind: 'rate_limited', retryAfterSec: cooldownSec };
        }
        return { kind: 'error' };
      })().catch(() => ({ kind: 'error' }))
        .finally(() => {
          inFlight.delete(canonical);
        });

      inFlight.set(canonical, promise);
    }

    const result = await inFlight.get(canonical);
    if (result.kind === 'ok') {
      return jsonResponse(result.payload, 200, {
        'X-Quote-Cache': 'MISS',
        'Cache-Control': 'public, max-age=60, s-maxage=300, stale-while-revalidate=900',
      });
    }
    if (result.kind === 'rate_limited') {
      return rateLimitedResponse({
        cached,
        canonical,
        currency,
        fetchedAt,
        session,
        retryAfterSec: result.retryAfterSec,
        notice: `Live quote provider rate limit reached. Wait ~${result.retryAfterSec}s before refreshing; the saved session close and news brief remain available.`,
      });
    }
    if (result.kind === 'unavailable') {
      return jsonResponse(unavailablePayload(canonical, currency, fetchedAt, session), 200);
    }
    if (cached) {
      return jsonResponse(
        { ...cached.payload, fetched_at: fetchedAt, session, status: 'stale' },
        200,
        { 'X-Quote-Cache': 'STALE' },
      );
    }
    return jsonResponse(unavailablePayload(canonical, currency, fetchedAt, session), 200, { 'X-Quote-Cache': 'ERROR' });
  }

  handleQuoteRequest.checkAccess = checkAccess;
  handleQuoteRequest._ipHistorySize = () => ipHistory.size;
  return handleQuoteRequest;
}
