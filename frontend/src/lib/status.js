import { validateModel } from './status-model.js';
import { validateResources } from './status-resources.js';

export const STATUS_URL = 'https://financial-news-status.tuthephong4629.workers.dev/status.json';

const MINUTE_MS = 60 * 1000;
const MAX_CLOCK_SKEW_MS = 60 * 1000;
const POLL_MS = 5 * MINUTE_MS;
const TIMEOUT_MS = 15 * 1000;
const HOUR_MS = 60 * MINUTE_MS;
const DAY_MS = 24 * HOUR_MS;
const SLOT_MINUTE = 18 * 60 + 30;
const NY_CLOCK = new Intl.DateTimeFormat('en-US', {
  timeZone: 'America/New_York', hourCycle: 'h23',
  year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit',
});
const HEALTH_STATES = ['unknown', 'failed', 'stale', 'running', 'degraded', 'operational'];
const ATTEMPT_STATES = ['pending', 'running', 'passed', 'failed', 'unknown'];
const STAGE_STATES = [...ATTEMPT_STATES, 'skipped'];
const STAGE_LABELS = {
  scheduler: 'Scheduling', collection: 'Collection', classification: 'Classification',
  research: 'Research', snapshot: 'Snapshot update', checks: 'Automated checks', publication: 'Publication',
};
const STAGES = Object.keys(STAGE_LABELS);
const PIPELINE_STAGES = STAGES.slice(1);
const STAGE_COUNTS = {
  scheduler: [],
  collection: ['archive_ids', 'new_ids', 'linked_existing', 'capped_ticker_days', 'recovered_new',
    'recovered_linked', 'configured_tickers', 'queried_tickers'],
  classification: ['new_scored', 'edited_scored', 'invalid_predictions'],
  research: ['expected_sessions', 'expected_tickers', 'expected_reports', 'valid_reports',
    'reused_reports', 'missing_reports', 'invalid_reports', 'provider_failures'],
  snapshot: [],
  checks: [],
  publication: [],
};
const ATTEMPT_FIELDS = ['sequence', 'trigger', 'state', 'scheduled_at', 'invoked_at', 'created_at', 'started_at',
  'finished_at', 'duration_s', 'counts', 'alerts'];
const ATTEMPT_COUNTS = ['new_articles', 'linked_articles', 'scored_articles', 'edited_articles', 'capped_ticker_days',
  'retries', 'warnings', 'informational_alerts'];
