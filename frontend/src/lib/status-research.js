import { formatNyTimestamp, sessionCloseMs } from '../../lib/market-calendar.js';
import { reasonText } from './status.js';

const calendarDay = new Intl.DateTimeFormat('en-GB', {
  timeZone: 'UTC', day: 'numeric', month: 'short', year: 'numeric',
});

// Walk calendar dates, not 24-hour intervals between local timestamps.
function sessionNear(instant, direction, after = '') {
  const first = formatNyTimestamp(instant).slice(0, 10);
  const date = new Date(first + 'T12:00:00Z');
  for (let i = 0; i < 14; i++) {
    const day = date.toISOString().slice(0, 10);
    const close = sessionCloseMs(day);
    if (Number.isFinite(close) && (direction > 0 ? day > after : close <= instant)) {
      const offset = formatNyTimestamp(close).slice(-6);
      return { day, label: calendarDay.format(date), run: day + 'T18:30:00' + offset };
    }
    date.setUTCDate(date.getUTCDate() + direction);
  }
  return null;
}

export function researchReason(stages) {
  const { reason, counts } = stages.research;
  if (reason === 'research_current' && counts.reused_reports > 0) {
    return `Reused ${counts.reused_reports} current ${counts.reused_reports === 1 ? 'report' : 'reports'}.`;
  }
  const started = Date.parse(stages.collection.started_at);
  if (reason === 'no_session_due' && Number.isFinite(started)) {
    const day = formatNyTimestamp(started).slice(0, 10);
    const close = sessionCloseMs(day);
    if (!Number.isFinite(close)) return 'US markets were closed. No new session was due.';
    if (started < close) return 'Collection began before the US market closed.';
    return 'The collection window did not cover a completed session.';
  }
  return reasonText(reason);
}

function nextResearchRun(due, latestDay) {
  if (latestDay) {
    const covered = sessionNear(due, -1);
    if (covered && covered.day > latestDay) {
      const dueLocal = formatNyTimestamp(due);
      return { day: covered.day, label: covered.label, run: dueLocal.slice(0, 10) + 'T18:30:00' + dueLocal.slice(-6) };
    }
  }
  return sessionNear(due, 1, latestDay);
}

export function researchSummary(snapshot) {
  const due = Date.parse(snapshot.next_due_at);
  let coveredDay = '';
  for (const { stages } of snapshot.history.attempts) {
    const { research, publication, collection } = stages;
    const { valid_reports, reused_reports } = research.counts;
    if (publication.state !== 'passed' || valid_reports == null || reused_reports == null) continue;
    const generated = research.state === 'passed' && valid_reports > reused_reports;
    const current = research.state === 'skipped' && research.reason === 'research_current' &&
      valid_reports > 0 && valid_reports === reused_reports;
    if (!generated && !current) continue;
    // The publisher selects the latest completed session at inference finish.
    const cutoff = Date.parse(stages.classification.finished_at ?? collection.finished_at);
    if (!Number.isFinite(cutoff)) continue;
    const session = sessionNear(cutoff, -1);
    if (!session) continue;
    // Newest first. Verified reuse covers the session without generating new reports.
    coveredDay ||= session.day;
    if (generated) return {
      next: nextResearchRun(due, coveredDay), latest: session.label,
      generated: valid_reports - reused_reports, reused: reused_reports,
    };
  }
  return { next: nextResearchRun(due, coveredDay) };
}
