"use client";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { api } from "@/lib/api";
import { fmtTime, num, pct } from "@/lib/format";
import { href, useParams } from "@/lib/url";
import { Badge, Empty, ErrorNote, Field, PageHead, Panel, Select, Spinner, Stat, cx } from "@/components/ui";

// The report schema written by recensio.eval (Report, Metrics, QueryResult).
type Metrics = {
  n: number;
  n_scored: number;
  recall: number | null;
  precision: number | null;
  mrr: number | null;
  ndcg: number | null;
  hit_rate: number | null;
  recall_at: Record<string, number>;
  temporal_violation_rate: number;
  violations: Record<string, number>;
  empty_rate: number;
  duplicate_rate: number;
  errors: number;
  latency_p50_ms: number;
  latency_p95_ms: number;
  channels: Record<string, { relevant: number; unique: number; hits: number; share: number }>;
};
type QueryResult = {
  id: string;
  query: string;
  tags: string[];
  k: number;
  scored: boolean;
  recall: number | null;
  rr: number | null;
  missed: string[];
  violations: Record<string, number>;
  duplicates: number;
  n_hits: number;
  error: string | null;
};
type Report = { name: string; created_at: string; k: number; config: Record<string, unknown>; wall_s: number; overall: Metrics; by_tag: Record<string, Metrics>; queries: QueryResult[] };
type Listing = { enabled: boolean; reports: { name: string; report: string; created_at: string; k: number; n: number; recall: number | null; mrr: number | null }[] };
type DiffRow = { group: string; metric: string; baseline: number | null; candidate: number | null; delta: number | null; status: string };
type Golden = { queries: { id: string; query: string; as_of?: string; known_at?: string; scope?: string; k?: number }[] };

const HOWTO = `# 1. A golden set: probes derived from your own version history,
#    plus the queries saved from the playground (reports/golden.jsonl).
from recensio.eval import save_golden, temporal_probes
save_golden(await temporal_probes(ledger), "reports/probes.jsonl")

# 2. Run it against a retriever factory (module:callable, no arguments).
python -m recensio.eval run --golden reports/golden.jsonl \\
    --pipeline mypkg.kb:retriever --out reports/baseline.json

# 3. After a change, run again and compare (or open both here).
python -m recensio.eval run --golden reports/golden.jsonl \\
    --pipeline mypkg.kb:retriever --out reports/candidate.json
python -m recensio.eval diff reports/baseline.json reports/candidate.json`;

