import { readdirSync, readFileSync } from 'node:fs';

export function readSnapshot() {
  const directory = new URL('../data/processed/', import.meta.url);
  const names = readdirSync(directory)
    .filter(name => /^news_with_sentiment(?:\.\d{4}-\d{2})?\.json$/.test(name)).sort();
  if (!names.includes('news_with_sentiment.json')) throw new Error('Missing base news archive');
  const snapshot = {};
  for (const name of names) {
    const month = JSON.parse(readFileSync(new URL(name, directory), 'utf8'));
    for (const [id, row] of Object.entries(month)) {
      if (Object.hasOwn(snapshot, id)) throw new Error('Duplicate news ID ' + id);
      snapshot[id] = row;
    }
  }
  return snapshot;
}
