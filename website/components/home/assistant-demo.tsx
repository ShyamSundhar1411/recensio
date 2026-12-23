'use client';

import { useEffect, useRef, useState } from 'react';
import { useReducedMotion } from './ledger-demo';

/* ------------------------------------------------------------------------------------------------
 * § MCP: an assistant conversation, played once when it scrolls into view. The question, the
 * search tool call with its as_of, the JSON the server returns, then the answer citing the version.
 * The server render is the finished conversation, so it reads without JavaScript; under reduced
 * motion it stays that way. Every step keeps its space, so nothing below it moves while it plays.
 * The data is the console's policy above: on 10 Aug 2025 v3 (21 days, a fix learned 10 Jul) applies.
 * ---------------------------------------------------------------------------------------------- */

const QUESTION = 'What was the refund window on 10 Aug 2025?';
const ANSWER = '21 days from purchase. On that date the refund policy was v3, a correction to v2 recorded on 10 July 2025, in force from 1 May 2025 until v4 took over on 1 January 2026.';

const RESULT: [string, string, string][] = [
  // [indent + key, value, kind]
  ['"query"', '"refund window"', 'str'],
  ['"as_of"', '"2025-08-10"', 'str'],
  ['"hits"', '[{', 'punct'],
  ['  "text"', '"Refunds are accepted within 21 days of purchase."', 'str'],
  ['  "document_key"', '"refund-policy"', 'str'],
  ['  "version_number"', '3', 'num'],
  ['  "valid_from"', '"2025-05-01"', 'str'],
  ['  "valid_to"', '"2026-01-01"', 'str'],
  ['  "why"', '["lexical", "dense"]', 'str'],
];

/** steps: 0 nothing, 1 question, 2 tool call running, 3 result, 4 answer, 5 citation */
const FINAL = 5;
const TIMES = [250, 1250, 2300, 3100, 4900];

