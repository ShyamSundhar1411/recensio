import type { Metadata } from 'next';
import { appName, ogImage, siteUrl } from './shared';

/** An absolute URL on the site, with the trailing slash the static export serves pages at. */
export function absoluteUrl(path: string): string {
  const clean = path.replace(/^\/+|\/+$/g, '');
  return clean ? `${siteUrl}/${clean}/` : `${siteUrl}/`;
}

/** Short summaries get a line of context, so a search result says what the site is. */
function metaDescription(description: string): string {
  const text = description.trim();
  if (text.length >= 110) return text;
  return `${text} Recensio docs: versioned, point-in-time retrieval for RAG in Python.`.trim();
}

/**
 * Per-page metadata: description, canonical link, Open Graph and Twitter card. Next.js replaces
 * (does not merge) a parent's openGraph and twitter objects, so each page sets them in full.
 */
export function pageMetadata({
  title,
  description,
  path,
  type = 'article',
}: {
  title: string;
  description: string;
  path: string;
  type?: 'website' | 'article';
}): Metadata {
  const url = absoluteUrl(path);
  const desc = metaDescription(description);
  const image = { url: `${siteUrl}/${ogImage}`, width: 1200, height: 630, alt: `${appName}: ${title}` };
  return {
    description: desc,
    alternates: { canonical: url },
    openGraph: { type, siteName: appName, url, title, description: desc, images: [image], locale: 'en_US' },
    twitter: { card: 'summary_large_image', title, description: desc, images: [image.url] },
  };
}
