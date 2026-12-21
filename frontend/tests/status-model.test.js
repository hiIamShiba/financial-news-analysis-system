import assert from 'node:assert/strict';
import test from 'node:test';
import { modelClassShift, validateModel } from '../src/lib/status-model.js';

function fixture(positive = 46) {
  return {
    day: '2026-12-20',
    revisions: [{
      revision: '1'.repeat(40), scored: 100, missing_scores: 2, edited_scored: 3,
      classes: { Positive: positive, Neutral: 100 - positive, Negative: 0 },
      mean_score: 0.75, score_buckets: [0, 0, 0, 0, 0, 0, 0, 100, 0, 0], below_060: 0,
      ticker_counts: { AAPL: 80 },
      baseline: { scored: 1000, days: 14, classes: { Positive: 300, Neutral: 700, Negative: 0 } },
      state: positive >= 45 ? 'review' : 'stable',
    }],
  };
}

test('case N accepts a qualifying review and a new checkpoint building its baseline', () => {
  const model = fixture();
  model.revisions.push({
    ...structuredClone(model.revisions[0]), revision: '2'.repeat(40), state: 'building_baseline',
    baseline: { scored: 0, days: 0, classes: { Positive: 0, Neutral: 0, Negative: 0 } },
  });
  assert.doesNotThrow(() => validateModel(model));
  assert.equal(modelClassShift(model.revisions[0], 'Positive'), true);
  assert.equal(modelClassShift(model.revisions[0], 'Negative'), false);
});

test('the 15-point threshold includes equality', () => {
  const at = fixture(45);
  const below = fixture(44);
  assert.doesNotThrow(() => validateModel(at));
  assert.doesNotThrow(() => validateModel(below));
  assert.equal(modelClassShift(at.revisions[0], 'Positive'), true);
  assert.equal(modelClassShift(below.revisions[0], 'Positive'), false);
});

test('zero valid scores can retain missing prediction counts', () => {
  const model = fixture();
  Object.assign(model.revisions[0], {
    scored: 0, mean_score: null, ticker_counts: {}, classes: { Positive: 0, Neutral: 0, Negative: 0 },
    score_buckets: Array(10).fill(0), state: 'building_baseline',
  });
  assert.doesNotThrow(() => validateModel(model));
});

test('rejects private fields, invalid counts, nonexistent dates and inconsistent shifts', () => {
  const corruptions = [
    model => { model.revisions[0].headline = 'Private text'; },
    model => { model.revisions[0].revision += '\n'; },
    model => { model.revisions[0].ticker_counts.PRIVATE = 1; },
    model => { model.revisions[0].score_buckets[0] = 1; },
    model => { model.revisions[0].baseline.days = 29; },
    model => { model.revisions[0].missing_scores = -1; },
    model => { model.revisions[0].state = 'stable'; },
    model => { model.revisions.push(structuredClone(model.revisions[0])); },
    model => { model.day = '2026-02-30'; },
  ];
  for (const corrupt of corruptions) {
    const model = fixture();
    corrupt(model);
    assert.throws(() => validateModel(model), /Invalid model monitoring evidence/);
  }
});
