# Storage growth

> Snapshots, pins, compaction, archive and tiers.
>
> [← Back to the README](../README.md)

## Storage growth

Because versions are diffs, storage grows with the size of the changes, not
the number of versions. For long histories, Recensio adds the following.

- **Snapshots**: a full copy of the state every `snapshot_every` versions or
  `snapshot_ops` ops. Materialising a version walks back only to the nearest
  snapshot.
- **Pins**: `await ledger.pin(version_id, reason, ref)` marks a version that a
  recorded decision relied on. Pinned versions are never compacted.
- **Compaction**: `await ledger.compact(RetentionPolicy(...), dry_run=True)`
  returns a `CompactionPlan`: what it would squash and archive, purge counts,
  and the bytes and rows it would free. `dry_run=False, archive="kb.jsonl"`
  applies the plan. Compaction:
  - squashes runs of unpinned versions that share an effective date;
  - removes old drafts and withdrawn leaves;
  - garbage-collects orphaned segments.

  It never changes what `resolve(date)` returns. "As known at" questions
  inside a squashed range come back with `compacted=True`.
- **Archive**: removed history is first written to a hash-chained JSONL file.
  `await ledger.restore(path)` verifies the chain and puts the history back.
- **Tiers**:
  - hot: the vector index;
  - warm: the store, still resolvable;
  - cold: the archive.

  Records superseded long ago and not retrieved or cited recently leave the
  hot index (`evict`). Count usage with `ledger.touch(...)`; `flush_usage()`
  writes the counts in batches.
- **Stats**: `await ledger.stats()` reports per document, with a weekly growth
  rate. `StorageThresholds` and an `on_alert` hook raise `StorageAlert`s.
