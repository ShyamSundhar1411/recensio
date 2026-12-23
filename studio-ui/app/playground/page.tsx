"use client";
import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { api, type DroppedT, type HitT, type SearchResult } from "@/lib/api";
import { num, todayISO } from "@/lib/format";
import { useStudio } from "@/lib/state";
import { href, useParams } from "@/lib/url";
import { knownAtParam } from "@/components/time";
import { Badge, Button, Empty, ErrorNote, Field, Input, Panel, Select, Spinner, Tabs, cx } from "@/components/ui";

const CHANNELS = ["exact", "lexical", "dense", "graph", "external"];
const REASON_TEXT: Record<string, string> = {
  superseded: "superseded on that date",
  not_yet_valid: "not yet in force",
  wrong_scope: "another scope",
  overlaid: "hidden by the scope's overlay",
  no_provenance: "unknown to the ledger",
  filtered: "filtered",
};

type Mark = "expected" | "must_not";
type Granularity = "version" | "document" | "segment" | "record";

function useSearch(params: { query: string; as_of: string; known_at: string; k: number; preset: string; scope: string | null }, enabled: boolean) {
  return useQuery({
    queryKey: ["search", params],
    queryFn: () =>
      api.post<SearchResult>("/search", {
        query: params.query,
        as_of: params.as_of || null,
        known_at: knownAtParam(params.known_at),
        k: params.k,
        preset: params.preset,
        scope: params.scope,
      }),
    enabled: enabled && !!params.query,
    placeholderData: (p) => p,
  });
}

