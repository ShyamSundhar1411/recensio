'use client';

import { useEffect, useRef } from 'react';

/**
 * A drifting sky of soft clouds, drawn on a 2D canvas at a fraction of the screen's resolution and
 * scaled up, with ordered (Bayer) dithering on the cloud edges. It fades in once the first frame is
 * drawn, pauses offscreen and in hidden tabs, and is a single still frame under reduced motion.
 *
 * `hero` and `band` paint a whole sky; `panel` paints only clouds, on a transparent canvas, rising
 * from the bottom edge so a panel dissolves into them.
 */
export type SkyVariant = 'hero' | 'band' | 'panel';

type RGB = [number, number, number];
type Palette = {
  sky: [number, RGB][] | null;
  glow?: { x: number; y: number; r: number; color: RGB; strength: number };
  lit: RGB;
  shade: RGB;
  /** which side of a cloud catches the light */
  from: 'above' | 'below';
};

const hex = (h: string): RGB => [parseInt(h.slice(1, 3), 16), parseInt(h.slice(3, 5), 16), parseInt(h.slice(5, 7), 16)];

const PALETTES: Record<SkyVariant, { light: Palette; dark: Palette }> = {
  hero: {
    light: {
      sky: [
        [0, hex('#f1b3a6')],
        [0.3, hex('#f6c6b2')],
        [0.56, hex('#fde0c4')],
        [0.74, hex('#f9cdb4')],
        [1, hex('#f0a99c')],
      ],
      glow: { x: 0.76, y: 0.56, r: 0.5, color: hex('#ffe2a8'), strength: 0.55 },
      lit: hex('#fff6ec'),
      shade: hex('#f1b2a4'),
      from: 'above',
    },
    dark: {
      sky: [
        [0, hex('#0e0e11')],
        [0.34, hex('#1a1019')],
        [0.6, hex('#36132a')],
        [0.8, hex('#64193a')],
        [0.92, hex('#7c2638')],
        [1, hex('#45142a')],
      ],
      glow: { x: 0.72, y: 0.9, r: 0.62, color: hex('#ee5c27'), strength: 0.32 },
      lit: hex('#7c3036'),
      shade: hex('#1b1019'),
      from: 'below',
    },
  },
  band: {
    light: {
      sky: [
        [0, hex('#f8d2c0')],
        [0.5, hex('#fde4cb')],
        [1, hex('#f4b3a2')],
      ],
      glow: { x: 0.5, y: 0.62, r: 0.55, color: hex('#ffe4ae'), strength: 0.5 },
      lit: hex('#fff6ec'),
      shade: hex('#f2b6a8'),
      from: 'above',
    },
    dark: {
      sky: [
        [0, hex('#141016')],
        [0.55, hex('#3a1429')],
        [1, hex('#5e1a36')],
      ],
      glow: { x: 0.5, y: 1, r: 0.7, color: hex('#ee5c27'), strength: 0.3 },
      lit: hex('#70303a'),
      shade: hex('#1b1119'),
      from: 'below',
    },
  },
  panel: {
    light: { sky: null, lit: hex('#fffaf4'), shade: hex('#f5d6cb'), from: 'above' },
    dark: { sky: null, lit: hex('#3a1f2c'), shade: hex('#1c1219'), from: 'above' },
  },
};

/** cloud cover by height (0 top, 1 bottom), added to the noise before the threshold */
function bias(variant: SkyVariant, ny: number): number {
  const bump = (c: number, w: number) => Math.exp(-(((ny - c) / w) ** 2));
  if (variant === 'hero') return 0.13 * bump(0.64, 0.16) + 0.03 * bump(0.2, 0.08) + (ny > 0.78 ? (ny - 0.78) * 0.7 : 0) - 0.02;
  if (variant === 'band') return 0.05 + 0.08 * bump(0.45, 0.2) + (ny > 0.7 ? (ny - 0.7) * 0.8 : 0) - 0.02;
  return -0.32 + Math.pow(ny, 1.7) * 0.78;
}

const BAYER = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5].map((v) => (v + 0.5) / 16);

