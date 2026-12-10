"""Build & size-audit StudyOS CPU sidecar for Tauri externalBin target triple."""

from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parent
TAURI_BIN_DIR = SIDECAR_DIR.parent / "src-tauri" / "binaries"


def detect_target_triple() -> str:
    sys_name = platform.system().lower()
    machine = platform.machine().lower()
    if sys_name == "darwin":
        arch = "aarch64" if machine in {"arm64", "aarch64"} else "x86_64"
        return f"{arch}-apple-darwin"
    if sys_name == "windows":
        arch = "aarch64" if machine in {"arm64", "aarch64"} else "x86_64"
        return f"{arch}-pc-windows-msvc"
    arch = "aarch64" if machine in {"arm64", "aarch64"} else "x86_64"
    return f"{arch}-unknown-linux-gnu"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build StudyOS PyInstaller CPU sidecar")
    parser.add_argument("--target", default=detect_target_triple())
    args = parser.parse_args(argv)

    spec_path = SIDECAR_DIR / "studyos-sidecar.spec"
    dist_dir = SIDECAR_DIR / "dist"
    work_dir = SIDECAR_DIR / "build"

    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--distpath",
            str(dist_dir),
            "--workpath",
            str(work_dir),
            str(spec_path),
        ],
        check=True,
    )

    ext = ".exe" if "windows" in args.target else ""
    built_bin = dist_dir / f"studyos-sidecar{ext}"
    if not built_bin.is_file():
        raise FileNotFoundError(f"Expected PyInstaller binary at {built_bin}")

    TAURI_BIN_DIR.mkdir(parents=True, exist_ok=True)
    dest_bin = TAURI_BIN_DIR / f"studyos-sidecar-{args.target}{ext}"
    shutil.copy2(built_bin, dest_bin)
    size_mb = dest_bin.stat().st_size / (1024 * 1024)
    print(f"Sidecar built: {dest_bin} ({size_mb:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
