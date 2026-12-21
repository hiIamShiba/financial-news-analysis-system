const newYorkDate = new Intl.DateTimeFormat('en-CA', { timeZone: 'America/New_York' });
const dayMilliseconds = 24 * 60 * 60 * 1000;

function dateInNewYork(timestamp) {
  const parts = newYorkDate.formatToParts(new Date(timestamp));
  const year = parts.find(({ type }) => type === 'year').value;
  const month = parts.find(({ type }) => type === 'month').value;
  const day = parts.find(({ type }) => type === 'day').value;
  return `${year}-${month}-${day}`;
}

export function selectHistory(snapshot, days) {
  const range = snapshot.ranges[days];
  const inRange = (date) => date >= range.start_date && date <= range.end_date;
  const { attempts, slots } = snapshot.history;
  const selectedAttempts = attempts.filter((attempt) =>
    inRange(dateInNewYork(attempt.invoked_at ?? attempt.started_at ?? attempt.created_at)),
  );
  const selectedSlots = slots.filter((slot) => inRange(dateInNewYork(slot.due_at)));
  const slotByTime = new Map(slots.map((slot) => [Date.parse(slot.due_at), slot]));
  const attachedSlots = new Set(selectedAttempts.map((attempt) => Date.parse(attempt.scheduled_at)));
  const dailyByDate = new Map(snapshot.daily.map((row) => [row.date, row]));
  const start = Date.parse(range.start_date);
  const daily = Array.from({ length: days }, (_, index) => {
    const date = new Date(start + index * dayMilliseconds).toISOString().slice(0, 10);
    return dailyByDate.get(date) ?? { date, new_articles: null, linked_articles: null, edited_articles: null,
      latency: { median_s: null, p95_s: null, samples: null } };
  });

  return {
    range,
    classification: classificationCoverage(range.classification, daily, attempts),
    daily,
    attempts: selectedAttempts.map((attempt) => ({
      ...attempt,
      slot: slotByTime.get(Date.parse(attempt.scheduled_at)),
    })),
    slots: selectedSlots.filter((slot) => !attachedSlots.has(Date.parse(slot.due_at))),
  };
}

// The observer's whole-window rate takes precedence. For incomplete legacy
// windows, reconcile committed attempts with the observer's distinct daily
// additions. Never substitute the total inference workload (includes edits).
export function classificationCoverage(summary, daily, attempts) {
  if (summary.rate != null || summary.new_articles === 0) return summary;
  const byDay = new Map();
  for (const { stages } of attempts) {
    const { collection, classification, snapshot } = stages;
    if (snapshot.state !== 'passed' || !collection.finished_at) continue;
    const day = dateInNewYork(collection.finished_at);
    const added = collection.counts.new_ids;
    const scored = classification.counts.new_scored;
    const totals = byDay.get(day) ?? { added: 0, scored: 0 };
    if (added == null || (added > 0 && scored == null) || scored > added) totals.incomplete = true;
    totals.added += added ?? 0;
    totals.scored += scored ?? 0;
    byDay.set(day, totals);
  }
  let total = 0, classified = 0, measuredDays = 0;
  for (const day of daily) {
    const counts = byDay.get(day.date);
    if (!counts || counts.incomplete || !counts.added || counts.added !== day.new_articles) continue;
    total += counts.added;
    classified += counts.scored;
    measuredDays++;
  }
  return total ? { new_articles: total, scored_articles: classified,
    rate: classified / total, measuredDays } : summary;
}

export function chartScale(values, minimum = 1) {
  const max = Math.max(minimum, ...values);
  const magnitude = 10 ** Math.floor(Math.log10(max / 3));
  const step = [1, 2, 2.5, 5, 10].find((n) => n * magnitude * 3 >= max) * magnitude;
  return [0, step, 2 * step, 3 * step];
}

export function lineSegments(values, x, y) {
  let penDown = false;
  return values.map((value, index) => {
    if (value == null) {
      penDown = false;
      return '';
    }
    const command = penDown ? 'L' : 'M';
    penDown = true;
    return `${command}${x(index)} ${y(value)}`;
  }).filter(Boolean).join(' ');
}
