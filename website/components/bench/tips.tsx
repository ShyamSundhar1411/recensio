'use client';

import { useRef, useState, type FocusEvent, type PointerEvent, type ReactNode } from 'react';

type Tip = { x: number; y: number; text: string };

/** Shows the `data-tip` text of the mark under the pointer (or in focus) in a small tooltip. */
export function Tips({ children, className = '' }: { children: ReactNode; className?: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<Tip | null>(null);

  const place = (target: Element | null, x?: number, y?: number) => {
    const root = ref.current;
    const mark = target?.closest('[data-tip]');
    if (!root || !mark || !root.contains(mark)) return setTip(null);
    const box = root.getBoundingClientRect();
    const own = mark.getBoundingClientRect();
    const px = (x ?? own.left + own.width / 2) - box.left;
    const py = (y ?? own.top) - box.top;
    const half = Math.min(130, box.width / 2);
    setTip({ x: Math.max(half, Math.min(box.width - half, px)), y: py, text: mark.getAttribute('data-tip') ?? '' });
  };

  return (
    <div
      ref={ref}
      className={`relative ${className}`}
      onPointerMove={(e: PointerEvent) => place(e.target as Element, e.clientX, e.clientY)}
      onPointerLeave={() => setTip(null)}
      onFocus={(e: FocusEvent) => place(e.target as Element)}
      onBlur={() => setTip(null)}
    >
      {children}
      {tip ? (
        <div className="bx-tip" style={{ left: tip.x, top: tip.y }} role="status">
          {tip.text.split('\n').map((line, i) => (i === 0 ? <b key={i}>{line}{'\n'}</b> : <span key={i}>{line}{'\n'}</span>))}
        </div>
      ) : null}
    </div>
  );
}