const HEALTH_REASONS = new Map(Object.entries({
  snapshot_invalid: 'The monitoring snapshot is unavailable or invalid.',
  snapshot_expired: 'The monitoring snapshot has expired.',
  monitor_request_failed: 'The latest status refresh failed.',
  monitor_source_unavailable: 'A monitoring source is unavailable.',
  recovery_unverified: 'A previous refresh failed and recovery is awaiting verification.',
  scheduler_paused: 'The scheduler is paused.',
  scheduler_update_failed: 'The scheduler configuration update failed.',
  scheduler_invocation_failed: 'The scheduler could not start the refresh.',
  schedule_mismatch: 'The scheduler timing differs from the expected schedule.',
  scheduler_unavailable: 'The current scheduler configuration is unavailable.',
  scheduled_start_missed: 'The scheduled refresh did not start.',
  scheduler_invoked: 'The scheduler started the refresh.',
  awaiting_scheduled_start: 'The scheduled refresh is waiting to start.',
  scheduled_execution_unavailable: 'The scheduled refresh outcome is unavailable.',
  scheduled_start_late: 'The scheduled refresh started late.',
  refresh_overdue: 'The refresh exceeded its 45-minute deadline.',
  verified_data_stale: 'The verified data is more than 26 hours old.',
  verified_baseline_unavailable: 'No verified publication is available.',
  refresh_active: 'The refresh is in progress.',
  research_warning: 'Research completed with warnings.',
  legacy_evidence_partial: 'Only some stages were recorded for this historical run.',
  unchanged_unverified: 'The unchanged data has no verified publication.',
  execution_failed: 'The collector run failed.',
  execution_outcome_unavailable: 'The run outcome is unavailable.',
  collection_record_unavailable: 'No matching collection record is available.',
  collection_report_available: 'A collection report is available.',
  legacy_step_passed: 'The workflow step passed.',
  legacy_step_failed: 'The workflow step failed.',
  legacy_record_committed: 'The collection record was saved.',
  legacy_push_resolved: 'The historical snapshot update was identified.',
  checks_failed: 'Required checks failed.',
  checks_passed: 'Required checks passed.',
  workflow_evidence_unavailable: 'The workflow result is unavailable.',
  workflow_active: 'The workflow is in progress.',
  verification_pending: 'Production verification is pending.',
  publication_failed: 'Publication failed.',
  workflow_failed: 'The workflow ended unsuccessfully.',
  production_verified: 'The published files were verified.',
  production_verification_unavailable: 'The publication verification result is unavailable.',
  snapshot_unchanged: 'There was no change to publish.',
  snapshot_pending: 'The snapshot update is pending.',
  checkout_failed: 'The run could not retrieve the project files.',
  setup_failed: 'The refresh setup failed.',
  collected: 'News collection completed.',
  collection_warnings: 'News collection completed with warnings.',
  reason_unavailable: 'No further details are available.',
  classification_complete: 'Sentiment classification completed.',
  no_text_to_score: 'There were no articles requiring a sentiment score.',
  invalid_predictions: 'Some sentiment predictions were invalid.',
  snapshot_id_mismatch: 'The raw and scored article records did not match.',
  missing_snapshot_evidence: 'The snapshot verification result is unavailable.',
  inference_failed: 'The sentiment model could not finish scoring articles.',
  no_session_due: 'No market session required fresh research.',
  research_current: 'The existing research was current.',
  research_complete: 'Research completed.',
  research_provider_warning: 'A research data provider reported a problem.',
  research_invalid_reports: 'Some research reports did not pass validation.',
  missing_research_coverage: 'Required research reports were missing.',
  snapshot_base_unverified: 'The previous snapshot has no verified baseline.',
  snapshot_pushed: 'The snapshot update was saved.',
  ci_dispatch_failed: 'The automated checks could not be started.',
  observer_observation_gap: 'The previous status check expired before the next observation.',
}));
const STAGE_REASON_ENDINGS = {
  pending: 'is pending', running: 'is in progress', passed: 'passed',
  failed: 'failed', unknown: 'status is unavailable', skipped: 'was skipped',
};
for (const [stage, label] of Object.entries(STAGE_LABELS)) {
  for (const [state, ending] of Object.entries(STAGE_REASON_ENDINGS)) {
    const code = stage + '_' + state;
    if (!HEALTH_REASONS.has(code)) HEALTH_REASONS.set(code, label + ' ' + ending + '.');
  }
  if (stage !== 'scheduler') {
    HEALTH_REASONS.set(stage + '_evidence_unavailable', label + ' records are unavailable.');
    HEALTH_REASONS.set('blocked_by_' + stage, 'Waiting for ' + label.toLowerCase() + '.');
  }
}

export function reasonText(code) {
  return HEALTH_REASONS.get(code) ?? HEALTH_REASONS.get('reason_unavailable');
}

function requireValid(condition) {
  if (!condition) throw new Error('Invalid status snapshot');
}

function keys(row, expected) {
  requireValid(row && typeof row === 'object' && !Array.isArray(row) &&
    Object.keys(row).length === expected.length && expected.every(key => Object.hasOwn(row, key)));
}

function date(value) {
  requireValid(typeof value === 'string' && /^[0-9]{4}-[0-9]{2}-[0-9]{2}$/.test(value) &&
    !value.startsWith('0000'));
  const ms = Date.parse(value + 'T00:00:00Z');
  requireValid(Number.isFinite(ms) && new Date(ms).toISOString().slice(0, 10) === value);
  return ms;
}

function timestamp(value) {
  requireValid(typeof value === 'string');
  const match = /^([0-9]{4}-[0-9]{2}-[0-9]{2})T([0-9]{2}):([0-9]{2}):([0-9]{2})(?:\.([0-9]{1,6}))?(?:Z|\+00:00)$/.exec(value);
  requireValid(match && Number(match[2]) < 24 && Number(match[3]) < 60 && Number(match[4]) < 60);
  const [, day, hour, minute, second, fraction] = match;
  return date(day) + Number(hour) * HOUR_MS + Number(minute) * MINUTE_MS + Number(second) * 1000 +
    Number('0.' + (fraction ?? '0')) * 1000;
}

function nyTime(value) {
  const parts = Object.fromEntries(NY_CLOCK.formatToParts(value).map(part => [part.type, part.value]));
  return {
    day: date(parts.year.padStart(4, '0') + '-' + parts.month + '-' + parts.day),
    minute: Number(parts.hour) * 60 + Number(parts.minute),
    onMinute: parts.second === '00' && value % 1000 === 0,
  };
}

