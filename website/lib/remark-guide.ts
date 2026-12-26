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
 * body; the sidebar replaces the link home. Frontmatter written in a file always wins.
 */
export function remarkGuide({ titles = {} }: { titles?: Record<string, string> } = {}) {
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

    visit(tree, 'link', (node) => {
      node.url = rewriteLink(node.url);
    });

    // Raw HTML is not rendered in .md pages; an embedded scene becomes the ToppleEmbed component.
    tree.children = tree.children.map((node) => {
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

/** Links that point outside the guides: the old reference stubs, and files elsewhere in the repo. */
function rewriteLink(url: string): string {
  if (/^[a-z]+:|^#|^\//i.test(url)) return url;
  const reference = /^(?:\.\/)?reference\/([\w-]+)\.md(#.*)?$/.exec(url);
  if (reference) return `/docs/reference/${reference[1]}${reference[2] ?? ''}`;
  if (url.startsWith('../')) return `${repoUrl}/blob/${gitConfig.branch}/${url.replace(/^(\.\.\/)+/, '')}`;
  return url;
}
