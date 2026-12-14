import { test } from "node:test";
import assert from "node:assert/strict";
import worker, { dispatchObserver, isDueInNewYork } from "./worker.mjs";

function simulateDay(dateUtc) {
  const start = Date.parse(`${dateUtc}T00:00:00Z`);
  const due = [];
  for (let hour = 0; hour < 24; hour += 1) {
    const minutes = (hour === 22 || hour === 23 || hour === 0) ? [0, 15, 30, 45] : [0];
    for (const minute of minutes) {
      const ts = start + (hour * 60 + minute) * 60_000;
      if (isDueInNewYork(ts)) due.push(new Date(ts).toISOString());
    }
  }
  return due;
}

test("isDueInNewYork fires exactly 30 times per day across winter and summer DST offsets", () => {
  const winter = simulateDay("2026-12-14");
  assert.equal(winter.length, 30);
  // 18:15..19:45 EST = 23:15..00:45 UTC; 22:15..22:45 UTC (17:15..17:45 EST) are skipped.
  assert.ok(!winter.includes("2026-12-14T22:15:00.000Z"));
  assert.ok(winter.includes("2026-12-14T23:15:00.000Z"));
  assert.ok(winter.includes("2026-12-14T00:45:00.000Z"));

  const summer = simulateDay("2026-07-14");
  assert.equal(summer.length, 30);
  // 18:15..19:45 EDT = 22:15..23:45 UTC; 00:15..00:45 UTC (20:15..20:45 EDT) are skipped.
  assert.ok(summer.includes("2026-07-14T22:15:00.000Z"));
  assert.ok(summer.includes("2026-07-14T23:45:00.000Z"));
  assert.ok(!summer.includes("2026-07-14T00:15:00.000Z"));
});

test("cron worker has no HTTP fetch handler and skips non-due UTC triggers", async () => {
  assert.equal(worker.fetch, undefined);
  await worker.scheduled({ scheduledTime: Date.parse("2026-12-14T22:15:00Z") }, {});
});

test("dispatchObserver sends exact workflow_dispatch payload and never leaks token on failure", async () => {
  const token = "github_pat_fixture_secret_value";
  const calls = [];
  const okFetch = async (url, init) => {
    calls.push([url, init]);
    return new Response(null, { status: 204 });
  };

  await dispatchObserver({ GITHUB_DISPATCH_TOKEN: token }, okFetch);
  assert.equal(calls.length, 1);
  assert.equal(
    calls[0][0],
    "https://api.github.com/repos/hiIamShiba/financial-news-analysis-system/actions/workflows/observe-status.yml/dispatches",
  );
  assert.equal(calls[0][1].method, "POST");
  assert.equal(calls[0][1].headers.Authorization, `Bearer ${token}`);
  assert.equal(calls[0][1].headers["User-Agent"], "NewsStatusCron/1");
  assert.deepEqual(JSON.parse(calls[0][1].body), {
    ref: "main",
    inputs: { publish: "true", scheduled: "true" },
  });

  await assert.rejects(
    () => dispatchObserver({}, okFetch),
    /Missing GITHUB_DISPATCH_TOKEN secret/,
  );

  for (const status of [401, 500]) {
    await assert.rejects(
      () => dispatchObserver({ GITHUB_DISPATCH_TOKEN: token }, async () => new Response(token, { status })),
      err => err instanceof Error && err.message.includes(`HTTP ${status}`) && !err.message.includes(token),
    );
  }
});
