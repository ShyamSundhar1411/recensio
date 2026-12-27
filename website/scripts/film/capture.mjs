// Frame-by-frame capture of a deterministic WebGL scene into a seamless loop.
//
//   bun capture.mjs <scene.html> <outdir> [--w 1600] [--h 900] [--fps 30] [--preview t1,t2]
//
// The scene page exposes `window.SCENE = { duration, fade, setup(), render(t) }`
// where render(t) draws time t (seconds) into the page's WebGL canvas
// (preserveDrawingBuffer: true). For a seamless loop the last `fade` seconds
// past `duration` are blended over the first `fade` seconds, so frame 0 is the
// story's own continuation and the loop has no cut. Frames are written as PNG,
// then encoded with ffmpeg (webm/VP9 and mp4/H.264) plus a poster.
//
// Setup, once, in this folder (kept out of the site's dependencies):
//   bun add playwright-core three
//   mkdir fonts   # inter.woff2 and jbm.woff2 (Inter, JetBrains Mono; Google Fonts, latin)
// The home page film:
//   nice -n 15 bun capture.mjs scenes/bitemporal.html out --w 1280 --h 720 --poster 3.8 --crf-webm 42 --crf-mp4 30
//   then copy out/film.webm, out/film.mp4 and out/poster.webp to ../../public/home/bitemporal-film.{webm,mp4,webp}
// Needs Google Chrome and ffmpeg (libvpx-vp9, libx264), and cwebp for the poster.

import { chromium } from "playwright-core";
import { spawnSync } from "node:child_process";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";

const args = process.argv.slice(2);
const opt = (k, d) => {
  const i = args.indexOf(`--${k}`);
  return i >= 0 ? args[i + 1] : d;
};
const scene = resolve(args[0]);
const out = resolve(args[1]);
const W = +opt("w", 1600), H = +opt("h", 900), FPS = +opt("fps", 30);
const preview = opt("preview", "");
const root = dirname(new URL(import.meta.url).pathname);

const server = Bun.serve({
  port: 0,
  fetch(req) {
    const p = decodeURIComponent(new URL(req.url).pathname);
    return new Response(Bun.file(join(root, p)));
  },
});
const url = `http://localhost:${server.port}/${relative(root, scene)}`;

const browser = await chromium.launch({
  executablePath: process.env.CHROME ?? "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  headless: true,
  args: ["--use-angle=metal", "--enable-gpu-rasterization", "--ignore-gpu-blocklist"],
});
const page = await browser.newPage({ viewport: { width: W, height: H }, deviceScaleFactor: 1 });
page.on("console", (m) => console.log("[page]", m.text()));
page.on("pageerror", (e) => console.error("[page error]", e.message));
await page.goto(url, { waitUntil: "load" });
await page.waitForFunction(() => window.SCENE);
const meta = await page.evaluate(async ([w, h]) => {
  await window.SCENE.setup(w, h);
  const c = document.createElement("canvas");
  c.width = w; c.height = h;
  window.__comp = c.getContext("2d");
  window.__shot = (t, blendT, wgt) => {
    const gl = document.querySelector("canvas#scene");
    const ctx = window.__comp;
    window.SCENE.render(t);
    ctx.globalAlpha = 1;
    ctx.drawImage(gl, 0, 0);
    if (blendT != null && wgt > 0) {
      window.SCENE.render(blendT);
      ctx.globalAlpha = wgt;
      ctx.drawImage(gl, 0, 0);
    }
    return ctx.canvas.toDataURL("image/png");
  };
  return { duration: window.SCENE.duration, fade: window.SCENE.fade };
}, [W, H]);

mkdirSync(out, { recursive: true });
const save = (file, dataUrl) =>
  writeFileSync(file, Buffer.from(dataUrl.split(",")[1], "base64"));

if (preview) {
  for (const t of preview.split(",").map(Number)) {
    save(join(out, `preview-${t.toFixed(2)}.png`), await page.evaluate((t) => window.__shot(t), t));
  }
  console.log("previews written");
} else {
  const frames = Math.round(meta.duration * FPS);
  const fadeN = Math.round(meta.fade * FPS);
  const dir = join(out, "frames");
  mkdirSync(dir, { recursive: true });
  const t0 = Date.now();
  for (let i = 0; i < frames; i++) {
    const t = i / FPS;
    // Ease the blend so the hand-over has no visible pulse.
    const k = i < fadeN ? 1 - i / fadeN : 0;
    const wgt = k * k * (3 - 2 * k);
    const data = await page.evaluate(
      ([t, bt, w]) => window.__shot(t, bt, w),
      [t, i < fadeN ? meta.duration + t : null, wgt],
    );
    save(join(dir, `f${String(i).padStart(4, "0")}.png`), data);
    if (i % 30 === 0) console.log(`frame ${i}/${frames} (${((Date.now() - t0) / 1000).toFixed(0)}s)`);
  }
  await browser.close();
  server.stop();
  const ff = (a) => {
    const r = spawnSync("nice", ["-n", "15", "ffmpeg", "-v", "error", "-y", ...a], { stdio: "inherit" });
    if (r.status) throw new Error("ffmpeg failed");
  };
  // Tag the colour space, so browsers do not read the frames as BT.601.
  const input = ["-framerate", String(FPS), "-i", join(dir, "f%04d.png"),
    "-vf", "scale=out_color_matrix=bt709:out_range=tv",
    "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709"];
  ff([...input, "-c:v", "libvpx-vp9", "-crf", opt("crf-webm", "38"), "-b:v", "0", "-row-mt", "1",
    "-deadline", "good", "-cpu-used", "2", "-pix_fmt", "yuv420p", "-an", join(out, "film.webm")]);
  ff([...input, "-c:v", "libx264", "-crf", opt("crf-mp4", "27"), "-preset", "slow", "-pix_fmt", "yuv420p",
    "-movflags", "+faststart", "-an", join(out, "film.mp4")]);
  const pf = join(dir, `f${String(Math.round(+opt("poster", "0") * FPS)).padStart(4, "0")}.png`);
  spawnSync("cwebp", ["-quiet", "-q", "80", pf, "-o", join(out, "poster.webp")], { stdio: "inherit" });
  ff(["-i", pf, "-q:v", "4", join(out, "poster.jpg")]);
  console.log("encoded", out);
  process.exit(0);
}
await browser.close();
server.stop();
process.exit(0);
