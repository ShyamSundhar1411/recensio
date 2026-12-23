"use client";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, type DocDetail, type DocItem } from "@/lib/api";
import { useStudio } from "@/lib/state";
import { href, useParams } from "@/lib/url";
import { Badge, Button, Empty, ErrorNote, Field, PageHead, Panel, Select, Spinner, cx } from "@/components/ui";

type Seg = { segment_id: string; text: string };
type Ent = { entity: string; defining: boolean; added: string[]; removed: string[] };
type Nb = { node: string; kind: string; hops: number; start: string; path: [string, string, string][]; document_key: string | null; segment_id: string | null; text: string | null; same_document: boolean };
type HitRef = { rank: number; document_key: string; segment_id: string; version_number: number | null; text: string };
type Report = {
  document_key: string;
  version_number: number;
  status: string;
  effective_from: string;
  parent_number: number | null;
  added: Seg[];
  removed: Seg[];
  moved: Seg[];
  entities: Ent[];
  mentioned: Ent[];
  neighbours: Nb[];
  pins: { pin_id: string; version_number: number; reason: string; ref: string | null; affected_from: string; affected_until: string | null; replaced_by: number | null }[];
  queries: { query: string; before_date: string; at_date: string; before: HitRef[]; after: HitRef[]; changed: boolean; entered: HitRef[]; left: HitRef[] }[];
  summary: string;
};

