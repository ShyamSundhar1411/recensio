"use client";
// Long texts: a virtualised line view with per-line provenance, and diffs.
import { useVirtualizer } from "@tanstack/react-virtual";
import { useEffect, useMemo, useRef, useState } from "react";
import type { DiffT, SegmentView } from "@/lib/api";
import { cx } from "./ui";

const HUES = [215, 150, 30, 280, 190, 340, 95, 255, 0, 60];

export function versionColor(n: number | null | undefined) {
  if (!n) return "var(--faint)";
  return `oklch(0.62 0.13 ${HUES[(n - 1) % HUES.length]})`;
}

function useLines<T>(items: T[], estimate = 22) {
  const parent = useRef<HTMLDivElement>(null);
  const v = useVirtualizer({ count: items.length, getScrollElement: () => parent.current, estimateSize: () => estimate, overscan: 20 });
  return { parent, v };
}

export function ProvenanceText({
  segments,
  highlight,
  height = 520,
  onPick,
}: {
  segments: SegmentView[];
  highlight?: string | null;
  height?: number;
  onPick?: (versionId: string) => void;
}) {
  const { parent, v } = useLines(segments);
  // when the date moves, lines that arrive are highlighted in, as on the landing
  const prev = useRef<Set<string> | null>(null);
  const [fresh, setFresh] = useState<Set<string>>(new Set());
  const ids = segments.map((s) => s.segment_id).join();
  const uniform = segments.every((s) => s.since_version_id === segments[0]?.since_version_id);
  useEffect(() => {
    const now = new Set(segments.map((s) => s.segment_id));
    if (prev.current) setFresh(new Set([...now].filter((x) => !prev.current!.has(x))));
    prev.current = now;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids]);
  return (
    <div ref={parent} style={{ height: Math.max(48, Math.min(height, v.getTotalSize() + 4)) }} className="overflow-auto scroll-thin rounded-lg border border-line bg-panel text-[13px]">
      <div style={{ height: v.getTotalSize(), position: "relative" }}>
        {v.getVirtualItems().map((row) => {
          const s = segments[row.index];
          const hl = highlight && !uniform && s.since_version_id === highlight;
          return (
            <div
              key={row.key}
              data-index={row.index}
              ref={v.measureElement}
              className={cx("absolute left-0 flex w-full border-b border-line/50 hover:bg-sunken", hl && "bg-accent-soft", fresh.has(s.segment_id) && "ln-new")}
              style={{ transform: `translateY(${row.start}px)` }}
            >
              <span className="w-10 shrink-0 select-none py-1 pr-2 text-right font-mono text-[11px] text-faint">{row.index + 1}</span>
              <button
                type="button"
                onClick={() => onPick?.(s.since_version_id)}
                title={`Added in v${s.since_number ?? "?"}, in force from ${s.since_effective_from ?? "?"}\nsegment ${s.segment_id}`}
                className="flex w-[118px] shrink-0 items-start gap-1.5 py-1 text-left font-mono text-[10.5px] text-muted hover:text-fg cursor-pointer"
              >
                <span className="mt-1 h-2.5 w-1 shrink-0 rounded-sm" style={{ background: versionColor(s.since_number) }} />
                <span className="w-7">v{s.since_number ?? "?"}</span>
                <span>{s.since_effective_from ?? "—"}</span>
              </button>
              <span className="min-w-0 flex-1 py-1 pr-3 text-fg"><span className="ln-text whitespace-pre-wrap break-words">{s.text || " "}</span></span>
            </div>
          );
        })}
      </div>
    </div>
  );
}

type Row =
  | { kind: "same"; a: SegmentView; b: SegmentView }
  | { kind: "del"; a: SegmentView }
  | { kind: "add"; b: SegmentView };

/** Align two versions by segment id (LCS), so moved lines show as remove + add. */
export function align(a: SegmentView[], b: SegmentView[]): Row[] {
  const n = a.length;
  const m = b.length;
  if (n * m > 6_000_000) {
    const inB = new Set(b.map((s) => s.segment_id));
    const inA = new Set(a.map((s) => s.segment_id));
    return [
      ...a.filter((s) => !inB.has(s.segment_id)).map((s) => ({ kind: "del" as const, a: s })),
      ...b.map((s) => (inA.has(s.segment_id) ? { kind: "same" as const, a: s, b: s } : { kind: "add" as const, b: s })),
    ];
  }
  const dp = new Uint32Array((n + 1) * (m + 1));
  const at = (i: number, j: number) => i * (m + 1) + j;
  for (let i = n - 1; i >= 0; i--)
    for (let j = m - 1; j >= 0; j--)
      dp[at(i, j)] = a[i].segment_id === b[j].segment_id ? dp[at(i + 1, j + 1)] + 1 : Math.max(dp[at(i + 1, j)], dp[at(i, j + 1)]);
  const rows: Row[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i].segment_id === b[j].segment_id) {
      rows.push({ kind: "same", a: a[i++], b: b[j++] });
    } else if (dp[at(i + 1, j)] >= dp[at(i, j + 1)]) rows.push({ kind: "del", a: a[i++] });
    else rows.push({ kind: "add", b: b[j++] });
  }
  while (i < n) rows.push({ kind: "del", a: a[i++] });
  while (j < m) rows.push({ kind: "add", b: b[j++] });
  return rows;
}

