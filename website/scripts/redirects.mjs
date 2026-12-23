// After `next build`: small pages at the old MkDocs addresses that forward to the new ones,
// so links already published (the PyPI README, for one) keep working.
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const base = '/recensio';
const moves = {
  'concepts': 'docs/concepts',
  'integration': 'docs/integration',
  'retrieval': 'docs/retrieval',
  'storage': 'docs/storage',
  'agents': 'docs/agents',
  'evaluation': 'docs/evaluation',
  'query': 'docs/query',
  'development': 'docs/development',
};
for (const page of ['ledger', 'model', 'segmenters', 'versions', 'retrieval', 'graph', 'filters', 'sinks', 'stores', 'retention', 'agents', 'adapters']) {
  moves[`reference/${page}`] = `docs/reference/${page}`;
}

for (const [from, to] of Object.entries(moves)) {
  const target = `${base}/${to}/`;
  const dir = join('out', from);
  mkdirSync(dir, { recursive: true });
  writeFileSync(
    join(dir, 'index.html'),
    `<!doctype html><meta charset="utf-8"><title>Moved</title><link rel="canonical" href="${target}"><meta http-equiv="refresh" content="0; url=${target}"><a href="${target}">${target}</a>\n`,
  );
}
console.log(`wrote ${Object.keys(moves).length} redirects`);
