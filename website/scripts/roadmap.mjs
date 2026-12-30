// Builds ../docs/roadmap.md (gitignored) from the repository's one roadmap,
// ../ROADMAP.md: a timeline of the phases (grouped by status, each with its
// items) above the full roadmap. Run before dev and build (see package.json).
// A phase is "## Phase N: Title", a "> goal" line, "Status: <status>" and
// "- [ ] **Item**: what it does" lines; tests/test_roadmap.py checks that shape.
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const text = readFileSync(join(root, 'ROADMAP.md'), 'utf8');

const STATUSES = ['shipped', 'in progress', 'next', 'planned'];
const phases = [];
const re = /^## (Phase \d+): (.+)\n([\s\S]*?)(?=^## |(?![\s\S]))/gm;
for (const m of text.matchAll(re)) {
  const status = /^Status: (.+)$/m.exec(m[3])?.[1].trim() ?? 'planned';
  if (!STATUSES.includes(status)) throw new Error(`${m[1]}: unknown status ${status}`);
  const items = [...m[3].matchAll(/^- \[( |x)\] \*\*(.+?)\*\*/gm)].map((i) => ({
    done: i[1] === 'x',
    name: i[2],
  }));
  phases.push({ id: m[1], title: m[2].trim(), status, items });
}

// Mermaid's timeline splits on ":", and "#" and ";" start entities and comments.
const plain = (s) => s.replace(/`/g, '').replace(/[:;#]/g, ',').replace(/\s+/g, ' ').trim();
const label = (s) => s.charAt(0).toUpperCase() + s.slice(1);

const timeline = ['```mermaid', 'timeline'];
for (const status of STATUSES) {
  const group = phases.filter((p) => p.status === status);
  if (!group.length) continue;
  timeline.push(`    section ${label(status)}`);
  for (const p of group) {
    const items = p.items.map((i) => `${i.done ? '✓ ' : ''}${plain(i.name)}`);
    timeline.push(`        ${p.id} · ${plain(p.title)} : ${items.join(' : ')}`);
  }
}
timeline.push('```');

// Everything from the first phase on, with links made to work from docs/.
const body = text
  .slice(text.search(/^## Phase /m))
  .replace(/\]\(docs\//g, '](../docs/')
  .replace(/\]\(CHANGELOG\.md\)/g, '](changelog.md)');

const out = [
  '# Roadmap',
  '',
  '> What is planned for Recensio, phase by phase: the timeline, then every item and its status.',
  '>',
  '> [← Home](index.md)',
  '',
  'Built from [ROADMAP.md](../ROADMAP.md). Each item\'s design is in',
  '[docs/design/next.md](../docs/design/next.md); what each release did is in',
  'the [changelog](changelog.md).',
  '',
  '## Timeline',
  '',
  timeline.join('\n'),
  '',
  body.trimEnd(),
  '',
].join('\n');
writeFileSync(join(root, 'docs', 'roadmap.md'), out);
console.log(`roadmap.md: ${phases.length} phases, ${phases.reduce((n, p) => n + p.items.length, 0)} items`);
