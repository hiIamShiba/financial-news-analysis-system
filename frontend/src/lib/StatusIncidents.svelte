<script>
  import { reasonText } from './status.js';
  import { formatTime, stageNames } from './statusFormat.js';

  let { incidents, observedAt } = $props();
  const headingId = $props.id();
  const names = { ...stageNames, execution: 'Execution', monitoring: 'Monitoring' };
  const open = $derived(incidents.filter(row => !row.recovered_at));
  const resolved = $derived(incidents.filter(row => row.recovered_at));
  const elapsed = (start, end) => Date.parse(end) - Date.parse(start);
  const mean = $derived(resolved.length
    ? resolved.reduce((sum, row) => sum + elapsed(row.detected_at, row.recovered_at), 0) / resolved.length
    : null);
  const rowKey = row => `${row.stage}|${row.reason}|${row.detected_at}`;

  function timeSpan(ms) {
    if (ms < 60000) return ms === 0 ? '0s' : '<1 min';
    const minutes = Math.floor(ms / 60000);
    const hours = Math.floor(minutes / 60);
    return hours ? hours + 'h ' + minutes % 60 + 'm' : minutes + ' min';
  }
</script>

<section aria-labelledby={headingId}>
  <header>
    <h2 id={headingId}>Incidents</h2>
    <span class:warning={open.length > 0}>{open.length} open at last check</span>
  </header>
  {#if !incidents.length}
    <p>No incidents recorded in the available history.</p>
  {:else}
    {#each open as row (rowKey(row))}
      {@render entry(row)}
    {/each}
    <p>Mean time to recovery · {mean === null ? 'No resolved incidents' : timeSpan(mean) + ' across ' + resolved.length + (resolved.length === 1 ? ' resolved incident' : ' resolved incidents')}</p>
    {#if resolved.length}
      <details>
        <summary>View resolved incidents ({resolved.length})</summary>
        {#each resolved as row (rowKey(row))}
          {@render entry(row)}
        {/each}
      </details>
    {/if}
    <details>
      <summary>How incident times are measured</summary>
      <p>Open time runs from detection to the last dashboard check. The mean uses only resolved incidents in the available history, from detection to confirmed recovery. Monitoring gaps are tracked separately from pipeline failures.</p>
    </details>
  {/if}
</section>

{#snippet entry(row)}
  <article>
    <h3>{names[row.stage]} · {reasonText(row.reason)}</h3>
    <strong class:warning={!row.recovered_at}>
      {row.recovered_at ? 'Recovered in' : 'Open for'} {timeSpan(elapsed(row.detected_at, row.recovered_at ?? observedAt))}
    </strong>
    <dl>
      {#each [['First detected', row.detected_at], ['Last observed', row.last_observed_at], ['Scheduled run', row.scheduled_at], ['Recovery confirmed', row.recovered_at]] as [label, stamp]}
        {#if stamp}
          <div><dt>{label}</dt><dd><time datetime={stamp}>{formatTime(stamp)}</time></dd></div>
        {/if}
      {/each}
    </dl>
  </article>
{/snippet}

<style>
  section { border: 1px solid var(--card-border); border-radius: 12px; background: white; padding: clamp(16px, 2vw, 24px); }
  header, article { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 8px 16px; }
  h2, h3, dd, dl { margin: 0; }
  h2 { font-size: 1.35rem; }
  h3 { font: 650 .95rem/1.45 "Instrument Sans", "Segoe UI", system-ui, sans-serif; }
  p, dt { color: var(--muted); font-size: .87rem; }
  p { margin: 10px 0 0; }
  header span, strong, summary { color: var(--green); font-size: .9rem; font-weight: 650; }
  .warning { color: #973931; }
  article { margin-top: 14px; border-top: 1px solid var(--rule); padding: 14px 0 4px; }
  dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(210px, 100%), 1fr)); gap: 10px; width: 100%; }
  dd { font-size: .9rem; }
  summary { cursor: pointer; margin-top: 12px; }
  summary:focus-visible { outline: 3px solid #216c92; outline-offset: 2px; }
</style>
