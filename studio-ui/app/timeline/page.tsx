"use client";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { api, type TimelineItem } from "@/lib/api";
import { addDays, dayNumber, todayISO } from "@/lib/format";
import { useStudio } from "@/lib/state";
import { statuses, useTime } from "@/lib/time";
import { fmtDay } from "@/components/rail";
import { href, useParams } from "@/lib/url";
import { Badge, Empty, ErrorNote, Field, Input, Mark, PageHead, Panel, Select, Spinner, cx } from "@/components/ui";

function tone(i: TimelineItem, st?: string) {
  if (st === "in force") return "bg-grad";
  if (i.status === "withdrawn" || st === "withdrawn") return "bg-del";
  if (i.status === "draft") return "bg-draft";
  if (st === "scheduled") return "bg-panel !text-warn border border-dashed border-warn";
  if (i.scope) return "bg-pin";
  return "bg-faint";
}

export default function TimelinePage() {
  const { scope } = useStudio();
  const { get, set } = useParams();
  const time = useTime();
  const q = useQuery({ queryKey: ["timeline", scope], queryFn: () => api.get<{ today: string; items: TimelineItem[] }>("/timeline", { scope }) });
  const kind = get("kind");
  const focus = get("focus");
  const changedOnly = get("changed", "1") === "1";
  const items = useMemo(() => (q.data?.items ?? []).filter((i) => !kind || i.kind === kind), [q.data, kind]);
  const allDates = items.map((i) => i.effective_from);
  const today = todayISO();
  const from = get("from") || (allDates.length ? addDays(allDates.reduce((a, b) => (a < b ? a : b)), -20) : today);
  const to = get("to") || (allDates.length ? addDays([...allDates, today].reduce((a, b) => (a > b ? a : b)), 40) : today);
  const { status } = useMemo(() => statuses(q.data?.items ?? [], time.asOf, time.knownAtISO, scope), [q.data, time.asOf, time.knownAtISO, scope]);
  const lo = dayNumber(from);
  const hi = Math.max(lo + 1, dayNumber(to));
  const x = (d: string) => `${((dayNumber(d) - lo) / (hi - lo)) * 100}%`;

  const lanes = useMemo(() => {
    const m = new Map<string, TimelineItem[]>();
    for (const i of items) m.set(i.document_key, [...(m.get(i.document_key) ?? []), i]);
    return [...m.entries()]
      .filter(([, vs]) => !changedOnly || vs.length > 1)
      .sort((a, b) => (a[0] === focus ? -1 : b[0] === focus ? 1 : a[0].localeCompare(b[0])));
  }, [items, changedOnly, focus]);
  const kinds = [...new Set((q.data?.items ?? []).map((i) => i.kind))].sort();
  const months = useMemo(() => {
    const out: string[] = [];
    const d = new Date(`${from.slice(0, 7)}-01T00:00:00Z`);
    while (d.toISOString().slice(0, 10) <= to) {
      out.push(d.toISOString().slice(0, 10));
      d.setUTCMonth(d.getUTCMonth() + 1);
    }
    return out;
  }, [from, to]);
  const byMonth = useMemo(() => {
    const m = new Map<string, TimelineItem[]>();
    for (const i of items.filter((i) => i.effective_from >= from && i.effective_from <= to)) {
      const k = i.effective_from.slice(0, 7);
      m.set(k, [...(m.get(k) ?? []), i]);
    }
    return [...m.entries()].sort((a, b) => b[0].localeCompare(a[0]));
  }, [items, from, to]);

  if (q.isLoading) return <Spinner />;
  const diffHref = (i: TimelineItem) => href("/documents/", { id: i.document_key, v: i.version_id, tab: i.parent_id ? "diff" : "text", from: i.parent_id, to: i.version_id, as_of: i.effective_from });
  const live = items.filter((i) => status(i) === "in force").length;
  return (
    <div className="mx-auto max-w-[1320px] space-y-4 px-6 pb-10 pt-6">
      <PageHead n="01" label={`Effective dates · the line is ${fmtDay(time.asOf)}`} title={<>{live} versions <em className="text-grad">in force</em> across {lanes.length} documents</>}>
        Each mark is a version coming into force. Filled marks are in force on the rail&apos;s date; hatched orange ones are scheduled after it; faded ones were not yet learned{time.knownAt ? " as known then" : ""}.
      </PageHead>
      <ErrorNote error={q.error} />
      <div className="flex flex-wrap items-end gap-2">
        <Field label="From"><Input type="date" value={from} onChange={(e) => set({ from: e.target.value })} className="w-[132px] font-mono" /></Field>
        <Field label="To"><Input type="date" value={to} onChange={(e) => set({ to: e.target.value })} className="w-[132px] font-mono" /></Field>
        <Field label="Kind">
          <Select value={kind} onChange={(e) => set({ kind: e.target.value })}>
            <option value="">all</option>
            {kinds.map((k) => <option key={k}>{k}</option>)}
          </Select>
        </Field>
        <label className="flex h-7 items-center gap-1.5 text-[12px] text-muted">
          <input type="checkbox" checked={changedOnly} onChange={(e) => set({ changed: e.target.checked ? null : "0" })} /> only documents with revisions
        </label>
        <div className="ml-auto flex gap-1 text-[11px]">
          <Badge tone="accent">in force</Badge><Badge>superseded</Badge><Badge tone="warn">scheduled</Badge><Badge tone="draft">draft</Badge><Badge tone="del">withdrawn</Badge><Badge tone="pin">scope overlay</Badge>
        </div>
      </div>
      <Panel title={`Effective dates · ${lanes.length} documents`} bodyClass="p-0">
        <div className="relative">
          <div className="sticky top-0 z-10 ml-[220px] h-6 border-b border-line bg-panel">
            {months.map((m) => (
              <span key={m} className="absolute top-1 -translate-x-px border-l border-line pl-1 font-mono text-[10px] text-faint" style={{ left: x(m) }}>
                {m.slice(5, 7) === "01" ? <b className="text-muted">{m.slice(0, 4)}</b> : m.slice(5, 7)}
              </span>
            ))}
          </div>
          <div className="pointer-events-none absolute top-0 bottom-0 ml-[220px] w-[calc(100%-220px)]">
            <span className="absolute top-0 bottom-0 w-px border-l border-dashed border-brand/50" style={{ left: x(today) }} title="today" />
            <span className="absolute top-0 bottom-0 w-[1.5px] bg-fg transition-[left] duration-300" style={{ left: x(time.asOf) }} title={`as of ${time.asOf}`} />
          </div>
          {lanes.length === 0 && <Empty>No documents in range.</Empty>}
          {lanes.map(([key, vs]) => (
            <div key={key} className={cx("flex h-7 items-center border-b border-line/50 hover:bg-sunken", key === focus && "bg-accent-soft")}>
              <Link href={href("/documents/", { id: key })} className="w-[220px] shrink-0 truncate px-3 font-mono text-[11px] text-fg hover:text-accent" title={vs[0].title}>
                {key}
              </Link>
              <div className="relative h-full flex-1">
                {vs.length > 1 && (
                  <span className="absolute top-1/2 h-px bg-line-strong" style={{ left: x(vs[0].effective_from), right: `calc(100% - ${x(vs[vs.length - 1].effective_from)})` }} />
                )}
                {vs.map((i) => (
                  <Link
                    key={i.version_id}
                    href={diffHref(i)}
                    title={`v${i.number} · in force from ${i.effective_from}${i.future ? " (future)" : ""}\n${i.status}${i.scope ? " · scope overlay" : ""}\n+${i.added} −${i.removed}${i.note ? `\n${i.note}` : ""}`}
                    className={cx(
                      "absolute top-1/2 grid h-4 min-w-4 -translate-x-1/2 -translate-y-1/2 place-items-center rounded px-0.5 font-mono text-[9px] font-semibold text-white ring-2 ring-panel transition-[transform,opacity] hover:z-10 hover:scale-125",
                      tone(i, status(i)),
                      i.status === "draft" && "opacity-80",
                      status(i) === "not learned yet" && "opacity-25",
                    )}
                    style={{ left: x(i.effective_from) }}
                  >
                    {i.number}
                  </Link>
                ))}
              </div>
            </div>
          ))}
        </div>
      </Panel>
      <Mark n="02" label="What changed when" />
      <Panel title="By month of effect" bodyClass="p-0">
        {byMonth.length === 0 && <Empty>No changes in range.</Empty>}
        {byMonth.map(([m, vs]) => (
          <div key={m} className="border-b border-line last:border-0">
            <div className="bg-sunken px-4 py-1 font-mono text-[11px] font-semibold text-muted">{m}{m > today.slice(0, 7) && <Badge tone="warn" className="ml-2">future</Badge>}</div>
            <ul>
              {vs.map((i) => (
                <li key={i.version_id} className="flex items-center gap-2 px-3 py-1 text-[12px] hover:bg-sunken">
                  <span className="w-[84px] font-mono text-[11px] text-muted">{i.effective_from}</span>
                  <span className={cx("size-2 rounded-full", tone(i, status(i)))} />
                  <Link href={diffHref(i)} className="font-mono text-accent hover:underline">{i.document_key} v{i.number}</Link>
                  <span className="font-mono text-[11px]"><span className="text-add">+{i.added}</span> <span className="text-del">−{i.removed}</span></span>
                  {i.status !== "published" && <Badge tone={i.status === "draft" ? "draft" : "del"}>{i.status}</Badge>}
                  <span className="truncate text-muted">{i.note}</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </Panel>
    </div>
  );
}
