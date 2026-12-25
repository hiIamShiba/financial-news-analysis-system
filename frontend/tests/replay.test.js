import { readSnapshot } from '../snapshot.js';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import test from 'node:test';
import { JSDOM } from 'jsdom';

const dist = new URL('../dist/', import.meta.url);
const replayUrl = 'http://replay.test/?view=replay';

async function mountReplay(t, url = replayUrl) {
  const html = await readFile(new URL('index.html', dist), 'utf8');
  const dom = new JSDOM(html, { runScripts: 'outside-only', url });
  const { window } = dom;
  const { document } = window;
  t.after(() => window.close());
  const script = document.querySelector('script[type="module"]').getAttribute('src');
  const fetchedPaths = [];
  const scrolledArticles = [];
  window.HTMLElement.prototype.scrollIntoView = function () { scrolledArticles.push(this.id); };
  window.fetch = async path => {
    fetchedPaths.push(String(path));
    return {
      ok: true, json: async () => JSON.parse(await readFile(new URL(path, dist), 'utf8')),
    };
  };
  async function loaded() {
    await new Promise(resolve => setTimeout(resolve, 0));
    for (let i = 0; i < 100; i++) {
      if (!document.querySelector('main').textContent.includes('Loading ')) return;
      await new Promise(resolve => setTimeout(resolve, 10));
    }
    assert.fail('Archive replay did not finish loading');
  }
  async function change(selector, value, event) {
    const input = document.querySelector(selector);
    input.value = value;
    input.dispatchEvent(new window.Event(event, { bubbles: true }));
    await loaded();
  }
  window.eval(await readFile(new URL(script.slice(1), dist), 'utf8'));
  return { window, document, fetchedPaths, scrolledArticles, loaded, change };
}

function query(url) {
  return Object.fromEntries(new URL(url).searchParams);
}

test('built Pages replay filters headlines, citations, and publisher links together', async t => {
  const { window, document, fetchedPaths, loaded, change } = await mountReplay(t);
  await loaded();
  const links = () => [...document.querySelectorAll('article a')].map(a => a.href);
  const snapshot = readSnapshot();
  const rows = Object.entries(snapshot);
  const dates = rows.map(([, row]) => row.pubDate.slice(0, 10)).sort();
  const symbols = [...new Set(rows.flatMap(([, row]) => row.affected_tickers))].sort();
  assert.deepEqual([...document.querySelectorAll('[name=ticker] option')].map(o => o.value), symbols);
  assert.equal(document.querySelector('input').value, dates.at(-1));
  // Lazy loading should fetch only the boundary month (not all historical months) for the initial ticker.
  assert.ok(fetchedPaths.length >= 1 && fetchedPaths.length < (await readdir(new URL('news/', dist))).filter(n => n.startsWith(symbols[0] + '-')).length);
  function checkCitations(expectedIds) {
    const citations = [...document.querySelectorAll('.brief a')];
    assert.deepEqual(citations.map(a => a.hash).sort(), expectedIds.map(id => '#article-' + id).sort());
    for (const citation of citations) {
      assert.ok(document.querySelector(citation.hash));
      assert.equal(citation.search, window.location.search);
    }
  }
  function checkCompany(symbol, cutoff, page = 0, sentiment = '') {
    const company = rows.filter(([, row]) => row.affected_tickers.includes(symbol));
    const counts = ['Positive', 'Neutral', 'Negative'].map(label => [
      label, company.filter(([, row]) => row.pubDate.slice(0, 10) <= cutoff && row.sentiment === label)
        .length.toLocaleString('en-US'),
    ]);
    assert.deepEqual([...document.querySelectorAll('.sentiment-counts div')].map(group =>
      [group.querySelector('dt').textContent, group.querySelector('dd').textContent]), counts);
    const matching = company.filter(([, row]) => row.pubDate.slice(0, 10) <= cutoff &&
      (!sentiment || row.sentiment === sentiment));
    const expected = matching
      .sort(([idA, a], [idB, b]) => b.pubDate.localeCompare(a.pubDate) || idA.localeCompare(idB))
      .slice(page * 10, (page + 1) * 10);
    assert.deepEqual(links(), expected.map(([, row]) => row.link));
    for (const [id, row] of expected) {
      assert.equal(document.querySelector('#article-' + id + ' .sentiment').textContent,
        `FinBERT sentiment · ${row.sentiment} (${Math.round(row.sentiment_score * 100)}% confidence)`);
    }
    assert.equal(document.querySelector('input').value, cutoff);
    assert.deepEqual(query(window.location.href), { view: 'replay', ticker: symbol, cutoff, sentiment, page: String(page + 1) });
    const status = document.querySelector('[role="status"]').textContent;
    assert.ok(status.includes(`${matching.length} matching articles`));
    const headlines = [...new Set(expected.map(([, row]) => row.title))].slice(0, 3);
    checkCitations(expected.filter(([, row]) => headlines.includes(row.title)).map(([id]) => id));
  }
  assert.ok(document.querySelector('.intro').textContent.includes(rows.length.toLocaleString('en-US')));
  const publishedIds = new Set();
  for (const symbol of symbols) {
    await change('[name=ticker]', symbol, 'change');
    checkCompany(symbol, dates.at(-1));
    const files = (await readdir(new URL('news/', dist))).filter(name => name.startsWith(symbol + '-'));
    const articles = (await Promise.all(files.map(async file =>
      JSON.parse(await readFile(new URL('news/' + file, dist), 'utf8'))))).flat();
    assert.deepEqual(articles.map(a => a.id).sort(), rows.filter(([, a]) =>
      a.affected_tickers.includes(symbol)).map(([id]) => id).sort());
    for (const article of articles) {
      assert.equal(article.sentiment, snapshot[article.id].sentiment);
      assert.equal(article.sentiment_score, snapshot[article.id].sentiment_score);
      publishedIds.add(article.id);
    }
  }
  assert.equal(publishedIds.size, rows.length);
  await change('[name=ticker]', 'AAPL', 'change');
  await change('input', '2026-05-12', 'input');
  checkCompany('AAPL', '2026-05-12');
  document.querySelector('.replay-pagination button:last-child').click();
  await new Promise(resolve => setTimeout(resolve, 0));
  checkCompany('AAPL', '2026-05-12', 1);
  for (const label of ['Positive', 'Neutral', 'Negative']) {
    await change('[name=sentiment]', label, 'change');
    checkCompany('AAPL', '2026-05-12', 0, label);
    document.querySelector('.replay-pagination button:last-child').click();
    await new Promise(resolve => setTimeout(resolve, 0));
    checkCompany('AAPL', '2026-05-12', 1, label);
  }
  await change('input', '2026-05-11', 'input');
  checkCompany('AAPL', '2026-05-11', 0, 'Negative');
  await change('[name=ticker]', 'NVDA', 'change');
  checkCompany('NVDA', '2026-05-11', 0, 'Negative');
  await change('[name=sentiment]', '', 'change');
  checkCompany('NVDA', '2026-05-11');
  assert.ok(links().length > 0);
  await change('input', '2000-01-01', 'input');
  assert.match(document.querySelector('main').textContent, /No articles for NVDA/);
  checkCompany('NVDA', '2000-01-01');
  assert.deepEqual(links(), []);
  checkCitations([]);
  await change('input', '', 'input');
  assert.equal(document.querySelector('.sentiment-counts'), null);
  assert.match(document.querySelector('main').textContent, /Choose a publication cutoff/);
});

