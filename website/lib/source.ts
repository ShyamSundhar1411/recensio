import { loader, type InferPageType, type VirtualFile } from 'fumadocs-core/source';
import { metaSchema, pageSchema } from 'fumadocs-core/source/schema';
import { applyMdxPreset } from 'fumadocs-mdx/config';
import { defineDocs } from 'fumadocs-mdx/macro';
import { remarkMdxMermaid } from 'fumadocs-core/mdx-plugins';
import { z } from 'zod';
import { remarkGuide } from './remark-guide';
import { docsRoute } from './shared';

/**
 * The guides: docs/*.md and the design notes in docs/design/, the same files GitHub renders. Synchronous, so the title and summary
 * that remarkGuide lifts out of each file are in its frontmatter when the sidebar is built.
 */
const guides = defineDocs({
  dir: '../docs',
  docs: {
    files: ['*.md', 'design/*.md'],
    async: false,
    schema: pageSchema.extend({ source: z.string().optional() }),
    // no Markdown copy of each page; it imports from a package that ../docs cannot resolve
    postprocess: { includeProcessedMarkdown: false },
    mdxOptions: applyMdxPreset({
      remarkPlugins: [
        [
          remarkGuide,
          {
            titles: {
              'index.md': 'Overview',
              'next.md': 'The next phases',
              'connectors.md': 'Connectors and adapters',
              'planner.md': 'Query planner',
            },
            descriptions: {
              'index.md':
                'Recensio is an MIT-licensed Python library that keeps every version of your documents and answers RAG queries as of any date, and as known at any past moment, on top of the vector store you already have.',
            },
          },
        ],
        remarkMdxMermaid,
      ],
    }),
  },
  meta: {
    // the sidebar order is below, nothing in docs/ is read as a meta file
    files: ['_none_.json'],
    schema: metaSchema,
  },
});

/** The API reference, generated from the docstrings by scripts/gen_api.py. */
const reference = defineDocs({
  dir: 'content/reference',
  docs: {
    files: ['*.md'],
    async: false,
    schema: pageSchema.extend({ source: z.string().optional() }),
  },
  meta: {
    schema: metaSchema,
  },
});

/** The sidebar: guides in reading order, any new guide before Development, then the reference. */
const rootMeta: VirtualFile = {
  type: 'meta',
  path: 'meta.json',
  data: {
    title: 'Recensio',
    pages: [
      '---Guides---',
      'index',
      'quickstart',
      'when-to-use',
      'concepts',
      'integration',
      'recipes',
      'history',
      'expiry-and-links',
      'slots',
      'integrations',
      'sources',
      'retrieval',
      'optimizers',
      'storage',
      'agents',
      'mcp',
      'evaluation',
      'benchmarks',
      'query',
      'studio',
      'tracing',
      'logging',
      'extending',
      'performance',
      '...',
      'development',
      'changelog',
      "---What's next---",
      'roadmap',
      '...design',
      '---API reference---',
      '...reference',
    ],
  },
};

/** The design notes, in reading order: the plan, then the designs it points to. */
const designMeta: VirtualFile = {
  type: 'meta',
  path: 'design/meta.json',
  data: { title: 'Design', pages: ['next', 'connectors', 'planner'] },
};

const guideFiles = guides.toFumadocsSource().files;
const referenceFiles = reference
  .toFumadocsSource()
  .files.map((file) => ({ ...file, path: `reference/${file.path}` }));

export const source = loader(
  {
    files: [
      rootMeta as unknown as (typeof guideFiles)[number],
      designMeta as unknown as (typeof guideFiles)[number],
      ...guideFiles,
      ...referenceFiles,
    ],
  },
  { baseUrl: docsRoute },
);

/** Where a page's text lives on GitHub: the guide's file, or the module the reference documents. */
export function sourceUrlOf(page: InferPageType<typeof source>): { url: string; label: string } {
  const own = (page.data as { source?: string }).source;
  if (page.path.startsWith('reference/') && own) return { url: own, label: 'View source' };
  // docs/changelog.md is a build-time copy of the repository's CHANGELOG.md
  if (page.path === 'changelog.md')
    return {
      url: 'https://github.com/ShyamSundhar1411/recensio/blob/master/CHANGELOG.md',
      label: 'View on GitHub',
    };
  // docs/roadmap.md is drawn from the repository's ROADMAP.md
  if (page.path === 'roadmap.md')
    return {
      url: 'https://github.com/ShyamSundhar1411/recensio/edit/master/ROADMAP.md',
      label: 'Edit on GitHub',
    };
  return {
    url: `https://github.com/ShyamSundhar1411/recensio/edit/master/docs/${page.path}`,
    label: 'Edit on GitHub',
  };
}
