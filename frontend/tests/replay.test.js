import { readSnapshot } from '../snapshot.js';
import assert from 'node:assert/strict';
import { readFile, readdir } from 'node:fs/promises';
import test from 'node:test';
import { JSDOM } from 'jsdom';

test('built Pages replay filters headlines, citations, and publisher links together', async () => {
  const dist = new URL('../dist/', import.meta.url);
  const html = await readFile(new URL('index.html', dist), 'utf8');
  const dom = new JSDOM(html, { runScripts: 'outside-only', url: 'http://replay.test/?view=replay' });
  const { document, Event } = dom.window;
  try {
    const script = document.querySelector('script[type="module"]').getAttribute('src');
    const fetchedPaths = [];
    dom.window.fetch = async path => {
      fetchedPaths.push(String(path));
      return {
        ok: true, json: async () => JSON.parse(await readFile(new URL(path, dist), 'utf8')),
      };
    };
    async function loaded() {
      for (let i = 0; i < 100 && document.querySelector('main').textContent.includes('Loading '); i++)
        await new Promise(resolve => setTimeout(resolve, 10));
    }
    dom.window.eval(await readFile(new URL(script.slice(1), dist), 'utf8'));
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
      for (const citation of citations) assert.ok(document.querySelector(citation.hash));
    }
    async function change(selector, value, event) {
      const input = document.querySelector(selector);
      input.value = value;
      input.dispatchEvent(new Event(event, { bubbles: true }));
      await new Promise(resolve => setTimeout(resolve, 0));
      await loaded();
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
  } finally {
    dom.window.close();
  }
});
