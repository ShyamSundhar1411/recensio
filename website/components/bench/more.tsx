// The judge agreement figure and the two reference tables of the benchmarks page, built from the same row
// primitives as figures.tsx and read from lib/benchmarks.json.
import data from '@/lib/benchmarks.json';
import { Tips } from './tips';
import { DataTable, Note, TableView, pct } from './figures';
import './bench.css';

const nameOf = (id: string) => data.datasets.find((d) => d.id === id)?.name ?? id;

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
