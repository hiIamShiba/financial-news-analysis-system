// Both R2 buckets stay private. The public route serves exactly one object.
const reply = status => new Response(null, { status, headers: { "Cache-Control": "no-store" } });

function authorized(request, env) {
  if (!env.OBSERVER_TOKEN) return false;
  const encoder = new TextEncoder();
  const supplied = encoder.encode(request.headers.get("Authorization") || "");
  const expected = encoder.encode("Bearer " + env.OBSERVER_TOKEN);
  return supplied.length === expected.length && crypto.subtle.timingSafeEqual(supplied, expected);
}

export default {
  async fetch(request, env) {
    const { pathname } = new URL(request.url);
    const history = pathname === "/history-v1.json";
    if (!history && pathname !== "/status.json") return reply(404);
    if ((history || request.method !== "GET") && !authorized(request, env)) return reply(403);
    const bucket = history ? env.HISTORY : env.STATUS;
    const key = pathname.slice(1);
    if (request.method === "GET") {
      const object = await bucket.get(key);
      if (!object) return reply(404);
      return new Response(object.body, { headers: {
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
    else if (create === null && /^"[0-9a-f]{32}"$/.test(match)) onlyIf.set("If-Match", match);
    else return reply(428);

    const length = Number(request.headers.get("Content-Length"));
    if (!Number.isInteger(length) || length <= 0 || length > (history ? 8 : 2) * 1024 * 1024) return reply(413);
    const written = await bucket.put(key, request.body, { onlyIf });
    return reply(written ? 204 : 412);
  },
};
