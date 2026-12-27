// The benchmark charts: server-rendered SVG and HTML from lib/benchmarks.json, with hover
// tooltips from <Tips>. The numbers come from scripts/benchmarks.mjs; nothing is computed here
// beyond formatting.
import data from '@/lib/benchmarks.json';
import { Tips } from './tips';
import { HeadToHeadChart, HeadlineFigure, LiftChart, StaleChart, pText, pct, pooledCell } from './figures';
import './bench.css';

export { pct, pooledCell, retrievalCell } from './figures';

type System = { id: string; name: string; recensio: boolean };
const answerSets = data.datasets.filter((d) => d.answers);
const nameOf = (id: string) => data.datasets.find((d) => d.id === id)?.name ?? id;


function Legend({ ci = true }: { ci?: boolean }) {
  return (
    <div className="bx-legend">
      <span>
        <i className="bx-key is-rec" aria-hidden /> Recensio
      </span>
      <span>
        <i className="bx-key is-base" aria-hidden /> Baseline
      </span>
      {ci ? (
        <span>
          <i className="bx-key is-ci" aria-hidden /> 95% interval
        </span>
      ) : null}
    </div>
  );
}

const W = 360;
const LABEL = 150;
const X0 = LABEL + 8;
const X1 = W - 10;
const ROW = 22;
const TOP = 4;
const x = (v: number) => X0 + v * (X1 - X0);

function Panel({ dataset }: { dataset: string }) {
  const systems = data.answerSystems as System[];
  const plotH = systems.length * ROW;
  const H = TOP + plotH + 22;
  return (
    <figure className="bx-panel m-0">
      <h4>{nameOf(dataset)}</h4>
      <svg viewBox={`0 0 ${W} ${H}`} role="img" aria-label={`Answer accuracy on ${nameOf(dataset)}`}>
        {[0, 0.25, 0.5, 0.75, 1].map((t) => (
          <g key={t}>
            <line className="bx-gridline" x1={x(t)} x2={x(t)} y1={TOP} y2={TOP + plotH} />
            {t % 0.5 === 0 ? (
              <text className="bx-tick" x={x(t)} y={TOP + plotH + 15} textAnchor={t === 0 ? 'start' : t === 1 ? 'end' : 'middle'}>
                {t * 100}%
              </text>
            ) : null}
          </g>
        ))}
        {systems.map((s, i) => {
          const c = pooledCell(dataset, s.id);
          const cy = TOP + i * ROW + ROW / 2;
          const color = s.recensio ? 'var(--bx-rec)' : 'var(--bx-base)';
          const tests = [
            s.id !== 'plain_rag_where' && c.pOracle != null ? `vs store date filter: ${pText(c.pOracle)}` : null,
            c.pAgent != null ? `vs agent + date-filter tool: ${pText(c.pAgent)}` : null,
          ].filter(Boolean);
          const tip = [
            `${s.name} · ${nameOf(dataset)}`,
            `${pct(c.acc)} correct  [${pct(c.lo)} – ${pct(c.hi)}]`,
            `${c.scored} scored answers`,
            ...tests,
          ].join('\n');
          return (
            <g key={s.id} className="bx-row" data-tip={tip} tabIndex={0} aria-label={tip.replace(/\n/g, '; ')}>
              <rect className="bx-hit" x={0} y={cy - ROW / 2} width={W} height={ROW} rx={4} />
              <text className={`bx-label ${s.recensio ? 'is-rec' : ''}`} x={0} y={cy + 3.8}>
                {s.name}
              </text>
              <line className="bx-whisker" x1={x(c.lo)} x2={x(c.hi)} y1={cy} y2={cy} stroke={color} strokeOpacity={0.55} />
              <circle
                cx={x(c.acc)}
                cy={cy}
                r={s.recensio ? 5 : 4}
                fill={s.recensio ? color : 'var(--bx-surface)'}
                stroke={s.recensio ? 'var(--bx-surface)' : color}
                strokeWidth={2}
              />
            </g>
          );
        })}
      </svg>
    </figure>
  );
}

function PooledTable() {
  return (
    <details className="bx-table">
      <summary>Show as a table</summary>
      <div className="bx-scroll">
        <table>
          <thead>
            <tr>
              <th>System</th>
              {answerSets.map((d) => (
                <th key={d.id}>{d.name}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.answerSystems.map((s) => (
              <tr key={s.id}>
                <td>{s.name}</td>
                {answerSets.map((d) => {
                  const c = pooledCell(d.id, s.id);
                  return (
                    <td key={d.id}>
                      {pct(c.acc)} <span className="text-fd-muted-foreground">[{(c.lo * 100).toFixed(1)}, {(c.hi * 100).toFixed(1)}]</span>
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  );
}

/** Answer accuracy by system, one small panel per answer dataset: dots with 95% whiskers. */
export function AnswerChart({ table = true }: { table?: boolean }) {
  return (
    <div className="bx not-prose">
      <Legend />
      <Tips className="mt-5">
        <div className="bx-panels">
          {answerSets.map((d) => (
            <Panel key={d.id} dataset={d.id} />
          ))}
        </div>
      </Tips>
      <p className="mt-4 text-[12.5px] leading-relaxed text-fd-muted-foreground">
        Share of correct answers, pooled over {data.meta.answerers.join(', ')}; {data.meta.questionsPerDataset} seeded
        questions per dataset and model. Hover a row for the interval and tests.
      </p>
      {table ? <div className="mt-3">{<PooledTable />}</div> : null}
    </div>
  );
}

/** The docs' entry point: `<!-- benchmark:answers -->` in docs/benchmarks.md becomes this. */
export function BenchmarkFigure({ chart }: { chart: string }) {
  if (chart === 'summary') return <HeadlineFigure />;
  if (chart === 'stale') return <StaleChart />;
  if (chart === 'lift') return <LiftChart />;
  if (chart === 'head-to-head') return <HeadToHeadChart />;
  if (chart === 'answers') return <AnswerChart />;
  throw new Error(`unknown benchmark figure: ${chart}`);
}
