import type { MetadataRoute } from 'next';
import { absoluteUrl } from '@/lib/metadata';
import { source } from '@/lib/source';

// Written to out/sitemap.xml by the static export.
export const dynamic = 'force-static';

export default function sitemap(): MetadataRoute.Sitemap {
  const pages = source.getPages().map((page) => ({
    url: absoluteUrl(page.url),
    changeFrequency: 'weekly' as const,
    priority: page.url.startsWith('/docs/reference/') ? 0.5 : 0.8,
  }));
  return [{ url: absoluteUrl('/'), changeFrequency: 'weekly', priority: 1 }, ...pages];
}
