<script>
  import { safeExternalUrl } from './research.js';

  const replay = __REPLAY__;
  const tickers = Object.keys(replay.coverage).sort();
  const SENTIMENTS = ['Positive', 'Neutral', 'Negative'];
  const monthCache = new Map();

  let ticker = $state(tickers[0]);
  let cutoff = $state(replay.last ? replay.last.slice(0, 10) : '');
  let sentiment = $state('');
  let page = $state(0);
  let retry = $state(0);
  let loadedVersion = $state(0);
  let loadState = $state('loading');

  let coverage = $derived(replay.coverage[ticker]);
  let monthList = $derived(
    Array.isArray(coverage.months) && coverage.months.length
      ? coverage.months
      : coverage.paths.map(path => ({ month: '', path, count: null, counts: null }))
  );
  let cutoffMonth = $derived(cutoff ? cutoff.slice(0, 7) : '');
  let eligibleMonths = $derived(
    !cutoff
      ? []
      : monthList.filter(entry => !entry.month || entry.month <= cutoffMonth)
  );
  let hasPrecomputedMonths = $derived(
    eligibleMonths.length > 0 && eligibleMonths.every(entry => entry.month && entry.counts)
  );

  // Lazy-load only the boundary month (for exact day-level cutoff counts) plus
  // enough earlier months (newest first) to populate the active page.
  $effect(() => {
    const activeEligible = eligibleMonths;
    const activeSentiment = sentiment;
    const activePage = page;
    const activeCutoff = cutoff;
    const activeCutoffMonth = cutoffMonth;
    const precomputed = hasPrecomputedMonths;
    void retry;

    if (!activeCutoff) {
      loadState = 'ready';
      return;
    }

    const controller = new AbortController();
    const needed = (activePage + 1) * 10;

    async function ensureMonth(entry) {
      if (monthCache.has(entry.path)) return monthCache.get(entry.path);
      const response = await fetch(entry.path, { signal: controller.signal });
      if (!response.ok) throw new Error('Article request failed');
      const rows = await response.json();
      monthCache.set(entry.path, rows);
      return rows;
    }

    const matchCount = rows => {
      let n = 0;
      for (const row of rows) {
        if ((row.pubDate || '').slice(0, 10) <= activeCutoff && (!activeSentiment || row.sentiment === activeSentiment)) {
          n++;
        }
      }
      return n;
    };

    const alreadySatisfied = () => {
      if (!precomputed) return false;
      let loadedMatches = 0;
      for (const entry of activeEligible) {
        if (entry.month === activeCutoffMonth) {
          if (!monthCache.has(entry.path)) return false;
          loadedMatches += matchCount(monthCache.get(entry.path));
          continue;
        }
        if (loadedMatches >= needed) return true;
        if (!monthCache.has(entry.path)) return false;
        loadedMatches += matchCount(monthCache.get(entry.path));
      }
      return true;
    };

    if (alreadySatisfied()) {
      loadState = 'ready';
      return () => controller.abort();
    }

    loadState = 'loading';
    (async () => {
      try {
        if (!precomputed) {
          await Promise.all(activeEligible.map(ensureMonth));
        } else {
          let loadedMatches = 0;
          for (const entry of activeEligible) {
            if (entry.month === activeCutoffMonth) {
              const rows = await ensureMonth(entry);
              loadedMatches += matchCount(rows);
              continue;
            }
            if (loadedMatches >= needed) break;
            const rows = await ensureMonth(entry);
            loadedMatches += matchCount(rows);
          }
        }
        if (controller.signal.aborted) return;
        loadedVersion += 1;
        loadState = 'ready';
      } catch {
        if (!controller.signal.aborted) loadState = 'error';
      }
    })();

    return () => controller.abort();
  });

  let totals = $derived.by(() => {
    void loadedVersion;
    const counts = { Positive: 0, Neutral: 0, Negative: 0 };
    if (!cutoff) return counts;
    for (const entry of eligibleMonths) {
      if (hasPrecomputedMonths && entry.month < cutoffMonth) {
        for (const label of SENTIMENTS) counts[label] += entry.counts[label] || 0;
      } else if (monthCache.has(entry.path)) {
        for (const row of monthCache.get(entry.path)) {
          if ((row.pubDate || '').slice(0, 10) <= cutoff && row.sentiment in counts) {
            counts[row.sentiment]++;
          }
        }
      }
    }
    return counts;
  });

  let totalMatchingCount = $derived(
    sentiment ? (totals[sentiment] || 0) : (totals.Positive + totals.Neutral + totals.Negative)
  );

  let loadedMatches = $derived.by(() => {
    void loadedVersion;
    if (!cutoff) return [];
    const collected = [];
    for (const entry of eligibleMonths) {
      if (!monthCache.has(entry.path)) break;
      for (const row of monthCache.get(entry.path)) {
        if ((row.pubDate || '').slice(0, 10) <= cutoff && (!sentiment || row.sentiment === sentiment)) {
          collected.push(row);
        }
      }
    }
    return collected;
  });

  let selected = $derived(loadedMatches.slice(page * 10, (page + 1) * 10));
  let claims = $derived.by(() => {
    const sources = new Map();
    for (const row of selected) {
      const headline = (row.title || '').trim() || (row.summary || '').trim();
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
    if (!value || typeof value !== 'string') return 'Unknown date';
    const d = new Date(value.slice(0, 10) + 'T00:00:00Z');
    return Number.isNaN(d.getTime()) ? value.slice(0, 10) : formatter.format(d);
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
        {#each SENTIMENTS as label}<option value={label}>{label}</option>{/each}
      </select>
    </label>
    <div class="count" role="status">
      <strong>{totalMatchingCount} matching articles</strong>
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
    <p role="alert">Could not load {ticker} articles. <button type="button" onclick={() => retry++}>Retry</button></p>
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
            <p class="metadata sentiment">FinBERT sentiment &middot; <strong>{row.sentiment}</strong> ({Math.round((row.sentiment_score || 0) * 100)}% confidence)</p>
            <p>{row.summary}</p>
            {#if safeLink}
              <a href={safeLink} target="_blank" rel="noopener noreferrer">Open article<span class="sr"> from {row.publisher}</span></a>
            {/if}
          </article>
        {/each}
      </section>
    </div>
    {#if totalMatchingCount > 10}
      <nav aria-label="Article pages" class="replay-pagination">
        <button type="button" disabled={page === 0} onclick={() => page--}>Previous</button>
        <span>Page {page + 1} of {Math.ceil(totalMatchingCount / 10)}</span>
        <button type="button" disabled={(page + 1) * 10 >= totalMatchingCount} onclick={() => page++}>Next</button>
      </nav>
    {/if}
  {:else}
    <p class="empty">No {sentiment ? sentiment.toLowerCase() + ' ' : ''}articles for {ticker} through {displayDate(cutoff)}.</p>
  {/if}
</main>
