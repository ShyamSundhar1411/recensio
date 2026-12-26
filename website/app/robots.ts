import type { MetadataRoute } from 'next';
import { siteUrl } from '@/lib/shared';

// Written to out/robots.txt. Crawlers read robots.txt only at a host's root, so on a GitHub Pages
// project site this copy is informative; the sitemap is submitted to search consoles directly.
export const dynamic = 'force-static';

export default function robots(): MetadataRoute.Robots {
  return {
    rules: { userAgent: '*', allow: '/' },
    sitemap: `${siteUrl}/sitemap.xml`,
  };
}
