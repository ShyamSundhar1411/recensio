'use client';

import { useEffect, useRef, useState } from 'react';

/**
 * A small whole number that counts up from zero the first time it scrolls into view. The real value
 * is in the markup from the start, so it reads correctly without JavaScript and under reduced motion.
 */
export function CountUp({ value, className }: { value: number; className?: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [shown, setShown] = useState(value);
  useEffect(() => {
    const el = ref.current;
    if (!el || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    let raf = 0;
    const io = new IntersectionObserver(
      ([e]) => {
        if (!e.isIntersecting) return;
        io.disconnect();
        const start = performance.now();
        raf = requestAnimationFrame(function step(now) {
          const k = Math.min(1, (now - start) / 1100);
          setShown(Math.round(value * (1 - (1 - k) ** 3)));
          if (k < 1) raf = requestAnimationFrame(step);
        });
      },
      { threshold: 0.6 },
    );
    // start from zero only once we know it will animate
    const r = el.getBoundingClientRect();
    if (r.top > window.innerHeight) setShown(0);
    io.observe(el);
    return () => {
      io.disconnect();
      cancelAnimationFrame(raf);
    };
  }, [value]);
  return (
    <span ref={ref} className={className}>
      {shown}
    </span>
  );
}
