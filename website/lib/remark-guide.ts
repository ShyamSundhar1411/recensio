import { posix, relative, resolve } from 'node:path';
import type { Root, RootContent } from 'mdast';
import 'mdast-util-mdx-jsx';
import { toString } from 'mdast-util-to-string';
import { visit } from 'unist-util-visit';
import type { VFile } from 'vfile';
import { repoUrl, gitConfig } from './shared';

/**
 * The guides in docs/ are plain Markdown that also reads well on GitHub: a `# Title`, then a
 * blockquote with a one-line summary and a link home. On the site the title and summary come
 * from that heading and blockquote, so they are lifted into the frontmatter and removed from the
 * body; the sidebar replaces the link home. Frontmatter written in a file always wins. The
 * summary is also each page's meta description, so every guide should have one.
 */
export function remarkGuide({
  titles = {},
  descriptions = {},
}: { titles?: Record<string, string>; descriptions?: Record<string, string> } = {}) {
  return (tree: Root, file: VFile) => {
    const frontmatter = ((file.data.frontmatter ??= {}) as Record<string, unknown>);
    const name = file.path.split('/').pop() ?? '';

    // earlier plugins (images) may have put imports first
    const at = tree.children.findIndex((node) => (node.type as string) !== 'mdxjsEsm');
    const first = tree.children[at];
    if (first?.type === 'heading' && first.depth === 1) {
      frontmatter.title ??= toString(first);
      tree.children.splice(at, 1);

      const lede = tree.children[at];
      if (lede?.type === 'blockquote') {
        const summary = lede.children.find(
          (node): node is Extract<RootContent, { type: 'paragraph' }> =>
            node.type === 'paragraph' && !isHomeLink(node),
        );
        if (summary) frontmatter.description ??= toString(summary);
        tree.children.splice(at, 1);
      }
    }
    if (titles[name]) frontmatter.title = titles[name];
    // a page whose Markdown has no summary line (the overview opens with the banner) gets one here
    if (descriptions[name]) frontmatter.description ??= descriptions[name];

    // where the file sits under docs/ (design/next.md, say), so relative links resolve from there
    const filePath = relative(GUIDES, resolve(file.path)).split('\\').join('/');
    visit(tree, 'link', (node) => {
      node.url = rewriteLink(node.url, filePath);
    });

    // Raw HTML is not rendered in .md pages; an embedded scene becomes the ToppleEmbed component
    // and a benchmark marker becomes a chart.
    // `<!-- bench:name -->` ... `<!-- /bench:name -->` holds generated Markdown for GitHub readers
    // (summary bullets, full tables); on the site the charts and their table views replace it.
    let skipping: string | null = null;
    tree.children = tree.children.filter((node) => {
      const marker = node.type === 'html' ? /^<!--\s*(\/?)bench:([\w-]+)\s*-->$/.exec(node.value.trim()) : null;
      if (skipping) {
        if (marker && marker[1] === '/' && marker[2] === skipping) skipping = null;
        return false;
      }
      if (marker && marker[1] === '') {
        skipping = marker[2];
        return false;
      }
      return true;
    });

    tree.children = tree.children.map((node) => {
      // `<!-- roadmap:board -->` in the generated Roadmap page is the board
      if (node.type === 'html' && /^<!--\s*roadmap:board\s*-->$/.test(node.value.trim()))
        return { type: 'mdxJsxFlowElement', name: 'RoadmapBoard', attributes: [], children: [] } as unknown as RootContent;
      // `<!-- benchmark:answers -->`, invisible on GitHub, is a chart on the site
      const chart = node.type === 'html' ? /^<!--\s*benchmark:([\w-]+)\s*-->$/.exec(node.value.trim())?.[1] : undefined;
      if (chart)
        return {
          type: 'mdxJsxFlowElement',
          name: 'BenchmarkFigure',
          attributes: [{ type: 'mdxJsxAttribute', name: 'chart', value: chart }],
          children: [],
        } as unknown as RootContent;
      if (node.type !== 'html' || !/^<iframe\b/i.test(node.value.trim())) return node;
      const src = /\bsrc="([^"]+)"/.exec(node.value)?.[1];
      const title = /\btitle="([^"]+)"/.exec(node.value)?.[1];
      if (!src) return node;
      return {
        type: 'mdxJsxFlowElement',
        name: 'ToppleEmbed',
        attributes: [
          { type: 'mdxJsxAttribute', name: 'src', value: src },
          ...(title ? [{ type: 'mdxJsxAttribute' as const, name: 'title', value: title }] : []),
          { type: 'mdxJsxAttribute', name: 'inline', value: null },
        ],
        children: [],
      } as unknown as RootContent;
    });
  };
}

function isHomeLink(node: RootContent): boolean {
  return (
    node.type === 'paragraph' &&
    node.children.length === 1 &&
    node.children[0].type === 'link' &&
    /(^|\/)index\.md$/.test(node.children[0].url)
  );
}

/** The guides' folder (docs/), as the build sees it from website/. */
const GUIDES = resolve(process.cwd(), '..', 'docs');

/**
 * Links that point outside the guides: the old reference stubs, and files elsewhere in the repo.
 * `at` is the linking file's path under docs/. A relative link that stays inside docs/ is left for
 * the page's relative-link resolver (createRelativeLink), written from the linking file and starting
 * with ./ or ../, the only form it resolves; one that leaves docs/ goes to the file on GitHub.
 */
function rewriteLink(url: string, at: string): string {
  if (/^[a-z]+:|^#|^\//i.test(url)) return url;
  const reference = /^(?:\.\/)?reference\/([\w-]+)\.md(#.*)?$/.exec(url);
  if (reference) return `/docs/reference/${reference[1]}${reference[2] ?? ''}`;
  const [path, hash = ''] = url.split(/(?=#)/);
  const dir = posix.dirname(at);
  const target = posix.normalize(posix.join(dir, path));
  if (target.startsWith('../')) return `${repoUrl}/blob/${gitConfig.branch}/${target.replace(/^(\.\.\/)+/, '')}${hash}`;
  // the resolver only takes links that start with ./ or ../
  const rel = posix.relative(dir, target) || posix.basename(target);
  return `${rel.startsWith('../') ? rel : `./${rel}`}${hash}`;
}
