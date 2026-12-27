// Manual step, not part of the build: turns the benchmark tables into the site's numbers.
//
//   bun scripts/benchmarks.mjs <path to recensio-bench/results/tables>
//
// Reads matrix_answers.json, matrix_retrieval.json, matrix_judges.json and vague_time_retrieval.json
// and keeps only aggregated numbers (no run ids, no paths). Writes lib/benchmarks.json, which the
// charts read, and refreshes the generated tables in docs/benchmarks.md between their markers.
// Both outputs are committed, because CI cannot see the benchmark folder.
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';

const dir = process.argv[2];
if (!dir) {
  console.error('usage: bun scripts/benchmarks.mjs <recensio-bench/results/tables>');
  process.exit(1);
}
const read = (name) => JSON.parse(readFileSync(join(dir, name), 'utf8'));
const round = (x, d = 4) => (x == null ? null : Math.round(x * 10 ** d) / 10 ** d);

const DATASETS = [
  { id: 'versionqa-legal', name: 'VersionQA-Legal', about: 'UK legislation versions', answers: true },
  { id: 'versionqa-software', name: 'VersionQA-Software', about: 'versioned software docs', answers: true },
  { id: 'streamingqa', name: 'StreamingQA', about: 'news over time', answers: true },
  { id: 'known-at-probe', name: 'Known-at-probe', about: 'what was known at an earlier moment', answers: false },
  { id: 'temporal-complex', name: 'Temporal-complex', about: 'temporal reasoning over versions', answers: true },
  { id: 'vague-time', name: 'Vague time', about: 'vague and relative time phrases', answers: true },
  { id: 'multi-doc', name: 'Multi-doc', about: 'questions across several documents', answers: true },
];
const ANSWER_SYSTEMS = [
  { id: 'plain_rag', name: 'Plain RAG', recensio: false },
  { id: 'filtered_dense[published-latest]', name: 'Latest-version filter', recensio: false },
  { id: 'plain_rag_where', name: 'Hand-written date filter', recensio: false },
  { id: 'plain_rag_recensio_filter', name: 'Recensio filter', recensio: true },
  { id: 'plain_rag_where_agent', name: 'Agent + date-filter tool', recensio: false },
  { id: 'plain_rag_recensio_agent', name: 'Agent + Recensio tools', recensio: true },
];
const RETRIEVAL_SYSTEMS = [
  { id: 'plain_rag', name: 'Plain RAG', recensio: false },
  { id: 'filtered_dense[published-latest]', name: 'Latest-version filter', recensio: false },
  { id: 'plain_rag_where', name: 'Hand-written date filter', recensio: false },
  { id: 'plain_rag_recensio_filter', name: 'Recensio filter', recensio: true },
  { id: 'hybrid_rag', name: 'Hybrid RAG', recensio: false },
  { id: 'filtered_hybrid[published-latest]', name: 'Hybrid + latest-version filter', recensio: false },
  { id: 'filtered_hybrid', name: 'Hybrid + hand-written date filter', recensio: false },
  { id: 'hybrid_rag_recensio[filter]', name: 'Hybrid + Recensio filter', recensio: true },
  { id: 'hybrid_rag_recensio', name: 'Hybrid + Recensio fusion', recensio: true },
];
const MODELS = [
  { id: 'openrouter-meta-llama-llama-3.1-8b-instruct', name: 'Llama 3.1 8B' },
  { id: 'openrouter-qwen-qwen3.5-9b', name: 'Qwen 3.5 9B' },
  { id: 'openrouter-google-gemini-3.5-flash-lite', name: 'Gemini 3.5 Flash-Lite' },
];
const answerSets = DATASETS.filter((d) => d.answers);

const answers = read('matrix_answers.json');
const retrieval = read('matrix_retrieval.json');
const judges = read('matrix_judges.json');
const vague = read('vague_time_retrieval.json');

const pooled = [];
for (const d of answerSets)
  for (const s of ANSWER_SYSTEMS) {
    const c = answers.pooled[`${d.id}|${s.id}`];
    pooled.push({
      dataset: d.id,
      system: s.id,
      acc: round(c.accuracy),
      lo: round(c.ci95[0]),
      hi: round(c.ci95[1]),
      scored: c.scored,
      pOracle: round(c.p_vs_oracle_filter, 6),
      pAgent: round(c.p_vs_filter_agent, 6),
    });
  }

const byModel = MODELS.map((m) => ({
  model: m.name,
  cells: answerSets.flatMap((d) =>
    ANSWER_SYSTEMS.map((s) => {
      const c = answers.cells[`${d.id}|${m.id}|${s.id}`];
      return { dataset: d.id, system: s.id, acc: round(c.accuracy), scored: c.scored, rows: c.rows };
    }),
  ),
}));

