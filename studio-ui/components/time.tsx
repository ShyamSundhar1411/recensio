"use client";
// as_of (valid time) slider with version ticks, and a separate known_at control.
import { useEffect, useState } from "react";
import { addDays, dayNumber, fromDayNumber, todayISO } from "@/lib/format";
import { Button, Input, cx } from "./ui";

export type Tick = { date: string; label: string; tone?: "warn" | "del" | "draft" | "accent" };

export function AsOfSlider({
  value,
  onChange,
  ticks,
  min,
  max,
}: {
  value: string;
  onChange: (d: string) => void;
  ticks: Tick[];
  min?: string;
  max?: string;
}) {
  const today = todayISO();
  const dates = [...ticks.map((t) => t.date), today];
  const lo = dayNumber(min ?? addDays(dates.reduce((a, b) => (a < b ? a : b)), -30));
  const hi = dayNumber(max ?? addDays(dates.reduce((a, b) => (a > b ? a : b)), 60));
  const [local, setLocal] = useState(dayNumber(value));
  useEffect(() => setLocal(dayNumber(value)), [value]);
  const pos = (d: string) => `${((dayNumber(d) - lo) / Math.max(1, hi - lo)) * 100}%`;
  return (
    <div className="flex items-center gap-3">
      <div className="relative flex-1 pt-4 pb-1">
        <div className="pointer-events-none absolute inset-x-0 top-0 h-4">
          {ticks.map((t, i) => (
            <button
              key={i}
              type="button"
              title={`${t.label} · ${t.date}`}
              onClick={() => onChange(t.date)}
              className={cx(
                "pointer-events-auto absolute -translate-x-1/2 cursor-pointer font-mono text-[10px] leading-3 hover:text-fg",
                t.tone === "warn" ? "text-warn" : t.tone === "del" ? "text-del line-through" : t.tone === "draft" ? "text-draft" : "text-muted",
              )}
              style={{ left: pos(t.date) }}
            >
              {t.label}
            </button>
          ))}
          <span className="absolute top-0 h-4 w-px bg-accent/60" style={{ left: pos(today) }} title={`today ${today}`} />
        </div>
        <input
          type="range"
          aria-label="As of date"
          min={lo}
          max={hi}
          value={local}
          onChange={(e) => setLocal(Number(e.target.value))}
          onMouseUp={() => onChange(fromDayNumber(local))}
          onKeyUp={() => onChange(fromDayNumber(local))}
          onTouchEnd={() => onChange(fromDayNumber(local))}
          className="w-full"
        />
      </div>
      <Input type="date" aria-label="As of" value={fromDayNumber(local)} onChange={(e) => e.target.value && onChange(e.target.value)} className="w-[132px] font-mono" />
      <Button size="sm" variant="ghost" onClick={() => onChange(today)} title="As of today">
        today
      </Button>
    </div>
  );
}

export function KnownAt({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  return (
    <div className="flex items-center gap-1.5">
      <Input
        type="datetime-local"
        aria-label="Known at"
        value={value ? value.slice(0, 16) : ""}
        onChange={(e) => onChange(e.target.value)}
        className="w-[178px] font-mono"
      />
      {value && (
        <Button size="sm" variant="ghost" onClick={() => onChange("")} title="As known now">
          now
        </Button>
      )}
    </div>
  );
}

/** datetime-local (no zone) to an ISO instant in UTC. */
export function knownAtParam(v: string) {
  return v ? `${v.length === 16 ? `${v}:00` : v}Z` : null;
}
