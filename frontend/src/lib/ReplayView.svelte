<script>
  import { safeExternalUrl } from './research.js';

  const replay = __REPLAY__;
  const tickers = Object.keys(replay.coverage).sort();
  let ticker = $state(tickers[0]);
  let cutoff = $state(replay.last.slice(0, 10));
  let sentiment = $state('');
  let page = $state(0);
  let retry = $state(0);
  let coverage = $derived(replay.coverage[ticker]);
  let articles = $state.raw([]);
  let loadState = $state('loading');

  $effect(() => {
    const paths = coverage.paths;
    void retry;
    const controller = new AbortController();
    articles = [];
    loadState = 'loading';
    (async () => {
      try {
        const months = await Promise.all(paths.map(async path => {
          const response = await fetch(path, { signal: controller.signal });
          if (!response.ok) throw new Error('Article request failed');
          return response.json();
        }));
        if (controller.signal.aborted) return;
        articles = months.flat();
        loadState = 'ready';
      } catch {
        if (!controller.signal.aborted) loadState = 'error';
      }
    })();
    return () => controller.abort();
  });

  let throughCutoff = $derived(articles.filter(row => row.pubDate.slice(0, 10) <= cutoff));
  let totals = $derived.by(() => {
    const counts = { Positive: 0, Neutral: 0, Negative: 0 };
    for (const row of throughCutoff) counts[row.sentiment]++;
    return counts;
  });
  let matches = $derived(sentiment ? throughCutoff.filter(row => row.sentiment === sentiment) : throughCutoff);
  let selected = $derived(matches.slice(page * 10, (page + 1) * 10));
  let claims = $derived.by(() => {
    const sources = new Map();
    for (const row of selected) {
      const headline = row.title.trim() || row.summary.trim();
      if (!headline) continue;
      if (!sources.has(headline)) sources.set(headline, []);
      sources.get(headline).push(row.id);
    }
    return [...sources].slice(0, 3);
  });

  const formatter = new Intl.DateTimeFormat('en-US', {
    year: 'numeric', month: 'short', day: 'numeric', timeZone: 'UTC',
  });
  function displayDate(value) {
    return formatter.format(new Date(value.slice(0, 10) + 'T00:00:00Z'));
  }
</script>

<main class="replay-main">
  <h1>Historical news replay</h1>
  <p class="intro">Explore {replay.count.toLocaleString('en-US')} articles covering {tickers.length} tickers, published from {displayDate(replay.first)} to {displayDate(replay.last)}.</p>

  <section class="filters" aria-label="Replay filters">
    <label>Company ticker
      <select name="ticker" bind:value={ticker} onchange={() => page = 0}>
        {#each tickers as symbol}<option value={symbol}>{symbol}</option>{/each}
      </select>
    </label>
    <label>Published through
      <input type="date" bind:value={cutoff} oninput={() => page = 0} />
    </label>
    <label>FinBERT sentiment
      <select name="sentiment" bind:value={sentiment} onchange={() => page = 0}>
        <option value="">All sentiments</option>
        {#each ['Positive', 'Neutral', 'Negative'] as label}<option value={label}>{label}</option>{/each}
      </select>
    </label>
    <div class="count" role="status">
      <strong>{matches.length} matching articles</strong>
      <span>{ticker} coverage · {displayDate(coverage.first)} – {displayDate(coverage.last)}</span>
    </div>
  </section>

  {#if cutoff && loadState === 'ready'}
    <dl class="sentiment-counts" aria-label="Article counts by FinBERT sentiment">
      {#each Object.entries(totals) as [label, total]}
        <div><dt>{label}</dt><dd>{total.toLocaleString('en-US')}</dd></div>
      {/each}
    </dl>
  {/if}

  {#if !cutoff}
    <p class="empty">Choose a publication cutoff to view articles.</p>
  {:else if loadState === 'loading'}
    <p role="status">Loading {ticker} articles…</p>
  {:else if loadState === 'error'}
    <p role="alert">Could not load {ticker} articles. <button onclick={() => retry++}>Retry</button></p>
  {:else if selected.length}
    <div class="columns">
      <section class="brief">
        <h2>In the headlines</h2>
        {#each claims as [headline, ids]}
          <p>{headline}
            {#each ids as id}
              <a class="citation" href={'#article-' + id} aria-label={'Source for ' + headline}>Source</a>
            {/each}
          </p>
        {/each}
      </section>
      <section class="sources">
        <h2>Source articles</h2>
        {#each selected as row (row.id)}
          {@const safeLink = safeExternalUrl(row.link)}
          <article id={'article-' + row.id} tabindex="-1">
            <p class="metadata"><time datetime={row.pubDate}>{displayDate(row.pubDate)}</time> · {row.publisher}</p>
            <h3>{row.title}</h3>
            <p class="metadata sentiment">FinBERT sentiment &middot; <strong>{row.sentiment}</strong> ({Math.round(row.sentiment_score * 100)}% confidence)</p>
            <p>{row.summary}</p>
            {#if safeLink}
              <a href={safeLink} target="_blank" rel="noopener noreferrer">Open article<span class="sr"> from {row.publisher}</span></a>
            {/if}
          </article>
        {/each}
      </section>
    </div>
    {#if matches.length > 10}
      <nav aria-label="Article pages" class="replay-pagination">
        <button disabled={page === 0} onclick={() => page--}>Previous</button>
        <span>Page {page + 1} of {Math.ceil(matches.length / 10)}</span>
        <button disabled={(page + 1) * 10 >= matches.length} onclick={() => page++}>Next</button>
      </nav>
    {/if}
  {:else}
    <p class="empty">No {sentiment ? sentiment.toLowerCase() + ' ' : ''}articles for {ticker} through {displayDate(cutoff)}.</p>
  {/if}
</main>
