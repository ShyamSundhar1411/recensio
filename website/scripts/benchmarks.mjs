// Manual step, not part of the build: turns the benchmark tables into the site's numbers.
//
//   bun scripts/benchmarks.mjs <path to recensio-bench/results/tables>
//
// Reads matrix_answers.json, matrix_retrieval.json, matrix_judges.json, vague_time_retrieval.json and
// site_series.json (intervals, paired retrieval tests and the density sweep, from the benchmark's
// scripts/site_series.py), plus this repo's benchmarks/perf/results/results.json (the latency
// benchmark), and keeps only aggregated numbers (no run ids, no paths). Writes lib/benchmarks.json, which the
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
const round = (x, d = 6) => (x == null ? null : Math.round(x * 10 ** d) / 10 ** d);

// descriptions as in the benchmark's loaders (recbench/datasets); grading as stored in the answer rows
const DATASETS = [
  { id: 'versionqa-legal', name: 'VersionQA-Legal', about: 'UK legislation, point-in-time versions with real dates (public VersionQA release)', grading: 'an LLM judge; a second checks it', answers: true },
  { id: 'versionqa-software', name: 'VersionQA-Software', about: 'versioned software documentation; versions in release order on surrogate dates (public VersionQA release)', grading: 'an LLM judge; a second checks it', answers: true },
  { id: 'streamingqa', name: 'StreamingQA', about: 'news articles, questions asked at dates in 2020 (DeepMind StreamingQA, a seeded subset)', grading: 'an LLM judge; a second checks it', answers: true },
  { id: 'known-at-probe', name: 'Known-at-probe', about: 'retroactive amendments where the record changed after the date it is about; built from VersionQA-Legal', grading: 'retrieval only', answers: false },
  { id: 'temporal-complex', name: 'Temporal-complex', about: 'questions a single date filter cannot answer (spans over versions, durations, changes); built from VersionQA-Legal', grading: 'program', answers: true },
  { id: 'vague-time', name: 'Vague time', about: 'vague and relative time phrases resolved from a stated today; built from VersionQA-Legal', grading: 'program', answers: true },
  { id: 'multi-doc', name: 'Multi-doc', about: 'questions about 2 to 16 documents at once; built from VersionQA-Legal', grading: 'program, partial credit', answers: true },
];
const ANSWER_SYSTEMS = [
  { id: 'plain_rag', name: 'Plain RAG', recensio: false },
  { id: 'filtered_dense[published-latest]', name: 'Latest-version filter', recensio: false },
  { id: 'plain_rag_where', name: 'Store date filter', recensio: false },
  { id: 'plain_rag_recensio_filter', name: 'Recensio filter', recensio: true },
  { id: 'plain_rag_where_agent', name: 'Agent + date-filter tool', recensio: false },
  { id: 'plain_rag_recensio_agent', name: 'Agent + Recensio tools', recensio: true },
];
const RETRIEVAL_SYSTEMS = [
  { id: 'plain_rag', name: 'Plain RAG', recensio: false },
  { id: 'filtered_dense[published-latest]', name: 'Latest-version filter', recensio: false },
  { id: 'plain_rag_where', name: 'Store date filter', recensio: false },
  { id: 'plain_rag_recensio_filter', name: 'Recensio filter', recensio: true },
  { id: 'hybrid_rag', name: 'Hybrid RAG', recensio: false },
  { id: 'filtered_hybrid[published-latest]', name: 'Hybrid + latest-version filter', recensio: false },
  { id: 'filtered_hybrid', name: 'Hybrid + store date filter', recensio: false },
  { id: 'hybrid_rag_recensio[filter]', name: 'Hybrid + Recensio filter', recensio: true },
  { id: 'hybrid_rag_recensio', name: 'Hybrid + Recensio fusion', recensio: true },
];
const MODELS = [
  { id: 'openrouter-meta-llama-llama-3.1-8b-instruct', name: 'Llama 3.1 8B' },
  { id: 'openrouter-qwen-qwen3.5-9b', name: 'Qwen 3.5 9B' },
  { id: 'openrouter-google-gemini-3.5-flash-lite', name: 'Gemini 3.5 Flash-Lite' },
];
const answerSets = DATASETS.filter((d) => d.answers);
const JUDGE_NAMES = {
  'openrouter:meta-llama/llama-3.3-70b-instruct': 'Llama 3.3 70B',
  'openrouter:qwen/qwen3.5-9b': 'Qwen 3.5 9B',
  'openrouter:google/gemini-3.5-flash-lite': 'Gemini 3.5 Flash-Lite',
};

