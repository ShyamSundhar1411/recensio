'use client';

// The benchmark explorer and the line-chart figures: hand-rolled SVG over lib/benchmarks.json.
// Every number is read from the data file (scripts/benchmarks.mjs); this file only picks the
// slice the controls ask for, scales it and formats it.
import { useEffect, useId, useMemo, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from 'react';
import Link from 'next/link';
import data from '@/lib/benchmarks.json';
import './bench.css';

// ---------------------------------------------------------------- formatting

const pct = (x: number | null | undefined, d = 1) => (x == null ? '–' : `${(x * 100).toFixed(d)}%`);
const pts = (x: number, d = 1) => `${x > 0 ? '+' : x < 0 ? '−' : '±'}${Math.abs(x * 100).toFixed(d)}`;
const pText = (p: number | null | undefined) => (p == null ? 'no test' : p < 0.001 ? 'p < 0.001' : `p = ${p.toFixed(p < 0.01 ? 3 : 2)}`);
const ms = (x: number) => (x >= 100 ? `${Math.round(x).toLocaleString('en-US')} ms` : `${x.toFixed(x >= 10 ? 1 : 2)} ms`);

// ---------------------------------------------------------------- the frame every chart draws

type Shape = 'circle' | 'square' | 'diamond' | 'triangle';
type Series = { id: string; name: string; color: string; shape: Shape; dash?: boolean; rec?: boolean; off?: string };
type Cat = { id: string; label: string; short: string };
type Cell = { v: number; lo?: number | null; hi?: number | null; n?: number; sig?: boolean; tip: string[] };
type Frame = {
  label: string;
  cats: Cat[];
  series: Series[];
  cells: Record<string, Cell | undefined>;
  log?: boolean;
  diverging?: boolean;
  fmt: (v: number) => string;
  tick: (v: number) => string;
  axis: string;
  xAxis?: string;
  note?: ReactNode;
  summary?: string[];
};
const key = (s: string, c: string) => `${s}|${c}`;

const answerSets = data.datasets.filter((d) => d.answers);
const SHORT: Record<string, string> = {
  'versionqa-legal': 'VQA-Legal',
  'versionqa-software': 'VQA-Software',
  streamingqa: 'StreamingQA',
  'known-at-probe': 'Known-at',
  'temporal-complex': 'Temporal',
  'vague-time': 'Vague time',
  'multi-doc': 'Multi-doc',
};
const dsCat = (d: { id: string; name: string }): Cat => ({ id: d.id, label: d.name, short: SHORT[d.id] ?? d.name });

const SYSTEMS: Series[] = [
  { id: 'plain_rag', name: 'Plain RAG', color: '--c-plain', shape: 'circle' },
  { id: 'hybrid_rag', name: 'Hybrid RAG', color: '--c-hybrid', shape: 'square' },
  { id: 'filtered_dense[published-latest]', name: 'Latest-version filter', color: '--c-latest', shape: 'triangle' },
  { id: 'plain_rag_where', name: 'Store date filter', color: '--c-store', shape: 'diamond' },
  { id: 'plain_rag_recensio_filter', name: 'Recensio filter', color: '--c-rec', shape: 'circle', rec: true },
  { id: 'plain_rag_where_agent', name: 'Agent + date-filter tool', color: '--c-agent', shape: 'square', dash: true },
  { id: 'plain_rag_recensio_agent', name: 'Agent + Recensio tools', color: '--c-rec2', shape: 'diamond', rec: true, dash: true },
];
const RETRIEVAL_IDS = new Set(data.retrieval.map((r) => r.system));
const ANSWER_IDS = new Set(data.answerSystems.map((s) => s.id));

export type Metric = 'acc' | 'rank1Correct' | 'rank1Stale' | 'ctxStale' | 'date';
export type View = 'dataset' | 'model' | 'h2h';
export type Chart = 'line' | 'bars' | 'dots' | 'heat';

const METRICS: { id: Metric; name: string; better: 'higher' | 'lower' }[] = [
  { id: 'acc', name: 'Answer accuracy', better: 'higher' },
  { id: 'rank1Correct', name: 'Rank-1 correct version', better: 'higher' },
  { id: 'rank1Stale', name: 'Stale at rank 1', better: 'lower' },
  { id: 'ctxStale', name: 'Stale anywhere in the top 10', better: 'lower' },
  { id: 'date', name: 'Date resolution (parser)', better: 'higher' },
];
const RET_LABEL = {
  rank1Correct: 'rank 1 right version',
  rank1Stale: 'not in force at rank 1',
  ctxStale: `not in force anywhere in the top ${data.meta.k}`,
} as const;

const PARSERS: Series[] = [
  { id: 'recensio_query', name: 'Recensio 0.2.4 parser', color: '--c-latest', shape: 'triangle' },
  { id: 'where_dateparser', name: 'Standard date parser', color: '--c-hybrid', shape: 'square' },
  { id: 'recensio_query@parser-fixes', name: 'Recensio 0.3.1 parser', color: '--c-rec', shape: 'circle', rec: true },
];
const QTYPES: Record<string, string> = {
  all: 'All phrasings',
  years_ago: 'Years ago',
  calendar_vague: 'Vague calendar',
  before_last_change: 'Before last change',
  nth_previous: 'N-th previous',
  first_version: 'First version',
  relative_to_event: 'Relative to event',
  latest: 'Latest',
};
const qCats: Cat[] = Object.entries(QTYPES).map(([id, label]) => ({ id, label, short: label }));

const MODEL_SERIES: Series[] = data.byModel.map((m, i) => ({
  id: m.model,
  name: m.model,
  color: ['--c-hybrid', '--c-latest', '--c-agent'][i],
  shape: (['circle', 'square', 'diamond'] as Shape[])[i],
}));

// ---------------------------------------------------------------- frames for the explorer

function shareFrame(label: string, axis: string): Pick<Frame, 'fmt' | 'tick' | 'axis' | 'label'> {
  return { label, axis, fmt: (v) => pct(v), tick: (v) => `${Math.round(v * 100)}%` };
}

function retrievalCell(system: string, dataset: string, metric: 'rank1Correct' | 'rank1Stale' | 'ctxStale'): Cell | undefined {
  const r = data.retrieval.find((x) => x.system === system && x.dataset === dataset);
  if (!r) return undefined;
  const c = r.ci[metric];
  const sys = SYSTEMS.find((s) => s.id === system)?.name ?? system;
  const dname = data.datasets.find((d) => d.id === dataset)?.name ?? dataset;
  return {
    v: c.mean,
    lo: c.lo,
    hi: c.hi,
    n: c.n,
    tip: [
      `${sys} · ${dname}`,
      `${RET_LABEL[metric]}: ${pct(c.mean)}, 95% CI [${pct(c.lo)} – ${pct(c.hi)}]`,
      ...(['rank1Stale', 'ctxStale', 'rank1Correct'] as const).filter((m) => m !== metric).map((m) => `${RET_LABEL[m]}: ${pct(r[m])}`),
      `n = ${c.n} questions (${c.k} counted)`,
    ],
  };
}

function frameByDataset(metric: Metric): Frame {
  if (metric === 'date') {
    const cells: Frame['cells'] = {};
    for (const p of PARSERS)
      for (const c of qCats) {
        const t = data.parserTypes.find((x) => x.set === 'heldout' && x.parser === p.id && x.category === c.id)!;
        const dev = c.id === 'all' ? data.parserTypes.find((x) => x.set === 'development' && x.parser === p.id && x.category === 'all') : null;
        cells[key(p.id, c.id)] = {
          v: t.share,
          lo: t.lo,
          hi: t.hi,
          n: t.n,
          tip: [
            `${p.name} · ${c.label}`,
            `date inside the right version: ${t.k} of ${t.n}, ${pct(t.share)}`,
            `95% Wilson CI [${pct(t.lo)} – ${pct(t.hi)}]`,
            ...(t.p != null ? [`vs the standard parser: McNemar ${pText(t.p)}${t.p < 0.05 ? ', significant' : ', not significant'}`] : []),
            ...(dev ? [`development set (reference only): date inside the right version: ${dev.k} of ${dev.n}, ${pct(dev.share)}`] : []),
          ],
        };
      }
    return {
      ...shareFrame('Date resolution by question type, held-out phrasings', 'date inside the right version'),
      cats: qCats,
      series: PARSERS,
      cells,
      xAxis: 'question type',
      note: `${data.parser.heldout[0].n} held-out vague time phrasings (46 per type), written before the 0.3.1 fixes and run once. Wilson intervals; McNemar's test against the standard parser.`,
    };
  }
  if (metric === 'acc') {
    const cells: Frame['cells'] = {};
    for (const s of SYSTEMS)
      for (const d of answerSets) {
        const c = data.pooled.find((x) => x.dataset === d.id && x.system === s.id);
        if (!c) continue;
        const tests = [
          s.id !== 'plain_rag_where' && c.pOracle != null ? `vs store date filter: ${pText(c.pOracle)}${c.pOracle < 0.05 ? ', significant' : ''}` : null,
          c.pAgent != null ? `vs agent + date-filter tool: ${pText(c.pAgent)}${c.pAgent < 0.05 ? ', significant' : ''}` : null,
        ].filter((x): x is string => x != null);
        cells[key(s.id, d.id)] = {
          v: c.acc,
          lo: c.lo,
          hi: c.hi,
          n: c.scored,
          tip: [`${s.name} · ${d.name}`, `${pct(c.acc)} correct [${pct(c.lo)} – ${pct(c.hi)}]`, `n = ${c.scored} scored answers, pooled over ${data.meta.answerers.length} models`, ...tests],
        };
      }
    return {
      ...shareFrame('Answer accuracy by dataset', 'answer accuracy, pooled over three models'),
      cats: answerSets.map(dsCat),
      series: SYSTEMS.map((s) => (ANSWER_IDS.has(s.id) ? s : { ...s, off: 'not run for answers' })),
      cells,
      note: `Share of correct answers (judge: correct 1, partial and wrong 0), pooled over ${data.meta.answerers.join(', ')}; 95% bootstrap intervals. Known-at-probe has no gold answers.`,
    };
  }
  const cells: Frame['cells'] = {};
  for (const s of SYSTEMS) for (const d of data.datasets) cells[key(s.id, d.id)] = retrievalCell(s.id, d.id, metric);
  const m = METRICS.find((x) => x.id === metric)!;
  return {
    ...shareFrame(`${m.name} by dataset`, `${RET_LABEL[metric]}, share of questions`),
    cats: data.datasets.map(dsCat),
    series: SYSTEMS.map((s) => (RETRIEVAL_IDS.has(s.id) ? s : { ...s, off: 'answers only: agents do not return a fixed list' })),
    cells,
    note: `${m.better === 'lower' ? 'Lower is better. ' : ''}Retrieval only, no model involved; Recensio ${data.meta.recensio}, ${data.meta.embedding}, k = ${data.meta.k}. 95% Wilson intervals. The store date filter was not run on known-at-probe.`,
  };
}

function frameByModel(dataset: string): Frame {
  const d = answerSets.find((x) => x.id === dataset) ?? answerSets[0];
  const cells: Frame['cells'] = {};
  for (const s of SYSTEMS)
    for (const m of data.byModel) {
      const c = m.cells.find((x) => x.dataset === d.id && x.system === s.id);
      if (!c) continue;
      cells[key(s.id, m.model)] = {
        v: c.acc,
        lo: c.lo,
        hi: c.hi,
        n: c.scored,
        tip: [`${s.name} · ${m.model} · ${d.name}`, `${pct(c.acc)} correct [${pct(c.lo)} – ${pct(c.hi)}]`, `n = ${c.scored} scored of ${c.rows} answers`],
      };
    }
  return {
    ...shareFrame(`Answer accuracy by model on ${d.name}`, `answer accuracy on ${d.name}`),
    cats: data.byModel.map((m) => ({ id: m.model, label: m.model, short: m.model.replace(' Flash-Lite', '') })),
    series: SYSTEMS.map((s) => (ANSWER_IDS.has(s.id) ? s : { ...s, off: 'not run for answers' })),
    cells,
    xAxis: 'answering model',
    note: `${data.meta.questionsPerDataset} seeded questions per model; 95% bootstrap intervals.`,
  };
}

const COMPARISONS: Record<'acc' | 'ret' | 'date', (Series & { a: string; b: string })[]> = {
  acc: [
    { id: 'agent_vs_plain_rag', name: 'Agent + Recensio tools − plain RAG', a: 'Agent + Recensio tools', b: 'plain RAG', color: '--c-plain', shape: 'circle' },
    { id: 'agent_vs_filter_agent', name: 'Agent + Recensio tools − agent + date-filter tool', a: 'Agent + Recensio tools', b: 'agent + date-filter tool', color: '--c-agent', shape: 'square' },
    { id: 'filter_vs_oracle_filter', name: 'Recensio filter − store date filter', a: 'Recensio filter', b: 'store date filter', color: '--c-store', shape: 'diamond' },
  ],
  ret: [
    { id: 'filter_vs_plain_rag', name: 'Recensio filter − plain RAG', a: 'Recensio filter', b: 'plain RAG', color: '--c-plain', shape: 'circle' },
    { id: 'filter_vs_store_filter', name: 'Recensio filter − store date filter', a: 'Recensio filter', b: 'store date filter', color: '--c-store', shape: 'diamond' },
  ],
  date: [
    { id: 'recensio_query@parser-fixes', name: 'Recensio 0.3.1 − standard parser', a: 'Recensio 0.3.1 parser', b: 'standard parser', color: '--c-rec', shape: 'circle', rec: true },
    { id: 'recensio_query', name: 'Recensio 0.2.4 − standard parser', a: 'Recensio 0.2.4 parser', b: 'standard parser', color: '--c-latest', shape: 'triangle' },
  ],
};

function diffCell(c: { diff: number; lo: number; hi: number; p: number | null; n: number }, title: string, unit: string, test: string): Cell {
  const sig = c.p != null && c.p < 0.05;
  return {
    v: c.diff,
    lo: c.lo,
    hi: c.hi,
    n: c.n,
    sig,
    tip: [title, `paired difference ${pts(c.diff)} pts [${pts(c.lo)}, ${pts(c.hi)}], ${pText(c.p)}`, sig ? `significant (${test}, p < 0.05)` : `not significant (${test})`, `${c.n} ${unit}`],
  };
}

function frameH2H(metric: Metric): Frame {
  const cells: Frame['cells'] = {};
  const base = { fmt: (v: number) => `${pts(v)} pts`, tick: (v: number) => (Math.abs(v) < 1e-9 ? '0' : pts(v, 0)), diverging: true };
  if (metric === 'acc') {
    for (const s of COMPARISONS.acc)
      for (const d of answerSets) {
        const c = data.paired.find((x) => x.comparison === s.id && x.dataset === d.id);
        if (c) cells[key(s.id, d.id)] = diffCell(c, `${s.name} · ${d.name}`, 'paired answers', 'paired permutation test');
      }
    return {
      ...base,
      label: 'Head-to-head: paired differences in answer accuracy',
      axis: 'difference in accuracy, percentage points',
      cats: answerSets.map(dsCat),
      series: COMPARISONS.acc,
      cells,
      note: 'Paired on the same questions and models: mean difference with a 95% bootstrap interval; seeded sign-flip permutation test. Filled marks: p < 0.05; hollow: not significant.',
    };
  }
  if (metric === 'date') {
    for (const s of COMPARISONS.date)
      for (const c of qCats) {
        const r = data.parserPaired.find((x) => x.set === 'heldout' && x.parser === s.id && x.category === c.id);
        if (r) cells[key(s.id, c.id)] = diffCell(r, `${s.name} · ${c.label}`, 'held-out phrasings', 'McNemar');
      }
    return {
      ...base,
      label: 'Head-to-head: Recensio parsers minus the standard date parser',
      axis: 'difference in date resolution, points',
      cats: qCats,
      series: COMPARISONS.date,
      cells,
      xAxis: 'question type',
      note: 'Paired on the same held-out phrasings: difference in the share resolved inside the right version, 95% bootstrap interval, McNemar test. Filled marks: p < 0.05.',
    };
  }
  const m = METRICS.find((x) => x.id === metric)!;
  for (const s of COMPARISONS.ret)
    for (const d of data.datasets) {
      const r = data.retrievalPaired.find((x) => x.comparison === s.id && x.dataset === d.id && x.metric === metric);
      if (r) cells[key(s.id, d.id)] = diffCell(r, `${s.name} · ${d.name} · ${RET_LABEL[metric as 'rank1Stale']}`, 'paired questions', 'McNemar');
    }
  return {
    ...base,
    label: `Head-to-head: ${m.name.toLowerCase()}, paired differences`,
    axis: `difference in ${RET_LABEL[metric as 'rank1Stale']}, points`,
    cats: data.datasets.map(dsCat),
    series: COMPARISONS.ret,
    cells,
    note: `${m.better === 'lower' ? 'Lower is better: a negative difference means fewer stale passages. ' : ''}Paired on question id; 95% bootstrap interval; exact McNemar test. Filled marks: p < 0.05.`,
  };
}

// ---------------------------------------------------------------- scales

function niceDomain(f: Frame, visible: string[]): [number, number, number[]] {
  const vals: number[] = [];
  for (const s of visible) for (const c of f.cats) {
    const x = f.cells[key(s, c.id)];
    if (x) vals.push(x.v, x.lo ?? x.v, x.hi ?? x.v);
  }
  if (f.log) {
    const lo = Math.pow(10, Math.floor(Math.log10(Math.max(0.1, Math.min(...vals)))));
    const hi = Math.pow(10, Math.ceil(Math.log10(Math.max(...vals))));
    const ticks: number[] = [];
    for (let t = lo; t <= hi * 1.0001; t *= 10) ticks.push(t);
    return [lo, hi, ticks];
  }
  if (f.diverging) {
    const m = Math.max(0.05, ...vals.map(Math.abs));
    const step = m > 0.5 ? 0.25 : m > 0.2 ? 0.1 : 0.05;
    const L = Math.ceil(m / step - 1e-9) * step;
    const ticks: number[] = [];
    for (let t = -L; t <= L + 1e-9; t += step) ticks.push(Math.round(t * 100) / 100);
    return [-L, L, ticks];
  }
  const m = Math.max(0.05, ...vals);
  const top = m > 0.6 ? 1 : Math.min(1, Math.ceil(m / 0.1 - 1e-9) * 0.1);
  const step = top > 0.5 ? 0.25 : top > 0.2 ? 0.1 : 0.05;
  const ticks: number[] = [];
  for (let t = 0; t <= top + 1e-9; t += step) ticks.push(Math.round(t * 100) / 100);
  return [0, top, ticks];
}

function useWidth(initial = 720) {
  const ref = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(initial);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(280, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, w] as const;
}

// ---------------------------------------------------------------- marks

function Glyph({ shape, x, y, r, s, filled = true, ring = true }: { shape: Shape; x: number; y: number; r: number; s: Series; filled?: boolean; ring?: boolean }) {
  const fill = filled ? `var(${s.color})` : 'var(--bx-surface)';
  const common = { fill, stroke: filled ? (ring ? 'var(--bx-surface)' : 'none') : `var(${s.color})`, strokeWidth: filled ? 1.5 : 2 };
  const style = { transform: `translate(${x}px, ${y}px)` };
  const g =
    shape === 'circle' ? (
      <circle r={r} {...common} />
    ) : shape === 'square' ? (
      <rect x={-r * 0.88} y={-r * 0.88} width={r * 1.76} height={r * 1.76} rx={1.5} {...common} />
    ) : shape === 'diamond' ? (
      <path d={`M0 ${-r * 1.2}L${r * 1.2} 0L0 ${r * 1.2}L${-r * 1.2} 0Z`} {...common} />
    ) : (
      <path d={`M0 ${-r * 1.15}L${r * 1.1} ${r * 0.85}L${-r * 1.1} ${r * 0.85}Z`} {...common} />
    );
  return (
    <g className="bxe-move" style={style}>
      {g}
    </g>
  );
}

function Swatch({ s, line }: { s: Series; line?: boolean }) {
  return (
    <svg width={line ? 26 : 14} height={14} aria-hidden className="shrink-0 overflow-visible">
      {line ? <line x1={1} x2={25} y1={7} y2={7} stroke={`var(${s.color})`} strokeWidth={2} strokeDasharray={s.dash ? '4 3' : undefined} /> : null}
      <Glyph shape={s.shape} x={line ? 13 : 7} y={7} r={4.5} s={s} />
    </svg>
  );
}

type Tip = { x: number; y: number; lines: string[] };

function wrap(label: string, maxChars: number): string[] {
  if (label.length <= maxChars) return [label];
  const words = label.split(/(?<=[\s-])/);
  const out: string[] = [''];
  for (const w of words) {
    if ((out[out.length - 1] + w).trim().length > maxChars && out[out.length - 1]) out.push(w);
    else out[out.length - 1] += w;
  }
  return out.map((x) => x.trim()).slice(0, 2);
}

// ---------------------------------------------------------------- plots

type PlotProps = { f: Frame; vis: Series[]; width: number; compact?: boolean; setTip: (t: Tip | null) => void };

function useScale(f: Frame, vis: Series[], H: number, top: number, bottom: number) {
  const [lo, hi, ticks] = niceDomain(
    f,
    vis.map((s) => s.id),
  );
  const y = (v: number) => {
    const t = f.log ? (Math.log10(Math.max(v, lo)) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo)) : (v - lo) / (hi - lo);
    return top + (1 - t) * (H - top - bottom);
  };
  return { lo, hi, ticks, y };
}

