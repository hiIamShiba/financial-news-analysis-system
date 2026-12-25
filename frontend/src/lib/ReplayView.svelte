<script>
  import { safeExternalUrl } from './research.js';

  const replay = __REPLAY__;
  const tickers = Object.keys(replay.coverage).sort();
  const SENTIMENTS = ['Positive', 'Neutral', 'Negative'];
  const PAGE_SIZE = 10;
  const monthCache = new Map();

  function isCutoff(value) {
    if (value === '') return true;
    if (!/^(?!0000)\d{4}-\d{2}-\d{2}$/.test(value ?? '')) return false;
    const date = new Date(`${value}T00:00:00Z`);
    return Number.isFinite(date.getTime()) && date.toISOString().slice(0, 10) === value;
  }

  function initialSelection() {
    const params = new URLSearchParams(window.location.search);
    const requestedTicker = params.get('ticker');
    const requestedCutoff = params.get('cutoff');
    const requestedSentiment = params.get('sentiment');
    const requestedPage = params.get('page') ?? '';
    const ticker = tickers.includes(requestedTicker) ? requestedTicker : tickers[0];
    const cutoff = isCutoff(requestedCutoff) ? requestedCutoff : (replay.last?.slice(0, 10) ?? '');
    const pageNumber = Number(requestedPage);
    const lastPage = Math.ceil((replay.coverage[ticker]?.count ?? 0) / PAGE_SIZE);
    return {
      ticker,
      cutoff,
      sentiment: SENTIMENTS.includes(requestedSentiment) ? requestedSentiment : '',
      page: cutoff && /^[1-9]\d*$/.test(requestedPage) && pageNumber <= lastPage ? pageNumber - 1 : 0,
    };
  }

  const initial = initialSelection();
  let ticker = $state(initial.ticker);
  let cutoff = $state(initial.cutoff);
  let sentiment = $state(initial.sentiment);
  let page = $state(initial.page);
  let articleHash = $state(window.location.hash);
  let retry = $state(0);
  let loadedVersion = $state(0);
  let loadState = $state('loading');
  const legacyId = !new URLSearchParams(window.location.search).has('cutoff')
    && /^#article-(\d+)$/.exec(window.location.hash)?.[1];
  let resolving = $state(Boolean(legacyId && replay.citationPaths?.[legacyId.slice(-2)]));

  // Old links have no filters. Recover a deterministic page through the
  // publication day without scanning months of unrelated articles.
  $effect(() => {
    if (!resolving) return;
    void retry;
    loadState = 'loading';
    const controller = new AbortController();
    const { signal } = controller;
    (async () => {
      try {
        const response = await fetch(replay.citationPaths[legacyId.slice(-2)], { signal });
        if (!response.ok) throw new Error('Citation lookup failed');
        const entry = (await response.json())[legacyId];
        if (signal.aborted) return;
        if (entry) {
          const [symbol, day, offset] = entry;
          ticker = symbol;
          cutoff = day;
          page = Math.floor(offset / PAGE_SIZE);
          sentiment = '';
        } else {
          articleHash = '';
        }
        resolving = false;
      } catch {
        if (!signal.aborted) loadState = 'error';
      }
    })();
    return () => controller.abort();
  });

  let replayUrl = $derived(`${window.location.pathname}?${new URLSearchParams({
    view: 'replay', ticker, cutoff, sentiment, page: String(page + 1),
  })}`);

  function setPage(nextPage) {
    resolving = false;
    page = nextPage;
    articleHash = '';
  }

  function restoreSelection() {
    resolving = false;
    ({ ticker, cutoff, sentiment, page } = initialSelection());
    articleHash = window.location.hash;
  }

  $effect(() => {
    if (resolving || window.location.protocol === 'file:') return;
    const nextUrl = replayUrl + articleHash;
    const { pathname, search, hash } = window.location;
    if (nextUrl !== pathname + search + hash) {
      window.history.replaceState(window.history.state, '', nextUrl);
    }
  });

  $effect(() => {
    if (loadState !== 'ready' || !articleHash.startsWith('#article-')) return;
    const article = document.getElementById(articleHash.slice(1));
    article?.scrollIntoView?.({ block: 'start' });
    article?.focus({ preventScroll: true });
  });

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
    if (resolving) return;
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

    // Whole-month counts bound the requested page before any article files are read.
    if (activePage > 0 && precomputed) {
      const maxMatches = activeEligible.reduce((total, entry) =>
        total + (activeSentiment ? (entry.counts[activeSentiment] || 0) : entry.count), 0);
      if (activePage * PAGE_SIZE >= maxMatches) {
        setPage(0);
        return;
      }
    }

    const controller = new AbortController();
    const needed = (activePage + 1) * PAGE_SIZE;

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

  $effect(() => {
    if (loadState === 'ready' && page > 0 && page * PAGE_SIZE >= totalMatchingCount) setPage(0);
  });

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

  let selected = $derived(loadedMatches.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE));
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

<svelte:window onpopstate={restoreSelection} onhashchange={() => articleHash = window.location.hash} />

<main class="replay-main">
  <h1>Historical news replay</h1>
  <p class="intro">Explore {replay.count.toLocaleString('en-US')} articles covering {tickers.length} tickers, published from {displayDate(replay.first)} to {displayDate(replay.last)}.</p>

  <section class="filters" aria-label="Replay filters">
    <label>Company ticker
      <select name="ticker" bind:value={ticker} onchange={() => setPage(0)}>
        {#each tickers as symbol}<option value={symbol}>{symbol}</option>{/each}
      </select>
    </label>
    <label>Published through
      <input type="date" bind:value={cutoff} oninput={() => setPage(0)} />
    </label>
    <label>FinBERT sentiment
      <select name="sentiment" bind:value={sentiment} onchange={() => setPage(0)}>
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
    <p role="alert">{resolving ? 'Could not locate the cited article.' : `Could not load ${ticker} articles.`} <button type="button" onclick={() => retry++}>Retry</button></p>
  {:else if selected.length}
    <div class="columns">
      <section class="brief">
        <h2>In the headlines</h2>
        {#each claims as [headline, ids]}
          <p>{headline}
            {#each ids as id}
              <a class="citation" href={`${replayUrl}#article-${id}`} aria-label={'Source for ' + headline}>Source</a>
            {/each}
          </p>
        {/each}
      </section>
      <section class="sources">
        <h2>Source articles</h2>
        {#each selected as row (row.id)}
          {@const safeLink = safeExternalUrl(row.link)}
          <article id={'article-' + row.id} class:replay-target={articleHash === '#article-' + row.id} tabindex="-1">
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
    {#if totalMatchingCount > PAGE_SIZE}
      <nav aria-label="Article pages" class="replay-pagination">
        <button type="button" disabled={page === 0} onclick={() => setPage(page - 1)}>Previous</button>
        <span>Page {page + 1} of {Math.ceil(totalMatchingCount / PAGE_SIZE)}</span>
        <button type="button" disabled={(page + 1) * PAGE_SIZE >= totalMatchingCount} onclick={() => setPage(page + 1)}>Next</button>
      </nav>
    {/if}
  {:else}
    <p class="empty">No {sentiment ? sentiment.toLowerCase() + ' ' : ''}articles for {ticker} through {displayDate(cutoff)}.</p>
  {/if}
</main>
