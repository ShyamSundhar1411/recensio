// Shared pieces of the benchmark figures: formatting, the row primitives the judge figure uses, the
// tables and the headline tiles. Nothing is computed here beyond formatting lib/benchmarks.json.
import type { ReactNode } from 'react';
import data from '@/lib/benchmarks.json';
import './bench.css';

export const answerSets = data.datasets.filter((d) => d.answers);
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
export function TableView({ head, rows, caption, summary = 'Show as a table' }: { head: string[]; rows: ReactNode[][]; caption?: string; summary?: string }) {
  return (
    <details className="bx-table">
      <summary>{summary}</summary>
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
