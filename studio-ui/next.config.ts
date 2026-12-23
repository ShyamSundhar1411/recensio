import type { NextConfig } from "next";
import { PHASE_DEVELOPMENT_SERVER } from "next/constants";

// Production builds use a placeholder base path that recensio.studio replaces
// with its mount prefix while serving, so one build works under any prefix.
const PLACEHOLDER = "/__recensio_studio__";

export default function config(phase: string): NextConfig {
  const dev = phase === PHASE_DEVELOPMENT_SERVER;
  const basePath = dev ? process.env.STUDIO_BASE ?? "/studio" : PLACEHOLDER;
  const api = process.env.STUDIO_API ?? "http://127.0.0.1:8765";
  return {
    basePath,
    trailingSlash: true,
    reactStrictMode: true,
    images: { unoptimized: true },
    env: { NEXT_PUBLIC_STUDIO_BASE: basePath },
    // Dev only: proxy the Python API, so `bun dev` runs against a live Studio.
    ...(dev
      ? {
          async rewrites() {
            return [
              { source: `${basePath}/api/:path*`, destination: `${api}${basePath}/api/:path*`, basePath: false },
              { source: `${basePath}/config.json`, destination: `${api}${basePath}/config.json`, basePath: false },
            ];
          },
        }
      : { output: "export" as const }),
  };
}
