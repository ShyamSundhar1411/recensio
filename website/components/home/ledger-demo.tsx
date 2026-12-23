'use client';

import { useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from 'react';
import { Sky } from './sky';

/* ------------------------------------------------------------------------------------------------
 * The example: one refund policy, four versions.
 *   v1  in force 1 Jan 2025
 *   v2  a revision, in force 1 May 2025
 *   v3  a fix to v2, also in force 1 May 2025 but only learned on 10 Jul 2025 (a backdated fix)
 *   v4  scheduled: published in November, in force 1 Jan 2026
 * Resolution follows the docs: the visible version with the greatest effective date on or before
 * as_of wins, ties go to the latest published, and known_at hides what was published after it.
 * ---------------------------------------------------------------------------------------------- */

export const day = (s: string) => Math.round(Date.parse(`${s}T00:00:00Z`) / 864e5);
const RANGE: [number, number] = [day('2024-12-01'), day('2026-04-01')];
const pct = (d: number) => ((Math.min(Math.max(d, RANGE[0]), RANGE[1]) - RANGE[0]) / (RANGE[1] - RANGE[0])) * 100;
export const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const toDate = (d: number) => new Date(d * 864e5);
export const fmt = (d: number) => {
  const x = toDate(d);
  return `${x.getUTCDate()} ${MONTHS[x.getUTCMonth()]} ${x.getUTCFullYear()}`;
};
export const py = (d: number) => {
  const x = toDate(d);
  return `${x.getUTCFullYear()}, ${x.getUTCMonth() + 1}, ${x.getUTCDate()}`;
};

export type LineKey = 'a30' | 'a14' | 'a21' | 'b' | 'c' | 'd' | 'd5' | 'e';
export const LINES: Record<LineKey, { text: string; v: number }> = {
  a30: { text: 'Refunds are accepted within 30 days of purchase.', v: 1 },
  a14: { text: 'Refunds are accepted within 14 days of purchase.', v: 2 },
  a21: { text: 'Refunds are accepted within 21 days of purchase.', v: 3 },
  b: { text: 'Items must be unused and in their original packaging.', v: 1 },
  c: { text: 'Sale items are final.', v: 2 },
  d: { text: 'Refunds go back to the original payment method.', v: 1 },
  d5: { text: 'Refunds reach the original payment method in 5 business days.', v: 4 },
  e: { text: 'Digital goods: 7 days, if not downloaded.', v: 4 },
};

export const VERSIONS = [
  { n: 1, eff: day('2025-01-01'), pub: day('2024-12-20'), lines: ['a30', 'b', 'd'] as LineKey[], note: 'first version' },
  { n: 2, eff: day('2025-05-01'), pub: day('2025-04-22'), lines: ['a14', 'b', 'c', 'd'] as LineKey[], note: 'revision' },
  { n: 3, eff: day('2025-05-01'), pub: day('2025-07-10'), lines: ['a21', 'b', 'c', 'd'] as LineKey[], note: 'fix to v2' },
  { n: 4, eff: day('2026-01-01'), pub: day('2025-11-03'), lines: ['a21', 'b', 'c', 'd5', 'e'] as LineKey[], note: 'scheduled' },
];

const NOW = Number.POSITIVE_INFINITY;
const AS_OF = day('2025-06-01');
const EARLY = day('2025-06-15');
const LEARNED = day('2025-07-10');

export function resolve(asOf: number, knownAt: number) {
  let best: (typeof VERSIONS)[number] | null = null;
  for (const v of VERSIONS) {
    if (v.pub > knownAt || v.eff > asOf) continue;
    if (!best || v.eff > best.eff || (v.eff === best.eff && v.pub > best.pub)) best = v;
  }
  return best;
}

/** change sets, in arrival order: only what each version changed */
const OPS: { id: string; v: number; op: '+' | '-'; key: LineKey }[] = [
  { id: '1a', v: 1, op: '+', key: 'a30' },
  { id: '1b', v: 1, op: '+', key: 'b' },
  { id: '1d', v: 1, op: '+', key: 'd' },
  { id: '2a-', v: 2, op: '-', key: 'a30' },
  { id: '2a', v: 2, op: '+', key: 'a14' },
  { id: '2c', v: 2, op: '+', key: 'c' },
  { id: '3a-', v: 3, op: '-', key: 'a14' },
  { id: '3a', v: 3, op: '+', key: 'a21' },
  { id: '4d-', v: 4, op: '-', key: 'd' },
  { id: '4d', v: 4, op: '+', key: 'd5' },
  { id: '4e', v: 4, op: '+', key: 'e' },
];
const ARRIVE = [250, 1650, 3050, 4450]; // ms into the tab at which each version arrives
const opTime = (i: number) => {
  const op = OPS[i];
  const first = OPS.findIndex((o) => o.v === op.v);
  return ARRIVE[op.v - 1] + (i - first) * 220;
};

export const TABS = [
  {
    title: 'Keep every version',
    body: 'Each revision stores only the segments it added, removed or moved. A re-wrapped copy stores nothing.',
  },
  {
    title: 'Ask as of any date',
    body: 'Pick a date and the ledger resolves the version in force on it, scheduled versions included.',
  },
  {
    title: 'Corrections learned later',
    body: 'Add known_at to ask what was believed at the time. A backdated fix changes the answer only once it was learned.',
  },
  {
    title: 'One snapshot for the agent',
    body: 'No mix of old and new text to untangle: one consistent set, each passage tagged with its version.',
  },
];

const DURATION = 6400;
const easeInOut = (x: number) => (x < 0.5 ? 4 * x * x * x : 1 - (-2 * x + 2) ** 3 / 2);

type Row = { key: string; v: number; text: string; note?: string; op?: '+' | '-'; gone?: boolean; flash?: boolean; muted?: boolean };

function scene(tab: number, t: number) {
  let asOf = AS_OF;
  let knownAt = NOW;
  let arrived = 4;
  let stored = 8;
  let slider = true;
  let rows: Row[] = [];
  let title = '';
  let meta = '';
  let phase = 0;

  if (tab === 0) {
    slider = false;
    arrived = ARRIVE.filter((a) => a <= t).length;
    const shown = OPS.map((o, i) => ({ o, at: opTime(i) })).filter((x) => x.at <= t);
    stored = shown.filter((x) => x.o.op === '+').length;
    rows = shown
      .reverse()
      .slice(0, 6)
      .map(({ o }) => ({
        key: o.id,
        v: o.v,
        op: o.op,
        text: LINES[o.key].text,
        note: o.op === '-' ? 'closed' : undefined,
      }));
    title = 'Change sets';
    meta = 'unchanged segments are not stored again';
  } else if (tab === 1) {
    const k = easeInOut(Math.min(1, Math.max(0, (t - 300) / 5200)));
    asOf = Math.round(day('2025-01-12') + k * (day('2026-02-20') - day('2025-01-12')));
  } else if (tab === 2) {
    knownAt = Math.floor(t / 1500) % 2 === 0 ? EARLY : NOW;
  } else {
    phase = t < 1300 ? 0 : t < 2500 ? 1 : 2;
  }

  const v = resolve(asOf, knownAt);
  if (tab === 1 || tab === 2) {
    rows = (v?.lines ?? []).map((key) => ({ key, v: LINES[key].v, text: LINES[key].text, flash: true }));
    title = `Resolved as of ${fmt(asOf)}`;
    meta = v ? `v${v.n} · known_at ${knownAt === NOW ? 'now' : fmt(knownAt)}` : '';
  }
  if (tab === 3) {
    if (phase < 2) {
      rows = [
        { key: 'a30', v: 1, text: LINES.a30.text, note: 'superseded', gone: phase === 1 },
        { key: 'a21', v: 3, text: LINES.a21.text },
        { key: 'e', v: 4, text: LINES.e.text, note: 'not in force yet', gone: phase === 1 },
        { key: 'a14', v: 2, text: LINES.a14.text, note: 'corrected', gone: phase === 1 },
        { key: 'b', v: 1, text: LINES.b.text },
      ].map((r) => ({ ...r, muted: phase === 0 }));
      title = 'A plain index returns';
      meta = 'three versions, mixed';
    } else {
      rows = (['a21', 'b', 'c', 'd'] as LineKey[]).map((key) => ({ key, v: LINES[key].v, text: LINES[key].text }));
      title = `Context for the agent · as of ${fmt(AS_OF)}`;
      meta = 'one snapshot, v3';
    }
  }
  return { asOf, knownAt, arrived, stored, slider, rows, title, meta, v, phase };
}

/* ---------------------------------------------------------------------------------------------- */

export function useReducedMotion() {
  const [reduced, setReduced] = useState(false);
  useEffect(() => {
    const mq = window.matchMedia('(prefers-reduced-motion: reduce)');
    setReduced(mq.matches);
    const on = () => setReduced(mq.matches);
    mq.addEventListener('change', on);
    return () => mq.removeEventListener('change', on);
  }, []);
  return reduced;
}

/** a number that counts toward its target */
function Tick({ value, run }: { value: number; run: boolean }) {
  const [shown, setShown] = useState(0);
  const from = useRef(0);
  useEffect(() => {
    if (!run) return;
    const start = performance.now();
    const a = from.current;
    let raf = requestAnimationFrame(function step(now) {
      const k = Math.min(1, (now - start) / 600);
      const x = Math.round(a + (value - a) * (1 - (1 - k) ** 3));
      setShown(x);
      from.current = x;
      if (k < 1) raf = requestAnimationFrame(step);
    });
    return () => cancelAnimationFrame(raf);
  }, [value, run]);
  return <>{shown}</>;
}

export function Hourglass({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 100 100" className={className} aria-hidden>
      <g fill="currentColor">
        <rect x="8" y="4" width="84" height="9" rx="4.5" />
        <rect x="19" y="17" width="62" height="9" rx="4.5" />
        <rect x="31" y="30" width="38" height="9" rx="4.5" />
        <circle cx="50" cy="49" r="7" />
        <rect x="31" y="59" width="38" height="9" rx="4.5" />
        <rect x="19" y="72" width="62" height="9" rx="4.5" />
        <rect x="8" y="85" width="84" height="9" rx="4.5" />
      </g>
    </svg>
  );
}

const NAV: { label: string; icon: ReactNode }[] = [
  {
    label: 'Documents',
    icon: <path d="M4 2.5h5l3 3v8H4z M9 2.5v3h3" />,
  },
  {
    label: 'Timeline',
    icon: <path d="M2 8h12 M4.5 5.5v5 M8 4v8 M11.5 6v4" />,
  },
  {
    label: 'Playground',
    icon: <path d="M5 4.5 2 8l3 3.5 M11 4.5 14 8l-3 3.5 M9 3.5 7 12.5" />,
  },
  {
    label: 'Graph',
    icon: <path d="M4 4.5a1.5 1.5 0 1 0 0 .01 M12 4a1.5 1.5 0 1 0 0 .01 M8 12a1.5 1.5 0 1 0 0 .01 M5 5.5l2.3 5 M11 5l-2.3 5.5 M5.5 4.3h5" />,
  },
];

function Sidebar() {
  return (
    <aside className="rc-mock-side hidden w-[188px] shrink-0 flex-col border-r px-3 py-4 md:flex">
      <div className="flex items-center gap-2 px-1.5 text-[13px] font-medium">
        <span className="rc-mock-mark grid size-6 place-items-center rounded-md">
          <Hourglass className="size-3.5" />
        </span>
        Policies
        <svg viewBox="0 0 16 16" className="ml-auto size-3 opacity-50" aria-hidden>
          <path d="M5 6l3-3 3 3M5 10l3 3 3-3" fill="none" stroke="currentColor" strokeWidth="1.4" />
        </svg>
      </div>
      <div className="rc-mock-search mt-3 flex items-center gap-2 rounded-md px-2 py-1.5 text-[12px]">
        <svg viewBox="0 0 16 16" className="size-3" aria-hidden>
          <circle cx="7" cy="7" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.4" />
          <path d="M10.5 10.5 14 14" stroke="currentColor" strokeWidth="1.4" />
        </svg>
        Search
        <span className="ml-auto rounded border px-1 font-mono text-[10px] opacity-70">⌘K</span>
      </div>
      <p className="rc-mock-group mt-5 px-1.5 text-[11px]">Ledger</p>
      <ul className="mt-1.5 space-y-0.5 text-[12.5px]">
        {NAV.map((item, i) => (
          <li key={item.label}>
            {i === 2 ? <p className="rc-mock-group mb-1.5 mt-4 px-1.5 text-[11px]">Explore</p> : null}
            <span className={`rc-mock-nav flex items-center gap-2 rounded-md px-1.5 py-1.5 ${i === 0 ? 'is-active' : ''}`}>
              <svg viewBox="0 0 16 16" className="size-3.5 shrink-0" aria-hidden>
                <g fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round">
                  {item.icon}
                </g>
              </svg>
              {item.label}
            </span>
          </li>
        ))}
      </ul>
      <div className="rc-mock-group mt-auto flex items-center gap-1.5 px-1.5 text-[11px]">
        <span className="rc-dot-live size-1.5 rounded-full" />
        MCP · read-only
      </div>
    </aside>
  );
}

const TICKS = ['2025-01-01', '2025-04-01', '2025-07-01', '2025-10-01', '2026-01-01'].map(day);

function Timeline({ s, tab }: { s: ReturnType<typeof scene>; tab: number }) {
  const resolvedN = tab === 0 ? s.arrived : tab === 3 ? 3 : s.v?.n;
  const fixHidden = tab === 2 && s.knownAt !== NOW;
  const bar = (n: number, from: number, to: number, lane: 0 | 1, label: ReactNode, extra = '') => {
    const shown = tab !== 0 || s.arrived >= n;
    return (
      <div
        className={`rc-bar absolute h-[26px] ${extra} ${resolvedN === n ? 'is-on' : ''} ${shown ? '' : 'is-hidden'} ${n === 3 && fixHidden ? 'is-unknown' : ''}`}
        style={{ left: `${pct(from)}%`, width: `${pct(to) - pct(from)}%`, top: lane === 0 ? 30 : 66 }}
      >
        <span className="truncate">{label}</span>
      </div>
    );
  };
  return (
    <div className="rc-mock-card rounded-xl border px-3 pb-2.5 pt-3 sm:px-4">
      <div className="flex items-center justify-between text-[12px]">
        <span className="font-medium">Timeline</span>
        <span className="rc-mock-muted flex items-center gap-3 text-[11px]">
          <span className="flex items-center gap-1.5">
            <span className="rc-legend-valid h-2 w-3 rounded-sm" /> in force
          </span>
          <span className="flex items-center gap-1.5">
            <span className="rc-legend-learned size-2 rotate-45" /> learned
          </span>
        </span>
      </div>
      <div className="relative mt-1 h-[124px]">
        {/* lanes */}
        <span className="rc-mock-muted absolute left-0 top-[14px] text-[10px]">versions</span>
        <span className="rc-mock-muted absolute left-0 top-[58px] text-[10px]">corrections</span>
        {TICKS.map((d) => (
          <span key={d} className="rc-tick absolute bottom-[18px] top-[26px] w-px" style={{ left: `${pct(d)}%` }} />
        ))}
        {TICKS.map((d) => {
          const x = toDate(d);
          return (
            <span
              key={`l${d}`}
              className="rc-mock-muted absolute bottom-0 -translate-x-1/2 whitespace-nowrap text-[10px]"
              style={{ left: `${pct(d)}%` }}
            >
              {MONTHS[x.getUTCMonth()]} {String(x.getUTCFullYear()).slice(2)}
            </span>
          );
        })}
        {bar(1, VERSIONS[0].eff, VERSIONS[1].eff, 0, 'v1')}
        {bar(
          2,
          VERSIONS[1].eff,
          VERSIONS[3].eff,
          0,
          <>
            v2<span className="max-sm:hidden"> · revision</span>
          </>,
        )}
        {bar(
          4,
          VERSIONS[3].eff,
          RANGE[1],
          0,
          <>
            v4<span className="max-sm:hidden"> · scheduled</span>
          </>,
          'is-scheduled',
        )}
        {bar(
          3,
          VERSIONS[2].eff,
          VERSIONS[3].eff,
          1,
          <>
            v3<span className="max-sm:hidden"> · fix to v2</span>
          </>,
          'is-fix',
        )}
        {/* when the fix was learned */}
        <span
          className={`rc-learned absolute top-[75px] size-[9px] -translate-x-1/2 rotate-45 ${tab === 0 && s.arrived < 3 ? 'opacity-0' : ''}`}
          style={{ left: `${pct(LEARNED)}%` }}
        />
        {/* known_at, while it is in the past */}
        <span
          className={`rc-knownat absolute bottom-[18px] top-[26px] w-0 border-l border-dashed transition-opacity duration-300 ${tab === 2 && s.knownAt !== NOW ? 'opacity-100' : 'opacity-0'}`}
          style={{ left: `${pct(EARLY)}%` }}
        />
        {/* the as-of slider */}
        <div
          className={`rc-slider absolute bottom-[18px] top-0 transition-opacity duration-300 ${s.slider ? 'opacity-100' : 'opacity-0'}`}
          style={{ left: `${pct(s.asOf)}%` }}
        >
          <span className="rc-slider-line absolute bottom-0 top-[18px] left-0 w-[1.5px] -translate-x-1/2" />
          <span className="rc-slider-handle absolute left-0 top-0 flex -translate-x-1/2 items-center gap-1 whitespace-nowrap rounded-full px-2 py-[3px] font-mono text-[10px]">
            <Hourglass className="size-2.5" />
            {fmt(s.asOf)}
          </span>
        </div>
      </div>
    </div>
  );
}

function Rows({ rows, tab }: { rows: Row[]; tab: number }) {
  // the first render of a tab does not flash; later changes do
  const seen = useRef<Set<string>>(new Set());
  const tabRef = useRef(tab);
  if (tabRef.current !== tab) {
    tabRef.current = tab;
    seen.current = new Set();
  }
  const first = seen.current.size === 0;
  const flashing = new Set<string>();
  for (const r of rows) {
    if (!seen.current.has(r.key) && !first && r.flash) flashing.add(r.key);
  }
  useEffect(() => {
    for (const r of rows) seen.current.add(r.key);
  });
  let i = 0;
  return (
    <div className="rc-rows relative overflow-hidden">
      {rows.map((r) => {
        const index = r.gone ? rows.indexOf(r) : i++;
        return (
          <div
            key={r.key}
            className={`rc-row absolute inset-x-0 flex items-center gap-2.5 px-3 sm:px-4 ${r.gone ? 'is-gone' : ''} ${
              r.muted ? 'is-muted' : ''
            } ${flashing.has(r.key) ? 'is-flash' : ''} ${tab === 0 ? 'is-enter' : ''}`}
            style={{ '--i': index } as CSSProperties}
          >
            <span className={`rc-vtag shrink-0 rounded px-1.5 font-mono text-[10.5px] leading-[18px] ${r.v === 3 ? 'is-fix' : ''}`}>v{r.v}</span>
            {r.op ? <span className={`rc-op w-2 shrink-0 font-mono text-[12px] ${r.op === '-' ? 'is-del' : ''}`}>{r.op === '-' ? '−' : '+'}</span> : null}
            <span className={`rc-row-text text-[12.5px] ${r.op === '-' ? 'rc-del' : ''}`}>{r.text}</span>
            {r.note ? <span className="rc-note shrink-0 rounded-full px-1.5 text-[10.5px] leading-[17px] max-sm:hidden">{r.note}</span> : null}
          </div>
        );
      })}
    </div>
  );
}

function CodeCard({ s, tab }: { s: ReturnType<typeof scene>; tab: number }) {
  const asOf = tab === 1 ? s.asOf : AS_OF;
  const known = tab === 2 && s.knownAt !== NOW;
  const v = resolve(asOf, known ? EARLY : NOW);
  const line = v?.lines.find((k) => k.startsWith('a'));
  return (
    <div className="rc-code-card w-full rounded-xl p-4 font-mono text-[11.5px] leading-[1.7] sm:w-[372px] sm:text-[12px]">
      <div className="mb-2.5 flex items-center justify-between text-[11px]">
        <span className="rc-c-dim">search.py</span>
        <span className="flex items-center gap-1.5 rc-c-dim">
          <span className="rc-pulse relative size-1.5 rounded-full" />
          Resolved
        </span>
      </div>
      <div className="whitespace-pre">
        <span className="rc-c-kw">hits</span> = <span className="rc-c-kw">await</span> ledger.<span className="rc-c-fn">search</span>(
        {'\n    '}
        <span className="rc-c-str">&quot;refund window&quot;</span>,{'\n    '}
        as_of=<span className="rc-c-fn">date</span>(<span className="rc-c-num">{py(asOf)}</span>),{'\n    '}
        {known ? (
          <>
            known_at=<span className="rc-c-fn">datetime</span>(<span className="rc-c-num">{py(EARLY)}</span>),
          </>
        ) : (
          <>
            known_at=<span className="rc-c-num">None</span>,<span className="rc-c-dim">  # now</span>
          </>
        )}
        {'\n'})
      </div>
      <div className="rc-c-rule my-3 h-px" />
      <div className="flex items-baseline gap-2 text-[11px]">
        <span className="rc-c-num">→ v{v?.n}</span>
        <span className="rc-c-dim truncate">
          in force {v ? fmt(v.eff) : ''} · {v?.note}
        </span>
      </div>
      <div className="rc-c-text mt-1 font-sans sm:truncate text-[12.5px]">{line ? LINES[line].text : ''}</div>
    </div>
  );
}

export function LedgerDemo() {
  const reduced = useReducedMotion();
  const [tab, setTab] = useState(0);
  const [t, setT] = useState(DURATION);
  const [inView, setInView] = useState(false);
  const [counted, setCounted] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const progress = useRef<(HTMLSpanElement | null)[]>([]);
  const clock = useRef({ tab: 0, t: 0, last: 0 });

  useEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => {
      setInView(e.isIntersecting);
      if (e.isIntersecting) setCounted(true);
    }, { threshold: 0.25 });
    io.observe(el);
    return () => io.disconnect();
  }, []);

  // reduced motion: every tab shows its end state and nothing advances on its own
  useLayoutEffect(() => {
    if (reduced) {
      setT(DURATION);
      progress.current.forEach((p, i) => p && (p.style.transform = `scaleX(${i === tab ? 1 : 0})`));
    }
  }, [reduced, tab]);

  useEffect(() => {
    if (reduced || !inView) return;
    let raf = 0;
    let prev = performance.now();
    const c = clock.current;
    const frame = (now: number) => {
      const dt = Math.min(64, now - prev);
      prev = now;
      if (!document.hidden) c.t += dt;
      if (c.t >= DURATION) {
        c.t = 0;
        c.tab = (c.tab + 1) % TABS.length;
        setTab(c.tab);
      }
      progress.current.forEach((p, i) => p && (p.style.transform = `scaleX(${i === c.tab ? c.t / DURATION : 0})`));
      if (now - c.last > 33) {
        c.last = now;
        setT(c.t);
      }
      raf = requestAnimationFrame(frame);
    };
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
  }, [reduced, inView]);

  const select = (i: number) => {
    clock.current.tab = i;
    clock.current.t = 0;
    setTab(i);
    setT(reduced ? DURATION : 0);
  };

  const s = useMemo(() => scene(tab, t), [tab, t]);

  return (
    <div ref={rootRef}>
      <div className="relative">
        <div
          className="rc-panel relative overflow-hidden rounded-[22px] px-3 pt-3 sm:px-8 sm:pt-9 lg:px-10"
          role="img"
          aria-label="A mock of a document's version timeline: an as-of date moves along it and the resolved text changes as it crosses versions."
        >
          <div className="rc-mock relative flex overflow-hidden rounded-t-xl border border-b-0" aria-hidden>
            <Sidebar />
            <div className="min-w-0 flex-1 p-3 sm:p-5">
              <div className="flex flex-wrap items-end justify-between gap-3">
                <div>
                  <p className="rc-mock-muted text-[11px]">Documents / refund-policy</p>
                  <p className="mt-0.5 text-[16px] font-medium tracking-tight sm:text-[17px]">Refund policy</p>
                </div>
                <div className="flex items-center gap-2 text-[11px]">
                  <span className="rc-mock-muted max-sm:hidden">known_at</span>
                  <span className="rc-seg relative grid grid-cols-2 rounded-full p-0.5">
                    <span
                      className="rc-seg-thumb absolute inset-y-0.5 left-0.5 w-[calc(50%-2px)] rounded-full transition-transform duration-500"
                      style={{ transform: tab === 2 && s.knownAt !== NOW ? 'translateX(0)' : 'translateX(100%)' }}
                    />
                    <span className="relative z-10 px-2.5 py-1 text-center">15 Jun 2025</span>
                    <span className="relative z-10 px-2.5 py-1 text-center">now</span>
                  </span>
                  <span className="rc-mock-btn rounded-full px-3 py-1.5 font-medium max-md:hidden">Attest</span>
                </div>
              </div>
              <div className="mt-4 grid grid-cols-3 gap-2 sm:gap-3">
                <div className="rc-mock-card rounded-xl border px-3 py-2.5 sm:px-4">
                  <p className="rc-mock-muted text-[10.5px] sm:text-[11px]">Versions</p>
                  <p className="mt-0.5 text-[19px] tabular-nums tracking-tight sm:text-[22px]">
                    <Tick value={s.arrived} run={counted} />
                  </p>
                </div>
                <div className="rc-mock-card rounded-xl border px-3 py-2.5 sm:px-4">
                  <p className="rc-mock-muted truncate text-[10.5px] sm:text-[11px]">
                    <span className="sm:hidden">Stored</span>
                    <span className="max-sm:hidden">Segments stored</span>
                  </p>
                  <p className="mt-0.5 text-[19px] tabular-nums tracking-tight sm:text-[22px]">
                    <Tick value={s.stored} run={counted} />
                  </p>
                </div>
                <div className="rc-mock-card rounded-xl border px-3 py-2.5 sm:px-4">
                  <p className="rc-mock-muted truncate text-[10.5px] sm:text-[11px]">Resolved</p>
                  <p className="mt-0.5 flex items-baseline gap-2 text-[19px] tracking-tight sm:text-[22px]">
                    v{tab === 0 ? s.arrived || 1 : tab === 3 ? 3 : s.v?.n}
                    <span className="rc-mock-muted truncate text-[11px] tracking-normal max-sm:hidden">
                      {tab === 0 ? 'latest' : `as of ${fmt(s.asOf)}`}
                    </span>
                  </p>
                </div>
              </div>
              <div className="mt-3">
                <Timeline s={s} tab={tab} />
              </div>
              <div className="rc-mock-card mt-3 rounded-xl border pb-24 sm:pb-28">
                <div className="flex h-10 items-center justify-between gap-3 border-b px-3 text-[12px] sm:px-4">
                  <span className="truncate font-medium">{s.title}</span>
                  <span className="rc-mock-muted flex shrink-0 items-center gap-1.5 text-[11px] max-sm:hidden">
                    {tab === 0 ? <span className="rc-dot-live size-1.5 rounded-full" /> : null}
                    {s.meta}
                  </span>
                </div>
                <div key={tab} className="rc-fade-in">
                  <Rows rows={s.rows} tab={tab} />
                </div>
              </div>
            </div>
          </div>
          <div className="pointer-events-none absolute inset-x-0 bottom-0 h-[34%]">
            <Sky variant="panel" className="size-full" seed={3} />
          </div>
        </div>
        <div className="relative z-10 -mt-24 px-3 sm:absolute sm:-bottom-7 sm:right-4 sm:mt-0 sm:px-0 lg:-right-6" aria-hidden>
          <CodeCard s={s} tab={tab} />
        </div>
      </div>

      <div className="mt-10 grid gap-x-6 gap-y-7 sm:mt-14 sm:grid-cols-2 lg:grid-cols-4" role="tablist" aria-label="What the ledger does">
        {TABS.map((item, i) => (
          <button
            key={item.title}
            type="button"
            role="tab"
            aria-selected={tab === i}
            onClick={() => select(i)}
            className={`rc-tab group relative pt-5 text-left ${tab === i ? 'is-active' : ''}`}
          >
            <span className="rc-tab-rule absolute inset-x-0 top-0 h-px" />
            <span
              ref={(el) => {
                progress.current[i] = el;
              }}
              className="rc-tab-fill absolute inset-x-0 top-0 h-[2px] origin-left"
              style={{ transform: 'scaleX(0)' }}
            />
            <span className="rc-tab-title block text-[17px] tracking-tight">{item.title}</span>
            <span className="rc-tab-body mt-2 block text-[14.5px] leading-relaxed">{item.body}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
