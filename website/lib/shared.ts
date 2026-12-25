export const appName = 'Recensio';
export const tagline = 'A temporal knowledge base for AI agents.';
export const description =
  'Full document history as small changes, queryable as of any date, on top of any RAG.';
export const docsRoute = '/docs';
export const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
export const siteUrl = 'https://shyamsundhar1411.github.io/recensio';
/** The landing page's meta description: what it is, for search results and link previews. */
export const siteDescription =
  'Recensio is an MIT-licensed Python library: a bitemporal ledger between your vector store and your RAG pipeline. Ask any question as of a date (valid time) or as known at a past moment (knowledge time).';
/** The link-preview image (1200x630), in public/. */
export const ogImage = 'og.png';
export const pypiUrl = 'https://pypi.org/project/recensio/';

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