export default function PlaygroundPage() {
  const { meta, scope } = useStudio();
  const { get, set } = useParams();
  const query = get("q");
  const asOf = get("as_of");
  const knownAt = get("known_at");
  const k = Number(get("k", "8")) || 8;
  const preset = get("preset", "hybrid_graph");
  const cmp = (get("cmp") || "none") as "none" | "date" | "preset";
  const asOf2 = get("as_of2");
  const preset2 = get("preset2", preset === "linear" ? "hybrid_graph" : "linear");

  const [draft, setDraft] = useState({ q: query, as_of: asOf, known_at: knownAt, k: String(k) });
  useEffect(() => setDraft({ q: query, as_of: asOf, known_at: knownAt, k: String(k) }), [query, asOf, knownAt, k]);

  const a = useSearch({ query, as_of: asOf, known_at: knownAt, k, preset, scope }, true);
  const b = useSearch(
    { query, as_of: cmp === "date" ? asOf2 : asOf, known_at: knownAt, k, preset: cmp === "preset" ? preset2 : preset, scope },
    cmp !== "none",
  );

  const submit = (e: FormEvent) => {
    e.preventDefault();
    set({ q: draft.q.trim(), as_of: draft.as_of, known_at: draft.known_at, k: draft.k }, true);
  };

  const [marks, setMarks] = useState<Record<string, Mark>>({});
  useEffect(() => setMarks({}), [query]);
  const toggle = (id: string, m: Mark) => setMarks((x) => (x[id] === m ? Object.fromEntries(Object.entries(x).filter(([i]) => i !== id)) : { ...x, [id]: m }));

  const labelA = cmp === "preset" ? preset : cmp === "date" ? asOf || "latest" : "";
  const labelB = cmp === "preset" ? preset2 : cmp === "date" ? asOf2 || "latest" : "";
  const ranksA = useMemo(() => new Map(a.data?.hits.map((h) => [h.id, h.rank])), [a.data]);
  const ranksB = useMemo(() => new Map(b.data?.hits.map((h) => [h.id, h.rank])), [b.data]);
  const allHits = useMemo(() => {
    const m = new Map<string, HitT>();
    [...(a.data?.hits ?? []), ...(b.data?.hits ?? []), ...(a.data?.dropped ?? [])].forEach((h) => !m.has(h.id) && m.set(h.id, h));
    return m;
  }, [a.data, b.data]);

  return (
    <div className="space-y-3 p-4">
      <form onSubmit={submit} className="flex flex-wrap items-end gap-2 rounded-lg border border-line bg-panel p-3">
        <Field label="Query" className="min-w-[280px] flex-1">
          <Input data-search autoFocus placeholder="Ask what an agent would ask…  /" value={draft.q} onChange={(e) => setDraft({ ...draft, q: e.target.value })} />
        </Field>
        <Field label="As of">
          <span className="flex gap-1">
            <Input type="date" value={draft.as_of} onChange={(e) => setDraft({ ...draft, as_of: e.target.value })} className="w-[132px] font-mono" />
            <Button type="button" size="sm" variant="ghost" className="h-7" onClick={() => setDraft({ ...draft, as_of: todayISO() })}>today</Button>
          </span>
        </Field>
        <Field label="Known at (UTC)">
          <Input type="datetime-local" value={draft.known_at} onChange={(e) => setDraft({ ...draft, known_at: e.target.value })} className="w-[178px] font-mono" />
        </Field>
        <Field label="k">
          <Input type="number" min={1} max={50} value={draft.k} onChange={(e) => setDraft({ ...draft, k: e.target.value })} className="w-[60px]" />
        </Field>
        <Field label="Pipeline">
          <Select value={preset} onChange={(e) => set({ preset: e.target.value })}>
            {(meta?.presets ?? ["hybrid_graph", "linear"]).map((p) => (
              <option key={p}>{p}</option>
            ))}
          </Select>
        </Field>
        <Field label="Compare">
          <Select value={cmp} onChange={(e) => set({ cmp: e.target.value === "none" ? null : e.target.value })}>
            <option value="none">off</option>
            <option value="date">another date</option>
            <option value="preset">another pipeline</option>
          </Select>
        </Field>
        {cmp === "date" && (
          <Field label="Second date">
            <Input type="date" value={asOf2} onChange={(e) => set({ as_of2: e.target.value })} className="w-[132px] font-mono" />
          </Field>
        )}
        {cmp === "preset" && (
          <Field label="Second pipeline">
            <Select value={preset2} onChange={(e) => set({ preset2: e.target.value })}>
              {(meta?.presets ?? []).map((p) => (
                <option key={p}>{p}</option>
              ))}
            </Select>
          </Field>
        )}
        <Button variant="primary" type="submit">Run ↵</Button>
      </form>

      {!query && (
        <Panel title="Retrieval playground">
          <p className="text-[13px] text-muted">
            Run a query as an agent would, as of any date and as known at any time. Each hit shows its rank and score in every channel, the fused score, why it was found, its graph
            path, and the version and validity it came from. Candidates the point-in-time filter dropped are listed with the reason. Compare the same query on two
            dates or two pipelines, then mark hits as expected or must-not and save a golden query for <code className="font-mono">recensio.eval</code>.
          </p>
        </Panel>
      )}

      {query && (
        <div className={cx("grid gap-3", cmp !== "none" ? "2xl:grid-cols-2" : "xl:grid-cols-[minmax(0,1fr)_340px]")}>
          <ResultColumn
            label={labelA}
            q={a}
            other={cmp !== "none" ? ranksB : null}
            marks={marks}
            onMark={toggle}
          />
          {cmp !== "none" ? (
            <ResultColumn label={labelB} q={b} other={ranksA} marks={marks} onMark={toggle} />
          ) : (
            <ExplainPanel data={a.data} />
          )}
        </div>
      )}
      {query && cmp !== "none" && (
        <div className="grid gap-3 xl:grid-cols-2">
          <ExplainPanel data={a.data} title={`Explain: ${labelA}`} />
          <ExplainPanel data={b.data} title={`Explain: ${labelB}`} />
        </div>
      )}
      {query && a.data && <DroppedPanel dropped={a.data.dropped} marks={marks} onMark={toggle} />}
      {query && (
        <GoldenPanel
          enabled={!!meta?.golden}
          query={query}
          asOf={asOf}
          knownAt={knownAt}
          k={k}
          scope={scope}
          marks={marks}
          hits={allHits}
          onClear={() => setMarks({})}
        />
      )}
    </div>
  );
}