/** a tileable fractal value-noise field, N x N, normalised to 0..1 */
function makeField(N: number, seed: number): Float32Array {
  const f = new Float32Array(N * N);
  let s = seed >>> 0;
  const rand = () => (s = (Math.imul(s, 1664525) + 1013904223) >>> 0) / 4294967296;
  const octaves: [number, number][] = [
    [4, 0.5],
    [8, 0.26],
    [16, 0.13],
    [32, 0.07],
    [64, 0.04],
  ];
  for (const [P, amp] of octaves) {
    const lat = new Float32Array(P * P);
    for (let i = 0; i < lat.length; i++) lat[i] = rand();
    const cell = N / P;
    for (let y = 0; y < N; y++) {
      const gy = y / cell;
      const y0 = gy | 0;
      const fy = gy - y0;
      const sy = fy * fy * (3 - 2 * fy);
      const y1 = (y0 + 1) % P;
      for (let x = 0; x < N; x++) {
        const gx = x / cell;
        const x0 = gx | 0;
        const fx = gx - x0;
        const sx = fx * fx * (3 - 2 * fx);
        const x1 = (x0 + 1) % P;
        const top = lat[y0 * P + x0] + (lat[y0 * P + x1] - lat[y0 * P + x0]) * sx;
        const bot = lat[y1 * P + x0] + (lat[y1 * P + x1] - lat[y1 * P + x0]) * sx;
        f[y * N + x] += (top + (bot - top) * sy) * amp;
      }
    }
  }
  let lo = Infinity;
  let hi = -Infinity;
  for (const v of f) {
    if (v < lo) lo = v;
    if (v > hi) hi = v;
  }
  for (let i = 0; i < f.length; i++) f[i] = (f[i] - lo) / (hi - lo);
  return f;
}

const N = 256;
const MASK = N - 1;
let FIELD: Float32Array | null = null;

function sample(f: Float32Array, x: number, y: number): number {
  x %= N;
  if (x < 0) x += N;
  y %= N;
  if (y < 0) y += N;
  const x0 = x | 0;
  const y0 = y | 0;
  const fx = x - x0;
  const fy = y - y0;
  const x1 = (x0 + 1) & MASK;
  const y1 = (y0 + 1) & MASK;
  const a = f[y0 * N + x0];
  const b = f[y0 * N + x1];
  const c = f[y1 * N + x0];
  const d = f[y1 * N + x1];
  const top = a + (b - a) * fx;
  return top + (c + (d - c) * fx - top) * fy;
}

function gradientAt(stops: [number, RGB][], t: number): RGB {
  for (let i = 1; i < stops.length; i++) {
    const [p1, c1] = stops[i];
    if (t <= p1) {
      const [p0, c0] = stops[i - 1];
      const k = (t - p0) / (p1 - p0 || 1);
      return [c0[0] + (c1[0] - c0[0]) * k, c0[1] + (c1[1] - c0[1]) * k, c0[2] + (c1[2] - c0[2]) * k];
    }
  }
  return stops[stops.length - 1][1];
}

