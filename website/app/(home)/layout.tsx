import { Instrument_Serif } from 'next/font/google';
import { HomeLayout } from 'fumadocs-ui/layouts/home';
import { baseOptions } from '@/lib/layout.shared';

// a serif for the landing page's display type only; the docs keep IBM Plex
const serif = Instrument_Serif({ variable: '--font-rc-serif', subsets: ['latin'], weight: '400', style: ['normal', 'italic'] });

export default function Layout({ children }: LayoutProps<'/'>) {
  const base = baseOptions();
  return (
    // the nav floats over the hero's sky until the page scrolls; its width matches the page's content
    <HomeLayout
      {...base}
      nav={{ ...base.nav, transparentMode: 'top' }}
      className={`rc-home ${serif.variable} [--fd-layout-width:1172px]`}
    >
      {children}
    </HomeLayout>
  );
}
