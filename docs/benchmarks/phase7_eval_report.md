# StudyOS — Phase 7 Retrieval & Concurrency Evaluation Report

- **Ingestion Time (5 multi-format docs):** `6135.1 ms`
- **Embedding Generation Time (`BAAI/bge-base-en-v1.5`):** `117.7 ms`
- **Query Embedding Cache Stats:** hits=`112`, misses=`26`, hit_rate=`0.8116`
- **MCP Sample Context Envelope Length (`max_chars=4000`):** `4453 chars`

## Retrieval Quality Comparison (12 University Questions)

| Mode | Recall@3 | Recall@5 | Precision@3 | MRR@5 | Unit Acc | Topic Acc | Citation Acc | Cross-Course Leak | Cold P95 (ms) | Warm P95 (ms) |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| vector_only | 1.0 | 1.0 | 0.333 | 0.958 | 1.0 | 1.0 | 1.0 | 0.0 | 30.9 | 7.8 |
| fts_only | 0.917 | 0.917 | 0.306 | 0.917 | 1.0 | 1.0 | 0.917 | 0.0 | 6.8 | 6.6 |
| hybrid | 1.0 | 1.0 | 0.333 | 0.958 | 1.0 | 1.0 | 1.0 | 0.0 | 32.1 | 7.8 |

## Concurrent Request Load Test

- **Concurrent Requests:** `100` (`100` succeeded / 0 errors)
- **Total Wall Time:** `330.9 ms`
- **P50 / P95 / Max Latency:** `240.4 ms` / `318.0 ms` / `319.2 ms`
