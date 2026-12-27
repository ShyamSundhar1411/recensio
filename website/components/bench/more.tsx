// Claims 4 to 7 and the two reference tables of the benchmarks page, built from the same row
// primitives as figures.tsx and read from lib/benchmarks.json.
import data from '@/lib/benchmarks.json';
import { Tips } from './tips';
import {
  Axis,
  DataTable,
  Grid,
  Key,
  Note,
  Row,
  TableView,
  answerSets,
  pText,
  pairedCell,
  pct,
  pooledCell,
  pts,
  scale,
} from './figures';
import './bench.css';

const nameOf = (id: string) => data.datasets.find((d) => d.id === id)?.name ?? id;
const ci = (lo: number, hi: number) => `[${pct(lo)} – ${pct(hi)}]`;

// ---- 4. the filter alone against the store date filter

/** Claim 4: Recensio filter and the store date filter, answer accuracy with 95% intervals. */
export function FilterParityChart() {
  const x = scale(0, 1);
  const ticks = [0, 0.25, 0.5, 0.75, 1];
  const cells = answerSets.map((d) => ({ d, a: pooledCell(d.id, 'plain_rag_where'), b: pooledCell(d.id, 'plain_rag_recensio_filter'), c: pairedCell('filter_vs_oracle_filter', d.id) }));
  const ps = cells.map(({ c }) => c.p);
  return (
    <div className="bx not-prose">
      <div className="bx-legend">
        <Key kind="base">Store date filter, true end dates</Key>
        <Key kind="rec">Recensio filter</Key>
        <Key kind="ci">95% interval</Key>
      </div>
      <Tips className="mt-5">
        <div className="bx-rows has-val">
          {cells.map(({ d, a, b, c }) => (
            <Row
              key={d.id}
              label={d.name}
              value={<b>{pts(c.diff)}</b>}
              tip={[
                d.name,
                `Store date filter: ${pct(a.acc)} ${ci(a.lo, a.hi)}`,
                `Recensio filter: ${pct(b.acc)} ${ci(b.lo, b.hi)}`,
                `paired difference ${pts(c.diff)} pts [${pts(c.lo)}, ${pts(c.hi)}], ${pText(c.p)}`,
                `${c.n} paired answers`,
              ]}
            >
              <Grid ticks={ticks} x={x} />
              <line className="bx-ci is-base" x1={x(a.lo)} x2={x(a.hi)} y1="7" y2="7" />
              <circle className="bx-m is-base" cx={x(a.acc)} cy="7" r="4" />
              <line className="bx-ci is-rec" x1={x(b.lo)} x2={x(b.hi)} y1="15" y2="15" />
              <circle className="bx-m is-rec" cx={x(b.acc)} cy="15" r="4.5" />
            </Row>
          ))}
          <Axis ticks={ticks} x={x} format={(t) => `${t * 100}%`} caption="answer accuracy, pooled over three models; value: Recensio minus store filter, pts" />
        </div>
      </Tips>
      <Note>
        Both filters run on the same retriever and answer prompt; the store date filter is handed every version&apos;s true
        end date, which a real pipeline has to work out and keep correct. Pooled over {data.meta.answerers.length} models
        (n = {Math.min(...cells.map(({ c }) => c.n))}–{Math.max(...cells.map(({ c }) => c.n))} paired answers per dataset);
        95% bootstrap intervals; paired sign-flip permutation test, p from {Math.min(...ps).toFixed(2)} to{' '}
        {Math.max(...ps).toFixed(2)}.
      </Note>
      <TableView
        head={['Dataset', 'Store date filter', 'Recensio filter', 'Difference, pts [95% CI]', 'p']}
        rows={cells.map(({ d, a, b, c }) => [d.name, pct(a.acc), pct(b.acc), `${pts(c.diff)} [${pts(c.lo)}, ${pts(c.hi)}]`, pText(c.p)])}
      />
    </div>
  );
}

// ---- 5. per model

