import { source } from '@/lib/source';
import { createFromSource } from 'fumadocs-core/search/server';

export const revalidate = false;

// Exported as a static file at build time; the search dialog loads it and searches in the browser.
export const { staticGET: GET } = createFromSource(source, { language: 'english' });
