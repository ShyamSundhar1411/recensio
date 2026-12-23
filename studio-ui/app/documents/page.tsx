"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useVirtualizer } from "@tanstack/react-virtual";
import { useEffect, useMemo, useRef, useState } from "react";
import { api, type DiffT, type DocDetail, type DocItem, type Resolution } from "@/lib/api";
import { fmtDate, fmtTime, short, todayISO } from "@/lib/format";
import { useStudio } from "@/lib/state";
import { href, useParams } from "@/lib/url";
import { VersionDag } from "@/components/dag";
import { DiffView, ProvenanceText, versionColor } from "@/components/text";
import { AsOfSlider, KnownAt, knownAtParam, type Tick } from "@/components/time";
import { Badge, Button, Confirm, Empty, ErrorNote, Field, Input, Panel, Select, Spinner, StatusBadge, Tabs, cx } from "@/components/ui";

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
  const kind = get("kind");
  const q = get("q");
  const flag = get("flag");
  const [text, setText] = useState(q);
  useEffect(() => setText(q), [q]);
  useEffect(() => {
    const t = setTimeout(() => text !== q && set({ q: text }), 200);
    return () => clearTimeout(t);
  }, [text, q, set]);
  const all = useQuery({ queryKey: ["documents", scope], queryFn: () => api.get<DocItem[]>("/documents", { scope }) });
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
      } else if (e.key === "Enter" && rows[cursor]) router.push(href("/documents/", { id: rows[cursor].key }));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [rows, cursor, router, v]);

  return (
    <div className="flex h-full flex-col p-4">
      <div className="mb-3 flex flex-wrap items-end gap-2">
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
      <div className="flex min-h-0 flex-1 flex-col rounded-lg border border-line bg-panel">
        <div className="grid grid-cols-[minmax(200px,1.2fr)_minmax(200px,1.6fr)_90px_70px_110px_110px_150px] border-b border-line px-3 py-1.5 text-[11px] font-medium text-faint">
          <span>Key</span>
          <span>Title</span>
          <span>Kind</span>
          <span className="text-right">Versions</span>
          <span className="pl-3">Head</span>
          <span>Latest date</span>
          <span>Flags</span>
        </div>
        <div ref={parent} className="min-h-0 flex-1 overflow-auto scroll-thin">
          {rows.length === 0 && !all.isLoading && <Empty>No documents match.</Empty>}
          <div style={{ height: v.getTotalSize(), position: "relative" }}>
            {v.getVirtualItems().map((r) => {
              const d = rows[r.index];
              return (
                <Link
                  key={d.id}
                  href={href("/documents/", { id: d.key })}
                  onMouseEnter={() => setCursor(r.index)}
                  className={cx(
                    "absolute left-0 grid h-8 w-full grid-cols-[minmax(200px,1.2fr)_minmax(200px,1.6fr)_90px_70px_110px_110px_150px] items-center border-b border-line/50 px-3 text-[12px]",
                    r.index === cursor ? "bg-accent-soft" : "hover:bg-sunken",
                  )}
                  style={{ transform: `translateY(${r.start}px)` }}
                >
                  <span className="truncate font-mono text-[12px] text-fg">{d.key}</span>
                  <span className="truncate text-muted">{d.title}</span>
                  <span><Badge>{d.kind}</Badge></span>
                  <span className="text-right tabular-nums">{d.versions}</span>
                  <span className="pl-3 font-mono text-[11px]">{d.head ? `v${d.head.number} · ${d.head.effective_from}` : "—"}</span>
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
  );
}

// -- detail ----------------------------------------------------------------------

function DocumentDetail({ docRef }: { docRef: string }) {
  const { scope, meta } = useStudio();
  const { get, set } = useParams();
  const qc = useQueryClient();
  const detail = useQuery({
    queryKey: ["document", docRef, scope],
    queryFn: () => api.get<DocDetail>(`/documents/${encodeURIComponent(docRef)}`, { scope }),
  });
  const versions = detail.data?.versions ?? [];
  const byId = useMemo(() => new Map(versions.map((v) => [v.id, v])), [versions]);
  const selectedId = get("v") || detail.data?.head_id || versions[versions.length - 1]?.id || null;
  const selected = selectedId ? byId.get(selectedId) ?? null : null;
  const asOf = get("as_of") || todayISO();
  const knownAt = get("known_at");
  const tab = (get("tab") || "text") as "text" | "version" | "diff";
  const [diffMode, setDiffMode] = useState<"split" | "inline">("split");
  const [changesOnly, setChangesOnly] = useState(false);
  const from = get("from") || selected?.parents[0] || "";
  const to = get("to") || selected?.id || "";

  const resolved = useQuery({
    queryKey: ["resolve", docRef, scope, asOf, knownAt],
    queryFn: () =>
      api.get<{ resolution: Resolution | null }>(`/documents/${encodeURIComponent(docRef)}/resolve`, {
        scope,
        as_of: asOf,
        known_at: knownAtParam(knownAt),
      }),
    enabled: !!detail.data,
    placeholderData: (prev) => prev,
  });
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

  const ticks: Tick[] = versions.map((v) => ({
    date: v.effective_from,
    label: `v${v.number}`,
    tone: v.status === "withdrawn" ? "del" : v.status === "draft" ? "draft" : v.future ? "warn" : undefined,
  }));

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
  if (detail.error) return <div className="p-4"><ErrorNote error={detail.error} /></div>;
  const d = detail.data!;
  const res = resolved.data?.resolution;

  return (
    <div className="space-y-3 p-4">
      <div className="flex flex-wrap items-start gap-3">
        <div>
          <div className="flex items-center gap-2 text-[11px] text-faint">
            <Link href="/documents/" className="hover:text-fg">Documents</Link>
            <span>/</span>
            <span className="font-mono">{d.document.key}</span>
          </div>
          <h1 className="text-[17px] font-semibold">{d.document.title}</h1>
          <div className="mt-1 flex flex-wrap gap-1">
            <Badge>{d.document.kind}</Badge>
            <Badge>{d.document.scope ? `scope ${short(d.document.scope, 12)}` : "global"}</Badge>
            {Object.entries(d.document.metadata).slice(0, 6).map(([k, v]) => (
              <Badge key={k} title={`${k}: ${String(v)}`}>
                {k}: {String(v).slice(0, 32)}
              </Badge>
            ))}
          </div>
        </div>
        <div className="ml-auto flex gap-2">
          <Link href={href("/impact/", { document: d.document.key, version: selected?.id })}>
            <Button size="sm">Impact of v{selected?.number}</Button>
          </Link>
          <Link href={href("/timeline/", { focus: d.document.key })}>
            <Button size="sm">Timeline</Button>
          </Link>
        </div>
      </div>

      <div className="grid gap-3 xl:grid-cols-[minmax(0,1fr)_360px]">
        <Panel
          title="Version graph"
          actions={
            <span className="flex gap-1 text-[11px] text-muted">
              <Badge tone="accent">head</Badge>
              <Badge tone="warn">future</Badge>
              <Badge tone="draft">draft</Badge>
              <Badge tone="del">withdrawn</Badge>
              <Badge tone="pin">pinned</Badge>
              <span className="text-faint">* scope overlay · dashed edge: merge</span>
            </span>
          }
          bodyClass="p-0"
        >
          <VersionDag versions={versions} headId={d.head_id} selected={selectedId} onSelect={(id) => set({ v: id, from: null, to: null })} />
        </Panel>

        <Panel title={selected ? `v${selected.number}` : "Version"} actions={selected && <StatusBadge status={selected.status} future={selected.future} pinned={!!selected.pins?.length} />}>
          {selected ? (
            <dl className="grid grid-cols-[96px_1fr] gap-x-2 gap-y-1 text-[12px]">
              <dt className="text-faint">In force from</dt>
              <dd className="font-mono">{selected.effective_from}</dd>
              <dt className="text-faint">Published</dt>
              <dd className="font-mono">{fmtTime(selected.published_at)}</dd>
              {selected.withdrawn_at && (
                <>
                  <dt className="text-faint">Withdrawn</dt>
                  <dd>
                    <span className="font-mono">{fmtTime(selected.withdrawn_at)}</span>{" "}
                    <span className="text-del">{selected.withdrawn_reason}</span>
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
                <div key={p.id} className="col-span-2 rounded border border-pin/30 bg-pin-soft px-2 py-1 text-pin">
                  Pinned: {p.reason} {p.ref && <span className="font-mono">[{p.ref}]</span>}
                </div>
              ))}
              <div className="col-span-2 mt-2 flex flex-wrap gap-1.5">
                <Button size="sm" onClick={() => set({ as_of: selected.effective_from, tab: "text" })}>Show as of its date</Button>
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

      <Panel
        title={
          <Tabs
            value={tab}
            onChange={(t) => set({ tab: t })}
            items={[
              { value: "text", label: "Resolved text" },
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
          <div className="space-y-2">
            <div className="grid gap-3 lg:grid-cols-[1fr_auto]">
              <Field label="As of (valid time)">
                <AsOfSlider value={asOf} onChange={(x) => set({ as_of: x })} ticks={ticks} />
              </Field>
              <Field label="Known at (transaction time, UTC)">
                <KnownAt value={knownAt} onChange={(x) => set({ known_at: x })} />
              </Field>
            </div>
            <div className="flex flex-wrap items-center gap-2 text-[12px]">
              {res ? (
                <>
                  <span>
                    In force on <span className="font-mono">{asOf}</span>
                    {knownAt && <> as known at <span className="font-mono">{knownAt.replace("T", " ")}</span></>}:
                  </span>
                  <button className="cursor-pointer font-mono font-semibold text-accent hover:underline" onClick={() => set({ v: res.version.id })}>
                    v{res.version.number}
                  </button>
                  <span className="text-muted">from {res.version.effective_from}</span>
                  {res.merged_with && <Badge tone="accent">combined with v{res.merged_with.number}</Badge>}
                  {res.conflict && <Badge tone="del">overlay conflict</Badge>}
                  {res.compacted && <Badge tone="warn">compacted range</Badge>}
                  <span className="text-muted">· {res.segments.length} lines</span>
                  <span className="ml-auto flex flex-wrap gap-2 text-[11px] text-muted">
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
                <span className="text-warn">Nothing in force on {asOf}{knownAt ? " as known then" : ""}.</span>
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
            <div className="space-y-2">
              <div className="flex gap-3 text-[12px]">
                <span>
                  <span className="font-mono">v{diff.data.from.number}</span> ({diff.data.from.effective_from}) →{" "}
                  <span className="font-mono">v{diff.data.to.number}</span> ({diff.data.to.effective_from})
                </span>
                <span className="text-add">+{diff.data.added.length} added</span>
                <span className="text-del">−{diff.data.removed.length} removed</span>
                <span className="text-warn">{diff.data.moved.length} moved</span>
                <span className="text-muted">{diff.data.unchanged} unchanged</span>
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