export default function ImpactPage() {
  const { scope } = useStudio();
  const { get, set } = useParams();
  const document = get("document");
  const version = get("version");
  const hops = get("hops", "2");
  const queries = get("queries");
  const [text, setText] = useState(queries.replaceAll("|", "\n"));
  useEffect(() => setText(queries.replaceAll("|", "\n")), [queries]);

  const docs = useQuery({ queryKey: ["documents", scope], queryFn: () => api.get<DocItem[]>("/documents", { scope }) });
  const detail = useQuery({
    queryKey: ["document", document, scope],
    queryFn: () => api.get<DocDetail>(`/documents/${encodeURIComponent(document)}`, { scope }),
    enabled: !!document,
  });
  const versions = detail.data?.versions ?? [];
  const defaultVersion = versions.find((v) => v.status === "draft")?.id ?? detail.data?.head_id ?? "";
  const vid = version || defaultVersion;
  const rep = useQuery({
    queryKey: ["impact", document, vid, hops, queries, scope],
    queryFn: () => api.get<Report>("/impact", { document, version: vid, hops, scope, q: queries ? queries.split("|") : [] }),
    enabled: !!document && !!vid,
  });
  const r = rep.data;

  return (
    <div className="mx-auto max-w-[1320px] space-y-4 px-6 pb-10 pt-6">
      <PageHead n="01" label="Before it ships" title={<>What a draft would <em className="text-grad">change</em></>}>
        Segments, entities whose definitions change, graph neighbours on its date, pinned versions it would supersede, and how saved queries move. Nothing is written.
      </PageHead>
      <div className="rise flex flex-wrap items-end gap-2 rounded-xl border border-line bg-panel p-4 shadow-[var(--shadow)]">
        <Field label="Document">
          <Select value={document} onChange={(e) => set({ document: e.target.value, version: null })} className="w-[260px]">
            <option value="">choose…</option>
            {(docs.data ?? []).map((d) => (
              <option key={d.id} value={d.key}>
                {d.key}
                {d.drafts ? ` (${d.drafts} draft)` : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Draft or version">
          <Select value={vid} onChange={(e) => set({ version: e.target.value })} disabled={!versions.length}>
            {versions.map((v) => (
              <option key={v.id} value={v.id}>
                v{v.number} · {v.effective_from} · {v.status}
                {v.scope ? " · overlay" : ""}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Hops">
          <Select value={hops} onChange={(e) => set({ hops: e.target.value })}>
            {["1", "2", "3"].map((h) => <option key={h}>{h}</option>)}
          </Select>
        </Field>
        <Field label="Saved queries (one per line)" className="min-w-[280px] flex-1">
          <textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            rows={2}
            className="rounded-md border border-line-strong bg-panel px-2 py-1 font-mono text-[12px] focus:border-accent focus:outline-none"
          />
        </Field>
        <Button variant="primary" onClick={() => set({ queries: text.split("\n").map((s) => s.trim()).filter(Boolean).join("|") })}>
          Analyse
        </Button>
      </div>
      {!document && <Panel title="Impact analysis"><p className="text-[13px] text-muted">Choose a document and a draft (or any version) to see what it would change before it ships: segments, entities whose definitions change, graph neighbours over edges in force on its date, pinned versions it would supersede, and how saved queries&apos; top results move. Nothing is written.</p></Panel>}
      {rep.isLoading && <Spinner label="Analysing" />}
      <ErrorNote error={rep.error ?? detail.error} />
      {r && (
        <>
          <Panel
            title={`${r.document_key} v${r.version_number} (${r.status}), in force from ${r.effective_from}, against ${r.parent_number ? `v${r.parent_number}` : "nothing"}`}
            actions={<Link href={href("/documents/", { id: r.document_key, v: vid, tab: "diff" })}><Button size="sm">Open diff</Button></Link>}
          >
            <pre className="whitespace-pre-wrap font-mono text-[12px] text-muted">{r.summary}</pre>
          </Panel>
          <div className="grid gap-3 xl:grid-cols-2">
            <Panel title={`Changed segments: +${r.added.length} −${r.removed.length} ↕${r.moved.length}`} bodyClass="p-0">
              <ul className="max-h-[320px] overflow-auto scroll-thin font-mono text-[12px]">
                {r.removed.map((s) => <li key={`r${s.segment_id}`} className="ln-del border-b border-line/50 px-3 py-1">− <span className="ln-text">{s.text}</span></li>)}
                {r.added.map((s) => <li key={`a${s.segment_id}`} className="ln-add border-b border-line/50 px-3 py-1">+ <span className="ln-text">{s.text}</span></li>)}
                {r.moved.map((s) => <li key={`m${s.segment_id}`} className="border-b border-line/50 px-3 py-1 text-warn">↕ {s.text}</li>)}
                {!r.added.length && !r.removed.length && !r.moved.length && <Empty>No changes against the parent.</Empty>}
              </ul>
            </Panel>
            <Panel title={`Entities: ${r.entities.length} redefined, ${r.mentioned.length} mentioned`} bodyClass="p-0">
              <ul className="max-h-[320px] overflow-auto scroll-thin text-[12px]">
                {[...r.entities, ...r.mentioned].map((e) => (
                  <li key={e.entity} className="flex items-center gap-2 border-b border-line/50 px-3 py-1">
                    <Link className="font-mono text-accent hover:underline" href={href("/graph/", { node: e.entity, as_of: r.effective_from })}>{e.entity}</Link>
                    <Badge tone={e.defining ? "warn" : "neutral"}>{e.defining ? "definition changes" : "mentioned"}</Badge>
                    <span className="text-muted">+{e.added.length} −{e.removed.length}</span>
                  </li>
                ))}
                {!r.entities.length && !r.mentioned.length && <Empty>No entity is named by the changed segments.</Empty>}
              </ul>
            </Panel>
            <Panel title={`Graph neighbours on ${r.effective_from} (${r.neighbours.length})`} bodyClass="p-0">
              <ul className="max-h-[320px] overflow-auto scroll-thin text-[12px]">
                {r.neighbours.map((n, i) => (
                  <li key={i} className="border-b border-line/50 px-3 py-1">
                    <div className="flex items-center gap-2">
                      <Badge>{n.hops} hop{n.hops > 1 ? "s" : ""}</Badge>
                      {n.kind === "segment" ? (
                        <Link className="font-mono text-accent hover:underline" href={href("/documents/", { id: n.document_key })}>{n.document_key}</Link>
                      ) : (
                        <span className="font-mono">{n.node}</span>
                      )}
                      {n.same_document && <Badge>same document</Badge>}
                      <span className="text-faint">from {n.start}</span>
                    </div>
                    {n.text && <div className="truncate text-muted">{n.text}</div>}
                  </li>
                ))}
                {!r.neighbours.length && <Empty>No neighbours reached.</Empty>}
              </ul>
            </Panel>
            <Panel title={`Pins superseded (${r.pins.length})`} bodyClass="p-0">
              {r.pins.length === 0 ? (
                <Empty>No pinned version is superseded.</Empty>
              ) : (
                <ul className="text-[12px]">
                  {r.pins.map((p) => (
                    <li key={p.pin_id} className="border-b border-line/50 px-3 py-1.5">
                      <Badge tone="pin">v{p.version_number}</Badge> {p.reason} {p.ref && <span className="font-mono text-muted">[{p.ref}]</span>}
                      <div className="text-muted">
                        from {p.affected_from} until {p.affected_until ?? "open"}
                        {p.replaced_by ? `, replaced by v${p.replaced_by}` : ""}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          </div>
          <Panel title={`Saved queries (${r.queries.length})`} bodyClass="p-0">
            {r.queries.length === 0 && <Empty>Add saved queries above to see how their top results move on the effective date.</Empty>}
            {r.queries.map((q) => (
              <div key={q.query} className="border-b border-line last:border-0">
                <div className="flex items-center gap-2 bg-sunken px-3 py-1 text-[12px]">
                  <span className="font-medium">{q.query}</span>
                  <Badge tone={q.changed ? "warn" : "neutral"}>{q.changed ? `${q.entered.length} in, ${q.left.length} out` : "unchanged"}</Badge>
                  <Link className="ml-auto text-accent hover:underline" href={href("/playground/", { q: q.query, as_of: q.before_date, cmp: "date", as_of2: q.at_date })}>
                    compare in playground →
                  </Link>
                </div>
                <div className="grid grid-cols-2 text-[12px]">
                  {[["before", q.before_date, q.before, q.left], ["on", q.at_date, q.after, q.entered]].map(([label, d, list, diff]) => (
                    <div key={label as string} className="border-r border-line/50 px-3 py-1 last:border-0">
                      <div className="text-[11px] text-faint">{label as string} {d as string}</div>
                      <ol>
                        {(list as HitRef[]).map((h) => {
                          const moved = (diff as HitRef[]).some((x) => x.segment_id === h.segment_id);
                          return (
                            <li key={h.segment_id} className={cx("truncate", moved && (label === "on" ? "text-add" : "text-del"))}>
                              {h.rank}. <span className="font-mono">{h.document_key} v{h.version_number}</span> {h.text}
                            </li>
                          );
                        })}
                      </ol>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </Panel>
        </>
      )}
    </div>
  );
}
