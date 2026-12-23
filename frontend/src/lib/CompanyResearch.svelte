<script>
  import { untrack } from 'svelte';
  import {
    buildChartGeometry,
    citationHref,
    describeSignedMove,
    filterSecurities,
    isCompletedResearchSession,
    formatDelayLabel,
    formatEtTimestamp,
    formatMarketSessionLabel,
    formatMoney,
    formatSentimentSummary,
    formatSessionDate,
    resolveResearchPath,
    resolveSecurityFromCatalog,
    safeExternalUrl,
  } from './research.js';

  const catalog = __SECURITIES__;
  const securities = catalog.securities || [];

  function readInitialSelection() {
    const params = new URLSearchParams(window.location.search);
    const resolved = resolveSecurityFromCatalog(securities, params.get('ticker') || '');
    return {
      ticker: resolved ? resolved.ticker : (securities[0]?.ticker || 'AAPL'),
      date: params.get('date') || '',
    };
  }

  const initial = readInitialSelection();
  let selectedTicker = $state(initial.ticker);
  let requestedDate = $state(initial.date);
  let searchQuery = $state('');
  let rangeSessions = $state('5');

  let quoteState = $state('loading');
  let quoteData = $state(null);
  let quoteCooldownSec = $state(0);
  let quoteCooldownTimer = null;

  let sessionsIndex = $state.raw([]);
  let selectedSessionDate = $state('');
  let selectionTime = $state(0);
  let bundleState = $state('loading');
  let bundleData = $state(null);
  let bundleNotice = $state('');

  let quoteRequestSeq = 0;
  let bundleRequestSeq = 0;
  let quoteAbortController = null;
  let bundleAbortController = null;

  let activeSecurity = $derived(
    securities.find(s => s.ticker === selectedTicker) || securities[0]
  );
  let filteredCompanies = $derived(filterSecurities(securities, searchQuery));

  function syncUrl(ticker, dateStr, { keepHash = true } = {}) {
    if (window.location.protocol === 'file:') return;
    const params = new URLSearchParams();
    params.set('ticker', ticker);
    if (dateStr) params.set('date', dateStr);
    const hash = keepHash ? window.location.hash : '';
    const nextUrl = `${window.location.pathname}?${params.toString()}${hash}`;
    window.history.replaceState(null, '', nextUrl);
  }

  function startQuoteCooldown(seconds) {
    const duration = Math.max(0, Math.ceil(Number(seconds) || 0));
    if (quoteCooldownTimer) {
      clearInterval(quoteCooldownTimer);
      quoteCooldownTimer = null;
    }
    quoteCooldownSec = duration;
    if (duration <= 0) return;
    quoteCooldownTimer = setInterval(() => {
      if (quoteCooldownSec <= 1) {
        quoteCooldownSec = 0;
        clearInterval(quoteCooldownTimer);
        quoteCooldownTimer = null;
      } else {
        quoteCooldownSec -= 1;
      }
    }, 1000);
  }

  async function fetchLiveQuote(ticker, { manual = false } = {}) {
    const seq = ++quoteRequestSeq;
    quoteAbortController?.abort();
    const controller = new AbortController();
    quoteAbortController = controller;
    quoteState = 'loading';
    quoteData = null;
    if (manual) startQuoteCooldown(30);

    try {
      const res = await fetch(`/api/quote?ticker=${encodeURIComponent(ticker)}`, {
        signal: controller.signal,
      });
      const payload = await res.json();
      if (seq !== quoteRequestSeq || controller.signal.aborted || ticker !== selectedTicker) return;
      quoteData = payload;
      if (res.status === 429 || payload?.rate_limited) {
        const retrySec = Number(payload?.retry_after_seconds) || 60;
        if (retrySec > quoteCooldownSec) startQuoteCooldown(retrySec);
      }
      quoteState = payload.status === 'ok' ? 'ready' : (payload.status || 'unavailable');
    } catch (err) {
      if (seq !== quoteRequestSeq || controller.signal.aborted || ticker !== selectedTicker) return;
      if (err?.name === 'AbortError') return;
      quoteData = null;
      quoteState = 'unavailable';
    }
  }

  async function loadSessionBundle(ticker, sessionEntry, seq, signal, explicitDate) {
    if (!sessionEntry) {
      bundleData = null;
      bundleState = 'empty';
      return;
    }
    const bundleUrl = resolveResearchPath(ticker, sessionEntry.path);
    const res = await fetch(bundleUrl, { signal });
    if (!res.ok) throw new Error(`Failed to load research bundle (${res.status})`);
    const payload = await res.json();
    if (seq !== bundleRequestSeq || signal.aborted || ticker !== selectedTicker) return;
    bundleData = payload;
    selectedSessionDate = payload.session_date || sessionEntry.session_date;
    bundleState = 'ready';
    syncUrl(ticker, explicitDate ? selectedSessionDate : '');
  }

  async function loadTickerSessions(ticker, preferredDate = '') {
    const seq = ++bundleRequestSeq;
    bundleAbortController?.abort();
    const controller = new AbortController();
    bundleAbortController = controller;
    bundleState = 'loading';
    bundleData = null;
    bundleNotice = '';
    sessionsIndex = [];
    selectedSessionDate = '';

    try {
      const res = await fetch(`/research/v1/${encodeURIComponent(ticker)}/index.json`, {
        signal: controller.signal,
      });
      if (seq !== bundleRequestSeq || controller.signal.aborted || ticker !== selectedTicker) return;
      if (!res.ok) {
        sessionsIndex = [];
        bundleState = 'empty';
        bundleNotice = `No saved research sessions are published yet for ${ticker}.`;
        syncUrl(ticker, '');
        return;
      }
      const indexJson = await res.json();
      if (seq !== bundleRequestSeq || controller.signal.aborted || ticker !== selectedTicker) return;
      const sessions = Array.isArray(indexJson?.sessions) ? indexJson.sessions : [];
      sessionsIndex = [...sessions].sort((a, b) => b.session_date.localeCompare(a.session_date));
      selectionTime = Date.now();
      if (sessions.length === 0) {
        bundleState = 'empty';
        bundleNotice = `No saved research sessions are published yet for ${ticker}.`;
        syncUrl(ticker, '');
        return;
      }
      const matched = preferredDate
        ? sessions.find(s => s.session_date === preferredDate)
        : null;
      const chosen = matched || sessionsIndex.find(entry => isCompletedResearchSession(entry, selectionTime));
      if (!chosen) {
        bundleState = 'empty';
        bundleNotice = 'No post-close research report is available yet. You can select an archived report by date.';
        syncUrl(ticker, '');
        return;
      }
      selectedSessionDate = chosen.session_date;
      await loadSessionBundle(ticker, chosen, seq, controller.signal, Boolean(matched));
    } catch (err) {
      if (seq !== bundleRequestSeq || controller.signal.aborted || ticker !== selectedTicker) return;
      if (err?.name === 'AbortError') return;
      bundleState = 'error';
      bundleNotice = `Could not load saved research data for ${ticker}.`;
    }
  }

  let initialMount = true;

  $effect(() => {
    const ticker = selectedTicker;
    const preferred = untrack(() => requestedDate);
    const keepHash = initialMount;
    initialMount = false;
    requestedDate = '';
    syncUrl(ticker, preferred, { keepHash });
    fetchLiveQuote(ticker);
    loadTickerSessions(ticker, preferred);
    return () => {
      quoteAbortController?.abort();
      bundleAbortController?.abort();
      if (quoteCooldownTimer) {
        clearInterval(quoteCooldownTimer);
        quoteCooldownTimer = null;
      }
      quoteCooldownSec = 0;
    };
  });

  function selectTicker(ticker) {
    if (ticker === selectedTicker) return;
    requestedDate = '';
    selectedTicker = ticker;
  }

  function handleSearchKeydown(event) {
    if (event.key !== 'Enter') return;
    const exact = resolveSecurityFromCatalog(securities, searchQuery);
    if (exact) {
      selectTicker(exact.ticker);
    } else if (filteredCompanies.length === 1) {
      selectTicker(filteredCompanies[0].ticker);
    }
  }

  async function handleDateChange(event) {
    const nextDate = event.target.value;
    const sessionEntry = sessionsIndex.find(s => s.session_date === nextDate);
    if (!sessionEntry) return;
    const seq = ++bundleRequestSeq;
    bundleAbortController?.abort();
    const controller = new AbortController();
    bundleAbortController = controller;
    bundleState = 'loading';
    selectedSessionDate = nextDate;
    try {
      await loadSessionBundle(selectedTicker, sessionEntry, seq, controller.signal, true);
    } catch (err) {
      if (seq !== bundleRequestSeq || controller.signal.aborted) return;
      if (err?.name === 'AbortError') return;
      bundleState = 'error';
      bundleNotice = `Could not load session ${nextDate} for ${selectedTicker}.`;
    }
  }

  function openCitationTarget(event, evidenceId) {
    const observations = bundleData?.market?.observations || [];
    const href = citationHref(evidenceId, observations);
    const targetId = href.slice(1);
    const targetEl = document.getElementById(targetId);
    if (!targetEl) return;
    event.preventDefault();
    const detailsEl = targetEl.closest?.('details') ?? (targetEl.tagName === 'DETAILS' ? targetEl : null);
    if (detailsEl) {
      detailsEl.open = true;
    }
    targetEl.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' });
    targetEl.focus?.();
  }

  let liveMove = $derived(
    quoteData
      ? describeSignedMove(quoteData.change_pct, quoteData.change, quoteData.currency || activeSecurity?.currency)
      : describeSignedMove(null)
  );

  let marketData = $derived(bundleData?.market || null);
  let observations = $derived(marketData?.observations || []);
  let latestObservation = $derived(observations.at(-1) || null);
  let activeReturn = $derived(marketData?.returns?.[rangeSessions] || null);
  let activeReturnMove = $derived(
    describeSignedMove(activeReturn?.pct ?? null, null, activeSecurity?.currency)
  );
  let chartGeo = $derived(buildChartGeometry(observations, Number(rangeSessions)));
  let chartStartObs = $derived(
    observations.find(o => o.id === activeReturn?.start_id) || chartGeo.series[0] || null
  );
  let chartEndObs = $derived(
    observations.find(o => o.id === activeReturn?.end_id) || chartGeo.series.at(-1) || null
  );

  let marketGapMessages = $derived.by(() => {
    const gaps = marketData?.gaps || [];
    return gaps.filter(g =>
      g.field === 'observations' ||
      g.field === 'session_date' ||
      g.field === 'returns' ||
      g.field === `returns.${rangeSessions}`
    );
  });

  let newsGapMessages = $derived.by(() => {
    const gaps = bundleData?.gaps || [];
    return gaps.filter(g => {
      const f = String(g.field || '').toLowerCase();
      const c = String(g.code || '').toLowerCase();
      return f.includes('news') || f.includes('collection') || f.includes('article') || c.includes('stale');
    });
  });

  let visibleEvents = $derived((bundleData?.events || []).slice(0, 3));
  let eligibleArticles = $derived(bundleData?.articles || []);
