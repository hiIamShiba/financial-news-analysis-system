// Both R2 buckets stay private. The public route serves exactly one object.
const reply = (status, extraHeaders = {}) =>
  new Response(null, { status, headers: { "Cache-Control": "no-store", ...extraHeaders } });

const ETAG_PATTERN = /^(?:W\/)?"[0-9a-fA-F]{16,64}(?:-\d+)?"$/;

async function authorized(request, env) {
  if (!env.OBSERVER_TOKEN) return false;
  const encoder = new TextEncoder();
  const suppliedHash = new Uint8Array(
    await crypto.subtle.digest("SHA-256", encoder.encode(request.headers.get("Authorization") || ""))
  );
  const expectedHash = new Uint8Array(
    await crypto.subtle.digest("SHA-256", encoder.encode("Bearer " + env.OBSERVER_TOKEN))
  );
  return crypto.subtle.timingSafeEqual(suppliedHash, expectedHash);
}

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    const history = pathname === "/history-v1.json";
    if (!history && pathname !== "/status.json") return reply(404);
    const isPublicRead = !history && (request.method === "GET" || request.method === "HEAD");
    if (!history && request.method === "OPTIONS") {
      return reply(204, {
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
        "Access-Control-Allow-Headers": "If-None-Match",
      });
    }
    if (!isPublicRead && !(await authorized(request, env))) return reply(403);
    const bucket = history ? env.HISTORY : env.STATUS;
    const key = pathname.slice(1);
    if (request.method === "GET" || request.method === "HEAD") {
      const object = request.method === "HEAD" ? await bucket.head(key) : await bucket.get(key);
      if (!object) return reply(404);
      return new Response(request.method === "HEAD" ? null : object.body, { headers: {
        "ETag": object.httpEtag,
        "Content-Type": "application/json",
        "Cache-Control": "no-store",
        "X-Content-Type-Options": "nosniff",
        ...(!history && { "Access-Control-Allow-Origin": "*" }),
      } });
    }
    if (request.method !== "PUT") return reply(405);
    const match = request.headers.get("If-Match");
    const create = request.headers.get("If-None-Match");
    const onlyIf = new Headers();
    if (create === "*" && match === null) onlyIf.set("If-None-Match", "*");
    else if (create === null && match !== null && ETAG_PATTERN.test(match)) onlyIf.set("If-Match", match);
    else return reply(428);

    const maxBytes = (history ? 8 : 2) * 1024 * 1024;
    const contentLengthHeader = request.headers.get("Content-Length");
    if (contentLengthHeader === null) return reply(411);
    const length = Number(contentLengthHeader);
    if (!Number.isInteger(length) || length <= 0 || length > maxBytes) return reply(413);
    const bodyBytes = await request.arrayBuffer();
    if (bodyBytes.byteLength <= 0 || bodyBytes.byteLength > maxBytes) return reply(413);
    const written = await bucket.put(key, bodyBytes, { onlyIf });
    return reply(written ? 204 : 412);
  },
};
