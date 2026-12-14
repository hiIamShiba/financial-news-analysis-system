import { test } from "node:test";
import assert from "node:assert/strict";
import { timingSafeEqual } from "node:crypto";
import worker from "./worker.mjs";

crypto.subtle.timingSafeEqual = timingSafeEqual;
const auth = { Authorization: "Bearer fixture" };
const request = (env, path, method = "GET", headers = {}) => worker.fetch(
  new Request("https://test.invalid/" + path, { method, headers }), env
);

test("only status is publicly readable and unauthorized requests never touch R2", async () => {
  const env = { OBSERVER_TOKEN: "fixture" };
  for (const method of ["GET", "PUT", "HEAD"]) {
    assert.equal((await request(env, "history-v1.json", method)).status, 403);
    assert.equal((await request(env, "other", method)).status, 404);
  }
  assert.equal((await request(env, "status.json", "PUT", { Authorization: "Bearer invalid" })).status, 403);
  assert.equal((await request({}, "history-v1.json", "GET", auth)).status, 403);
  env.STATUS = { get: async key => ({ httpEtag: '"test"', body: key }) };
  const result = await request(env, "status.json");
  assert.equal(await result.text(), "status.json");
  assert.equal(result.headers.get("Cache-Control"), "no-store");
  assert.equal(result.headers.get("Access-Control-Allow-Origin"), "*");
});

test("R2 writes require exact conditions and bounded sizes", async () => {
  const writes = [];
  const env = { OBSERVER_TOKEN: "fixture", HISTORY: {
    put: async (key, body, { onlyIf }) => {
      writes.push([key, ...onlyIf.entries()]);
      return writes.length === 1 ? {} : null;
    },
  } };
  const put = headers => request(env, "history-v1.json", "PUT", { ...auth, "Content-Length": "2", ...headers });
  const etag = '"' + "a".repeat(32) + '"';
  assert.equal((await put({})).status, 428);
  assert.equal((await put({ "If-Match": "*" })).status, 428);
  for (const invalidLength of ["-1", "0", "1.5", "abc"]) {
    assert.equal((await put({ "If-None-Match": "*", "Content-Length": invalidLength })).status, 413);
  }
  assert.equal((await put({ "If-None-Match": "*", "Content-Length": "9000000" })).status, 413);
  assert.equal((await put({ "If-None-Match": "*" })).status, 204);
  assert.equal((await put({ "If-Match": etag })).status, 412);
  assert.deepEqual(writes, [
    ["history-v1.json", ["if-none-match", "*"]],
    ["history-v1.json", ["if-match", etag]],
  ]);
});
