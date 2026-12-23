"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type DiffT, type DocDetail, type DocItem, type Resolution, type Version } from "@/lib/api";
import { addDays, dayNumber, fmtDate, fmtTime, fromDayNumber, short, todayISO } from "@/lib/format";
import { statuses, useTime } from "@/lib/time";
import { useStudio } from "@/lib/state";
import { href, useParams } from "@/lib/url";
import { layoutLanes } from "@/components/dag";
import { fmtDay } from "@/components/rail";
import { DiffView, ProvenanceText, versionColor } from "@/components/text";
import { Badge, Button, Confirm, Empty, ErrorNote, Field, Input, Mark, PageHead, Panel, Select, Spinner, Tabs, cx } from "@/components/ui";

export default function DocumentsPage() {
  const { get } = useParams();
  const id = get("id");
  return id ? <DocumentDetail docRef={id} /> : <DocumentList />;
}

// -- list ------------------------------------------------------------------------

function DocumentList() {
  const { scope } = useStudio();
  const { get, set } = useParams();
  const router = useRouter();
  const time = useTime();
  const kind = get("kind");
  const q = get("q");
  const flag = get("flag");
  const [text, setText] = useState(q);
  useEffect(() => setText(q), [q]);
  useEffect(() => {
    const t = setTimeout(() => text !== q && set({ q: text }), 200);
    return () => clearTimeout(t);
  }, [text, q, set]);
  const all = useQuery({
    queryKey: ["documents", scope, time.asOf, time.knownAtISO],
    queryFn: () => api.get<DocItem[]>("/documents", { scope, as_of: time.asOf, known_at: time.knownAtISO }),
    placeholderData: (prev) => prev,
  });
  const inForce = (all.data ?? []).filter((d) => d.in_force).length;
  const kinds = useMemo(() => {
    const m = new Map<string, number>();
    for (const d of all.data ?? []) m.set(d.kind, (m.get(d.kind) ?? 0) + 1);
    return [...m.entries()].sort();
  }, [all.data]);
  const rows = useMemo(() => {
    const needle = q.toLowerCase();
    return (all.data ?? []).filter(
      (d) =>
        (!kind || d.kind === kind) &&
        (!needle || d.key.toLowerCase().includes(needle) || d.title.toLowerCase().includes(needle)) &&
        (!flag ||
          (flag === "attention" && d.attention) ||
          (flag === "future" && d.future) ||
          (flag === "drafts" && d.drafts > 0) ||
          (flag === "withdrawn" && d.withdrawn > 0) ||
          (flag === "pinned" && d.pins > 0) ||
          (flag === "branched" && d.overlays > 0)),
    );
  }, [all.data, kind, q, flag]);
  const [cursor, setCursor] = useState(0);
  const parent = useRef<HTMLDivElement>(null);
  const v = useVirtualizer({ count: rows.length, getScrollElement: () => parent.current, estimateSize: () => 32, overscan: 12 });
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "SELECT" || e.metaKey || e.ctrlKey) return;
      if (e.key === "j" || e.key === "ArrowDown") {
        e.preventDefault();
        setCursor((c) => {
          const n = Math.min(rows.length - 1, c + 1);
          v.scrollToIndex(n);
          return n;
        });
      } else if (e.key === "k" || e.key === "ArrowUp") {
        e.preventDefault();
        setCursor((c) => {
          const n = Math.max(0, c - 1);
          v.scrollToIndex(n);
          return n;
        });
      } else if (e.key === "Enter" && rows[cursor]) router.push(href("/documents/", { id: rows[cursor].key, as_of: time.raw || null, known_at: time.knownAt || null }));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [rows, cursor, router, v, time.raw, time.knownAt]);

  const COLS = "grid-cols-[minmax(180px,1.1fr)_minmax(180px,1.5fr)_84px_64px_150px_100px_150px]";
  return (
    <div className="mx-auto flex h-full max-w-[1320px] flex-col gap-4 px-6 pb-6 pt-6">
      <PageHead n="01" label={`Documents on ${fmtDay(time.asOf)}`} title={<>{inForce} of {all.data?.length ?? 0} with a version <em className="text-grad">in force</em></>} />
      <div className="flex flex-wrap items-end gap-2">
        <Field label="Key or title">
          <Input data-search placeholder="Filter…  /" value={text} onChange={(e) => setText(e.target.value)} className="w-[260px]" />
        </Field>
        <Field label="Kind">
          <Select value={kind} onChange={(e) => set({ kind: e.target.value })}>
            <option value="">all kinds</option>
            {kinds.map(([k, n]) => (
              <option key={k} value={k}>
                {k} ({n})
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Show">
          <Select value={flag} onChange={(e) => set({ flag: e.target.value })}>
            <option value="">everything</option>
            <option value="attention">needs attention</option>
            <option value="future">future-dated</option>
            <option value="drafts">with drafts</option>
            <option value="withdrawn">with withdrawals</option>
            <option value="pinned">pinned</option>
            <option value="branched">with scope overlays</option>
          </Select>
        </Field>
        <div className="ml-auto text-[12px] text-muted">
          {rows.length} of {all.data?.length ?? 0} · <span className="text-faint">j/k to move, Enter to open</span>
        </div>
      </div>
      {all.isLoading && <Spinner />}
      <ErrorNote error={all.error} />
      <div className="rise flex min-h-[320px] flex-1 flex-col overflow-hidden rounded-xl border border-line bg-panel shadow-[var(--shadow)]">
        <div className="overflow-x-auto scroll-thin flex min-h-0 flex-1 flex-col">
        <div className={cx("grid min-w-[900px] border-b border-line px-4 py-2 font-mono text-[10px] uppercase tracking-[0.08em] text-faint", COLS)}>
          <span>Key</span>
          <span>Title</span>
          <span>Kind</span>
          <span className="text-right">Versions</span>
          <span className="pl-4">In force on the date</span>
          <span>Latest date</span>
          <span>Flags</span>
        </div>
        <div ref={parent} className="min-h-0 min-w-[900px] flex-1 overflow-auto scroll-thin">
          {rows.length === 0 && !all.isLoading && <Empty>No documents match.</Empty>}
          <div style={{ height: v.getTotalSize(), position: "relative" }}>
            {v.getVirtualItems().map((r) => {
              const d = rows[r.index];
              return (
                <Link
                  key={d.id}
                  href={href("/documents/", { id: d.key, as_of: time.raw || null, known_at: time.knownAt || null })}
                  onMouseEnter={() => setCursor(r.index)}
                  className={cx(
                    "absolute left-0 grid h-8 w-full items-center border-b border-line/60 px-4 text-[12px] transition-colors",
                    COLS,
                    r.index === cursor ? "bg-sunken shadow-[inset_2px_0_0_var(--brand)]" : "hover:bg-sunken",
                  )}
                  style={{ transform: `translateY(${r.start}px)` }}
                >
                  <span className="truncate font-mono text-[12px] text-fg">{d.key}</span>
                  <span className="truncate text-muted">{d.title}</span>
                  <span><Badge>{d.kind}</Badge></span>
                  <span className="text-right tabular-nums">{d.versions}</span>
                  <span className="pl-4 font-mono text-[11px]">{d.in_force ? <><span className="text-fg">v{d.in_force.number}</span> <span className="text-muted">since {d.in_force.effective_from}</span></> : <span className="text-faint">nothing in force</span>}</span>
                  <span className="font-mono text-[11px] text-muted">{fmtDate(d.latest_effective)}</span>
                  <span className="flex gap-1 overflow-hidden">
                    {d.attention && <Badge tone="warn" title="Needs attention">!</Badge>}
                    {d.future && <Badge tone="warn">future</Badge>}
                    {d.drafts > 0 && <Badge tone="draft">{d.drafts} draft</Badge>}
                    {d.withdrawn > 0 && <Badge tone="del">{d.withdrawn} wd</Badge>}
                    {d.pins > 0 && <Badge tone="pin">{d.pins} pin</Badge>}
                    {d.overlays > 0 && <Badge>overlay</Badge>}
                    {d.scope && <Badge title={d.scope}>scoped</Badge>}
                  </span>
                </Link>
              );
            })}
          </div>
        </div>
        </div>
      </div>
    </div>
  );
}

// -- detail ----------------------------------------------------------------------

const STATUS_TONE: Record<string, string> = {
  "in force": "text-warn",
  superseded: "text-faint",
  scheduled: "text-muted",
  "not learned yet": "text-faint",
  withdrawn: "text-del",
  draft: "text-draft",
};

/** The version history as the landing's rail: lanes of in-force spans on a date axis. */
function VersionRail({
  versions,
  selected,
  onSelect,
  inForce,
  asOf,
  knownAt,
  scope,
}: {
  versions: Version[];
  selected: string | null;
  onSelect: (id: string) => void;
  inForce: Set<string>;
  asOf: string;
  knownAt: string | null;
  scope: string | null;
}) {
  const { sorted, lane, lanes } = useMemo(() => layoutLanes(versions), [versions]);
  const today = todayISO();
  const dates = [...versions.map((v) => v.effective_from), today, asOf];
  const lo = dayNumber(addDays(dates.reduce((a, b) => (a < b ? a : b)), -30));
  const hi = dayNumber(addDays(dates.reduce((a, b) => (a > b ? a : b)), 75));
  const x = (d: string) => ((dayNumber(d) - lo) / (hi - lo)) * 100;
  const { status } = statuses(versions, asOf, knownAt, scope);
  const st = (v: Version) => {
    const s = status(v);
    if (inForce.has(v.id)) return "in force";
    return s === "in force" ? "superseded" : s;
  };
  const end = (v: Version) => {
    const l = lane.get(v.id);
    const child = sorted.find((w) => w.parents.includes(v.id) && w.effective_from >= v.effective_from && w.id !== v.id && (lane.get(w.id) === l || w.parents.length > 1));
    const next = sorted.find((w) => w.number > v.number && lane.get(w.id) === l && w.effective_from >= v.effective_from && w.status !== "draft");
    const cands = [child?.effective_from, next?.effective_from].filter(Boolean) as string[];
    return cands.length ? cands.reduce((a, b) => (a < b ? a : b)) : fromDayNumber(hi);
  };
  const months = useMemo(() => {
    const out: { d: string; label: string; major: boolean }[] = [];
    const years = (hi - lo) / 365;
    const step = years > 4 ? 12 : years > 1.5 ? 3 : 1;
    const c = new Date(Date.UTC(new Date(lo * 864e5).getUTCFullYear(), 0, 1));
    while (c.getTime() / 864e5 < hi) {
      const iso = c.toISOString().slice(0, 10);
      if (c.getTime() / 864e5 > lo) out.push({ d: iso, label: c.getUTCMonth() === 0 ? String(c.getUTCFullYear()) : fmtDay(iso).split(" ").slice(1).join(" ").replace(/ 20(\d\d)$/, " $1"), major: c.getUTCMonth() === 0 });
      c.setUTCMonth(c.getUTCMonth() + step);
    }
    return out;
  }, [lo, hi]);
  const ROW = 26;
  return (
    <div className="overflow-x-auto scroll-thin">
      <div className="relative min-w-[560px] px-1" style={{ height: lanes * ROW + 44 }}>
        {[...Array(lanes)].map((_, l) => (
          <span key={l} className="absolute inset-x-0 border-b border-dashed border-line" style={{ top: 8 + l * ROW + ROW / 2 }} />
        ))}
        {sorted.map((v) => {
          const s = st(v);
          const backdated = v.published_at && v.published_at.slice(0, 10) > addDays(v.effective_from, 7);
          const left = x(v.effective_from);
          const width = Math.max(1.2, x(end(v)) - left);
          return (
            <span key={v.id}>
              <button
                type="button"
                onClick={() => onSelect(v.id)}
                aria-pressed={selected === v.id}
                title={`v${v.number} · in force from ${v.effective_from}${v.published_at ? ` · recorded ${v.published_at.slice(0, 10)}` : ""} · ${s}${v.note ? `\n${v.note}` : ""}`}
                className={cx(
                  "span absolute flex h-[18px] items-center overflow-hidden whitespace-nowrap rounded-[5px] px-1.5 text-left font-mono text-[10px] cursor-pointer",
                  s === "in force" && "is-on",
                  s === "scheduled" && "is-sched",
                  s === "not learned yet" && "is-ghost",
                  s === "withdrawn" && "is-withdrawn",
                  s === "draft" && "is-draft is-sched",
                  backdated && s !== "in force" && "is-fix",
                  selected === v.id && "is-sel",
                )}
                style={{ left: `${left}%`, width: `${width}%`, top: 8 + (lane.get(v.id) ?? 0) * ROW + 4 }}
              >
                v{v.number}
                {v.scope ? "*" : ""} <span className="ml-1 font-sans opacity-80">{s === "in force" ? "in force" : s === "scheduled" ? "scheduled" : backdated ? `fix, learned ${fmtDay(v.published_at!.slice(0, 10))}` : ""}</span>
              </button>
              {backdated && (
                <span className="learned pointer-events-none absolute size-2 -translate-x-1/2 rotate-45" title={`learned ${v.published_at!.slice(0, 10)}`} style={{ left: `${x(v.published_at!.slice(0, 10))}%`, top: 8 + (lane.get(v.id) ?? 0) * ROW + 9 }} />
              )}
            </span>
          );
        })}
        <span className="rail-tick absolute inset-x-0 h-px" style={{ top: lanes * ROW + 16 }} />
        {months.map((m) => (
          <span key={m.d} className="absolute" style={{ left: `${x(m.d)}%`, top: lanes * ROW + 16 }}>
            <span className={cx("rail-tick absolute top-0 w-px", m.major ? "h-[7px]" : "h-[4px]")} />
            <span className="absolute top-[9px] -translate-x-1/2 whitespace-nowrap font-mono text-[9.5px] text-faint">{m.label}</span>
          </span>
        ))}
        <span className="pointer-events-none absolute w-[1.5px] -translate-x-1/2 bg-fg transition-[left] duration-300" style={{ left: `${x(asOf)}%`, top: 0, height: lanes * ROW + 20 }} />
        <span className="pointer-events-none absolute size-[9px] -translate-x-1/2 rounded-full bg-panel shadow-[0_0_0_2px_var(--fg)] transition-[left] duration-300" style={{ left: `${x(asOf)}%`, top: lanes * ROW + 12 }} />
      </div>
    </div>
  );
}

function DocumentDetail({ docRef }: { docRef: string }) {
  const { scope, meta } = useStudio();
  const { get, set } = useParams();
  const time = useTime();
  const qc = useQueryClient();
  const detail = useQuery({
    queryKey: ["document", docRef, scope],
    queryFn: () => api.get<DocDetail>(`/documents/${encodeURIComponent(docRef)}`, { scope }),
  });
  const versions = detail.data?.versions ?? [];
  const byId = useMemo(() => new Map(versions.map((v) => [v.id, v])), [versions]);
  const asOf = time.asOf;
  const tab = (get("tab") || "text") as "text" | "version" | "diff";
  const [diffMode, setDiffMode] = useState<"split" | "inline">("split");
  const [changesOnly, setChangesOnly] = useState(false);

  const resolved = useQuery({
    queryKey: ["resolve", docRef, scope, asOf, time.knownAtISO],
    queryFn: () =>
      api.get<{ resolution: Resolution | null }>(`/documents/${encodeURIComponent(docRef)}/resolve`, {
        scope,
        as_of: asOf,
        known_at: time.knownAtISO,
      }),
    enabled: !!detail.data,
    placeholderData: (prev) => prev,
  });
  const res = resolved.data?.resolution;
  const selectedId = get("v") || res?.version.id || detail.data?.head_id || versions[versions.length - 1]?.id || null;
  const selected = selectedId ? byId.get(selectedId) ?? null : null;
  const from = get("from") || selected?.parents[0] || "";
  const to = get("to") || selected?.id || "";
  const versionText = useQuery({
    queryKey: ["vtext", selectedId, scope],
    queryFn: () => api.get<{ segments: Resolution["segments"] }>(`/versions/${selectedId}/text`, { scope }),
    enabled: tab === "version" && !!selectedId,
  });
  const diff = useQuery({
    queryKey: ["diff", from, to, scope],
    queryFn: () => api.get<DiffT>("/diff", { from, to, scope }),
    enabled: tab === "diff" && !!from && !!to,
  });
  const inForce = useMemo(() => new Set([res?.version.id, res?.merged_with?.id].filter(Boolean) as string[]), [res]);

  const [action, setAction] = useState<null | "publish" | "withdraw">(null);
  const [reason, setReason] = useState("");
  const [cascade, setCascade] = useState(false);
  const act = useMutation({
    mutationFn: async () => {
      if (!selected) return;
      if (action === "publish") await api.post(`/versions/${selected.id}/publish`, {}, { scope });
      if (action === "withdraw") await api.post(`/versions/${selected.id}/withdraw`, { reason, cascade }, { scope });
    },
    onSuccess: () => {
      setAction(null);
      setReason("");
      qc.invalidateQueries();
    },
  });

  if (detail.isLoading) return <Spinner />;
  if (detail.error) return <div className="p-6"><ErrorNote error={detail.error} /></div>;
  const d = detail.data!;
  const { status } = statuses(versions, asOf, time.knownAtISO, scope);
  const stOf = (v: Version) => (inForce.has(v.id) ? "in force" : status(v) === "in force" ? "superseded" : status(v));
  const when = `${time.isToday ? "today" : fmtDay(asOf)}, ${time.knownAt ? "as known then" : "as known now"}`;

  return (
    <div className="mx-auto max-w-[1320px] space-y-5 px-6 pb-10 pt-6">
      <div className="rise flex flex-wrap items-end gap-x-6 gap-y-3">
        <div className="min-w-0 flex-1 space-y-2">
          <div className="flex items-center gap-2 font-mono text-[10.5px] uppercase tracking-[0.1em] text-faint">
            <Link href={href("/documents/", { as_of: time.raw || null, known_at: time.knownAt || null })} className="whitespace-nowrap text-brand hover:underline">§ Documents</Link>
            <span>/</span>
            <span className="truncate normal-case tracking-normal text-muted">{d.document.key}</span>
          </div>
          <h2 className="serif text-[34px] leading-[1.1]">{d.document.title}</h2>
          <div className="flex flex-wrap gap-1">
            <Badge>{d.document.kind}</Badge>
            <Badge>{d.document.scope ? `scope ${short(d.document.scope, 12)}` : "global"}</Badge>
            {Object.entries(d.document.metadata).slice(0, 6).map(([k, v]) => (
              <Badge key={k} title={`${k}: ${String(v)}`}>
                {k}: {String(v).slice(0, 32)}
              </Badge>
            ))}
          </div>
        </div>
        <div className="flex gap-2">
          <Link href={href("/audit/", { document: d.document.key })}>
            <Button size="sm">Audit{d.pins.length ? ` · ${d.pins.length}` : ""}</Button>
          </Link>
          <Link href={href("/impact/", { document: d.document.key, version: selected?.id })}>
            <Button size="sm">Impact of v{selected?.number}</Button>
          </Link>
          <Link href={href("/timeline/", { focus: d.document.key })}>
            <Button size="sm">Timeline</Button>
          </Link>
        </div>
      </div>

      <Mark n="01" label="Version history" right={`the line is ${when}`} />
      <div className="grid items-start gap-4 xl:grid-cols-[minmax(0,1fr)_340px]">
        <Panel
          title={
            <span className="flex flex-wrap items-center gap-x-3 gap-y-1 font-normal text-muted">
              <span className="flex items-center gap-1.5"><span className="bg-grad inline-block h-2.5 w-5 rounded-[3px]" />in force</span>
              <span className="flex items-center gap-1.5"><span className="span inline-block h-2.5 w-5 rounded-[3px]" />superseded</span>
              <span className="flex items-center gap-1.5"><span className="span is-sched inline-block h-2.5 w-5 rounded-[3px]" />scheduled</span>
              <span className="flex items-center gap-1.5"><span className="span is-fix inline-block h-2.5 w-5 rounded-[3px]" />backdated fix</span>
              <span className="flex items-center gap-1.5"><span className="learned inline-block size-2 rotate-45" />learned</span>
              <span className="text-faint">* scope overlay</span>
            </span>
          }
          bodyClass="px-3 pb-2 pt-3"
        >
          <VersionRail versions={versions} selected={selectedId} onSelect={(id) => set({ v: id, from: null, to: null })} inForce={inForce} asOf={asOf} knownAt={time.knownAtISO} scope={scope} />
          <ol className="mt-2 border-t border-line pt-2">
            {[...versions].reverse().map((v) => {
              const s = stOf(v);
              return (
                <li key={v.id}>
                  <button
                    type="button"
                    onClick={() => set({ v: v.id, from: null, to: null })}
                    className={cx("vrow flex w-full items-center gap-2.5 rounded-lg px-2 py-1.5 text-left text-[12.5px] transition-colors hover:bg-sunken cursor-pointer", s === "in force" && "is-on", s === "not learned yet" && "is-ghost", selectedId === v.id && "ring-1 ring-line-strong")}
                  >
                    <span className="vdot size-2 shrink-0 rounded-full" />
                    <span className="font-mono text-[11.5px]">v{v.number}{v.scope ? "*" : ""}</span>
                    <span className="truncate text-muted">{v.note || "—"}</span>
                    <span className={cx("vstat ml-auto shrink-0 text-[11px]", STATUS_TONE[s])}>{s}</span>
                  </button>
                </li>
              );
            })}
          </ol>
        </Panel>

        <Panel title={selected ? <span className="flex items-center gap-2"><span className="serif text-[20px] font-normal">Version {selected.number}</span><span className={cx("text-[11px] font-normal", STATUS_TONE[stOf(selected)])}>{stOf(selected)}</span></span> : "Version"}>
          {selected ? (
            <dl className="grid grid-cols-[92px_1fr] gap-x-2 gap-y-1.5 text-[12px]">
              <dt className="text-faint">In force from</dt>
              <dd className="font-mono">{selected.effective_from}</dd>
              <dt className="text-faint">Recorded</dt>
              <dd className="font-mono">{fmtTime(selected.published_at ?? selected.recorded_at)}</dd>
              {selected.withdrawn_at && (
                <>
                  <dt className="text-faint">Withdrawn</dt>
                  <dd>
                    <span className="font-mono">{fmtTime(selected.withdrawn_at)}</span> <span className="text-del">{selected.withdrawn_reason}</span>
                  </dd>
                </>
              )}
              <dt className="text-faint">Parents</dt>
              <dd className="font-mono">{selected.parents.map((p) => `v${byId.get(p)?.number ?? "?"}`).join(", ") || "—"}</dd>
              <dt className="text-faint">Changes</dt>
              <dd className="font-mono">
                <span className="text-add">+{selected.added}</span> <span className="text-del">−{selected.removed}</span> <span className="text-warn">↕{selected.moved}</span>
              </dd>
              <dt className="text-faint">Author</dt>
              <dd>{selected.author}</dd>
              {selected.scope && (
                <>
                  <dt className="text-faint">Scope</dt>
                  <dd className="truncate font-mono" title={selected.scope}>{selected.scope}</dd>
                </>
              )}
              {selected.note && (
                <>
                  <dt className="text-faint">Note</dt>
                  <dd>{selected.note}</dd>
                </>
              )}
              {selected.source && (
                <>
                  <dt className="text-faint">Source</dt>
                  <dd className="truncate font-mono" title={selected.source}>{selected.source}</dd>
                </>
              )}
              {selected.pins?.map((p) => (
                <Link key={p.id} href={href("/audit/", { document: d.document.key, q: p.ref ?? p.reason })} className="col-span-2 rounded-lg border border-pin/30 bg-pin-soft px-2.5 py-1.5 text-pin hover:border-pin/60">
                  Kept for audit: {p.reason} {p.ref && <span className="font-mono">[{p.ref}]</span>}
                </Link>
              ))}
              <div className="col-span-2 mt-2 flex flex-wrap gap-1.5">
                <Button size="sm" onClick={() => set({ as_of: selected.effective_from === todayISO() ? null : selected.effective_from, tab: "text" })}>Go to its date</Button>
                {selected.parents[0] && (
                  <Button size="sm" onClick={() => set({ tab: "diff", from: selected.parents[0], to: selected.id })}>Diff with parent</Button>
                )}
                {meta?.can_write && selected.status === "draft" && (
                  <Button size="sm" variant="primary" onClick={() => setAction("publish")}>Publish…</Button>
                )}
                {meta?.can_write && selected.status === "published" && (
                  <Button size="sm" variant="danger" onClick={() => setAction("withdraw")}>Withdraw…</Button>
                )}
              </div>
            </dl>
          ) : (
            <Empty>No versions.</Empty>
          )}
        </Panel>
      </div>

      <Mark n="02" label="Text" />
      <Panel
        title={
          <Tabs
            value={tab}
            onChange={(t) => set({ tab: t })}
            items={[
              { value: "text", label: "Resolved on the date" },
              { value: "version", label: `Text of v${selected?.number ?? ""}` },
              { value: "diff", label: "Diff" },
            ]}
          />
        }
        actions={
          tab === "diff" ? (
            <>
              <Select aria-label="From version" value={from} onChange={(e) => set({ from: e.target.value })} className="h-6 text-[12px]">
                <option value="">from…</option>
                {versions.map((v) => (
                  <option key={v.id} value={v.id}>v{v.number} · {v.effective_from}</option>
                ))}
              </Select>
              <span className="text-faint">→</span>
              <Select aria-label="To version" value={to} onChange={(e) => set({ to: e.target.value })} className="h-6 text-[12px]">
                {versions.map((v) => (
                  <option key={v.id} value={v.id}>v{v.number} · {v.effective_from}</option>
                ))}
              </Select>
              <label className="flex items-center gap-1 text-[12px] text-muted">
                <input type="checkbox" checked={changesOnly} onChange={(e) => setChangesOnly(e.target.checked)} /> changes only
              </label>
              <Tabs value={diffMode} onChange={setDiffMode} items={[{ value: "split", label: "Side by side" }, { value: "inline", label: "Inline" }]} />
            </>
          ) : null
        }
      >
        {tab === "text" && (
          <div className="space-y-3">
            <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
              {res ? (
                <>
                  <span className="serif text-[22px] leading-none">
                    v{res.version.number} <span className="text-muted">in force since {fmtDay(res.version.effective_from)}</span>
                  </span>
                  <span className="text-[12px] text-muted">on {when}</span>
                  {res.merged_with && <Badge tone="accent">combined with v{res.merged_with.number}</Badge>}
                  {res.conflict && <Badge tone="del">overlay conflict</Badge>}
                  {res.compacted && <Badge tone="warn">compacted range</Badge>}
                  <span className="ml-auto flex flex-wrap gap-2 text-[11px] text-muted">
                    {res.segments.length} lines ·
                    {[...new Set(res.segments.map((s) => s.since_number))].sort((a, b) => (a ?? 0) - (b ?? 0)).map((n) => (
                      <span key={n ?? 0} className="flex items-center gap-1">
                        <span className="h-2.5 w-1 rounded-sm" style={{ background: versionColor(n) }} />v{n}
                      </span>
                    ))}
                  </span>
                </>
              ) : resolved.isLoading ? (
                <span className="text-muted">Resolving…</span>
              ) : (
                <span className="serif text-[18px] italic text-muted">Nothing was in force on {fmtDay(asOf)}{time.knownAt ? ", as known then" : ""}. Recensio says so rather than guessing.</span>
              )}
            </div>
            {res && <ProvenanceText segments={res.segments} highlight={selectedId} onPick={(vid) => set({ v: vid })} />}
          </div>
        )}
        {tab === "version" &&
          (versionText.isLoading ? <Spinner /> : versionText.data ? <ProvenanceText segments={versionText.data.segments} highlight={selectedId} onPick={(vid) => set({ v: vid })} /> : <ErrorNote error={versionText.error} />)}
        {tab === "diff" &&
          (!from ? (
            <Empty>Pick a version to compare from.</Empty>
          ) : diff.isLoading ? (
            <Spinner />
          ) : diff.data ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-baseline gap-x-4 gap-y-1 text-[12px]">
                <span className="serif text-[20px] leading-none">
                  v{diff.data.from.number} <span className="text-faint">→</span> v{diff.data.to.number}
                </span>
                <span className="font-mono text-[11px] text-muted">
                  {diff.data.from.effective_from} → {diff.data.to.effective_from}
                </span>
                <span className="text-warn">+{diff.data.added.length} added</span>
                <span className="text-del">−{diff.data.removed.length} struck</span>
                <span className="text-muted">{diff.data.moved.length} moved · {diff.data.unchanged} unchanged</span>
              </div>
              <DiffView diff={diff.data} mode={diffMode} contextOnly={changesOnly} />
            </div>
          ) : (
            <ErrorNote error={diff.error} />
          ))}
      </Panel>

      <Confirm
        open={action === "publish"}
        title={`Publish v${selected?.number} of ${d.document.key}?`}
        confirmLabel="Publish"
        busy={act.isPending}
        onConfirm={() => act.mutate()}
        onClose={() => setAction(null)}
      >
        <p>
          It becomes visible from now, in force from <span className="font-mono">{selected?.effective_from}</span>. Sinks receive its change sets.
        </p>
        <ErrorNote error={act.error} />
      </Confirm>
      <Confirm
        open={action === "withdraw"}
        title={`Withdraw v${selected?.number} of ${d.document.key}?`}
        confirmLabel="Withdraw"
        danger
        busy={act.isPending || !reason.trim()}
        onConfirm={() => act.mutate()}
        onClose={() => setAction(null)}
      >
        <p>It stops resolving from now. Asked as known at an earlier time, it still answers.</p>
        <Field label="Reason (required)">
          <Input value={reason} onChange={(e) => setReason(e.target.value)} autoFocus />
        </Field>
        <label className="flex items-center gap-2 text-[12px]">
          <input type="checkbox" checked={cascade} onChange={(e) => setCascade(e.target.checked)} /> also withdraw later versions that build on it
        </label>
        <ErrorNote error={act.error} />
      </Confirm>
    </div>
  );
}
