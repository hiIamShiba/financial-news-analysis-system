// Cron-only dispatcher. Exposes no HTTP fetch route and holds no R2 or Google credentials.
const DISPATCH_URL =
  "https://api.github.com/repos/hiIamShiba/financial-news-analysis-system/actions/workflows/observe-status.yml/dispatches";
const NY_CLOCK = new Intl.DateTimeFormat("en-US", {
  timeZone: "America/New_York",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

export function isDueInNewYork(timestampMs) {
  const parts = Object.fromEntries(NY_CLOCK.formatToParts(new Date(timestampMs)).map(p => [p.type, p.value]));
  const hour = Number(parts.hour);
  const minute = Number(parts.minute);
  if (minute === 0) return true;
  return (hour === 18 || hour === 19) && (minute === 15 || minute === 30 || minute === 45);
}

export async function dispatchObserver(env, fetchImpl = fetch) {
  if (!env?.GITHUB_DISPATCH_TOKEN) {
    throw new Error("Missing GITHUB_DISPATCH_TOKEN secret");
  }
  const signal = typeof AbortSignal?.timeout === "function" ? AbortSignal.timeout(15_000) : undefined;
  const response = await fetchImpl(DISPATCH_URL, {
    method: "POST",
    headers: {
      "Accept": "application/vnd.github+json",
      "Authorization": `Bearer ${env.GITHUB_DISPATCH_TOKEN}`,
      "Content-Type": "application/json",
      "User-Agent": "NewsStatusCron/1",
      "X-GitHub-Api-Version": "2022-11-28",
    },
    body: JSON.stringify({
      ref: "main",
      inputs: { publish: "true", scheduled: "true" },
    }),
    ...(signal ? { signal } : {}),
  });
  if (response.status !== 204) {
    throw new Error(`GitHub workflow dispatch failed (HTTP ${response.status})`);
  }
}

export default {
  async scheduled(controller, env) {
    if (!isDueInNewYork(controller.scheduledTime)) return;
    await dispatchObserver(env);
  },
};