function ResultColumn({
  label,
  q,
  other,
  marks,
  onMark,
}: {
  label: string;
  q: ReturnType<typeof useSearch>;
  other: Map<string, number> | null;
  marks: Record<string, Mark>;
  onMark: (id: string, m: Mark) => void;
}) {
  const data = q.data;
  const used = useMemo(() => CHANNELS.filter((c) => data?.explain.channels.some((x) => x.name === c)), [data]);
  return (
    <Panel
      title={
        <span className="flex items-center gap-2">
          Results {label && <Badge tone="accent">{label}</Badge>}
          {q.isFetching && <span className="text-[11px] font-normal text-faint">running…</span>}
          {data && <span className="text-[11px] font-normal text-faint">{data.explain.stages_ms.total?.toFixed(1)} ms</span>}
        </span>
      }
      bodyClass="p-0"
    >
      <ErrorNote error={q.error} />
      {data?.warnings.map((w) => (
        <div key={w} className="border-b border-line bg-warn-soft px-3 py-1.5 text-[12px] text-warn">{w}</div>
      ))}
      {q.isLoading && <Spinner label="Searching" />}
      {data && data.hits.length === 0 && <Empty>No hits.</Empty>}
      {data && data.hits.length > 0 && (
        <div className="overflow-x-auto scroll-thin">
          <table className="w-full text-[12px]">
            <thead className="text-left text-[11px] text-faint">
              <tr className="border-b border-line">
                <th className="w-8 px-2 py-1.5 font-medium">#</th>
                {other && <th className="px-1 py-1.5 font-medium">Δ</th>}
                <th className="px-2 py-1.5 text-right font-medium" title="Fused RRF score">Fused</th>
                {used.map((c) => (
                  <th key={c} className="px-2 py-1.5 text-right font-medium" title={`${c}: rank · score in that channel`}>
                    {c}
                  </th>
                ))}
                <th className="px-2 py-1.5 font-medium">Hit</th>
                <th className="px-2 py-1.5 font-medium">Mark</th>
              </tr>
            </thead>
            <tbody>
              {data.hits.map((h) => (
                <HitRow key={h.id} h={h} used={used} other={other} mark={marks[h.id]} onMark={onMark} />
              ))}
            </tbody>
          </table>
        </div>
      )}
      {other && data && (
        <GoneList hits={data.hits} other={other} />
      )}
    </Panel>
  );
}

function GoneList({ hits, other }: { hits: HitT[]; other: Map<string, number> }) {
  const mine = new Set(hits.map((h) => h.id));
  const gone = [...other.entries()].filter(([id]) => !mine.has(id));
  if (!gone.length) return null;
  return (
    <div className="border-t border-line px-3 py-1.5 text-[11px] text-del">
      Not here but in the other run: {gone.map(([, r]) => `#${r}`).join(", ")}
    </div>
  );
}