export function AssistantDemo() {
  const reduced = useReducedMotion();
  const [step, setStep] = useState(FINAL);
  const [played, setPlayed] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const timers = useRef<number[]>([]);

  const play = () => {
    timers.current.forEach(clearTimeout);
    setStep(0);
    timers.current = TIMES.map((t, i) => window.setTimeout(() => setStep(i + 1), t));
    timers.current.push(window.setTimeout(() => setPlayed(true), TIMES[TIMES.length - 1] + 400));
  };

  useEffect(() => {
    const el = ref.current;
    if (!el || reduced || !('IntersectionObserver' in window)) return;
    // below the fold and hidden by its Reveal until then, so hiding the steps here is unseen
    setStep(0);
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          play();
          io.disconnect();
        }
      },
      { rootMargin: '0px 0px -25% 0px' },
    );
    io.observe(el);
    return () => {
      io.disconnect();
      timers.current.forEach(clearTimeout);
    };
  }, [reduced]);

  const at = (n: number) => (step >= n ? 'is-on' : 'is-off');
  const words = ANSWER.split(' ');

  return (
    <div ref={ref} className="rc-chat rc-mock flex h-full flex-col overflow-hidden rounded-[22px] border">
      <div className="rc-chat-head flex items-center gap-3 border-b px-4 py-3 sm:px-5">
        <span className="rc-chat-glyph grid size-6 place-items-center rounded-full" aria-hidden>
          <svg viewBox="0 0 16 16" className="size-3.5">
            <path d="M8 2.5v11M2.5 8h11M4.2 4.2l7.6 7.6M11.8 4.2l-7.6 7.6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
          </svg>
        </span>
        <span className="text-[13.5px] font-medium">AI assistant</span>
        <span className="rc-chat-conn ml-auto flex items-center gap-1.5 rounded-full px-2.5 py-0.5 font-mono text-[11px]">
          <span className="rc-pulse relative size-1.5 rounded-full" />
          recensio · read-only
        </span>
      </div>

      <div className="flex flex-1 flex-col gap-4 px-4 py-5 sm:px-6 sm:py-6" aria-live="off">
        {/* the question */}
        <div className={`rc-chat-step ${at(1)} flex justify-end`}>
          <p className="rc-chat-user max-w-[85%] rounded-[16px] rounded-br-[5px] px-4 py-2.5 text-[14.5px] leading-snug">
            {QUESTION}
          </p>
        </div>

        {/* the tool call */}
        <div className={`rc-chat-step ${at(2)} rc-chat-tool overflow-hidden rounded-[14px]`}>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-1 px-3.5 py-2.5 font-mono text-[12px] sm:px-4">
            <span className="rc-chat-tool-k">tool call</span>
            <span>
              <span className="rc-chat-fn">recensio.search</span>
              <span className="rc-chat-dim">(</span>
              query=<span className="rc-chat-str">&quot;refund window&quot;</span>
              <span className="rc-chat-dim">, </span>
              <span className="rc-chat-hl">
                as_of=<span className="rc-chat-str">&quot;2025-08-10&quot;</span>
              </span>
              <span className="rc-chat-dim">)</span>
            </span>
            <span className="rc-chat-status ml-auto flex items-center gap-1.5 text-[11px]">
              {step === 2 ? (
                <>
                  <span className="rc-chat-spin size-2.5 rounded-full" aria-hidden />
                  searching
                </>
              ) : (
                <>
                  <svg viewBox="0 0 16 16" className="size-3" aria-hidden>
                    <path d="M3 8.5l3 3 7-7" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                  1 hit
                </>
              )}
            </span>
          </div>
          {/* the result */}
          <div className={`rc-chat-step ${at(3)} rc-chat-json px-3.5 pb-3.5 pt-3 font-mono text-[11.5px] leading-[1.65] sm:px-4`}>
            <span className="rc-chat-dim">{'{'}</span>
            {RESULT.map(([k, v, kind]) => (
              <div key={k} className="rc-chat-jline pl-[2ch]">
                <span className="rc-chat-key whitespace-pre">{k}</span>
                <span className="rc-chat-dim">: </span>
                <span
                  className={
                    kind === 'num'
                      ? 'rc-chat-num'
                      : kind === 'punct'
                        ? 'rc-chat-dim'
                        : k.includes('valid') || k.includes('version')
                          ? 'rc-chat-str rc-chat-mark'
                          : 'rc-chat-str'
                  }
                >
                  {v}
                </span>
              </div>
            ))}
            <span className="rc-chat-dim pl-[2ch]">{'}]'}</span>
            <br />
            <span className="rc-chat-dim">{'}'}</span>
          </div>
        </div>

        {/* the answer, with its citation */}
        <div className="flex gap-3">
          <span className={`rc-chat-step ${at(4)} rc-chat-glyph mt-0.5 grid size-6 shrink-0 place-items-center rounded-full`} aria-hidden>
            <svg viewBox="0 0 16 16" className="size-3.5">
              <path d="M8 2.5v11M2.5 8h11M4.2 4.2l7.6 7.6M11.8 4.2l-7.6 7.6" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" />
            </svg>
          </span>
          <div className="min-w-0">
            <p className="text-[14.5px] leading-relaxed">
              {words.map((w, i) => (
                <span
                  key={i}
                  className={`rc-chat-word ${at(4)}`}
                  style={{ transitionDelay: step === 4 ? `${i * 38}ms` : '0ms' }}
                >
                  {w}{' '}
                </span>
              ))}
            </p>
            <p className={`rc-chat-step ${at(5)} rc-chat-cite mt-3 inline-flex flex-wrap items-center gap-x-2 gap-y-1 rounded-lg px-2.5 py-1.5 font-mono text-[11px]`}>
              <span aria-hidden>↳</span>
              <span className="whitespace-nowrap">Refund policy · v3 ·</span>
              <span className="whitespace-nowrap">in force 2025-05-01 → 2026-01-01</span>
            </p>
          </div>
        </div>
      </div>

      <div className="rc-chat-foot flex items-center gap-3 border-t px-4 py-2.5 text-[12px] sm:px-5">
        <span className="rc-mock-muted">An illustration of one tool call; the JSON is trimmed.</span>
        {played && !reduced ? (
          <button type="button" onClick={play} className="rc-chat-replay ml-auto shrink-0 whitespace-nowrap rounded-full px-2.5 py-0.5 font-mono text-[11px]">
            ↻ replay
          </button>
        ) : null}
      </div>
    </div>
  );
}
