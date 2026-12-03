<script>
  import snapshot from '../../data/demo/apple_announcements.json';

  let ticker = $state('AAPL');
  let cutoff = $state('2026-05-12');

  const articles = Object.entries(snapshot)
    .map(([id, row]) => ({ ...row, id }))
    .sort((a, b) => b.pubDate.localeCompare(a.pubDate) || a.id.localeCompare(b.id));
  let selected = $derived(articles.filter(row =>
    row.affected_tickers.includes(ticker) && row.pubDate.slice(0, 10) <= cutoff
  ).slice(0, 10));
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
    return formatter.format(new Date(value + 'T00:00:00Z'));
  }
</script>

<header><div class="masthead"><span class="mark" aria-hidden="true">▥</span> Financial News Research</div></header>
<main>
  <h1>Historical news replay</h1>
  <p class="intro">Explore two Apple announcements from April 30 to May 12, 2026. Move the cutoff to May 11 to see what a reader could have known then.</p>

  <section class="filters" aria-label="Replay filters">
    <label>Company ticker
      <select bind:value={ticker}><option>AAPL</option><option>BRK-B</option></select>
    </label>
    <label>Published through
      <input type="date" bind:value={cutoff} />
    </label>
    <div class="count" role="status">{selected.length} {selected.length === 1 ? 'article' : 'articles'}</div>
  </section>

  {#if !cutoff}
    <p class="empty">Choose a publication cutoff to view articles.</p>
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
          <article id={'article-' + row.id} tabindex="-1">
            <p class="metadata"><time datetime={row.pubDate}>{displayDate(row.pubDate)}</time> · {row.publisher}</p>
            <h3>{row.title}</h3>
            <p>{row.summary}</p>
            <a href={row.link}>Open article<span class="sr"> from {row.publisher}</span></a>
          </article>
        {/each}
      </section>
    </div>
  {:else}
    <p class="empty">No articles in the public sample for {ticker} through {displayDate(cutoff)}.</p>
  {/if}
</main>
