<script>
  import StatusChart from './StatusChart.svelte';
  import { reasonText } from './status.js';
  import { selectHistory } from './status-history.js';
  import { researchReason } from './status-research.js';
  import { capitalize, duration, formatTime, stageNames } from './statusFormat.js';

  let { snapshot } = $props();
  const uid = $props.id();
  let days = $state(30);
  const history = $derived(selectHistory(snapshot, days));
  const range = $derived(history.range);
  const classification = $derived(history.classification);
  const num = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });
  const percent = new Intl.NumberFormat('en-US', { style: 'percent', maximumFractionDigits: 1 });
  const fullDate = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' });
  const shortDate = new Intl.DateTimeFormat('en-US', { month: 'short', day: 'numeric', timeZone: 'UTC' });
  const metrics = [
    ['collection', 'Collection'],
    ['inference', 'Inference'],
    ['research', 'Research'],
    ['execution', 'Full execution'],
    ['end_to_end', 'End-to-end'],
  ];
  const tickers = [
    ['zero_fetched', 'Tickers with no results'],
    ['zero_new', 'Tickers with no new articles'],
    ['capped', 'Tickers with capped results'],
    ['recovered_articles', 'New articles recovered'],
  ];
  const triggers = { scheduled: 'Scheduled refresh', manual: 'Manual refresh', unknown: 'Unknown trigger' };
  const alertNames = {
    capped: 'Capped results',
    zero_fetched: 'No articles fetched',
    zero_new: 'No new articles',
    low_volume: 'Low article volume',
    api_retries: 'Provider retries',
  };

  function formatDate(value, short = false) {
    return (short ? shortDate : fullDate).format(new Date(`${value}T00:00:00Z`));
  }

  function count(value) {
    return value == null ? 'Not available' : num.format(value);
  }

  function rate(value) {
    return value == null ? 'No eligible observations' : percent.format(value);
  }

  function coverage(part, total) {
    return part == null || total == null ? 'Not available' : `${count(part)} of ${count(total)}`;
  }

  function alertSummary(alerts) {
    const grouped = new Map();
    for (const alert of alerts) {
      const key = `${alert.code}:${alert.severity}`;
      const group = grouped.get(key) ?? { ...alert, count: 0 };
      group.count += 1;
      grouped.set(key, group);
    }
    return [...grouped.values()];
  }
</script>

