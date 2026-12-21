const counts = ['requests', 'retries', 'disk_cache_hits', 'memory_cache_hits', 'empty_probe_rounds',
  'scored_articles', 'new_articles'];
const times = ['collection_s', 'collection_cpu_s', 'inference_s', 'inference_cpu_s', 'execution_s'];
const measurements = [...counts, ...times, 'scored_per_inference_second'];
const computeServices = { cloud_run: 'cloud_run', github: 'github_actions' };
const exclusions = ['research_providers', 'storage_and_deployment', 'observer', 'taxes_and_credits',
  'active_and_unobserved_attempts'];
const dayMilliseconds = 86400000;
const newYork = new Intl.DateTimeFormat('en-CA', {
  timeZone: 'America/New_York', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
});

function requireResource(condition, label) {
  if (!condition) throw new Error('Invalid public resource ' + label);
}

function keys(value, expected, label) {
  requireResource(value && typeof value === 'object' && !Array.isArray(value)
    && Object.keys(value).length === expected.length
    && expected.every(key => Object.hasOwn(value, key)), label);
}

function date(value) {
  if (typeof value !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000')) return NaN;
  const instant = Date.parse(value);
  return Number.isFinite(instant) && new Date(instant).toISOString().slice(0, 10) === value ? instant : NaN;
}

function timestamp(value) {
  requireResource(typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z$/.test(value)
    && Number.isFinite(date(value.slice(0, 10))) && value.slice(11, 13) < '24' && Number.isFinite(Date.parse(value)),
  'timestamp');
  // Retain the last three fractional digits when ordering attempts.
  const fraction = value.split('.')[1]?.slice(0, -1) ?? '';
  return Date.parse(value) + Number(fraction.padEnd(6, '0').slice(3)) / 1000;
}

const count = value => Number.isSafeInteger(value) && value >= 0;
const number = value => Number.isFinite(value) && value >= 0;
const equalNumber = (actual, expected) => number(actual) && number(expected)
  && Math.abs(actual - expected) <= Math.max(actual, expected) * 1e-9;

function localParts(value) {
  return Object.fromEntries(newYork.formatToParts(new Date(value)).map(({ type, value }) => [type, value]));
}

function day(parts) {
  return date(parts.year.padStart(4, '0') + '-' + parts.month + '-' + parts.day);
}

function validateEstimate(estimate, rows, value) {
  if (estimate === null) return;
  keys(estimate, ['currency', 'rate_date', 'services', 'exclusions', 'attempts', 'new_articles',
    'total_cost', 'per_1000_new_articles'], 'estimate');
  requireResource(estimate.currency === 'USD' && date(estimate.rate_date) <= date(value.period_end_at.slice(0, 10)),
    'rate date');
  requireResource(rows.every(row => Object.hasOwn(computeServices, row.source)
    && row.requests !== null && row.execution_s !== null && row.new_articles !== null), 'estimate coverage');
  const services = [...new Set(['finnhub', ...rows.map(row => computeServices[row.source])])].sort();
  requireResource(Array.isArray(estimate.services) && estimate.services.length === services.length
    && services.every((service, index) => estimate.services[index] === service), 'services');
  requireResource(Array.isArray(estimate.exclusions) && estimate.exclusions.length === exclusions.length
    && exclusions.every((exclusion, index) => estimate.exclusions[index] === exclusion), 'exclusions');
  requireResource(estimate.attempts === rows.length && count(estimate.new_articles) && estimate.new_articles > 0
    && estimate.new_articles === rows.reduce((total, row) => total + row.new_articles, 0), 'estimate base');
  requireResource(number(estimate.total_cost)
    && equalNumber(estimate.per_1000_new_articles, estimate.total_cost / estimate.new_articles * 1000),
  'estimate amount');
}

export function validateResources(value) {
  keys(value, ['period_start_at', 'period_end_at', 'attempts', 'estimate'], 'section');
  const start = timestamp(value.period_start_at);
  const end = timestamp(value.period_end_at);
  const localStart = localParts(start);
  requireResource(localStart.hour === '00' && localStart.minute === '00' && localStart.second === '00'
    && start % 1000 === 0 && day(localParts(end)) - day(localStart) === 29 * dayMilliseconds, 'period');
  requireResource(Array.isArray(value.attempts) && value.attempts.length > 0, 'attempts');
  const sequences = new Set();
  let previousAt = Infinity;
  let previousSequence = Infinity;
  for (const row of value.attempts) {
    keys(row, ['sequence', 'started_at', 'outcome', 'source', ...measurements], 'attempt');
    const started = timestamp(row.started_at);
    requireResource(count(row.sequence) && row.sequence > 0 && !sequences.has(row.sequence), 'sequence');
    sequences.add(row.sequence);
    requireResource(start <= started && started <= end
      && (started < previousAt || (started === previousAt && row.sequence <= previousSequence)), 'attempt time');
    previousAt = started;
    previousSequence = row.sequence;
    requireResource(['passed', 'failed', 'unknown'].includes(row.outcome), 'outcome');
    requireResource(['cloud_run', 'github', 'unknown'].includes(row.source), 'source');
    requireResource(measurements.some(key => row[key] !== null), 'measurements');
    for (const key of counts) requireResource(row[key] === null || count(row[key]), key);
    for (const key of times) requireResource(row[key] === null || number(row[key]), key);
    requireResource(row.requests === null || row.retries === null || row.retries <= row.requests, 'retry count');
    const rate = row.scored_articles !== null && row.inference_s > 0 ? row.scored_articles / row.inference_s : null;
    const expected = number(rate) ? rate : null;
    const actual = row.scored_per_inference_second;
    requireResource(expected === null ? actual === null : equalNumber(actual, expected), 'throughput');
  }
  validateEstimate(value.estimate, value.attempts, value);
}
