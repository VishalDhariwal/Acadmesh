from __future__ import annotations

import hashlib
import io
import json
import math
import re
import uuid
import zipfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import numpy as np
from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.core.config import get_chunking_config, get_settings
from app.models.academic import (
    AcademicBranch,
    AcademicProgram,
    AcademicYear,
    Course,
    CourseUnit,
    CourseVersion,
    Semester,
    Subtopic,
    Topic,
    TopicPrerequisite,
    University,
)
from app.models.documents import (
    Document,
    DocumentAsset,
    DocumentChunk,
    DocumentProcessingJob,
    DocumentVersion,
    EmbeddingModel,
)
from app.models.users import CourseContributor, User
from app.schemas.packages import (
    CoursePackageManifest,
    LocalDocumentInput,
    PackageAcademicClassification,
    PackageAssetEntry,
    PackageChunkRecord,
    PackageDocumentEntry,
    PackageEmbeddingProvenance,
    PackageHierarchy,
    PackageImportResponse,
    PackageMode,
    PackageSelfCheckHit,
    PackageSelfCheckResponse,
    PackageSubtopicEntry,
    PackageTopicEntry,
    PackageUnitEntry,
    PackageValidationIssue,
    PackageValidationResponse,
    VectorEncoding,
)
from app.services.audit_service import record_audit_log
from app.services.ingestion.chunker import build_semantic_chunks, compute_chunk_hash
from app.services.ingestion.extractors import ExtractedDocument, extract_document
from app.services.ingestion.structurer import (
    HierarchySubtopicNode,
    HierarchyTopicNode,
    HierarchyUnitNode,
    structure_sections_in_memory,
)
from app.services.ingestion.validator import validate_uploaded_file
from app.services.ml.embeddings import (
    EmbeddingProvider,
    ensure_active_embedding_model,
    get_embedding_provider,
)
from app.services.storage.base import get_storage_backend

_PACKAGE_UUID_NS = uuid.UUID("8b2d5f4a-6e44-4d0e-9401-43b59086e811")
_MAX_UNCOMPRESSED_PACKAGE_BYTES = 256 * 1024 * 1024  # 256 MB safeguard against zip bombs
_MAX_ZIP_ENTRIES = 10_000


def _deterministic_node_uuid(kind: str, key: str) -> UUID:
    return uuid.uuid5(_PACKAGE_UUID_NS, f"{kind}:{key}")


def _slugify(value: str, fallback: str = "item") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return (slug or fallback)[:160]


