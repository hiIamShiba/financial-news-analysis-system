import securities from '../../../data/reference/securities.json' with { type: 'json' };

export const MODEL_CLASSES = ['Positive', 'Neutral', 'Negative'];
const TICKERS = new Set(securities.securities.map(row => row.ticker));

function requireValid(condition) {
  if (!condition) throw new Error('Invalid model monitoring evidence');
}

function object(value) {
  return value && typeof value === 'object' && !Array.isArray(value);
}

function keys(value, expected) {
  requireValid(object(value) && Object.keys(value).length === expected.length &&
    expected.every(key => Object.hasOwn(value, key)));
}

function count(value) {
  return Number.isSafeInteger(value) && value >= 0;
}

function sum(values) {
  return values.reduce((total, value) => total + value, 0);
}

function classes(value, total) {
  keys(value, MODEL_CLASSES);
  const counts = Object.values(value);
  requireValid(counts.every(count) && sum(counts) === total);
}

function state(row) {
  const { scored, baseline } = row;
  if (scored < 100 || baseline.scored < 1000 || baseline.days < 14) return 'building_baseline';
  return MODEL_CLASSES.some(label => modelClassShift(row, label)) ? 'review' : 'stable';
}

export function modelClassShift(row, label) {
  const recent = BigInt(row.scored);
  const prior = BigInt(row.baseline.scored);
  const difference = BigInt(row.classes[label]) * prior - BigInt(row.baseline.classes[label]) * recent;
  return 100n * (difference < 0n ? -difference : difference) >= 15n * recent * prior;
}

export function validateModel(model) {
  keys(model, ['day', 'revisions']);
  requireValid(typeof model.day === 'string' && /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(model.day) &&
    !model.day.startsWith('0000'));
  const instant = new Date(`${model.day}T00:00:00Z`);
  requireValid(Number.isFinite(instant.getTime()) && instant.toISOString().slice(0, 10) === model.day);
  requireValid(Array.isArray(model.revisions) && model.revisions.length > 0);
  const revisions = new Set();
  for (const row of model.revisions) {
    keys(row, ['revision', 'scored', 'missing_scores', 'edited_scored', 'classes', 'mean_score',
      'score_buckets', 'below_060', 'ticker_counts', 'baseline', 'state']);
    const { revision, scored, missing_scores, edited_scored, mean_score, score_buckets, below_060,
      ticker_counts, baseline } = row;
    requireValid(typeof revision === 'string' && revision.length === 40 && /^[0-9a-f]{40}$/.test(revision) &&
      !revisions.has(revision));
    revisions.add(revision);
    requireValid([scored, missing_scores, edited_scored, below_060].every(count) &&
      (scored > 0 || missing_scores > 0 || edited_scored > 0));
    classes(row.classes, scored);
    requireValid(scored ? Number.isFinite(mean_score) && mean_score >= 0 && mean_score <= 1 : mean_score === null);
    requireValid(Array.isArray(score_buckets) && score_buckets.length === 10 && [...score_buckets].every(count) &&
      sum(score_buckets) === scored && sum(score_buckets.slice(0, 6)) === below_060);
    requireValid(object(ticker_counts) && Object.entries(ticker_counts).every(([ticker, value]) =>
      TICKERS.has(ticker) && count(value) && value > 0 && value <= scored));
    keys(baseline, ['scored', 'days', 'classes']);
    requireValid(count(baseline.scored) && count(baseline.days) && baseline.days <= Math.min(28, baseline.scored) &&
      Boolean(baseline.days) === Boolean(baseline.scored));
    classes(baseline.classes, baseline.scored);
    requireValid(row.state === state(row));
  }
}