function orderedTimes(row, fields, observed) {
  let last = -Infinity;
  for (const field of fields) {
    if (row[field] === null) continue;
    const time = timestamp(row[field]);
    requireValid(last <= time && time <= observed);
    last = time;
  }
}

const count = value => Number.isSafeInteger(value) && value >= 0;
const duration = value => Number.isFinite(value) && value >= 0;
const nullable = (value, validate) => value === null || validate(value);
const bounded = (part, total) => part === null || total === null || part <= total;

function counts(row, fields) {
  keys(row, fields);
  requireValid(Object.values(row).every(value => nullable(value, count)));
}

function stages(row, names, observed) {
  keys(row, names);
  for (const name of names) {
    const stage = row[name];
    keys(stage, ['state', 'reason', 'started_at', 'finished_at', 'duration_s', 'counts']);
    requireValid(STAGE_STATES.includes(stage.state) && HEALTH_REASONS.has(stage.reason));
    orderedTimes(stage, ['started_at', 'finished_at'], observed);
    if (stage.started_at === null || stage.finished_at === null) {
      requireValid(stage.duration_s === null);
    } else {
      const seconds = (timestamp(stage.finished_at) - timestamp(stage.started_at)) / 1000;
      requireValid(duration(stage.duration_s) && Math.abs(stage.duration_s - seconds) < 0.000001);
    }
    counts(stage.counts, STAGE_COUNTS[name]);
  }
  const { queried_tickers, configured_tickers } = row.collection.counts;
  requireValid(bounded(queried_tickers, configured_tickers));
}

function attempt(row, observed, historical = false) {
  keys(row, historical ? [...ATTEMPT_FIELDS, 'stages'] : ATTEMPT_FIELDS);
  requireValid(count(row.sequence) && row.sequence > 0 && ATTEMPT_STATES.includes(row.state));
  requireValid(['scheduled', 'manual', 'unknown'].includes(row.trigger));
  requireValid(row.trigger === 'scheduled' || row.scheduled_at === null);
  orderedTimes(row, ['scheduled_at', 'invoked_at', 'started_at', 'finished_at'], observed);
  requireValid(timestamp(row.created_at) <= observed && nullable(row.duration_s, duration));
  counts(row.counts, ATTEMPT_COUNTS);
  requireValid(Array.isArray(row.alerts));
  for (const alert of row.alerts) {
    keys(alert, ['code', 'severity']);
    requireValid(['capped', 'zero_fetched', 'zero_new', 'low_volume', 'api_retries'].includes(alert.code) &&
      ['info', 'warn'].includes(alert.severity));
  }
  if (historical) stages(row.stages, PIPELINE_STAGES, observed);
}

function sameData(left, right) {
  if (left === right) return true;
  return left !== null && right !== null && typeof left === 'object' && typeof right === 'object' &&
    Object.keys(left).length === Object.keys(right).length &&
    Object.keys(left).every(key => Object.hasOwn(right, key) && sameData(left[key], right[key]));
}

function history(row, latest, observed) {
  keys(row, ['slots', 'attempts']);
  requireValid(Array.isArray(row.slots) && Array.isArray(row.attempts));
  let lastSlot = Infinity;
  for (const slot of row.slots) {
    keys(slot, ['due_at', 'state', 'overdue', 'late']);
    const time = timestamp(slot.due_at);
    requireValid(time < lastSlot);
    lastSlot = time;
    requireValid(['pending', 'passed', 'failed', 'missed', 'overdue', 'unknown'].includes(slot.state) &&
      typeof slot.overdue === 'boolean' && nullable(slot.late, value => typeof value === 'boolean'));
  }
  const sequences = new Set();
  let lastCreated = Infinity;
  let lastSequence = Infinity;
  for (const entry of row.attempts) {
    attempt(entry, observed, true);
    const created = timestamp(entry.created_at);
    requireValid(!sequences.has(entry.sequence) &&
      (created < lastCreated || (created === lastCreated && entry.sequence < lastSequence)));
    sequences.add(entry.sequence);
    lastCreated = created;
    lastSequence = entry.sequence;
  }
  if (!row.attempts.length) requireValid(latest === null);
  else {
    attempt(latest, observed);
    const { stages: historicalStages, ...mostRecent } = row.attempts[0];
    requireValid(sameData(latest, mostRecent));
  }
}

