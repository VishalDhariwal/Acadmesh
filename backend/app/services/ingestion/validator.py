from __future__ import annotations

import hashlib
import io
import zipfile
from dataclasses import dataclass

import docx
import pptx
import pymupdf as fitz
from charset_normalizer import from_bytes
from fastapi import HTTPException, status

from app.core.config import get_settings

ALLOWED_EXTENSIONS = {"pdf", "pptx", "docx", "txt"}

MIME_BY_EXTENSION = {
    "pdf": "application/pdf",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
}

MAX_ZIP_UNCOMPRESSED_BYTES = 250 * 1024 * 1024


@dataclass(frozen=True)
class ValidatedUpload:
    extension: str
    mime_type: str
    size_bytes: int
    sha256_hash: str
    raw_bytes: bytes


def _validation_error(code: str, message: str, status_code: int = 422) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _check_zip_archive(raw_bytes: bytes, required_member: str, label: str) -> None:
    if not raw_bytes.startswith(b"PK\x03\x04"):
        raise _validation_error("CORRUPTED_FILE", f"Invalid {label} file header")
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            total_uncompressed = sum(info.file_size for info in zf.infolist())
            if total_uncompressed > MAX_ZIP_UNCOMPRESSED_BYTES:
                raise _validation_error("FILE_TOO_LARGE", f"{label} archive exceeds safe size")
            if required_member not in zf.namelist():
                raise _validation_error(
                    "CORRUPTED_FILE", f"Corrupted or unsupported {label} container"
                )
    except HTTPException:
        raise
    except zipfile.BadZipFile as exc:
        raise _validation_error("CORRUPTED_FILE", f"Corrupted {label} archive") from exc


def validate_uploaded_file(*, filename: str, raw_bytes: bytes) -> ValidatedUpload:
    """Validate uploaded extension, size, magic bytes, and structural integrity."""
    settings = get_settings()
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if ext not in ALLOWED_EXTENSIONS:
        raise _validation_error(
            "UNSUPPORTED_FILE_TYPE",
            f"Unsupported file type '.{ext or 'unknown'}'. Allowed: PDF, PPTX, DOCX, TXT",
        )

    size_bytes = len(raw_bytes)
    if size_bytes == 0:
        raise _validation_error("EMPTY_FILE", "Uploaded document is empty (0 bytes)")

    max_bytes = settings.max_upload_mb * 1024 * 1024
    if size_bytes > max_bytes:
        raise _validation_error(
            "FILE_TOO_LARGE",
            f"File exceeds maximum allowed size of {settings.max_upload_mb} MB",
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
        )

    if ext == "pdf":
        if b"%PDF-" not in raw_bytes[:1024]:
            raise _validation_error("CORRUPTED_FILE", "Invalid PDF signature")
        try:
            with fitz.open(stream=raw_bytes, filetype="pdf") as pdf_doc:
                if pdf_doc.page_count == 0:
                    raise _validation_error("EMPTY_DOCUMENT", "PDF contains 0 pages")
        except HTTPException:
            raise
        except Exception as exc:
            raise _validation_error("CORRUPTED_FILE", "Unable to open PDF document") from exc
    elif ext == "pptx":
        _check_zip_archive(raw_bytes, "ppt/presentation.xml", "PPTX")
        try:
            prs = pptx.Presentation(io.BytesIO(raw_bytes))
            if len(prs.slides) == 0:
                raise _validation_error("EMPTY_DOCUMENT", "PPTX contains 0 slides")
        except HTTPException:
            raise
        except Exception as exc:
            raise _validation_error("CORRUPTED_FILE", "Unable to parse PPTX presentation") from exc
    elif ext == "docx":
        _check_zip_archive(raw_bytes, "word/document.xml", "DOCX")
        try:
            doc = docx.Document(io.BytesIO(raw_bytes))
            if not doc.paragraphs and not doc.tables:
                raise _validation_error("EMPTY_DOCUMENT", "DOCX contains no readable body content")
        except HTTPException:
            raise
        except Exception as exc:
            raise _validation_error("CORRUPTED_FILE", "Unable to parse DOCX document") from exc
    elif ext == "txt":
        match = from_bytes(raw_bytes).best()
        decoded = str(match) if match is not None else raw_bytes.decode("utf-8", errors="ignore")
        if not decoded.strip():
            raise _validation_error("EMPTY_DOCUMENT", "TXT file contains only whitespace")

    sha256_hash = hashlib.sha256(raw_bytes).hexdigest()
    return ValidatedUpload(
        extension=ext,
        mime_type=MIME_BY_EXTENSION[ext],
        size_bytes=size_bytes,
        sha256_hash=sha256_hash,
        raw_bytes=raw_bytes,
    )
