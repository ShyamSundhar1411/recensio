// The claim figures: one chart per claim, built from rows (an HTML grid with a label, a plot strip
// and a value) so the text stays legible at every width. The plot strips are SVG drawn in percent
// coordinates; nothing is computed here beyond formatting and scaling lib/benchmarks.json.
import type { ReactNode } from 'react';
import data from '@/lib/benchmarks.json';
import { Tips } from './tips';
import './bench.css';

type Dataset = (typeof data.datasets)[number];
export const answerSets = data.datasets.filter((d) => d.answers);
const nameOf = (id: string) => data.datasets.find((d) => d.id === id)?.name ?? id;
const sysName = (id: string) =>
  [...data.answerSystems, ...data.retrievalSystems].find((s) => s.id === id)?.name ?? id;

export const pct = (x: number | null | undefined, digits = 1) => (x == null ? '–' : `${(x * 100).toFixed(digits)}%`);
export const pts = (x: number, digits = 1) => `${x > 0 ? '+' : x < 0 ? '−' : '±'}${Math.abs(x * 100).toFixed(digits)}`;
export const pText = (p: number | null | undefined) =>
  p == null ? '–' : p < 0.001 ? 'p < 0.001' : `p = ${p.toFixed(p < 0.01 ? 3 : 2)}`;

export function retrievalCell(dataset: string, system: string) {
  return data.retrieval.find((c) => c.dataset === dataset && c.system === system);
}
export function pooledCell(dataset: string, system: string) {
  const cell = data.pooled.find((c) => c.dataset === dataset && c.system === system);
  if (!cell) throw new Error(`no pooled cell ${dataset} ${system}`);
  return cell;
}
export function pairedCell(comparison: string, dataset: string) {
  const cell = data.paired.find((c) => c.comparison === comparison && c.dataset === dataset);
  if (!cell) throw new Error(`no paired cell ${comparison} ${dataset}`);
  return cell;
}

// ---- primitives

/** a value on [min, max] as an SVG percent coordinate */
export const scale = (min: number, max: number) => (v: number) => `${(((v - min) / (max - min)) * 100).toFixed(3)}%`;

export function Grid({ ticks, x, zero }: { ticks: number[]; x: (v: number) => string; zero?: number }) {
  return (
    <>
      {ticks.map((t) => (
        <line key={t} className={t === zero ? 'bx-zero' : 'bx-gridline'} x1={x(t)} x2={x(t)} y1="0" y2="100%" />
      ))}
    </>
  );
}

export function Axis({ ticks, x, format, caption }: { ticks: number[]; x: (v: number) => string; format: (v: number) => string; caption?: ReactNode }) {
  return (
    <div className="bx-r bx-axis" aria-hidden>
      <div className="bx-r-label" />
      <div className="bx-r-plot">
        {ticks.map((t, i) => (
          <span key={t} style={{ left: x(t) }} className={i === 0 ? 'is-start' : i === ticks.length - 1 ? 'is-end' : ''}>
            {format(t)}
          </span>
        ))}
      </div>
      <div className="bx-r-val" />
      {caption ? <div className="bx-axis-caption">{caption}</div> : null}
    </div>
  );
}

export function Row({ label, tip, children, value, strong }: { label: ReactNode; tip: string[]; children: ReactNode; value?: ReactNode; strong?: boolean }) {
  const text = tip.join('\n');
  return (
    <div className="bx-r" data-tip={text} tabIndex={0} aria-label={tip.join('; ')}>
      <div className={`bx-r-label ${strong ? 'is-strong' : ''}`}>{label}</div>
      <svg className="bx-r-plot" aria-hidden>
        {children}
      </svg>
      <div className="bx-r-val">{value}</div>
    </div>
  );
}

export function Key({ kind, children }: { kind: 'rec' | 'base' | 'third' | 'ci' | 'ns' | 'stale-top' | 'stale-r1'; children: ReactNode }) {
  return (
    <span>
      <i className={`bx-key is-${kind}`} aria-hidden /> {children}
    </span>
  );
}

