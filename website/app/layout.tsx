import type { Metadata, Viewport } from 'next';
import { IBM_Plex_Mono, IBM_Plex_Sans } from 'next/font/google';
import { Provider } from '@/components/provider';
import { appName, asset, description, siteUrl, tagline } from '@/lib/shared';
import './global.css';

// IBM Plex for text and code, as on the sibling sites.
const plex = IBM_Plex_Sans({ variable: '--font-plex', subsets: ['latin'], weight: ['400', '500', '600'] });
const plexMono = IBM_Plex_Mono({ variable: '--font-plex-mono', subsets: ['latin'], weight: ['400', '500'] });

export const metadata: Metadata = {
  metadataBase: new URL(`${siteUrl}/`),
  title: { default: `${appName}: ${tagline.replace(/\.$/, '').toLowerCase()}`, template: `%s · ${appName}` },
  description: `${tagline} ${description}`,
  applicationName: appName,
  icons: { icon: { url: asset('logo.svg'), type: 'image/svg+xml' } },
  openGraph: { type: 'website', siteName: appName, title: appName, description: tagline },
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
