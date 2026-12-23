"use client";
// The version DAG of one document, drawn with Cytoscape on computed lanes.
import { useEffect, useRef } from "react";
import type { Core } from "cytoscape";
import type { Version } from "@/lib/api";
import { useStudio } from "@/lib/state";

export function cssVar(name: string) {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

/** Lanes: a version continues its first parent's lane unless a sibling took it. */
export function layoutLanes(versions: Version[]) {
  const sorted = [...versions].sort((a, b) => a.number - b.number);
  const lane = new Map<string, number>();
  const tip = new Map<number, string>();
  const scopeLane = new Map<string, number>();
  let lanes = 0;
  for (const v of sorted) {
    const p = v.parents[0];
    let l: number | undefined;
    if (v.scope) {
      l = scopeLane.get(v.scope);
      if (l === undefined) {
        l = ++lanes;
        scopeLane.set(v.scope, l);
      }
    } else if (p && lane.has(p) && tip.get(lane.get(p)!) === p) {
      l = lane.get(p)!;
    } else if (!p) {
      l = lanes === 0 && !tip.has(0) ? 0 : ++lanes;
    } else {
      l = ++lanes;
    }
    lane.set(v.id, l);
    tip.set(l, v.id);
  }
  return { sorted, lane, lanes: lanes + 1 };
}

export function VersionDag({
  versions,
  headId,
  selected,
  onSelect,
  height = 170,
}: {
  versions: Version[];
  headId: string | null;
  selected: string | null;
  onSelect: (id: string) => void;
  height?: number;
}) {
  const box = useRef<HTMLDivElement>(null);
  const cy = useRef<Core | null>(null);
  const { theme } = useStudio();
  const onSelectRef = useRef(onSelect);
  onSelectRef.current = onSelect;

  useEffect(() => {
    let dead = false;
    (async () => {
      const cytoscape = (await import("cytoscape")).default;
      if (dead || !box.current) return;
      const { sorted, lane } = layoutLanes(versions);
      const c = {
        fg: cssVar("--fg"),
        muted: cssVar("--muted"),
        panel: cssVar("--panel"),
        line: cssVar("--line-strong"),
        accent: cssVar("--accent"),
        del: cssVar("--del"),
        warn: cssVar("--warn"),
        draft: cssVar("--draft"),
        pin: cssVar("--pin"),
        sunken: cssVar("--sunken"),
      };
      const ids = new Set(versions.map((v) => v.id));
      const elements = [
        ...sorted.map((v, i) => ({
          data: {
            id: v.id,
            label: `v${v.number}${v.scope ? "*" : ""}`,
            sub: v.effective_from,
            status: v.status,
            future: v.future ? 1 : 0,
            pinned: v.pins && v.pins.length ? 1 : 0,
            head: v.id === headId ? 1 : 0,
          },
          position: { x: 40 + i * 84, y: 30 + (lane.get(v.id) ?? 0) * 56 },
        })),
        ...sorted.flatMap((v) =>
          v.parents
            .filter((p) => ids.has(p))
            .map((p, i) => ({ data: { id: `${p}->${v.id}`, source: p, target: v.id, merge: i > 0 ? 1 : 0 } })),
        ),
      ];
      cy.current?.destroy();
      const inst = cytoscape({
        container: box.current,
        elements,
        layout: { name: "preset", padding: 18 },
        userZoomingEnabled: true,
        userPanningEnabled: true,
        boxSelectionEnabled: false,
        autoungrabify: true,
        minZoom: 0.3,
        maxZoom: 2,
        style: [
          {
            selector: "node",
            style: {
              shape: "round-rectangle",
              width: 46,
              height: 24,
              "background-color": c.panel,
              "border-width": 1.5,
              "border-color": c.line,
              label: "data(label)",
              color: c.fg,
              "font-size": 11,
              "font-family": "ui-monospace, Menlo, monospace",
              "text-valign": "center",
              "text-halign": "center",
            },
          },
          { selector: "node[head = 1]", style: { "font-weight": "bold", "border-color": c.accent } },
          { selector: "node[future = 1]", style: { "border-color": c.warn, "border-width": 2 } },
          { selector: 'node[status = "draft"]', style: { "border-style": "dashed", "border-color": c.draft, color: c.draft } },
          { selector: 'node[status = "withdrawn"]', style: { "border-color": c.del, color: c.del, "background-color": c.sunken, "text-decoration": "line-through" } as never },
          { selector: "node[pinned = 1]", style: { "outline-width": 3, "outline-color": c.pin, "outline-offset": 2 } as never },
          { selector: "node:selected", style: { "background-color": c.accent, color: "#fff", "border-color": c.accent } },
          {
            selector: "edge",
            style: {
              width: 1.5,
              "line-color": c.line,
              "target-arrow-color": c.line,
              "target-arrow-shape": "triangle",
              "arrow-scale": 0.8,
              "curve-style": "taxi",
              "taxi-direction": "horizontal",
            } as never,
          },
          { selector: "edge[merge = 1]", style: { "line-style": "dashed" } },
        ],
      });
      inst.on("tap", "node", (e) => onSelectRef.current(e.target.id()));
      if (selected) inst.$id(selected).select();
      inst.fit(undefined, 18);
      if (inst.zoom() > 1.2) {
        inst.zoom(1.2);
        inst.center();
      }
      cy.current = inst;
    })();
    return () => {
      dead = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [versions, headId, theme]);

  useEffect(() => {
    const inst = cy.current;
    if (!inst) return;
    inst.$("node:selected").unselect();
    if (selected) inst.$id(selected).select();
  }, [selected]);

  useEffect(() => () => cy.current?.destroy(), []);

  return <div ref={box} style={{ height }} className="w-full" aria-label="Version graph" role="img" />;
}
