# StudyOS

**Your Academic Knowledge Layer for AI.**

StudyOS is an open-source, model-independent academic knowledge infrastructure platform that organizes university study materials into structured, searchable knowledge bases exposed to external AI applications (ChatGPT, Claude, Gemini, IDE agents) via Remote MCP (Streamable HTTP).

## Architecture Overview

- **Backend:** Python, FastAPI, Pydantic, SQLAlchemy (async), Alembic
- **Database:** PostgreSQL 16 + `pgvector` + PostgreSQL Full-Text Search (`tsvector`)
- **Frontend:** React, Vite, TypeScript, Tailwind CSS, shadcn/ui-patterned components
- **MCP Server (Phase 4):** Python MCP SDK over Streamable HTTP

See [docs/architecture/phase_0_architecture.md](docs/architecture/phase_0_architecture.md) for the complete architecture, database schema, API contracts, and MCP schemas.

## Quick Start (Local Development)

### 1. Environment Configuration
Copy `.env.example` to `.env` and update secrets (`JWT_SECRET`, database credentials):
```bash
cp .env.example .env
```

### 2. PostgreSQL + pgvector
Ensure PostgreSQL 16 with `pgvector` is running (either via `docker compose up -d postgres` or local Homebrew `postgresql@16`), with databases `studyos` and `studyos_test` created and extensions `pgcrypto`, `vector`, and `pg_trgm` enabled.

### 3. Backend Setup & Migrations
```bash
cd backend
uv venv --python 3.13
uv pip install -e ".[dev]"
.venv/bin/alembic upgrade head
.venv/bin/python -m app.cli seed-admin --email admin@bennett.edu.in --name "Admin" --password "YourStrongPassword!"
.venv/bin/python -m app.cli seed-demo-hierarchy
.venv/bin/uvicorn app.main:app --reload --port 8000
```

In a separate terminal, start the background document ingestion worker:
```bash
cd backend
.venv/bin/python -m app.worker
```

### 4. Frontend Setup
```bash
cd frontend
npm install
npm run dev
```

### 5. Running Tests & Lints
```bash
# Backend
cd backend && .venv/bin/ruff check app tests && .venv/bin/pytest -v

# Frontend
cd frontend && npm run build && npm test
```
