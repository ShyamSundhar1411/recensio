"use client";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { api, type Overview } from "@/lib/api";
import { fmtBytes, fmtDate, fmtTime, short } from "@/lib/format";
import { useStudio } from "@/lib/state";
import { statuses, useTime, type VStatus } from "@/lib/time";
import { href } from "@/lib/url";
import { fmtDay, useTimeline } from "@/components/rail";
import { Sky } from "@/components/sky";
import { Badge, Empty, ErrorNote, Mark, PageHead, Panel, Spinner, Stat, cx } from "@/components/ui";

const ORDER: VStatus[] = ["in force", "superseded", "scheduled", "not learned yet", "withdrawn", "draft"];

export default function OverviewPage() {
  const { scope } = useStudio();
  const time = useTime();
  const q = useQuery({ queryKey: ["overview", scope], queryFn: () => api.get<Overview>("/overview", { scope }) });
  const tl = useTimeline();
  const standing = useMemo(() => {
    const items = tl.data?.items ?? [];
    const { inForce, status } = statuses(items, time.asOf, time.knownAtISO, scope);
    const counts = Object.fromEntries(ORDER.map((s) => [s, 0])) as Record<VStatus, number>;
    for (const i of items) counts[status(i)]++;
    const docs = new Set(items.map((i) => i.document_id)).size;
    return { counts, inForce: inForce.size, docs };
  }, [tl.data, time.asOf, time.knownAtISO, scope]);

  if (q.isLoading) return <Spinner />;
  if (q.error) return <div className="p-6"><ErrorNote error={q.error} /></div>;
  const o = q.data!;
  const c = o.counts;
  const cutoff = time.knownAtISO ?? `${time.asOf}T23:59:59Z`;
  return (
    <div className="relative">
      <Sky variant="band" seed={7} className="pointer-events-none absolute inset-x-0 top-0 h-[190px] w-full" />
      <div className="relative mx-auto max-w-[1320px] space-y-6 px-6 pb-10 pt-7">
        <PageHead
          n="01"
          label={`The ledger on ${fmtDay(time.asOf)}`}
          title={
            <>
              {standing.inForce} of {standing.docs} documents <em className="text-grad">in force</em>
            </>
          }
        >
          As of {time.isToday ? "today" : fmtDay(time.asOf)}, {time.knownAt ? "as it was known then" : "as known now"}. Move the date in the bar above and every count below follows it.
        </PageHead>

        <Mark n="02" label="Versions on this date" right={time.knownAt ? "as known then" : "as known now"} />
        <Panel bodyClass="p-0">
          <div className="grid grid-cols-3 divide-x divide-line md:grid-cols-6">
            {ORDER.map((s, i) => (
              <div key={s} className={cx("rise", i >= 3 && "max-md:border-t max-md:border-line")} style={{ "--d": `${i * 40}ms` } as React.CSSProperties}>
                <Stat label={s} value={standing.counts[s]} tone={s === "in force" ? undefined : s === "withdrawn" ? "del" : s === "scheduled" ? "warn" : undefined} />
              </div>
            ))}
          </div>
        </Panel>

        <Mark n="03" label="Contents" right="as stored now" />
        <div className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-line bg-line sm:grid-cols-4 xl:grid-cols-8">
          {[
            ["Documents", c.documents, null],
            ["Versions", c.versions, `${c.drafts} draft · ${c.withdrawn} withdrawn`],
            ["Segments", c.segments, `${c.snapshots} snapshots`],
            ["Edges", c.edges, c.edge_source === "stored" ? "edge table" : "derived"],
            ["Pins", c.pins, "kept for audit"],
            ["Future-dated", c.future, "after today"],
            ["Storage", fmtBytes(o.storage.bytes), null],
            ["Growth", `${fmtBytes(o.storage.growth_per_week)}/wk`, "last 4 weeks"],
          ].map(([l, v, h]) => (
            <div key={l as string} className="bg-panel">
              <Stat label={l as string} value={v as string} hint={h as string | null} />
            </div>
          ))}
        </div>

        {o.storage.alerts.length > 0 && (
          <div className="rounded-xl border border-warn/40 bg-warn-soft px-4 py-2.5 text-[12px] text-warn">
            {o.storage.alerts.map((a, i) => (
              <div key={i}>
                {a.document ? `${a.document}: ` : ""}
                {a.detail}
              </div>
            ))}
          </div>
        )}

        <Mark n="04" label="Activity" right={`rows after ${fmtDay(time.asOf)} are dimmed`} />
        <div className="grid gap-4 xl:grid-cols-[minmax(0,1.45fr)_minmax(0,1fr)]">
          <Panel title="Publishes, drafts and withdrawals" bodyClass="p-0">
            {o.events.length === 0 ? (
              <Empty>No versions yet.</Empty>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-[12px]">
                  <thead className="text-left font-mono text-[10px] uppercase tracking-[0.08em] text-faint">
                    <tr className="border-b border-line">
                      <th className="px-4 py-2 font-normal">Recorded</th>
                      <th className="px-2 py-2 font-normal">Event</th>
                      <th className="px-2 py-2 font-normal">Document</th>
                      <th className="whitespace-nowrap px-2 py-2 font-normal">In force from</th>
                      <th className="px-4 py-2 font-normal">Note</th>
                    </tr>
                  </thead>
                  <tbody>
                    {o.events.map((e) => (
                      <tr key={`${e.kind}-${e.version_id}`} className={cx("border-b border-line/70 transition-opacity last:border-0 hover:bg-sunken", e.at > cutoff && "opacity-40")}>
                        <td className="whitespace-nowrap px-4 py-2 font-mono text-[11px] text-muted">{fmtTime(e.at)}</td>
                        <td className="px-2 py-2">
                          <Badge tone={e.kind === "withdraw" ? "del" : e.kind === "draft" ? "draft" : "add"}>{e.kind}</Badge>
                        </td>
                        <td className="whitespace-nowrap px-2 py-2">
                          <Link className="text-fg hover:text-accent" href={href("/documents/", { id: e.document_key, v: e.version_id, as_of: time.raw || null, known_at: time.knownAt || null })}>
                            {e.document_key}
                          </Link>{" "}
                          <span className="font-mono text-muted">v{e.version}</span>
                          {e.scope && <Badge className="ml-1">{short(e.scope, 10)}</Badge>}
                        </td>
                        <td className="whitespace-nowrap px-2 py-2 font-mono text-[11px]">{fmtDate(e.effective_from)}</td>
                        <td className="max-w-[340px] truncate px-4 py-2 text-muted" title={e.reason ?? e.note}>
                          {e.kind === "withdraw" ? e.reason : e.note}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </Panel>

          <div className="min-w-0 space-y-4">
            <Panel
              title={`Needs attention · ${o.attention.length}`}
              actions={<code className="font-mono text-[10px] text-faint" title="Configure with --attention">/{o.attention_rule}/i</code>}
              bodyClass="p-0"
            >
              {o.attention.length === 0 ? (
                <Empty>Nothing matches the rule.</Empty>
              ) : (
                <ul className="divide-y divide-line">
                  {o.attention.map((a) => (
                    <li key={a.document_id} className="px-4 py-2.5">
                      <Link className="text-[12.5px] font-medium hover:text-accent" href={href("/documents/", { id: a.document_key })}>
                        {a.document_key}
                      </Link>
                      <ul className="mt-1 space-y-0.5">
                        {a.matches.slice(0, 3).map((m, i) => (
                          <li key={i} className="flex gap-2 text-[12px]">
                            <Badge tone="warn">
                              {m.where}
                              {m.version ? ` v${m.version}` : ""}
                            </Badge>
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

            <Panel title={`Empty documents · ${o.empty.length}`} bodyClass="p-0">
              {o.empty.length === 0 ? (
                <Empty>Every document has text in force.</Empty>
              ) : (
                <ul className="divide-y divide-line">
                  {o.empty.map((e) => (
                    <li key={e.document_id} className="flex items-center justify-between px-4 py-2 text-[12px]">
                      <Link className="hover:text-accent" href={href("/documents/", { id: e.document_key })}>{e.document_key}</Link>
                      <span className="text-muted">{e.reason}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>

            <Panel title={`Orphan segments · ${o.orphans.count}`} bodyClass="p-0">
              {o.orphans.count === 0 ? (
                <Empty>No segment is unreferenced.</Empty>
              ) : (
                <ul className="divide-y divide-line">
                  {o.orphans.sample.map((s) => (
                    <li key={s.segment_id} className="flex gap-2 px-4 py-2 text-[12px]">
                      <code className="font-mono text-[11px] text-faint">{short(s.segment_id)}</code>
                      <span className="truncate text-muted">{s.text}</span>
                    </li>
                  ))}
                  <li className="px-4 py-2 text-[11px] text-faint">Compaction garbage-collects orphans.</li>
                </ul>
              )}
            </Panel>
          </div>
        </div>

        <Mark n="05" label="Storage" />
        <Panel title="Largest documents" bodyClass="p-0">
          <div className="overflow-x-auto">
            <table className="w-full text-[12px]">
              <thead className="text-left font-mono text-[10px] uppercase tracking-[0.08em] text-faint">
                <tr className="border-b border-line">
                  <th className="px-4 py-2 font-normal">Document</th>
                  <th className="px-2 py-2 text-right font-normal">Versions</th>
                  <th className="px-2 py-2 text-right font-normal">Segments</th>
                  <th className="px-2 py-2 text-right font-normal">Snapshots</th>
                  <th className="px-2 py-2 text-right font-normal">Pinned</th>
                  <th className="px-4 py-2 text-right font-normal">Size</th>
                </tr>
              </thead>
              <tbody className="tabular-nums">
                {o.storage.by_document.map((r) => (
                  <tr key={r.id} className="border-b border-line/70 last:border-0 hover:bg-sunken">
                    <td className="px-4 py-2">
                      <Link className="hover:text-accent" href={href("/documents/", { id: r.key })}>{r.key}</Link>
                    </td>
                    <td className="px-2 py-2 text-right">{r.versions}</td>
                    <td className="px-2 py-2 text-right">{r.segments}</td>
                    <td className="px-2 py-2 text-right">{r.snapshots}</td>
                    <td className="px-2 py-2 text-right">{r.pinned}</td>
                    <td className="px-4 py-2 text-right">{fmtBytes(r.bytes)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>
      </div>
    </div>
  );
}