const MODEL_SYSTEMS = [
  { id: 'plain_rag', kind: 'third' as const, name: 'Plain RAG' },
  { id: 'plain_rag_where_agent', kind: 'base' as const, name: 'Agent + date-filter tool' },
  { id: 'plain_rag_recensio_agent', kind: 'rec' as const, name: 'Agent + Recensio tools' },
];

function modelCell(model: string, dataset: string, system: string) {
  const m = data.byModel.find((x) => x.model === model);
  const c = m?.cells.find((x) => x.dataset === dataset && x.system === system);
  if (!c) throw new Error(`no cell ${model} ${dataset} ${system}`);
  return c;
}

/** Claim 5: small multiples per answering model, three systems per dataset. */
export function PerModelChart() {
  const x = scale(0, 1);
  const halfWidths = data.byModel.flatMap((m) => m.cells.filter((c) => MODEL_SYSTEMS.some((s) => s.id === c.system)).map((c) => (c.hi - c.lo) / 2));
  const ticks = [0, 0.5, 1];
  return (
    <div className="bx not-prose">
      <div className="bx-legend">
        {MODEL_SYSTEMS.map((s) => (
          <Key key={s.id} kind={s.kind}>
            {s.name}
          </Key>
        ))}
      </div>
      <Tips className="mt-5">
        <div className="bx-panels is-three">
          {data.meta.answerers.map((model) => {
            const ahead = answerSets.filter((d) => modelCell(model, d.id, 'plain_rag_recensio_agent').acc > modelCell(model, d.id, 'plain_rag_where_agent').acc).length;
            const overPlain = answerSets.filter((d) => modelCell(model, d.id, 'plain_rag_recensio_agent').acc > modelCell(model, d.id, 'plain_rag').acc).length;
            return (
              <figure key={model} className="bx-panel m-0">
                <h4>{model}</h4>
                <p className="bx-panel-sub">
                  Recensio agent above plain RAG on {overPlain} of {answerSets.length}, above the date-filter agent on {ahead}
                </p>
                <div className="bx-rows">
                  {answerSets.map((d) => {
                    const cs = MODEL_SYSTEMS.map((s) => ({ s, c: modelCell(model, d.id, s.id) }));
                    return (
                      <Row
                        key={d.id}
                        label={d.name}
                        tip={[`${model} · ${d.name}`, ...cs.map(({ s, c }) => `${s.name}: ${pct(c.acc)} ${ci(c.lo, c.hi)}, n = ${c.scored}`)]}
                      >
                        <Grid ticks={ticks} x={x} />
                        {cs.map(({ s, c }) => (
                          <circle key={s.id} className={`bx-m is-${s.kind}`} cx={x(c.acc)} cy="50%" r={s.kind === 'rec' ? 5 : 4.5} />
                        ))}
                      </Row>
                    );
                  })}
                  <Axis ticks={ticks} x={x} format={(t) => `${t * 100}%`} />
                </div>
              </figure>
            );
          })}
        </div>
      </Tips>
      <Note>
        Answer accuracy per model, {data.meta.questionsPerDataset} seeded questions per dataset and model (the same questions
        for every system). A single point&apos;s 95% bootstrap interval is up to ±{Math.round(Math.max(...halfWidths) * 100)}{' '}
        points wide (on hover), so single cells are not tested here; the pooled tests are in the head-to-head above.
      </Note>
      <TableView
        head={['Model · dataset', ...MODEL_SYSTEMS.map((s) => s.name)]}
        rows={data.meta.answerers.flatMap((model) =>
          answerSets.map((d) => [`${model} · ${d.name}`, ...MODEL_SYSTEMS.map((s) => pct(modelCell(model, d.id, s.id).acc))]),
        )}
      />
    </div>
  );
}

// ---- 6. the date parser on held-out phrasings

const PARSER_KIND: Record<string, 'third' | 'base' | 'rec'> = {
  recensio_query: 'third',
  where_dateparser: 'base',
  'recensio_query@parser-fixes': 'rec',
};

