'use client';

import { useEffect, useRef, useState } from 'react';

/**
 * The interactive "how it works" scene, framed for the home page. The iframe is only created when
 * the frame comes near the viewport; the box keeps its aspect ratio, so nothing shifts when it loads.
 */
export function SceneFrame({ src, title }: { src: string; title: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(false);
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(
      (entries) => {
        if (entries.some((e) => e.isIntersecting)) {
          setNear(true);
          io.disconnect();
        }
      },
      { rootMargin: '600px 0px' },
    );
    io.observe(el);
    return () => io.disconnect();
  }, []);
  return (
    <div ref={ref} className="rc-scene relative aspect-[4/5] w-full overflow-hidden rounded-[18px] sm:aspect-video">
      <div className={`rc-scene-placeholder absolute inset-0 grid place-items-center transition-opacity duration-700 ${loaded ? 'opacity-0' : ''}`}>
        <span className="rounded-full bg-white/10 px-3 py-1 text-xs text-white/70">
          Loading the interactive scene
        </span>
      </div>
      {near ? (
        <iframe
          src={src}
          title={title}
          loading="lazy"
          onLoad={() => setLoaded(true)}
          className={`absolute inset-0 size-full border-0 transition-opacity duration-700 ${loaded ? 'opacity-100' : 'opacity-0'}`}
          allow="fullscreen"
          referrerPolicy="strict-origin-when-cross-origin"
        />
      ) : null}
    </div>
  );
}