function distribution(row) {
  keys(row, ['samples', 'median_s', 'p95_s']);
  requireValid(count(row.samples));
  requireValid(row.samples === 0 ? row.median_s === null && row.p95_s === null :
    duration(row.median_s) && duration(row.p95_s) && row.median_s <= row.p95_s);
}

function rate(row, fields, part, total, validateCount = count) {
  keys(row, [...fields, 'rate']);
  requireValid(fields.every(field => validateCount(row[field])) && bounded(row[part], row[total]));
  requireValid(row.rate === (row[part] !== null && row[total] ? row[part] / row[total] : null));
}

function range(row, days, observed) {
  keys(row, ['start_date', 'end_date', 'coverage_start_date', 'coverage_end_date',
    'scheduled', 'publication', 'classification', 'ticker', 'durations', 'freshness']);
  const start = date(row.start_date);
  const end = date(row.end_date);
  requireValid(end - start === (days - 1) * DAY_MS);
  if (row.coverage_start_date === null || row.coverage_end_date === null) {
    requireValid(row.coverage_start_date === null && row.coverage_end_date === null);
  } else {
    const coverageStart = date(row.coverage_start_date);
    const coverageEnd = date(row.coverage_end_date);
    requireValid(start <= coverageStart && coverageStart <= coverageEnd && coverageEnd <= end);
  }
  const { scheduled, publication, classification, ticker, durations, freshness } = row;
  rate(scheduled, ['elapsed', 'known', 'passed', 'failed', 'missed', 'overdue', 'deadline_missed', 'pending',
    'unknown'], 'passed', 'known');
  requireValid(scheduled.known === scheduled.passed + scheduled.failed + scheduled.missed + scheduled.overdue &&
    scheduled.elapsed === scheduled.known + scheduled.pending + scheduled.unknown && scheduled.elapsed <= days &&
    scheduled.overdue <= scheduled.deadline_missed && scheduled.deadline_missed <= scheduled.elapsed);
  rate(publication, ['terminal', 'passed', 'failed', 'pending', 'unknown', 'skipped'], 'passed', 'terminal');
  requireValid(publication.terminal === publication.passed + publication.failed);
  rate(classification, ['new_articles', 'scored_articles'], 'scored_articles', 'new_articles',
    value => nullable(value, count));
  counts(ticker, ['configured', 'queried', 'zero_fetched', 'zero_new', 'capped', 'recovered_articles']);
  requireValid(bounded(ticker.queried, ticker.configured) &&
    ['zero_fetched', 'zero_new', 'capped'].every(key => bounded(ticker[key], ticker.queried)));
  keys(durations, ['collection', 'inference', 'research', 'execution', 'end_to_end']);
  Object.values(durations).forEach(distribution);
  keys(freshness, ['age_s', 'latest_article_at']);
  requireValid(nullable(freshness.age_s, duration));
  orderedTimes(freshness, ['latest_article_at'], observed);
}

function metrics(snapshot, observed) {
  const { daily, ranges } = snapshot;
  keys(ranges, ['7', '30', '90']);
  for (const [days, entry] of Object.entries(ranges)) {
    range(entry, Number(days), observed);
    requireValid(entry.end_date === ranges['90'].end_date);
  }
  requireValid(Array.isArray(daily));
  const start = date(ranges['90'].start_date);
  const end = date(ranges['90'].end_date);
  let last = -Infinity;
  for (const row of daily) {
    const fields = ['new_articles', 'linked_articles', 'edited_articles'];
    keys(row, ['date', ...fields, 'latency']);
    const time = date(row.date);
    requireValid(start <= time && time <= end && last < time);
    last = time;
    requireValid(fields.every(key => nullable(row[key], count)));
    distribution(row.latency);
  }
}