function tipAt(e: { currentTarget: Element }, root: HTMLElement | null, lines: string[], setTip: PlotProps['setTip']) {
  if (!root) return;
  const b = root.getBoundingClientRect();
  const r = e.currentTarget.getBoundingClientRect();
  setTip({ x: r.left + r.width / 2 - b.left, y: r.top - b.top, lines });
}

function CatAxis({ f, x, band, y0, narrow }: { f: Frame; x: (i: number) => number; band: number; y0: number; narrow: boolean }) {
  const chars = Math.max(6, Math.floor(band / 6.6));
  const rotate = band < 64;
  return (
    <g aria-hidden>
      {f.cats.map((c, i) =>
        rotate ? (
          <text key={c.id} className="bxe-cat" textAnchor="end" transform={`translate(${x(i) + 4} ${y0 + 12}) rotate(-38)`}>
            {c.short}
          </text>
        ) : (
          <text key={c.id} className="bxe-cat" x={x(i)} y={y0 + 16} textAnchor="middle">
            {wrap(narrow ? c.short : c.label, chars).map((l, j) => (
              <tspan key={j} x={x(i)} dy={j === 0 ? 0 : 13}>
                {l}
              </tspan>
            ))}
          </text>
        ),
      )}
    </g>
  );
}

/** room under the plot for the category labels: rotated when the bands are narrow */
const bottomFor = (f: Frame, width: number) => ((width - 66) / f.cats.length < 64 ? 78 : 44);

