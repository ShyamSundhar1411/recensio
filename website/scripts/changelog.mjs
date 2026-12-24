// Copies ../CHANGELOG.md to ../docs/changelog.md (gitignored) so the site shows the
// repository's one changelog as a guide page. Run before dev and build (see package.json).
import { copyFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
copyFileSync(join(root, 'CHANGELOG.md'), join(root, 'docs', 'changelog.md'));
