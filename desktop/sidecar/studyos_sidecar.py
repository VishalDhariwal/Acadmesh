"""Lean CPU-only StudyOS Desktop sidecar entrypoint (no PyTorch / CUDA / Postgres)."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
from pathlib import Path

os.environ.setdefault("STUDYOS_SIDECAR", "1")

_REPO_ROOT = Path(__file__).resolve().parents[2]
_BACKEND_DIR = _REPO_ROOT / "backend"
if _BACKEND_DIR.is_dir() and str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="StudyOS Desktop CPU Sidecar")
    subparsers = parser.add_subparsers(dest="command", required=True)

    srv = subparsers.add_parser("local-serve", help="Run local HTTP + Streamable HTTP MCP")
    srv.add_argument("--kb-dir", default=None)
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8765)
    srv.add_argument("--catalog-url", default=None)

    stdio = subparsers.add_parser("local-mcp-stdio", help="Run local stdio MCP server")
    stdio.add_argument("--kb-dir", default=None)

    subparsers.add_parser("audit-imports", help="Verify heavy ML/DB deps are not loaded")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "audit-imports":
        from app.local_app import create_local_app  # noqa: F401
        from app.local_mcp import create_local_mcp_server  # noqa: F401

        forbidden = ["torch", "sentence_transformers", "transformers", "psycopg", "asyncpg"]
        loaded_forbidden = [m for m in forbidden if m in sys.modules]
        print(
            json.dumps(
                {
                    "status": "ok" if not loaded_forbidden else "warning",
                    "loaded_forbidden": loaded_forbidden,
                },
                indent=2,
            )
        )
        return 0 if not loaded_forbidden else 1

    if args.command == "local-serve":
        import uvicorn

        from app.local_app import create_local_app

        app = create_local_app(kb_dir=args.kb_dir, catalog_url=args.catalog_url)
        uvicorn.run(app, host=args.host, port=args.port, log_level="info")
        return 0

    if args.command == "local-mcp-stdio":
        logging.basicConfig(stream=sys.stderr, level=logging.WARNING, force=True)
        from app.local_mcp import create_local_mcp_server

        server = create_local_mcp_server(kb_dir=args.kb_dir)
        asyncio.run(server.run_stdio_async())
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
