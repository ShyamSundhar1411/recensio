export const appName = 'Recensio';
export const tagline = 'A temporal knowledge base for AI agents.';
export const description =
  'Full document history as small changes, queryable as of any date, on top of any RAG.';
export const docsRoute = '/docs';
export const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
export const siteUrl = 'https://shyamsundhar1411.github.io/recensio';

export const gitConfig = {
  user: 'ShyamSundhar1411',
  repo: 'recensio',
  branch: 'master',
};

export const repoUrl = `https://github.com/${gitConfig.user}/${gitConfig.repo}`;

/** A file in public/, with the base path the static export is served under. */
export function asset(file: string) {
  return `${basePath}/${file.replace(/^\//, '')}`;
}
