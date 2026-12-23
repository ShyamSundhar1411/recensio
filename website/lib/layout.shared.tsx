import type { BaseLayoutProps } from 'fumadocs-ui/layouts/shared';
import { Logo } from '@/components/logo';
import { appName, repoUrl } from './shared';

export function baseOptions(): BaseLayoutProps {
  return {
    nav: {
      title: (
        // the mark is the R of the name, as in the banner
        <span className="inline-flex items-center text-[17px] font-semibold tracking-tight" aria-label={appName}>
          <Logo className="-mr-[0.08em] size-[1.3em]" />
          <span aria-hidden>ecensio</span>
        </span>
      ),
    },
    githubUrl: repoUrl,
    links: [
      { text: 'Docs', url: '/docs', active: 'nested-url' },
      { text: 'API', url: '/docs/reference/ledger', active: 'nested-url' },
      {
        text: 'Changelog',
        url: `${repoUrl}/blob/master/CHANGELOG.md`,
        external: true,
      },
    ],
  };
}
