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
    const dividend = 'https://investor.apple.com/dividend-history/';
    assert.deepEqual(links(), ['https://developer.apple.com/news/?id=qtzr82f0', dividend]);
    assert.equal(document.querySelector('select').value, 'AAPL');
    assert.equal(document.querySelector('input').value, '2026-05-12');
    function checkCitations(count) {
      const citations = document.querySelectorAll('.brief a');
      assert.equal(citations.length, count);
      for (const citation of citations) assert.ok(document.querySelector(citation.hash));
    }
    checkCitations(2);
    async function change(selector, value, event) {
      const input = document.querySelector(selector);
      input.value = value;
      input.dispatchEvent(new Event(event, { bubbles: true }));
      await new Promise(resolve => setTimeout(resolve, 0));
    }
    await change('input', '2026-05-11', 'input');
    assert.deepEqual(links(), [dividend]);
    checkCitations(1);
    await change('select', 'BRK-B', 'change');
    assert.match(document.querySelector('main').textContent, /No articles in the public sample for BRK-B/);
    assert.deepEqual(links(), []);
    checkCitations(0);
    await change('input', '', 'input');
    assert.match(document.querySelector('main').textContent, /Choose a publication cutoff/);
  } finally {
    dom.window.close();
  }
});