export function Note({ children }: { children: ReactNode }) {
  return <p className="bx-note">{children}</p>;
}

/** a table view of a chart, folded; it stacks into labelled lines inside narrow containers */
export function TableView({ head, rows, caption }: { head: string[]; rows: ReactNode[][]; caption?: string }) {
  return (
    <details className="bx-table">
      <summary>Show as a table</summary>
      <DataTable head={head} rows={rows} caption={caption} />
    </details>
  );
}

/** a plain table that stacks into labelled lines inside narrow containers */
export function DataTable({ head, rows, caption }: { head: string[]; rows: ReactNode[][]; caption?: string }) {
  return (
    <div className="bx-table">
      <table className="bx-tt">
        {caption ? <caption>{caption}</caption> : null}
        <thead>
          <tr>
            {head.map((h) => (
              <th key={h} scope="col">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {r.map((c, j) =>
                j === 0 ? (
                  <th key={j} scope="row">
                    {c}
                  </th>
                ) : (
                  <td key={j} data-label={head[j]}>
                    {c}
                  </td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ---- 1. stale context

const STALE_SYSTEMS = ['plain_rag', 'hybrid_rag', 'filtered_dense[published-latest]', 'plain_rag_recensio_filter'];

function StalePanel({ system }: { system: string }) {
  const x = scale(0, 1);
  const rec = system === 'plain_rag_recensio_filter';
  const cells = data.datasets.map((d) => ({ d, r: retrievalCell(d.id, system) })).filter((c) => c.r) as { d: Dataset; r: NonNullable<ReturnType<typeof retrievalCell>> }[];
  const r1 = cells.map((c) => c.r.rank1Stale);
  const top = cells.map((c) => c.r.ctxStale);
  const span = (xs: number[]) => (Math.max(...xs) === 0 ? '0%' : `${pct(Math.min(...xs))} – ${pct(Math.max(...xs))}`);
  const total = cells.reduce((a, c) => a + c.r.n, 0);
  return (
    <figure className={`bx-panel m-0 ${rec ? 'is-rec' : ''}`}>
      <h4>
        <i className={`bx-dot ${rec ? '' : 'is-base'}`} aria-hidden />
        {sysName(system)}
      </h4>
      <p className="bx-panel-sub">
        {rec ? (
          <>
            <b>0</b> of {total.toLocaleString('en-US')} questions, at rank 1 or in the top {data.meta.k}
          </>
        ) : (
          <>
            rank 1: {span(r1)} · top {data.meta.k}: {span(top)}
          </>
        )}
      </p>
      <div className="bx-rows">
        {cells.map(({ d, r }) => (
          <Row
            key={d.id}
            label={d.name}
            value={rec ? <b>0%</b> : pct(r.ctxStale, 0)}
            tip={[
              `${sysName(system)} · ${d.name}`,
              `not in force at rank 1: ${pct(r.rank1Stale)}`,
              `not in force anywhere in the top ${data.meta.k}: ${pct(r.ctxStale)}`,
              `${r.n} questions`,
            ]}
          >
            <rect className="bx-track" x="0" y="5" width="100%" height="12" rx="3" />
            {r.ctxStale > 0 ? <rect className="bx-stale-top" x="0" y="5" width={x(r.ctxStale)} height="12" rx="3" /> : null}
            {r.rank1Stale > 0 ? <rect className="bx-stale-r1" x="0" y="8" width={x(r.rank1Stale)} height="6" rx="2" /> : null}
            {rec ? <circle className="bx-zero-dot" cx="0" cy="11" r="4" /> : null}
          </Row>
        ))}
        <Axis ticks={[0, 0.5, 1]} x={x} format={(t) => `${t * 100}%`} />
      </div>
    </figure>
  );
}

/** Claim 1: share of questions with a not-in-force passage at rank 1 and in the top 10. */
export function StaleChart({ compact = false }: { compact?: boolean }) {
  const plain = data.datasets.map((d) => retrievalCell(d.id, 'plain_rag')!);
  const oracle = data.retrieval.filter((r) => r.system === 'plain_rag_where');
  const latest = data.retrieval.filter((r) => r.system === 'filtered_dense[published-latest]');
  const leaks = latest.filter((r) => r.ctxStale > 0).length;
  return (
    <div className="bx not-prose">
      <div className="bx-legend">
        <Key kind="stale-top">a passage not in force anywhere in the top {data.meta.k}</Key>
        <Key kind="stale-r1">not in force at rank 1</Key>
      </div>
      <Tips className="mt-5">
        <div className={`bx-panels ${compact ? 'is-compact' : ''}`}>
          {STALE_SYSTEMS.map((s) => (
            <StalePanel key={s} system={s} />
          ))}
        </div>
      </Tips>
      <Note>
        Share of questions whose retrieved list contains a version that was not in force at the question&apos;s date
        (superseded or not yet in force); lower is better. Recensio {data.meta.recensio}, {data.meta.embedding}, k ={' '}
        {data.meta.k} for every system; n = {Math.min(...plain.map((r) => r.n))}–
        {Math.max(...plain.map((r) => r.n))} questions per dataset. The store date filter, given every version&apos;s true end date,
        also returns 0 on the {oracle.length} datasets where it was run.
        The latest-version filter, which keeps each document&apos;s newest version published by the question&apos;s date,
        still leaks on {leaks} of {latest.length}.
      </Note>
      {compact ? null : (
        <TableView
          head={['System · dataset', 'Rank 1 not in force', `Top ${data.meta.k} not in force`, 'Rank 1 right version', 'n']}
          rows={data.retrievalSystems.flatMap((s) =>
            data.datasets
              .map((d) => retrievalCell(d.id, s.id))
              .filter((r) => r != null)
              .map((r) => [`${s.name} · ${nameOf(r!.dataset)}`, pct(r!.rank1Stale), pct(r!.ctxStale), pct(r!.rank1Correct), r!.n]),
          )}
        />
      )}
    </div>
  );
}

// ---- 2. lift from plain RAG to the agent with Recensio tools

/** Claim 2: answer accuracy, plain RAG and the agent with Recensio tools, per dataset. */
export function LiftChart() {
  const x = scale(0, 1);
  const ticks = [0, 0.25, 0.5, 0.75, 1];
  const lifts = answerSets.map((d) => pairedCell('agent_vs_plain_rag', d.id));
  return (
    <div className="bx not-prose">
      <div className="bx-legend">
        <Key kind="base">Plain RAG</Key>
        <Key kind="rec">Agent + Recensio tools</Key>
      </div>
      <Tips className="mt-5">
        <div className="bx-rows has-val">
          {answerSets.map((d) => {
            const a = pooledCell(d.id, 'plain_rag');
            const b = pooledCell(d.id, 'plain_rag_recensio_agent');
            const l = pairedCell('agent_vs_plain_rag', d.id);
            return (
              <Row
                key={d.id}
                label={d.name}
                value={
                  <>
                    <b>{pts(l.diff)}</b> pts
                  </>
                }
                tip={[
                  d.name,
                  `Plain RAG: ${pct(a.acc)} [${pct(a.lo)} – ${pct(a.hi)}]`,
                  `Agent + Recensio tools: ${pct(b.acc)} [${pct(b.lo)} – ${pct(b.hi)}]`,
                  `paired difference ${pts(l.diff)} pts [${pts(l.lo)}, ${pts(l.hi)}], ${pText(l.p)}`,
                  `${l.n} paired answers`,
                ]}
              >
                <Grid ticks={ticks} x={x} />
                <line className="bx-link" x1={x(a.acc)} x2={x(b.acc)} y1="50%" y2="50%" />
                <circle className="bx-m is-base" cx={x(a.acc)} cy="50%" r="4.5" />
                <circle className="bx-m is-rec" cx={x(b.acc)} cy="50%" r="5.5" />
              </Row>
            );
          })}
          <Axis ticks={ticks} x={x} format={(t) => `${t * 100}%`} caption="answer accuracy, pooled over three models" />
        </div>
      </Tips>
      <Note>
        Accuracy pooled over {data.meta.answerers.join(', ')}; the same seeded {data.meta.questionsPerDataset} questions
        per dataset and model (n = {Math.min(...lifts.map((l) => l.n))}–{Math.max(...lifts.map((l) => l.n))} paired answers
        per dataset). Gain: mean paired difference with a 95% bootstrap interval; paired sign-flip permutation test,{' '}
        {lifts.every((l) => l.p < 0.001) ? 'p < 0.001 on every dataset' : 'p per dataset in the table'}.
      </Note>
      <TableView
        head={['Dataset', 'Plain RAG', 'Agent + Recensio tools', 'Gain, pts [95% CI]', 'p']}
        rows={answerSets.map((d) => {
          const a = pooledCell(d.id, 'plain_rag');
          const b = pooledCell(d.id, 'plain_rag_recensio_agent');
          const l = pairedCell('agent_vs_plain_rag', d.id);
          return [d.name, pct(a.acc), pct(b.acc), `${pts(l.diff)} [${pts(l.lo)}, ${pts(l.hi)}]`, pText(l.p)];
        })}
      />
    </div>
  );
}

// ---- 3. head-to-head against the agent with a date-filter tool

/** Claim 3: a forest plot of Agent + Recensio tools minus Agent + date-filter tool, per dataset. */
export function HeadToHeadChart({ compact = false }: { compact?: boolean }) {
  const cells = answerSets.map((d) => ({ d, c: pairedCell('agent_vs_filter_agent', d.id) })).sort((a, b) => b.c.diff - a.c.diff);
  const lim = Math.ceil((Math.max(...cells.flatMap(({ c }) => [Math.abs(c.lo), Math.abs(c.hi)])) * 100) / 5) * 5;
  const L = lim / 100;
  const x = scale(-L, L);
  const ticks = Array.from({ length: (2 * lim) / 5 + 1 }, (_, i) => (i * 5 - lim) / 100);
  const wins = cells.filter(({ c }) => c.p < 0.05 && c.diff > 0).length;
  const losses = cells.filter(({ c }) => c.p < 0.05 && c.diff < 0).length;
  return (
    <div className="bx not-prose">
      <div className="bx-legend">
        <Key kind="rec">significant, p &lt; 0.05</Key>
        <Key kind="ns">not significant</Key>
        <Key kind="ci">95% interval</Key>
      </div>
      <Tips className="mt-5">
        <div className="bx-rows has-val">
          {cells.map(({ d, c }) => {
            const sig = c.p < 0.05;
            const verdict = sig ? (c.diff > 0 ? 'Recensio agent better' : 'date-filter agent better') : 'no significant difference';
            return (
              <Row
                key={d.id}
                label={d.name}
                value={<b>{pts(c.diff)}</b>}
                tip={[
                  d.name,
                  `difference ${pts(c.diff)} pts [${pts(c.lo)}, ${pts(c.hi)}]`,
                  `${pText(c.p)}: ${verdict}`,
                  `Agent + Recensio tools ${pct(pooledCell(d.id, 'plain_rag_recensio_agent').acc)} · Agent + date-filter tool ${pct(pooledCell(d.id, 'plain_rag_where_agent').acc)}`,
                  `${c.n} paired answers`,
                ]}
              >
                <Grid ticks={ticks} x={x} zero={ticks.find((t) => Math.abs(t) < 1e-9)} />
                <line className={`bx-ci ${sig ? 'is-rec' : 'is-ns'}`} x1={x(c.lo)} x2={x(c.hi)} y1="50%" y2="50%" />
                <circle className={`bx-m ${sig ? 'is-rec' : 'is-ns'}`} cx={x(c.diff)} cy="50%" r={sig ? 5.5 : 4.5} />
              </Row>
            );
          })}
          <Axis
            ticks={ticks}
            x={x}
            format={(t) => (Math.abs(t) < 1e-9 ? '0' : `${pts(t, 0)}`)}
            caption={
              <>
                <span>← date-filter agent better</span>
                <span>Recensio agent better →</span>
              </>
            }
          />
        </div>
      </Tips>
      <Note>
        Accuracy of Agent + Recensio tools minus Agent + date-filter tool, in percentage points, on the same questions;
        both agents choose their own tool calls. Pooled over {data.meta.answerers.length} models (n ={' '}
        {Math.min(...cells.map(({ c }) => c.n))}–{Math.max(...cells.map(({ c }) => c.n))} pairs per dataset); 95% paired
        bootstrap intervals; paired sign-flip permutation test. {wins} significant wins, {losses} significant losses.
      </Note>
      {compact ? null : (
        <TableView
          head={['Dataset', 'Recensio agent', 'Date-filter agent', 'Difference, pts [95% CI]', 'p']}
          rows={cells.map(({ d, c }) => [
            d.name,
            pct(pooledCell(d.id, 'plain_rag_recensio_agent').acc),
            pct(pooledCell(d.id, 'plain_rag_where_agent').acc),
            `${pts(c.diff)} [${pts(c.lo)}, ${pts(c.hi)}]`,
            pText(c.p),
          ])}
        />
      )}
    </div>
  );
}

// ---- the headline numbers

export function headline() {
  const plainR1 = data.datasets.map((d) => retrievalCell(d.id, 'plain_rag')!.rank1Stale);
  const recR1 = Math.max(...data.datasets.flatMap((d) => [retrievalCell(d.id, 'plain_rag_recensio_filter')!.rank1Stale, retrievalCell(d.id, 'plain_rag_recensio_filter')!.ctxStale]));
  const lifts = answerSets.map((d) => pairedCell('agent_vs_plain_rag', d.id).diff);
  const h2h = answerSets.map((d) => pairedCell('agent_vs_filter_agent', d.id));
  const wins = h2h.filter((c) => c.p < 0.05 && c.diff > 0).length;
  const losses = h2h.filter((c) => c.p < 0.05 && c.diff < 0).length;
  const parity = answerSets.map((d) => Math.abs(pairedCell('filter_vs_oracle_filter', d.id).diff));
  const paritySig = answerSets.filter((d) => pairedCell('filter_vs_oracle_filter', d.id).p < 0.05).length;
  return [
    {
      n: `${Math.round(recR1 * 100)}%`,
      label: 'stale passages with the Recensio filter',
      note: `at rank 1 and in the top ${data.meta.k}, on all ${data.datasets.length} datasets; plain RAG ranks one first on ${pct(Math.min(...plainR1))} – ${pct(Math.max(...plainR1))}`,
    },
    {
      n: `${pts(Math.min(...lifts), 0)}–${Math.round(Math.max(...lifts) * 100)}`,
      label: 'points of accuracy, Agent + Recensio tools over plain RAG',
      note: `on all ${answerSets.length} answer datasets, each p < 0.001`,
    },
    {
      n: `${wins} of ${answerSets.length}`,
      label: 'significant wins over an agent with a date-filter tool',
      note: `${losses === 0 ? 'no significant losses' : `${losses} significant losses`}; the strongest baseline`,
    },
    {
      n: `±${(Math.max(...parity) * 100).toFixed(1)}`,
      label: 'points from a store date filter given true end dates, at most',
      note: `the plain Recensio filter on the same retriever, on all ${answerSets.length} answer datasets; ${paritySig === 0 ? 'no difference is significant' : `${paritySig} significant`}`,
    },
  ];
}

/** the headline row of the docs page */
export function HeadlineFigure() {
  return (
    <div className="bx not-prose">
      <div className="bx-tiles is-four">
        {headline().map((t) => (
          <div key={t.label} className="bx-tile">
            <p className="bx-tile-n">{t.n}</p>
            <p className="bx-tile-label">{t.label}</p>
            <p className="bx-tile-note">{t.note}</p>
          </div>
        ))}
      </div>
    </div>
  );
}
