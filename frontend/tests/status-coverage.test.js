import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { classificationCoverage } from '../src/lib/status-history.js';
import { researchReason, researchSummary } from '../src/lib/status-research.js';

const fixture = JSON.parse(readFileSync(new URL('fixtures/status.json', import.meta.url)));

test('partial coverage uses distinct daily additions and excludes edits and missing counts', () => {
  const summary = { rate: null, scored_articles: null, new_articles: null };
  const daily = [{ date: '2026-12-18', new_articles: 10 }, { date: '2026-12-19', new_articles: 2 }];
  function run(day, added, scored) {
    return { stages: {
      snapshot: { state: 'passed' },
      collection: { finished_at: day + 'T23:30:00Z', counts: { new_ids: added } },
      classification: { counts: { new_scored: scored, edited_scored: 6 } },
    } };
  }
  const runs = [run('2026-12-18', 10, 8), run('2026-12-19', 2, null)];
  assert.equal(classificationCoverage(summary, daily, runs).rate, 0.8);
  assert.equal(classificationCoverage(summary, daily, [...runs, runs[0]]).rate, null);
  assert.equal(classificationCoverage(summary, daily, []).rate, null);
  assert.equal(classificationCoverage({ ...summary, new_articles: 0 }, daily, runs).new_articles, 0);
});

test('skips distinguish pre-close and reuse, and generated counts exclude reused reports', () => {
  const s = structuredClone(fixture);
  s.stages.collection.started_at = '2026-12-21T07:15:00Z';
  assert.match(researchReason(s.stages), /before the US market closed/);
  assert.match(researchReason(s.history.attempts[1].stages), /Reused 15/);
  const published = s.history.attempts[2].stages;
  published.research.counts.reused_reports = 4;
  assert.equal(researchSummary(s).generated, 11);
  published.publication.state = 'failed';
  assert.equal(researchSummary(s).latest, '17 Dec 2026');
});

test('expected research skips market closures and follows New York DST', () => {
  const next = next_due_at => researchSummary({ next_due_at, history: { attempts: [] } }).next.run;
  assert.equal(next('2026-12-25T23:30:00Z'), '2026-12-28T18:30:00-05:00');
  assert.equal(next('2026-03-07T23:30:00Z'), '2026-03-09T18:30:00-04:00');
});