function ValueGrid({ ticks, y, f, left, right, zero }: { ticks: number[]; y: (v: number) => number; f: Frame; left: number; right: number; zero?: boolean }) {
  return (
    <g aria-hidden>
      {ticks.map((t) => (
        <g key={t}>
          <line className={zero && Math.abs(t) < 1e-9 ? 'bx-zero' : 'bx-gridline'} x1={left} x2={right} y1={y(t)} y2={y(t)} />
          <text className="bx-tick" x={left - 8} y={y(t) + 4} textAnchor="end">
            {f.tick(t)}
          </text>
        </g>
      ))}
    </g>
  );
}

function LinePlot({ f, vis, width, compact, setTip }: PlotProps) {
  const root = useRef<SVGSVGElement>(null);
  const [active, setActive] = useState<number | null>(null);
  const narrow = width < 560;
  const H = compact ? 280 : 330;
  const L = 52;
  const R = width - 14;
  const bottom = bottomFor(f, width);
  const { ticks, y } = useScale(f, vis, H, 14, bottom);
  const band = (R - L) / f.cats.length;
  const x = (i: number) => L + band * (i + 0.5);
  const order = [...vis].sort((a, b) => Number(!!a.rec) - Number(!!b.rec));
  const show = (i: number | null, el?: Element) => {
    setActive(i);
    if (i == null) return setTip(null);
    const c = f.cats[i];
    const lines = [c.label + (f.xAxis ? '' : '')];
    for (const s of vis) {
      const cell = f.cells[key(s.id, c.id)];
      if (cell) lines.push(`${s.name}: ${f.fmt(cell.v)}${cell.lo != null ? ` [${f.fmt(cell.lo)} – ${f.fmt(cell.hi!)}]` : ''}${cell.n != null ? `, n ${cell.n}` : ''}${cell.sig === false ? ' (n.s.)' : ''}`);
    }
    const host = root.current?.parentElement;
    if (!host) return;
    const b = host.getBoundingClientRect();
    const r = (el ?? root.current!).getBoundingClientRect();
    const svgB = root.current!.getBoundingClientRect();
    setTip({ x: svgB.left - b.left + x(i), y: r.top - b.top + 14, lines });
  };
  const onKey = (e: KeyboardEvent<SVGRectElement>, i: number) => {
    const next = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : null;
    if (next == null || next < 0 || next >= f.cats.length) return;
    e.preventDefault();
    (root.current?.querySelectorAll<SVGRectElement>('.bxe-col')[next])?.focus();
  };
  return (
    <svg ref={root} width={width} height={H} role="img" aria-label={f.label} className="bxe-svg">
      <ValueGrid ticks={ticks} y={y} f={f} left={L} right={R} zero={f.diverging} />
      <CatAxis f={f} x={x} band={band} y0={H - bottom} narrow={narrow} />
      {active != null ? <line className="bxe-cross" x1={x(active)} x2={x(active)} y1={10} y2={H - bottom} /> : null}
      {order.map((s) => {
        const pts_ = f.cats.map((c, i) => ({ i, c: f.cells[key(s.id, c.id)] })).filter((p) => p.c);
        if (!pts_.length) return null;
        const d = pts_.map((p, j) => `${j ? 'L' : 'M'}${x(p.i).toFixed(1)} ${y(p.c!.v).toFixed(1)}`).join('');
        const band_ = pts_.every((p) => p.c!.lo != null)
          ? `${pts_.map((p, j) => `${j ? 'L' : 'M'}${x(p.i).toFixed(1)} ${y(p.c!.hi!).toFixed(1)}`).join('')}${[...pts_].reverse().map((p) => `L${x(p.i).toFixed(1)} ${y(p.c!.lo!).toFixed(1)}`).join('')}Z`
          : null;
        return (
          <g key={s.id} className={`bxe-series ${s.rec ? 'is-rec' : ''}`}>
            {band_ ? <path className="bxe-band" d={band_} style={{ d: `path("${band_}")`, fill: `var(${s.color})` }} /> : null}
            <path className="bxe-line" d={d} style={{ d: `path("${d}")`, stroke: `var(${s.color})` }} strokeDasharray={s.dash ? '5 4' : undefined} strokeWidth={s.rec ? 2.5 : 2} />
            {pts_.map((p) => (
              <g key={p.i} data-tip={p.c!.tip.join('\n')}>
                <Glyph shape={s.shape} x={x(p.i)} y={y(p.c!.v)} r={s.rec ? 5 : 4.2} s={s} filled={p.c!.sig !== false} />
              </g>
            ))}
          </g>
        );
      })}
      {f.cats.map((c, i) => (
        <rect
          key={c.id}
          className="bxe-col"
          x={L + band * i}
          y={8}
          width={band}
          height={H - bottom - 8}
          tabIndex={0}
          aria-label={`${c.label}: ${vis
            .map((s) => {
              const cell = f.cells[key(s.id, c.id)];
              return cell ? `${s.name} ${f.fmt(cell.v)}` : null;
            })
            .filter(Boolean)
            .join('; ')}`}
          onPointerEnter={(e) => show(i, e.currentTarget)}
          onPointerLeave={() => show(null)}
          onFocus={(e) => show(i, e.currentTarget)}
          onBlur={() => show(null)}
          onKeyDown={(e) => onKey(e, i)}
        />
      ))}
    </svg>
  );
}

