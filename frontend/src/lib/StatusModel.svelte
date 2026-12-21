<script>
  import { MODEL_CLASSES, modelClassShift } from './status-model.js';

  let { model } = $props();
  const uid = $props.id();
  const integer = new Intl.NumberFormat('en-US');
  const percent = new Intl.NumberFormat('en-US', { style: 'percent', maximumFractionDigits: 1 });
  const signed = new Intl.NumberFormat('en-US', { maximumFractionDigits: 1, signDisplay: 'exceptZero' });
  const date = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium', timeZone: 'UTC' });
  const status = { building_baseline: 'Building baseline', stable: 'Within threshold', review: 'Review shift' };
  const buckets = Array.from({ length: 10 }, (_, index) => {
    const lower = (index / 10).toFixed(2);
    const upper = ((index + 1) / 10).toFixed(2);
    return index === 9 ? `${lower}–${upper}` : `${lower}–<${upper}`;
  });

  function share(count, total) {
    return total ? percent.format(count / total) : 'Unavailable';
  }

  function change(row, label) {
    return 100 * (row.classes[label] / row.scored - row.baseline.classes[label] / row.baseline.scored);
  }

  function topTickers(counts) {
    return Object.entries(counts).sort(([a, countA], [b, countB]) => countB - countA || a.localeCompare(b)).slice(0, 3);
  }
</script>

<section class="model" aria-labelledby={uid}>
  <header>
    <h2 id={uid}>Model output</h2>
    <p>Latest scoring day · <time datetime={model.day}>{date.format(new Date(`${model.day}T00:00:00Z`))}</time> (New York)</p>
  </header>
  {#each model.revisions as row (row.revision)}
    <article aria-label={`FinBERT checkpoint ${row.revision}`}>
      <div class="revision">
        <div>
          <h3>FinBERT checkpoint</h3>
          <code>{row.revision}</code>
        </div>
        <strong class="verdict" data-state={row.state}>{status[row.state]}</strong>
      </div>
      <dl class="metrics">
        <div><dt>New articles scored</dt><dd>{integer.format(row.scored)}</dd></div>
        <div><dt>Missing new scores</dt><dd>{integer.format(row.missing_scores)}</dd></div>
        <div><dt>Edited articles scored</dt><dd>{integer.format(row.edited_scored)}</dd></div>
        <div><dt>Mean score</dt><dd>{row.mean_score == null ? 'Unavailable' : row.mean_score.toFixed(3)}</dd></div>
        <div><dt>Scores below 0.60</dt><dd>{share(row.below_060, row.scored)}</dd></div>
      </dl>
      <div class="distributions">
        <div class="comparison">
          <h4>Class shares</h4>
          <p>Prior 28 days · {integer.format(row.baseline.scored)} scores across {row.baseline.days} observed days</p>
          <table aria-label="Current and baseline class shares">
            <thead><tr><th scope="col">Class</th><th scope="col">Scoring day</th><th scope="col">Baseline</th><th scope="col">Change</th></tr></thead>
            <tbody>
              {#each MODEL_CLASSES as label}
                {@const delta = row.state === 'building_baseline' ? null : change(row, label)}
                <tr>
                  <th scope="row">{label}</th><td>{row.scored ? share(row.classes[label], row.scored) : '—'}</td>
                  <td>{delta == null ? '—' : share(row.baseline.classes[label], row.baseline.scored)}</td>
                  <td class:shift={delta != null && modelClassShift(row, label)}>{delta == null ? '—' : `${signed.format(delta)} pp`}</td>
                </tr>
              {/each}
            </tbody>
          </table>
          {#if row.state === 'building_baseline'}
            <p>Comparison needs 100 new scores on the scoring day and 1,000 same-checkpoint scores across at least 14 prior days.</p>
          {:else}
            <p>Changes of 15 percentage points or more are flagged for review. Assessing accuracy requires labeled examples.</p>
          {/if}
          {#if Object.keys(row.ticker_counts).length}
            <p>Top tickers among scored articles · {topTickers(row.ticker_counts).map(([ticker, count]) => `${ticker} ${integer.format(count)}`).join(' · ')}</p>
          {/if}
        </div>
        <div>
          <h4>Score distribution</h4>
          {#if row.scored}
            <ul class="histogram" aria-label="Scores in ten equal-width buckets">
              {#each row.score_buckets as count, index}
                <li>
                  <span>{buckets[index]}</span>
                  <span class="track" aria-hidden="true"><span class="fill" style:width={`${100 * count / row.scored}%`}></span></span>
                  <strong>{integer.format(count)}</strong>
                </li>
              {/each}
            </ul>
          {:else}
            <p>No new scores for this checkpoint on the scoring day.</p>
          {/if}
        </div>
      </div>
    </article>
  {/each}
  <details>
    <summary>How to interpret these scores</summary>
    <p>Each newly scored article counts once per checkpoint, even when it mentions several tickers. Edits and missing scores are excluded from class shares, the mean and the ten score buckets. A score of 1.00 goes in the last bucket.</p>
    <p>The baseline pools scores from the preceding 28 New York dates for the same checkpoint. A shift of at least 15 percentage points in any class warrants a review of volume and ticker mix. Measuring accuracy requires labeled articles.</p>
  </details>
</section>

<style>
  .model { min-width: 0; border: 1px solid var(--card-border); border-radius: 12px; padding: 20px 24px; background: white; }
  header, .revision { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: 6px 16px; }
  h2, h3, h4, dd, p { margin: 0; }
  h2 { font-size: 1.35rem; letter-spacing: -.025em; }
  h3, h4 { font-size: 1rem; }
  p, dt { color: var(--muted); font-size: .86rem; }
  article { border-top: 1px solid var(--rule); margin-top: 14px; padding-top: 16px; }
  code { color: var(--muted); font-size: .8rem; overflow-wrap: anywhere; }
  .verdict { background: #eff3f2; color: #475d59; padding: 4px 9px; border-radius: 5px; font-size: .85rem; }
  .verdict[data-state="review"] { background: #fff5da; color: #83500b; }
  .metrics { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin: 16px 0; }
  .metrics > div { background: #f5f8f6; border-radius: 6px; padding: 9px 11px; }
  dd { font-size: 1.15rem; font-weight: 650; }
  .distributions { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 24px; }
  h4 + p, table + p, p + p { margin-top: 6px; }
  table { width: 100%; border-collapse: collapse; margin-top: 6px; }
  th, td { border-bottom: 1px solid var(--rule); text-align: right; padding: 7px 3px; font-size: .84rem; }
  th:first-child { text-align: left; }
  thead th { color: var(--muted); font-weight: 550; }
  .shift { color: #83500b; font-weight: 750; }
  .histogram { list-style: none; padding: 0; margin: 6px 0 0; display: grid; gap: 3px; }
  .histogram li { display: grid; grid-template-columns: 90px minmax(0, 1fr) auto; gap: 7px; align-items: center; font-size: .82rem; }
  .track { background: #edf2f0; border-radius: 2px; overflow: hidden; height: 7px; }
  .fill { display: block; height: 100%; background: var(--green); }
  summary { margin-top: 14px; color: var(--green); font-size: .9rem; font-weight: 650; cursor: pointer; }
  summary:focus-visible { outline: 3px solid #216c92; outline-offset: 2px; }
  details p { margin-top: 6px; }
  @media (max-width: 700px) {
    .model { padding: 16px; }
    .metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
    .distributions { grid-template-columns: minmax(0, 1fr); gap: 16px; }
  }
</style>
