<script>
  import snapshot from '../../data/demo/company_announcements.json';

  const articles = Object.entries(snapshot)
    .map(([id, row]) => ({ ...row, id }))
    .sort((a, b) => b.pubDate.localeCompare(a.pubDate) || a.id.localeCompare(b.id));
  const tickers = [...new Set(articles.flatMap(row => row.affected_tickers))].sort();
  let ticker = $state(tickers[0]);
  let cutoff = $state(articles[0].pubDate);
  let coverage = $derived(articles.filter(row => row.affected_tickers.includes(ticker)));
  let selected = $derived(coverage.filter(row => row.pubDate <= cutoff).slice(0, 10));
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
  <p class="intro">Explore {articles.length} announcements from {tickers.length} companies, published from {displayDate(articles.at(-1).pubDate)} to {displayDate(articles[0].pubDate)}. Switch companies to compare what each had announced by the same date.</p>

  <section class="filters" aria-label="Replay filters">
    <label>Company ticker
      <select bind:value={ticker}>
        {#each tickers as symbol}<option value={symbol}>{symbol}</option>{/each}
      </select>
    </label>
    <label>Published through
      <input type="date" bind:value={cutoff} />
    </label>
    <div class="count" role="status">
      <strong>{selected.length} of {coverage.length} shown</strong>
      <span>{ticker} coverage · {displayDate(coverage.at(-1).pubDate)} – {displayDate(coverage[0].pubDate)}</span>
    </div>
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