const cells = Object.values(answers.cells);
const pairs = Object.values(judges).reduce((a, j) => a + j.pairs, 0);
const weighted = (key) => Object.values(judges).reduce((a, j) => a + j[key] * j.pairs, 0) / pairs;

const ret = [];
for (const d of DATASETS)
  for (const s of RETRIEVAL_SYSTEMS) {
    const r = retrieval[`${d.id}|${s.id}`];
    if (!r) continue; // the oracle filter has no end dates to use on known-at-probe
    ret.push({
      dataset: d.id,
      system: s.id,
      rank1Correct: round(r.rank1_correct),
      rank1Stale: round(r.rank1_stale),
      ctxStale: round(r.ctx_stale),
      n: r.n,
    });
  }

const vt = vague.table;
const out = {
  meta: {
    recensio: vague.recensio_ref,
    embedding: 'BAAI/bge-small-en-v1.5',
    k: 10,
    questionsPerDataset: 100,
    answerers: MODELS.map((m) => m.name),
    answersTotal: cells.reduce((a, c) => a + c.rows, 0),
    unscored: cells.reduce((a, c) => a + (c.rows - c.scored), 0),
    judges: { pairs, agreement: round(weighted('agreement'), 3), kappa: round(weighted('kappa'), 3) },
  },
  datasets: DATASETS,
  answerSystems: ANSWER_SYSTEMS,
  retrievalSystems: RETRIEVAL_SYSTEMS,
  pooled,
  byModel,
  retrieval: ret,
  vagueDates: {
    recensio: { share: round(vt.recensio_query.all.date_ok.p), n: vt.recensio_query.all.date_ok.n },
    dateparser: { share: round(vt.where_dateparser.all.date_ok.p), n: vt.where_dateparser.all.date_ok.n },
    p: round(vt.recensio_query.all.mcnemar_date_ok.p, 6),
  },
};

const here = new URL('..', import.meta.url).pathname;
writeFileSync(join(here, 'lib/benchmarks.json'), `${JSON.stringify(out, null, 1)}\n`);

// ---- the generated Markdown tables in docs/benchmarks.md
const pct = (x) => (x == null ? '–' : (x * 100).toFixed(1));
const head = (sets) => `| System | ${sets.map((d) => d.name).join(' | ')} |\n|---|${sets.map(() => '---:').join('|')}|`;

const pooledTable = [
  head(answerSets),
  ...ANSWER_SYSTEMS.map((s) => {
    const row = answerSets.map((d) => {
      const c = pooled.find((p) => p.dataset === d.id && p.system === s.id);
      const marks = `${c.pOracle != null && c.pOracle < 0.05 ? '\\*' : ''}${c.pAgent != null && c.pAgent < 0.05 ? '†' : ''}`;
      return `${pct(c.acc)}${marks} [${pct(c.lo)}, ${pct(c.hi)}]`;
    });
    return `| ${s.name} | ${row.join(' | ')} |`;
  }),
].join('\n');

const retrievalTable = [
  head(DATASETS),
  ...RETRIEVAL_SYSTEMS.map((s) => {
    const row = DATASETS.map((d) => {
      const r = ret.find((x) => x.dataset === d.id && x.system === s.id);
      return r ? `${pct(r.rank1Correct)} / ${pct(r.rank1Stale)} / ${pct(r.ctxStale)}` : '–';
    });
    return `| ${s.name} | ${row.join(' | ')} |`;
  }),
].join('\n');

const modelTables = byModel
  .map((m) =>
    [
      `### ${m.model}`,
      '',
      head(answerSets),
      ...ANSWER_SYSTEMS.map((s) => {
        const row = answerSets.map((d) => {
          const c = m.cells.find((x) => x.dataset === d.id && x.system === s.id);
          return c.scored < c.rows ? `${pct(c.acc)} (${c.scored})` : pct(c.acc);
        });
        return `| ${s.name} | ${row.join(' | ')} |`;
      }),
    ].join('\n'),
  )
  .join('\n\n');

const docPath = join(here, '../docs/benchmarks.md');
let doc = readFileSync(docPath, 'utf8');
for (const [name, body] of Object.entries({ pooled: pooledTable, retrieval: retrievalTable, models: modelTables })) {
  const re = new RegExp(`(<!-- bench:${name} -->)[\\s\\S]*?(<!-- /bench:${name} -->)`);
  if (!re.test(doc)) throw new Error(`docs/benchmarks.md has no bench:${name} markers`);
  doc = doc.replace(re, `$1\n\n${body}\n\n$2`);
}
writeFileSync(docPath, doc);
console.log(`wrote lib/benchmarks.json and the tables in docs/benchmarks.md (${pooled.length} answer cells, ${ret.length} retrieval cells)`);
