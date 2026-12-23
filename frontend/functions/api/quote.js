import securities from '../../../data/reference/securities.json' with { type: 'json' };
import { buildSecurityLookup, createQuoteHandler, resolveSecurity } from '../../lib/quote-handler.js';

const lookup = buildSecurityLookup(securities);
const quoteHandler = createQuoteHandler({ securities });

export async function onRequestGet(context) {
  // Always enforce Origin validation, ticker allowlist, and per-IP rate limiting before reading edge cache.
  const denied = quoteHandler.checkAccess(context.request, context.env);
  if (denied) return denied;

  const url = new URL(context.request.url);
  const security = resolveSecurity(lookup, url.searchParams.get('ticker'));
  const edgeCache = typeof caches !== 'undefined' ? caches.default : null;

  // Serve from Cloudflare's shared POP cache keyed strictly by canonical ticker (ignores cache-busting params).
  const cacheKey = security
    ? new Request(`https://quote-cache.internal/api/quote?ticker=${encodeURIComponent(security.ticker)}`, {
        method: 'GET',
      })
    : null;

  if (edgeCache && cacheKey) {
    const cachedRes = await edgeCache.match(cacheKey);
    if (cachedRes) {
      const hit = new Response(cachedRes.body, cachedRes);
      hit.headers.set('X-Quote-Cache', 'EDGE-HIT');
      return hit;
    }
  }

  const response = await quoteHandler(context.request, context.env, { skipAccessCheck: true });
  if (edgeCache && cacheKey && response.status === 200) {
    const cloned = response.clone();
    const cacheWrite = cloned.json().then(body => {
      if (body?.status === 'ok') {
        const toCache = new Response(JSON.stringify(body), {
          status: 200,
          headers: response.headers,
        });
        return edgeCache.put(cacheKey, toCache);
      }
      return undefined;
    }).catch(() => {});
    if (typeof context.waitUntil === 'function') {
      context.waitUntil(cacheWrite);
    }
  }
  return response;
}

export async function onRequest(context) {
  if ((context.request.method || 'GET').toUpperCase() === 'GET') {
    return onRequestGet(context);
  }
  return quoteHandler(context.request, context.env);
}
