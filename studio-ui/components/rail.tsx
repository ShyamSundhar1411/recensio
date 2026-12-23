"use client";
// The as-of rail: the docs landing's signature control, on the ledger's real dates. Its range runs
// from the earliest to the latest effective date (and today); each tick is a version coming into
// force. Moving it re-resolves the current page through the API's as_of; known_at sits beside it.
import { useQuery } from "@tanstack/react-query";
import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { api, type TimelineItem } from "@/lib/api";
import { addDays, dayNumber, fromDayNumber, todayISO } from "@/lib/format";
import { useStudio } from "@/lib/state";
import { useTime } from "@/lib/time";
import { cx } from "./ui";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const fmtDay = (iso: string) => {
  const [y, m, d] = iso.split("-");
  return `${Number(d)} ${MONTHS[Number(m) - 1]} ${y}`;
};

export function SandGlass() {
  return (
    <svg viewBox="0 0 100 100" className="size-full" aria-hidden>
      <g fill="currentColor">
        <rect className="sg-top" x="8" y="4" width="84" height="11" rx="5.5" />
        <rect className="sg-top" x="19" y="19" width="62" height="11" rx="5.5" />
        <rect className="sg-top" x="31" y="34" width="38" height="11" rx="5.5" />
        <circle cx="50" cy="50" r="6" />
        <rect className="sg-bot" x="31" y="55" width="38" height="11" rx="5.5" />
        <rect className="sg-bot" x="19" y="70" width="62" height="11" rx="5.5" />
        <rect className="sg-bot" x="8" y="85" width="84" height="11" rx="5.5" />
      </g>
    </svg>
  );
}

export function Hourglass({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 100 100" className={className} aria-hidden>
      <defs>
        <linearGradient id="hg" x1="0" y1="12" x2="0" y2="88" gradientUnits="userSpaceOnUse">
          <stop offset="0.1" stopColor="#b8005c" />
          <stop offset="0.55" stopColor="#ee5c27" />
          <stop offset="0.95" stopColor="#f6731f" />
        </linearGradient>
      </defs>
      <g fill="url(#hg)">
        <rect x="8" y="3.7" width="84" height="8" rx="4" />
        <rect x="19" y="16.3" width="62" height="8" rx="4" />
        <rect x="31" y="28.9" width="38" height="8" rx="4" />
        <circle cx="50" cy="47.7" r="6.2" />
        <rect x="31" y="58.5" width="38" height="8" rx="4" />
        <rect x="19" y="71.1" width="62" height="8" rx="4" />
        <rect x="8" y="83.7" width="84" height="8" rx="4" />
      </g>
    </svg>
  );
}

export function useTimeline() {
  const { scope } = useStudio();
  return useQuery({
    queryKey: ["timeline", scope],
    queryFn: () => api.get<{ today: string; items: TimelineItem[] }>("/timeline", { scope }),
    staleTime: 60_000,
  });
}

