# StudyOS — Phase 8 Embedding Model Comparison (`bge-base` vs `bge-small`)

Measured across isolated subprocess runs on the 12-question Phase 7 university dataset (`CS301` Automata Theory + `CS401` Machine Learning across PDF, PPTX, DOCX, TXT) and 100 concurrent student queries.

## 1. Hybrid Retrieval Quality & Accuracy

| Model | Dim | Hybrid R@3 | Hybrid R@5 | Precision@3 | MRR@5 | Unit Acc | Topic Acc | Citation Acc | Cross-Course Leak |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `BAAI/bge-base-en-v1.5` | 768 | 1.0 | 1.0 | 0.333 | 0.958 | 1.0 | 1.0 | 1.0 | 0.0 |
| `BAAI/bge-small-en-v1.5` | 384 | 1.0 | 1.0 | 0.333 | 0.958 | 1.0 | 1.0 | 1.0 | 0.0 |

## 2. Vector-Only Retrieval Comparison (Pure Dense Signal)

| Model | Dim | Vector R@3 | Vector R@5 | Vector MRR@5 | Vector Citation Acc |
|---|---:|---:|---:|---:|---:|
| `BAAI/bge-base-en-v1.5` | 768 | 1.0 | 1.0 | 0.958 | 1.0 |
| `BAAI/bge-small-en-v1.5` | 384 | 1.0 | 1.0 | 0.958 | 1.0 |

## 3. Compute, Latency, Ingestion Speed & RAM Footprint

| Model | Dim | Cold Model Load (ms) | Docs Ingestion (ms) | Doc Embed (ms) | Query Embed Mean / P95 (ms) | Hybrid Cold P95 (ms) | Hybrid Warm P95 (ms) | 100-Concurrent P95 (ms) | Process CPU Time (ms) | Peak RSS (MB) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `BAAI/bge-base-en-v1.5` | 768 | 4770.5 | 772.3 | 122.1 | 13.58 / 15.46 | 22.6 | 7.4 | 327.2 | 4658.7 | 933.7 |
| `BAAI/bge-small-en-v1.5` | 384 | 3855.5 | 672.7 | 78.7 | 11.83 / 16.76 | 22.5 | 7.1 | 334.7 | 4721.5 | 885.7 |

## 4. Decision & Engineering Summary

- **Selected Canonical Default:** **Adopt `BAAI/bge-small-en-v1.5` (384d) as canonical shared-library default**
- **Vector Index Footprint Reduction:** `768d -> 384d` (50% smaller pgvector index & storage per chunk)
- **Model Load Time Change:** `4770.5 ms` -> `3855.5 ms`
- **Process Peak RSS Change:** `933.7 MB` -> `885.7 MB`
- **Query Embed Mean Latency Change:** `13.58 ms` -> `11.83 ms`
- Both models remain registered in `embedding_models` with explicit dimension, normalization, chunking config, and pipeline version tracking; never mix embeddings from different dimensions without explicit re-indexing or model validation.