const answers = read('matrix_answers.json');
const retrieval = read('matrix_retrieval.json');
const judges = read('matrix_judges.json');
const vague = read('vague_time_retrieval.json');
const site = read('site_figures.json');
const heldout = read('vague_time_heldout_retrieval.json');
const devset = read('vague_time_parser_fixes.json');
const series = read('site_series.json');
const perfRaw = JSON.parse(readFileSync(new URL('../../benchmarks/perf/results/results.json', import.meta.url), 'utf8'));
const camel = { rank1_correct: 'rank1Correct', rank1_stale: 'rank1Stale', ctx_stale: 'ctxStale' };
const ci = (c) => ({ k: c.k, n: c.n, mean: round(c.mean), lo: round(c.lo), hi: round(c.hi) });
const metricsOf = (cell) => Object.fromEntries(Object.entries(camel).map(([k, v]) => [v, ci(cell[k])]));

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
      // the paired figures' p (pairs in a fixed order) for the two comparisons the figures show
      pOracle: round(
        s.id === 'plain_rag_recensio_filter' ? site.paired[`filter_vs_oracle_filter|${d.id}`].p : c.p_vs_oracle_filter,
        6,
      ),
      pAgent: round(
        s.id === 'plain_rag_recensio_agent' ? site.paired[`agent_vs_filter_agent|${d.id}`].p : c.p_vs_filter_agent,
        6,
      ),
    });
  }

