import { defineConfig } from 'vite';
import { svelte } from '@sveltejs/vite-plugin-svelte';
import { readSnapshot } from './snapshot.js';
import { createHash } from 'node:crypto';

const snapshot = readSnapshot();
const rows = Object.entries(snapshot)
  .map(([id, { title, summary, pubDate, publisher, link, affected_tickers, sentiment, sentiment_score }]) =>
    ({ id, title, summary, pubDate, publisher, link, affected_tickers, sentiment, sentiment_score }))
  .sort((a, b) => b.pubDate.localeCompare(a.pubDate) || a.id.localeCompare(b.id));

const companies = new Map();
for (const { affected_tickers, ...article } of rows) {
  for (const ticker of affected_tickers) {
    if (!companies.has(ticker)) companies.set(ticker, []);
    companies.get(ticker).push(article);
  }
}
const assets = new Map();
const coverage = {};
for (const [ticker, articles] of companies) {
  const months = new Map();
  for (const article of articles) {
    const month = article.pubDate.slice(0, 7);
    if (!months.has(month)) months.set(month, []);
    months.get(month).push(article);
  }
  const paths = [];
  for (const [month, records] of months) {
    const source = JSON.stringify(records);
    const hash = createHash('sha256').update(source).digest('hex').slice(0, 16);
    const path = `news/${ticker}-${month}-${hash}.json`;
    assets.set(path, source);
    paths.push(path);
  }
  coverage[ticker] = { paths, count: articles.length, first: articles.at(-1).pubDate, last: articles[0].pubDate };
}

export default defineConfig({
  define: {
    __REPLAY__: JSON.stringify({ count: rows.length, first: rows.at(-1).pubDate, last: rows[0].pubDate, coverage }),
  },
  plugins: [svelte(), {
    name: 'replay-data',
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const source = assets.get(req.url.split('?')[0].slice(1));
        if (!source) return next();
        res.setHeader('Content-Type', 'application/json');
        res.end(source);
      });
    },
    generateBundle() {
      for (const [fileName, source] of assets) this.emitFile({ type: 'asset', fileName, source });
    },
  }],
});
