<script>
  import { onMount } from 'svelte';
  import StatusHistory from './StatusHistory.svelte';
  import StatusIncidents from './StatusIncidents.svelte';
  import StatusModel from './StatusModel.svelte';
  import StatusResources from './StatusResources.svelte';
  import { researchReason, researchSummary } from './status-research.js';
  import { createStatusReader, reasonText } from './status.js';
  import { capitalize, duration, formatTime, stageNames } from './statusFormat.js';

  let feed = $state.raw({ loading: true, snapshot: null });
  const reader = createStatusReader(next => { feed = next; });
  onMount(() => {
    reader.start();
    return () => reader.stop();
  });

  const snapshot = $derived(feed.snapshot);
  const attempt = $derived(snapshot?.latest_attempt);
  const verified = $derived(snapshot?.last_verified);
  const freshness = $derived(snapshot?.ranges['30'].freshness);
  const collection = $derived(snapshot?.stages?.collection?.counts);
  const stats = $derived(attempt?.counts);
  const research = $derived(snapshot && researchSummary(snapshot));
  const health = $derived(feed.failed || feed.expired ? 'unknown' : snapshot?.health);
  const loading = $derived(!snapshot && feed.loading && !feed.failed);
  const emptyQueries = $derived(attempt?.alerts?.filter(alert => alert.code === 'zero_fetched').length);
  const number = value => value == null ? 'Unavailable' : value.toLocaleString('en-US');
  const ratio = (part, total) => part == null || total == null ? 'Unavailable' : part + ' / ' + total;
  const fallback = {
    operational: 'The latest refresh was verified and the archive is up to date.',
    degraded: 'The latest refresh needs attention.',
    stale: 'The most recent verified data is overdue for a refresh.',
    failed: 'A required step failed. See the latest attempt below.',
    running: 'A refresh is in progress.',
    unknown: 'There is not enough evidence to confirm current health.',
  };
</script>

<svelte:head><title>System Status · Market Desk</title></svelte:head>

