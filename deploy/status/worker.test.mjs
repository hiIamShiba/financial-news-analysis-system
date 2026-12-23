import { test } from "node:test";
import assert from "node:assert/strict";
import { timingSafeEqual } from "node:crypto";
import worker from "./worker.mjs";

crypto.subtle.timingSafeEqual = timingSafeEqual;
const auth = { Authorization: "Bearer fixture" };
const request = (env, path, method = "GET", headers = {}, body = undefined) => worker.fetch(
  new Request("https://test.invalid/" + path, { method, headers, body }), env
);

test("only status is publicly readable and unauthorized requests never touch R2", async () => {
  const env = { OBSERVER_TOKEN: "fixture" };
  for (const method of ["GET", "PUT", "HEAD"]) {
    assert.equal((await request(env, "history-v1.json", method)).status, 403);
    assert.equal((await request(env, "other", method)).status, 404);
  }
  assert.equal((await request(env, "status.json", "PUT", { Authorization: "Bearer invalid" })).status, 403);
  assert.equal((await request(env, "status.json", "PUT", { Authorization: "Bearer short" })).status, 403);
  assert.equal((await request({}, "history-v1.json", "GET", auth)).status, 403);
  const calls = [];
  env.STATUS = {
    get: async key => { calls.push(["get", key]); return { httpEtag: '"test"', body: key }; },
    head: async key => { calls.push(["head", key]); return { httpEtag: '"test"' }; },
  };
  const result = await request(env, "status.json");
  assert.equal(await result.text(), "status.json");
  assert.equal(result.headers.get("Cache-Control"), "no-store");
  assert.equal(result.headers.get("Access-Control-Allow-Origin"), "*");

  const head = await request(env, "status.json", "HEAD");
  assert.equal(head.status, 200);
  assert.equal(await head.text(), "");
  assert.equal(head.headers.get("ETag"), '"test"');
  assert.deepEqual(calls, [["get", "status.json"], ["head", "status.json"]]);

  const options = await request(env, "status.json", "OPTIONS");
  assert.equal(options.status, 204);
  assert.equal(options.headers.get("Access-Control-Allow-Origin"), "*");
});

test("R2 writes require exact conditions and bounded sizes", async () => {
  const writes = [];
  const env = { OBSERVER_TOKEN: "fixture", HISTORY: {
    put: async (key, body, { onlyIf }) => {
      writes.push([key, ...onlyIf.entries()]);
      return writes.length === 1 || writes.length === 3 ? {} : null;
    },
  } };
  const put = (headers, body = "{}") =>
    request(env, "history-v1.json", "PUT", { ...auth, ...headers }, body);
  const etag = '"' + "a".repeat(32) + '"';
  const multipartEtag = '"' + "b".repeat(32) + '-2"';
  assert.equal((await put({ "Content-Length": "2" })).status, 428);
  assert.equal((await put({ "If-Match": "*", "Content-Length": "2" })).status, 428);
  assert.equal((await put({ "If-None-Match": "*" })).status, 411);
  for (const invalidLength of ["-1", "0", "1.5", "abc"]) {
    assert.equal((await put({ "If-None-Match": "*", "Content-Length": invalidLength })).status, 413);
  }
  assert.equal((await put({ "If-None-Match": "*", "Content-Length": "9000000" })).status, 413);
  assert.equal((await put({ "If-None-Match": "*", "Content-Length": "2" })).status, 204);
  assert.equal((await put({ "If-Match": etag, "Content-Length": "2" })).status, 412);
  assert.equal((await put({ "If-Match": multipartEtag, "Content-Length": "2" })).status, 204);
  assert.deepEqual(writes, [
    ["history-v1.json", ["if-none-match", "*"]],
    ["history-v1.json", ["if-match", etag]],
    ["history-v1.json", ["if-match", multipartEtag]],
  ]);
});
