'use client';

import { useEffect, useRef, useState } from 'react';
import { asset } from '@/lib/shared';

const SRC = 'home/bitemporal-film';

/**
 * The bitemporal plane in 3D: a pre-rendered six-second loop (website/scripts/film). It plays only
 * while on screen, holds on its poster under reduced motion until asked, and can always be paused.
 */
export function HeroFilm() {
  const ref = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const chosen = useRef(false);

  useEffect(() => {
    const v = ref.current;
    if (!v) return;
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const io = new IntersectionObserver(
      ([entry]) => {
        if (chosen.current) return;
        if (entry.isIntersecting) v.play().catch(() => {});
        else v.pause();
      },
      { threshold: 0.35 },
    );
    io.observe(v);
    return () => io.disconnect();
  }, []);

  const toggle = () => {
    const v = ref.current;
    if (!v) return;
    chosen.current = true;
    if (v.paused) v.play().catch(() => {});
    else v.pause();
  };

  return (
    <figure className="mt-16 sm:mt-24">
      <div className="relative overflow-hidden rounded-[18px] ring-1 ring-[var(--rc-line)] sm:rounded-[24px]">
        <video
          ref={ref}
          className="block aspect-video w-full bg-[#f5f3ee] object-cover"
          poster={asset(`${SRC}.webp`)}
          muted
          loop
          playsInline
          preload="metadata"
          aria-label="Animation: four versions of one document laid out on two time axes, valid time left to right and known time front to back. An as_of plane moves to 1 June 2025 and a known_at plane moves from now back to 15 June 2025; the version where they cross is the answer, v3 as known now and v2 as known on 15 June."
          onPlay={() => setPlaying(true)}
          onPause={() => setPlaying(false)}
        >
          <source src={asset(`${SRC}.webm`)} type="video/webm" />
          <source src={asset(`${SRC}.mp4`)} type="video/mp4" />
        </video>
        <button
          type="button"
          onClick={toggle}
          aria-label={playing ? 'Pause the animation' : 'Play the animation'}
          className="absolute right-3 bottom-3 grid size-9 cursor-pointer place-items-center rounded-full bg-[#16161a]/80 text-[#f5f3ee] backdrop-blur-sm transition-colors hover:bg-[#16161a] sm:right-4 sm:bottom-4"
        >
          {playing ? (
            <svg viewBox="0 0 16 16" className="size-3.5" fill="currentColor" aria-hidden>
              <rect x="3.5" y="2.5" width="3" height="11" rx="1" />
              <rect x="9.5" y="2.5" width="3" height="11" rx="1" />
            </svg>
          ) : (
            <svg viewBox="0 0 16 16" className="size-3.5 translate-x-px" fill="currentColor" aria-hidden>
              <path d="M4 2.6v10.8a.6.6 0 0 0 .9.5l8.6-5.4a.6.6 0 0 0 0-1L4.9 2.1a.6.6 0 0 0-.9.5Z" />
            </svg>
          )}
        </button>
      </div>
      <figcaption className="rc-caption mx-auto mt-5 max-w-[46rem] text-center text-[13.5px] leading-relaxed text-fd-muted-foreground">
        The same document in 3D: valid time runs left to right, known time front to back. Where the as_of and known_at
        planes cross is the version that answers.
      </figcaption>
    </figure>
  );
}