function operational(snapshot, observed, dueDay) {
  const { stages: current, latest_attempt: latest, last_verified: verified, reasons } = snapshot;
  requireValid(verified.collection_finished_at !== null && verified.published_at !== null &&
    observed - timestamp(verified.unchanged_checked_at ?? verified.collection_finished_at) <= 26 * HOUR_MS);
  requireValid(reasons.length === 0 && latest?.state === 'passed' && current.scheduler.state === 'passed');
  const due = snapshot.history.slots[0];
  requireValid(due);
  const dueAt = timestamp(due.due_at);
  const dueClock = nyTime(dueAt);
  requireValid(dueClock.day === dueDay && dueClock.minute === SLOT_MINUTE && dueClock.onMinute &&
    (due.state === 'passed' || (due.state === 'failed' && latest.trigger === 'manual' &&
      timestamp(latest.created_at) >= dueAt)));
  const historical = snapshot.history.attempts[0].stages;
  requireValid(PIPELINE_STAGES.every(stage => sameData(current[stage], historical[stage])));
  requireValid(current.collection.state === 'passed');
  requireValid(current.classification.state === 'passed' ||
    (current.classification.state === 'skipped' && current.classification.reason === 'no_text_to_score'));
  requireValid(current.research.state === 'passed' ||
    (current.research.state === 'skipped' && ['no_session_due', 'research_current'].includes(current.research.reason)));
  const publication = ['snapshot', 'checks', 'publication'].map(stage => current[stage]);
  const allSkipped = publication.every(stage => stage.state === 'skipped' && stage.reason === 'snapshot_unchanged');
  requireValid(publication.every(stage => stage.state === 'passed') ||
    (allSkipped && verified.unchanged_checked_at !== null &&
      verified.unchanged_checked_at === current.collection.finished_at));
}

const incidentReasons = new Map(Object.entries({
  scheduler: ['scheduler_paused', 'scheduler_update_failed', 'scheduler_invocation_failed', 'scheduled_start_missed'],
  execution: ['execution_failed', 'refresh_overdue'],
  collection: ['collection_failed', 'checkout_failed', 'setup_failed', 'legacy_step_failed'],
  classification: ['classification_failed', 'inference_failed', 'invalid_predictions', 'snapshot_id_mismatch', 'legacy_step_failed'],
  research: ['research_failed', 'missing_research_coverage', 'legacy_step_failed'],
  snapshot: ['snapshot_failed', 'snapshot_base_unverified', 'legacy_step_failed'],
  checks: ['checks_failed', 'workflow_failed', 'ci_dispatch_failed'],
  publication: ['publication_failed', 'verified_data_stale'],
  monitoring: ['monitor_source_unavailable', 'observer_observation_gap'],
}));

function incidents(rows, observed) {
  requireValid(Array.isArray(rows));
  const active = new Set();
  let previous = Infinity;
  let previousCause = '';
  for (const row of rows) {
    const times = ['scheduled_at', 'detected_at', 'last_observed_at', 'recovered_at'];
    keys(row, ['stage', 'reason', ...times]);
    requireValid(incidentReasons.get(row.stage)?.includes(row.reason));
    requireValid(row.stage !== 'monitoring' || row.scheduled_at === null);
    requireValid(times.every(key => row[key] === null || (typeof row[key] === 'string' && row[key].endsWith('Z'))));
    orderedTimes(row, times, observed);
    const detected = timestamp(row.detected_at);
    requireValid(row.last_observed_at !== null);
    const cause = row.stage + '/' + row.reason;
    requireValid(detected < previous || (detected === previous && cause < previousCause));
    previous = detected;
    previousCause = cause;
    if (row.recovered_at === null) {
      requireValid(!active.has(cause));
      active.add(cause);
    }
  }
}

function validateSnapshot(snapshot, now) {
  const optional = ['incidents', 'model', 'resources'].filter(key => Object.hasOwn(snapshot, key));
  keys(snapshot, ['schema_version', 'observed_at', 'expires_at', 'health', 'reasons', 'next_due_at',
    'last_verified', 'latest_attempt', 'stages', 'daily', 'ranges', 'history', ...optional]);
  requireValid(snapshot.schema_version === 1 && HEALTH_STATES.includes(snapshot.health));
  const observed = timestamp(snapshot.observed_at);
  const expiry = timestamp(snapshot.expires_at);
  const next = timestamp(snapshot.next_due_at);
  requireValid(observed <= now + MAX_CLOCK_SKEW_MS && observed < expiry && observed < next);
  // Check the writer's expiry and scheduled slot without extending either timestamp.
  const currentClock = nyTime(observed);
  const nextClock = nyTime(next);
  const beforeSlot = currentClock.minute < SLOT_MINUTE;
  const nextDay = currentClock.day + (beforeSlot ? 0 : DAY_MS);
  requireValid(nextClock.day === nextDay && nextClock.minute === SLOT_MINUTE && nextClock.onMinute);
  const expiryMinutes = currentClock.minute >= 18 * 60 + 15 && currentClock.minute < 20 * 60 ? 30 : 120;
  requireValid(expiry <= Math.min(observed + expiryMinutes * MINUTE_MS, next + 15 * MINUTE_MS));
  requireValid(Array.isArray(snapshot.reasons) && snapshot.reasons.every(reason => HEALTH_REASONS.has(reason)));
  const verified = snapshot.last_verified;
  keys(verified, ['collection_finished_at', 'published_at', 'unchanged_checked_at', 'archive_count']);
  orderedTimes(verified, ['collection_finished_at', 'published_at'], observed);
  orderedTimes(verified, ['collection_finished_at', 'unchanged_checked_at'], observed);
  requireValid(nullable(verified.archive_count, count));
  stages(snapshot.stages, STAGES, observed);
  history(snapshot.history, snapshot.latest_attempt, observed);
  if (snapshot.health === 'operational') {
    operational(snapshot, observed, currentClock.day - (beforeSlot ? DAY_MS : 0));
  }
  metrics(snapshot, observed);
  if (optional.includes('incidents')) incidents(snapshot.incidents, observed);
  if (optional.includes('model')) {
    validateModel(snapshot.model);
    requireValid(snapshot.model.day <= snapshot.ranges['90'].end_date);
  }
  if (optional.includes('resources')) {
    validateResources(snapshot.resources);
    requireValid(timestamp(snapshot.resources.period_end_at) === observed);
    const attempts = new Map(snapshot.history.attempts.map(row => [row.sequence, row]));
    for (const row of snapshot.resources.attempts) {
      const attempt = attempts.get(row.sequence);
      requireValid(attempt && attempt.started_at === row.started_at && attempt.state === row.outcome);
    }
  }
  return { observed, expiry };
}

