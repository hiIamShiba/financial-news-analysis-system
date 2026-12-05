/**
 * Pure ESM server-side handler for GET /api/quote?ticker=...
 * Works in Node.js (Vite dev/preview + unit tests) and Cloudflare Pages Functions.
 */

const SPECIAL_MARKET_CLOSURES = new Set(['2025-01-09']);
const MAX_TICKER_INPUT_LENGTH = 64;

const SECURITY_HEADERS = {
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'no-referrer',
  'Content-Security-Policy': "default-src 'none'; frame-ancestors 'none'",
};

const nyFormatter = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  weekday: 'short',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hourCycle: 'h23',
  timeZoneName: 'longOffset',
});

function getNyParts(epochMs) {
  const parts = {};
  for (const part of nyFormatter.formatToParts(new Date(epochMs))) {
    if (part.type !== 'literal') parts[part.type] = part.value;
  }
  const offsetMatch = /GMT([+-]\d{2}:\d{2})/.exec(parts.timeZoneName || '');
  const offset = offsetMatch ? offsetMatch[1] : '-05:00';
  return {
    year: Number(parts.year),
    month: Number(parts.month),
    day: Number(parts.day),
    weekday: parts.weekday,
    hour: Number(parts.hour),
    minute: Number(parts.minute),
    second: Number(parts.second),
    dateStr: `${parts.year}-${parts.month}-${parts.day}`,
    offset,
  };
}

export function formatNyTimestamp(epochMs) {
  const p = getNyParts(epochMs);
  const pad = n => String(n).padStart(2, '0');
  return `${p.year}-${pad(p.month)}-${pad(p.day)}T${pad(p.hour)}:${pad(p.minute)}:${pad(p.second)}${p.offset}`;
}

function observedHoliday(year, month, day) {
  const d = new Date(Date.UTC(year, month - 1, day));
  const wd = d.getUTCDay();
  if (wd === 6) d.setUTCDate(d.getUTCDate() - 1);
  else if (wd === 0) d.setUTCDate(d.getUTCDate() + 1);
  return d.toISOString().slice(0, 10);
}

function nthWeekday(year, month, weekday, n) {
  const first = new Date(Date.UTC(year, month - 1, 1));
  const offset = (weekday - first.getUTCDay() + 7) % 7;
  first.setUTCDate(1 + offset + (n - 1) * 7);
  return first.toISOString().slice(0, 10);
}

function lastWeekday(year, month, weekday) {
  const last = new Date(Date.UTC(year, month, 0));
  const offset = (last.getUTCDay() - weekday + 7) % 7;
  last.setUTCDate(last.getUTCDate() - offset);
  return last.toISOString().slice(0, 10);
}

function goodFriday(year) {
  const a = year % 19;
  const b = Math.floor(year / 100);
  const c = year % 100;
  const d = Math.floor(b / 4);
  const e = b % 4;
  const f = Math.floor((b + 8) / 25);
  const g = Math.floor((b - f + 1) / 3);
  const h = (19 * a + b - d - g + 15) % 30;
  const i = Math.floor(c / 4);
  const k = c % 4;
  const l = (32 + 2 * e + 2 * i - h - k) % 7;
  const m = Math.floor((a + 11 * h + 22 * l) / 451);
  const month = Math.floor((h + l - 7 * m + 114) / 31);
  const day = ((h + l - 7 * m + 114) % 31) + 1;
  const easter = new Date(Date.UTC(year, month - 1, day));
  easter.setUTCDate(easter.getUTCDate() - 2);
  return easter.toISOString().slice(0, 10);
}

export function getUsMarketHolidays(year) {
  const holidays = new Set([
    observedHoliday(year, 1, 1),
    nthWeekday(year, 1, 1, 3),
    nthWeekday(year, 2, 1, 3),
    goodFriday(year),
    lastWeekday(year, 5, 1),
    observedHoliday(year, 7, 4),
    nthWeekday(year, 9, 1, 1),
    nthWeekday(year, 11, 4, 4),
    observedHoliday(year, 12, 25),
  ]);
  if (year >= 2022) holidays.add(observedHoliday(year, 6, 19));
  const nextNewYear = observedHoliday(year + 1, 1, 1);
  if (nextNewYear.startsWith(`${year}-`)) holidays.add(nextNewYear);
  for (const special of SPECIAL_MARKET_CLOSURES) {
    if (special.startsWith(`${year}-`)) holidays.add(special);
  }
  return holidays;
}

export function detectMarketSession(epochMs) {
  const p = getNyParts(epochMs);
  if (p.weekday === 'Sat' || p.weekday === 'Sun') return 'weekend';
  if (getUsMarketHolidays(p.year).has(p.dateStr)) return 'closed';
  const mins = p.hour * 60 + p.minute;
  if (mins >= 240 && mins < 570) return 'pre_market';
  if (mins >= 570 && mins < 960) return 'regular';
  if (mins >= 960 && mins < 1200) return 'after_hours';
  return 'closed';
}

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

function getClientIp(request) {
  const cfIp = request.headers?.get?.('cf-connecting-ip');
  if (cfIp && cfIp.trim()) return cfIp.trim();
  const xff = request.headers?.get?.('x-forwarded-for');
  if (xff && xff.trim()) return xff.split(',')[0].trim() || 'local';
  return 'local';
}

function isOriginAllowed(request, url, env) {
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

  return async function handleQuoteRequest(request, env = {}) {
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

    const clientIp = getClientIp(request);
    const prevIpHits = (ipHistory.get(clientIp) || []).filter(ts => nowMs - ts < perIpWindowMs);
    if (prevIpHits.length >= perIpRateLimitMax) {
      const retryAfterSec = Math.max(1, Math.ceil((perIpWindowMs - (nowMs - prevIpHits[0])) / 1000));
      ipHistory.set(clientIp, prevIpHits);
      return rateLimitedResponse({
        cached,
        canonical,
        currency,
        fetchedAt,
        session,
        retryAfterSec,
        notice: 'Too many live quote requests from this connection. Please wait before refreshing; the saved session close and news brief remain available.',
      });
    }
    prevIpHits.push(nowMs);
    ipHistory.set(clientIp, prevIpHits);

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
  };
}
