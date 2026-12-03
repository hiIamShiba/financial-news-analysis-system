import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import { JSDOM } from 'jsdom';

test('built Pages replay filters headlines, citations, and publisher links together', async () => {
  const dist = new URL('../dist/', import.meta.url);
  const html = await readFile(new URL('index.html', dist), 'utf8');
  const dom = new JSDOM(html, { runScripts: 'outside-only', url: 'https://replay.example/' });
  const { document, Event } = dom.window;
  try {
    const script = document.querySelector('script[type="module"]').getAttribute('src');
    dom.window.eval(await readFile(new URL(script.slice(1), dist), 'utf8'));
    const links = () => [...document.querySelectorAll('article a')].map(a => a.href);
    const rows = Object.entries(JSON.parse(await readFile(
      new URL('../../data/demo/company_announcements.json', import.meta.url), 'utf8'
    )));
    const dates = rows.map(([, row]) => row.pubDate).sort();
    const symbols = [...new Set(rows.flatMap(([, row]) => row.affected_tickers))].sort();
    assert.deepEqual([...document.querySelectorAll('option')].map(o => o.value), symbols);
    assert.equal(document.querySelector('input').value, dates.at(-1));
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
    }
    function checkCompany(symbol, cutoff) {
      const company = rows.filter(([, row]) => row.affected_tickers.includes(symbol));
      const expected = company.filter(([, row]) => row.pubDate <= cutoff)
        .sort(([idA, a], [idB, b]) => b.pubDate.localeCompare(a.pubDate) || idA.localeCompare(idB))
        .slice(0, 10);
      assert.deepEqual(links(), expected.map(([, row]) => row.link));
      assert.equal(document.querySelector('input').value, cutoff);
      const status = document.querySelector('[role="status"]').textContent;
      assert.ok(status.includes(`${expected.length} of ${company.length} shown`));
      const headlines = [...new Set(expected.map(([, row]) => row.title))].slice(0, 3);
      checkCitations(expected.filter(([, row]) => headlines.includes(row.title)).map(([id]) => id));
    }
    for (const symbol of symbols) {
      await change('select', symbol, 'change');
      checkCompany(symbol, dates.at(-1));
    }
    await change('select', 'AAPL', 'change');
    await change('input', '2026-05-12', 'input');
    checkCompany('AAPL', '2026-05-12');
    const bulletin = 'https://developer.apple.com/news/?id=qtzr82f0';
    assert.ok(links().includes(bulletin));
    await change('input', '2026-05-11', 'input');
    checkCompany('AAPL', '2026-05-11');
    assert.ok(!links().includes(bulletin));
    await change('select', 'NVDA', 'change');
    checkCompany('NVDA', '2026-05-11');
    assert.ok(links().length > 0);
    await change('input', '2000-01-01', 'input');
    assert.match(document.querySelector('main').textContent, /No articles in the public sample for NVDA/);
    assert.deepEqual(links(), []);
    checkCitations([]);
    await change('input', '', 'input');
    assert.match(document.querySelector('main').textContent, /Choose a publication cutoff/);
  } finally {
    dom.window.close();
  }
});