export function AsOfRail({ disabled, note }: { disabled?: boolean; note?: string }) {
  const { meta } = useStudio();
  const time = useTime();
  const tl = useTimeline();
  const today = todayISO();
  const r = meta?.range;
  const lo = dayNumber(addDays([r?.earliest ?? today, today].sort()[0], -45));
  const hi = dayNumber(addDays([r?.latest ?? today, today].sort()[1], 60));
  const span = Math.max(1, hi - lo);
  const pos = (d: number) => `${((d - lo) / span) * 100}%`;

  const [local, setLocal] = useState(dayNumber(time.asOf));
  const [flipped, setFlipped] = useState(false);
  const last = useRef(local);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  useEffect(() => {
    const d = dayNumber(time.asOf);
    setLocal(d);
    last.current = d;
  }, [time.asOf]);
  const move = (d: number) => {
    if (d !== last.current) setFlipped(d < last.current);
    last.current = d;
    setLocal(d);
    clearTimeout(timer.current);
    timer.current = setTimeout(() => time.set({ as_of: fromDayNumber(d) }), 160);
  };

  const ticks = useMemo(() => {
    const seen = new Map<number, boolean>();
    for (const i of tl.data?.items ?? []) {
      if (i.status !== "published") continue;
      const d = dayNumber(i.effective_from);
      seen.set(d, seen.get(d) || i.future);
    }
    return [...seen.entries()];
  }, [tl.data]);

  const labels = useMemo(() => {
    const out: { d: number; text: string; major: boolean }[] = [];
    const years = span / 365;
    const step = years > 30 ? 120 : years > 14 ? 60 : years > 6 ? 12 : years > 2.5 ? 6 : years > 1 ? 3 : 1;
    const start = new Date(lo * 864e5);
    const yStep = step / 12;
    const c =
      step >= 12
        ? new Date(Date.UTC(Math.ceil((start.getUTCFullYear() + 1) / yStep) * yStep, 0, 1))
        : new Date(Date.UTC(start.getUTCFullYear(), Math.floor(start.getUTCMonth() / step) * step + step, 1));
    while (c.getTime() / 864e5 < hi) {
      const m = c.getUTCMonth();
      out.push({ d: Math.round(c.getTime() / 864e5), text: m === 0 ? String(c.getUTCFullYear()) : `${MONTHS[m]} ${String(c.getUTCFullYear()).slice(2)}`, major: m === 0 });
      c.setUTCMonth(m + step);
    }
    return out;
  }, [lo, hi, span]);

  const progress = Math.min(1, Math.max(0, (local - lo) / span));
  const iso = fromDayNumber(local);
  const todayN = dayNumber(today);

  return (
    <div className={cx("flex min-w-0 flex-1 items-center gap-3", disabled && "opacity-45")} title={disabled ? note : undefined}>
      <div className="rail relative mx-6 h-[40px] min-w-[180px] flex-1 select-none">
        {labels.map((l) => (
          <span key={l.d} className="absolute bottom-[7px]" style={{ left: pos(l.d) }}>
            <span className={cx("rail-tick absolute bottom-0 w-px", l.major ? "h-[7px]" : "h-[4px]")} />
            <span className={cx("absolute top-[2px] -translate-x-1/2 whitespace-nowrap font-mono text-[9.5px] text-faint", !l.major && "max-md:hidden")}>{l.text}</span>
          </span>
        ))}
        <span className="rail-tick absolute inset-x-0 bottom-[7px] h-px" />
        <span className="rail-past absolute bottom-[7px] left-0 h-[2px] w-full" style={{ transform: `scaleX(${progress})` }} />
        {ticks.map(([d, future]) => (
          <span key={d} className={cx("rail-ver absolute bottom-[10px] h-[6px] w-px", future && "is-future")} style={{ left: pos(d) }} />
        ))}
        <span className="rail-today absolute bottom-[3px] size-[5px] -translate-x-1/2 rounded-full" style={{ left: pos(todayN) }} title={`today ${today}`} />
        <div className="handle pointer-events-none absolute bottom-[3px] top-0" style={{ left: pos(local) }}>
          <span className="handle-line absolute bottom-[4px] left-0 top-[18px] w-[1.5px] -translate-x-1/2" />
          <span style={{ transform: `translateX(-${Math.round(12 + progress * 76)}%)` }} className="handle-pill absolute left-0 top-0 flex items-center gap-1 whitespace-nowrap rounded-full py-[2px] pl-1 pr-2 font-mono text-[10.5px] leading-[14px]">
            <span className={cx("glass grid size-[14px] place-items-center", flipped && "is-flipped")} style={{ "--p": progress } as CSSProperties}>
              <SandGlass />
            </span>
            {local === todayN ? `today · ${fmtDay(iso)}` : fmtDay(iso)}
          </span>
          <span className="handle-knob absolute bottom-0 left-0 size-[9px] -translate-x-1/2 rounded-full" />
        </div>
        <input
          type="range"
          min={lo}
          max={hi}
          step={1}
          value={local}
          disabled={disabled}
          aria-label="As of date"
          aria-valuetext={fmtDay(iso)}
          onChange={(e) => move(Number(e.target.value))}
          className="rail-input absolute inset-0 size-full cursor-ew-resize opacity-0 disabled:cursor-not-allowed"
        />
      </div>
      <button
        type="button"
        disabled={disabled || time.isToday}
        onClick={() => time.set({ as_of: null })}
        className="h-6 shrink-0 rounded-full px-2 text-[11px] text-muted max-sm:hidden hover:bg-sunken hover:text-fg disabled:opacity-40 cursor-pointer disabled:cursor-default"
        title="Back to today (.)"
      >
        today
      </button>
    </div>
  );
}

export function KnownAtToggle({ disabled }: { disabled?: boolean }) {
  const time = useTime();
  const custom = time.knownAt && time.knownAt !== "then";
  const then = time.knownAt === "then" || custom;
  return (
    <div className={cx("flex items-center gap-1.5 text-[11px]", disabled && "opacity-45")}>
      <span className="text-faint max-xl:hidden">known_at</span>
      <div className="seg relative grid grid-cols-2 rounded-full p-0.5" role="group" aria-label="known_at">
        <span className="seg-thumb absolute inset-y-0.5 left-0.5 w-[calc(50%-2px)] rounded-full" style={{ transform: then ? "translateX(0)" : "translateX(100%)" }} />
        <button
          type="button"
          disabled={disabled}
          aria-pressed={!!then}
          title={custom ? `as known at ${time.knownAt.replace("T", " ")} UTC` : "As known at the end of the as-of day: later corrections are hidden"}
          onClick={() => time.set({ known_at: "then" })}
          className="relative z-10 whitespace-nowrap px-2.5 py-[3px] cursor-pointer"
        >
          {custom ? time.knownAt.slice(0, 10) : "then"}
        </button>
        <button
          type="button"
          disabled={disabled}
          aria-pressed={!then}
          title="As known now: every correction counts"
          onClick={() => time.set({ known_at: null })}
          className="relative z-10 px-2.5 py-[3px] cursor-pointer"
        >
          now
        </button>
      </div>
    </div>
  );
}