function HitRow({ h, used, other, mark, onMark }: { h: HitT; used: string[]; other: Map<string, number> | null; mark?: Mark; onMark: (id: string, m: Mark) => void }) {
  const [open, setOpen] = useState(false);
  const otherRank = other?.get(h.id);
  const delta = other ? (otherRank === undefined ? "new" : otherRank - h.rank) : null;
  return (
    <>
      <tr
        className={cx(
          "border-b border-line/60 align-top hover:bg-sunken",
          other && otherRank === undefined && "bg-add-soft/60",
          mark === "expected" && "outline outline-1 -outline-offset-1 outline-add",
          mark === "must_not" && "outline outline-1 -outline-offset-1 outline-del",
        )}
      >
        <td className="px-2 py-1.5 font-mono text-muted">{h.rank}</td>
        {other && (
          <td className="px-1 py-1.5 font-mono text-[11px]">
            {delta === "new" ? (
              <Badge tone="add">new</Badge>
            ) : delta === 0 ? (
              <span className="text-faint">=</span>
            ) : (
              <span className={(delta as number) > 0 ? "text-add" : "text-del"}>{(delta as number) > 0 ? `↑${delta}` : `↓${-(delta as number)}`}</span>
            )}
          </td>
        )}
        <td className="px-2 py-1.5 text-right font-mono tabular-nums">{h.score.toFixed(4)}</td>
        {used.map((c) => {
          const x = h.channels[c];
          return (
            <td key={c} className="px-2 py-1.5 text-right font-mono text-[11px] tabular-nums whitespace-nowrap">
              {x ? (
                <span className={h.why.includes(c) ? "text-fg" : "text-faint"}>
                  <b className="font-semibold">{x.rank}</b> · {num(x.score, 3)}
                </span>
              ) : (
                <span className="text-faint">—</span>
              )}
            </td>
          );
        })}
        <td className="min-w-[280px] px-2 py-1.5">
          <div className="flex flex-wrap items-center gap-1">
            <Link className="font-mono text-[11px] text-accent hover:underline" href={href("/documents/", { id: h.document_key || h.document_id, v: h.version_id })}>
              {h.document_key || h.document_id} v{h.version_number}
            </Link>
            <span className="font-mono text-[11px] text-muted">
              {h.valid_from ?? "…"} → {h.valid_to ?? "open"}
            </span>
            {h.why.map((w) => (
              <Badge key={w} tone={w === "exact" ? "accent" : w === "graph" ? "pin" : "neutral"}>{w}</Badge>
            ))}
            {h.duplicate_of && <Badge tone="warn" title="Repeats an earlier hit">{h.duplicate_exact ? "duplicate" : "near-duplicate"} of #{h.duplicate_of}</Badge>}
            {h.scope && <Badge title={h.scope}>scoped</Badge>}
          </div>
          <div className={cx("mt-0.5 text-fg", !open && "line-clamp-2")}>{h.text}</div>
          {h.paths.length > 0 && (
            <button onClick={() => setOpen(!open)} className="mt-0.5 cursor-pointer text-[11px] text-pin hover:underline">
              {open ? "hide" : "show"} {h.paths.length} graph step{h.paths.length > 1 ? "s" : ""}
            </button>
          )}
          {open && (
            <ol className="mt-1 space-y-0.5 font-mono text-[11px] text-muted">
              {h.paths.map(([a, rel, b], i) => (
                <li key={i}>
                  {a} <span className="text-pin">—{rel}→</span> {b}
                </li>
              ))}
            </ol>
          )}
        </td>
        <td className="px-2 py-1.5 whitespace-nowrap">
          <span className="flex gap-1">
            <Button size="sm" variant={mark === "expected" ? "primary" : "default"} title="Mark as expected" onClick={() => onMark(h.id, "expected")}>✓</Button>
            <Button size="sm" variant={mark === "must_not" ? "danger" : "default"} title="Mark as must not appear" onClick={() => onMark(h.id, "must_not")}>✕</Button>
          </span>
        </td>
      </tr>
    </>
  );
}

function ExplainPanel({ data, title = "Explain" }: { data?: SearchResult; title?: string }) {
  if (!data) return <Panel title={title}><Empty>Run a query.</Empty></Panel>;
  const e = data.explain;
  return (
    <Panel title={title} bodyClass="space-y-3 text-[12px]">
      <div>
        <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-faint">Query</div>
        <div className="flex flex-wrap gap-1">
          {e.entities.length ? e.entities.map((x) => <Badge key={x} tone="accent">{x}</Badge>) : <span className="text-muted">no entities recognised</span>}
        </div>
        <div className="mt-1 text-muted">
          over {e.corpus.records} records in {e.corpus.documents} documents · {e.dense}
        </div>
      </div>
      <div>
        <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-faint">1 · Channels (asked for {e.rounds.at(-1)?.limit} each)</div>
        <table className="w-full">
          <tbody>
            {e.channels.map((c) => (
              <tr key={c.name} className="border-b border-line/50 last:border-0">
                <td className="py-1 font-mono">{c.name}{c.seeded && <span className="text-faint"> (seeded)</span>}</td>
                <td className="py-1 text-right tabular-nums">{c.returned}</td>
                <td className="py-1 text-right font-mono text-[11px] text-muted">{c.ms.toFixed(1)} ms</td>
                <td className="py-1 pl-2 font-mono text-[10px] text-faint">{Object.entries(c.config).map(([k, v]) => `${k}=${String(v)}`).join(" ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div>
        <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-faint">2 · Fusion</div>
        <div className="font-mono text-[11px]">
          RRF k={e.fusion.k}
          {e.fusion.pin_exact && ", exact hits pinned first"} · weights{" "}
          {Object.entries(e.fusion.weights).map(([k, v]) => `${k}=${v}`).join(" ")}
        </div>
      </div>
      <div>
        <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-faint">3 · Point-in-time filter</div>
        <code className="block break-all rounded bg-sunken p-1.5 font-mono text-[11px]">{e.filter}</code>
        <div className="mt-1 flex flex-wrap gap-1">
          {Object.entries(e.dropped_by_reason).map(([r, n]) => (
            <Badge key={r} tone={r === "superseded" ? "del" : r === "not_yet_valid" ? "warn" : "neutral"}>{n} {REASON_TEXT[r] ?? r}</Badge>
          ))}
          {!Object.keys(e.dropped_by_reason).length && <span className="text-muted">dropped nothing</span>}
        </div>
      </div>
      <div>
        <div className="mb-1 text-[11px] font-medium uppercase tracking-wide text-faint">Rounds (oversample ×{e.oversample}, at most {e.max_rounds})</div>
        {e.rounds.map((r, i) => (
          <div key={i} className="font-mono text-[11px] text-muted">
            #{i + 1}: depth {r.limit} → fused {r.fused}, kept {r.kept}, dropped {r.dropped}
            {r.seeds ? `, ${r.seeds} graph seeds` : ""}
            {r.saturated ? ", saturated" : ""}
          </div>
        ))}
        {e.reranked && <div className="text-muted">then reranked</div>}
      </div>
      <div className="font-mono text-[11px] text-faint">
        {Object.entries(e.stages_ms).map(([k, v]) => `${k} ${v.toFixed(1)}ms`).join(" · ")}
      </div>
    </Panel>
  );
}

function DroppedPanel({ dropped, marks, onMark }: { dropped: DroppedT[]; marks: Record<string, Mark>; onMark: (id: string, m: Mark) => void }) {
  const [show, setShow] = useState(true);
  return (
    <Panel
      title={`Dropped by the point-in-time filter (${dropped.length})`}
      actions={<Button size="sm" variant="ghost" onClick={() => setShow(!show)}>{show ? "hide" : "show"}</Button>}
      bodyClass="p-0"
    >
      {show &&
        (dropped.length === 0 ? (
          <Empty>Nothing was dropped: every candidate was in force.</Empty>
        ) : (
          <table className="w-full text-[12px]">
            <thead className="text-left text-[11px] text-faint">
              <tr className="border-b border-line">
                <th className="px-3 py-1.5 font-medium">Fused #</th>
                <th className="px-2 py-1.5 font-medium">Reason</th>
                <th className="px-2 py-1.5 font-medium">Document</th>
                <th className="px-2 py-1.5 font-medium">Valid</th>
                <th className="px-2 py-1.5 font-medium">Text</th>
                <th className="px-2 py-1.5 font-medium">Mark</th>
              </tr>
            </thead>
            <tbody>
              {dropped.map((d) => (
                <tr key={d.id} className="border-b border-line/60 align-top last:border-0 hover:bg-sunken">
                  <td className="px-3 py-1.5 font-mono text-muted">{d.fused_rank}</td>
                  <td className="px-2 py-1.5">
                    <Badge tone={d.reason === "superseded" ? "del" : d.reason === "not_yet_valid" ? "warn" : "neutral"}>{REASON_TEXT[d.reason] ?? d.reason}</Badge>
                  </td>
                  <td className="px-2 py-1.5 font-mono text-[11px] whitespace-nowrap">
                    <Link className="text-accent hover:underline" href={href("/documents/", { id: d.document_key || d.document_id, v: d.version_id })}>
                      {d.document_key} v{d.version_number}
                    </Link>
                  </td>
                  <td className="px-2 py-1.5 font-mono text-[11px] text-muted whitespace-nowrap">
                    {d.valid_from ?? "…"} → {d.valid_to ?? "open"}
                  </td>
                  <td className="px-2 py-1.5 text-muted"><span className="line-clamp-2">{d.text}</span></td>
                  <td className="px-2 py-1.5">
                    <Button size="sm" variant={marks[d.id] === "must_not" ? "danger" : "default"} title="Must not appear on this date" onClick={() => onMark(d.id, "must_not")}>✕</Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        ))}
    </Panel>
  );
}

function GoldenPanel({
  enabled,
  query,
  asOf,
  knownAt,
  k,
  scope,
  marks,
  hits,
  onClear,
}: {
  enabled: boolean;
  query: string;
  asOf: string;
  knownAt: string;
  k: number;
  scope: string | null;
  marks: Record<string, Mark>;
  hits: Map<string, HitT>;
  onClear: () => void;
}) {
  const qc = useQueryClient();
  const [gran, setGran] = useState<Granularity>("version");
  const [tags, setTags] = useState("");
  const [id, setId] = useState("");
  const [note, setNote] = useState("");
  const entries = Object.entries(marks).filter(([hid]) => hits.has(hid));
  const target = (h: HitT) =>
    gran === "record"
      ? { record: h.id }
      : gran === "segment"
        ? { document: h.document_key || h.document_id, segment: h.segment_id }
        : gran === "document"
          ? { document: h.document_key || h.document_id }
          : { document: h.document_key || h.document_id, version: h.version_number ?? undefined };
  const save = useMutation({
    mutationFn: () =>
      api.post<{ saved: Record<string, unknown>; file: string }>("/golden", {
        id: id.trim() || null,
        query,
        as_of: asOf || null,
        known_at: knownAtParam(knownAt),
        scope,
        k,
        expected: entries.filter(([, m]) => m === "expected").map(([hid]) => target(hits.get(hid)!)),
        must_not: entries.filter(([, m]) => m === "must_not").map(([hid]) => target(hits.get(hid)!)),
        tags: tags.split(",").map((t) => t.trim()).filter(Boolean),
        note,
      }),
    onSuccess: () => {
      onClear();
      setId("");
      qc.invalidateQueries({ queryKey: ["golden"] });
    },
  });
  return (
    <Panel title="Save as golden query" actions={!enabled && <span className="text-[11px] text-faint">start Studio with --reports DIR to save</span>}>
      <div className="flex flex-wrap items-end gap-2">
        <div className="min-w-[260px] flex-1 text-[12px]">
          {entries.length === 0 ? (
            <span className="text-muted">Mark hits with ✓ (expected) or ✕ (must not appear), here or in the dropped list.</span>
          ) : (
            <ul className="space-y-0.5">
              {entries.map(([hid, m]) => {
                const h = hits.get(hid)!;
                return (
                  <li key={hid} className="flex gap-2">
                    <Badge tone={m === "expected" ? "add" : "del"}>{m === "expected" ? "expected" : "must not"}</Badge>
                    <span className="font-mono text-[11px]">{JSON.stringify(target(h))}</span>
                  </li>
                );
              })}
            </ul>
          )}
        </div>
        <Field label="Match by">
          <Select value={gran} onChange={(e) => setGran(e.target.value as Granularity)}>
            <option value="version">document + version</option>
            <option value="document">document</option>
            <option value="segment">segment</option>
            <option value="record">record id</option>
          </Select>
        </Field>
        <Field label="Id (optional)">
          <Input value={id} onChange={(e) => setId(e.target.value)} className="w-[140px]" />
        </Field>
        <Field label="Tags">
          <Input value={tags} onChange={(e) => setTags(e.target.value)} placeholder="lookup, temporal" className="w-[160px]" />
        </Field>
        <Field label="Note">
          <Input value={note} onChange={(e) => setNote(e.target.value)} className="w-[180px]" />
        </Field>
        <Button variant="primary" disabled={!enabled || !entries.length || save.isPending} onClick={() => save.mutate()}>
          Append to golden.jsonl
        </Button>
      </div>
      {save.data && <div className="mt-2 text-[12px] text-add">Saved {String(save.data.saved.id)} to {save.data.file}.</div>}
      <div className="mt-2"><ErrorNote error={save.error} /></div>
      <div className="mt-2 text-[11px] text-faint">
        as_of {asOf || "none (latest)"} · known_at {knownAt || "now"} · scope {scope ?? "global"} · k {k} · tagged <span className="font-mono">studio</span>
      </div>
    </Panel>
  );
}