function BarPlot({ f, vis, width, compact, setTip }: PlotProps) {
  const root = useRef<SVGSVGElement>(null);
  const narrow = width < 560;
  const H = compact ? 280 : 330;
  const L = 52;
  const R = width - 14;
  const bottom = bottomFor(f, width);
  const { ticks, y, lo } = useScale(f, vis, H, 14, bottom);
  const band = (R - L) / f.cats.length;
  const x = (i: number) => L + band * (i + 0.5);
  const inner = band * (narrow ? 0.86 : 0.78);
  const bw = inner / Math.max(1, vis.length);
  const base = y(f.diverging ? 0 : lo);
  return (
    <svg ref={root} width={width} height={H} role="img" aria-label={f.label} className="bxe-svg">
      <ValueGrid ticks={ticks} y={y} f={f} left={L} right={R} zero={f.diverging} />
      <CatAxis f={f} x={x} band={band} y0={H - bottom} narrow={narrow} />
      {f.cats.map((c, i) =>
        vis.map((s, j) => {
          const cell = f.cells[key(s.id, c.id)];
          if (!cell) return null;
          const bx = x(i) - inner / 2 + j * bw;
          const top = Math.min(base, y(cell.v));
          const h = Math.max(cell.v === 0 ? 0 : 1, Math.abs(base - y(cell.v)));
          const w = Math.max(1.5, bw - 2);
          const cx = bx + bw / 2 - 1;
          const filled = cell.sig !== false;
          return (
            <g
              key={key(s.id, c.id)}
              className={`bxe-bar ${s.rec ? 'is-rec' : ''}`}
              data-tip={cell.tip.join('\n')}
              tabIndex={0}
              aria-label={cell.tip.join('; ')}
              onPointerEnter={(e) => tipAt(e, root.current?.parentElement ?? null, cell.tip, setTip)}
              onPointerLeave={() => setTip(null)}
              onFocus={(e) => tipAt(e, root.current?.parentElement ?? null, cell.tip, setTip)}
              onBlur={() => setTip(null)}
            >
              <rect className="bxe-hit" x={bx} y={10} width={bw} height={H - bottom - 10} />
              <rect
                className="bxe-rect"
                x={bx}
                y={top}
                width={w}
                height={h}
                rx={Math.min(3, w / 3)}
                style={{ x: bx, y: top, width: w, height: h, fill: filled ? `var(${s.color})` : 'var(--bx-surface)', stroke: `var(${s.color})`, strokeWidth: filled ? 0 : 1.5 } as CSSProperties}
              />
              {cell.lo != null && w >= 4 ? (
                <line className="bxe-whisker" x1={cx} x2={cx} y1={y(cell.hi!)} y2={y(cell.lo)} style={{ transform: 'none' }} />
              ) : null}
              {cell.v === 0 && !f.diverging ? <circle className="bxe-zero-dot" cx={cx} cy={base} r={2.6} fill={`var(${s.color})`} /> : null}
            </g>
          );
        }),
      )}
    </svg>
  );
}

