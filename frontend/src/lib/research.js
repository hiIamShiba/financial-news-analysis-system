import { sessionCloseMs } from '../../lib/market-calendar.js';

export function normalizeSymbolToken(value) {
  let token = String(value ?? '').trim().toUpperCase();
  for (const prefix of ['NASDAQ:', 'NYSE:', '$']) {
    if (token.startsWith(prefix)) token = token.slice(prefix.length).trim();
  }
  return token.replaceAll('.', '-').replaceAll('/', '-');
}

export function resolveSecurityFromCatalog(securities, query) {
  if (!Array.isArray(securities) || typeof query !== 'string') return null;
  const trimmed = query.trim();
  if (!trimmed) return null;
  const lower = trimmed.toLowerCase();
  const norm = normalizeSymbolToken(trimmed).toLowerCase();

  for (const entry of securities) {
    const candidates = [
      entry.ticker,
      entry.name,
      ...(entry.aliases || []),
      ...Object.values(entry.provider_symbols || {}),
    ];
    for (const candidate of candidates) {
      const cLower = String(candidate).trim().toLowerCase();
      const cNorm = normalizeSymbolToken(candidate).toLowerCase();
      if (cLower === lower || cNorm === norm) return entry;
    }
  }
  return null;
}

export function filterSecurities(securities, query) {
  if (!Array.isArray(securities)) return [];
  const trimmed = String(query ?? '').trim();
  if (!trimmed) return securities;
  const needle = trimmed.toLowerCase();
  const normNeedle = normalizeSymbolToken(trimmed).toLowerCase();

  return securities.filter(entry => {
    const fields = [
      entry.ticker,
      entry.name,
      entry.exchange,
      ...(entry.aliases || []),
      ...Object.values(entry.provider_symbols || {}),
    ];
    return fields.some(field => {
      const lower = String(field).toLowerCase();
      const norm = normalizeSymbolToken(field).toLowerCase();
      return lower.includes(needle) || (normNeedle && norm.includes(normNeedle));
    });
  });
}

export function formatMoney(value, currency = 'USD') {
  if (value == null || !Number.isFinite(Number(value))) return 'Unavailable';
  return Number(value).toLocaleString('en-US', {
    style: 'currency',
    currency: currency || 'USD',
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

export function describeSignedMove(changePct, changeAmount = null, currency = 'USD') {
  if (changePct == null || !Number.isFinite(Number(changePct))) {
    return { word: 'Unavailable', cssClass: 'unavailable', text: 'Unavailable' };
  }
  const pct = Number(changePct);
  const absPct = `${Math.abs(pct).toFixed(2)}%`;
  const hasAmount = changeAmount != null && Number.isFinite(Number(changeAmount));
  const absAmountText = hasAmount ? `${formatMoney(Math.abs(Number(changeAmount)), currency)} ` : '';

  if (pct > 0) {
    return {
      word: 'Up',
      cssClass: 'up',
      text: hasAmount ? `Up ${absAmountText}(+${absPct})` : `Up ${absPct}`,
    };
  }
  if (pct < 0) {
    return {
      word: 'Down',
      cssClass: 'down',
      text: hasAmount ? `Down ${absAmountText}(-${absPct})` : `Down ${absPct}`,
    };
  }
  return {
    word: 'Flat',
    cssClass: 'flat',
    text: hasAmount ? `Flat ${absAmountText}(0.00%)` : 'Flat 0.00%',
  };
}

const etFormatter = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York',
  year: 'numeric',
  month: 'short',
  day: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
  hour12: true,
});

const utcDateFormatter = new Intl.DateTimeFormat('en-US', {
  timeZone: 'UTC',
  year: 'numeric',
  month: 'short',
  day: 'numeric',
});

export function formatEtTimestamp(iso) {
  if (!iso) return 'Unavailable';
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return String(iso);
  return `${etFormatter.format(parsed)} ET`;
}

export function formatSessionDate(isoDate) {
  if (!isoDate) return 'Unavailable';
  const parsed = new Date(`${String(isoDate).slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(parsed.getTime())) return String(isoDate);
  return utcDateFormatter.format(parsed);
}

export function formatMarketSessionLabel(session) {
  const labels = {
    regular: 'Regular session',
    pre_market: 'Pre-market',
    after_hours: 'After-hours',
    closed: 'Market closed',
    weekend: 'Weekend (closed)',
  };
  return labels[session] || 'Session unknown';
}

export function formatDelayLabel(delayMinutes) {
  if (delayMinutes == null || !Number.isFinite(Number(delayMinutes))) return 'Delay unknown';
  const mins = Number(delayMinutes);
  if (mins === 0) return 'Real-time';
  return `${mins}-min delay`;
}

export function resolveResearchPath(ticker, relOrAbsPath) {
  const raw = String(relOrAbsPath || '').trim();
  if (!raw) return '';
  if (raw.startsWith('/')) return raw;
  if (raw.startsWith('research/v1/')) return `/${raw}`;
  return `/research/v1/${encodeURIComponent(ticker)}/${raw}`;
}

export function buildChartGeometry(observations, horizon) {
  if (!Array.isArray(observations) || observations.length === 0) {
    return { series: [], points: [], polyline: '', polygon: '', min: null, max: null };
  }
  const count = Number(horizon) + 1;
  const series = observations.slice(-count);
  const closes = series.map(obs => Number(obs.close));
  const min = Math.min(...closes);
  const max = Math.max(...closes);
  const span = max - min || 1;
  const step = series.length > 1 ? 492 / (series.length - 1) : 0;
  const points = series.map((obs, idx) => {
    const x = series.length > 1 ? 4 + idx * step : 250;
    const y = 112 - ((Number(obs.close) - min) * 96) / span;
    return { x: Number(x.toFixed(2)), y: Number(y.toFixed(2)), obs };
  });
  const polyline = points.map(p => `${p.x},${p.y}`).join(' ');
  const firstX = points[0]?.x ?? 4;
  const lastX = points.at(-1)?.x ?? 496;
  const polygon = `${firstX},125 ${polyline} ${lastX},125`;
  return { series, points, polyline, polygon, min, max };
}

export function citationHref(evidenceId, observations = []) {
  const id = String(evidenceId || '');
  const isPrice = id.startsWith('px:') || observations.some(obs => obs.id === id);
  return isPrice ? `#obs-${id}` : `#article-${id}`;
}

export function safeExternalUrl(rawUrl) {
  const text = String(rawUrl ?? '').trim();
  if (!text) return null;
  try {
    const parsed = new URL(text);
    if (parsed.protocol === 'https:' || parsed.protocol === 'http:') {
      return parsed.href;
    }
  } catch {
    return null;
  }
  return null;
}

export function formatSentimentSummary(sentiment) {
  if (!sentiment) return 'Stored sentiment · Provenance unknown';
  if (typeof sentiment === 'string') return `Stored sentiment · ${sentiment} (model provenance unknown)`;
  const label = sentiment.label || 'Unknown';
  const scorePct = Number.isFinite(Number(sentiment.score))
    ? ` (${Math.round(Number(sentiment.score) * 100)}% confidence)`
    : '';
  const modelPart = sentiment.model
    ? `${sentiment.model}${sentiment.revision ? ` · ${sentiment.revision}` : ''}`
    : 'model provenance unknown';
  return `${label}${scorePct} · ${modelPart}`;
}

export function isCompletedResearchSession(entry, now) {
  const close = sessionCloseMs(entry.session_date);
  const collected = Date.parse(entry.collection_at);
  return collected >= close && collected <= now;
}
