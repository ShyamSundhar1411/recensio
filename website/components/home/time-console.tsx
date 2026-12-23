'use client';

import { useEffect, useRef, useState, type CSSProperties } from 'react';
import { Hourglass, LINES, MONTHS, VERSIONS, day, fmt, py, resolve, useReducedMotion, type LineKey } from './ledger-demo';

/* ------------------------------------------------------------------------------------------------
 * The hero: a console that shows one document as of a date, and a rail to drag that date along.
 * The document re-resolves on every day the handle crosses; lines that leave are struck through
 * and fold away, lines that arrive are highlighted in. known_at hides what was learned later.
 * Until someone touches it, the rail sweeps slowly back and forth on its own; the hourglass in
 * the handle turns over when the direction does.
 * ---------------------------------------------------------------------------------------------- */

const START = day('2024-12-10');
const END = day('2026-03-20');
const INITIAL = day('2025-06-01');
const EARLY = day('2025-06-15');
const LEARNED = day('2025-07-10');
const NOW = Number.POSITIVE_INFINITY;
const ORDER: LineKey[] = ['a30', 'a14', 'a21', 'b', 'c', 'd', 'd5', 'e'];
const pos = (d: number) => ((d - START) / (END - START)) * 100;

/** the first of every month on the rail */
const MONTH_TICKS = Array.from({ length: 15 }, (_, i) => Math.round(Date.UTC(2025, i, 1) / 864e5));

const SWEEP = 15000; // ms for one pass of the rail
const HOLD = 1600; // ms the sweep rests at each end
const ease = (x: number) => (x < 0.5 ? 2 * x * x : 1 - (-2 * x + 2) ** 2 / 2);

type Status = 'in force' | 'superseded' | 'not in force yet' | 'not learned yet';
function statusOf(v: (typeof VERSIONS)[number], asOf: number, knownAt: number, resolved: number | undefined): Status {
  if (v.pub > knownAt) return 'not learned yet';
  if (v.eff > asOf) return 'not in force yet';
  return v.n === resolved ? 'in force' : 'superseded';
}

/** when each line first entered the document */
const SINCE: Record<LineKey, number> = Object.fromEntries(
  ORDER.map((k) => [k, VERSIONS.find((v) => v.lines.includes(k))!.eff]),
) as Record<LineKey, number>;