export default function QualityPage() {
  const { get, set } = useParams();
  const list = useQuery({ queryKey: ["reports"], queryFn: () => api.get<Listing>("/reports") });
  const reports = list.data?.reports ?? [];
  const name = get("r") || reports[0]?.name || "";
  const base = get("base");
  const rep = useQuery({ queryKey: ["report", name], queryFn: () => api.get<Report>(`/reports/${encodeURIComponent(name)}`), enabled: !!name });
  const diff = useQuery({
    queryKey: ["report-diff", base, name],
    queryFn: () => api.get<{ rows: DiffRow[]; baseline: string; candidate: string }>("/reports/diff", { baseline: base, candidate: name }),
    enabled: !!base && !!name && base !== name,
  });
  const golden = useQuery({ queryKey: ["golden"], queryFn: () => api.get<Golden>("/golden") });
  const goldenById = useMemo(() => new Map((golden.data?.queries ?? []).map((c) => [c.id, c])), [golden.data]);

  if (list.isLoading) return <Spinner />;
  if (!list.data?.enabled || reports.length === 0)
    return (
      <div className="mx-auto max-w-[1320px] space-y-4 px-6 pb-10 pt-6">
        <PageHead n="01" label="Retrieval quality" title={<>Is retrieval getting <em className="text-grad">better</em>?</>} />
        <Panel title="No evaluation reports yet">
          <p className="mb-2 text-[13px] text-muted">
            {list.data?.enabled
              ? "The reports folder has no recensio.eval report (*.json) yet."
              : "Start Studio with --reports DIR to read evaluation reports and save golden queries."}{" "}
            Produce one with <code className="font-mono">recensio.eval</code>:
          </p>
          <pre className="overflow-auto rounded-md bg-sunken p-3 font-mono text-[12px]">{HOWTO}</pre>
        </Panel>
        <ErrorNote error={list.error} />
      </div>
    );

  const r = rep.data;
  const m = r?.overall;
  const failing = (r?.queries ?? []).filter((q) => q.error || Object.keys(q.violations).length || (q.scored && (q.recall ?? 0) < 1));
  const playground = (q: QueryResult) => {
    const g = goldenById.get(q.id);
    return href("/playground/", { q: q.query, as_of: g?.as_of, known_at: g?.known_at?.slice(0, 16), k: q.k });
  };

  return (
    <div className="mx-auto max-w-[1320px] space-y-4 px-6 pb-10 pt-6">
      <PageHead n="01" label="Retrieval quality" title={<>Is retrieval getting <em className="text-grad">better</em>?</>} />
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Report">
          <Select value={name} onChange={(e) => set({ r: e.target.value })}>
            {reports.map((x) => (
              <option key={x.name} value={x.name}>{x.name} · {x.report} · {fmtTime(x.created_at)}</option>
            ))}
          </Select>
        </Field>
        <Field label="Compare with baseline">
          <Select value={base} onChange={(e) => set({ base: e.target.value })}>
            <option value="">none</option>
            {reports.filter((x) => x.name !== name).map((x) => (
              <option key={x.name} value={x.name}>{x.name}</option>
            ))}
          </Select>
        </Field>
        {r && <div className="ml-auto text-[12px] text-muted">k={r.k} · {r.overall.n} queries · {r.wall_s}s · {String(r.config.retriever ?? "")} {Array.isArray(r.config.channels) ? `(${(r.config.channels as string[]).join(", ")})` : ""}</div>}
      </div>
      <ErrorNote error={rep.error} />
      {rep.isLoading && <Spinner />}
      {m && (
        <>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(118px,1fr))] gap-2">
            <Stat label={`Recall@${r!.k}`} value={num(m.recall)} />
            {Object.entries(m.recall_at).map(([c, v]) => <Stat key={c} label={`Recall@${c}`} value={num(v)} />)}
            <Stat label="MRR" value={num(m.mrr)} />
            <Stat label={`nDCG@${r!.k}`} value={num(m.ndcg)} />
            <Stat label="Precision" value={num(m.precision)} />
            <Stat label="Hit rate" value={num(m.hit_rate)} />
            <Stat label="Temporal violations" value={pct(m.temporal_violation_rate)} tone={m.temporal_violation_rate > 0 ? "del" : "add"} hint={Object.entries(m.violations).map(([k, v]) => `${k} ${v}`).join(" · ") || "none"} />
            <Stat label="Empty" value={pct(m.empty_rate)} />
            <Stat label="Duplicates" value={pct(m.duplicate_rate)} />
            <Stat label="Latency" value={`${m.latency_p50_ms.toFixed(1)} ms`} hint={`p95 ${m.latency_p95_ms.toFixed(1)} ms`} />
          </div>

          {base && (
            <Panel title={`Diff: ${base} → ${name}`} bodyClass="p-0">
              {diff.isLoading && <Spinner />}
              <ErrorNote error={diff.error} />
              {diff.data && <DiffTable rows={diff.data.rows} />}
            </Panel>
          )}

          <div className="grid gap-3 xl:grid-cols-[minmax(0,1.5fr)_minmax(0,1fr)]">
            <Panel title="Per tag" bodyClass="p-0">
              <table className="w-full text-[12px] tabular-nums">
                <thead className="text-left text-[11px] text-faint">
                  <tr className="border-b border-line">
                    {["Tag", "n", "Recall", "MRR", "nDCG", "Hit", "T-viol", "Empty", "p50 ms"].map((h, i) => (
                      <th key={h} className={cx("px-2 py-1.5 font-medium", i > 0 && "text-right", i === 0 && "pl-3")}>{h}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(r!.by_tag).map(([t, x]) => (
                    <tr key={t} className="border-b border-line/60 last:border-0 hover:bg-sunken">
                      <td className="px-3 py-1 font-mono text-[11px]">{t}</td>
                      <td className="px-2 py-1 text-right">{x.n}</td>
                      <td className="px-2 py-1 text-right">{num(x.recall)}</td>
                      <td className="px-2 py-1 text-right">{num(x.mrr)}</td>
                      <td className="px-2 py-1 text-right">{num(x.ndcg)}</td>
                      <td className="px-2 py-1 text-right">{num(x.hit_rate)}</td>
                      <td className={cx("px-2 py-1 text-right", x.temporal_violation_rate > 0 && "text-del")}>{pct(x.temporal_violation_rate)}</td>
                      <td className="px-2 py-1 text-right">{pct(x.empty_rate)}</td>
                      <td className="px-2 py-1 text-right">{x.latency_p50_ms.toFixed(1)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Panel>
            <Panel title="Channels (credited hits)" bodyClass="p-0">
              <table className="w-full text-[12px] tabular-nums">
                <thead className="text-left text-[11px] text-faint">
                  <tr className="border-b border-line">
                    <th className="px-3 py-1.5 font-medium">Channel</th>
                    <th className="px-2 py-1.5 text-right font-medium">Hits</th>
                    <th className="px-2 py-1.5 text-right font-medium">Relevant</th>
                    <th className="px-2 py-1.5 text-right font-medium">Unique</th>
                    <th className="px-3 py-1.5 text-right font-medium">Share</th>
                  </tr>
                </thead>
                <tbody>
                  {Object.entries(m.channels).map(([c, s]) => (
                    <tr key={c} className="border-b border-line/60 last:border-0">
                      <td className="px-3 py-1 font-mono">{c}</td>
                      <td className="px-2 py-1 text-right">{s.hits}</td>
                      <td className="px-2 py-1 text-right">{s.relevant}</td>
                      <td className="px-2 py-1 text-right">{s.unique}</td>
                      <td className="px-3 py-1 text-right">{pct(s.share)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </Panel>
          </div>

          <Panel title={`Failing queries (${failing.length})`} bodyClass="p-0">
            {failing.length === 0 ? (
              <Empty>Every scored query found all its targets, with no violations.</Empty>
            ) : (
              <table className="w-full text-[12px]">
                <thead className="text-left text-[11px] text-faint">
                  <tr className="border-b border-line">
                    <th className="px-3 py-1.5 font-medium">Id</th>
                    <th className="px-2 py-1.5 font-medium">Query</th>
                    <th className="px-2 py-1.5 text-right font-medium">Recall</th>
                    <th className="px-2 py-1.5 font-medium">Problem</th>
                    <th className="px-2 py-1.5 font-medium" />
                  </tr>
                </thead>
                <tbody>
                  {failing.slice(0, 300).map((q) => (
                    <tr key={q.id} className="border-b border-line/60 align-top last:border-0 hover:bg-sunken">
                      <td className="px-3 py-1 font-mono text-[11px] text-muted">{q.id}</td>
                      <td className="max-w-[420px] px-2 py-1">
                        <div className="line-clamp-2">{q.query}</div>
                        <div className="mt-0.5 flex flex-wrap gap-1">{q.tags.map((t) => <Badge key={t}>{t}</Badge>)}</div>
                      </td>
                      <td className="px-2 py-1 text-right tabular-nums">{num(q.recall)}</td>
                      <td className="px-2 py-1 text-[11px]">
                        {q.error && <div className="text-del">{q.error}</div>}
                        {Object.entries(q.violations).map(([k, v]) => <Badge key={k} tone="del">{k} {v}</Badge>)}
                        {q.missed.length > 0 && <div className="text-muted">missed: <span className="font-mono">{q.missed.join("; ")}</span></div>}
                      </td>
                      <td className="px-2 py-1 whitespace-nowrap">
                        <Link className="text-accent hover:underline" href={playground(q)}>Open in playground →</Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </Panel>
        </>
      )}
    </div>
  );
}

function DiffTable({ rows }: { rows: DiffRow[] }) {
  const overall = rows.filter((r) => r.group === "all");
  const regress = rows.filter((r) => r.status === "regression");
  return (
    <>
      {regress.length > 0 ? (
        <div className="border-b border-line bg-del-soft px-3 py-1.5 text-[12px] font-medium text-del">
          {regress.length} regression(s): {regress.map((r) => `${r.group}/${r.metric}`).join(", ")}
        </div>
      ) : (
        <div className="border-b border-line bg-add-soft px-3 py-1.5 text-[12px] text-add">No regressions.</div>
      )}
      <table className="w-full text-[12px] tabular-nums">
        <thead className="text-left text-[11px] text-faint">
          <tr className="border-b border-line">
            <th className="px-3 py-1.5 font-medium">Metric</th>
            <th className="px-2 py-1.5 text-right font-medium">Baseline</th>
            <th className="px-2 py-1.5 text-right font-medium">Candidate</th>
            <th className="px-2 py-1.5 text-right font-medium">Δ</th>
            <th className="px-3 py-1.5 font-medium">Status</th>
          </tr>
        </thead>
        <tbody>
          {overall.map((r) => (
            <tr key={r.metric} className={cx("border-b border-line/60 last:border-0", r.status === "regression" && "bg-del-soft text-del")}>
              <td className="px-3 py-1 font-mono">{r.metric}</td>
              <td className="px-2 py-1 text-right">{num(r.baseline)}</td>
              <td className="px-2 py-1 text-right">{num(r.candidate)}</td>
              <td className="px-2 py-1 text-right">{r.delta === null ? "—" : `${r.delta > 0 ? "+" : ""}${r.delta.toFixed(4)}`}</td>
              <td className="px-3 py-1">
                <Badge tone={r.status === "regression" ? "del" : r.status === "better" ? "add" : r.status === "worse" ? "warn" : "neutral"}>{r.status}</Badge>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}