/** Claim 6: the share of vague phrases resolved to a date inside the right version, two phrasing sets. */
export function ParserChart() {
  const x = scale(0, 1);
  const ticks = [0, 0.25, 0.5, 0.75, 1];
  const sets = [
    { id: 'heldout', title: 'Held-out phrasings', sub: 'written before the fixes, run once after them; not used for tuning' },
    { id: 'development', title: 'Development set', sub: 'the phrasings the 0.3.1 fixes were written against' },
  ] as const;
  const held = data.parser.heldout;
  return (
    <div className="bx not-prose">
      <div className="bx-legend">
        <Key kind="third">Recensio 0.2.4 parser</Key>
        <Key kind="base">Standard date parser</Key>
        <Key kind="rec">Recensio 0.3.1 parser</Key>
        <Key kind="ci">95% interval</Key>
      </div>
      <Tips className="mt-5">
        <div className="bx-panels is-two">
          {sets.map((set) => (
            <figure key={set.id} className="bx-panel m-0">
              <h4>{set.title}</h4>
              <p className="bx-panel-sub">{set.sub}</p>
              <div className="bx-rows has-val">
                {data.parser[set.id].map((a) => (
                  <Row
                    key={a.id}
                    label={a.name}
                    strong={a.id === 'recensio_query@parser-fixes'}
                    value={<b>{pct(a.share)}</b>}
                    tip={[
                      `${a.name} · ${set.title}`,
                      `date inside the right version: ${a.k} of ${a.n}, ${pct(a.share)} ${ci(a.lo, a.hi)}`,
                      a.p != null ? `vs the standard date parser: McNemar ${pText(a.p)}` : 'the comparison baseline',
                    ]}
                  >
                    <Grid ticks={ticks} x={x} />
                    <line className={`bx-ci is-${PARSER_KIND[a.id]}`} x1={x(a.lo)} x2={x(a.hi)} y1="50%" y2="50%" />
                    <circle className={`bx-m is-${PARSER_KIND[a.id]}`} cx={x(a.share)} cy="50%" r={a.id === 'recensio_query@parser-fixes' ? 5.5 : 4.5} />
                  </Row>
                ))}
                <Axis ticks={ticks} x={x} format={(t) => `${t * 100}%`} />
              </div>
            </figure>
          ))}
        </div>
      </Tips>
      <Note>
        Retrieval only, no answers: the share of {held[0].n} vague-time questions per set whose time phrase (&quot;ten
        years ago&quot;, &quot;before the last amendment&quot;) is read as a date that falls inside the gold version. Wilson 95%
        intervals; McNemar tests against the standard date parser. The 0.3.1 parser was measured at commit{' '}
        {data.meta.parserCommit}, whose query parser is the one released in 0.3.1, on {data.meta.parserRunDate}. Its 100% on
        the development set is the set it was tuned on; the held-out figure is the one to read.
      </Note>
      <TableView
        head={['Parser · set', 'Resolved', 'Share [95% CI]', 'vs standard parser']}
        rows={sets.flatMap((set) =>
          data.parser[set.id].map((a) => [`${a.name} · ${set.title}`, `${a.k} of ${a.n}`, `${pct(a.share)} ${ci(a.lo, a.hi)}`, a.p != null ? pText(a.p) : '–']),
        )}
      />
    </div>
  );
}

// ---- 7. judge agreement

const LABEL_NAME: Record<string, string> = { CORRECT: 'Correct', PARTIAL: 'Partial', WRONG: 'Wrong' };

