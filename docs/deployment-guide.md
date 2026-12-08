# StudyOS Production Deployment Guide (Hundreds of Students)

## 1. Recommended Topology & Sizing

Target workload: **200–1,000+ students** (~50–150 concurrent active MCP sessions during exam weeks).

| Component | Recommended Sizing | Role |
|---|---|---|
| `studyos-postgres` | 4 vCPU, 8–16 GB RAM, NVMe SSD (`pgvector >= 0.7`) | Metadata, `pgvector` HNSW indexes, `tsvector` FTS, job queue |
| `studyos-api` | 2–4 Uvicorn workers (4–8 vCPU, 8–16 GB RAM host) | FastAPI REST API + stateless Streamable HTTP MCP + query embedding LRU cache |
| `studyos-worker` | 1–2 worker processes | Background PDF/PPTX/DOCX/TXT ingestion, selective OCR, batch BGE embeddings |
| `studyos-frontend` | Nginx serving static React SPA | Admin & Contributor dashboard + MCP token portal |
| `studyos-caddy` | Caddy 2 (`--profile prod`) | Automatic HTTPS (Let's Encrypt), compression, edge headers, `flush_interval -1` for SSE/MCP |

---

## 2. Database Connection Pool Sizing Math

Ensure total backend connections stay strictly below PostgreSQL `max_connections` (default `100`):

$$\text{Max DB Conns} = (\text{API workers} \times (\text{DB\_POOL\_SIZE} + \text{DB\_MAX\_OVERFLOW})) + (\text{Worker replicas} \times 4)$$

Example safe configuration for 3 Uvicorn workers + 2 ingestion workers:
- `DB_POOL_SIZE=15`, `DB_MAX_OVERFLOW=5` → $(3 \times 20) + (2 \times 4) = 68 < 100$.
- When scaling past 4 API workers, front PostgreSQL with **PgBouncer** (`pool_mode = transaction`).

---

## 3. Production Environment Checklist

1. Generate a strong JWT secret:
   ```bash
   openssl rand -hex 32
   ```
2. Set production values in `.env`:
   ```env
   APP_ENV=production
   PUBLIC_BASE_URL=https://studyos.your-university.edu
   STUDYOS_DOMAIN=studyos.your-university.edu
   CORS_ORIGINS=https://studyos.your-university.edu
   MCP_ALLOWED_HOSTS=studyos.your-university.edu
   ALLOWED_EMAIL_DOMAINS=bennett.edu.in
   STORAGE_BACKEND=local_fs
   LOCAL_STORAGE_PATH=/app/storage/documents
   RERANKER_ENABLED=false
   ```
3. **Storage Recommendation for Hundreds of Students:** Prefer `STORAGE_BACKEND=local_fs` (persistent mounted volume) or an S3-compatible bucket over `postgres` `BYTEA` once course uploads exceed ~1–2 GB so `pg_dump` backups remain fast and lightweight.
4. **Reranking Recommendation:** Keep `RERANKER_ENABLED=false` on CPU-only hosts under high concurrent student load unless benchmarked latency fits your SLO; hybrid RRF (`BAAI/bge-base-en-v1.5` + PostgreSQL FTS) delivers sub-50ms warm retrieval latency.

---

## 4. Launch & Bootstrap Commands

```bash
docker compose --profile prod up -d --build
docker compose exec api alembic upgrade head
docker compose exec api python -m app.cli seed-admin \
  --email admin@bennett.edu.in \
  --name "StudyOS Admin"
```

---

## 5. Backups & Monitoring

- **Health Probes:** `GET /api/v1/health/live` (process), `GET /api/v1/health/ready` (DB + `pgvector`).
- **Operational Metrics:** `GET /api/v1/health/metrics` (admin auth) for query embedding cache hit rate, DB pool stats, and failed ingestion jobs.
- **Database Backup:** `pg_dump -Fc -U studyos studyos > studyos_$(date +%F).dump` (plus backup of `/app/storage` if using `local_fs`).
