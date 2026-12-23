# Development

> Tests, tooling and releases.
>
> [← Back to the README](../README.md)

## Development

```bash
uv sync                      # installs the dev tools too
uv run pytest                # runs the test suite
uv run --extra chroma python examples/overlay_chroma.py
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

No other performance figures are claimed yet. The roadmap's evaluation
harness is where they will come from.

Versioning is semantic, starting at 0.1.0. To release a version:

1. Bump `version` in `pyproject.toml` and `__version__` in
   `src/recensio/__init__.py`.
2. Add a `CHANGELOG.md` entry.
3. Tag `vX.Y.Z`.

While the version is below 1.0, a breaking change to the record metadata
schema or to the store tables bumps the minor version.
