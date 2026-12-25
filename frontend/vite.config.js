import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { resolveResearchPath } from './src/lib/research.js';
import { readSnapshot } from './snapshot.js';
import { createQuoteHandler } from './lib/quote-handler.js';
import { createHash } from 'node:crypto';
import { existsSync, readdirSync, readFileSync, statSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const REPO_ROOT = path.resolve(__dirname, '..');

// Keep synchronized with SHADOW_KEYS in src/app/assessment_pipeline.py (checked case-insensitively).
const FORBIDDEN_SHADOW_KEYS = new Set([
  'shadow',
  'shadow_assessment',
  'raw_llm_response',
  'raw_response',
  'prompt',
  'prompt_revision',
  'schema_revision',
  'policy_revision',
  'model_provider',
  'model_id',
  'latency_ms',
  'token_usage',
  'estimated_cost_usd',
  'api_key',
  'groq_api_key',
  'finnhub_api_key',
  'authorization',
  'secret',
  'secrets',
  'credentials',
  'credential',
  'access_token',
  'refresh_token',
]);
const CREDENTIAL_PATTERNS = [
  /FINNHUB_API_KEY(?:_BACKUP|S)?/,
  /GROQ_API_KEY(?:_BACKUP|S)?/,
  /\bgsk_[A-Za-z0-9]{20,}/,
];

const STATIC_SECURITY_HEADERS = {
  'Content-Security-Policy': "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self' https://financial-news-status.tuthephong4629.workers.dev/status.json; font-src 'self'; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'",
  'X-Content-Type-Options': 'nosniff',
  'X-Frame-Options': 'DENY',
  'Referrer-Policy': 'strict-origin-when-cross-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=(), payment=(), usb=()',
};

function readSecuritiesCatalog() {
  const catalogPath = path.join(REPO_ROOT, 'data', 'reference', 'securities.json');
  return JSON.parse(readFileSync(catalogPath, 'utf8'));
}

function collectFilesRecursively(dirPath, prefix = '', { includeHidden = false } = {}) {
  const found = [];
  if (!existsSync(dirPath)) return found;
  for (const entry of readdirSync(dirPath, { withFileTypes: true })) {
    const hidden = entry.name.startsWith('.');
    if (hidden && !includeHidden) continue;
    const abs = path.join(dirPath, entry.name);
    const rel = prefix ? `${prefix}/${entry.name}` : entry.name;
    if (entry.isDirectory()) {
      found.push(...collectFilesRecursively(abs, rel, { includeHidden }));
    } else if (entry.isFile()) {
      found.push({ abs, rel, hidden });
    }
  }
  return found;
}

function resolveResearchDataDir() {
  const envDir = process.env.RESEARCH_DATA_DIR?.trim();
  if (envDir) {
    const resolved = path.isAbsolute(envDir) ? envDir : path.resolve(process.cwd(), envDir);
    const nested = path.join(resolved, 'research', 'v1');
    return existsSync(nested) && statSync(nested).isDirectory() ? nested : resolved;
  }
  const published = path.join(REPO_ROOT, 'data', 'published', 'research', 'v1');
  if (collectFilesRecursively(published).length > 0) return published;
  const fixture = path.join(REPO_ROOT, 'data', 'fixtures', 'reports', 'research', 'v1');
  if (collectFilesRecursively(fixture).length > 0) return fixture;
  return null;
}

function assertNoPrivateData(value, sourceLabel) {
  if (Array.isArray(value)) {
    for (const item of value) assertNoPrivateData(item, sourceLabel);
    return;
  }
  if (value && typeof value === 'object') {
    for (const [key, nested] of Object.entries(value)) {
      if (FORBIDDEN_SHADOW_KEYS.has(key.toLowerCase())) {
        throw new Error(`Forbidden shadow field "${key}" found in public research asset ${sourceLabel}`);
      }
      assertNoPrivateData(nested, sourceLabel);
    }
  }
}

export function loadResearchAssets(researchDir = resolveResearchDataDir()) {
  const allAssets = new Map();
  const researchAssets = new Map();
  if (!researchDir || !existsSync(researchDir)) return researchAssets;
  // Validate every file on disk (including superseded bundles and dotfiles)
  // before emitting only index.json and the bundles it references.
  for (const { abs, rel, hidden } of collectFilesRecursively(researchDir, '', { includeHidden: true })) {
    const raw = readFileSync(abs, 'utf8');
    for (const pattern of CREDENTIAL_PATTERNS) {
      if (pattern.test(raw)) {
        throw new Error(`Credential pattern ${pattern} detected in public research asset ${rel}`);
      }
    }
    if (rel.endsWith('.json')) {
      const parsed = JSON.parse(raw);
      assertNoPrivateData(parsed, rel);
    }
    if (hidden || rel.split('/').some(part => part.startsWith('.'))) continue;
    const assetPath = `research/v1/${rel.replaceAll('\\', '/')}`;
    allAssets.set(assetPath, raw);
  }
  for (const [key, raw] of allAssets) {
    if (!key.endsWith('/index.json')) continue;
    const index = JSON.parse(raw);
    const ticker = path.posix.basename(path.posix.dirname(key));
    for (const entry of index.sessions || []) {
      const bundleKey = resolveResearchPath(ticker, entry.path).slice(1);
      const bundleRaw = allAssets.get(bundleKey);
      if (bundleRaw == null) {
        throw new Error(`Missing indexed research bundle "${bundleKey}" referenced by ${key}`);
      }
      const bundle = JSON.parse(bundleRaw);
      entry.collection_at = bundle.collection_at ?? null;
      researchAssets.set(bundleKey, bundleRaw);
    }
    researchAssets.set(key, JSON.stringify(index));
  }
  return researchAssets;
}

let cachedBundleData = null;

function getBundleData() {
  if (cachedBundleData) return cachedBundleData;
  const securitiesCatalog = readSecuritiesCatalog();
  const snapshot = readSnapshot();
  const rows = Object.entries(snapshot)
    .map(([id, { title, summary, pubDate, publisher, link, affected_tickers, sentiment, sentiment_score }]) =>
      ({ id, title, summary, pubDate, publisher, link, affected_tickers, sentiment, sentiment_score }))
    .sort((a, b) => b.pubDate.localeCompare(a.pubDate) || a.id.localeCompare(b.id));

  const companies = new Map();
  // Older citation links carry only an ID. Keep their lookup off the initial
  // load and split it by ID suffix so recovery only downloads one small file.
  const lookup = new Map();
  const dailyCounts = new Map();
  for (const { affected_tickers, ...article } of rows) {
    const day = article.pubDate.slice(0, 10);
    const primary = [...affected_tickers].sort()[0];
    for (const ticker of affected_tickers) {
      if (!companies.has(ticker)) companies.set(ticker, []);
      companies.get(ticker).push(article);
      const key = ticker + day;
      const offset = dailyCounts.get(key) ?? 0;
      dailyCounts.set(key, offset + 1);
      if (ticker === primary && /^\d+$/.test(article.id)) {
        const suffix = article.id.slice(-2);
        if (!lookup.has(suffix)) lookup.set(suffix, {});
        lookup.get(suffix)[article.id] = [ticker, day, offset];
      }
    }
  }
  const assets = new Map();
  const citationPaths = {};
  for (const [suffix, entries] of lookup) {
    const source = JSON.stringify(entries);
    const hash = createHash('sha256').update(source).digest('hex').slice(0, 16);
    const assetPath = `news/citations-${suffix}-${hash}.json`;
    assets.set(assetPath, source);
    citationPaths[suffix] = assetPath;
  }
  const coverage = {};
  for (const [ticker, articles] of companies) {
    const months = new Map();
    for (const article of articles) {
      const month = article.pubDate.slice(0, 7);
      if (!months.has(month)) months.set(month, []);
      months.get(month).push(article);
    }
    const paths = [];
    const monthMeta = [];
    for (const [month, records] of [...months.entries()].sort((a, b) => b[0].localeCompare(a[0]))) {
      const source = JSON.stringify(records);
      const hash = createHash('sha256').update(source).digest('hex').slice(0, 16);
      const assetPath = `news/${ticker}-${month}-${hash}.json`;
      assets.set(assetPath, source);
      paths.push(assetPath);
      const counts = { Positive: 0, Neutral: 0, Negative: 0 };
      for (const rec of records) {
        if (rec.sentiment in counts) counts[rec.sentiment]++;
      }
      monthMeta.push({ month, path: assetPath, count: records.length, counts });
    }
    coverage[ticker] = {
      paths,
      months: monthMeta,
      count: articles.length,
      first: articles.at(-1).pubDate,
      last: articles[0].pubDate,
    };
  }

  for (const [assetPath, source] of loadResearchAssets()) {
    assets.set(assetPath, source);
  }

  const replay = {
    citationPaths,
    count: rows.length,
    first: rows.length ? rows.at(-1).pubDate : '',
    last: rows.length ? rows[0].pubDate : '',
    coverage,
  };
  const quoteHandler = createQuoteHandler({ securities: securitiesCatalog });
  cachedBundleData = { securitiesCatalog, assets, replay, quoteHandler };
  return cachedBundleData;
}

function registerDashboardMiddleware(middlewares, { applySecurityHeaders = false } = {}) {
  const { assets, quoteHandler } = getBundleData();
  middlewares.use(async (req, res, next) => {
    const pathname = (req.url || '/').split('?')[0];
    if (pathname === '/api/quote') {
      try {
        const host = req.headers.host || 'localhost';
        const webReq = new Request(`http://${host}${req.url}`, {
          method: req.method,
          headers: req.headers,
        });
        const webRes = await quoteHandler(webReq, process.env);
        res.statusCode = webRes.status;
        webRes.headers.forEach((value, key) => res.setHeader(key, value));
        res.end(Buffer.from(await webRes.arrayBuffer()));
      } catch {
        res.statusCode = 500;
        res.setHeader('Content-Type', 'application/json');
        res.end(JSON.stringify({ error: 'Quote handler failed.', status: 'unavailable' }));
      }
      return;
    }

    if (applySecurityHeaders) {
      for (const [header, value] of Object.entries(STATIC_SECURITY_HEADERS)) {
        res.setHeader(header, value);
      }
    }

    const assetKey = pathname.startsWith('/') ? pathname.slice(1) : pathname;
    const source = assets.get(assetKey);
    if (!source) return next();
    res.setHeader('Content-Type', 'application/json; charset=utf-8');
    res.end(source);
  });
}

export default defineConfig({
  plugins: [svelte(), {
    name: 'dashboard-data',
    config() {
      const { replay, securitiesCatalog } = getBundleData();
      return {
        define: {
          __REPLAY__: JSON.stringify(replay),
          __SECURITIES__: JSON.stringify(securitiesCatalog),
        },
      };
    },
    configureServer(server) {
      // Skip strict production CSP headers in dev mode so Vite HMR works cleanly.
      registerDashboardMiddleware(server.middlewares, { applySecurityHeaders: false });
    },
    configurePreviewServer(server) {
      registerDashboardMiddleware(server.middlewares, { applySecurityHeaders: true });
    },
    generateBundle() {
      const { assets } = getBundleData();
      for (const [fileName, source] of assets) {
        this.emitFile({ type: 'asset', fileName, source });
      }
    },
  }],
});
