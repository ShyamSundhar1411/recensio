import type { Metadata, Viewport } from 'next';
import { IBM_Plex_Mono, IBM_Plex_Sans } from 'next/font/google';
import { Provider } from '@/components/provider';
import { appName, asset, siteDescription, siteUrl, tagline } from '@/lib/shared';
import './global.css';

// IBM Plex for text and code, as on the sibling sites.
const plex = IBM_Plex_Sans({ variable: '--font-plex', subsets: ['latin'], weight: ['400', '500', '600'] });
const plexMono = IBM_Plex_Mono({ variable: '--font-plex-mono', subsets: ['latin'], weight: ['400', '500'] });

// Search-engine ownership tokens, set at build time (repository variables in the docs workflow):
// the content of Google Search Console's and Bing Webmaster Tools' HTML meta tag.
const google = process.env.GOOGLE_SITE_VERIFICATION?.trim();
const bing = process.env.BING_SITE_VERIFICATION?.trim();

export const metadata: Metadata = {
  metadataBase: new URL(`${siteUrl}/`),
  // "A temporal knowledge base for AI agents." -> "Recensio: a temporal knowledge base for AI agents"
  title: {
    default: `${appName}: ${tagline.charAt(0).toLowerCase()}${tagline.slice(1).replace(/\.$/, '')}`,
    template: `%s · ${appName}`,
  },
  description: siteDescription,
  applicationName: appName,
  keywords: [
    'RAG',
    'retrieval-augmented generation',
    'bitemporal',
    'point-in-time retrieval',
    'document versioning',
    'vector store',
    'Python',
    'MCP',
    'AI agents',
  ],
  icons: { icon: { url: asset('logo.svg'), type: 'image/svg+xml' } },
  ...(google || bing
    ? {
        verification: {
          ...(google ? { google } : {}),
          ...(bing ? { other: { 'msvalidate.01': bing } } : {}),
        },
      }
    : {}),
};

export const viewport: Viewport = {
  themeColor: [
    { media: '(prefers-color-scheme: dark)', color: '#0e0e11' },
    { media: '(prefers-color-scheme: light)', color: '#f5f3ee' },
  ],
};

export default function Layout({ children }: LayoutProps<'/'>) {
  return (
    <html lang="en" className={`${plex.variable} ${plexMono.variable}`} suppressHydrationWarning>
      <body className="flex min-h-screen flex-col">
        <Provider>{children}</Provider>
      </body>
    </html>
  );
}