<section class="history" aria-labelledby={uid}>
  <div class="history-heading">
    <div>
      <h2 id={uid}>Historical performance</h2>
      <p>New York dates · {formatDate(range.start_date, true)} – {formatDate(range.end_date)}</p>
    </div>
    <fieldset class="range-control">
      <legend>Time range</legend>
      <div>
        {#each [7, 30, 90] as value}
          <label>
            <input type="radio" name={`${uid}-range`} bind:group={days} {value} />
            <span>{value} days</span>
          </label>
        {/each}
      </div>
    </fieldset>
  </div>
  <p class="coverage-note">
    {#if range.coverage_start_date === null}
      No monitoring observations in this range.
    {:else if range.coverage_start_date === range.coverage_end_date}
      Monitoring evidence on {formatDate(range.coverage_start_date)}.
    {:else}
      Monitoring evidence spans {formatDate(range.coverage_start_date, true)} – {formatDate(range.coverage_end_date)}.
    {/if}
  </p>

  <div class="metric-grid">
    <section class="panel metric">
      <h3>Scheduled success</h3>
      <div class="metric-value" class:unavailable={range.scheduled.rate == null}>{rate(range.scheduled.rate)}</div>
      <p>{count(range.scheduled.passed)} of {count(range.scheduled.known)} known outcomes passed</p>
      <p><strong>{count(range.scheduled.known)} of {count(range.scheduled.elapsed)}</strong> due slots with known outcomes</p>
      <p>{count(range.scheduled.unknown)} unknown · {count(range.scheduled.pending)} pending</p>
      <p>{count(range.scheduled.missed)} missed starts · {count(range.scheduled.deadline_missed)} missed deadlines</p>
    </section>
    <section class="panel metric">
      <h3>Publication success</h3>
      <div class="metric-value" class:unavailable={range.publication.rate == null}>{rate(range.publication.rate)}</div>
      <p>{count(range.publication.passed)} of {count(range.publication.terminal)} completed outcomes verified</p>
      <p>{count(range.publication.pending)} pending · {count(range.publication.unknown)} unknown · {count(range.publication.skipped)} skipped</p>
    </section>
    <section class="panel metric">
      <h3>Classification coverage</h3>
      <div class="metric-value" class:unavailable={classification.rate == null}>
        {#if classification.new_articles === 0}
          No new articles
        {:else if classification.rate == null}
          Coverage unavailable
        {:else}
          {rate(classification.rate)}
          {#if classification.measuredDays}<span class="partial">Partial history</span>{/if}
        {/if}
      </div>
      {#if classification.rate != null}
        <p>{coverage(classification.scored_articles, classification.new_articles)} new articles scored</p>
        {#if classification.measuredDays}
          <p>Based on {classification.measuredDays} {classification.measuredDays === 1 ? 'day' : 'days'} with new articles and complete counts. Missing counts are excluded.</p>
        {/if}
      {:else if classification.new_articles !== 0}
        <p>No complete counts of new and scored articles in this range.</p>
      {/if}
    </section>
    <section class="panel metric">
      <h3>Ticker coverage</h3>
      <div class="metric-value" class:unavailable={range.ticker.queried == null || range.ticker.configured == null}>
        {coverage(range.ticker.queried, range.ticker.configured)}
      </div>
      <p>Configured ticker queries completed across recorded attempts</p>
      <details class="ticker-details">
        <summary>View ticker counts</summary>
        <dl>
          {#each tickers as [key, label]}
            <div><dt>{label}</dt><dd>{count(range.ticker[key])}</dd></div>
          {/each}
        </dl>
      </details>
    </section>
  </div>

  <div class="chart-grid">
    <StatusChart daily={history.daily} kind="volume" {formatDate} />
    <StatusChart daily={history.daily} kind="latency" {formatDate} distribution={range.durations.end_to_end} />
  </div>
  <details class="panel duration-details">
    <summary>View duration statistics</summary>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (keyboard users need focus to scroll the table) -->
    <div class="table-scroll" tabindex="0" role="region" aria-label="Duration statistics table scroll area">
      <table>
        <caption>Duration statistics for the selected range</caption>
        <thead><tr><th scope="col">Timing</th><th scope="col">Median (s)</th><th scope="col">P95 (s)</th><th scope="col">Samples</th></tr></thead>
        <tbody>
          {#each metrics as [key, label]}
            {@const metric = range.durations[key]}
            <tr>
              <th scope="row">{label}</th>
              <td>{count(metric.median_s)}</td>
              <td>{count(metric.p95_s)}</td>
              <td>{count(metric.samples)}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </details>

  <section class="panel history-panel" aria-labelledby={`${uid}-attempts`}>
    <h3 id={`${uid}-attempts`}>Run history</h3>
    {#if !history.attempts.length && !history.slots.length}
      <p class="muted">No refresh attempts or scheduled slot records are available for this range.</p>
    {:else}
      {#if history.attempts.length}
        <p class="muted history-description">{count(history.attempts.length)} {history.attempts.length === 1 ? 'attempt' : 'attempts'} · Newest first · Vietnam time</p>
        {#each history.attempts as attempt (attempt.sequence)}
          {@const collected = attempt.stages.collection.counts}
          {@const classified = attempt.stages.classification.counts}
          {@const timestamp = attempt.started_at ?? attempt.created_at}
          <details class="attempt" data-attempt={attempt.sequence}>
            <summary>
              <span class="attempt-heading">
                <span class="attempt-title">Attempt #{attempt.sequence} <span class="trigger">· {triggers[attempt.trigger]}</span></span>
                <span class="attempt-time"><time datetime={timestamp}>{formatTime(timestamp)}</time></span>
                <span class="outcome" data-state={attempt.state}>{capitalize(attempt.state)}</span>
                {#if attempt.slot?.late}<span class="outcome warning">Late start</span>{/if}
                {#if attempt.slot?.overdue}<span class="outcome warning">Deadline missed</span>{/if}
              </span>
            </summary>
            <div class="attempt-body">
              <dl class="attempt-counts">
                <div><dt>Execution time</dt><dd>{duration(attempt.duration_s)}</dd></div>
                <div><dt>New articles</dt><dd>{count(attempt.counts.new_articles)}</dd></div>
                <div><dt>Linked articles</dt><dd>{count(attempt.counts.linked_articles)}</dd></div>
                <div><dt>Edited articles</dt><dd>{count(attempt.counts.edited_articles)}</dd></div>
                <div><dt>New articles scored</dt><dd>{count(classified.new_scored)}</dd></div>
                <div><dt>Edits scored</dt><dd>{count(classified.edited_scored)}</dd></div>
                <div><dt>Tickers queried</dt><dd>{coverage(collected.queried_tickers, collected.configured_tickers)}</dd></div>
                <div><dt>Capped ticker-days</dt><dd>{count(attempt.counts.capped_ticker_days)}</dd></div>
                <div><dt>New articles recovered</dt><dd>{count(collected.recovered_new)}</dd></div>
                <div><dt>Existing articles recovered</dt><dd>{count(collected.recovered_linked)}</dd></div>
                <div><dt>Retries</dt><dd>{count(attempt.counts.retries)}</dd></div>
              </dl>
              {#if attempt.scheduled_at}
                <p class="slot-note">
                  Scheduled for <time datetime={attempt.scheduled_at}>{formatTime(attempt.scheduled_at)}</time>
                  {#if attempt.slot} · Slot {attempt.slot.state}{/if}
                </p>
              {/if}
              <!-- svelte-ignore a11y_no_noninteractive_tabindex (keyboard users need focus to scroll the table) -->
              <div class="table-scroll" tabindex="0" role="region" aria-label={`Attempt #${attempt.sequence} stage evidence scroll area`}>
                <table class="stage-table">
                  <caption>Stage evidence for attempt #{attempt.sequence}</caption>
                  <thead><tr><th scope="col">Stage</th><th scope="col">State</th><th scope="col">Reason</th><th scope="col">Duration</th></tr></thead>
                  <tbody>
                    {#each Object.entries(stageNames) as [key, label]}
                      {@const stage = attempt.stages[key]}
                      {#if stage}
                        <tr>
                          <th scope="row">{label}</th>
                          <td>{capitalize(stage.state)}</td>
                          <td>{key === 'research' ? researchReason(attempt.stages) : reasonText(stage.reason)}</td>
                          <td>{duration(stage.duration_s)}</td>
                        </tr>
                      {/if}
                    {/each}
                  </tbody>
                </table>
              </div>
              <h4>Collection alerts</h4>
              {#if attempt.alerts.length}
                <ul class="alerts">
                  {#each alertSummary(attempt.alerts) as alert}
                    <li>{alertNames[alert.code]} · {alert.severity === 'warn' ? 'Warning' : 'Information'}{alert.count > 1 ? ` · ${count(alert.count)} alerts` : ''}</li>
                  {/each}
                </ul>
              {:else}
                <p class="muted">No alerts recorded.</p>
              {/if}
            </div>
          </details>
        {/each}
      {:else}
        <p class="muted">No refresh attempts in this range.</p>
      {/if}
      {#if history.slots.length}
        <details class="unmatched-slots">
          <summary>Scheduled slots without a matching attempt ({count(history.slots.length)})</summary>
          <ul>
            {#each history.slots as slot (slot.due_at)}
              <li>
                <time datetime={slot.due_at}>{formatTime(slot.due_at)}</time>
                <span class="outcome" data-state={slot.state}>{slot.state === 'missed' ? 'Missed start' : capitalize(slot.state)}</span>
                {#if slot.late}<span class="outcome warning">Late start</span>{/if}
                {#if slot.overdue}<span class="outcome warning">Deadline missed</span>{/if}
              </li>
            {/each}
          </ul>
        </details>
      {/if}
    {/if}
  </section>
</section>

<style>
  .history { display: grid; gap: 20px; min-width: 0; }
  .history-heading { display: flex; justify-content: space-between; align-items: end; gap: 12px; flex-wrap: wrap; }
  h2 { font-size: clamp(1.65rem, 2vw, 2.15rem); margin: 0 0 5px; }
  .history-heading p, .coverage-note, .muted, .slot-note { color: var(--muted); font-size: .9rem; }
  .history-heading p, .coverage-note { margin: 0; }
  .coverage-note { margin-top: -11px; }
  .range-control { min-width: 0; margin: 0; border: 0; padding: 0; }
  .range-control legend { color: var(--muted); font-size: .8rem; font-weight: 650; margin-bottom: 4px; padding: 0; }
  .range-control > div { display: flex; gap: 3px; padding: 3px; border: 1px solid var(--card-border); border-radius: 8px; background: #fff; }
  .range-control label { position: relative; cursor: pointer; }
  .range-control input { position: absolute; width: 1px; height: 1px; padding: 0; border: 0; opacity: 0; }
  .range-control span { display: block; border-radius: 5px; padding: 6px 10px; font-size: .88rem; font-weight: 650; }
  .range-control label:hover span { background: #e8f1eb; }
  .range-control input:checked + span { color: #fff; background: var(--green); }
  .range-control input:focus-visible + span { outline: 3px solid #216c92; outline-offset: 2px; }
  .metric-grid, .chart-grid { display: grid; gap: 14px; }
  .metric-grid { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .chart-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .panel { min-width: 0; background: #fff; border: 1px solid var(--card-border); border-radius: 12px; padding: clamp(16px, 2vw, 24px); }
  .metric { padding: 16px; }
  .metric h3 { font: 650 .88rem/1.3 "Instrument Sans", "Segoe UI", system-ui, sans-serif; letter-spacing: 0; margin: 0; }
  .metric-value { margin: 6px 0 4px; color: var(--green); font: 500 1.8rem/1.15 Georgia, serif; font-variant-numeric: tabular-nums; }
  .metric-value.unavailable { font-size: 1.1rem; line-height: 1.4; }
  .partial { display: inline-block; vertical-align: middle; font: 650 .75rem/1.5 "Segoe UI", sans-serif; padding: 2px 7px; border-radius: 5px; background: #fff5da; color: #774707; }
  .metric p { color: var(--muted); font-size: .82rem; margin: 3px 0 0; }
  summary { font-weight: 650; cursor: pointer; }
  .duration-details { padding-block: 14px; }
  .duration-details summary, .ticker-details summary, .unmatched-slots summary { color: var(--green); font-size: .9rem; }
  .ticker-details { margin-top: 7px; }
  .ticker-details dl { margin: 4px 0 0; font-size: .82rem; }
  .ticker-details dl > div { display: grid; grid-template-columns: 1fr auto; gap: 5px; margin-top: 4px; }
  dl dt { color: var(--muted); }
  dl dd { margin: 0; font-variant-numeric: tabular-nums; }
  .table-scroll { overflow: auto; max-width: 100%; margin-top: 10px; }
  table { width: 100%; border-collapse: collapse; font-size: .85rem; }
  caption { text-align: left; color: var(--muted); margin-bottom: 6px; }
  th, td { padding: 6px 8px; text-align: right; white-space: nowrap; border-bottom: 1px solid #e3eae5; }
  th:first-child { text-align: left; padding-left: 0; }
  td { font-variant-numeric: tabular-nums; }
  .history-panel h3 { font-size: 1.4rem; margin: 0 0 5px; }
  .history-description { margin: 0 0 12px; }
  .attempt { border-top: 1px solid #e3eae5; padding: 11px 0; }
  .attempt > summary::marker { color: var(--green); }
  .attempt-heading { display: inline-flex; flex-wrap: wrap; width: calc(100% - 20px); align-items: center; vertical-align: top; gap: 4px 10px; }
  .attempt-title { font-size: .92rem; }
  .trigger, .attempt-time { color: var(--muted); font-size: .85rem; font-weight: 400; }
  .attempt-time { margin-left: auto; }
  .outcome { display: inline-block; font-size: .78rem; font-weight: 650; border-radius: 5px; background: #edf1ef; padding: 2px 6px; }
  .outcome[data-state="passed"] { background: #e8f3ea; color: var(--up); }
  .outcome[data-state="failed"], .outcome[data-state="missed"] { background: #f8ece8; color: var(--down); }
  .outcome[data-state="overdue"], .warning { background: #f7efdd; color: #714b12; }
  .attempt-body { padding: 4px 0 0 18px; }
  .attempt-counts { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px 16px; font-size: .85rem; }
  .stage-table :is(th, td):nth-child(2), .stage-table :is(th, td):nth-child(3) { text-align: left; }
  .stage-table td:nth-child(3) { min-width: 145px; white-space: normal; }
  h4 { margin: 12px 0 3px; font-size: .9rem; }
  h4 + p { margin: 0; }
  .alerts, .unmatched-slots ul { margin: 6px 0 0; padding-left: 18px; font-size: .85rem; }
  .unmatched-slots { border-top: 1px solid #e3eae5; padding-top: 11px; }
  .unmatched-slots li { margin-top: 5px; }
  .unmatched-slots time { margin-right: 6px; }
  @media (max-width: 850px) {
    .metric-grid, .attempt-counts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
  @media (max-width: 650px) {
    .chart-grid { grid-template-columns: minmax(0, 1fr); }
    .attempt-time { margin-left: 0; }
    .attempt-title { flex-basis: 100%; }
  }
  @media (max-width: 440px) {
    .metric-grid { grid-template-columns: minmax(0, 1fr); }
  }
</style>