export function createStatusReader(onChange) {
  let active = false;
  let snapshot = null;
  let observedAt = -Infinity;
  let expiresAt = 0;
  let failed = false;
  let expired = false;
  let pending;
  let pollTimer;
  let expiryTimer;

  function publish() {
    clearTimeout(expiryTimer);
    const untilExpiry = expiresAt - Date.now();
    if (snapshot !== null && untilExpiry <= 0) expired = true;
    onChange({ snapshot, loading: !!pending, failed, expired });
    if (active && snapshot !== null && !expired) expiryTimer = setTimeout(publish, Math.ceil(untilExpiry));
  }

  function schedulePoll() {
    clearTimeout(pollTimer);
    if (active && document.visibilityState !== 'hidden') pollTimer = setTimeout(refreshVisible, POLL_MS);
  }

  async function load(request) {
    if (pending !== request) return;
    try {
      const response = await fetch(STATUS_URL, {
        cache: 'no-store', credentials: 'omit', redirect: 'error', signal: request.controller.signal,
      });
      if (!response.ok) throw new Error('Status request failed');
      const received = await response.json();
      if (pending !== request) return;
      const { observed, expiry } = validateSnapshot(received, Date.now());
      requireValid(observed >= observedAt);
      if (observed > observedAt) {
        snapshot = received;
        observedAt = observed;
        expiresAt = expiry;
        expired = false;
      } else {
        requireValid(sameData(snapshot, received));
      }
      failed = false;
    } catch {
      if (pending === request) failed = true;
    } finally {
      if (pending === request) finish(request);
    }
  }

  function finish(request) {
    clearTimeout(request.timeout);
    pending = undefined;
    schedulePoll();
    publish();
  }

  function refresh() {
    if (!active) return;
    if (pending) {
      publish();
      return pending.done;
    }
    clearTimeout(pollTimer);
    lastAttemptAt = Date.now();
    const request = { controller: new AbortController() };
    pending = request;
    request.done = Promise.resolve().then(() => load(request));
    request.timeout = setTimeout(() => {
      failed = true;
      finish(request);
      request.controller.abort();
    }, TIMEOUT_MS);
    publish();
    return request.done;
  }

  let lastAttemptAt = 0;

  function refreshVisible(event) {
    if (document.visibilityState === 'hidden') {
      clearTimeout(pollTimer);
      return;
    }
    if (event?.type === 'focus' && !failed && Date.now() - lastAttemptAt < 30_000) return;
    refresh();
  }

  function start() {
    if (!active) {
      active = true;
      document.addEventListener('visibilitychange', refreshVisible);
      window.addEventListener('focus', refreshVisible);
      return refresh();
    }
    return pending?.done;
  }

  function stop() {
    if (!active) return;
    active = false;
    document.removeEventListener('visibilitychange', refreshVisible);
    window.removeEventListener('focus', refreshVisible);
    clearTimeout(pollTimer);
    clearTimeout(expiryTimer);
    if (pending) {
      clearTimeout(pending.timeout);
      const request = pending;
      pending = undefined;
      request.controller.abort();
    }
  }

  return { start, stop, refresh };
}