export function TimeConsole() {
  const reduced = useReducedMotion();
  const [asOf, setAsOf] = useState(INITIAL);
  const [early, setEarly] = useState(false);
  const [flipped, setFlipped] = useState(false);
  const [touched, setTouched] = useState(false);
  const [inView, setInView] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const last = useRef(INITIAL);

  const knownAt = early ? EARLY : NOW;
  const v = resolve(asOf, knownAt);
  const lines = v?.lines ?? [];

  // the sand runs the way time does: turn the hourglass over when the date turns back
  const move = (d: number) => {
    if (d !== last.current) setFlipped(d < last.current);
    last.current = d;
    setAsOf(d);
  };

  useEffect(() => {
    const el = rootRef.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => setInView(e.isIntersecting), { threshold: 0.2 });
    io.observe(el);
    return () => io.disconnect();
  }, []);

  // the idle sweep, from the initial date out to the end, back to the start, and out again
  useEffect(() => {
    if (reduced || touched || !inView) return;
    const span = END - START;
    const begin = (INITIAL - START) / span;
    let raf = 0;
    let prev = performance.now();
    let t = 0;
    const tick = (now: number) => {
      if (!document.hidden) t += Math.min(64, now - prev);
      prev = now;
      // a leg runs from a to b over a share of SWEEP, then holds
      const legs: [number, number][] = [
        [begin, 1],
        [1, 0],
        [0, 1],
      ];
      let k = t % (legs.reduce((s, [a, b]) => s + Math.abs(b - a) * SWEEP + HOLD, 0) || 1);
      let x = begin;
      for (const [a, b] of legs) {
        const dur = Math.abs(b - a) * SWEEP;
        if (k < dur) {
          x = a + (b - a) * ease(k / dur);
          break;
        }
        k -= dur;
        if (k < HOLD) {
          x = b;
          break;
        }
        k -= HOLD;
      }
      move(Math.round(START + x * span));
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [reduced, touched, inView]);

  // lines that leave stay a moment, struck through, while they fold away
  const [ghosts, setGhosts] = useState<LineKey[]>([]);
  const prevLines = useRef<LineKey[]>(lines);
  const timers = useRef<number[]>([]);
  const key = lines.join();
  useEffect(() => {
    const gone = prevLines.current.filter((k) => !lines.includes(k));
    prevLines.current = lines;
    setGhosts((g) => g.filter((k) => !lines.includes(k)).concat(gone.filter((k) => !g.includes(k))));
    if (gone.length) {
      timers.current.push(window.setTimeout(() => setGhosts((g) => g.filter((k) => !gone.includes(k))), 650));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  useEffect(() => () => timers.current.forEach(clearTimeout), []);

  const shown = ORDER.filter((k) => lines.includes(k) || ghosts.includes(k));
  const progress = (asOf - START) / (END - START);
  const fixUnknown = early;

  return (
    <div ref={rootRef} className="rc-console relative overflow-hidden rounded-[20px] border">
      {/* the window's bar */}
      <div className="rc-console-bar flex items-center gap-3 border-b px-4 py-2.5 sm:px-5">
        <span className="rc-mock-mark grid size-6 shrink-0 place-items-center rounded-md">
          <Hourglass className="size-3.5" />
        </span>
        <p className="min-w-0 truncate text-[12.5px]">
          <span className="rc-mock-muted max-sm:hidden">Studio / documents / </span>
          <span className="font-medium">refund-policy</span>
        </p>
        <div className="ml-auto flex items-center gap-2 text-[11.5px]">
          <span className="rc-mock-muted max-sm:hidden">known_at</span>
          <div className="rc-seg relative grid grid-cols-2 rounded-full p-0.5" role="group" aria-label="known_at">
            <span
              className="rc-seg-thumb absolute inset-y-0.5 left-0.5 w-[calc(50%-2px)] rounded-full transition-transform duration-500"
              style={{ transform: early ? 'translateX(0)' : 'translateX(100%)' }}
            />
            <button
              type="button"
              aria-pressed={early}
              onClick={() => {
                setEarly(true);
                setTouched(true);
              }}
              className="relative z-10 whitespace-nowrap px-2.5 py-1"
            >
              15 Jun 2025
            </button>
            <button
              type="button"
              aria-pressed={!early}
              onClick={() => {
                setEarly(false);
                setTouched(true);
              }}
              className="relative z-10 px-2.5 py-1"
            >
              now
            </button>
          </div>
          <span className="rc-console-ro rounded-full px-2 py-1 max-md:hidden">read-only</span>
        </div>
      </div>

      {/* the rail */}
      <div className="rc-rail-wrap border-b px-4 pb-3 pt-4 sm:px-8">
        <div className="rc-rail relative h-[104px] select-none">
          {/* in-force spans of each version */}
          {[
            { n: 1, from: VERSIONS[0].eff, to: VERSIONS[1].eff, lane: 0, label: 'v1' },
            { n: 2, from: VERSIONS[1].eff, to: VERSIONS[3].eff, lane: 0, label: 'v2' },
            { n: 4, from: VERSIONS[3].eff, to: END, lane: 0, label: 'v4 scheduled' },
            { n: 3, from: VERSIONS[2].eff, to: VERSIONS[3].eff, lane: 1, label: 'v3 fix, learned 10 Jul' },
          ].map((b) => (
            <span
              key={b.n}
              className={`rc-span absolute flex h-[17px] items-center overflow-hidden whitespace-nowrap rounded-[5px] px-1.5 text-[10px] ${v?.n === b.n ? 'is-on' : ''} ${b.n === 4 ? 'is-sched' : ''} ${b.n === 3 ? 'is-fix' : ''} ${b.n === 3 && fixUnknown ? 'is-ghost' : ''}`}
              style={{ left: `${pos(b.from)}%`, width: `${pos(b.to) - pos(b.from)}%`, top: b.lane === 0 ? 32 : 54 }}
            >
              {b.label}
            </span>
          ))}
          <span className="rc-learned absolute top-[58.5px] size-2 -translate-x-1/2 rotate-45" style={{ left: `${pos(LEARNED)}%` }} />
          {/* the ruler */}
          <span className="rc-ruler-base absolute inset-x-0 bottom-[24px] h-px" />
          <span className="rc-ruler-past absolute bottom-[24px] left-0 h-[2px] origin-left" style={{ width: '100%', transform: `scaleX(${progress})` }} />
          {MONTH_TICKS.map((d) => {
            const m = new Date(d * 864e5).getUTCMonth();
            const major = m % 3 === 0;
            return (
              <span key={d} className="absolute bottom-[24px]" style={{ left: `${pos(d)}%` }}>
                <span className={`rc-ruler-tick absolute bottom-0 w-px ${major ? 'h-[9px]' : 'h-[5px]'}`} />
                {major ? (
                  <span className={`rc-mock-muted absolute top-[6px] -translate-x-1/2 whitespace-nowrap font-mono text-[10px] ${m === 3 || m === 9 ? 'max-sm:hidden' : ''}`}>
                    {MONTHS[m]} {String(new Date(d * 864e5).getUTCFullYear()).slice(2)}
                  </span>
                ) : null}
              </span>
            );
          })}
          {/* the handle */}
          <div className="rc-handle pointer-events-none absolute bottom-[16px] top-0" style={{ left: `${pos(asOf)}%` }}>
            <span className="rc-handle-line absolute bottom-0 left-0 top-[22px] w-[1.5px] -translate-x-1/2" />
            <span className="rc-handle-pill absolute left-0 top-0 flex -translate-x-1/2 items-center gap-1.5 whitespace-nowrap rounded-full py-[3px] pl-1.5 pr-2.5 font-mono text-[10.5px]">
              <span className={`rc-glass grid size-4 place-items-center ${flipped ? 'is-flipped' : ''}`} style={{ '--p': progress } as CSSProperties}>
                <SandGlass />
              </span>
              {fmt(asOf)}
            </span>
            <span className="rc-handle-knob absolute bottom-[-5px] left-0 size-[11px] -translate-x-1/2 rounded-full" />
          </div>
          <input
            type="range"
            min={START}
            max={END}
            step={1}
            value={asOf}
            aria-label="As-of date"
            aria-valuetext={fmt(asOf)}
            onPointerDown={() => setTouched(true)}
            onKeyDown={() => setTouched(true)}
            onChange={(e) => {
              setTouched(true);
              move(Number(e.target.value));
            }}
            className="rc-rail-input absolute inset-0 size-full cursor-ew-resize opacity-0"
          />
        </div>
        <p className="rc-mock-muted mt-1 flex items-center gap-2 text-[11.5px]">
          <svg viewBox="0 0 16 16" className="size-3.5 shrink-0" aria-hidden>
            <path d="M5 4.5 1.5 8 5 11.5M11 4.5 14.5 8 11 11.5M2 8h12" fill="none" stroke="currentColor" strokeWidth="1.3" strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          {touched ? 'Drag the date, or use the arrow keys.' : 'Drag the date to re-resolve the document.'}
        </p>
      </div>
      <div className="grid lg:grid-cols-12">
        {/* the document, as of the date */}
        <div className="min-w-0 px-4 pb-6 pt-5 sm:px-8 sm:pt-7 lg:col-span-8 lg:border-r">
          <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <h3 className="rc-serif text-[26px] leading-tight sm:text-[30px]">Refund policy</h3>
            <p className="rc-mock-muted font-mono text-[11px]">
              {v ? (
                <>
                  v{v.n} · in force since {fmt(v.eff)}
                </>
              ) : (
                'no version in force'
              )}
            </p>
          </div>
          <div className="rc-doc mt-5 min-h-[188px]" aria-live="polite">
            {shown.length === 0 ? (
              <p className="rc-mock-muted rc-doc-empty text-[14.5px] italic">
                Nothing was in force on {fmt(asOf)}. Recensio says so rather than guessing.
              </p>
            ) : null}
            {shown.map((k) => {
              const out = !lines.includes(k);
              return (
                <div key={k} className={`rc-dl ${out ? 'is-out' : 'is-in'}`}>
                  <div className="rc-dl-inner">
                    <div className="flex items-baseline gap-3 py-[7px]">
                      <span className={`rc-vtag shrink-0 rounded px-1.5 font-mono text-[10.5px] leading-[18px] ${LINES[k].v === 3 ? 'is-fix' : ''}`}>
                        v{LINES[k].v}
                      </span>
                      <span className="rc-dl-text relative min-w-0 flex-1 text-[15px] leading-[1.55] sm:text-[16px]">{LINES[k].text}</span>
                      <span className="rc-mock-muted shrink-0 font-mono text-[10.5px] max-md:hidden">since {fmt(SINCE[k])}</span>
                    </div>
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* how it was resolved */}
        <aside className="rc-console-side min-w-0 border-t px-4 py-5 sm:px-8 lg:col-span-4 lg:border-t-0 lg:px-6 lg:py-7">
          <p className="rc-mock-muted text-[11px] uppercase tracking-[0.08em]">as_of</p>
          <p className="rc-serif mt-1 text-[34px] leading-none tabular-nums sm:text-[40px]">{fmt(asOf)}</p>
          <p className="rc-mock-muted mt-2 text-[12px]">
            known_at <span className="text-fd-foreground">{early ? fmt(EARLY) : 'now'}</span>
          </p>
          <ol className="mt-5 space-y-1.5">
            {VERSIONS.map((ver) => {
              const st = statusOf(ver, asOf, knownAt, v?.n);
              return (
                <li key={ver.n} className={`rc-vrow flex items-center gap-2.5 rounded-lg px-2 py-1.5 text-[12.5px] ${st === 'in force' ? 'is-on' : ''} ${st === 'not learned yet' ? 'is-ghost' : ''}`}>
                  <span className="rc-vdot size-2 shrink-0 rounded-full" />
                  <span className="font-mono text-[11.5px]">v{ver.n}</span>
                  <span className="rc-mock-muted truncate">{ver.note}</span>
                  <span className="rc-vstat ml-auto shrink-0 text-[11px]">{st}</span>
                </li>
              );
            })}
          </ol>
          <div className="rc-console-code mt-5 rounded-lg px-3 py-2.5 font-mono text-[11px] leading-[1.65]">
            <span className="rc-c-kw">await</span> ledger.<span className="rc-c-fn">resolve</span>(
            <br />
            &nbsp;&nbsp;<span className="rc-c-str">&quot;refund-policy&quot;</span>,
            <br />
            &nbsp;&nbsp;as_of=<span className="rc-c-fn">date</span>(<span className="rc-c-num">{py(asOf)}</span>),
            <br />
            &nbsp;&nbsp;known_at=
            {early ? (
              <>
                <span className="rc-c-fn">datetime</span>(<span className="rc-c-num">{py(EARLY)}</span>)
              </>
            ) : (
              <span className="rc-c-num">None</span>
            )}
            ,<br />)
          </div>
        </aside>
      </div>

    </div>
  );
}

/** the brand mark as a sand glass: the top drains and the bottom fills with --p */
function SandGlass() {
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