<main class="status-dashboard">
  <div class="heading">
    <h1>System Status</h1>
    <button type="button" onclick={() => reader.refresh()} disabled={feed.loading}>
      <svg aria-hidden="true" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
        <path d="M21 4v6h-6M3 20v-6h6M4 9a8.5 8.5 0 0 1 14-3l3 4M20 15a8.5 8.5 0 0 1-14 3l-3-4"/>
      </svg>
      {feed.failed ? 'Retry' : feed.loading ? 'Refreshing…' : 'Refresh'}
    </button>
  </div>

  <section class="summary" aria-label="Current health">
    <div class="banner" data-state={health} role="status">
      <span class="symbol" aria-hidden="true">{loading ? '…' : health === 'operational' ? '✓' : health === 'running' ? '↻' : health === 'unknown' ? '?' : '!'}</span>
      <div>
        <h2 class="health-state">{loading ? 'Loading system status…' : capitalize(health)}</h2>
        {#if feed.failed}
          <p>Status feed unavailable. {snapshot ? 'Cached results are shown below.' : 'Retry to check again. Company research is still available.'}</p>
        {/if}
        {#if feed.expired}
          <p>Expired observation. The last check is too old to confirm current health.</p>
        {:else if snapshot && !feed.failed}
          <p>{snapshot.reasons.length ? snapshot.reasons.map(reasonText).join(' · ') : fallback[health]}</p>
          {#if emptyQueries}
            <p>{emptyQueries} {emptyQueries === 1 ? 'query returned' : 'queries returned'} no articles.</p>
          {/if}
        {/if}
      </div>
    </div>
    {#if snapshot}
      <dl class="times">
        {#each [['Last check', snapshot.observed_at], ['Last verified publication', verified?.published_at], ['Next scheduled run', snapshot.next_due_at]] as [label, stamp]}
          <div><dt>{label}</dt><dd>{#if stamp}<time datetime={stamp}>{formatTime(stamp)}</time>{:else}Unavailable{/if}</dd></div>
        {/each}
      </dl>
      <div class="freshness">
        <span>Data age at last check · {freshness.age_s == null ? 'Unavailable' : Math.floor(freshness.age_s / 3600) + 'h ' + Math.floor(freshness.age_s % 3600 / 60) + 'm'}</span>
        <span>Latest article · {formatTime(freshness.latest_article_at)}</span>
        {#if verified?.unchanged_checked_at}
          <span>Last unchanged check · {formatTime(verified.unchanged_checked_at)}</span>
        {/if}
      </div>
    {/if}
  </section>

  {#if snapshot}
    <section class="pipeline" aria-labelledby="latest">
      <div class="heading">
        <h2 id="latest">Latest attempt{attempt ? ' #' + attempt.sequence : ''}</h2>
        {#if attempt}
          <span>{capitalize(attempt.trigger)} · {formatTime(attempt.started_at || attempt.created_at)}</span>
        {/if}
      </div>
      <dl class="metrics">
        <div><dt>Verified archive</dt><dd>{number(verified?.archive_count)}</dd></div>
        <div><dt>New articles</dt><dd>{number(stats?.new_articles)}</dd></div>
        <div><dt>Tickers queried</dt><dd>{ratio(collection?.queried_tickers, collection?.configured_tickers)}</dd></div>
        <div><dt>New articles scored</dt><dd class:quiet={stats?.new_articles === 0}>{stats?.new_articles === 0 ? 'No new articles' : ratio(snapshot.stages.classification?.counts.new_scored, stats?.new_articles)}</dd></div>
      </dl>
      {#if attempt}
        <ol aria-label="Pipeline stages">
          {#each Object.entries(stageNames) as [key, name]}
            {@const stage = snapshot.stages[key]}
            {@const state = stage?.state || 'unknown'}
            <li data-state={state}>
              <span class="node" aria-hidden="true">{{passed:'✓', failed:'!', skipped:'–', running:'↻', pending:'…', unknown:'?'}[state]}</span>
              <strong>{name}</strong>
              <span class="outcome">{capitalize(state)}</span>
              <span>{stage?.duration_s == null ? 'No timing' : duration(stage.duration_s)}</span>
              <span>{key === 'research' ? researchReason(snapshot.stages) : reasonText(stage.reason)}</span>
            </li>
          {/each}
        </ol>
      {:else}
        <p>No attempt has been recorded.</p>
      {/if}
      <dl class="research-summary" aria-label="Research schedule">
        <div><dt>Latest published research</dt><dd>{research.latest ? research.latest + ' · US session' : 'No verified session in history'}</dd></div>
        <div><dt>Reports generated that session</dt><dd>{research.generated ?? 'Unavailable'}{#if research.reused} · {research.reused} reused{/if}</dd></div>
        <div><dt>Next expected research run</dt><dd>
          {#if research.next && !feed.failed && !feed.expired}
            <time datetime={research.next.run}>{formatTime(research.next.run)}</time>
            <span>{research.next.label} US session</span>
          {:else}Unavailable{/if}
        </dd></div>
      </dl>
    </section>
    {#if snapshot.incidents}
      <StatusIncidents incidents={snapshot.incidents} observedAt={snapshot.observed_at} />
    {/if}
    {#if snapshot.model}<StatusModel model={snapshot.model} />{/if}
    {#if snapshot.resources}<StatusResources resources={snapshot.resources} />{/if}
    <StatusHistory {snapshot} />
  {/if}
</main>

<style>
  .status-dashboard {
    width: min(1200px, 92%); margin: 32px auto 64px; display: grid;
    grid-template-columns: minmax(0, 1fr); gap: 20px; font-variant-numeric: tabular-nums;
  }
  .heading { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px; }
  h1, h2, dl, dd, p, ol { margin: 0; }
  h1 { font-size: clamp(1.65rem, 4vw, 2.75rem); letter-spacing: -.045em; line-height: 1.2; }
  h2 { font-size: 1.35rem; letter-spacing: -.025em; }
  button {
    display: inline-flex; align-items: center; gap: 7px; padding: 9px 14px; cursor: pointer;
    background: white; color: var(--green); border: 1px solid #a1b7ad; border-radius: 7px;
    font-size: .9rem; font-weight: 650;
  }
  button:hover { background: #edf5eb; }
  button:disabled { cursor: wait; }
  section { background: white; border: 1px solid var(--card-border); border-radius: 12px; }
  .summary { overflow: hidden; }
  .freshness { display: flex; flex-wrap: wrap; gap: 4px 24px; padding: 0 24px 16px; color: var(--muted); font-size: .84rem; }
  [data-state] { --tone: #475d59; --wash: #eff3f2; }
  [data-state=operational], [data-state=passed] { --tone: #146244; --wash: #e7f5ec; }
  [data-state=degraded], [data-state=stale] { --tone: #83500b; --wash: #fff5da; }
  [data-state=failed] { --tone: #973931; --wash: #fce9e6; }
  [data-state=running] { --tone: #155b82; --wash: #e7f4fb; }
  .banner { padding: 20px 24px; display: flex; align-items: center; gap: 16px; background: var(--wash); }
  .symbol, .node {
    display: grid; place-items: center; border-radius: 50%; color: white;
    background: var(--tone); width: 40px; height: 40px; flex: none; font-size: 1.5rem; font-weight: 700;
  }
  .health-state { color: var(--tone); font-size: 1.55rem; }
  p { font-size: .94rem; }
  dl { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; padding: 18px 24px; }
  dt, .heading span, li { color: var(--muted); font-size: .875rem; }
  dd { margin-top: 3px; font-weight: 650; }
  .pipeline { padding: 22px 24px; }
  .research-summary { margin-top: 20px; padding: 16px 0 0; border-top: 1px solid var(--rule); }
  .research-summary span { display: block; color: var(--muted); font-size: .84rem; font-weight: 400; }
  .metrics { grid-template-columns: repeat(4, 1fr); padding-inline: 0; border-bottom: 1px solid var(--rule); }
  .metrics dd { font-size: 1.55rem; letter-spacing: -.025em; }
  .metrics .quiet { font-size: 1rem; line-height: 2.3; }
  ol { list-style: none; display: grid; padding: 22px 0 0; grid-template-columns: repeat(7, minmax(0, 1fr)); }
  li { display: flex; flex-direction: column; align-items: center; text-align: center; position: relative; gap: 3px; padding: 0 5px; font-size: .8rem; overflow-wrap: anywhere; }
  li:not(:last-child)::after { content: ''; position: absolute; top: 13px; left: 50%; width: 100%; height: 2px; background: var(--rule); }
  .node { width: 28px; height: 28px; font-size: 1rem; box-shadow: 0 0 0 5px white; z-index: 1; margin-bottom: 6px; }
  strong { color: #192e29; font-size: .94rem; }
  .outcome { color: var(--tone); font-weight: 700; }
  @media (max-width: 900px) {
    .metrics { grid-template-columns: repeat(2, 1fr); }
    ol { grid-template-columns: 1fr; gap: 16px; }
    li { text-align: left; display: grid; grid-template-columns: 28px 1fr auto; column-gap: 12px; padding: 0; }
    .node { grid-row: 1 / 3; margin: 0; }
    li:not(:last-child)::after { top: 50%; left: 13px; width: 2px; height: calc(100% + 16px); }
    li span:nth-child(4) { grid-column: 3; grid-row: 2; text-align: right; }
    li span:last-child { grid-column: 2; grid-row: 2; }
  }
  @media (max-width: 700px) {
    .freshness { padding-inline: 16px; }
    .status-dashboard { margin-top: 20px; gap: 14px; }
    .times, .metrics, .research-summary { grid-template-columns: 1fr; }
    .banner, .pipeline, .times { padding: 16px; }
    .banner { align-items: flex-start; gap: 10px; }
    .symbol { width: 30px; height: 30px; font-size: 1.15rem; }
    button { padding: 8px; }
    .metrics div { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
    .metrics dd { font-size: 1.15rem; margin: 0; }
    .metrics .quiet { line-height: 1.3; }
  }
</style>