</script>

<div class="desk-layout">
  <aside aria-label="Covered securities">
    <label for="search">Company finder</label>
    <input
      id="search"
      type="search"
      placeholder="Search ticker, alias, or name"
      bind:value={searchQuery}
      onkeydown={handleSearchKeydown}
    />
    <nav id="companies" aria-label="Company results">
      {#if filteredCompanies.length}
        {#each filteredCompanies as sec (sec.ticker)}
          <button
            type="button"
            aria-current={sec.ticker === selectedTicker ? 'true' : 'false'}
            onclick={() => selectTicker(sec.ticker)}
          >
            <strong>{sec.ticker}</strong>
            <span>{sec.name}</span>
          </button>
        {/each}
      {:else}
        <div class="unsupported-search" role="status">
          <p>No covered security matches “{searchQuery.trim()}”. Choose from the {securities.length} covered securities:</p>
          {#each securities as sec (sec.ticker)}
            <button
              type="button"
              aria-current={sec.ticker === selectedTicker ? 'true' : 'false'}
              onclick={() => { searchQuery = ''; selectTicker(sec.ticker); }}
            >
              <strong>{sec.ticker}</strong>
              <span>{sec.name}</span>
            </button>
          {/each}
        </div>
      {/if}
    </nav>
  </aside>

  <main class="desk-main">
    <div class="top">
      <div>
        <small id="identity">
          {activeSecurity?.ticker} / {activeSecurity?.exchange} / {activeSecurity?.currency}
        </small>
        <h1 id="company">{activeSecurity?.name}</h1>
      </div>
      <label class="date" for="session-date">
        U.S. trading session
        <select
          id="session-date"
          value={selectedSessionDate}
          disabled={sessionsIndex.length === 0}
          onchange={handleDateChange}
        >
          {#if sessionsIndex.length === 0}
            <option value="">No saved sessions</option>
          {:else}
            {#if !selectedSessionDate}<option value="" disabled>Choose a report</option>{/if}
            {#each sessionsIndex as s (s.bundle_id || s.session_date)}
              <option value={s.session_date}>{formatSessionDate(s.session_date)}{isCompletedResearchSession(s, selectionTime) ? '' : ' · Archived report'}</option>
            {/each}
          {/if}
        </select>
      </label>
    </div>

    <!-- Visually distinct live headline quote card -->
    <section class="quote-card" aria-label="Live headline quote">
      <div class="quote-head">
        <div>
          <div class="eyebrow">Live headline quote</div>
          {#if quoteState === 'loading'}
            <p class="quote-status" role="status">Checking latest quote for {selectedTicker}…</p>
          {:else if quoteData && (quoteData.status === 'ok' || quoteData.status === 'stale') && quoteData.price != null}
            <div class="quote-figures">
              <span class="price" id="live-price">{formatMoney(quoteData.price, quoteData.currency)}</span>
              <span class={`move-pill ${liveMove.cssClass}`} id="live-change">{liveMove.text}</span>
            </div>
            <p class="quote-meta">
              Prior close: {formatMoney(quoteData.previous_close, quoteData.currency)}
              · Observed {formatEtTimestamp(quoteData.observed_at)}
              · {formatMarketSessionLabel(quoteData.session)}
              · {formatDelayLabel(quoteData.delay_minutes)}
              {#if quoteData.status === 'stale'}
                · <strong class="warn-text">Stale cached quote</strong>
              {/if}
            </p>
            {#if quoteData.rate_limited && quoteData.notice}
              <p class="warn-box quote-notice" role="status">{quoteData.notice}</p>
            {/if}
          {:else}
            <div class="quote-figures">
              <span class="price quote-unavailable" id="live-price">Unavailable</span>
            </div>
            <p class="quote-meta" id="live-change">
              {#if quoteData?.rate_limited && quoteData?.notice}
                {quoteData.notice}
              {:else}
                Live headline quote is unavailable in this key-free or offline session.
              {/if}
              {#if quoteData?.fetched_at}
                Checked {formatEtTimestamp(quoteData.fetched_at)} · {formatMarketSessionLabel(quoteData.session)}.
              {/if}
            </p>
          {/if}
        </div>
        <button
          type="button"
          class="refresh-quote"
          disabled={quoteCooldownSec > 0 || quoteState === 'loading'}
          onclick={() => fetchLiveQuote(selectedTicker, { manual: true })}
        >
          {quoteCooldownSec > 0 ? `Wait ${quoteCooldownSec}s` : 'Refresh quote'}
        </button>
      </div>
    </section>

    {#if bundleState === 'loading'}
      <section class="desk-card" role="status">
        <p>Loading saved research bundle for {selectedTicker}…</p>
      </section>
    {:else if bundleState === 'error'}
      <section class="desk-card" role="alert">
        <p>{bundleNotice}</p>
      </section>
    {:else if bundleState === 'empty' || !bundleData}
      <section class="desk-card" role="status">
        <div class="eyebrow">Saved research bundle</div>
        <p>{bundleNotice || `No published research bundle is available for ${selectedTicker}.`}</p>
      </section>
    {:else}
      <div class="grid">
        <!-- Saved session close & closing-price chart -->
        <section id="market" aria-label="Saved session close and price history">
          <div class="eyebrow">Saved session close · {formatSessionDate(bundleData.session_date)}</div>
          {#if latestObservation}
            <div class="price" id="price">{formatMoney(latestObservation.close, latestObservation.currency)}</div>
            <p class="foot">
              As of {formatEtTimestamp(marketData?.as_of || bundleData.cutoff)}
              · Basis: <code>{latestObservation.basis}</code>
              · Provider: {latestObservation.provider}
            </p>
          {:else}
            <div class="price quote-unavailable" id="price">Unavailable</div>
            <p class="foot">No saved session close observation recorded.</p>
          {/if}

          <div class="chart-head">
            <b>Closing price history</b>
            <select id="range" aria-label="Chart period" bind:value={rangeSessions}>
              <option value="5">5 sessions</option>
              <option value="20">20 sessions</option>
            </select>
          </div>

          {#if chartGeo.points.length}
            <div id="plot">
              <svg
                viewBox="0 0 500 125"
                preserveAspectRatio="none"
                role="img"
                aria-label={`Closing prices from ${formatMoney(chartGeo.series[0]?.close, activeSecurity?.currency)} to ${formatMoney(chartGeo.series.at(-1)?.close, activeSecurity?.currency)}`}
              >
                <path d="M0 15H500 M0 62H500 M0 112H500" stroke="#dbe4d9" stroke-dasharray="4 5" />
                <polygon points={chartGeo.polygon} fill="#d8e8d7" opacity=".7" />
                <polyline points={chartGeo.polyline} fill="none" stroke="#3e7155" stroke-width="3" vector-effect="non-scaling-stroke" />
                {#each chartGeo.points as pt (pt.obs.id)}
                  <circle cx={pt.x} cy={pt.y} r="3.5" fill="#315d48">
                    <title>{pt.obs.session_date} · {formatMoney(pt.obs.close, pt.obs.currency)}</title>
                  </circle>
                {/each}
              </svg>
            </div>
            <div class="axis">
              <span id="start">{chartStartObs ? formatSessionDate(chartStartObs.session_date) : ''}</span>
              <span id="finish">{chartEndObs ? formatSessionDate(chartEndObs.session_date) : ''}</span>
            </div>
          {:else}
            <p class="foot">No historical closing observations available for this chart.</p>
          {/if}

          <p id="change" class={`chart-return ${activeReturnMove.cssClass}`}>
            {#if activeReturn?.pct != null}
              {rangeSessions}-session return: <strong>{activeReturnMove.text}</strong>
              ({chartStartObs?.session_date} to {chartEndObs?.session_date})
            {:else}
              {rangeSessions}-session return: <strong>Unavailable</strong>
              {#if marketGapMessages.length}
                — {marketGapMessages.map(g => g.reason).join(' ')}
              {/if}
            {/if}
          </p>

          {#if observations.length}
            <details class="obs-details">
              <summary>Price observations ({observations.length})</summary>
              <ul class="obs-list">
                {#each observations as obs (obs.id)}
                  <li id={'obs-' + obs.id} tabindex="-1">
                    <strong>{obs.session_date}</strong>:
                    {formatMoney(obs.close, obs.currency)}
                    ({obs.currency} · {obs.basis} · {obs.provider} · {formatEtTimestamp(obs.observed_at)})
                  </li>
                {/each}
              </ul>
            </details>
          {/if}
        </section>

        <!-- Purchase assessment panel -->
        <section class="assessment" aria-label="Purchase assessment">
          <div class="eyebrow">Purchase assessment</div>
          <p class="assessment-meta">
            Cutoff: {formatEtTimestamp(bundleData.cutoff)}
            · Issued: {formatEtTimestamp(bundleData.issued_at)}
            · Status: <strong>{bundleData.assessment_status}</strong>
          </p>

          {#if bundleData.assessment_status === 'withheld'}
            <h2 id="stance">Assessment withheld</h2>
            <p id="reason">
              Public purchase stances are withheld pending factual reliability and forward-performance evaluation gates.
              Saved market data and cited company news remain available below.
            </p>
          {:else if bundleData.assessment_status === 'unavailable' || !bundleData.assessment}
            <h2 id="stance">Assessment unavailable</h2>
            <p id="reason">
              {(bundleData.gaps && bundleData.gaps.length)
                ? bundleData.gaps.map(g => g.reason).join(' ')
                : 'Required market or news inputs did not pass quality checks for this session.'}
            </p>
          {:else}
            {#if bundleData.is_demo_sample}
              <p class="demo-badge">Sample demo assessment · illustrative offline fixture</p>
            {:else if bundleData.gate_status === 'verified'}
              <p class="gate-badge gate-verified">Verified · Gate A &amp; B passed</p>
            {:else}
              <p class="gate-badge gate-pending">Research preview · Gate A/B pending (not investment advice)</p>
            {/if}
            <h2 id="stance">{bundleData.assessment.stance}</h2>
            <small>Horizon: {bundleData.assessment.horizon_sessions} trading sessions</small>

            {#if bundleData.assessment.reasons?.length}
              <div class="assessment-block">
                <strong>Supporting evidence</strong>
                <ul class="evidence-list">
                  {#each bundleData.assessment.reasons as item}
                    <li>
                      {item.text}
                      {#each item.evidence_ids || [] as evId}
                        <a
                          class="citation"
                          href={citationHref(evId, observations)}
                          onclick={e => openCitationTarget(e, evId)}
                        >
                          [{evId}]
                        </a>
                      {/each}
                    </li>
                  {/each}
                </ul>
              </div>
            {/if}

            {#if bundleData.assessment.counterevidence?.length}
              <div class="assessment-block">
                <strong>Contrary evidence</strong>
                <ul class="evidence-list">
                  {#each bundleData.assessment.counterevidence as item}
                    <li>
                      {item.text}
                      {#each item.evidence_ids || [] as evId}
                        <a
                          class="citation"
                          href={citationHref(evId, observations)}
                          onclick={e => openCitationTarget(e, evId)}
                        >
                          [{evId}]
                        </a>
                      {/each}
                    </li>
                  {/each}
                </ul>
              </div>
            {/if}

            {@const limitationItems = Array.isArray(bundleData.assessment.limitations)
              ? bundleData.assessment.limitations.filter(Boolean)
              : (bundleData.assessment.limitations ? [bundleData.assessment.limitations] : [])}
            {#if limitationItems.length}
              <div class="rule"></div>
              <strong>Limitations</strong>
              {#if limitationItems.length === 1}
                <p>{limitationItems[0]}</p>
              {:else}
                <ul class="limitations-list">
                  {#each limitationItems as limitation}
                    <li>{limitation}</li>
                  {/each}
                </ul>
              {/if}
            {/if}

            {#if bundleData.assessment.reconsideration}
              <div class="rule"></div>
              <strong>What would change the view?</strong>
              <p id="trigger">{bundleData.assessment.reconsideration}</p>
            {/if}
          {/if}

          {#if bundleData.subsequent_outcome && typeof bundleData.subsequent_outcome === 'object'}
            <div class="subsequent-outcome" aria-label="Subsequent 5-session outcome">
              <div class="rule"></div>
              <div class="eyebrow">Subsequent 5-session outcome</div>
              <dl class="outcome-list">
                {#each Object.entries(bundleData.subsequent_outcome) as [key, value]}
                  <div>
                    <dt>{key.replaceAll('_', ' ')}</dt>
                    <dd>{value == null ? 'Unavailable' : String(value)}</dd>
                  </div>
                {/each}
              </dl>
            </div>
          {:else if bundleData.subsequent_outcome}
            <div class="subsequent-outcome" aria-label="Subsequent 5-session outcome">
              <div class="rule"></div>
              <div class="eyebrow">Subsequent 5-session outcome</div>
              <p>{String(bundleData.subsequent_outcome)}</p>
            </div>
          {/if}
        </section>
      </div>

      <!-- Recent news brief & expandable article cards -->
      <section class="brief" id="brief" aria-label="Recent news brief">
        <div class="eyebrow">From the article archive</div>
        <h2>Recent news brief</h2>
        <p class="foot">
          Last successful collection: {formatEtTimestamp(bundleData.collection_at)}
        </p>

        {#if newsGapMessages.length}
          <div class="freshness-warning" role="status">
            <strong>Data freshness notice:</strong>
            {newsGapMessages.map(g => g.reason).join(' ')}
          </div>
        {/if}

        {#if visibleEvents.length}
          <ul class="event-list">
            {#each visibleEvents as ev (ev.id)}
              <li>
                {ev.text}
                {#each ev.article_ids || [] as artId}
                  <a
                    class="citation"
                    href={`#article-${artId}`}
                    aria-label={`Source article ${artId} for ${ev.text}`}
                    onclick={e => openCitationTarget(e, artId)}
                  >
                    Source
                  </a>
                {/each}
              </li>
            {/each}
          </ul>
        {:else if eligibleArticles.length === 0}
          <p class="empty-news">Quiet week: no qualifying company news developments in the preceding 7 calendar days.</p>
        {/if}

        {#if eligibleArticles.length}
          <div id="stories">
            {#each eligibleArticles as art (art.id)}
              {@const safeArtUrl = safeExternalUrl(art.url)}
              <details id={`article-${art.id}`} tabindex="-1">
                <summary>{art.title}</summary>
                <small>
                  {art.publisher} · {formatEtTimestamp(art.published_at)} · {formatSentimentSummary(art.sentiment)}
                </small>
                <p>{art.summary}</p>
                {#if safeArtUrl}
                  <a href={safeArtUrl} target="_blank" rel="noopener noreferrer">Open publisher source ↗</a>
                {/if}
              </details>
            {/each}
          </div>
        {/if}
      </section>
    {/if}

    <footer>
      Saved session closes, stored sentiment labels, and public research bundles are versioned by cutoff. Live quotes refresh independently.
    </footer>
  </main>
</div>
