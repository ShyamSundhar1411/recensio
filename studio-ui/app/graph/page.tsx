"use client";
import Link from "next/link";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Core } from "cytoscape";
import { api, type GraphEdge, type GraphNode } from "@/lib/api";
import { todayISO } from "@/lib/format";
import { useStudio } from "@/lib/state";
import { href, useParams } from "@/lib/url";
import { cssVar } from "@/components/dag";
import { AsOfSlider } from "@/components/time";
import { Badge, Button, Empty, ErrorNote, Field, Input, Panel, Select, Spinner, cx } from "@/components/ui";

type Overview = { edges: number; relations: Record<string, number>; entities: number; top: { node: string; degree: number }[]; dates: string[] };
type Hood = { center: string; nodes: GraphNode[]; edges: GraphEdge[]; truncated: boolean };
type PathT = { found: boolean; nodes: string[]; edges: GraphEdge[] };

const valid = (e: GraphEdge, d: string) => (!e.valid_from || e.valid_from <= d) && (!e.valid_to || e.valid_to > d);

function hue(kind: string) {
  let h = 0;
  for (const c of kind) h = (h * 31 + c.charCodeAt(0)) % 360;
  return h;
}

export default function GraphPage() {
  const { scope, meta } = useStudio();
  const { get, set } = useParams();
  const node = get("node");
  const source = get("source", meta?.graph_sources.includes("stored") ? "stored" : "derived");
  const hops = Number(get("hops", "1"));
  const asOf = get("as_of") || todayISO();
  const records = get("records", "1") === "1";
  const pathTo = get("path");
  const hidden = useMemo(() => new Set(get("hide").split(",").filter(Boolean)), [get]);
  const [search, setSearch] = useState("");
  const [picked, setPicked] = useState<string | null>(null);

  const ov = useQuery({ queryKey: ["graph-ov", source, scope, asOf], queryFn: () => api.get<Overview>("/graph/overview", { source, scope, as_of: asOf }) });
  const found = useQuery({
    queryKey: ["graph-search", search, source, scope],
    queryFn: () => api.get<{ node: string; degree: number }[]>("/graph/search", { q: search, source, scope }),
    enabled: search.length >= 2,
  });
  const hood = useQuery({
    queryKey: ["graph-hood", node, hops, source, scope, records],
    queryFn: () => api.get<Hood>("/graph/neighbourhood", { node, hops, source, scope, records }),
    enabled: !!node,
  });
  const path = useQuery({
    queryKey: ["graph-path", node, pathTo, asOf, source, scope],
    queryFn: () => api.get<PathT>("/graph/path", { src: node, dst: pathTo, as_of: asOf, source, scope }),
    enabled: !!node && !!pathTo,
  });

  const box = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  const { theme } = useStudio();

  // Build the canvas when the neighbourhood changes; scrubbing only restyles.
  useEffect(() => {
    let dead = false;
    const data = hood.data;
    if (!data || !box.current) return;
    (async () => {
      const cytoscape = (await import("cytoscape")).default;
      if (dead || !box.current) return;
      cy.current?.destroy();
      const c = { fg: cssVar("--fg"), muted: cssVar("--muted"), line: cssVar("--line-strong"), accent: cssVar("--accent"), panel: cssVar("--panel"), warn: cssVar("--warn") };
      const ids = new Set(data.nodes.map((n) => n.id));
      const inst = cytoscape({
        container: box.current,
        elements: [
          ...data.nodes.map((n) => ({
            data: { id: n.id, label: n.kind === "record" ? `${n.label}` : n.label, kind: n.kind, rec: n.kind === "record" ? 1 : 0, center: n.id === data.center ? 1 : 0, color: `hsl(${hue(n.kind)}, 55%, 55%)` },
          })),
          ...data.edges.filter((e) => ids.has(e.src) && ids.has(e.dst)).map((e) => ({ data: { id: e.id, source: e.src, target: e.dst, relation: e.relation } })),
        ],
        layout: { name: "cose", animate: false, padding: 30, nodeRepulsion: () => 24000, idealEdgeLength: () => 90, nodeOverlap: 20, componentSpacing: 60 } as never,
        minZoom: 0.15,
        maxZoom: 3,
        style: [
          { selector: "node", style: { "background-color": "data(color)", label: "data(label)", "font-size": 10, color: c.fg, "text-valign": "bottom", "text-margin-y": 3, width: 14, height: 14, "text-max-width": "140px", "text-wrap": "ellipsis" } as never },
          { selector: "node[rec = 1]", style: { shape: "round-rectangle", width: 9, height: 9, "background-color": c.muted, label: "", "font-size": 9, color: c.muted } },
          { selector: "node[rec = 1]:selected", style: { label: "data(label)" } },
          { selector: "node[center = 1]", style: { width: 22, height: 22, "border-width": 3, "border-color": c.accent, "font-weight": "bold" } },
          { selector: "edge", style: { width: 1, "line-color": c.line, "target-arrow-shape": "triangle", "target-arrow-color": c.line, "arrow-scale": 0.6, "curve-style": "bezier", "font-size": 9, color: c.muted, "text-rotation": "autorotate", "text-background-color": c.panel, "text-background-opacity": 1 } as never },
          { selector: "edge.onpath, edge:selected, edge.near", style: { label: "data(relation)" } },
          { selector: ".gone", style: { display: "none" } },
          { selector: ".faded", style: { opacity: 0.25 } },
          { selector: ".onpath", style: { "line-color": c.warn, "target-arrow-color": c.warn, width: 3, "border-width": 3, "border-color": c.warn } },
          { selector: "node:selected", style: { "border-width": 3, "border-color": c.accent } },
        ],
      });
      if (inst.zoom() > 1.3) {
        inst.zoom(1.3);
        inst.center();
      }
      inst.on("tap", "node", (e) => {
        setPicked(e.target.id());
        inst.edges().removeClass("near");
        e.target.connectedEdges().addClass("near");
      });
      inst.on("dbltap", "node", (e) => set({ node: e.target.id(), path: null }, true));
      cy.current = inst;
      restyle();
    })();
    return () => {
      dead = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hood.data, theme]);

  const restyle = () => {
    const inst = cy.current;
    const data = hood.data;
    if (!inst || !data) return;
    const byId = new Map(data.edges.map((e) => [e.id, e]));
    inst.batch(() => {
      inst.edges().forEach((el) => {
        const e = byId.get(el.id());
        const show = !!e && valid(e, asOf) && !hidden.has(e.relation);
        el.toggleClass("gone", !show);
      });
      inst.nodes().forEach((n) => {
        const live = n.connectedEdges().not(".gone").length > 0;
        n.toggleClass("faded", !live && n.id() !== data.center);
      });
      inst.elements().removeClass("onpath");
      if (path.data?.found) {
        path.data.nodes.forEach((id) => inst.$id(id).addClass("onpath"));
        path.data.edges.forEach((e) => inst.$id(e.id).addClass("onpath"));
      }
    });
  };
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(restyle, [asOf, hidden, path.data, hood.data]);
  useEffect(() => () => cy.current?.destroy(), []);

  const visibleEdges = hood.data ? hood.data.edges.filter((e) => valid(e, asOf) && !hidden.has(e.relation)).length : 0;
  const pickedNode = hood.data?.nodes.find((n) => n.id === picked);
  const relations = Object.keys(ov.data?.relations ?? {});
  const ticks = (ov.data?.dates ?? []).map((d) => ({ date: d, label: "·" }));

  return (
    <div className="grid h-full grid-cols-[280px_minmax(0,1fr)] gap-3 p-4">
      <div className="space-y-3 overflow-auto scroll-thin">
        <Panel title="Find an entity">
          <Input data-search placeholder="code, rule, term…  /" value={search} onChange={(e) => setSearch(e.target.value)} className="w-full" />
          <ul className="mt-2 max-h-[240px] overflow-auto scroll-thin text-[12px]">
            {(search.length >= 2 ? found.data ?? [] : ov.data?.top ?? []).map((t) => (
              <li key={t.node}>
                <button onClick={() => set({ node: t.node, path: null }, true)} className={cx("flex w-full cursor-pointer justify-between rounded px-1.5 py-0.5 text-left hover:bg-sunken", t.node === node && "bg-accent-soft")}>
                  <span className="truncate font-mono text-[11px]">{t.node}</span>
                  <span className="text-faint tabular-nums">{t.degree}</span>
                </button>
              </li>
            ))}
          </ul>
          {search.length < 2 && <div className="mt-1 text-[11px] text-faint">Most connected entities on the date.</div>}
        </Panel>
        <Panel title="View">
          <div className="space-y-2">
            <Field label="Source">
              <Select value={source} onChange={(e) => set({ source: e.target.value })}>
                {(meta?.graph_sources ?? ["derived"]).map((s) => (
                  <option key={s} value={s}>{s === "stored" ? "stored edge table" : "derived (ledger extractor)"}</option>
                ))}
              </Select>
            </Field>
            <Field label="Hops">
              <Select value={String(hops)} onChange={(e) => set({ hops: e.target.value })}>
                {[1, 2, 3].map((h) => <option key={h}>{h}</option>)}
              </Select>
            </Field>
            <label className="flex items-center gap-1.5 text-[12px]">
              <input type="checkbox" checked={records} onChange={(e) => set({ records: e.target.checked ? null : "0" })} /> show segment nodes
            </label>
            <Field label="Edge types">
              <div className="flex flex-wrap gap-1">
                {relations.map((r) => (
                  <button
                    key={r}
                    onClick={() => {
                      const next = new Set(hidden);
                      if (next.has(r)) next.delete(r);
                      else next.add(r);
                      set({ hide: [...next].join(",") });
                    }}
                    className={cx("cursor-pointer rounded border px-1.5 py-px text-[11px]", hidden.has(r) ? "border-line text-faint line-through" : "border-line-strong text-fg")}
                  >
                    {r} <span className="text-faint">{ov.data?.relations[r]}</span>
                  </button>
                ))}
              </div>
            </Field>
            <Field label="Highlight path to">
              <span className="flex gap-1">
                <Input placeholder="entity id" defaultValue={pathTo} onKeyDown={(e) => e.key === "Enter" && set({ path: (e.target as HTMLInputElement).value })} className="w-full font-mono" />
                {pathTo && <Button size="sm" variant="ghost" className="h-7" onClick={() => set({ path: null })}>clear</Button>}
              </span>
            </Field>
            {path.data && (path.data.found ? <div className="text-[11px] text-warn">{path.data.edges.length} step path on {asOf}</div> : <div className="text-[11px] text-muted">No path on {asOf}.</div>)}
          </div>
        </Panel>
        {pickedNode && (
          <Panel title="Selected">
            <div className="space-y-1 text-[12px]">
              <div className="break-all font-mono">{pickedNode.id}</div>
              <Badge>{pickedNode.kind}</Badge> <span className="text-muted">{pickedNode.hops} hop(s) away</span>
              {pickedNode.text && <p className="text-muted">{pickedNode.text}</p>}
              <div className="flex gap-1.5 pt-1">
                {pickedNode.kind !== "record" && <Button size="sm" onClick={() => set({ node: pickedNode.id, path: null }, true)}>Expand from here</Button>}
                {pickedNode.kind !== "record" && node && pickedNode.id !== node && <Button size="sm" onClick={() => set({ path: pickedNode.id })}>Path</Button>}
                {pickedNode.document_key && <Link href={href("/documents/", { id: pickedNode.document_key })}><Button size="sm">Document</Button></Link>}
              </div>
            </div>
          </Panel>
        )}
      </div>
      <div className="flex min-h-0 flex-col gap-2">
        <div className="rounded-lg border border-line bg-panel px-3 py-1.5">
          <Field label={`As of ${asOf} · ${visibleEdges} of ${hood.data?.edges.length ?? 0} edges in force`}>
            <AsOfSlider value={asOf} onChange={(d) => set({ as_of: d })} ticks={ticks} />
          </Field>
        </div>
        <div className="relative min-h-[420px] flex-1 overflow-hidden rounded-lg border border-line bg-panel">
          <div ref={box} className="h-full w-full" />
          <div className="pointer-events-none absolute inset-x-0 top-0">
            {!node && <Empty>Pick an entity on the left to explore its neighbourhood. Double-click a node to re-centre.</Empty>}
            {hood.isLoading && <Spinner />}
            <ErrorNote error={hood.error ?? ov.error} />
          </div>
          {hood.data?.truncated && <div className="absolute top-2 right-2 z-10"><Badge tone="warn">truncated: too many nodes</Badge></div>}
          <div className="pointer-events-none absolute bottom-2 left-3 text-[11px] text-faint">click: details · double-click: re-centre · scroll: zoom</div>
        </div>
      </div>
    </div>
  );
}
