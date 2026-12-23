'use client';

import { useEffect } from 'react';
import Lenis from 'lenis';

/**
 * Smooth wheel scrolling on the home page only. Off under reduced motion and on touch screens,
 * and it leaves dialogs, menus and anything marked data-lenis-prevent to scroll natively.
 */
export function SmoothScroll() {
  useEffect(() => {
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    if (window.matchMedia('(pointer: coarse)').matches) return;
    const lenis = new Lenis({
      lerp: 0.12,
      wheelMultiplier: 1,
      prevent: (node) => !!node.closest('[role="dialog"], [data-radix-popper-content-wrapper], [data-lenis-prevent]'),
    });
    let raf = requestAnimationFrame(function frame(time) {
      // a scroll-locked page (an open search dialog) is left alone
      if (document.body.hasAttribute('data-scroll-locked') || document.documentElement.style.overflow === 'hidden') lenis.stop();
      else lenis.start();
      lenis.raf(time);
      raf = requestAnimationFrame(frame);
    });
    return () => {
      cancelAnimationFrame(raf);
      lenis.destroy();
    };
  }, []);
  return null;
}
