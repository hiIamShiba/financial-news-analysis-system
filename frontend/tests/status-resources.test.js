import assert from 'node:assert/strict';
import { test } from 'node:test';
import { validateResources } from '../src/lib/status-resources.js';

function fixture() {
  return {
    period_start_at: '2026-11-22T05:00:00Z',
    period_end_at: '2026-12-21T12:00:00Z',
    attempts: [{
      sequence: 2, started_at: '2026-12-20T12:00:00Z', outcome: 'failed', source: 'cloud_run',
      requests: 4, retries: 2, disk_cache_hits: 0, memory_cache_hits: null, empty_probe_rounds: 1,
      scored_articles: null, new_articles: 0, collection_s: 8, collection_cpu_s: 0.4,
      inference_s: null, inference_cpu_s: null, execution_s: 12, scored_per_inference_second: null,
    }, {
      sequence: 1, started_at: '2026-12-19T12:00:00Z', outcome: 'passed', source: 'cloud_run',
      requests: 40, retries: 0, disk_cache_hits: 2, memory_cache_hits: 0, empty_probe_rounds: 0,
      scored_articles: 110, new_articles: 100, collection_s: 30, collection_cpu_s: 1.2,
      inference_s: 5, inference_cpu_s: 9, execution_s: 100, scored_per_inference_second: 22,
    }],
    estimate: {
      currency: 'USD', rate_date: '2026-12-01', services: ['cloud_run', 'finnhub'], attempts: 2,
      exclusions: ['research_providers', 'storage_and_deployment', 'observer', 'taxes_and_credits',
        'active_and_unobserved_attempts'],
      new_articles: 100, total_cost: 2.5, per_1000_new_articles: 25,
    },
  };
}

test('accepts measured zero and complete resource estimates', () => {
  assert.doesNotThrow(() => validateResources(fixture()));
});

test('accepts available usage without a cost estimate for acceptance case P', () => {
  const sample = fixture();
  sample.estimate = null;
  sample.attempts[1].new_articles = 0;
  assert.doesNotThrow(() => validateResources(sample));
  assert.equal(sample.attempts[0].requests, 4);
});

test('rejects private fields, inconsistent estimates and out-of-window attempts', () => {
  for (const change of [
    sample => { sample.attempts[0].execution_id = 'private'; },
    sample => { sample.attempts[0].source = 'private'; },
    sample => { sample.attempts[0].started_at = '2026-12-21T12:00:01Z'; },
    sample => { sample.attempts[0].retries = 6; },
    sample => { sample.attempts[1].scored_per_inference_second = 5; },
    sample => { sample.estimate.services = ['internal service']; },
    sample => { sample.estimate.per_1000_new_articles = 30; },
    sample => { sample.estimate.rate_date = '2026-02-30'; },
  ]) {
    const sample = fixture();
    change(sample);
    assert.throws(() => validateResources(sample), /Invalid public resource/);
  }
});