function DotPlot({ f, vis, width, setTip }: PlotProps) {
  const root = useRef<SVGSVGElement>(null);
  const narrow = width < 560;
  const labelW = narrow ? 92 : 150;
  const rowH = Math.max(30, 10 + vis.length * 9);
  const top = 6;
  const H = top + f.cats.length * rowH + 26;
  const L = labelW + 6;
  const R = width - 14;
  const [lo, hi, ticks] = niceDomain(
    f,
    vis.map((s) => s.id),
  );
  const x = (v: number) => {
    const t = f.log ? (Math.log10(Math.max(v, lo)) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo)) : (v - lo) / (hi - lo);
    return L + t * (R - L);
  };
  return (
    <svg ref={root} width={width} height={H} role="img" aria-label={f.label} className="bxe-svg">
      <g aria-hidden>
        {ticks.map((t) => (
          <g key={t}>
            <line className={f.diverging && Math.abs(t) < 1e-9 ? 'bx-zero' : 'bx-gridline'} x1={x(t)} x2={x(t)} y1={top} y2={H - 22} />
            <text className="bx-tick" x={x(t)} y={H - 6} textAnchor="middle">
              {f.tick(t)}
            </text>
          </g>
        ))}
      </g>
      {f.cats.map((c, i) => {
        const y0 = top + i * rowH;
        return (
          <g key={c.id}>
            {i % 2 === 0 ? <rect className="bxe-stripe" x={0} y={y0} width={R} height={rowH} rx={4} /> : null}
            <text className="bxe-cat" x={0} y={y0 + rowH / 2 + 4}>
              {narrow ? c.short : c.label}
            </text>
            {vis.map((s, j) => {
              const cell = f.cells[key(s.id, c.id)];
              if (!cell) return null;
              const cy = y0 + rowH / 2 + (j - (vis.length - 1) / 2) * Math.min(9, (rowH - 8) / Math.max(1, vis.length));
              return (
                <g
                  key={s.id}
                  className="bxe-dot"
                  data-tip={cell.tip.join('\n')}
                  tabIndex={0}
                  aria-label={cell.tip.join('; ')}
                  onPointerEnter={(e) => tipAt(e, root.current?.parentElement ?? null, cell.tip, setTip)}
                  onPointerLeave={() => setTip(null)}
                  onFocus={(e) => tipAt(e, root.current?.parentElement ?? null, cell.tip, setTip)}
                  onBlur={() => setTip(null)}
                >
                  {cell.lo != null ? (
                    <line className="bxe-ci" x1={x(cell.lo)} x2={x(cell.hi!)} y1={cy} y2={cy} style={{ stroke: `var(${s.color})` }} />
                  ) : null}
                  <Glyph shape={s.shape} x={x(cell.v)} y={cy} r={s.rec ? 4.8 : 4} s={s} filled={cell.sig !== false} />
                </g>
              );
            })}
          </g>
        );
      })}
    </svg>
  );
}

function HeatPlot({ f, vis, setTip }: PlotProps) {
  const root = useRef<HTMLDivElement>(null);
  const [lo, hi] = niceDomain(
    f,
    vis.map((s) => s.id),
  );
  const inten = (v: number) => (f.diverging ? Math.min(1, Math.abs(v) / Math.max(1e-9, hi)) : f.log ? (Math.log10(v) - Math.log10(lo)) / (Math.log10(hi) - Math.log10(lo)) : (v - lo) / Math.max(1e-9, hi - lo));
  return (
    <div ref={root} className="bxe-heat" role="table" aria-label={f.label}>
      <div role="row" className="bxe-heat-row is-head" style={{ gridTemplateColumns: `minmax(120px, 1.4fr) repeat(${f.cats.length}, minmax(64px, 1fr))` }}>
        <span role="columnheader" />
        {f.cats.map((c) => (
          <span key={c.id} role="columnheader">
            {c.short}
          </span>
        ))}
      </div>
      {vis.map((s) => (
        <div key={s.id} role="row" className="bxe-heat-row" style={{ gridTemplateColumns: `minmax(120px, 1.4fr) repeat(${f.cats.length}, minmax(64px, 1fr))` }}>
          <span role="rowheader" className={`bxe-heat-name ${s.rec ? 'is-rec' : ''}`}>
            <Swatch s={s} /> {s.name}
          </span>
          {f.cats.map((c) => {
            const cell = f.cells[key(s.id, c.id)];
            if (!cell) return <span key={c.id} role="cell" className="bxe-heat-cell is-empty">–</span>;
            const t = Math.max(0, Math.min(1, inten(cell.v)));
            const hue = f.diverging ? (cell.v >= 0 ? 'var(--c-pos)' : 'var(--c-neg)') : 'var(--c-seq)';
            return (
              <span
                key={c.id}
                role="cell"
                tabIndex={0}
                className={`bxe-heat-cell ${t > 0.55 ? 'is-dark' : ''} ${cell.sig === false ? 'is-ns' : ''}`}
                style={{ background: `color-mix(in oklab, ${hue} ${Math.round(8 + t * 82)}%, var(--bx-surface))` }}
                data-tip={cell.tip.join('\n')}
                aria-label={cell.tip.join('; ')}
                onPointerEnter={(e) => tipAt(e, root.current?.parentElement ?? null, cell.tip, setTip)}
                onPointerLeave={() => setTip(null)}
                onFocus={(e) => tipAt(e, root.current?.parentElement ?? null, cell.tip, setTip)}
                onBlur={() => setTip(null)}
              >
                {f.fmt(cell.v).replace(' pts', '')}
              </span>
            );
          })}
        </div>
      ))}
    </div>
  );
}

