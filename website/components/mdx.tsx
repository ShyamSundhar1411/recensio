import defaultMdxComponents from 'fumadocs-ui/mdx';
import type { MDXComponents } from 'mdx/types';
import { BenchmarkFigure } from '@/components/bench/charts';
import { Mermaid } from '@/components/mermaid';
import { ToppleEmbed } from '@/components/topple-embed';

export function getMDXComponents(components?: MDXComponents) {
  return {
    ...defaultMdxComponents,
    BenchmarkFigure,
    Mermaid,
    ToppleEmbed,
    ...components,
  } satisfies MDXComponents;
}

export const useMDXComponents = getMDXComponents;

declare global {
  type MDXProvidedComponents = ReturnType<typeof getMDXComponents>;
}
