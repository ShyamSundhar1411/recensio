# slot_vs_dense

1200 questions over 40 plans (200 versions), seed 7, embedder BAAI/bge-small-en-v1.5, recensio 0.5.0, Python 3.12.13, Darwin arm64.

Exact: the answer is the true value. Drift: a number that is not it. Other plan: the answer came from another plan's document.

| System | Exact | Drift | Other plan | Exact, lexicon phrasing | Exact, other phrasing | p50 ms |
|---|---|---|---|---|---|---|
| dense | 91.5% | 8.5% | 0.0% | 97.7% | 85.3% | 5.585 |
| hybrid | 64.1% | 29.2% | 0.0% | 61.2% | 67.0% | 5.901 |
| dense + slots | 92.7% | 7.3% | 0.0% | 100.0% | 85.3% | 6.21 |
| hybrid + slots | 83.5% | 16.5% | 0.0% | 100.0% | 67.0% | 6.439 |
| get_slot | 100.0% | 0.0% | 0.0% | 100.0% | 100.0% | 0.003 |