const byModel = MODELS.map((m) => ({
  model: m.name,
  cells: answerSets.flatMap((d) =>
    ANSWER_SYSTEMS.map((s) => {
      const c = answers.cells[`${d.id}|${m.id}|${s.id}`];
      return {
        dataset: d.id,
        system: s.id,
        acc: round(c.accuracy),
        lo: round(c.ci95[0]),
        hi: round(c.ci95[1]),
        scored: c.scored,
        rows: c.rows,
      };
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
      // k, n and a 95% Wilson interval per metric (site_series.py)
      ci: metricsOf(series.retrieval[`${d.id}|${s.id}`]),
    });
  }

// paired per-question differences, pooled over the answerers (scripts/site_figures.py)
const paired = Object.values(site.paired).map((r) => ({
  comparison: r.comparison,
  dataset: r.dataset,
  n: r.n,
  diff: round(r.diff),
  lo: round(r.ci95[0]),
  hi: round(r.ci95[1]),
  p: round(r.p, 6),
}));

// the date read from a vague phrase falls in the right version: development and held-out phrasings
const PARSERS = [
  { id: 'recensio_query', name: 'Recensio 0.2.4 parser' },
  { id: 'where_dateparser', name: 'Standard date parser' },
  { id: 'recensio_query@parser-fixes', name: 'Recensio 0.3.1 parser' },
];
const parserSet = (t) =>
  PARSERS.map((a) => {
    const c = t.table[a.id].all;
    return { id: a.id, name: a.name, k: c.date_ok.k, n: c.date_ok.n, share: round(c.date_ok.p), lo: round(c.date_ok.lo), hi: round(c.date_ok.hi), p: round(c.mcnemar_date_ok?.p ?? null, 8) };
  });

// the Recensio filter minus a baseline, per question, on retrieval (site_series.py)
const retrievalPaired = Object.entries(series.retrieval_paired).map(([key, r]) => {
  const [comparison, dataset, metric] = key.split('|');
  return { comparison, dataset, metric: camel[metric], n: r.n, diff: round(r.diff), lo: round(r.lo), hi: round(r.hi), p: round(r.p, 8) };
});

// stale context as versions accumulate: the density sweep (site_series.py)
const DENSITY_SYSTEMS = ['plain_rag', 'hybrid_rag', 'plain_rag_where', 'filtered_hybrid', 'plain_rag_recensio_filter'];
const density = series.density
  .filter((r) => DENSITY_SYSTEMS.includes(r.system))
  .map((r) => ({ dataset: r.dataset, set: r.set, system: r.system, recensio: r.recensio, versions: r.n_versions, ...metricsOf(r) }));
const densityDates = [...new Set(series.density.map((r) => r.started))].sort();

// date resolution by question type, and each Recensio parser minus the standard parser
const parserTypes = [];
const parserPaired = [];
for (const [set, t] of [['heldout', heldout], ['development', devset]]) {
  for (const a of PARSERS)
    for (const [category, c] of Object.entries(t.table[a.id]))
      parserTypes.push({ set, parser: a.id, category, k: c.date_ok.k, n: c.date_ok.n, share: round(c.date_ok.p), lo: round(c.date_ok.lo), hi: round(c.date_ok.hi), p: round(c.mcnemar_date_ok?.p ?? null, 8) });
  for (const [key, r] of Object.entries(series.parser_paired)) {
    const [s, arm, category] = key.split('|');
    if (s === set) parserPaired.push({ set, parser: arm, category, n: r.n, diff: round(r.diff), lo: round(r.lo), hi: round(r.hi), p: round(r.p, 8) });
  }
}

// latency as the corpus grows: benchmarks/perf/results/results.json, medians and p95 over the timed queries
const PERF_METHODS = [
  { id: 'chroma.raw', name: 'Chroma, no filter' },
  { id: 'chroma.where', name: "Store's own date filter" },
  { id: 'wrap.pushdown', name: 'wrap, pushdown' },
  { id: 'wrap.post_filter', name: 'wrap, post-filter' },
  { id: 'wrap.fusion', name: 'wrap, fusion' },
  { id: 'ledger.search', name: 'Ledger.search' },
];
const perfSizes = Object.keys(perfRaw.sizes).sort((a, b) => Number(a) - Number(b));
const m = perfRaw.machine;
const perf = {
  generated: perfRaw.generated,
  recensio: `${m.packages.recensio} (${m.recensio_git})`,
  machine: `${m.cpu}, ${m.cores} cores, ${m.ram_gb} GB; ${m.os}; Python ${m.python}; chromadb ${m.packages.chromadb}`,
  queries: perfRaw.config.queries,
  k: perfRaw.config.k,
  sizes: perfSizes.map((s) => ({ target: Number(s), records: perfRaw.sizes[s].records })),
  methods: PERF_METHODS.map((p) => ({
    ...p,
    p50: perfSizes.map((s) => perfRaw.sizes[s].search[p.id].p50_ms),
    p95: perfSizes.map((s) => perfRaw.sizes[s].search[p.id].p95_ms),
    n: perfSizes.map((s) => perfRaw.sizes[s].search[p.id].n),
  })),
};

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
    // from the cells' manifests (scripts/site_figures.py in the benchmark)
    runDates: site.provenance.started,
    recensioCommit: site.provenance.recensio.map((r) => `${r.ref} (${r.commit})`).join(', '),
    machine: site.provenance.machines.map((m) => `${m.chip}, ${m.cpus} cores, ${m.memory_gb} GB`).join('; '),
    judgesByAnswerer: MODELS.map((m) => ({
      answerer: m.name,
      judges: site.provenance.judges[m.id].map((j) => JUDGE_NAMES[j] ?? j),
    })),
    parserCommit: '39ca162',
    parserRunDate: '2026-12-27',
  },
  datasets: DATASETS,
  answerSystems: ANSWER_SYSTEMS,
  retrievalSystems: RETRIEVAL_SYSTEMS,
  pooled,
  byModel,
  retrieval: ret,
  paired,
  judgeMatrix: {
    labels: site.judges.labels,
    counts: site.judges.rows_judge1_cols_judge2,
    pairs: site.judges.pairs,
    agreement: round(site.judges.agreement, 4),
    kappa: round(site.judges.kappa, 4),
  },
  parser: { development: parserSet(devset), heldout: parserSet(heldout) },
  retrievalPaired,
  density: { dates: [densityDates[0], densityDates.at(-1)], refs: { recensio: 'v0.2.3', baselines: 'v0.2.2' }, points: density },
  parserTypes,
  parserPaired,
  perf,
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

// the headline for GitHub readers; on the site the summary tiles replace it
const pc = (comparison, d) => paired.find((x) => x.comparison === comparison && x.dataset === d);
const signed = (x) => `${x >= 0 ? '+' : '−'}${Math.abs(x * 100).toFixed(1)}`;
const rr = (s, d) => ret.find((x) => x.system === s && x.dataset === d);
const plainR1 = DATASETS.map((d) => rr('plain_rag', d.id).rank1Stale);
const recMax = Math.max(...DATASETS.flatMap((d) => [rr('plain_rag_recensio_filter', d.id).rank1Stale, rr('plain_rag_recensio_filter', d.id).ctxStale]));
const lifts = answerSets.map((d) => pc('agent_vs_plain_rag', d.id));
const h2h = answerSets.map((d) => ({ d, c: pc('agent_vs_filter_agent', d.id) }));
const parity = answerSets.map((d) => pc('filter_vs_oracle_filter', d.id));
const summary = [
  `- **${pct(recMax)}% stale passages with the Recensio filter**, at rank 1 and in the top ${out.meta.k}, on all ${DATASETS.length} datasets; plain RAG ranks one first on ${pct(Math.min(...plainR1))}% to ${pct(Math.max(...plainR1))}% of questions.`,
  `- **${signed(Math.min(...lifts.map((l) => l.diff)))} to ${signed(Math.max(...lifts.map((l) => l.diff)))} points** of answer accuracy for Agent + Recensio tools over plain RAG, on all ${answerSets.length} answer datasets (paired permutation test, each p ${lifts.every((l) => l.p < 0.001) ? '< 0.001' : '≥ 0.001 on some'}).`,
  `- **Against an agent with a date-filter tool:** significantly better on ${h2h
    .filter(({ c }) => c.p < 0.05 && c.diff > 0)
    .map(({ d, c }) => `${d.name} (${signed(c.diff)})`)
    .join(', ')}; no significant difference on ${h2h
    .filter(({ c }) => c.p >= 0.05)
    .map(({ d, c }) => `${d.name} (${signed(c.diff)})`)
    .join(', ')}.`,
  `- **The filter alone** is within ${Math.max(...parity.map((c) => Math.abs(c.diff) * 100)).toFixed(1)} points of a store date filter given true end dates on every answer dataset; ${parity.every((c) => c.p >= 0.05) ? 'no difference is significant' : 'some differences are significant'}.`,
].join('\n');

const datasetsTable = [
  '| Dataset | What it tests | Questions (retrieval) | Answers graded by |',
  '|---|---|---:|---|',
  ...DATASETS.map((d) => `| ${d.name} | ${d.about} | ${rr('plain_rag', d.id).n} | ${d.grading} |`),
].join('\n');
const judgeTable = [
  '| Answers by | Judge 1 (scores) | Judge 2 (agreement check) |',
  '|---|---|---|',
  ...out.meta.judgesByAnswerer.map((j) => `| ${j.answerer} | ${j.judges[0]} | ${j.judges[1]} |`),
].join('\n');

const docPath = join(here, '../docs/benchmarks.md');
let doc = readFileSync(docPath, 'utf8');
for (const [name, body] of Object.entries({ summary, datasets: datasetsTable, 'judge-table': judgeTable, pooled: pooledTable, retrieval: retrievalTable, models: modelTables })) {
  const re = new RegExp(`(<!-- bench:${name} -->)[\\s\\S]*?(<!-- /bench:${name} -->)`);
  if (!re.test(doc)) throw new Error(`docs/benchmarks.md has no bench:${name} markers`);
  doc = doc.replace(re, `$1\n\n${body}\n\n$2`);
}
writeFileSync(docPath, doc);
console.log(`wrote lib/benchmarks.json and the tables in docs/benchmarks.md (${pooled.length} answer cells, ${ret.length} retrieval cells)`);
