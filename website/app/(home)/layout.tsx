import { HomeLayout } from 'fumadocs-ui/layouts/home';
import { baseOptions } from '@/lib/layout.shared';

export default function Layout({ children }: LayoutProps<'/'>) {
  const base = baseOptions();
  return (
    // the nav floats over the hero's sky until the page scrolls; its width matches the page's content
    <HomeLayout {...base} nav={{ ...base.nav, transparentMode: 'top' }} className="rc-home [--fd-layout-width:1172px]">
      {children}
    </HomeLayout>
  );
}
