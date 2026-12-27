// The benchmark figures: the interactive explorer presets (explorer.tsx), the headline tiles and
// the server-rendered tables, all from lib/benchmarks.json. The numbers come from scripts/benchmarks.mjs; nothing is computed here
// beyond formatting.
import data from '@/lib/benchmarks.json';
import { HeadlineFigure, TableView, pct, pooledCell } from './figures';
import { DatasetsTable, JudgeChart, JudgesTable } from './more';
import { BenchmarkExplorer, DensityFigure, LatencyFigure, ProfileFigure } from './explorer';
import './bench.css';

export { pct, pooledCell, retrievalCell } from './figures';

const answerSets = data.datasets.filter((d) => d.answers);
const nameOf = (id: string) => data.datasets.find((d) => d.id === id)?.name ?? id;


function PooledTable() {
  return (
    <TableView
      summary="Answer accuracy, every system and dataset"
      head={['System', ...answerSets.map((d) => d.name)]}
      rows={data.answerSystems.map((s) => [
        s.name,
        ...answerSets.map((d) => {
          const c = pooledCell(d.id, s.id);
          return `${pct(c.acc)} [${(c.lo * 100).toFixed(1)}, ${(c.hi * 100).toFixed(1)}]`;
        }),
      ])}
    />
  );
}

/** Every retrieval cell and every pooled answer cell, as plain tables (the site's full tables). */
function FullTables() {
  return (
    <div className="bx not-prose">
      <TableView
        summary="Retrieval, every system and dataset"
        head={['System · dataset', 'Rank 1 not in force', `Top ${data.meta.k} not in force`, 'Rank 1 right version', 'n']}
        rows={data.retrievalSystems.flatMap((s) =>
          data.datasets
            .map((d) => data.retrieval.find((r) => r.dataset === d.id && r.system === s.id))
            .filter((r) => r != null)
            .map((r) => [`${s.name} · ${nameOf(r!.dataset)}`, pct(r!.rank1Stale), pct(r!.ctxStale), pct(r!.rank1Correct), r!.n]),
        )}
      />
      <PooledTable />
    </div>
  );
}

/** The docs' entry point: `<!-- benchmark:explorer -->` in docs/benchmarks.md becomes this. */
export function BenchmarkFigure({ chart }: { chart: string }) {
  if (chart === 'summary') return <HeadlineFigure />;
  if (chart === 'explorer') return <BenchmarkExplorer metric="acc" view="dataset" chart="bars" />;
  if (chart === 'stale') return <BenchmarkExplorer metric="ctxStale" view="dataset" chart="bars" />;
  if (chart === 'lift') return <BenchmarkExplorer metric="acc" view="h2h" chart="dots" systems={['agent_vs_plain_rag']} />;
  if (chart === 'head-to-head') return <BenchmarkExplorer metric="acc" view="h2h" chart="dots" systems={['agent_vs_filter_agent']} />;
  if (chart === 'filter') return <BenchmarkExplorer metric="acc" view="h2h" chart="bars" systems={['filter_vs_oracle_filter']} />;
  if (chart === 'models') return <BenchmarkExplorer metric="acc" view="model" chart="bars" dataset="versionqa-software" />;
  if (chart === 'profile') return <ProfileFigure />;
  if (chart === 'parser') return <BenchmarkExplorer metric="date" view="dataset" chart="line" />;
  if (chart === 'density') return <DensityFigure />;
  if (chart === 'latency') return <LatencyFigure />;
  if (chart === 'judges') return <JudgeChart />;
  if (chart === 'datasets') return <DatasetsTable />;
  if (chart === 'judge-table') return <JudgesTable />;
  if (chart === 'answers') return <FullTables />;
  throw new Error(`unknown benchmark figure: ${chart}`);
}
