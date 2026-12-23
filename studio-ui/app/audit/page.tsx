"use client";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { api, type Audit, type AuditPin, type RefPart } from "@/lib/api";
import { fmtTime } from "@/lib/format";
import { useStudio } from "@/lib/state";
import { useTime } from "@/lib/time";
import { href, useParams } from "@/lib/url";
import { fmtDay } from "@/components/rail";
import { Sky } from "@/components/sky";
import { Badge, Empty, ErrorNote, Field, Input, Mark, PageHead, Panel, Select, Spinner, cx } from "@/components/ui";

const TONE: Record<string, string> = {
  "in force": "text-add",
  superseded: "text-warn",
  withdrawn: "text-del",
  "not in force yet": "text-muted",
  "nothing in force": "text-muted",
  compacted: "text-muted",
};

function Ref({ parts, raw }: { parts: RefPart[]; raw: string | null }) {
  if (!raw) return <span className="serif text-[15px] italic text-muted">No ref recorded</span>;
  return (
    <span className="flex min-w-0 flex-wrap items-center gap-1.5" title={raw}>
      {parts.map((p, i) => (
        <span key={i} className="inline-flex max-w-full items-baseline gap-1 rounded-md border border-line bg-sunken px-1.5 py-px font-mono text-[11px]">
          {p.label && <span className="text-faint">{p.label}</span>}
          <span className="truncate text-fg">{p.value.length > 28 ? `${p.value.slice(0, 12)}…${p.value.slice(-8)}` : p.value}</span>
        </span>
      ))}
    </span>
  );
}

