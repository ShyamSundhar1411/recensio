// Builds the docs site's Roadmap page from the repository's one roadmap, ../ROADMAP.md:
// lib/roadmap.json (the phases, their items and the ideas inbox, which the RoadmapBoard
// component draws) and ../docs/roadmap.md (the page around the board). Both are generated
// before dev and build (see package.json) and gitignored.
// A phase is "## Phase N: Title", a "> goal" line, "Status: <status>" and
// "- [ ] **Item**: what it does" lines; tests/test_roadmap.py checks that shape.
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..', '..');
const text = readFileSync(join(root, 'ROADMAP.md'), 'utf8');

const STATUSES = ['shipped', 'in progress', 'next', 'planned'];
// github-slugger, as the docs headings get: lower case, punctuation dropped, spaces to dashes
const slug = (s) => s.toLowerCase().replace(/[^\p{L}\p{N}\s-]/gu, '').replace(/\s/g, '-');
// inline code and bold as plain text: the board renders text, not Markdown
const plain = (s) => s.replace(/`([^`]+)`/g, '$1').replace(/\*\*([^*]+)\*\*/g, '$1').trim();
const sentence = (s) => (s ? `${s.charAt(0).toUpperCase()}${s.slice(1)}${/[.!?]$/.test(s) ? '' : '.'}` : s);

const phases = [];
const re = /^## Phase (\d+): (.+)\n([\s\S]*?)(?=^## |(?![\s\S]))/gm;
for (const m of text.matchAll(re)) {
  const status = /^Status: (.+)$/m.exec(m[3])?.[1].trim() ?? 'planned';
  if (!STATUSES.includes(status)) throw new Error(`Phase ${m[1]}: unknown status "${status}"`);
  const title = m[2].trim();
  phases.push({
    number: Number(m[1]),
    title,
    goal: plain(/^> (.+)$/m.exec(m[3])?.[1] ?? ''),
    status,
    design: `/docs/design/next#${slug(`Phase ${m[1]}: ${title}`)}`,
    items: [...m[3].matchAll(/^- \[( |x)\] \*\*(.+?)\*\*:?\s*(.*)$/gm)].map((i) => ({
      name: plain(i[2]),
      text: sentence(plain(i[3])),
      done: i[1] === 'x',
    })),
  });
}
if (!phases.length) throw new Error('ROADMAP.md: no phases found');

const inboxBody = /^## Ideas inbox\n([\s\S]*?)(?=^## |(?![\s\S]))/m.exec(text)?.[1] ?? '';
const inbox = [...inboxBody.matchAll(/^- (.+)$/gm)]
  .map((i) => plain(i[1]))
  .filter((i) => i && i !== '(empty)');

writeFileSync(join(here, '..', 'lib', 'roadmap.json'), `${JSON.stringify({ phases, inbox }, null, 2)}\n`);

const page = `# Roadmap

> What is planned for Recensio, phase by phase, and where each phase stands.
>
> [← Home](index.md)

<!-- roadmap:board -->

## How the roadmap works

The roadmap lives in one file, [ROADMAP.md](../ROADMAP.md); this page is drawn
from it on every build. A phase ships as one or more releases, and an item is
checked when its release is out: the [changelog](changelog.md) says what each
release did. How every item is meant to work, and the decisions still open, are
in [the next phases](design/next.md). New ideas wait in the inbox until they are
placed in a phase.
`;
writeFileSync(join(root, 'docs', 'roadmap.md'), page);

const items = phases.reduce((n, p) => n + p.items.length, 0);
console.log(`roadmap: ${phases.length} phases, ${items} items, ${inbox.length} ideas`);
