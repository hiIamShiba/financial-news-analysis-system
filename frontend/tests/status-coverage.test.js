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

test('verified Saturday reuse covers Friday without scheduling another catch-up on Sunday', () => {
  const s = structuredClone(fixture);
  s.next_due_at = '2026-12-20T23:30:00Z';
  s.history.attempts.shift(); // Observe after Saturday, before the Sunday run.
  const [saturday, friday] = s.history.attempts;
  friday.stages.publication.state = 'failed';
  const summary = researchSummary(s);
  assert.equal(summary.next.run, '2026-12-21T18:30:00-05:00');
  assert.equal(summary.next.label, '21 Dec 2026');

  saturday.stages.publication.state = 'failed';
  assert.equal(researchSummary(s).next.run, '2026-12-20T18:30:00-05:00');
});

test('expected research predicts weekend catch-up after an unrecovered Friday failure', () => {
  const run = (day, published) => ({
    stages: {
      collection: { finished_at: `${day}T23:35:00Z` },
      classification: { finished_at: `${day}T23:36:00Z` },
      research: { state: 'passed', counts: { valid_reports: 15, reused_reports: 0 } },
      publication: { state: published ? 'passed' : 'failed' },
    },
  });
  const catchUp = researchSummary({
    next_due_at: '2026-12-19T23:30:00Z',
    history: { attempts: [run('2026-12-18', false), run('2026-12-17', true)] },
  });
  assert.equal(catchUp.latest, '17 Dec 2026');
  assert.equal(catchUp.next.run, '2026-12-19T18:30:00-05:00');
  assert.equal(catchUp.next.label, '18 Dec 2026');

  const normalWeekend = researchSummary({
    next_due_at: '2026-12-19T23:30:00Z',
    history: { attempts: [run('2026-12-18', true)] },
  });
  assert.equal(normalWeekend.latest, '18 Dec 2026');
  assert.equal(normalWeekend.next.run, '2026-12-21T18:30:00-05:00');
});
