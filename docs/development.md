# Development

> Tests, tooling and releases.
>
> [← Home](index.md)

## Development

```bash
uv sync                      # installs the dev tools too
uv run pytest                # runs the test suite
uv run --with chromadb python examples/overlay_chroma.py
pre-commit run --all-files   # flake8, isort (black profile), black
```

**Testing.** The suite is plain pytest with `asyncio_mode = "auto"`. It
covers:

- the DAG: branches, three-way merges and conflicts;
- withdrawal and bitemporal `known_at`;
- scope overlays and their isolation;
- the minimality of the set difference;
- retrieval: exact ranking, paraphrase through the dense channel, and
  superseded text never returned;
- sinks and their idempotency, and the SQL store and edge table;
- compaction, the archive and restore;
- the FastAPI router and the LangChain adapter.

The live Chroma test is skipped unless `chromadb` is installed.

**Measured** on an Apple M5 with Python 3.12, `uv run pytest -q
--durations=3`:

- The whole suite (66 tests) runs in about 0.5 s. The slowest test, the
  SQLAlchemy store on SQLite, takes 0.08 s.
- `test_snapshots_bound_the_materialise_walk` publishes 300 versions with
  `snapshot_every=25`. It asserts that materialising any of them walks at
  most 26 versions back, to the nearest snapshot.

Search overhead, ingestion throughput and scaling to 100k records are
measured by `benchmarks/perf/run.py`; see [Performance](performance.md) for
the method, the machine and the results.

Versioning is semantic, starting at 0.1.0. To release a version:

1. Bump `version` in `pyproject.toml` and `__version__` in
   `src/recensio/__init__.py`.
2. Add a `CHANGELOG.md` entry: `## [X.Y.Z] - YYYY-MM-DD`, a one-line
   headline (`> ...`), then `### Why` (the reason for the release),
   `### API changes` (public names and signatures added, changed or removed,
   or "None") and `### Changes`. `tests/test_changelog.py` enforces it, and
   the docs site's changelog page builds its release timeline from these
   entries (`website/scripts/changelog.mjs`).
3. Tag `vX.Y.Z` and push the tag. The `publish` workflow checks that the tag
   matches the package version, builds the wheel and source archive, and
   uploads them to PyPI with trusted publishing (no stored token). PyPI never
   accepts the same version twice, so a mistake means a new version.

While the version is below 1.0, a breaking change to the record metadata
schema or to the store tables bumps the minor version.

## Docs site

The site is a [Fumadocs](https://fumadocs.dev) app in `website/` (Next.js,
exported as static files, built with [Bun](https://bun.sh)). The guides are
these `docs/*.md` files; the API reference is generated from the docstrings.

```bash
uv run --no-project --with griffe python website/scripts/gen_api.py   # API pages
cd website && bun install && bun run dev                               # http://localhost:3210/recensio
```

`bun run build` writes the static site to `website/out`; the docs workflow
builds and deploys it to GitHub Pages on every push to `master`. A guide's
title and summary come from its `# Heading` and the blockquote under it.
New guides appear in the sidebar before Development; to place one, add it to
the page list in `website/lib/source.ts`.