/** Side-by-side pairs: a run of removals is paired with the run of additions after it. */
function pairs(rows: Row[]) {
  const out: { left?: SegmentView; right?: SegmentView; kind: "same" | "change" }[] = [];
  let k = 0;
  while (k < rows.length) {
    const r = rows[k];
    if (r.kind === "same") {
      out.push({ left: r.a, right: r.b, kind: "same" });
      k++;
      continue;
    }
    const dels: SegmentView[] = [];
    const adds: SegmentView[] = [];
    while (k < rows.length && rows[k].kind !== "same") {
      const x = rows[k++];
      if (x.kind === "del") dels.push(x.a);
      else if (x.kind === "add") adds.push(x.b);
    }
    for (let t = 0; t < Math.max(dels.length, adds.length); t++) out.push({ left: dels[t], right: adds[t], kind: "change" });
  }
  return out;
}

export function DiffView({ diff, mode, height = 520, contextOnly }: { diff: DiffT; mode: "split" | "inline"; height?: number; contextOnly?: boolean }) {
  const moved = useMemo(() => new Set(diff.moved), [diff.moved]);
  const rows = useMemo(() => {
    const r = align(diff.a, diff.b);
    if (!contextOnly) return r;
    const keep = new Set<number>();
    r.forEach((x, i) => {
      if (x.kind !== "same" || moved.has(x.b.segment_id)) for (let d = -2; d <= 2; d++) keep.add(i + d);
    });
    return r.filter((_, i) => keep.has(i));
  }, [diff, contextOnly, moved]);
  const split = useMemo(() => pairs(rows), [rows]);
  const items = mode === "split" ? split : rows;
  const { parent, v } = useLines(items as unknown[]);
  const cell = (s: SegmentView | undefined, side: "a" | "b", changed: boolean) => (
    <div
      className={cx(
        "flex min-w-0 flex-1 border-line/40",
        side === "a" && "border-r",
        changed && s && (side === "a" ? "ln-del" : "ln-add"),
        !s && changed && "bg-sunken",
      )}
    >
      <span className={cx("w-5 shrink-0 select-none py-1 text-center font-mono", side === "a" ? "text-del" : "text-warn")}>{changed && s ? (side === "a" ? "−" : "+") : ""}</span>
      <span className="min-w-0 flex-1 py-1 pr-2">
        <span className="ln-text whitespace-pre-wrap break-words">{s?.text ?? ""}</span>
        {s && moved.has(s.segment_id) && <span className="ml-2 rounded bg-warn-soft px-1 text-[10px] text-warn">moved</span>}
      </span>
    </div>
  );
  return (
    <div ref={parent} style={{ height: Math.max(48, Math.min(height, v.getTotalSize() + 4)) }} className="overflow-auto scroll-thin rounded-lg border border-line bg-panel text-[13px]">
      {items.length === 0 && <div className="p-4 text-muted">No differences.</div>}
      <div style={{ height: v.getTotalSize(), position: "relative" }}>
        {v.getVirtualItems().map((vr) => {
          const style = { transform: `translateY(${vr.start}px)` };
          if (mode === "split") {
            const p = split[vr.index];
            return (
              <div key={vr.key} data-index={vr.index} ref={v.measureElement} style={style} className="absolute left-0 flex w-full border-b border-line/30">
                {cell(p.left, "a", p.kind === "change")}
                {cell(p.right, "b", p.kind === "change")}
              </div>
            );
          }
          const r = rows[vr.index];
          const s = r.kind === "add" ? r.b : r.a;
          const isMoved = r.kind !== "del" && moved.has((r.kind === "same" ? r.b : r.b).segment_id);
          return (
            <div
              key={vr.key}
              data-index={vr.index}
              ref={v.measureElement}
              style={style}
              className={cx("absolute left-0 flex w-full border-b border-line/30", r.kind === "add" && "ln-add", r.kind === "del" && "ln-del")}
            >
              <span className={cx("w-5 shrink-0 select-none py-1 text-center font-mono", r.kind === "add" ? "text-warn" : "text-del")}>{r.kind === "add" ? "+" : r.kind === "del" ? "−" : ""}</span>
              <span className="min-w-0 flex-1 py-1 pr-2">
                <span className="ln-text whitespace-pre-wrap break-words">{s.text}</span>
                {isMoved && <span className="ml-2 rounded bg-warn-soft px-1 text-[10px] text-warn">moved</span>}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
