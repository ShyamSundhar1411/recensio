import { asset } from '@/lib/shared';

/** The R mark, copied from docs/assets/logo.svg into public/ before each build. */
export function Logo({ className }: { className?: string }) {
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={asset('logo.svg')} alt="" aria-hidden className={className} />;
}
