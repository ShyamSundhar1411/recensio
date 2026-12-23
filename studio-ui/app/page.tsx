"use client";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { api, type Overview } from "@/lib/api";
import { fmtBytes, fmtDate, fmtTime, short } from "@/lib/format";
import { useStudio } from "@/lib/state";
import { href } from "@/lib/url";
import { Badge, Empty, ErrorNote, Panel, Spinner, Stat } from "@/components/ui";

export default function OverviewPage() {
  const { scope } = useStudio();
  const q = useQuery({ queryKey: ["overview", scope], queryFn: () => api.get<Overview>("/overview", { scope }) });
  if (q.isLoading) return <Spinner />;
  if (q.error) return <div className="p-4"><ErrorNote error={q.error} /></div>;
  const o = q.data!;
  const c = o.counts;
  return (
    <div className="space-y-3 p-4">
      <div className="grid grid-cols-[repeat(auto-fill,minmax(130px,1fr))] gap-2">
        <Stat label="Documents" value={c.documents} />
        <Stat label="Versions" value={c.versions} hint={`${c.drafts} draft · ${c.withdrawn} withdrawn`} />
        <Stat label="Segments" value={c.segments} hint={`${c.snapshots} snapshots`} />
        <Stat label="Edges" value={c.edges} hint={c.edge_source === "stored" ? "edge table" : "derived"} />
        <Stat label="Pins" value={c.pins} />
        <Stat label="Future-dated" value={c.future} tone={Number(c.future) ? "warn" : undefined} />
        <Stat label="Storage" value={fmtBytes(o.storage.bytes)} />
        <Stat label="Growth" value={`${fmtBytes(o.storage.growth_per_week)}/wk`} hint="last 4 weeks" />
      </div>

      {o.storage.alerts.length > 0 && (
        <div className="rounded-lg border border-warn/40 bg-warn-soft px-3 py-2 text-[12px] text-warn">
          {o.storage.alerts.map((a, i) => (
            <div key={i}>
              {a.document ? `${a.document}: ` : ""}
              {a.detail}
            </div>
          ))}
        </div>
      )}

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1.4fr)_minmax(0,1fr)]">
        <Panel title="Recent publishes and withdrawals" bodyClass="p-0">
          {o.events.length === 0 ? (
            <Empty>No versions yet.</Empty>
          ) : (
            <table className="w-full text-[12px]">
              <thead className="text-left text-[11px] text-faint">
                <tr className="border-b border-line">
                  <th className="px-3 py-1.5 font-medium">When</th>
                  <th className="px-2 py-1.5 font-medium">Event</th>
                  <th className="px-2 py-1.5 font-medium">Document</th>
                  <th className="px-2 py-1.5 font-medium">In force</th>
                  <th className="px-3 py-1.5 font-medium">Note</th>
                </tr>
              </thead>
              <tbody>
                {o.events.map((e) => (
                  <tr key={`${e.kind}-${e.version_id}`} className="border-b border-line/60 last:border-0 hover:bg-sunken">
                    <td className="px-3 py-1.5 font-mono text-[11px] text-muted whitespace-nowrap">{fmtTime(e.at)}</td>
                    <td className="px-2 py-1.5">
                      <Badge tone={e.kind === "withdraw" ? "del" : e.kind === "draft" ? "draft" : "add"}>{e.kind}</Badge>
                    </td>
                    <td className="px-2 py-1.5 whitespace-nowrap">
                      <Link className="text-accent hover:underline" href={href("/documents/", { id: e.document_key, v: e.version_id })}>
                        {e.document_key}
                      </Link>{" "}
                      <span className="font-mono text-muted">v{e.version}</span>
                      {e.scope && <Badge className="ml-1">{short(e.scope, 10)}</Badge>}
                    </td>
                    <td className="px-2 py-1.5 font-mono text-[11px] whitespace-nowrap">{fmtDate(e.effective_from)}</td>
                    <td className="max-w-[340px] truncate px-3 py-1.5 text-muted" title={e.reason ?? e.note}>
                      {e.kind === "withdraw" ? e.reason : e.note}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>

        <div className="min-w-0 space-y-3">
          <Panel
            title={`Needs attention (${o.attention.length})`}
            actions={<code className="font-mono text-[10px] text-faint" title="Configure with --attention">/{o.attention_rule}/i</code>}
            bodyClass="p-0"
          >
            {o.attention.length === 0 ? (
              <Empty>Nothing matches the rule.</Empty>
            ) : (
              <ul className="divide-y divide-line">
                {o.attention.map((a) => (
                  <li key={a.document_id} className="px-3 py-2">
                    <Link className="text-[12px] font-medium text-accent hover:underline" href={href("/documents/", { id: a.document_key })}>
                      {a.document_key}
                    </Link>
                    <ul className="mt-1 space-y-0.5">
                      {a.matches.slice(0, 3).map((m, i) => (
                        <li key={i} className="flex gap-2 text-[12px]">
                          <Badge tone="warn">{m.where}{m.version ? ` v${m.version}` : ""}</Badge>
                          <span className="truncate text-muted" title={m.text}>{m.text}</span>
                        </li>
                      ))}
                      {a.matches.length > 3 && <li className="text-[11px] text-faint">+{a.matches.length - 3} more</li>}
                    </ul>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title={`Empty documents (${o.empty.length})`} bodyClass="p-0">
            {o.empty.length === 0 ? (
              <Empty>Every document has text in force.</Empty>
            ) : (
              <ul className="divide-y divide-line">
                {o.empty.map((e) => (
                  <li key={e.document_id} className="flex items-center justify-between px-3 py-1.5 text-[12px]">
                    <Link className="text-accent hover:underline" href={href("/documents/", { id: e.document_key })}>{e.document_key}</Link>
                    <span className="text-muted">{e.reason}</span>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title={`Orphan segments (${o.orphans.count})`} bodyClass="p-0">
            {o.orphans.count === 0 ? (
              <Empty>No segment is unreferenced.</Empty>
            ) : (
              <ul className="divide-y divide-line">
                {o.orphans.sample.map((s) => (
                  <li key={s.segment_id} className="flex gap-2 px-3 py-1.5 text-[12px]">
                    <code className="font-mono text-[11px] text-faint">{short(s.segment_id)}</code>
                    <span className="truncate text-muted">{s.text}</span>
                  </li>
                ))}
                <li className="px-3 py-1.5 text-[11px] text-faint">Compaction garbage-collects orphans.</li>
              </ul>
            )}
          </Panel>
        </div>
      </div>

      <Panel title="Largest documents" bodyClass="p-0">
        <table className="w-full text-[12px]">
          <thead className="text-left text-[11px] text-faint">
            <tr className="border-b border-line">
              <th className="px-3 py-1.5 font-medium">Document</th>
              <th className="px-2 py-1.5 text-right font-medium">Versions</th>
              <th className="px-2 py-1.5 text-right font-medium">Segments</th>
              <th className="px-2 py-1.5 text-right font-medium">Snapshots</th>
              <th className="px-2 py-1.5 text-right font-medium">Pinned</th>
              <th className="px-3 py-1.5 text-right font-medium">Size</th>
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {o.storage.by_document.map((r) => (
              <tr key={r.id} className="border-b border-line/60 last:border-0 hover:bg-sunken">
                <td className="px-3 py-1.5">
                  <Link className="text-accent hover:underline" href={href("/documents/", { id: r.key })}>{r.key}</Link>
                </td>
                <td className="px-2 py-1.5 text-right">{r.versions}</td>
                <td className="px-2 py-1.5 text-right">{r.segments}</td>
                <td className="px-2 py-1.5 text-right">{r.snapshots}</td>
                <td className="px-2 py-1.5 text-right">{r.pinned}</td>
                <td className="px-3 py-1.5 text-right">{fmtBytes(r.bytes)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>
    </div>
  );
}