def _canonical_json_sha256(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()


def compute_manifest_package_checksum(manifest_data: dict[str, Any]) -> str:
    """Compute canonical SHA-256 checksum over manifest fields excluding package_checksum."""
    core = {k: v for k, v in manifest_data.items() if k != "package_checksum"}
    return _canonical_json_sha256(core)


def _l2_norm(vec: list[float]) -> float:
    return math.sqrt(sum(float(x) * float(x) for x in vec))


def _cosine_sim(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = _l2_norm(a)
    nb = _l2_norm(b)
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


@dataclass
class _LoadedPackageArchive:
    manifest: CoursePackageManifest
    chunks: list[PackageChunkRecord]
    chunks_raw_bytes: bytes
    file_blobs: dict[str, bytes]
    parse_issues: list[PackageValidationIssue]


def _safe_zip_member(name: str) -> bool:
    if not name or name.startswith("/") or name.startswith("\\"):
        return False
    parts = Path(name).parts
    return ".." not in parts


def _load_package_archive(source: bytes | Path) -> _LoadedPackageArchive:
    """Load manifest, chunks.jsonl, and blobs from a ZIP archive or unpacked directory."""
    issues: list[PackageValidationIssue] = []
    file_blobs: dict[str, bytes] = {}
    manifest_raw: bytes | None = None
    chunks_raw: bytes = b""

    if isinstance(source, Path) and source.is_dir():
        manifest_path = source / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError(f"Package directory missing manifest.json: {source}")
        manifest_raw = manifest_path.read_bytes()
        for file_path in source.rglob("*"):
            if file_path.is_file():
                rel = file_path.relative_to(source).as_posix()
                if rel != "manifest.json":
                    file_blobs[rel] = file_path.read_bytes()
    else:
        raw_bytes = source.read_bytes() if isinstance(source, Path) else source
        if not zipfile.is_zipfile(io.BytesIO(raw_bytes)):
            raise ValueError("Uploaded file is not a valid ZIP archive")
        with zipfile.ZipFile(io.BytesIO(raw_bytes), "r") as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_ZIP_ENTRIES:
                raise ValueError("Package archive exceeds maximum entry count")
            total_uncompressed = 0
            for info in infos:
                if info.is_dir():
                    continue
                if not _safe_zip_member(info.filename):
                    raise ValueError(f"Unsafe archive entry path detected: {info.filename}")
                total_uncompressed += info.file_size
                if total_uncompressed > _MAX_UNCOMPRESSED_PACKAGE_BYTES:
                    raise ValueError("Package archive exceeds uncompressed size limit")
                data = zf.read(info.filename)
                if info.filename == "manifest.json":
                    manifest_raw = data
                else:
                    file_blobs[info.filename] = data

    if manifest_raw is None:
        raise ValueError("Course package archive is missing 'manifest.json'")

    manifest_dict = json.loads(manifest_raw.decode("utf-8"))
    expected_pkg_checksum = manifest_dict.get("package_checksum")
    computed_pkg_checksum = compute_manifest_package_checksum(manifest_dict)
    manifest = CoursePackageManifest.model_validate(manifest_dict)

    if expected_pkg_checksum != computed_pkg_checksum:
        issues.append(
            PackageValidationIssue(
                code="PACKAGE_CHECKSUM_MISMATCH",
                severity="error",
                message=(
                    "manifest.json package_checksum verification failed "
                    "(archive may be corrupted or modified)."
                ),
                details={"expected": expected_pkg_checksum, "computed": computed_pkg_checksum},
            )
        )

    chunks_filename = manifest.chunks_file
    if chunks_filename not in file_blobs:
        issues.append(
            PackageValidationIssue(
                code="CHUNKS_FILE_MISSING",
                severity="error",
                message=f"Chunks file '{chunks_filename}' is missing from package archive.",
            )
        )
        return _LoadedPackageArchive(
            manifest=manifest,
            chunks=[],
            chunks_raw_bytes=b"",
            file_blobs=file_blobs,
            parse_issues=issues,
        )

    chunks_raw = file_blobs[chunks_filename]
    expected_chunks_sha = manifest.checksums.get(chunks_filename)
    actual_chunks_sha = hashlib.sha256(chunks_raw).hexdigest()
    if expected_chunks_sha and actual_chunks_sha != expected_chunks_sha:
        issues.append(
            PackageValidationIssue(
                code="CHUNKS_CHECKSUM_MISMATCH",
                severity="error",
                message=f"Checksum mismatch for '{chunks_filename}'.",
                details={"expected": expected_chunks_sha, "actual": actual_chunks_sha},
            )
        )

    chunks: list[PackageChunkRecord] = []
    for line_no, raw_line in enumerate(chunks_raw.decode("utf-8").splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue
        try:
            chunks.append(PackageChunkRecord.model_validate_json(stripped))
        except Exception as exc:
            issues.append(
                PackageValidationIssue(
                    code="CHUNK_RECORD_INVALID",
                    severity="error",
                    message=f"Invalid chunk JSON record at line {line_no}: {exc}",
                )
            )
            break

    # Decode compact float16 vectors file when present (low-egress distribution format)
    if manifest.vectors_file:
        vec_filename = manifest.vectors_file
        if vec_filename not in file_blobs:
            issues.append(
                PackageValidationIssue(
                    code="VECTORS_FILE_MISSING",
                    severity="error",
                    message=f"Vectors file '{vec_filename}' is missing from package archive.",
                )
            )
        else:
            vec_raw = file_blobs[vec_filename]
            expected_vec_sha = manifest.checksums.get(vec_filename)
            actual_vec_sha = hashlib.sha256(vec_raw).hexdigest()
            if expected_vec_sha and actual_vec_sha != expected_vec_sha:
                issues.append(
                    PackageValidationIssue(
                        code="VECTORS_CHECKSUM_MISMATCH",
                        severity="error",
                        message=f"Checksum mismatch for '{vec_filename}'.",
                        details={"expected": expected_vec_sha, "actual": actual_vec_sha},
                    )
                )
            else:
                dim = int(manifest.embedding_provenance.dimension)
                dtype = (
                    np.float16
                    if manifest.embedding_provenance.vector_encoding == "float16"
                    else np.float32
                )
                arr = np.frombuffer(vec_raw, dtype=dtype)
                expected_elems = len(chunks) * dim
                if arr.size != expected_elems:
                    issues.append(
                        PackageValidationIssue(
                            code="VECTORS_LENGTH_MISMATCH",
                            severity="error",
                            message=(
                                f"Vectors file element count {arr.size} != "
                                f"expected {expected_elems}."
                            ),
                        )
                    )
                elif chunks:
                    mat = arr.reshape((len(chunks), dim)).astype(np.float32)
                    for idx, ch in enumerate(chunks):
                        ch.vector = mat[idx].tolist()

    return _LoadedPackageArchive(
        manifest=manifest,
        chunks=chunks,
        chunks_raw_bytes=chunks_raw,
        file_blobs=file_blobs,
        parse_issues=issues,
    )


def _validate_archive_vectors_and_integrity(
    loaded: _LoadedPackageArchive,
) -> list[PackageValidationIssue]:
    issues = list(loaded.parse_issues)
    manifest = loaded.manifest
    prov = manifest.embedding_provenance
    doc_keys = {d.doc_key for d in manifest.documents}

    if len(loaded.chunks) != manifest.total_chunks:
        issues.append(
            PackageValidationIssue(
                code="CHUNK_COUNT_MISMATCH",
                severity="error",
                message=(
                    f"Manifest declares {manifest.total_chunks} chunks, "
                    f"but {len(loaded.chunks)} were loaded."
                ),
            )
        )

    for idx, ch in enumerate(loaded.chunks):
        if ch.doc_key not in doc_keys:
            issues.append(
                PackageValidationIssue(
                    code="UNKNOWN_DOCUMENT_REFERENCE",
                    severity="error",
                    message=f"Chunk '{ch.chunk_key}' references unknown doc_key '{ch.doc_key}'.",
                )
            )
            break

        expected_hash = compute_chunk_hash(ch.chunk_text)
        if ch.chunk_hash != expected_hash:
            issues.append(
                PackageValidationIssue(
                    code="CHUNK_HASH_MISMATCH",
                    severity="error",
                    message=(
                        f"Chunk #{idx + 1} ('{ch.chunk_key}') chunk_hash does not match "
                        "normalized chunk_text SHA-256."
                    ),
                )
            )
            break

        if len(ch.vector) != prov.dimension:
            issues.append(
                PackageValidationIssue(
                    code="VECTOR_DIMENSION_MISMATCH",
                    severity="error",
                    message=(
                        f"Chunk '{ch.chunk_key}' vector length {len(ch.vector)} != "
                        f"manifest dimension {prov.dimension}."
                    ),
                )
            )
            break

        if not all(math.isfinite(float(v)) for v in ch.vector):
            issues.append(
                PackageValidationIssue(
                    code="VECTOR_NON_FINITE",
                    severity="error",
                    message=f"Chunk '{ch.chunk_key}' contains NaN or Inf values.",
                )
            )
            break

        if prov.normalize_embeddings:
            norm = _l2_norm(ch.vector)
            if norm < 0.95 or norm > 1.05:
                issues.append(
                    PackageValidationIssue(
                        code="VECTOR_NORM_INVALID",
                        severity="error",
                        message=(
                            f"Chunk '{ch.chunk_key}' vector L2 norm {norm:.4f} violates "
                            "normalized embedding constraint [0.95, 1.05]."
                        ),
                    )
                )
                break

    # Validate original binaries when full package mode declares them
    for doc in manifest.documents:
        if doc.include_original:
            if not doc.original_archive_path or doc.original_archive_path not in loaded.file_blobs:
                issues.append(
                    PackageValidationIssue(
                        code="ORIGINAL_FILE_MISSING",
                        severity="error",
                        message=(
                            f"Document '{doc.doc_key}' declares include_original=true but "
                            f"'{doc.original_archive_path}' is missing."
                        ),
                    )
                )
                continue
            blob_sha = hashlib.sha256(loaded.file_blobs[doc.original_archive_path]).hexdigest()
            if blob_sha != doc.sha256_hash:
                issues.append(
                    PackageValidationIssue(
                        code="ORIGINAL_FILE_HASH_MISMATCH",
                        severity="error",
                        message=(
                            "Original file checksum mismatch for "
                            f"'{doc.original_archive_path}'."
                        ),
                    )
                )

    return issues


def _serialize_and_write_package(
    *,
    classification: PackageAcademicClassification,
    provenance: PackageEmbeddingProvenance,
    hierarchy: PackageHierarchy,
    doc_entries: list[PackageDocumentEntry],
    asset_entries: list[PackageAssetEntry],
    chunk_records: list[PackageChunkRecord],
    archive_blobs: dict[str, bytes],
    output_path: Path,
    package_mode: PackageMode = "processed",
    created_by_email: str | None = None,
    created_by_name: str | None = None,
    unpacked: bool = False,
) -> CoursePackageManifest:
    """Serialize chunks/vectors/assets cleanly and write ZIP or unpacked StudyOS package."""
    vectors_file: str | None = None
    serialized_chunks = chunk_records
    blobs_to_write = dict(archive_blobs)

    if provenance.vector_encoding == "float16":
        vectors_file = "vectors.f16"
        mat = np.asarray([c.vector for c in chunk_records], dtype=np.float16)
        blobs_to_write[vectors_file] = mat.tobytes()
        serialized_chunks = [c.model_copy(update={"vector": []}) for c in chunk_records]

    chunk_lines = [record.model_dump_json() for record in serialized_chunks]
    chunks_bytes = ("\n".join(chunk_lines) + "\n").encode("utf-8")
    checksums: dict[str, str] = {"chunks.jsonl": hashlib.sha256(chunks_bytes).hexdigest()}
    for rel_path, blob in blobs_to_write.items():
        checksums[rel_path] = hashlib.sha256(blob).hexdigest()

    manifest_stub = {
        "schema_version": "studyos.course_package.v1",
        "package_id": str(uuid.uuid4()),
        "package_mode": package_mode,
        "created_at": datetime.now(UTC).isoformat(),
        "created_by_email": created_by_email,
        "created_by_name": created_by_name,
        "academic_classification": classification.model_dump(mode="json"),
        "embedding_provenance": provenance.model_dump(mode="json"),
        "hierarchy": hierarchy.model_dump(mode="json"),
        "documents": [d.model_dump(mode="json") for d in doc_entries],
        "assets": [a.model_dump(mode="json") for a in asset_entries],
        "chunks_file": "chunks.jsonl",
        "vectors_file": vectors_file,
        "total_chunks": len(serialized_chunks),
        "checksums": checksums,
    }
    manifest_stub["package_checksum"] = compute_manifest_package_checksum(manifest_stub)
    manifest = CoursePackageManifest.model_validate(manifest_stub)
    manifest_bytes = json.dumps(manifest_stub, indent=2, ensure_ascii=False).encode("utf-8")

    output_path = Path(output_path)
    if unpacked:
        output_path.mkdir(parents=True, exist_ok=True)
        (output_path / "manifest.json").write_bytes(manifest_bytes)
        (output_path / "chunks.jsonl").write_bytes(chunks_bytes)
        for rel_path, blob in blobs_to_write.items():
            dest = output_path / rel_path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(blob)
    else:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("manifest.json", manifest_bytes)
            zf.writestr("chunks.jsonl", chunks_bytes)
            for rel_path, blob in blobs_to_write.items():
                zf.writestr(rel_path, blob)

    return manifest


def build_course_package(
    *,
    classification: PackageAcademicClassification,
    documents: list[LocalDocumentInput],
    output_path: Path,
    hierarchy: PackageHierarchy | None = None,
    package_mode: PackageMode = "processed",
    vector_encoding: VectorEncoding = "float32",
    created_by_email: str | None = None,
    created_by_name: str | None = None,
    embedder: EmbeddingProvider | None = None,
    unpacked: bool = False,
) -> CoursePackageManifest:
    """Process local academic documents offline using Stages 2-5 and export a StudyOS package."""
    if not documents:
        raise ValueError("At least one local document is required to build a course package")

    settings = get_settings()
    active_embedder = embedder or get_embedding_provider()
    resolved_hierarchy = hierarchy or PackageHierarchy()

    unit_nodes: list[HierarchyUnitNode] = []
    unit_uuid_to_key: dict[UUID, str] = {}
    unit_key_to_uuid: dict[str, UUID] = {}
    for u in resolved_hierarchy.units:
        uid = _deterministic_node_uuid("unit", u.unit_key)
        unit_uuid_to_key[uid] = u.unit_key
        unit_key_to_uuid[u.unit_key] = uid
        unit_nodes.append(HierarchyUnitNode(id=uid, unit_number=u.unit_number, title=u.title))

    topic_nodes: list[HierarchyTopicNode] = []
    subtopic_nodes: list[HierarchySubtopicNode] = []
    topic_uuid_to_key: dict[UUID, str] = {}
    topic_key_to_uuid: dict[str, UUID] = {}
    subtopic_uuid_to_title: dict[UUID, str] = {}
    for t in resolved_hierarchy.topics:
        tid = _deterministic_node_uuid("topic", t.topic_key)
        topic_uuid_to_key[tid] = t.topic_key
        topic_key_to_uuid[t.topic_key] = tid
        mapped_uid = unit_key_to_uuid.get(t.unit_key) if t.unit_key else None
        topic_nodes.append(
            HierarchyTopicNode(
                id=tid,
                unit_id=mapped_uid,
                title=t.title,
                description=t.description,
                title_embedding=None,
            )
        )
        for st in t.subtopics:
            stid = _deterministic_node_uuid("subtopic", f"{t.topic_key}:{st.title}")
            subtopic_uuid_to_title[stid] = st.title
            subtopic_nodes.append(HierarchySubtopicNode(id=stid, topic_id=tid, title=st.title))

    doc_entries: list[PackageDocumentEntry] = []
    asset_entries: list[PackageAssetEntry] = []
    pending_chunks: list[dict[str, Any]] = []
    archive_blobs: dict[str, bytes] = {}
    seen_doc_hashes: set[str] = set()
    unique_texts_by_hash: dict[str, str] = {}

    for idx, doc_input in enumerate(documents, start=1):
        src_path = Path(doc_input.file_path).expanduser().resolve()
        if not src_path.is_file():
            raise FileNotFoundError(f"Input file not found: {doc_input.file_path}")
        raw_bytes = src_path.read_bytes()
        validated = validate_uploaded_file(
            filename=src_path.name,
            raw_bytes=raw_bytes,
        )
        if validated.sha256_hash in seen_doc_hashes:
            continue
        seen_doc_hashes.add(validated.sha256_hash)

        # Stage 2: Pure extraction
        extracted: ExtractedDocument = extract_document(validated.extension, raw_bytes)
        if not extracted.sections:
            raise ValueError(f"Document '{src_path.name}' yielded zero extractable sections")

        # Stage 3: Offline structuring reusing shared structurer logic
        doc_unit_uuid = unit_key_to_uuid.get(doc_input.unit_key) if doc_input.unit_key else None
        doc_topic_uuid = topic_key_to_uuid.get(doc_input.topic_key) if doc_input.topic_key else None
        annotations = structure_sections_in_memory(
            sections=extracted.sections,
            units=unit_nodes,
            topics=topic_nodes,
            subtopics=subtopic_nodes,
            doc_unit_id=doc_unit_uuid,
            doc_topic_id=doc_topic_uuid,
            doc_content_type=doc_input.content_type,
            embedder=active_embedder,
        )

        # Stage 4: Boundary-aware semantic chunking
        semantic_chunks = build_semantic_chunks(extracted.sections, annotations)
        if not semantic_chunks:
            raise ValueError(f"Document '{src_path.name}' yielded zero chunks")

        doc_key = f"doc-{idx:03d}-{_slugify(src_path.stem, 'doc')[:24]}"
        include_original = package_mode == "full"
        orig_archive_path: str | None = None
        if include_original:
            orig_archive_path = f"originals/{doc_key}/{src_path.name}"
            archive_blobs[orig_archive_path] = raw_bytes

        asset_keys_by_hash: dict[str, str] = {}
        for asset_idx, asset in enumerate(extracted.assets, start=1):
            a_key = f"{doc_key}-asset-{asset_idx:03d}"
            asset_keys_by_hash[asset.sha256_hash] = a_key
            asset_archive_path: str | None = None
            if package_mode == "full":
                ext = "jpg" if "jpeg" in asset.mime_type else "png"
                asset_archive_path = f"assets/{doc_key}/{asset.sha256_hash[:16]}.{ext}"
                archive_blobs[asset_archive_path] = asset.image_bytes
            asset_entries.append(
                PackageAssetEntry(
                    asset_key=a_key,
                    doc_key=doc_key,
                    asset_type=asset.asset_type,
                    page_number=asset.page_number,
                    slide_number=asset.slide_number,
                    caption_text=asset.caption_text,
                    ocr_text=asset.ocr_text,
                    width=asset.width,
                    height=asset.height,
                    mime_type=asset.mime_type,
                    sha256_hash=asset.sha256_hash,
                    archive_path=asset_archive_path,
                )
            )

        clean_title = (doc_input.title or src_path.stem).strip() or src_path.name
        doc_entries.append(
            PackageDocumentEntry(
                doc_key=doc_key,
                title=clean_title,
                original_filename=src_path.name,
                mime_type=validated.mime_type,
                file_extension=validated.extension,
                file_size_bytes=validated.size_bytes,
                sha256_hash=validated.sha256_hash,
                content_type=doc_input.content_type,
                instructor_name=doc_input.instructor_name,
                course_section=doc_input.course_section or classification.course_section,
                attribution_author=doc_input.attribution_author,
                attribution_source=doc_input.attribution_source,
                license_type=doc_input.license_type,
                unit_key=doc_input.unit_key,
                topic_key=doc_input.topic_key,
                include_original=include_original,
                original_archive_path=orig_archive_path,
                chunk_count=len(semantic_chunks),
            )
        )

        for sc in semantic_chunks:
            unique_texts_by_hash.setdefault(sc.chunk_hash, sc.chunk_text)
            linked_asset_keys = [
                asset_keys_by_hash[h] for h in sc.asset_hashes if h in asset_keys_by_hash
            ]
            pending_chunks.append(
                {
                    "chunk_key": f"{doc_key}-c-{sc.sequence_number:04d}",
                    "doc_key": doc_key,
                    "chunk_text": sc.chunk_text,
                    "chunk_hash": sc.chunk_hash,
                    "token_count": sc.token_count,
                    "unit_key": unit_uuid_to_key.get(sc.unit_id) if sc.unit_id else None,
                    "topic_key": topic_uuid_to_key.get(sc.topic_id) if sc.topic_id else None,
                    "subtopic_title": (
                        subtopic_uuid_to_title.get(sc.subtopic_id) if sc.subtopic_id else None
                    ),
                    "pedagogical_type": sc.pedagogical_type,
                    "page_number": sc.page_number,
                    "slide_number": sc.slide_number,
                    "lecture_number": sc.lecture_number,
                    "sequence_number": sc.sequence_number,
                    "source_metadata": {
                        "heading_path": sc.heading_path,
                        "asset_keys": linked_asset_keys,
                        "confidence": sc.confidence,
                        "match_method": sc.match_method,
                    },
                }
            )

    # Stage 5: Deduplicated batch embedding generation locally
    ordered_hashes = list(unique_texts_by_hash.keys())
    ordered_texts = [unique_texts_by_hash[h] for h in ordered_hashes]
    vectors = active_embedder.embed_documents(ordered_texts)
    vector_by_hash = dict(zip(ordered_hashes, vectors, strict=True))

    chunk_records: list[PackageChunkRecord] = [
        PackageChunkRecord(
            **item,
            vector=[float(v) for v in vector_by_hash[item["chunk_hash"]]],
        )
        for item in pending_chunks
    ]

    provenance = PackageEmbeddingProvenance(
        provider=active_embedder.provider_name,
        model_name=active_embedder.model_name,
        model_version=active_embedder.version,
        dimension=int(active_embedder.dimension),
        distance_metric="cosine",
        normalize_embeddings=bool(getattr(active_embedder, "normalize", True)),
        vector_encoding=vector_encoding,
        pipeline_version=settings.pipeline_version,
        chunking_config=get_chunking_config(),
    )

    return _serialize_and_write_package(
        classification=classification,
        provenance=provenance,
        hierarchy=resolved_hierarchy,
        doc_entries=doc_entries,
        asset_entries=asset_entries,
        chunk_records=chunk_records,
        archive_blobs=archive_blobs,
        output_path=output_path,
        package_mode=package_mode,
        created_by_email=created_by_email,
        created_by_name=created_by_name,
        unpacked=unpacked,
    )


def inspect_and_self_check_package(
    package_source: Path | bytes,
    *,
    query: str | None = None,
    top_k: int = 5,
    embedder: EmbeddingProvider | None = None,
) -> PackageSelfCheckResponse:
    """Validate a StudyOS package offline and optionally run a local retrieval check."""
    loaded = _load_package_archive(package_source)
    issues = _validate_archive_vectors_and_integrity(loaded)
    manifest = loaded.manifest
    prov = manifest.embedding_provenance

    chunks = loaded.chunks
    avg_tokens = round(sum(c.token_count for c in chunks) / max(1, len(chunks)), 2)
    hashes_valid = not any(i.code == "CHUNK_HASH_MISMATCH" for i in issues)
    norms_valid = not any(
        i.code in {"VECTOR_NORM_INVALID", "VECTOR_DIMENSION_MISMATCH"} for i in issues
    )

    hits: list[PackageSelfCheckHit] = []
    if query and not issues:
        active_embedder = embedder or get_embedding_provider()
        if (
            active_embedder.provider_name != prov.provider
            or active_embedder.model_name != prov.model_name
            or int(active_embedder.dimension) != prov.dimension
        ):
            issues.append(
                PackageValidationIssue(
                    code="LOCAL_EMBEDDER_MISMATCH",
                    severity="error",
                    message=(
                        f"Local query embedder ({active_embedder.model_name} / "
                        f"{active_embedder.dimension}d) does not match package "
                        f"({prov.model_name} / {prov.dimension}d)."
                    ),
                )
            )
        else:
            qvec = active_embedder.embed_query(query)
            q_tokens = {tok for tok in re.findall(r"[a-z0-9_]+", query.lower()) if len(tok) >= 2}
            doc_title_map = {d.doc_key: d.title for d in manifest.documents}

            scored: list[tuple[float, float, float, PackageChunkRecord]] = []
            for ch in chunks:
                v_score = max(0.0, _cosine_sim(qvec, ch.vector))
                c_tokens = set(re.findall(r"[a-z0-9_]+", ch.chunk_text.lower()))
                l_score = (len(q_tokens & c_tokens) / len(q_tokens)) if q_tokens else 0.0
                combined = 0.78 * v_score + 0.22 * l_score
                scored.append((combined, v_score, l_score, ch))

            scored.sort(key=lambda item: item[0], reverse=True)
            for rank_idx, (combined, v_score, l_score, ch) in enumerate(scored[:top_k], start=1):
                hits.append(
                    PackageSelfCheckHit(
                        rank=rank_idx,
                        chunk_key=ch.chunk_key,
                        doc_key=ch.doc_key,
                        document_title=doc_title_map.get(ch.doc_key, ch.doc_key),
                        unit_key=ch.unit_key,
                        topic_key=ch.topic_key,
                        pedagogical_type=ch.pedagogical_type,
                        page_number=ch.page_number,
                        slide_number=ch.slide_number,
                        vector_score=round(v_score, 4),
                        lexical_score=round(l_score, 4),
                        combined_score=round(combined, 4),
                        snippet=ch.chunk_text[:280],
                    )
                )

    return PackageSelfCheckResponse(
        valid=not any(i.severity == "error" for i in issues),
        package_id=manifest.package_id,
        package_mode=manifest.package_mode,
        documents_count=len(manifest.documents),
        chunks_count=len(chunks),
        avg_tokens_per_chunk=avg_tokens,
        embedding_dimension=prov.dimension,
        embedding_model=f"{prov.provider}:{prov.model_name}:{prov.model_version}",
        norms_valid=norms_valid,
        hashes_valid=hashes_valid,
        issues=issues,
        query=query,
        hits=hits,
    )


async def _get_server_active_embedding_model(db: AsyncSession) -> EmbeddingModel:
    active = await db.scalar(
        select(EmbeddingModel).where(EmbeddingModel.is_active.is_(True)).limit(1)
    )
    if active is not None:
        return active
    return await ensure_active_embedding_model(db, get_embedding_provider())


@dataclass
class _ResolvedPackageTarget:
    validation: PackageValidationResponse
    loaded: _LoadedPackageArchive
    active_model: EmbeddingModel
    target_course: Course | None
    program: AcademicProgram | None
    branch: AcademicBranch | None
    academic_year: AcademicYear | None
    semester: Semester | None
    auto_publish_eligible: bool


async def _evaluate_package_against_db(
    db: AsyncSession,
    *,
    package_bytes: bytes,
    user: CurrentUser,
    target_course_id: UUID | None = None,
    create_course_if_missing: bool = False,
) -> _ResolvedPackageTarget:
    try:
        loaded = _load_package_archive(package_bytes)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "INVALID_PACKAGE_ARCHIVE",
                "message": f"Invalid StudyOS course package: {exc}",
            },
        ) from exc

    manifest = loaded.manifest
    cls = manifest.academic_classification
    prov = manifest.embedding_provenance

    issues = _validate_archive_vectors_and_integrity(loaded)
    warnings: list[PackageValidationIssue] = []

    active_model = await _get_server_active_embedding_model(db)

    # Check embedding compatibility strictly
    if prov.provider != active_model.provider:
        issues.append(
            PackageValidationIssue(
                code="EMBEDDING_PROVIDER_MISMATCH",
                severity="error",
                message=(
                    f"Package embedding provider '{prov.provider}' does not match server "
                    f"active provider '{active_model.provider}'."
                ),
                details={"expected": active_model.provider, "actual": prov.provider},
            )
        )
    if prov.model_name != active_model.model_name:
        issues.append(
            PackageValidationIssue(
                code="EMBEDDING_MODEL_MISMATCH",
                severity="error",
                message=(
                    f"Package embedding model '{prov.model_name}' does not match server "
                    f"active model '{active_model.model_name}'."
                ),
                details={"expected": active_model.model_name, "actual": prov.model_name},
            )
        )
    if prov.model_version != active_model.version:
        issues.append(
            PackageValidationIssue(
                code="EMBEDDING_VERSION_MISMATCH",
                severity="error",
                message=(
                    f"Package embedding model version '{prov.model_version}' does not match server "
                    f"version '{active_model.version}'."
                ),
                details={"expected": active_model.version, "actual": prov.model_version},
            )
        )
    if prov.dimension != int(active_model.dimension):
        issues.append(
            PackageValidationIssue(
                code="EMBEDDING_DIMENSION_MISMATCH",
                severity="error",
                message=(
                    f"Package vector dimension {prov.dimension} does not match server "
                    f"active dimension {active_model.dimension}."
                ),
                details={"expected": int(active_model.dimension), "actual": prov.dimension},
            )
        )
    if prov.distance_metric != active_model.distance_metric:
        issues.append(
            PackageValidationIssue(
                code="DISTANCE_METRIC_MISMATCH",
                severity="error",
                message=(
                    f"Package distance metric '{prov.distance_metric}' does not match server "
                    f"metric '{active_model.distance_metric}'."
                ),
            )
        )
    if bool(prov.normalize_embeddings) != bool(active_model.normalize_embeddings):
        issues.append(
            PackageValidationIssue(
                code="NORMALIZATION_MISMATCH",
                severity="error",
                message=(
                    f"Package normalization setting ({prov.normalize_embeddings}) does not match "
                    f"server ({active_model.normalize_embeddings})."
                ),
            )
        )
    if prov.chunking_config and active_model.chunking_config_json:
        if prov.chunking_config != active_model.chunking_config_json:
            warnings.append(
                PackageValidationIssue(
                    code="CHUNKING_CONFIG_DRIFT",
                    severity="warning",
                    message="Package chunking configuration differs from active server config.",
                    details={
                        "server": active_model.chunking_config_json,
                        "package": prov.chunking_config,
                    },
                )
            )

    user_uni = await db.get(University, user.university_id)
    if user_uni is None or user_uni.slug != cls.university_slug:
        issues.append(
            PackageValidationIssue(
                code="UNIVERSITY_MISMATCH",
                severity="error",
                message=(
                    f"Package university '{cls.university_slug}' does not match your "
                    f"authenticated university '{user_uni.slug if user_uni else 'unknown'}'."
                ),
            )
        )

    target_course: Course | None = None
    program: AcademicProgram | None = None
    branch: AcademicBranch | None = None
    academic_year: AcademicYear | None = None
    semester: Semester | None = None

    if target_course_id is not None:
        target_course = await db.get(Course, target_course_id)
        if target_course is None or target_course.university_id != user.university_id:
            issues.append(
                PackageValidationIssue(
                    code="TARGET_COURSE_NOT_FOUND",
                    severity="error",
                    message="Target course not found in your university.",
                )
            )
        else:
            if target_course.code.upper() != cls.course_code.upper():
                issues.append(
                    PackageValidationIssue(
                        code="COURSE_CLASSIFICATION_CONFLICT",
                        severity="error",
                        message=(
                            f"Package course code '{cls.course_code}' conflicts with target "
                            f"course code '{target_course.code}'."
                        ),
                    )
                )
            if target_course.program_id:
                program = await db.get(AcademicProgram, target_course.program_id)
            if target_course.branch_id:
                branch = await db.get(AcademicBranch, target_course.branch_id)
            if target_course.semester_id:
                semester = await db.get(Semester, target_course.semester_id)
                if semester:
                    academic_year = await db.get(AcademicYear, semester.academic_year_id)
    else:
        program = await db.scalar(
            select(AcademicProgram).where(
                AcademicProgram.university_id == user.university_id,
                func.lower(AcademicProgram.code) == cls.program_code.strip().lower(),
            )
        )
        if program is not None and cls.branch_code:
            branch = await db.scalar(
                select(AcademicBranch).where(
                    AcademicBranch.program_id == program.id,
                    func.lower(AcademicBranch.code) == cls.branch_code.strip().lower(),
                )
            )
        academic_year = await db.scalar(
            select(AcademicYear).where(
                AcademicYear.university_id == user.university_id,
                func.lower(AcademicYear.label) == cls.academic_year_label.strip().lower(),
            )
        )
        if program is not None and academic_year is not None:
            semester = await db.scalar(
                select(Semester).where(
                    Semester.program_id == program.id,
                    Semester.academic_year_id == academic_year.id,
                    Semester.number == cls.semester_number,
                )
            )
        if semester is not None:
            course_stmt = select(Course).where(
                Course.university_id == user.university_id,
                func.lower(Course.code) == cls.course_code.strip().lower(),
                Course.semester_id == semester.id,
            )
            if branch is not None:
                course_stmt = course_stmt.where(
                    (Course.branch_id == branch.id) | (Course.branch_id.is_(None))
                )
            target_course = await db.scalar(course_stmt)

    auto_publish_eligible = False
    will_create_course = False

    if target_course is not None:
        if user.is_admin:
            auto_publish_eligible = True
        elif user.has_any_role("contributor"):
            contrib = await db.scalar(
                select(CourseContributor).where(
                    CourseContributor.course_id == target_course.id,
                    CourseContributor.user_id == user.id,
                )
            )
            if contrib is None:
                issues.append(
                    PackageValidationIssue(
                        code="FORBIDDEN_COURSE_IMPORT",
                        severity="error",
                        message="You are not an assigned contributor or admin for this course.",
                    )
                )
            else:
                auto_publish_eligible = contrib.permission_level == "maintainer"
        else:
            issues.append(
                PackageValidationIssue(
                    code="FORBIDDEN_COURSE_IMPORT",
                    severity="error",
                    message="Course package import requires contributor or admin role.",
                )
            )
    else:
        if not user.is_admin:
            issues.append(
                PackageValidationIssue(
                    code="COURSE_CREATION_FORBIDDEN",
                    severity="error",
                    message=(
                        f"Course '{cls.course_code}' (Sem {cls.semester_number}) is missing. "
                        "Contributors cannot auto-create courses from packages; request course "
                        "creation via /api/v1/courses/requests or ask an admin to import it."
                    ),
                )
            )
        elif not create_course_if_missing:
            issues.append(
                PackageValidationIssue(
                    code="TARGET_COURSE_NOT_FOUND",
                    severity="error",
                    message=(
                        f"Course '{cls.course_code}' is missing for Sem {cls.semester_number}. "
                        "Provide target_course_id or pass create_course_if_missing=true."
                    ),
                )
            )
        else:
            will_create_course = True
            auto_publish_eligible = True

    is_valid = not any(i.severity == "error" for i in issues)
    validation = PackageValidationResponse(
        valid=is_valid,
        schema_version=manifest.schema_version,
        package_id=manifest.package_id,
        package_mode=manifest.package_mode,
        course_code=cls.course_code,
        course_title=cls.course_title,
        university_slug=cls.university_slug,
        program_code=cls.program_code,
        semester_number=cls.semester_number,
        documents_count=len(manifest.documents),
        chunks_count=len(loaded.chunks),
        embedding_provenance=prov,
        target_course_id=target_course.id if target_course else None,
        course_exists=target_course is not None,
        will_create_course=will_create_course,
        auto_publish_eligible=auto_publish_eligible,
        issues=issues,
        warnings=warnings,
    )

    return _ResolvedPackageTarget(
        validation=validation,
        loaded=loaded,
        active_model=active_model,
        target_course=target_course,
        program=program,
        branch=branch,
        academic_year=academic_year,
        semester=semester,
        auto_publish_eligible=auto_publish_eligible,
    )


async def validate_course_package_bytes(
    db: AsyncSession,
    *,
    package_bytes: bytes,
    user: CurrentUser,
    target_course_id: UUID | None = None,
    create_course_if_missing: bool = False,
) -> PackageValidationResponse:
    resolved = await _evaluate_package_against_db(
        db,
        package_bytes=package_bytes,
        user=user,
        target_course_id=target_course_id,
        create_course_if_missing=create_course_if_missing,
    )
    return resolved.validation


async def import_course_package_bytes(
    db: AsyncSession,
    *,
    package_bytes: bytes,
    user: CurrentUser,
    target_course_id: UUID | None = None,
    create_course_if_missing: bool = False,
    publish_now: bool = True,
    version_label: str | None = None,
    changelog: str | None = None,
    ip_address: str | None = None,
) -> PackageImportResponse:
    """Validate and import a StudyOS course package without recomputing embeddings."""
    # Ensure HNSW index & active embedding model exist before starting atomic import.
    await ensure_active_embedding_model(db, get_embedding_provider())

    resolved = await _evaluate_package_against_db(
        db,
        package_bytes=package_bytes,
        user=user,
        target_course_id=target_course_id,
        create_course_if_missing=create_course_if_missing,
    )
    val = resolved.validation
    if not val.valid:
        error_codes = {i.code for i in val.issues}
        if error_codes & {
            "UNIVERSITY_MISMATCH",
            "FORBIDDEN_COURSE_IMPORT",
            "COURSE_CREATION_FORBIDDEN",
        }:
            status_code = status.HTTP_403_FORBIDDEN
        elif error_codes & {"COURSE_CLASSIFICATION_CONFLICT"}:
            status_code = status.HTTP_409_CONFLICT
        else:
            status_code = status.HTTP_422_UNPROCESSABLE_CONTENT
        primary = val.issues[0]
        raise HTTPException(
            status_code=status_code,
            detail={
                "code": primary.code,
                "message": primary.message,
                "issues": [i.model_dump(mode="json") for i in val.issues],
            },
        )

    manifest = resolved.loaded.manifest
    cls = manifest.academic_classification
    active_model = resolved.active_model

    # 1. Resolve or create academic hierarchy & course (never duplicating existing rows)
    course = resolved.target_course
    if course is None:
        program = resolved.program
        if program is None:
            program = AcademicProgram(
                university_id=user.university_id,
                name=cls.program_name.strip(),
                code=cls.program_code.strip().upper(),
                degree_type=cls.degree_type,
                duration_years=cls.duration_years,
            )
            db.add(program)
            await db.flush()

        academic_year = resolved.academic_year
        if academic_year is None:
            academic_year = AcademicYear(
                university_id=user.university_id,
                label=cls.academic_year_label.strip(),
                is_current=True,
            )
            db.add(academic_year)
            await db.flush()

        branch = resolved.branch
        if branch is None and cls.branch_code:
            branch = AcademicBranch(
                program_id=program.id,
                code=cls.branch_code.strip().upper(),
                name=(cls.branch_name or cls.branch_code).strip(),
            )
            db.add(branch)
            await db.flush()

        semester = resolved.semester
        if semester is None:
            semester = Semester(
                program_id=program.id,
                academic_year_id=academic_year.id,
                number=cls.semester_number,
                label=(cls.semester_label or f"Semester {cls.semester_number}").strip(),
            )
            db.add(semester)
            await db.flush()

        course = Course(
            university_id=user.university_id,
            program_id=program.id,
            branch_id=branch.id if branch else None,
            semester_id=semester.id,
            code=cls.course_code.strip().upper(),
            title=cls.course_title.strip(),
            slug=_slugify(f"{cls.course_code}-{cls.academic_year_label}-{cls.semester_number}"),
            description=cls.course_description,
            academic_session=cls.academic_session,
            section=cls.course_section,
            approval_status="approved",
            is_local_personal=False,
            access_policy="university_open",
            is_published=False,
            created_by=user.id,
        )
        db.add(course)
        await db.flush()

    # 2. Upsert units, topics, prerequisites, and subtopics
    existing_units = list(
        await db.scalars(select(CourseUnit).where(CourseUnit.course_id == course.id))
    )
    unit_by_num = {u.unit_number: u for u in existing_units if u.unit_number is not None}
    unit_by_title = {u.title.strip().lower(): u for u in existing_units}
    unit_key_to_db: dict[str, CourseUnit] = {}
    units_upserted = 0

    for u_entry in manifest.hierarchy.units:
        existing_u = (
            unit_by_num.get(u_entry.unit_number) if u_entry.unit_number is not None else None
        ) or unit_by_title.get(u_entry.title.strip().lower())
        if existing_u is None:
            existing_u = CourseUnit(
                course_id=course.id,
                unit_number=u_entry.unit_number,
                title=u_entry.title.strip(),
                description=u_entry.description,
                sequence_order=u_entry.sequence_order,
            )
            db.add(existing_u)
            await db.flush()
            units_upserted += 1
        unit_key_to_db[u_entry.unit_key] = existing_u

    existing_topics = list(await db.scalars(select(Topic).where(Topic.course_id == course.id)))
    topic_by_slug = {t.slug.lower(): t for t in existing_topics}
    topic_by_title = {t.title.strip().lower(): t for t in existing_topics}
    topic_key_to_db: dict[str, Topic] = {}
    subtopic_lookup: dict[tuple[str, str], Subtopic] = {}
    topics_upserted = 0

    for t_entry in manifest.hierarchy.topics:
        t_slug = (t_entry.slug or _slugify(t_entry.title, "topic")).lower()
        existing_t = topic_by_slug.get(t_slug) or topic_by_title.get(t_entry.title.strip().lower())
        mapped_unit = unit_key_to_db.get(t_entry.unit_key) if t_entry.unit_key else None
        if existing_t is None:
            existing_t = Topic(
                course_id=course.id,
                unit_id=mapped_unit.id if mapped_unit else None,
                title=t_entry.title.strip(),
                slug=t_slug,
                description=t_entry.description,
                summary_text=t_entry.summary_text,
                difficulty_level=t_entry.difficulty_level,
                estimated_minutes=t_entry.estimated_minutes,
                sequence_order=t_entry.sequence_order,
            )
            db.add(existing_t)
            await db.flush()
            topics_upserted += 1
        topic_key_to_db[t_entry.topic_key] = existing_t

        existing_sts = list(
            await db.scalars(select(Subtopic).where(Subtopic.topic_id == existing_t.id))
        )
        st_by_title = {st.title.strip().lower(): st for st in existing_sts}
        for st_entry in t_entry.subtopics:
            st_lower = st_entry.title.strip().lower()
            st_row = st_by_title.get(st_lower)
            if st_row is None:
                st_row = Subtopic(
                    topic_id=existing_t.id,
                    title=st_entry.title.strip(),
                    description=st_entry.description,
                    sequence_order=st_entry.sequence_order,
                )
                db.add(st_row)
                await db.flush()
            subtopic_lookup[(t_entry.topic_key, st_lower)] = st_row

    for t_entry in manifest.hierarchy.topics:
        topic_row = topic_key_to_db[t_entry.topic_key]
        for prereq_key in t_entry.prerequisite_topic_keys:
            prereq_row = topic_key_to_db.get(prereq_key)
            if prereq_row is None or prereq_row.id == topic_row.id:
                continue
            existing_prereq = await db.scalar(
                select(TopicPrerequisite).where(
                    TopicPrerequisite.topic_id == topic_row.id,
                    TopicPrerequisite.prerequisite_topic_id == prereq_row.id,
                )
            )
            if existing_prereq is None:
                db.add(
                    TopicPrerequisite(
                        topic_id=topic_row.id,
                        prerequisite_topic_id=prereq_row.id,
                        strength="required",
                    )
                )

    # 3. Create CourseVersion & conditionally publish
    max_ver = await db.scalar(
        select(func.coalesce(func.max(CourseVersion.version_number), 0)).where(
            CourseVersion.course_id == course.id
        )
    )
    next_ver_num = int(max_ver or 0) + 1
    should_publish = bool(publish_now and resolved.auto_publish_eligible)
    now = datetime.now(UTC)

    if should_publish:
        await db.execute(
            update(CourseVersion)
            .where(CourseVersion.course_id == course.id, CourseVersion.status == "published")
            .values(status="archived")
        )

    cv = CourseVersion(
        course_id=course.id,
        version_number=next_ver_num,
        label=(version_label or cls.course_version_label or f"v{next_ver_num}.0").strip(),
        status="published" if should_publish else "draft",
        changelog=changelog or cls.changelog or f"Imported package {manifest.package_id}",
        published_by=user.id if should_publish else None,
        published_at=now if should_publish else None,
    )
    db.add(cv)
    await db.flush()

    if should_publish:
        course.active_version_id = cv.id
        course.is_published = True
        course.approval_status = "approved"

    # 4. Import documents, versions, optional originals/assets, and precomputed chunks
    storage = get_storage_backend()
    auto_approve_docs = resolved.auto_publish_eligible
    doc_key_to_row: dict[str, tuple[Document, DocumentVersion]] = {}
    assets_imported = 0

    for doc_entry in manifest.documents:
        existing_doc = await db.scalar(
            select(Document).where(
                Document.course_id == course.id,
                Document.sha256_hash == doc_entry.sha256_hash,
                Document.visibility == "shared_course",
                Document.is_deleted.is_(False),
            )
        )
        doc_unit = unit_key_to_db.get(doc_entry.unit_key) if doc_entry.unit_key else None
        doc_topic = topic_key_to_db.get(doc_entry.topic_key) if doc_entry.topic_key else None

        if doc_entry.include_original and doc_entry.original_archive_path:
            orig_bytes = resolved.loaded.file_blobs[doc_entry.original_archive_path]
            storage_backend_name = storage.backend_name
            storage_key = (
                f"courses/{course.id}/pkg/{manifest.package_id}/{doc_entry.doc_key}/"
                f"{doc_entry.sha256_hash[:16]}.{doc_entry.file_extension}"
            )
            await storage.put(
                db,
                storage_key=storage_key,
                data=orig_bytes,
                mime_type=doc_entry.mime_type,
            )
        else:
            storage_backend_name = "package_processed"
            storage_key = (
                f"package://{manifest.package_id}/{doc_entry.doc_key}/{doc_entry.sha256_hash[:16]}"
            )

        if existing_doc is None:
            doc_row = Document(
                university_id=user.university_id,
                course_id=course.id,
                unit_id=doc_unit.id if doc_unit else None,
                topic_id=doc_topic.id if doc_topic else None,
                uploaded_by=user.id,
                title=doc_entry.title,
                original_filename=doc_entry.original_filename,
                mime_type=doc_entry.mime_type,
                file_extension=doc_entry.file_extension,
                file_size_bytes=doc_entry.file_size_bytes,
                sha256_hash=doc_entry.sha256_hash,
                content_type=doc_entry.content_type,
                instructor_name=doc_entry.instructor_name,
                course_section=doc_entry.course_section or cls.course_section,
                attribution_author=doc_entry.attribution_author or manifest.created_by_name,
                attribution_source=doc_entry.attribution_source or f"package:{manifest.package_id}",
                license_type=doc_entry.license_type,
                visibility="shared_course",
                verification_status="approved" if auto_approve_docs else "pending_review",
                verified_by=user.id if auto_approve_docs else None,
                verified_at=now if auto_approve_docs else None,
                storage_backend=storage_backend_name,
                storage_key=storage_key,
            )
            db.add(doc_row)
            await db.flush()
            ver_num = 1
        else:
            doc_row = existing_doc
            max_dv = await db.scalar(
                select(func.coalesce(func.max(DocumentVersion.version_number), 0)).where(
                    DocumentVersion.document_id == doc_row.id
                )
            )
            ver_num = int(max_dv or 0) + 1
            if doc_entry.include_original:
                doc_row.storage_backend = storage_backend_name
                doc_row.storage_key = storage_key
            if auto_approve_docs:
                doc_row.verification_status = "approved"
                doc_row.verified_by = user.id
                doc_row.verified_at = now

        dv = DocumentVersion(
            document_id=doc_row.id,
            version_number=ver_num,
            sha256_hash=doc_entry.sha256_hash,
            file_size_bytes=doc_entry.file_size_bytes,
            storage_backend=storage_backend_name,
            storage_key=storage_key,
            course_version_id=cv.id,
            uploaded_by=user.id,
        )
        db.add(dv)
        await db.flush()
        doc_row.current_version_id = dv.id

        # Deactivate prior active chunks for this document cleanly before inserting imported chunks
        await db.execute(
            update(DocumentChunk)
            .where(DocumentChunk.document_id == doc_row.id, DocumentChunk.is_active.is_(True))
            .values(is_active=False)
        )

        job = DocumentProcessingJob(
            document_id=doc_row.id,
            document_version_id=dv.id,
            status="completed",
            attempt_count=1,
            max_attempts=3,
            started_at=now,
            completed_at=now,
            heartbeat_at=now,
            metrics_json={
                "source": "course_package_import",
                "package_id": manifest.package_id,
                "package_mode": manifest.package_mode,
                "chunks_indexed": doc_entry.chunk_count,
                "embeddings_imported": doc_entry.chunk_count,
                "embeddings_recomputed": 0,
                "embedding_provider": active_model.provider,
                "embedding_model": active_model.model_name,
                "embedding_version": active_model.version,
                "embedding_dimension": int(active_model.dimension),
            },
        )
        db.add(job)
        doc_key_to_row[doc_entry.doc_key] = (doc_row, dv)

    asset_key_to_id: dict[str, UUID] = {}
    for asset_entry in manifest.assets:
        if asset_entry.archive_path and asset_entry.archive_path in resolved.loaded.file_blobs:
            doc_row, dv = doc_key_to_row[asset_entry.doc_key]
            asset_bytes = resolved.loaded.file_blobs[asset_entry.archive_path]
            asset_storage_key = (
                f"assets/{course.id}/{doc_row.id}/{dv.id}/{asset_entry.sha256_hash[:16]}"
            )
            await storage.put(
                db,
                storage_key=asset_storage_key,
                data=asset_bytes,
                mime_type=asset_entry.mime_type,
            )
            asset_row = DocumentAsset(
                document_id=doc_row.id,
                document_version_id=dv.id,
                asset_type=asset_entry.asset_type,
                page_number=asset_entry.page_number,
                slide_number=asset_entry.slide_number,
                caption_text=asset_entry.caption_text,
                ocr_text=asset_entry.ocr_text,
                width=asset_entry.width,
                height=asset_entry.height,
                storage_backend=storage.backend_name,
                storage_key=asset_storage_key,
                sha256_hash=asset_entry.sha256_hash,
            )
            db.add(asset_row)
            await db.flush()
            asset_key_to_id[asset_entry.asset_key] = asset_row.id
            assets_imported += 1

    # Bulk insert chunks with exact precomputed embeddings (zero recomputation!)
    chunks_to_add: list[DocumentChunk] = []
    for ch in resolved.loaded.chunks:
        doc_row, dv = doc_key_to_row[ch.doc_key]
        unit_row = unit_key_to_db.get(ch.unit_key) if ch.unit_key else None
        topic_row = topic_key_to_db.get(ch.topic_key) if ch.topic_key else None
        subtopic_row = (
            subtopic_lookup.get((ch.topic_key, ch.subtopic_title.strip().lower()))
            if ch.topic_key and ch.subtopic_title
            else None
        )
        asset_keys = list(ch.source_metadata.get("asset_keys", []))
        linked_asset_ids = [str(asset_key_to_id[k]) for k in asset_keys if k in asset_key_to_id]
        meta = dict(ch.source_metadata)
        meta["asset_ids"] = linked_asset_ids
        meta["package_id"] = manifest.package_id
        meta["package_mode"] = manifest.package_mode
        meta["imported_from_package"] = True

        chunks_to_add.append(
            DocumentChunk(
                document_id=doc_row.id,
                document_version_id=dv.id,
                course_id=course.id,
                unit_id=unit_row.id if unit_row else doc_row.unit_id,
                topic_id=topic_row.id if topic_row else doc_row.topic_id,
                subtopic_id=subtopic_row.id if subtopic_row else None,
                embedding_model_id=active_model.id,
                chunk_text=ch.chunk_text,
                chunk_hash=ch.chunk_hash,
                token_count=ch.token_count,
                embedding=list(ch.vector),
                content_type=doc_row.content_type,
                pedagogical_type=ch.pedagogical_type,
                page_number=ch.page_number,
                slide_number=ch.slide_number,
                lecture_number=ch.lecture_number,
                sequence_number=ch.sequence_number,
                source_metadata=meta,
                is_active=True,
            )
        )
    db.add_all(chunks_to_add)

    await record_audit_log(
        db,
        actor_user_id=user.id,
        action="course.package_imported",
        resource_type="course",
        resource_id=str(course.id),
        metadata={
            "package_id": manifest.package_id,
            "package_mode": manifest.package_mode,
            "documents_imported": len(manifest.documents),
            "chunks_imported": len(chunks_to_add),
            "embeddings_recomputed": 0,
            "published": should_publish,
            "version_number": next_ver_num,
        },
        ip_address=ip_address,
    )
    await db.commit()

    return PackageImportResponse(
        course_id=course.id,
        course_code=course.code,
        course_title=course.title,
        course_version_id=cv.id,
        version_number=cv.version_number,
        version_label=cv.label,
        published=should_publish,
        package_id=manifest.package_id,
        package_mode=manifest.package_mode,
        documents_imported=len(manifest.documents),
        chunks_imported=len(chunks_to_add),
        assets_imported=assets_imported,
        units_upserted=units_upserted,
        topics_upserted=topics_upserted,
        embeddings_recomputed=0,
        embeddings_imported=len(chunks_to_add),
        warnings=val.warnings,
    )


async def export_db_course_package(
    db: AsyncSession,
    *,
    course_id: UUID,
    output_path: Path,
    package_mode: PackageMode = "processed",
    vector_encoding: VectorEncoding = "float16",
    version_label: str | None = None,
    changelog: str | None = None,
    unpacked: bool = False,
) -> CoursePackageManifest:
    """Export an approved PostgreSQL course + precomputed vectors to a portable package."""
    course = await db.get(Course, course_id)
    if course is None:
        raise ValueError(f"Course not found: {course_id}")

    university = await db.get(University, course.university_id)
    program = await db.get(AcademicProgram, course.program_id) if course.program_id else None
    branch = await db.get(AcademicBranch, course.branch_id) if course.branch_id else None
    semester = await db.get(Semester, course.semester_id) if course.semester_id else None
    academic_year = (
        await db.get(AcademicYear, semester.academic_year_id) if semester is not None else None
    )
    active_ver = (
        await db.get(CourseVersion, course.active_version_id) if course.active_version_id else None
    )
    creator = await db.get(User, course.created_by) if course.created_by else None

    units = list(
        await db.scalars(
            select(CourseUnit)
            .where(CourseUnit.course_id == course.id)
            .order_by(CourseUnit.sequence_order.asc(), CourseUnit.created_at.asc())
        )
    )
    topics = list(
        await db.scalars(
            select(Topic)
            .where(Topic.course_id == course.id)
            .order_by(Topic.sequence_order.asc(), Topic.created_at.asc())
        )
    )
    unit_id_to_key = {
        u.id: f"u-{u.unit_number or idx}-{_slugify(u.title, 'unit')[:20]}"
        for idx, u in enumerate(units, 1)
    }
    topic_id_to_key = {
        t.id: f"t-{idx}-{_slugify(t.title, 'topic')[:20]}"
        for idx, t in enumerate(topics, 1)
    }

    topic_ids = [t.id for t in topics]
    subtopics_by_topic: dict[UUID, list[Subtopic]] = {}
    prereqs_by_topic: dict[UUID, list[str]] = {}
    if topic_ids:
        sub_rows = list(
            await db.scalars(
                select(Subtopic)
                .where(Subtopic.topic_id.in_(topic_ids))
                .order_by(Subtopic.sequence_order.asc())
            )
        )
        for st in sub_rows:
            subtopics_by_topic.setdefault(st.topic_id, []).append(st)
        prereq_rows = list(
            await db.scalars(
                select(TopicPrerequisite).where(TopicPrerequisite.topic_id.in_(topic_ids))
            )
        )
        for pr in prereq_rows:
            pkey = topic_id_to_key.get(pr.prerequisite_topic_id)
            if pkey:
                prereqs_by_topic.setdefault(pr.topic_id, []).append(pkey)

    subtopic_id_to_title = {
        st.id: st.title for sts in subtopics_by_topic.values() for st in sts
    }

    hierarchy = PackageHierarchy(
        units=[
            PackageUnitEntry(
                unit_key=unit_id_to_key[u.id],
                unit_number=u.unit_number,
                title=u.title,
                description=u.description,
                sequence_order=max(1, int(u.sequence_order or 1)),
            )
            for u in units
        ],
        topics=[
            PackageTopicEntry(
                topic_key=topic_id_to_key[t.id],
                unit_key=unit_id_to_key.get(t.unit_id) if t.unit_id else None,
                title=t.title,
                slug=t.slug,
                description=t.description,
                summary_text=t.summary_text,
                difficulty_level=t.difficulty_level,
                estimated_minutes=t.estimated_minutes,
                sequence_order=max(1, int(t.sequence_order or 1)),
                prerequisite_topic_keys=prereqs_by_topic.get(t.id, []),
                subtopics=[
                    PackageSubtopicEntry(
                        title=st.title,
                        description=st.description,
                        sequence_order=max(1, int(st.sequence_order or 1)),
                    )
                    for st in subtopics_by_topic.get(t.id, [])
                ],
            )
            for t in topics
        ],
    )

    docs = list(
        await db.scalars(
            select(Document)
            .where(
                Document.course_id == course.id,
                Document.visibility == "shared_course",
                Document.verification_status == "approved",
                Document.is_deleted.is_(False),
            )
            .order_by(Document.created_at.asc())
        )
    )
    if not docs:
        raise ValueError(f"Course '{course.code}' has zero approved shared documents to export")

    storage = get_storage_backend()
    archive_blobs: dict[str, bytes] = {}
    doc_entries: list[PackageDocumentEntry] = []
    asset_entries: list[PackageAssetEntry] = []
    chunk_records: list[PackageChunkRecord] = []
    model_id_seen: UUID | None = None

    for idx, d in enumerate(docs, start=1):
        chunks = list(
            await db.scalars(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == d.id, DocumentChunk.is_active.is_(True))
                .order_by(DocumentChunk.sequence_number.asc())
            )
        )
        if not chunks:
            continue
        doc_key = f"doc-{idx:03d}-{_slugify(d.title or d.original_filename, 'doc')[:24]}"
        include_orig = False
        orig_archive_path: str | None = None
        if package_mode == "full" and d.storage_backend not in ("package_processed",):
            try:
                orig_bytes = await storage.get_bytes(db, storage_key=d.storage_key)
                orig_archive_path = f"originals/{doc_key}/{d.original_filename}"
                archive_blobs[orig_archive_path] = orig_bytes
                include_orig = True
            except Exception:
                include_orig = False

        asset_id_to_key: dict[str, str] = {}
        if d.current_version_id:
            assets = list(
                await db.scalars(
                    select(DocumentAsset).where(
                        DocumentAsset.document_id == d.id,
                        DocumentAsset.document_version_id == d.current_version_id,
                    )
                )
            )
            for a_idx, a in enumerate(assets, start=1):
                a_key = f"{doc_key}-asset-{a_idx:03d}"
                asset_id_to_key[str(a.id)] = a_key
                a_archive: str | None = None
                if package_mode == "full":
                    try:
                        a_bytes = await storage.get_bytes(db, storage_key=a.storage_key)
                        ext = "jpg" if "jpeg" in a.mime_type else "png"
                        a_archive = f"assets/{doc_key}/{a.sha256_hash[:16]}.{ext}"
                        archive_blobs[a_archive] = a_bytes
                    except Exception:
                        a_archive = None
                asset_entries.append(
                    PackageAssetEntry(
                        asset_key=a_key,
                        doc_key=doc_key,
                        asset_type=a.asset_type,
                        page_number=a.page_number,
                        slide_number=a.slide_number,
                        caption_text=a.caption_text,
                        ocr_text=a.ocr_text,
                        width=a.width,
                        height=a.height,
                        mime_type=a.mime_type,
                        sha256_hash=a.sha256_hash,
                        archive_path=a_archive,
                    )
                )

        doc_entries.append(
            PackageDocumentEntry(
                doc_key=doc_key,
                title=d.title,
                original_filename=d.original_filename,
                mime_type=d.mime_type,
                file_extension=d.file_extension,
                file_size_bytes=d.file_size_bytes,
                sha256_hash=d.sha256_hash,
                content_type=d.content_type,
                instructor_name=d.instructor_name,
                course_section=d.course_section or course.section,
                attribution_author=d.attribution_author,
                attribution_source=d.attribution_source,
                license_type=d.license_type,
                unit_key=unit_id_to_key.get(d.unit_id) if d.unit_id else None,
                topic_key=topic_id_to_key.get(d.topic_id) if d.topic_id else None,
                include_original=include_orig,
                original_archive_path=orig_archive_path,
                chunk_count=len(chunks),
            )
        )

        for ch in chunks:
            model_id_seen = model_id_seen or ch.embedding_model_id
            meta = dict(ch.source_metadata or {})
            asset_ids = meta.get("asset_ids", [])
            if isinstance(asset_ids, list):
                meta["asset_keys"] = [
                    asset_id_to_key[str(aid)] for aid in asset_ids if str(aid) in asset_id_to_key
                ]
            chunk_records.append(
                PackageChunkRecord(
                    chunk_key=f"{doc_key}-c-{ch.sequence_number:04d}",
                    doc_key=doc_key,
                    chunk_text=ch.chunk_text,
                    chunk_hash=compute_chunk_hash(ch.chunk_text),
                    token_count=max(1, int(ch.token_count)),
                    vector=[float(v) for v in ch.embedding],
                    unit_key=unit_id_to_key.get(ch.unit_id) if ch.unit_id else None,
                    topic_key=topic_id_to_key.get(ch.topic_id) if ch.topic_id else None,
                    subtopic_title=(
                        subtopic_id_to_title.get(ch.subtopic_id) if ch.subtopic_id else None
                    ),
                    pedagogical_type=ch.pedagogical_type,
                    page_number=ch.page_number,
                    slide_number=ch.slide_number,
                    lecture_number=ch.lecture_number,
                    sequence_number=max(1, int(ch.sequence_number)),
                    source_metadata=meta,
                )
            )

    if not doc_entries or not chunk_records:
        raise ValueError(f"Course '{course.code}' has zero active chunks in approved documents")

    em_row = (
        await db.get(EmbeddingModel, model_id_seen)
        if model_id_seen is not None
        else await _get_server_active_embedding_model(db)
    )
    if em_row is None:
        em_row = await _get_server_active_embedding_model(db)

    provenance = PackageEmbeddingProvenance(
        provider=em_row.provider,
        model_name=em_row.model_name,
        model_version=em_row.version,
        dimension=int(em_row.dimension),
        distance_metric=em_row.distance_metric,
        normalize_embeddings=bool(em_row.normalize_embeddings),
        vector_encoding=vector_encoding,
        pipeline_version=em_row.pipeline_version,
        chunking_config=dict(em_row.chunking_config_json or get_chunking_config()),
    )

    classification = PackageAcademicClassification(
        university_slug=university.slug if university else "studyos-university",
        university_name=university.name if university else "StudyOS University",
        program_code=program.code if program else "GEN",
        program_name=program.name if program else "General Program",
        degree_type=program.degree_type if program else None,
        duration_years=program.duration_years if program else 4,
        branch_code=branch.code if branch else None,
        branch_name=branch.name if branch else None,
        academic_year_label=academic_year.label if academic_year else "2026-27",
        semester_number=int(semester.number) if semester else 1,
        semester_label=semester.label if semester else "Semester 1",
        course_id=course.id,
        course_code=course.code,
        course_title=course.title,
        course_description=course.description,
        academic_session=course.academic_session,
        course_section=course.section,
        course_version_label=version_label or (active_ver.label if active_ver else "v1.0"),
        changelog=changelog or (active_ver.changelog if active_ver else None),
    )

    return _serialize_and_write_package(
        classification=classification,
        provenance=provenance,
        hierarchy=hierarchy,
        doc_entries=doc_entries,
        asset_entries=asset_entries,
        chunk_records=chunk_records,
        archive_blobs=archive_blobs,
        output_path=output_path,
        package_mode=package_mode,
        created_by_email=creator.email if creator else None,
        created_by_name=creator.full_name if creator else None,
        unpacked=unpacked,
    )