export function Sky({
  variant = 'hero',
  className,
  seed = 11,
}: {
  variant?: SkyVariant;
  className?: string;
  seed?: number;
}) {
  const ref = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext('2d', { alpha: variant === 'panel' });
    if (!canvas || !ctx) return;
    FIELD ??= makeField(N, 0x5eed);
    const field = FIELD;
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    let W = 0;
    let H = 0;
    let PX = 3;
    let image: ImageData | null = null;
    let rows: Float32Array = new Float32Array(0); // per-row sky rgb + bias
    let glow: Float32Array = new Float32Array(0);
    let palette: Palette = PALETTES[variant].light;
    let visible = false;
    let raf = 0;
    let last = 0;
    let shown = false;
    const start = performance.now() - seed * 4000;

    const isDark = () => document.documentElement.classList.contains('dark');

    function setup() {
      const rect = canvas!.getBoundingClientRect();
      if (rect.width < 2 || rect.height < 2) return false;
      PX = rect.width < 700 ? 2 : 3;
      W = Math.max(1, Math.ceil(rect.width / PX));
      H = Math.max(1, Math.ceil(rect.height / PX));
      canvas!.width = W;
      canvas!.height = H;
      image = ctx!.createImageData(W, H);
      palette = PALETTES[variant][isDark() ? 'dark' : 'light'];
      rows = new Float32Array(H * 4);
      for (let y = 0; y < H; y++) {
        const ny = y / Math.max(1, H - 1);
        const c = palette.sky ? gradientAt(palette.sky, ny) : [0, 0, 0];
        rows[y * 4] = c[0];
        rows[y * 4 + 1] = c[1];
        rows[y * 4 + 2] = c[2];
        rows[y * 4 + 3] = bias(variant, ny);
      }
      glow = new Float32Array(W * H);
      const g = palette.glow;
      if (g) {
        const aspect = W / H;
        for (let y = 0; y < H; y++)
          for (let x = 0; x < W; x++) {
            const dx = (x / W - g.x) * aspect;
            const dy = y / H - g.y;
            const d = Math.sqrt(dx * dx + dy * dy) / (g.r * Math.max(1, aspect * 0.6));
            glow[y * W + x] = d < 1 ? (1 - d) * (1 - d) * g.strength : 0;
          }
      }
      return true;
    }

    function draw(now: number) {
      if (!image) return;
      const t = (now - start) / 1000;
      const data = image.data;
      const p = palette;
      const [lr, lg, lb] = p.lit;
      const [sr, sg, sb] = p.shade;
      const g = p.glow?.color ?? [0, 0, 0];
      const transparent = !p.sky;
      // texels per canvas pixel, scaled so the cloud size follows the CSS size, not the pixel size
      const k1 = (0.34 * PX) / 3;
      const k2 = (0.95 * PX) / 3;
      const v1 = t * 1.1;
      const v2 = t * 2.3;
      const off = p.from === 'above' ? -10 : 10;
      let i = 0;
      for (let y = 0; y < H; y++) {
        const r0 = rows[y * 4];
        const g0 = rows[y * 4 + 1];
        const b0 = rows[y * 4 + 2];
        const bs = rows[y * 4 + 3];
        const yy1 = y * k1 * 1.9;
        const yy2 = y * k2 * 1.5 + 57;
        const by = (y & 3) * 4;
        for (let x = 0; x < W; x++, i += 4) {
          const u = x * k1 + v1;
          const a = sample(field, u, yy1);
          const b = sample(field, x * k2 + v2 + 101, yy2);
          const d = a * 0.8 + b * 0.26 + bs - 0.62;
          const T = BAYER[by + (x & 3)];
          const cover = d <= 0 ? 0 : d >= 0.12 ? 1 : d / 0.12;
          let r: number;
          let gg: number;
          let bb: number;
          let alpha = 255;
          if (cover > T) {
            const near = sample(field, u, yy1 + off);
            let s = 0.5 + (a - near) * 5 + (d - 0.06) * 2.4;
            s = s < 0 ? 0 : s > 1 ? 1 : s;
            r = sr + (lr - sr) * s;
            gg = sg + (lg - sg) * s;
            bb = sb + (lb - sb) * s;
          } else if (transparent) {
            alpha = 0;
            r = gg = bb = 0;
          } else {
            const gl = glow[y * W + x];
            r = r0 + (g[0] - r0) * gl;
            gg = g0 + (g[1] - g0) * gl;
            bb = b0 + (g[2] - b0) * gl;
          }
          // a fine ordered dither, which also removes banding from the gradient
          const n = (T - 0.5) * 7;
          data[i] = r + n;
          data[i + 1] = gg + n;
          data[i + 2] = bb + n;
          data[i + 3] = alpha;
        }
      }
      ctx!.putImageData(image, 0, 0);
      if (!shown) {
        shown = true;
        canvas!.dataset.ready = '';
      }
    }

    function loop(now: number) {
      raf = 0;
      if (!visible || document.hidden) return;
      if (now - last > 50) {
        last = now;
        draw(now);
      }
      raf = requestAnimationFrame(loop);
    }

    function kick() {
      if (reduced) {
        draw(start + 30000);
        return;
      }
      if (!raf && visible && !document.hidden) raf = requestAnimationFrame(loop);
    }

    const ro = new ResizeObserver(() => {
      if (setup()) {
        draw(reduced ? start + 30000 : performance.now());
        kick();
      }
    });
    ro.observe(canvas);

    const io = new IntersectionObserver(
      ([entry]) => {
        visible = entry.isIntersecting;
        kick();
      },
      { rootMargin: '100px' },
    );
    io.observe(canvas);

    const onVisibility = () => kick();
    document.addEventListener('visibilitychange', onVisibility);

    const mo = new MutationObserver(() => {
      const next = PALETTES[variant][isDark() ? 'dark' : 'light'];
      if (next !== palette && setup()) draw(reduced ? start + 30000 : performance.now());
    });
    mo.observe(document.documentElement, { attributes: true, attributeFilter: ['class'] });

    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
      io.disconnect();
      mo.disconnect();
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [variant, seed]);

  return <canvas ref={ref} aria-hidden className={`rc-sky ${className ?? ''}`} />;
}
