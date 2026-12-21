<script>
  import { chartScale, lineSegments } from './status-history.js';

  let { daily, kind, formatDate, distribution = null } = $props();
  const uid = $props.id();
  const isVolume = $derived(kind === 'volume');
  const title = $derived(isVolume ? 'Daily article volume' : 'End-to-end latency');
  const columns = $derived(isVolume ? ['New articles', 'Linked articles', 'Edited records'] : ['Median (s)', 'P95 (s)', 'Samples']);
  const rows = $derived(daily.map((day) => isVolume
    ? [day.new_articles, day.linked_articles, day.edited_articles]
    : [day.latency.median_s, day.latency.p95_s, day.latency.samples]));
  const series = $derived((isVolume ? ['New articles'] : ['Median', 'P95']).map((label, index) => ({
    label,
    values: rows.map((row) => row[index]),
  })));
  const values = $derived(series.flatMap(({ values }) => values.filter((value) => value != null)));
  const ticks = $derived(chartScale(values, isVolume ? 3 : 1));
  const barWidth = $derived(Math.min(30, 380 / Math.max(1, rows.length) * 0.68));
  const bounds = { width: 380, height: 140, pad: 5 };
  const number = new Intl.NumberFormat('en-US', { maximumFractionDigits: 2 });
  const compact = new Intl.NumberFormat('en-US', { notation: 'compact', maximumFractionDigits: 2 });

  function x(index) {
    return bounds.pad + ((index + 0.5) / rows.length) * (bounds.width - 2 * bounds.pad);
  }

  function y(value) {
    return bounds.height - bounds.pad - (value / ticks.at(-1)) * (bounds.height - 2 * bounds.pad);
  }
</script>

