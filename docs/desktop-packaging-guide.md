# StudyOS Desktop Cross-Platform Packaging Guide

StudyOS Desktop packages the React + Vite frontend inside **Tauri v2**, backed by a lean CPU-only Python sidecar (`studyos-sidecar`).

---

## 1. Lean Sidecar Architecture (Zero PyTorch / Zero Docker / Zero Postgres)

- **Entrypoint:** `desktop/sidecar/studyos_sidecar.py`
- **PyInstaller Spec:** `desktop/sidecar/studyos-sidecar.spec`
- **Included:** `FastAPI`, `Uvicorn`, `mcp`, `onnxruntime`, `tokenizers`, `numpy`, `pymupdf`, `python-pptx`, `python-docx`, `rapidocr-onnxruntime`, `sqlite3` (stdlib).
- **Explicitly Excluded:** `torch`, `torchvision`, `sentence_transformers`, `transformers`, `scipy`, `psycopg`, `asyncpg`, `pgvector`, `cuda`, `triton`.
- **Lazy Model Download:** `BAAI/bge-small-en-v1.5` ONNX (`model.onnx` + `tokenizer.json`) is **not** embedded inside `.dmg`/`.msi` installers; instead it is downloaded on first launch or via `POST /local/models/ensure` into OS app-data (`MODEL_CACHE_DIR`) with SHA-256 verification.

Audit sidecar imports anytime:

```bash
python desktop/sidecar/studyos_sidecar.py audit-imports
```

---

## 2. macOS Packaging (`.dmg` — Apple Silicon `aarch64` & Intel `x86_64`)

1. Build sidecar:
   ```bash
   python desktop/sidecar/build_sidecar.py --target aarch64-apple-darwin
   ```
2. Build frontend & Tauri app:
   ```bash
   VITE_STUDYOS_RUNTIME=desktop npm --prefix frontend run build
   npm --prefix desktop run build
   ```
3. **Code Signing & Gatekeeper Notes:**
   - For GitHub Releases distribution, configure Apple Developer ID secrets (`APPLE_CERTIFICATE`, `APPLE_SIGNING_IDENTITY`, `APPLE_ID`, `APPLE_PASSWORD`, `APPLE_TEAM_ID`) in `.github/workflows/desktop-release.yml`.
   - For unsigned local test builds on macOS, clear quarantine before opening if Gatekeeper prompts:
     ```bash
     xattr -cr /Applications/StudyOS.app
     ```

---

## 3. Windows Packaging (`.msi` & NSIS `.exe` — `x86_64-pc-windows-msvc`)

1. Build sidecar:
   ```powershell
   python desktop/sidecar/build_sidecar.py --target x86_64-pc-windows-msvc
   ```
2. Build frontend & Tauri installer:
   ```powershell
   $env:VITE_STUDYOS_RUNTIME="desktop"
   npm --prefix frontend run build
   npm --prefix desktop run build
   ```
3. **Prerequisites & SmartScreen Notes:**
   - **WebView2:** Tauri v2 embeds the Microsoft Edge WebView2 Evergreen Bootstrapper automatically; Windows 11 includes WebView2 out of the box.
   - **Visual C++ Runtime:** `onnxruntime` and `PyMuPDF` wheels require Microsoft Visual C++ 2015–2022 Redistributable (`vc_redist.x64.exe`), already present on most Windows 10/11 machines.
   - **SmartScreen / Code Signing:** Unsigned `.msi`/`.exe` installers trigger Windows Defender SmartScreen ("More info -> Run anyway") unless signed with an EV/OV Authenticode certificate in CI.