function Rows({ pins, asOfLabel }: { pins: AuditPin[]; asOfLabel: string }) {
  const time = useTime();
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[880px] table-fixed text-[12px]">
        <thead className="text-left font-mono text-[10px] uppercase tracking-[0.08em] text-faint">
          <tr className="border-b border-line">
            <th className="w-[150px] px-4 py-2 font-normal">Recorded</th>
            <th className="w-[30%] px-2 py-2 font-normal">Relied on</th>
            <th className="w-[170px] px-2 py-2 font-normal">On {asOfLabel}</th>
            <th className="px-2 py-2 font-normal">Reason</th>
            <th className="w-[270px] px-4 py-2 text-right font-normal">Open</th>
          </tr>
        </thead>
        <tbody>
          {pins.map((p, i) => {
            const v = p.version;
            const changed = p.now.version_id && p.now.version_id !== v.id && p.now.status !== "other scope";
            const seen = p.created_at.slice(0, 16);
            return (
              <tr key={p.id} className="rise border-b border-line/70 align-top last:border-0 hover:bg-sunken" style={{ "--d": `${Math.min(i, 12) * 25}ms` } as React.CSSProperties}>
                <td className="whitespace-nowrap px-4 py-2.5 font-mono text-[11px] text-muted">{fmtTime(p.created_at)}</td>
                <td className="px-2 py-2.5">
                  <Link href={href("/documents/", { id: p.document.key, v: v.id })} className="font-medium hover:text-accent">
                    {p.document.title}
                  </Link>
                  <div className="truncate font-mono text-[11px] text-muted" title={p.document.key}>
                    {p.document.key} · <span className="text-fg">v{v.number ?? "?"}</span>
                    {v.effective_from && <> · in force from {v.effective_from}</>}
                  </div>
                </td>
                <td className="whitespace-nowrap px-2 py-2.5">
                  <span className={cx("font-medium", TONE[p.now.status])}>{p.now.status}</span>
                  {p.now.status === "other scope" && <div className="text-[11px] text-muted">an overlay of another scope</div>}
                  {changed && p.now.number !== null && (
                    <div className="font-mono text-[11px] text-muted">
                      now v{p.now.number} · since {p.now.effective_from}
                    </div>
                  )}
                </td>
                <td className="max-w-[300px] px-2 py-2.5 text-muted">{p.reason}</td>
                <td className="whitespace-nowrap px-4 py-2.5 text-right text-[11.5px]">
                  <span className="inline-flex gap-3">
                    <Link className="text-accent hover:underline" href={href("/documents/", { id: p.document.key, v: v.id, tab: "version" })}>
                      version
                    </Link>
                    {v.parent_id && (
                      <Link className="text-accent hover:underline" href={href("/documents/", { id: p.document.key, v: v.id, tab: "diff", from: v.parent_id, to: v.id })}>
                        its diff
                      </Link>
                    )}
                    {changed && (
                      <Link className="text-accent hover:underline" href={href("/documents/", { id: p.document.key, v: p.now.version_id, tab: "diff", from: v.id, to: p.now.version_id, as_of: time.raw || null })}>
                        diff to v{p.now.number}
                      </Link>
                    )}
                    <Link
                      className="text-accent hover:underline"
                      title="Resolve the document on the day it was relied on, as known at that moment"
                      href={href("/documents/", { id: p.document.key, as_of: seen.slice(0, 10), known_at: seen })}
                    >
                      as it was
                    </Link>
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export default function AuditPage() {
  const { scope } = useStudio();
  const { get, set } = useParams();
  const time = useTime();
  const document = get("document");
  const q = get("q");
  const group = get("group", "auto");
  const [text, setText] = useState(q);
  useEffect(() => setText(q), [q]);
  useEffect(() => {
    const t = setTimeout(() => text !== q && set({ q: text }), 220);
    return () => clearTimeout(t);
  }, [text, q, set]);

  const a = useQuery({
    queryKey: ["audit", scope, document, q, group, time.asOf, time.knownAtISO],
    queryFn: () => api.get<Audit>("/audit", { scope, document, q, group, as_of: time.asOf, known_at: time.knownAtISO }),
    placeholderData: (prev) => prev,
  });
  const data = a.data;
  const byId = useMemo(() => new Map((data?.pins ?? []).map((p) => [p.id, p])), [data]);
  const superseded = (data?.pins ?? []).filter((p) => ["superseded", "withdrawn", "nothing in force"].includes(p.now.status)).length;
  const asOfLabel = time.isToday ? "today" : fmtDay(time.asOf);

  return (
    <div className="relative">
      <Sky variant="band" seed={3} className="pointer-events-none absolute inset-x-0 top-0 h-[170px] w-full" />
      <div className="relative mx-auto max-w-[1320px] space-y-5 px-6 pb-10 pt-7">
        <PageHead
          n="01"
          label="Kept for audit"
          title={
            data ? (
              <>
                {data.count} {data.count === 1 ? "answer relied" : "reliances"} on <em className="text-grad">{new Set(data.pins.map((p) => p.version.id)).size} versions</em>
              </>
            ) : (
              "Kept for audit"
            )
          }
        >
          An application pins a version when an answer relied on it. Each row says what relied on which version, when it was recorded, and what is in force on {asOfLabel}
          {time.knownAt ? ", as known then" : ""}. Pinned versions are never compacted.
        </PageHead>

        <div className="flex flex-wrap items-end gap-2">
          <Field label="Search reason or ref">
            <Input data-search placeholder="Filter…  /" value={text} onChange={(e) => setText(e.target.value)} className="w-[280px]" />
          </Field>
          <Field label="Document">
            <Select value={document} onChange={(e) => set({ document: e.target.value })} className="max-w-[260px]">
              <option value="">all documents</option>
              {data?.documents.map((d) => (
                <option key={d.key} value={d.key}>
                  {d.key} ({d.pins})
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Group by">
            <Select value={group} onChange={(e) => set({ group: e.target.value === "auto" ? null : e.target.value })}>
              <option value="auto">ref, when shared</option>
              <option value="ref">ref</option>
              <option value="none">nothing (newest first)</option>
            </Select>
          </Field>
          {data && (
            <div className="ml-auto flex flex-wrap items-center gap-x-4 gap-y-1 text-[12px] text-muted">
              <span>
                <span className="font-mono text-fg">{data.count}</span> of {data.total} pins
              </span>
              <span>
                <span className="font-mono text-warn">{superseded}</span> no longer in force on {asOfLabel}
              </span>
              {data.hidden_by_known_at > 0 && (
                <span>
                  <span className="font-mono text-fg">{data.hidden_by_known_at}</span> recorded after known_at
                </span>
              )}
            </div>
          )}
        </div>

        <ErrorNote error={a.error} />
        {a.isLoading && <Spinner />}

        {data && data.total === 0 && (
          <Panel bodyClass="p-0">
            <div className="px-6 py-12 text-center">
              <p className="serif text-[24px]">Nothing has been kept for audit yet.</p>
              <p className="mt-2 text-[13px] text-muted">When an answer relies on a version, record it, and it shows up here:</p>
              <code className="mt-4 inline-block rounded-lg bg-sunken px-3 py-2 font-mono text-[12px]">await ledger.pin(version_id, &quot;Answer relied on this version&quot;, ref=&quot;run:42/answer:1&quot;)</code>
            </div>
          </Panel>
        )}
        {data && data.total > 0 && data.count === 0 && <Empty>No pin matches the filters.</Empty>}

        {data && data.count > 0 && data.grouping === "ref" && (
          <div className="space-y-4">
            <Mark n="02" label={`Grouped by ref · ${data.groups.length}`} right="one ref per run or request, as the application recorded it" />
            {data.groups.map((g) => (
              <Panel
                key={g.ref ?? ""}
                title={<Ref parts={g.ref_parts} raw={g.ref} />}
                actions={
                  <span className="font-mono text-[11px] text-faint">
                    {g.pins.length} pin{g.pins.length > 1 ? "s" : ""} · {g.documents} doc{g.documents > 1 ? "s" : ""} · {fmtTime(g.last_at)}
                  </span>
                }
                bodyClass="p-0"
              >
                <Rows pins={g.pins.map((id) => byId.get(id)!).filter(Boolean)} asOfLabel={asOfLabel} />
              </Panel>
            ))}
          </div>
        )}
        {data && data.count > 0 && data.grouping === "none" && (
          <div className="space-y-4">
            <Mark n="02" label="Newest first" />
            <Panel bodyClass="p-0">
              <Rows pins={data.pins} asOfLabel={asOfLabel} />
            </Panel>
          </div>
        )}

        {data && (
          <>
            <Mark n="03" label="Compaction" />
            <Panel bodyClass="p-0">
              {data.tombstones.length === 0 ? (
                <p className="px-4 py-4 text-[12.5px] text-muted">
                  Nothing has been compacted: every version recorded is still in the ledger. When compaction folds versions together it leaves a tombstone here, and history inside the range is
                  marked rather than silently changed.
                </p>
              ) : (
                <table className="w-full text-[12px]">
                  <thead className="text-left font-mono text-[10px] uppercase tracking-[0.08em] text-faint">
                    <tr className="border-b border-line">
                      <th className="px-4 py-2 font-normal">Compacted</th>
                      <th className="px-2 py-2 font-normal">Document</th>
                      <th className="px-2 py-2 font-normal">Versions folded</th>
                      <th className="px-2 py-2 font-normal">Recorded between</th>
                      <th className="px-4 py-2 font-normal">Reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.tombstones.map((t) => (
                      <tr key={t.id} className="border-b border-line/70 last:border-0">
                        <td className="px-4 py-2 font-mono text-[11px] text-muted">{fmtTime(t.created_at)}</td>
                        <td className="px-2 py-2">
                          <Link className="hover:text-accent" href={href("/documents/", { id: t.document_key })}>{t.document_key}</Link>
                        </td>
                        <td className="px-2 py-2 font-mono">
                          {t.numbers.map((n) => `v${n}`).join(", ")}
                          {t.into_number && <span className="text-muted"> into v{t.into_number}</span>}
                        </td>
                        <td className="px-2 py-2 font-mono text-[11px] text-muted">
                          {fmtTime(t.recorded_from)} → {fmtTime(t.recorded_to)}
                        </td>
                        <td className="px-4 py-2 text-muted">
                          <Badge>{t.reason}</Badge>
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
    </div>
  );
}