/** Claim 7: the judge-1 × judge-2 label confusion, shaded by the share of each judge-1 row. */
export function JudgeChart() {
  const { labels, counts, pairs, agreement, kappa } = data.judgeMatrix;
  const rowTotals = counts.map((r) => r.reduce((a, b) => a + b, 0));
  const off = (i: number, j: number) => (i === j ? 0 : counts[i][j]);
  const disagree = labels.reduce((a, _, i) => a + labels.reduce((b, __, j) => b + off(i, j), 0), 0);
  const p = labels.indexOf('PARTIAL');
  const viaPartial = labels.reduce((a, _, i) => a + (i === p ? 0 : off(i, p) + off(p, i)), 0);
  return (
    <div className="bx not-prose">
      <div className="bx-judges">
        <Tips>
          <div className="bx-cm" role="table" aria-label="Judge 1 label by judge 2 label">
            <div className="bx-cm-corner" role="columnheader">
              <span>judge 1 ↓</span>
              <span>judge 2 →</span>
            </div>
            {labels.map((l) => (
              <div key={l} className="bx-cm-h" role="columnheader">
                {LABEL_NAME[l]}
              </div>
            ))}
            {labels.map((a, i) => (
              <div key={a} className="bx-cm-row" role="row">
                <div className="bx-cm-h is-row" role="rowheader">
                  {LABEL_NAME[a]}
                </div>
                {labels.map((b, j) => {
                  const share = counts[i][j] / rowTotals[i];
                  const tip = [
                    `judge 1 ${LABEL_NAME[a]}, judge 2 ${LABEL_NAME[b]}`,
                    `${counts[i][j].toLocaleString('en-US')} answers`,
                    `${pct(share)} of judge 1's ${LABEL_NAME[a].toLowerCase()} labels`,
                  ];
                  return (
                    <div
                      key={b}
                      role="cell"
                      tabIndex={0}
                      data-tip={tip.join('\n')}
                      aria-label={tip.join('; ')}
                      className={`bx-cm-cell ${share >= 0.5 ? 'is-hi' : ''} ${i === j ? 'is-diag' : ''}`}
                      style={{ background: `color-mix(in oklab, var(--bx-base) ${Math.round(share * 100)}%, var(--bx-surface))` }}
                    >
                      <b>{counts[i][j].toLocaleString('en-US')}</b>
                      <span>{pct(share, 0)}</span>
                    </div>
                  );
                })}
              </div>
            ))}
          </div>
        </Tips>
        <dl className="bx-stats">
          <div>
            <dt>Agreement</dt>
            <dd>{pct(agreement)}</dd>
          </div>
          <div>
            <dt>Cohen&apos;s kappa</dt>
            <dd>{kappa.toFixed(3)}</dd>
          </div>
          <div>
            <dt>Labelled answers</dt>
            <dd>{pairs.toLocaleString('en-US')}</dd>
          </div>
        </dl>
      </div>
      <Note>
        Every answer that both judges labelled, on all six answer datasets; cells are shaded by the share of judge 1&apos;s
        row. {viaPartial.toLocaleString('en-US')} of the {disagree.toLocaleString('en-US')} disagreements are one step apart
        (correct or wrong against partial). Judge 1 scores the free-text sets, where partial counts as wrong; the second
        judge only checks it.
      </Note>
      <TableView
        head={['Judge 1 label', ...labels.map((l) => `Judge 2 ${LABEL_NAME[l].toLowerCase()}`)]}
        rows={labels.map((a, i) => [LABEL_NAME[a], ...counts[i].map((c) => c.toLocaleString('en-US'))])}
      />
    </div>
  );
}

// ---- reference tables

/** the datasets, as the benchmark's loaders build them */
export function DatasetsTable() {
  return (
    <div className="bx not-prose">
      <DataTable
        head={['Dataset', 'What it tests', 'Questions (retrieval)', 'Answers graded by']}
        rows={data.datasets.map((d) => {
          const n = data.retrieval.find((r) => r.dataset === d.id && r.system === 'plain_rag')?.n;
          return [d.name, d.about, n?.toLocaleString('en-US') ?? '–', d.grading];
        })}
      />
    </div>
  );
}

/** who judged whom */
export function JudgesTable() {
  return (
    <div className="bx not-prose">
      <DataTable
        head={['Answers by', 'Judge 1 (scores)', 'Judge 2 (agreement check)']}
        rows={data.meta.judgesByAnswerer.map((j) => [j.answerer, j.judges[0], j.judges[1]])}
      />
    </div>
  );
}

export { nameOf };
