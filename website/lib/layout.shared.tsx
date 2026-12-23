import type { BaseLayoutProps } from 'fumadocs-ui/layouts/shared';
import { Logo } from '@/components/logo';
import { appName, repoUrl } from './shared';

export function baseOptions(): BaseLayoutProps {
  return {
    nav: {
      title: (
        // the hourglass mark beside the full name, sized to the capitals
        <span className="inline-flex items-center gap-[0.42em] text-[17px] font-semibold tracking-tight" aria-label={appName}>
          <Logo className="size-[0.86em] translate-y-[-0.03em]" />
          <span aria-hidden>Recensio</span>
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