function FrameTable({ f, series }: { f: Frame; series: Series[] }) {
  return (
    <div className="bx-table bxe-table">
      <table className="bx-tt">
        <caption>{f.label}. Value [95% interval], n.</caption>
        <thead>
          <tr>
            <th scope="col">{f.xAxis ? f.xAxis[0].toUpperCase() + f.xAxis.slice(1) : 'Dataset'}</th>
            {series.map((s) => (
              <th key={s.id} scope="col">
                {s.name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {f.cats.map((c) => (
            <tr key={c.id}>
              <th scope="row">{c.label}</th>
              {series.map((s) => {
                const cell = f.cells[key(s.id, c.id)];
                return (
                  <td key={s.id} data-label={s.name} title={cell?.tip.join('\n')}>
                    {cell ? (
                      <>
                        {cell.sig ? <b>{f.fmt(cell.v)}</b> : f.fmt(cell.v)}
                        {cell.lo != null ? ` [${f.fmt(cell.lo)} – ${f.fmt(cell.hi!)}]` : ''}
                        {cell.n != null ? <small> n {cell.n}</small> : null}
                      </>
                    ) : (
                      '–'
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// ---------------------------------------------------------------- the card: controls, legend, plot, tooltip

function Seg<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: { id: T; name: string; off?: string; icon?: ReactNode }[]; onChange: (v: T) => void }) {
  return (
    <div className="bxe-ctl" role="group" aria-label={label}>
      <span className="bxe-ctl-label">{label}</span>
      <div className="bxe-seg">
        {options.map((o) => (
          <button
            key={o.id}
            type="button"
            aria-pressed={o.id === value}
            disabled={!!o.off}
            title={o.off ?? o.name}
            aria-label={o.icon ? o.name : undefined}
            onClick={() => onChange(o.id)}
          >
            {o.icon ?? o.name}
          </button>
        ))}
      </div>
    </div>
  );
}

function Pick<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: { id: T; name: string; off?: string }[]; onChange: (v: T) => void }) {
  const id = useId();
  return (
    <div className="bxe-ctl">
      <label className="bxe-ctl-label" htmlFor={id}>
        {label}
      </label>
      <select id={id} className="bxe-select" value={value} onChange={(e) => onChange(e.target.value as T)}>
        {options.map((o) => (
          <option key={o.id} value={o.id} disabled={!!o.off}>
            {o.name}
            {o.off ? ` (${o.off})` : ''}
          </option>
        ))}
      </select>
    </div>
  );
}

const ICONS: Record<Chart, ReactNode> = {
  line: (
    <svg viewBox="0 0 20 14" width="20" height="14" aria-hidden>
      <path d="M1 11l5-5 4 3 9-8" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  ),
  bars: (
    <svg viewBox="0 0 20 14" width="20" height="14" aria-hidden>
      <path d="M2 13V6M6 13V2M11 13V8M15 13V4" stroke="currentColor" strokeWidth="2.6" strokeLinecap="round" />
    </svg>
  ),
  dots: (
    <svg viewBox="0 0 20 14" width="20" height="14" aria-hidden>
      <path d="M3 4h9M7 10h10" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" opacity=".6" />
      <circle cx="8" cy="4" r="2.4" fill="currentColor" />
      <circle cx="12" cy="10" r="2.4" fill="currentColor" />
    </svg>
  ),
  heat: (
    <svg viewBox="0 0 20 14" width="20" height="14" aria-hidden>
      <rect x="1" y="1" width="5" height="5" rx="1" fill="currentColor" />
      <rect x="7.5" y="1" width="5" height="5" rx="1" fill="currentColor" opacity=".45" />
      <rect x="14" y="1" width="5" height="5" rx="1" fill="currentColor" opacity=".7" />
      <rect x="1" y="8" width="5" height="5" rx="1" fill="currentColor" opacity=".3" />
      <rect x="7.5" y="8" width="5" height="5" rx="1" fill="currentColor" />
      <rect x="14" y="8" width="5" height="5" rx="1" fill="currentColor" opacity=".55" />
    </svg>
  ),
};
const CHART_NAMES: Record<Chart, string> = { line: 'Line chart', bars: 'Grouped bars', dots: 'Dot plot with 95% intervals', heat: 'Heatmap' };

function Card({
  f,
  chart,
  charts,
  setChart,
  controls,
  shown,
  setShown,
  compact,
  footer,
}: {
  f: Frame;
  chart: Chart;
  charts: Chart[];
  setChart: (c: Chart) => void;
  controls: ReactNode;
  shown: string[];
  setShown: (s: string[]) => void;
  compact?: boolean;
  footer?: ReactNode;
}) {
  const [ref, width] = useWidth();
  const [tip, setTip] = useState<Tip | null>(null);
  const [table, setTable] = useState(false);
  const live = f.series.filter((s) => !s.off);
  const vis = live.filter((s) => shown.includes(s.id));
  const toggle = (id: string) => {
    const next = shown.includes(id) ? shown.filter((x) => x !== id) : [...shown, id];
    if (live.some((s) => next.includes(s.id))) setShown(next);
  };
  const Plot = chart === 'line' ? LinePlot : chart === 'bars' ? BarPlot : chart === 'dots' ? DotPlot : HeatPlot;
  return (
    <div className={`bx bxe not-prose ${compact ? 'is-compact' : ''}`}>
      <div className="bxe-controls">
        {controls}
        <Seg label="Chart" value={chart} options={charts.map((c) => ({ id: c, name: CHART_NAMES[c], icon: ICONS[c] }))} onChange={setChart} />
        <div className="bxe-ctl">
          <span className="bxe-ctl-label">View</span>
          <button type="button" className="bxe-tbl" aria-pressed={table} onClick={() => setTable(!table)}>
            {table ? 'Chart' : 'Table'}
          </button>
        </div>
      </div>
      <div className="bxe-legend" role="group" aria-label="Series: click to show or hide">
        {f.series.filter((s) => !(compact && s.off)).map((s) => (
          <button
            key={s.id}
            type="button"
            className={s.rec ? 'is-rec' : ''}
            aria-pressed={!s.off && shown.includes(s.id)}
            disabled={!!s.off}
            title={s.off ?? `Show or hide ${s.name}`}
            onClick={() => toggle(s.id)}
          >
            <Swatch s={s} line={chart === 'line'} />
            <span>{s.name}</span>
          </button>
        ))}
      </div>
      <div ref={ref} className="bxe-plot">
        <div key={`${chart}-${table}`} className="bxe-enter">
          {table ? <FrameTable f={f} series={vis} /> : <Plot f={f} vis={vis} width={width} compact={compact} setTip={setTip} />}
        </div>
        {tip && !table ? (
          <div className="bx-tip bxe-tip" style={{ left: Math.max(110, Math.min(width - 110, tip.x)), top: tip.y }} role="status">
            {tip.lines.map((l, i) => (i === 0 ? <b key={i}>{l}{'\n'}</b> : <span key={i}>{l}{'\n'}</span>))}
          </div>
        ) : null}
      </div>
      {f.axis ? <p className="bxe-axis">{f.axis}{f.xAxis ? ` · by ${f.xAxis}` : ''}</p> : null}
      {f.summary?.length ? (
        <ul className="bxe-summary">
          {f.summary.map((s) => (
            <li key={s}>{s}</li>
          ))}
        </ul>
      ) : null}
      {f.note ? <p className="bx-note">{f.note}</p> : null}
      {footer}
      {/* every value of the frame, for readers without the chart (and for the page's text) */}
      {!table ? (
        <div hidden>
          <FrameTable f={f} series={live} />
        </div>
      ) : null}
    </div>
  );
}

// ---------------------------------------------------------------- the explorer

const DEFAULT_SHOWN: Record<Metric, string[]> = {
  acc: ['plain_rag', 'filtered_dense[published-latest]', 'plain_rag_where', 'plain_rag_recensio_filter', 'plain_rag_where_agent', 'plain_rag_recensio_agent'],
  rank1Correct: ['plain_rag', 'hybrid_rag', 'filtered_dense[published-latest]', 'plain_rag_where', 'plain_rag_recensio_filter'],
  rank1Stale: ['plain_rag', 'hybrid_rag', 'filtered_dense[published-latest]', 'plain_rag_where', 'plain_rag_recensio_filter'],
  ctxStale: ['plain_rag', 'hybrid_rag', 'filtered_dense[published-latest]', 'plain_rag_where', 'plain_rag_recensio_filter'],
  date: PARSERS.map((p) => p.id),
};

export function BenchmarkExplorer({
  metric: m0 = 'acc',
  view: v0 = 'dataset',
  chart: c0 = 'bars',
  systems,
  dataset: d0 = 'versionqa-software',
  metrics,
  views,
  compact = false,
}: {
  metric?: Metric;
  view?: View;
  chart?: Chart;
  systems?: string[];
  dataset?: string;
  metrics?: Metric[];
  views?: View[];
  compact?: boolean;
}) {
  const [metric, setMetric] = useState<Metric>(m0);
  const [view, setView] = useState<View>(v0);
  const [chart, setChart] = useState<Chart>(c0);
  const [dataset, setDataset] = useState(d0);
  const [shownBy, setShownBy] = useState<Record<string, string[]>>(() => ({ [`${m0}|${v0}`]: systems ?? (v0 === 'h2h' ? [] : DEFAULT_SHOWN[m0]) }));
  const f = useMemo(() => (view === 'h2h' ? frameH2H(metric) : view === 'model' && metric === 'acc' ? frameByModel(dataset) : frameByDataset(metric)), [metric, view, dataset]);
  const sk = `${metric}|${view === 'model' ? 'dataset' : view}`;
  const shown = shownBy[sk] ?? shownBy[`${metric}|${view}`] ?? (view === 'h2h' ? f.series.map((s) => s.id) : DEFAULT_SHOWN[metric]);
  const shownNow = shown.length ? shown : f.series.map((s) => s.id);
  const metricOpts = METRICS.filter((x) => !metrics || metrics.includes(x.id)).map((x) => ({ id: x.id, name: x.name }));
  const viewOpts: { id: View; name: string; off?: string }[] = [
    { id: 'dataset' as View, name: metric === 'date' ? 'By question type' : 'By dataset' },
    { id: 'model' as View, name: 'By model', off: metric === 'acc' ? undefined : 'retrieval and parsing use no model' },
    { id: 'h2h' as View, name: 'Head-to-head' },
  ].filter((x) => !views || views.includes(x.id));
  const pickMetric = (x: Metric) => {
    setMetric(x);
    if (view === 'model' && x !== 'acc') setView('dataset');
  };
  return (
    <Card
      f={f}
      chart={chart}
      charts={['line', 'bars', 'dots', 'heat']}
      setChart={setChart}
      compact={compact}
      shown={shownNow}
      setShown={(s) => setShownBy({ ...shownBy, [sk]: s })}
      controls={
        <>
          <Pick label="Metric" value={metric} options={metricOpts} onChange={pickMetric} />
          <Seg label="Compare" value={view} options={viewOpts} onChange={setView} />
          {view === 'model' && metric === 'acc' ? (
            <Pick label="Dataset" value={dataset} options={answerSets.map((d) => ({ id: d.id, name: d.name }))} onChange={setDataset} />
          ) : null}
        </>
      }
    />
  );
}

// ---------------------------------------------------------------- line chart 1: stale context as versions accumulate

const DENSITY_SERIES: Series[] = [
  { id: 'plain_rag', name: 'Plain RAG', color: '--c-plain', shape: 'circle' },
  { id: 'hybrid_rag', name: 'Hybrid RAG', color: '--c-hybrid', shape: 'square' },
  { id: 'plain_rag_where', name: 'Store date filter', color: '--c-store', shape: 'diamond' },
  { id: 'filtered_hybrid', name: 'Hybrid + store date filter', color: '--c-agent', shape: 'triangle', dash: true },
  { id: 'plain_rag_recensio_filter', name: 'Recensio filter', color: '--c-rec', shape: 'circle', rec: true },
];
const DENSITY_SETS = [
  { id: 'versionqa-software-firstn', name: 'VersionQA-Software' },
  { id: 'versionqa-legal-firstn', name: 'VersionQA-Legal' },
];

export function DensityFigure() {
  const [dataset, setDataset] = useState(DENSITY_SETS[0].id);
  const [metric, setMetric] = useState<'rank1Stale' | 'ctxStale' | 'rank1Correct'>('rank1Stale');
  const [set, setSet] = useState<'fixed' | 'covered'>('fixed');
  const [chart, setChart] = useState<Chart>('line');
  const [shown, setShown] = useState(DENSITY_SERIES.map((s) => s.id));
  const f = useMemo<Frame>(() => {
    const pts_ = data.density.points.filter((p) => p.dataset === dataset && p.set === set);
    const ns = [...new Set(pts_.map((p) => p.versions))].sort((a, b) => a - b);
    const cells: Frame['cells'] = {};
    for (const s of DENSITY_SERIES)
      for (const p of pts_.filter((x) => x.system === s.id)) {
        const c = p[metric];
        cells[key(s.id, String(p.versions))] = {
          v: c.mean,
          lo: c.lo,
          hi: c.hi,
          n: c.n,
          tip: [
            `${s.name} · ${p.versions} version${p.versions === 1 ? '' : 's'} per document`,
            `${RET_LABEL[metric]}: ${pct(c.mean)}, 95% CI [${pct(c.lo)} – ${pct(c.hi)}]`,
            `n = ${c.n} questions (${c.k} counted) · Recensio ${p.recensio}`,
          ],
        };
      }
    const ds = DENSITY_SETS.find((d) => d.id === dataset)!.name;
    return {
      label: `${RET_LABEL[metric]} as versions accumulate, ${ds}`,
      cats: ns.map((n) => ({ id: String(n), label: `${n} version${n === 1 ? '' : 's'}`, short: `N = ${n}` })),
      series: DENSITY_SERIES,
      cells,
      fmt: (v) => pct(v),
      tick: (v) => `${Math.round(v * 100)}%`,
      axis: `${RET_LABEL[metric]}, share of questions`,
      xAxis: 'versions kept per document',
    };
  }, [dataset, metric, set]);
  return (
    <Card
      f={f}
      chart={chart}
      charts={['line', 'bars', 'dots', 'heat']}
      setChart={setChart}
      shown={shown}
      setShown={setShown}
      controls={
        <>
          <Seg label="Dataset" value={dataset} options={DENSITY_SETS} onChange={setDataset} />
          <Pick
            label="Metric"
            value={metric}
            options={[
              { id: 'rank1Stale' as const, name: 'Stale at rank 1' },
              { id: 'ctxStale' as const, name: 'Stale anywhere in the top 10' },
              { id: 'rank1Correct' as const, name: 'Rank-1 correct version' },
            ]}
            onChange={setMetric}
          />
          <Seg
            label="Questions"
            value={set}
            options={[
              { id: 'fixed' as const, name: 'Same questions' },
              { id: 'covered' as const, name: 'All answerable' },
            ]}
            onChange={setSet}
          />
        </>
      }
      footer={
        <p className="bx-note">
          The density sweep: each corpus keeps only the first N versions of every document. &ldquo;Same questions&rdquo; are those whose answer is
          in the first version, so the questions stay fixed while superseded and later versions pile up; &ldquo;all answerable&rdquo; adds the
          questions each N can answer. Wilson 95% intervals. Run on {data.density.dates[0]} at Recensio {data.density.refs.recensio} (the
          baselines do not use Recensio and ran at {data.density.refs.baselines}); the main matrix above uses {data.meta.recensio}. Lines at 0%
          overlap: hover a column to read every system.
        </p>
      }
    />
  );
}

// ---------------------------------------------------------------- line chart 2: latency as the corpus grows

const PERF_STYLE: Record<string, Pick<Series, 'color' | 'shape' | 'dash' | 'rec'>> = {
  'chroma.raw': { color: '--c-plain', shape: 'circle', dash: true },
  'chroma.where': { color: '--c-store', shape: 'diamond' },
  'wrap.pushdown': { color: '--c-rec', shape: 'circle', rec: true },
  'wrap.post_filter': { color: '--c-rec2', shape: 'diamond', rec: true, dash: true },
  'wrap.fusion': { color: '--c-latest', shape: 'triangle' },
  'ledger.search': { color: '--c-agent', shape: 'square' },
};

export function LatencyFigure() {
  const [stat, setStat] = useState<'p50' | 'p95'>('p50');
  const [chart, setChart] = useState<Chart>('line');
  const [shown, setShown] = useState(['chroma.raw', 'chroma.where', 'wrap.pushdown', 'wrap.post_filter']);
  const perf = data.perf;
  const f = useMemo<Frame>(() => {
    const series: Series[] = perf.methods.map((p) => ({ id: p.id, name: p.name, ...PERF_STYLE[p.id] }));
    const cells: Frame['cells'] = {};
    perf.methods.forEach((p, mi) =>
      perf.sizes.forEach((s, i) => {
        cells[key(p.id, String(s.target))] = {
          v: p[stat][i],
          n: p.n[i],
          tip: [`${series[mi].name} · ${s.records.toLocaleString('en-US')} records`, `median ${ms(p.p50[i])} · p95 ${ms(p.p95[i])}`, `${p.n[i]} timed queries, k = ${perf.k}`],
        };
      }),
    );
    return {
      label: `Search latency (${stat === 'p50' ? 'median' : 'p95'}) as the corpus grows`,
      cats: perf.sizes.map((s) => ({ id: String(s.target), label: `${s.records.toLocaleString('en-US')} records`, short: `${s.target / 1000}k` })),
      series,
      cells,
      log: true,
      fmt: ms,
      tick: (v) => (v >= 1000 ? `${v / 1000} s` : `${v} ms`),
      axis: `${stat === 'p50' ? 'median' : '95th percentile'} search latency, log scale`,
      xAxis: 'records in the store',
    };
  }, [stat, perf]);
  return (
    <Card
      f={f}
      chart={chart}
      charts={['line', 'dots', 'heat']}
      setChart={setChart}
      shown={shown}
      setShown={setShown}
      controls={
        <Seg
          label="Statistic"
          value={stat}
          options={[
            { id: 'p50' as const, name: 'Median' },
            { id: 'p95' as const, name: 'p95' },
          ]}
          onChange={setStat}
        />
      }
      footer={
        <p className="bx-note">
          From <code>benchmarks/perf/results/results.json</code> in this repository (generated {perf.generated}; Recensio {perf.recensio}):
          a seeded synthetic corpus in Chroma with hashed embeddings, so the times measure Recensio and the store, not an embedding model.
          {` ${perf.machine}.`} Each point is the median or 95th percentile of {perf.queries} timed queries; no interval is computed, so the p95
          view stands in for the spread. Method in <Link href="/docs/performance">Performance</Link>.
        </p>
      }
    />
  );
}

// ---------------------------------------------------------------- line chart 3: accuracy across datasets, per model

export function ProfileFigure() {
  const [system, setSystem] = useState('plain_rag_recensio_agent');
  const [chart, setChart] = useState<Chart>('line');
  const [shown, setShown] = useState(MODEL_SERIES.map((s) => s.id));
  const f = useMemo<Frame>(() => {
    const sys = SYSTEMS.find((s) => s.id === system)!;
    const cells: Frame['cells'] = {};
    for (const m of data.byModel)
      for (const d of answerSets) {
        const c = m.cells.find((x) => x.dataset === d.id && x.system === system)!;
        cells[key(m.model, d.id)] = { v: c.acc, lo: c.lo, hi: c.hi, n: c.scored, tip: [`${m.model} · ${d.name}`, `${sys.name}: ${pct(c.acc)} correct [${pct(c.lo)} – ${pct(c.hi)}]`, `n = ${c.scored} scored of ${c.rows} answers`] };
      }
    const acc = (m: (typeof data.byModel)[number], ds: string, s: string) => m.cells.find((x) => x.dataset === ds && x.system === s)!.acc;
    return {
      label: `${sys.name}: answer accuracy across datasets, one line per model`,
      cats: answerSets.map(dsCat),
      series: MODEL_SERIES,
      cells,
      fmt: (v) => pct(v),
      tick: (v) => `${Math.round(v * 100)}%`,
      axis: `${sys.name}, answer accuracy`,
      summary: data.byModel.map((m) => {
        const over = answerSets.filter((d) => acc(m, d.id, 'plain_rag_recensio_agent') > acc(m, d.id, 'plain_rag')).length;
        const ahead = answerSets.filter((d) => acc(m, d.id, 'plain_rag_recensio_agent') > acc(m, d.id, 'plain_rag_where_agent')).length;
        return `${m.model}: Recensio agent above plain RAG on ${over} of ${answerSets.length}, above the date-filter agent on ${ahead}`;
      }),
      note: `${data.meta.questionsPerDataset} seeded questions per dataset and model; 95% bootstrap intervals. Parallel lines mean the models agree on which datasets are hard.`,
    };
  }, [system]);
  return (
    <Card
      f={f}
      chart={chart}
      charts={['line', 'bars', 'dots', 'heat']}
      setChart={setChart}
      shown={shown}
      setShown={setShown}
      controls={<Pick label="System" value={system} options={data.answerSystems.map((s) => ({ id: s.id, name: s.name }))} onChange={setSystem} />}
    />
  );
}
