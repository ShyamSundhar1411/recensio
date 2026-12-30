'use client';

import { use, useId, useSyncExternalStore } from 'react';

/**
 * A Mermaid diagram, rendered in the browser (the Fumadocs guide's component). ```mermaid code
 * blocks in the guides become this component through remarkMdxMermaid. It follows the theme.
 */
export function Mermaid({ chart }: { chart: string }) {
  // false on the server and during hydration
  const isClient = useSyncExternalStore(
    () => () => {},
    () => true,
    () => false,
  );

  if (!isClient) return null;
  return <MermaidContent chart={chart} />;
}

const cache = new Map<string, Promise<unknown>>();

function cachePromise<T>(key: string, setPromise: () => Promise<T>): Promise<T> {
  const cached = cache.get(key);
  if (cached) return cached as Promise<T>;
  const promise = setPromise();
  cache.set(key, promise);
  return promise;
}

function subscribeTheme(onChange: () => void) {
  const observer = new MutationObserver(onChange);
  observer.observe(document.documentElement, { attributeFilter: ['class'] });
  return () => observer.disconnect();
}

function MermaidContent({ chart }: { chart: string }) {
  const id = useId();
  const dark = useSyncExternalStore(
    subscribeTheme,
    () => document.documentElement.classList.contains('dark'),
    () => false,
  );
  // after the page's fonts load: Mermaid sizes boxes and labels by measuring text, and text
  // measured in the fallback font overflows once the real one arrives
  const { default: mermaid } = use(
    cachePromise('mermaid', () => document.fonts.ready.then(() => import('mermaid'))),
  );

  mermaid.initialize({
    startOnLoad: false,
    securityLevel: 'loose',
    // the page's real font: Mermaid measures text in the font it is given, and "inherit" is not
    // one, so boxes were sized for a fallback and the text overflowed them
    fontFamily: getComputedStyle(document.body).fontFamily,
    theme: 'base',
    themeVariables: dark
      ? {
          darkMode: true,
          background: '#141418',
          primaryColor: '#1d1d23',
          primaryTextColor: '#ecebe6',
          primaryBorderColor: '#ee5c27',
          lineColor: '#9a9890',
          secondaryColor: '#24242b',
          tertiaryColor: '#18181d',
          clusterBkg: '#18181d',
          clusterBorder: '#34343d',
        }
      : {
          background: '#ffffff',
          primaryColor: '#fff4ec',
          primaryTextColor: '#16161a',
          primaryBorderColor: '#ee5c27',
          lineColor: '#6d6b66',
          secondaryColor: '#f6efe9',
          tertiaryColor: '#fbf9f5',
          clusterBkg: '#fbf9f5',
          clusterBorder: '#e1ddd3',
        },
  });

  const { svg, bindFunctions } = use(
    cachePromise(`${chart}-${dark}`, () =>
      mermaid.render(`m${id.replace(/[^a-zA-Z0-9]/g, '')}${dark ? 'd' : 'l'}`, chart.replaceAll('\\n', '\n')),
    ),
  );

  return (
    <div
      className="not-prose my-6 flex justify-center overflow-x-auto [&_svg]:max-w-full"
      ref={(container) => {
        if (container) bindFunctions?.(container);
      }}
      dangerouslySetInnerHTML={{ __html: svg }}
    />
  );
}
