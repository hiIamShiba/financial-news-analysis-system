<script>
  import { capitalize, duration, formatTime } from './statusFormat.js';

  let { resources } = $props();
  const headingId = $props.id();

  const services = { finnhub: 'Finnhub', cloud_run: 'Cloud Run', github_actions: 'GitHub Actions', github: 'GitHub Actions' };
  const exclusions = {
    research_providers: 'research providers',
    storage_and_deployment: 'storage and deployment',
    observer: 'monitoring',
    taxes_and_credits: 'taxes and credits',
    active_and_unobserved_attempts: 'active and unobserved attempts',
  };
  const digits = new Intl.NumberFormat('en-US', { maximumSignificantDigits: 6 });
  const display = value => value === null ? 'Unavailable' : digits.format(value);
</script>

{#if resources}
  {@const estimate = resources.estimate}
  <section class="resources" aria-labelledby={headingId}>
    <h2 id={headingId}>Resource usage</h2>
    <p class="period">
      <time datetime={resources.period_start_at}>{formatTime(resources.period_start_at)}</time>
      to <time datetime={resources.period_end_at}>{formatTime(resources.period_end_at)}</time>
    </p>
    {#if estimate}
      <p class="estimate">
        <strong>{display(estimate.per_1000_new_articles)} {estimate.currency}</strong> estimated per 1,000 new articles.
        {display(estimate.total_cost)} {estimate.currency} estimated across {display(estimate.attempts)} completed
        attempts and {display(estimate.new_articles)} new articles.
      </p>
      <p class="details">
        Dated rates from <time datetime={estimate.rate_date}>{estimate.rate_date}</time> for
        {estimate.services.map(service => services[service]).join(', ')}.
        Excludes {estimate.exclusions.map(exclusion => exclusions[exclusion]).join(', ')}.
      </p>
    {:else}
      <p class="details">Cost estimate unavailable. It requires dated rates, complete usage for covered attempts and new articles.</p>
    {/if}
    <details>
      <summary>Per-attempt measurements ({resources.attempts.length})</summary>
      <p class="details">
        Finnhub requests count HTTP attempts, including retries. Empty probe rounds count checks after an empty query window.
        Cache hits count reused responses. CPU columns report process CPU time, and inference throughput includes scored edits.
      </p>
      <!-- svelte-ignore a11y_no_noninteractive_tabindex (keyboard users need focus to scroll the table) -->
      <div class="scroll" tabindex="0" role="region" aria-label="Resource measurements table scroll area">
        <table>
          <thead>
            <tr>
              <th scope="col">Attempt</th>
              <th scope="col">Finnhub requests</th>
              <th scope="col">HTTP retries</th>
              <th scope="col">Empty probe rounds</th>
              <th scope="col">Disk cache hits</th>
              <th scope="col">In-memory hits</th>
              <th scope="col">Collection time</th>
              <th scope="col">Collection CPU</th>
              <th scope="col">Inference time</th>
              <th scope="col">Inference CPU</th>
              <th scope="col">Scored articles</th>
              <th scope="col">Scored per inference second</th>
              <th scope="col">Execution time</th>
              <th scope="col">New articles</th>
            </tr>
          </thead>
          <tbody>
            {#each resources.attempts as row (row.sequence)}
              <tr>
                <th scope="row">
                  #{row.sequence} · {capitalize(row.outcome)}
                  <small>{services[row.source] ?? 'Source unavailable'} · <time datetime={row.started_at}>{formatTime(row.started_at)}</time></small>
                </th>
                <td>{display(row.requests)}</td>
                <td>{display(row.retries)}</td>
                <td>{display(row.empty_probe_rounds)}</td>
                <td>{display(row.disk_cache_hits)}</td>
                <td>{display(row.memory_cache_hits)}</td>
                <td>{duration(row.collection_s)}</td>
                <td>{duration(row.collection_cpu_s)}</td>
                <td>{duration(row.inference_s)}</td>
                <td>{duration(row.inference_cpu_s)}</td>
                <td>{display(row.scored_articles)}</td>
                <td>{display(row.scored_per_inference_second)}</td>
                <td>{duration(row.execution_s)}</td>
                <td>{display(row.new_articles)}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </details>
  </section>
{/if}

<style>
  .resources {
    min-width: 0; padding: 22px 24px; background: white;
    border: 1px solid var(--card-border); border-radius: 12px;
  }
  h2 { margin: 0; font-size: 1.35rem; letter-spacing: -.025em; }
  p { margin: 6px 0; font-size: .9rem; }
  details { margin-top: 12px; }
  summary { width: fit-content; cursor: pointer; font-size: .9rem; font-weight: 650; }
  .period, .details, small { color: var(--muted); }
  .scroll { max-width: 100%; overflow-x: auto; margin-top: 10px; }
  .scroll:focus-visible, summary:focus-visible { outline: 2px solid currentColor; outline-offset: 2px; }
  table { border-collapse: collapse; font-size: .84rem; min-width: max-content; }
  th, td { text-align: right; vertical-align: top; padding: 8px 12px; border-bottom: 1px solid #e3eae5; }
  th:first-child { text-align: left; padding-left: 0; }
  small { display: block; white-space: nowrap; font-weight: 400; }
  @media (max-width: 700px) {
    .resources { padding: 16px; }
  }
</style>