<section class="chart-card" aria-labelledby={uid}>
  <h3 id={uid}>{title}</h3>
  <p class="chart-description">
    {isVolume ? 'Unique first additions to the archive' : 'Time from invocation to production verification'}
  </p>
  {#if values.length}
    <figure>
      <div class="plot" aria-hidden="true">
        <div class="ticks">
          {#each [...ticks].reverse() as tick}
            <span>{isVolume ? compact.format(tick) : number.format(tick)}</span>
          {/each}
        </div>
        <svg viewBox="0 0 {bounds.width} {bounds.height}" preserveAspectRatio="none">
          {#each ticks as tick}
            <line class="gridline" x1="0" x2={bounds.width} y1={y(tick)} y2={y(tick)} />
          {/each}
          {#each series as { values }, index}
            {#if !isVolume}
              <path class:second={index === 1} d={lineSegments(values, x, y)} />
            {/if}
            {#each values as value, i}
              {#if value != null}
                {#if isVolume}
                  <rect x={x(i) - barWidth / 2} y={Math.min(y(value), y(0) - 2)}
                    width={barWidth} height={Math.max(2, y(0) - y(value))} rx="1" />
                {:else}
                  <circle class:second={index === 1} cx={x(i)} cy={y(value)} r="2.1" />
                {/if}
              {/if}
            {/each}
          {/each}
        </svg>
        <div class="dates">
          <span>{formatDate(daily[0].date, true)}</span>
          <span>{formatDate(daily.at(-1).date, true)}</span>
        </div>
      </div>
      <figcaption>
        {#each series as { label }, index}
          <span><i class:second={index === 1} aria-hidden="true"></i>{label}</span>
        {/each}
        <span class="chart-note">{isVolume ? 'Gaps indicate unavailable counts.' : 'Seconds · gaps indicate unavailable timings.'}</span>
      </figcaption>
    </figure>
  {:else}
    <p class="empty">{isVolume ? 'No article volume data in this range.' : 'No verified latency samples in this range.'}</p>
  {/if}
  {#if distribution?.samples}
    <dl class="distribution">
      <div><dt>Median</dt><dd>{number.format(distribution.median_s)} s</dd></div>
      <div><dt>P95</dt><dd>{number.format(distribution.p95_s)} s</dd></div>
      <div><dt>Samples</dt><dd>{number.format(distribution.samples)}</dd></div>
    </dl>
  {/if}
  <details>
    <summary>{isVolume ? 'View volume table' : 'View latency table'}</summary>
    <!-- svelte-ignore a11y_no_noninteractive_tabindex (keyboard users need focus to scroll the table) -->
    <div class="table-scroll" tabindex="0" role="region" aria-label={`${title} table scroll area`}>
      <table>
        <caption>{isVolume ? 'Daily article volume by New York date' : 'Daily end-to-end latency by New York date'}</caption>
        <thead>
          <tr>
            <th scope="col">Date</th>
            {#each columns as column}
              <th scope="col">{column}</th>
            {/each}
          </tr>
        </thead>
        <tbody>
          {#each daily as { date }, index (date)}
            <tr>
              <th scope="row"><time datetime={date}>{formatDate(date)}</time></th>
              {#each rows[index] as value}
                <td>{value == null ? 'Not available' : number.format(value)}</td>
              {/each}
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </details>
</section>

<style>
  .chart-card {
    min-width: 0;
    background: #fff;
    border: 1px solid var(--card-border);
    border-radius: 12px;
    padding: clamp(16px, 2vw, 24px);
  }
  h3 { font-size: 1.35rem; margin: 0 0 5px; }
  .chart-description, .chart-note, .empty { color: var(--muted); font-size: .9rem; }
  .chart-description { margin: 0; }
  figure { margin: 20px 0 0; }
  .plot {
    display: grid;
    grid-template-columns: max-content minmax(0, 1fr);
    gap: 4px 9px;
    color: var(--muted);
    font-size: .75rem;
    font-variant-numeric: tabular-nums;
  }
  .ticks {
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    text-align: right;
    margin-block: -4px;
  }
  .plot svg { display: block; width: 100%; height: 140px; overflow: visible; }
  .dates { grid-column: 2; display: flex; justify-content: space-between; gap: 8px; }
  .gridline { stroke: #dce5e0; vector-effect: non-scaling-stroke; }
  rect, circle { fill: #176953; }
  path { fill: none; stroke: #176953; stroke-width: 1.8; vector-effect: non-scaling-stroke; }
  path.second { stroke: #80500d; stroke-dasharray: 4 3; }
  circle.second { fill: #80500d; }
  figcaption { display: flex; flex-wrap: wrap; gap: 4px 12px; margin-top: 12px; font-size: .82rem; }
  figcaption span { display: flex; align-items: center; gap: 5px; }
  figcaption i { background: #176953; width: 10px; height: 3px; border-radius: 2px; }
  figcaption i.second { background: transparent; border-top: 2px dashed #80500d; border-radius: 0; }
  .distribution { display: flex; flex-wrap: wrap; margin: 10px 0 0; gap: 3px 14px; font-size: .85rem; }
  .distribution div { display: flex; gap: 4px; }
  .distribution dt { color: var(--muted); }
  .distribution dd { margin: 0; font-weight: 650; font-variant-numeric: tabular-nums; }
  .empty { display: grid; align-content: center; min-height: 150px; margin: 20px 0 0; }
  details { margin-top: 14px; border-top: 1px solid #dce5e0; padding-top: 11px; }
  summary { color: var(--green); font-size: .9rem; font-weight: 650; cursor: pointer; }
  .table-scroll { max-height: 320px; overflow: auto; margin-top: 10px; }
  table { width: 100%; border-collapse: collapse; white-space: nowrap; font-size: .82rem; }
  caption { text-align: left; color: var(--muted); margin-bottom: 6px; }
  th, td { padding: 6px 8px; text-align: right; border-bottom: 1px solid #e3eae5; }
  th:first-child { text-align: left; padding-left: 0; }
  td { font-variant-numeric: tabular-nums; }
</style>
