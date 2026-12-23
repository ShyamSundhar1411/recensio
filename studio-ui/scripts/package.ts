// Copy the static export into the Python package: src/recensio/studio/static.
import { cpSync, existsSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));

const out = join(here, "..", "out");
const target = join(here, "..", "..", "src", "recensio", "studio", "static");
if (!existsSync(join(out, "index.html"))) throw new Error("run `bun run build` first: no out/index.html");
rmSync(target, { recursive: true, force: true });
cpSync(out, target, { recursive: true });
writeFileSync(join(target, "BUILT_FROM.txt"), "Built from studio-ui/ with `bun run build:package`. Do not edit.\n");
console.log(`copied ${out} -> ${target}`);
