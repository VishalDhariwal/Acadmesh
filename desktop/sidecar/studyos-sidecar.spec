# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for lean CPU-only StudyOS Desktop sidecar (NO PyTorch / CUDA / Postgres)."""

from pathlib import Path

SPEC_DIR = Path(SPECPATH).resolve()
REPO_ROOT = SPEC_DIR.parents[1]
BACKEND_DIR = REPO_ROOT / "backend"

EXCLUDES = [
    "torch",
    "torchvision",
    "torchaudio",
    "sentence_transformers",
    "transformers",
    "scipy",
    "psycopg",
    "psycopg2",
    "asyncpg",
    "pgvector",
    "alembic",
    "triton",
    "nvidia",
    "tkinter",
    "matplotlib",
    "pytest",
]

a = Analysis(
    [str(SPEC_DIR / "studyos_sidecar.py")],
    pathex=[str(BACKEND_DIR)],
    binaries=[],
    datas=[],
    hiddenimports=[
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.lifespan.on",
        "onnxruntime",
        "tokenizers",
        "rapidocr_onnxruntime",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=EXCLUDES,
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="studyos-sidecar",
    debug=False,
    bootloader_ignore_signals=False,
    strip=True,
    upx=False,
    console=True,
)
