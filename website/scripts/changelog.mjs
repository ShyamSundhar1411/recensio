// Builds ../docs/changelog.md (gitignored) from the repository's one changelog,
// ../CHANGELOG.md: a release timeline (each release's date, version, headline (the
// "> ..." line under its heading) and the first sentence of its "Why") above the
// full entries. Run before dev and build (see
// package.json). Every release entry has "### Why", "### API changes" and
// "### Changes"; the publish workflow refuses a tag whose entry lacks them.
import { readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const text = readFileSync(join(root, 'CHANGELOG.md'), 'utf8');

const releases = [];
const re = /^## \[(\d+\.\d+\.\d+)\] - (\d{4}-\d{2}-\d{2})\n([\s\S]*?)(?=^## \[|(?![\s\S]))/gm;
for (const m of text.matchAll(re)) {
  const why = /### Why\n\n([\s\S]*?)(?=\n### |\n## |$)/.exec(m[3]);
  const first = why ? why[1].replace(/\s+/g, ' ').trim().split(/(?<=\.)\s/)[0] : '';
  const headline = /^> (.+)$/m.exec(m[3]);
  releases.push({ version: m[1], date: m[2], why: first, headline: headline ? headline[1] : first });
}

const cell = (s) => s.replace(/\|/g, '\\|');
const plain = (s) => s.replace(/`/g, '').replace(/[:;#]/g, ',').replace(/\s+/g, ' ').trim();
const short = (s, n = 70) => (s.length > n ? `${s.slice(0, n - 1).trimEnd()}…` : s);

const oldestFirst = [...releases].reverse();
const timeline = [
  '```mermaid',
  'timeline',
  ...oldestFirst.map((r) => `    ${r.version} : ${short(plain(r.headline), 48)}`),
  '```',
].join('\n');
const table = [
  '| Date | Version | What | Why |',
  '|---|---|---|---|',
  ...releases.map(
    (r) =>
      `| ${r.date} | [${r.version}](#${r.version.replace(/\./g, '')}---${r.date}) | ${cell(r.headline)} | ${cell(r.why)} |`,
  ),
].join('\n');

const [head, ...rest] = text.split(/^## \[Unreleased\]\n/m);
const body = rest.join('').replace(/^\s+/, '');
const frontmatter =
  '---\ndescription: Every Recensio release, newest first, with what changed, why, and any API changes, above a release timeline.\n---\n\n';
const out = `${frontmatter}${head.trimEnd()}\n\n## Release timeline\n\n${timeline}\n\n${table}\n\n${body}`;
writeFileSync(join(root, 'docs', 'changelog.md'), out);
console.log(`changelog.md: ${releases.length} releases`);
