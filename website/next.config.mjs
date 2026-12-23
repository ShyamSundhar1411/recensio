import { createMDX } from 'fumadocs-mdx/next';
import path from 'node:path';

const withMDX = createMDX();

/** @type {import('next').NextConfig} */
const config = {
  // A static site for GitHub Pages, served under the repository's name.
  output: 'export',
  basePath: '/recensio',
  trailingSlash: true,
  images: { unoptimized: true },
  reactStrictMode: true,
  env: { NEXT_PUBLIC_BASE_PATH: '/recensio' },
  // The guides live in ../docs, so the bundler's root is the repository.
  turbopack: { root: path.resolve(import.meta.dirname, '..') },
  outputFileTracingRoot: path.resolve(import.meta.dirname, '..'),
};

export default withMDX(config);