test('replay citation URLs restore the cutoff, filtered page, and article focus after loading', async t => {
  const first = await mountReplay(t, `${replayUrl}&ticker=AAPL&cutoff=2026-05-12&page=1#article-140274049`);
  assert.equal(first.document.getElementById('article-140274049'), null);
  await first.loaded();
  assert.equal(first.document.querySelector('input').value, '2026-05-12');
  assert.equal(first.document.activeElement.id, 'article-140274049');
  assert.deepEqual(first.scrolledArticles, ['article-140274049']);
  assert.equal(first.fetchedPaths.length, 1);
  assert.match(first.fetchedPaths[0], /AAPL-2026-05-/);

  await first.change('[name=sentiment]', 'Negative', 'change');
  assert.equal(first.window.location.hash, '');
  assert.equal(first.document.querySelector('.replay-target'), null);
  first.document.querySelector('.replay-pagination button:last-child').click();
  await first.loaded();
  const citation = first.document.querySelector('.brief a');
  assert.deepEqual(query(citation.href), {
    view: 'replay', ticker: 'AAPL', cutoff: '2026-05-12', sentiment: 'Negative', page: '2',
  });
  citation.click();
  for (let i = 0; i < 100 && first.document.activeElement.id !== citation.hash.slice(1); i++) {
    await new Promise(resolve => setTimeout(resolve, 10));
  }
  assert.equal(first.window.location.href, citation.href);
  assert.equal(first.document.activeElement.id, citation.hash.slice(1));

  const reopened = await mountReplay(t, first.window.location.href);
  await reopened.loaded();
  assert.equal(reopened.document.querySelector('[name=ticker]').value, 'AAPL');
  assert.equal(reopened.document.querySelector('input').value, '2026-05-12');
  assert.equal(reopened.document.querySelector('[name=sentiment]').value, 'Negative');
  assert.match(reopened.document.querySelector('.replay-pagination span').textContent, /Page 2 of/);
  assert.equal(reopened.document.activeElement.id, citation.hash.slice(1));
  assert.deepEqual(reopened.scrolledArticles, [citation.hash.slice(1)]);

  first.document.querySelector('.replay-pagination button:first-child').click();
  await first.loaded();
  assert.equal(first.window.location.hash, '');
  assert.equal(query(first.window.location.href).page, '1');
});

test('replay handles malformed query options and keeps a cleared cutoff after reopening', async t => {
  const invalid = await mountReplay(t,
    `${replayUrl}&ticker=constructor&cutoff=2026-02-30&sentiment=up&page=1e3#article-%`);
  await invalid.loaded();
  const ticker = invalid.document.querySelector('[name=ticker] option').value;
  const latest = invalid.document.querySelector('input').value;
  assert.match(latest, /^\d{4}-\d{2}-\d{2}$/);
  assert.notEqual(latest, '2026-02-30');
  assert.deepEqual(query(invalid.window.location.href), { view: 'replay', ticker, cutoff: latest, sentiment: '', page: '1' });
  assert.ok(invalid.document.querySelector('article'));
  assert.deepEqual(invalid.scrolledArticles, []);

  const outOfRange = await mountReplay(t, `${replayUrl}&ticker=AAPL&cutoff=2000-01-01&page=2`);
  await outOfRange.loaded();
  assert.equal(query(outOfRange.window.location.href).page, '1');
  assert.match(outOfRange.document.querySelector('main').textContent, /No articles for AAPL/);
  assert.deepEqual(outOfRange.fetchedPaths, []);

  await invalid.change('input', '', 'input');
  assert.equal(invalid.window.location.hash, '');
  const blank = await mountReplay(t, invalid.window.location.href);
  await blank.loaded();
  assert.equal(blank.document.querySelector('input').value, '');
  assert.match(blank.document.querySelector('main').textContent, /Choose a publication cutoff/);
  assert.deepEqual(blank.fetchedPaths, []);
});
