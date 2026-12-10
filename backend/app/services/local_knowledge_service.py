from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast
from uuid import UUID

import numpy as np

from app.core.config import get_settings
from app.schemas.documents import DocumentContentType
from app.schemas.local_kb import (
    InstalledSharedPackageRead,
    LocalCourseCreate,
    LocalCourseRead,
    LocalDocumentRead,
    LocalHealthResponse,
    LocalNoteCreate,
    LocalNoteRead,
    LocalQueryResponse,
    LocalStudentProfileRead,
    LocalStudentProfileUpdate,
    PackageDownloadStatusRead,
    SelectedMCPCourse,
)
from app.schemas.packages import StudyOSCatalog
from app.schemas.retrieval import (
    CitationRead,
    CourseRef,
    KnowledgeSource,
    RetrievalScoreBreakdown,
    RetrievedChunkRead,
    TopicRef,
    UnitRef,
)
from app.services.ingestion.chunker import build_semantic_chunks, compute_chunk_hash
from app.services.ingestion.extractors import ExtractedSection, extract_document
from app.services.ingestion.structurer import structure_sections_in_memory
from app.services.ingestion.validator import validate_uploaded_file
from app.services.ml.embeddings import (
    EmbeddingProvider,
    get_desktop_embedding_provider,
    get_embedding_model_status,
)
from app.services.ml.ocr import OCRProvider, get_ocr_provider
from app.services.package_service import (
    _load_package_archive,
    _validate_archive_vectors_and_integrity,
)
from app.services.retrieval.fts import build_fts_query_plan
from app.services.retrieval.fusion import merge_retrieval_chunks
from app.services.retrieval.intent import classify_query_intent, get_retrieval_profile

_LOCAL_RRF_K = 20.0
_FTS_INSERT_PERSONAL = (
    "INSERT INTO local_personal_chunks_fts (chunk_id, course_id, heading_path, chunk_text) "
    "VALUES (?, ?, ?, ?)"
)
_FTS_INSERT_SHARED = (
    "INSERT INTO local_shared_chunks_fts (chunk_id, course_id, heading_path, chunk_text) "
    "VALUES (?, ?, ?, ?)"
)


def resolve_local_kb_dir(kb_dir: str | Path | None = None) -> Path:
    """Resolve Mode B / Desktop private local knowledge base directory cleanly."""
    if kb_dir is not None:
        base = Path(kb_dir).expanduser().resolve()
    else:
        env_dir = os.environ.get("STUDYOS_LOCAL_KB_DIR")
        if env_dir:
            base = Path(env_dir).expanduser().resolve()
        else:
            base = (Path.home() / ".studyos" / "local_kb").resolve()
    base.mkdir(parents=True, exist_ok=True)
    (base / "files").mkdir(parents=True, exist_ok=True)
    (base / "packages").mkdir(parents=True, exist_ok=True)
    (base / "models").mkdir(parents=True, exist_ok=True)
    return base


def detect_sqlite_vec_support() -> bool:
    """Probe whether sqlite-vec extension loading is available on this runtime."""
    if not hasattr(sqlite3.Connection, "enable_load_extension"):
        return False
    try:
        import sqlite_vec  # type: ignore[import-not-found]

        conn = sqlite3.connect(":memory:")
        conn.enable_load_extension(True)
        sqlite_vec.load(conn)
        conn.enable_load_extension(False)
        conn.close()
        return True
    except Exception:
        return False


def _vec_to_blob(vec: list[float]) -> bytes:
    arr = np.asarray(vec, dtype=np.float32)
    return arr.tobytes()


def _blob_to_vec(blob: bytes | None, json_fallback: str | None = None) -> np.ndarray | None:
    if blob:
        return np.frombuffer(blob, dtype=np.float32)
    if json_fallback:
        return np.asarray(json.loads(json_fallback), dtype=np.float32)
    return None


def _build_safe_fts5_match(terms: list[str]) -> str | None:
    cleaned = [re.sub(r"[^a-zA-Z0-9_]+", "", t) for t in terms]
    cleaned = [t for t in cleaned if len(t) >= 2]
    if not cleaned:
        return None
    # Quote terms cleanly for SQLite FTS5 OR matching
    return " OR ".join(f'"{t}"' for t in cleaned[:12])


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(r["name"]) for r in rows}


def _ensure_column(conn: sqlite3.Connection, table: str, col: str, ddl: str) -> None:
    if col not in _table_columns(conn, table):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl}")


class LocalKnowledgeStore:
    """SQLite FTS5 + float32 vector store separating shared packages and personal docs."""

    def __init__(self, kb_dir: str | Path | None = None) -> None:
        self.kb_dir = resolve_local_kb_dir(kb_dir)
        self.db_path = self.kb_dir / "studyos_local.db"
        self.vector_backend = "sqlite_vec" if detect_sqlite_vec_support() else "numpy_float32"
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS local_student_profile (
                    id TEXT PRIMARY KEY,
                    student_name TEXT,
                    student_email TEXT,
                    university_slug TEXT,
                    university_name TEXT,
                    program_code TEXT,
                    program_name TEXT,
                    degree_type TEXT,
                    branch_code TEXT,
                    branch_name TEXT,
                    admission_batch_year INTEGER,
                    academic_year_label TEXT,
                    current_semester_number INTEGER,
                    onboarding_completed INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS local_courses (
                    id TEXT PRIMARY KEY,
                    code TEXT NOT NULL,
                    title TEXT NOT NULL,
                    university_name TEXT,
                    program_name TEXT,
                    branch_code TEXT,
                    branch_name TEXT,
                    academic_year_label TEXT,
                    semester_number INTEGER,
                    semester_label TEXT,
                    academic_session TEXT,
                    description TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_local_courses_code
                    ON local_courses (LOWER(code));

                CREATE TABLE IF NOT EXISTS local_documents (
                    id TEXT PRIMARY KEY,
                    course_id TEXT NOT NULL REFERENCES local_courses(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    original_filename TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    file_extension TEXT NOT NULL,
                    file_size_bytes INTEGER NOT NULL,
                    sha256_hash TEXT NOT NULL,
                    local_file_path TEXT NOT NULL,
                    processing_status TEXT NOT NULL DEFAULT 'completed',
                    error_message TEXT,
                    page_count INTEGER,
                    slide_count INTEGER,
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_local_doc_course_hash
                    ON local_documents (course_id, sha256_hash);

                CREATE TABLE IF NOT EXISTS local_notes (
                    id TEXT PRIMARY KEY,
                    course_id TEXT NOT NULL REFERENCES local_courses(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    content_md TEXT NOT NULL,
                    unit_title TEXT,
                    topic_title TEXT,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS local_chunks (
                    id TEXT PRIMARY KEY,
                    course_id TEXT NOT NULL REFERENCES local_courses(id) ON DELETE CASCADE,
                    document_id TEXT,
                    note_id TEXT,
                    source_title TEXT NOT NULL,
                    chunk_text TEXT NOT NULL,
                    chunk_hash TEXT NOT NULL,
                    token_count INTEGER NOT NULL,
                    embedding_json TEXT NOT NULL,
                    embedding_blob BLOB,
                    embedding_model TEXT NOT NULL,
                    embedding_dim INTEGER NOT NULL,
                    content_type TEXT NOT NULL,
                    pedagogical_type TEXT NOT NULL,
                    unit_title TEXT,
                    topic_title TEXT,
                    page_number INTEGER,
                    slide_number INTEGER,
                    sequence_number INTEGER NOT NULL,
                    heading_path TEXT,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_local_chunks_course
                    ON local_chunks (course_id);

                CREATE TABLE IF NOT EXISTS installed_shared_packages (
                    course_id TEXT PRIMARY KEY,
                    package_id TEXT NOT NULL,
                    course_code TEXT NOT NULL,
                    course_title TEXT NOT NULL,
                    university_slug TEXT,
                    university_name TEXT,
                    program_code TEXT,
                    program_name TEXT,
                    branch_code TEXT,
                    branch_name TEXT,
                    academic_year_label TEXT,
                    semester_number INTEGER,
                    semester_label TEXT,
                    academic_session TEXT,
                    version_label TEXT NOT NULL,
                    package_mode TEXT NOT NULL,
                    embedding_provider TEXT NOT NULL,
                    embedding_model TEXT NOT NULL,
                    embedding_version TEXT NOT NULL,
                    embedding_dimension INTEGER NOT NULL,
                    normalize_embeddings INTEGER NOT NULL DEFAULT 1,
                    package_checksum TEXT NOT NULL,
                    archive_path TEXT,
                    installed_at TEXT NOT NULL,
                    manifest_json TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_installed_pkg_code
                    ON installed_shared_packages (LOWER(course_code));

                CREATE TABLE IF NOT EXISTS selected_mcp_courses (
                    course_id TEXT PRIMARY KEY,
                    course_code TEXT NOT NULL,
                    course_title TEXT NOT NULL,
                    knowledge_source TEXT NOT NULL DEFAULT 'shared',
                    selected_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS local_shared_units (
                    id TEXT PRIMARY KEY,
                    course_id TEXT NOT NULL
                        REFERENCES installed_shared_packages(course_id) ON DELETE CASCADE,
                    unit_key TEXT NOT NULL,
                    unit_number INTEGER,
                    title TEXT NOT NULL,
                    description TEXT,
                    sequence_order INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS local_shared_topics (
                    id TEXT PRIMARY KEY,
                    course_id TEXT NOT NULL
                        REFERENCES installed_shared_packages(course_id) ON DELETE CASCADE,
                    unit_key TEXT,
                    topic_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    slug TEXT,
                    description TEXT,
                    summary_text TEXT,
                    difficulty_level TEXT,
                    sequence_order INTEGER NOT NULL
                );

                CREATE TABLE IF NOT EXISTS local_shared_documents (
                    id TEXT PRIMARY KEY,
                    course_id TEXT NOT NULL
                        REFERENCES installed_shared_packages(course_id) ON DELETE CASCADE,
                    doc_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    original_filename TEXT NOT NULL,
                    content_type TEXT NOT NULL,
                    instructor_name TEXT,
                    course_section TEXT,
                    attribution_author TEXT,
                    attribution_source TEXT,
                    license_type TEXT,
                    chunk_count INTEGER NOT NULL,
                    sha256_hash TEXT NOT NULL,
                    original_local_path TEXT
                );

                CREATE TABLE IF NOT EXISTS local_shared_chunks (
                    id TEXT PRIMARY KEY,
                    course_id TEXT NOT NULL
                        REFERENCES installed_shared_packages(course_id) ON DELETE CASCADE,
                    document_id TEXT NOT NULL
                        REFERENCES local_shared_documents(id) ON DELETE CASCADE,
                    source_title TEXT NOT NULL,
                    contributor_name TEXT,
                    chunk_text TEXT NOT NULL,
                    chunk_hash TEXT NOT NULL,
                    token_count INTEGER NOT NULL,
                    embedding_blob BLOB NOT NULL,
                    embedding_model TEXT NOT NULL,
                    embedding_dim INTEGER NOT NULL,
                    content_type TEXT NOT NULL,
                    pedagogical_type TEXT NOT NULL,
                    unit_key TEXT,
                    unit_title TEXT,
                    topic_key TEXT,
                    topic_title TEXT,
                    page_number INTEGER,
                    slide_number INTEGER,
                    lecture_number INTEGER,
                    sequence_number INTEGER NOT NULL,
                    heading_path TEXT
                );
                CREATE INDEX IF NOT EXISTS ix_local_shared_chunks_course
                    ON local_shared_chunks (course_id);

                CREATE TABLE IF NOT EXISTS local_learning_progress (
                    course_id TEXT NOT NULL,
                    topic_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'not_started',
                    difficulty TEXT,
                    marked_for_revision INTEGER NOT NULL DEFAULT 0,
                    revision_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (course_id, topic_id)
                );

                CREATE TABLE IF NOT EXISTS package_download_jobs (
                    course_id TEXT PRIMARY KEY,
                    course_code TEXT NOT NULL,
                    course_title TEXT NOT NULL,
                    status TEXT NOT NULL,
                    bytes_downloaded INTEGER NOT NULL DEFAULT 0,
                    total_bytes INTEGER NOT NULL DEFAULT 0,
                    progress_pct REAL NOT NULL DEFAULT 0.0,
                    resumed_from_bytes INTEGER NOT NULL DEFAULT 0,
                    error_message TEXT,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS installed_package_backups (
                    course_id TEXT PRIMARY KEY,
                    previous_package_id TEXT NOT NULL,
                    previous_version_label TEXT NOT NULL,
                    previous_checksum TEXT NOT NULL,
                    backup_archive_path TEXT NOT NULL,
                    previous_selected_for_mcp INTEGER NOT NULL DEFAULT 1,
                    backed_up_at TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS local_personal_chunks_fts USING fts5(
                    chunk_id UNINDEXED,
                    course_id UNINDEXED,
                    heading_path,
                    chunk_text
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS local_shared_chunks_fts USING fts5(
                    chunk_id UNINDEXED,
                    course_id UNINDEXED,
                    heading_path,
                    chunk_text
                );
                """
            )

            # Safe forward-migrations for existing Phase 12 studyos_local.db databases
            _ensure_column(conn, "local_student_profile", "student_name", "TEXT")
            _ensure_column(conn, "local_student_profile", "student_email", "TEXT")
            _ensure_column(conn, "local_courses", "branch_code", "TEXT")
            _ensure_column(conn, "local_courses", "branch_name", "TEXT")
            _ensure_column(conn, "local_chunks", "embedding_blob", "BLOB")
            _ensure_column(conn, "local_documents", "processing_status", "TEXT DEFAULT 'completed'")
            _ensure_column(conn, "local_documents", "error_message", "TEXT")
            _ensure_column(conn, "local_documents", "page_count", "INTEGER")
            _ensure_column(conn, "local_documents", "slide_count", "INTEGER")
            _ensure_column(
                conn,
                "installed_shared_packages",
                "vector_encoding",
                "TEXT NOT NULL DEFAULT 'float32'",
            )
            _ensure_column(
                conn,
                "installed_shared_packages",
                "archive_size_bytes",
                "INTEGER NOT NULL DEFAULT 0",
            )

            # Backfill embedding_blob for any pre-Phase-1 chunks stored only with embedding_json
            legacy_rows = conn.execute(
                "SELECT id, embedding_json FROM local_chunks WHERE embedding_blob IS NULL"
            ).fetchall()
            for r in legacy_rows:
                blob = _vec_to_blob(json.loads(str(r["embedding_json"])))
                conn.execute(
                    "UPDATE local_chunks SET embedding_blob = ? WHERE id = ?",
                    (blob, str(r["id"])),
                )

            # Backfill FTS5 index if personal chunks exist yet FTS is empty
            personal_count = int(conn.execute("SELECT COUNT(*) FROM local_chunks").fetchone()[0])
            fts_count = int(
                conn.execute("SELECT COUNT(*) FROM local_personal_chunks_fts").fetchone()[0]
            )
            if personal_count > 0 and fts_count == 0:
                rows_for_fts = conn.execute(
                    "SELECT id, course_id, heading_path, chunk_text FROM local_chunks"
                ).fetchall()
                conn.executemany(
                    _FTS_INSERT_PERSONAL,
                    [
                        (
                            str(r["id"]),
                            str(r["course_id"]),
                            str(r["heading_path"] or ""),
                            str(r["chunk_text"]),
                        )
                        for r in rows_for_fts
                    ],
                )

            conn.commit()

    def get_health(self, *, shared_bridge_configured: bool = False) -> LocalHealthResponse:
        settings = get_settings()
        with self._connect() as conn:
            courses_count = int(conn.execute("SELECT COUNT(*) FROM local_courses").fetchone()[0])
            docs_count = int(conn.execute("SELECT COUNT(*) FROM local_documents").fetchone()[0])
            notes_count = int(conn.execute("SELECT COUNT(*) FROM local_notes").fetchone()[0])
            chunks_count = int(conn.execute("SELECT COUNT(*) FROM local_chunks").fetchone()[0])
            installed_count = int(
                conn.execute("SELECT COUNT(*) FROM installed_shared_packages").fetchone()[0]
            )
            selected_count = int(
                conn.execute("SELECT COUNT(*) FROM selected_mcp_courses").fetchone()[0]
            )
        model_stat = get_embedding_model_status()
        status_val = str(model_stat.get("status", "ready"))
        return LocalHealthResponse(
            kb_dir=str(self.kb_dir),
            courses_count=courses_count,
            documents_count=docs_count,
            notes_count=notes_count,
            chunks_count=chunks_count,
            installed_packages_count=installed_count,
            selected_courses_count=selected_count,
            vector_backend=self.vector_backend,
            fts5_enabled=True,
            embedding_model=settings.embedding_model_name,
            embedding_dimension=int(settings.embedding_dimension),
            embedding_model_status=cast(
                Literal["ready", "not_downloaded", "downloading", "failed"],
                status_val,
            ),
            shared_bridge_configured=shared_bridge_configured,
        )

    # --- Student Onboarding Profile ---

    def get_student_profile(self) -> LocalStudentProfileRead:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM local_student_profile WHERE id = 'default'"
            ).fetchone()
            if row is None:
                return LocalStudentProfileRead(onboarding_completed=False)
            return LocalStudentProfileRead(
                student_name=row["student_name"] if "student_name" in row.keys() else None,
                student_email=row["student_email"] if "student_email" in row.keys() else None,
                university_slug=row["university_slug"],
                university_name=row["university_name"],
                program_code=row["program_code"],
                program_name=row["program_name"],
                degree_type=row["degree_type"],
                branch_code=row["branch_code"],
                branch_name=row["branch_name"],
                admission_batch_year=row["admission_batch_year"],
                academic_year_label=row["academic_year_label"],
                current_semester_number=row["current_semester_number"],
                onboarding_completed=bool(row["onboarding_completed"]),
                updated_at=datetime.fromisoformat(str(row["updated_at"])),
            )

    def save_student_profile(self, payload: LocalStudentProfileUpdate) -> LocalStudentProfileRead:
        current = self.get_student_profile()
        merged = current.model_dump()
        for field, value in payload.model_dump(exclude_unset=True).items():
            merged[field] = value
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO local_student_profile (
                    id, student_name, student_email, university_slug, university_name,
                    program_code, program_name,
                    degree_type, branch_code, branch_name, admission_batch_year,
                    academic_year_label, current_semester_number, onboarding_completed, updated_at
                ) VALUES ('default', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    student_name=excluded.student_name,
                    student_email=excluded.student_email,
                    university_slug=excluded.university_slug,
                    university_name=excluded.university_name,
                    program_code=excluded.program_code,
                    program_name=excluded.program_name,
                    degree_type=excluded.degree_type,
                    branch_code=excluded.branch_code,
                    branch_name=excluded.branch_name,
                    admission_batch_year=excluded.admission_batch_year,
                    academic_year_label=excluded.academic_year_label,
                    current_semester_number=excluded.current_semester_number,
                    onboarding_completed=excluded.onboarding_completed,
                    updated_at=excluded.updated_at
                """,
                (
                    merged.get("student_name"),
                    merged.get("student_email"),
                    merged.get("university_slug"),
                    merged.get("university_name"),
                    merged.get("program_code"),
                    merged.get("program_name"),
                    merged.get("degree_type"),
                    merged.get("branch_code"),
                    merged.get("branch_name"),
                    merged.get("admission_batch_year"),
                    merged.get("academic_year_label"),
                    merged.get("current_semester_number"),
                    1 if merged.get("onboarding_completed") else 0,
                    now,
                ),
            )
            conn.commit()
        return self.get_student_profile()

    # --- Selected Courses ("Add to MCP") ---

    def get_selected_courses(self) -> list[SelectedMCPCourse]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM selected_mcp_courses ORDER BY course_code ASC"
            ).fetchall()
            return [
                SelectedMCPCourse(
                    course_id=UUID(str(r["course_id"])),
                    course_code=str(r["course_code"]),
                    course_title=str(r["course_title"]),
                    knowledge_source=cast(
                        Literal["shared", "local"], str(r["knowledge_source"])
                    ),
                    selected_at=datetime.fromisoformat(str(r["selected_at"])),
                )
                for r in rows
            ]

    def add_selected_course(
        self,
        *,
        course_id: UUID,
        course_code: str,
        course_title: str,
        knowledge_source: Literal["shared", "local"] = "shared",
    ) -> list[SelectedMCPCourse]:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO selected_mcp_courses (
                    course_id, course_code, course_title, knowledge_source, selected_at
                ) VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(course_id) DO UPDATE SET
                    course_code=excluded.course_code,
                    course_title=excluded.course_title,
                    knowledge_source=excluded.knowledge_source
                """,
                (
                    str(course_id),
                    course_code.strip().upper(),
                    course_title.strip(),
                    knowledge_source,
                    now,
                ),
            )
            conn.commit()
        return self.get_selected_courses()

    def remove_selected_course(self, course_id: UUID) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM selected_mcp_courses WHERE course_id = ?",
                (str(course_id),),
            )
            conn.commit()
            return cur.rowcount > 0

    def set_selected_courses(
        self,
        courses: list[tuple[UUID, str, str, Literal["shared", "local"]]],
    ) -> list[SelectedMCPCourse]:
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute("DELETE FROM selected_mcp_courses")
            conn.executemany(
                """
                INSERT INTO selected_mcp_courses (
                    course_id, course_code, course_title, knowledge_source, selected_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                [
                    (str(cid), code.strip().upper(), title.strip(), src, now)
                    for cid, code, title, src in courses
                ],
            )
            conn.commit()
        return self.get_selected_courses()

    # --- Private Local Courses ---

    def create_or_get_course(self, payload: LocalCourseCreate) -> LocalCourseRead:
        code_norm = payload.code.strip().upper()
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM local_courses WHERE LOWER(code) = LOWER(?)",
                (code_norm,),
            ).fetchone()
            if row is None:
                cid = str(uuid.uuid4())
                sem_label = (
                    payload.semester_label.strip()
                    if payload.semester_label
                    else (
                        f"Semester {payload.semester_number}"
                        if payload.semester_number is not None
                        else None
                    )
                )
                conn.execute(
                    """
                    INSERT INTO local_courses (
                        id, code, title, university_name, program_name, branch_code, branch_name,
                        academic_year_label, semester_number, semester_label, academic_session,
                        description, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        code_norm,
                        payload.title.strip(),
                        payload.university_name,
                        payload.program_name,
                        payload.branch_code,
                        payload.branch_name,
                        payload.academic_year_label,
                        payload.semester_number,
                        sem_label,
                        payload.academic_session,
                        payload.description,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM local_courses WHERE id = ?", (cid,)).fetchone()
            return self._course_row_to_read(conn, row)

    def _course_row_to_read(
        self, conn: sqlite3.Connection, row: sqlite3.Row
    ) -> LocalCourseRead:
        cid = str(row["id"])
        doc_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM local_documents WHERE course_id = ?", (cid,)
            ).fetchone()[0]
        )
        note_count = int(
            conn.execute("SELECT COUNT(*) FROM local_notes WHERE course_id = ?", (cid,)).fetchone()[
                0
            ]
        )
        chunk_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM local_chunks WHERE course_id = ?", (cid,)
            ).fetchone()[0]
        )
        return LocalCourseRead(
            id=UUID(cid),
            code=str(row["code"]),
            title=str(row["title"]),
            university_name=row["university_name"],
            program_name=row["program_name"],
            branch_code=row["branch_code"],
            branch_name=row["branch_name"],
            academic_year_label=row["academic_year_label"],
            semester_number=row["semester_number"],
            semester_label=row["semester_label"],
            academic_session=row["academic_session"],
            description=row["description"],
            document_count=doc_count,
            note_count=note_count,
            chunk_count=chunk_count,
            created_at=datetime.fromisoformat(str(row["created_at"])),
        )

    def list_courses(
        self,
        *,
        program: str | None = None,
        branch: str | None = None,
        academic_year: str | None = None,
        semester_number: int | None = None,
        academic_session: str | None = None,
        query: str | None = None,
    ) -> list[LocalCourseRead]:
        clauses: list[str] = []
        params: list[object] = []
        if academic_year:
            clauses.append("LOWER(COALESCE(academic_year_label, '')) = ?")
            params.append(academic_year.strip().lower())
        if semester_number is not None:
            clauses.append("semester_number = ?")
            params.append(semester_number)
        if academic_session:
            clauses.append("LOWER(COALESCE(academic_session, '')) LIKE ?")
            params.append(f"%{academic_session.strip().lower()}%")
        if query:
            pat = f"%{query.strip().lower()}%"
            clauses.append("(LOWER(code) LIKE ? OR LOWER(title) LIKE ?)")
            params.extend([pat, pat])

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        prog_norm = re.sub(r"[^a-z0-9]+", "", program.lower()) if program else ""
        branch_norm = re.sub(r"[^a-z0-9]+", "", branch.lower()) if branch else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM local_courses {where} ORDER BY code ASC", params
            ).fetchall()
            items = [self._course_row_to_read(conn, r) for r in rows]
            if prog_norm:
                items = [
                    c
                    for c in items
                    if prog_norm in re.sub(r"[^a-z0-9]+", "", (c.program_name or "").lower())
                ]
            if branch_norm:
                items = [
                    c
                    for c in items
                    if branch_norm
                    in re.sub(
                        r"[^a-z0-9]+",
                        "",
                        f"{c.branch_code or ''} {c.branch_name or ''}".lower(),
                    )
                ]
            return items

    def has_installed_packages(self) -> bool:
        with self._connect() as conn:
            row = conn.execute("SELECT 1 FROM installed_shared_packages LIMIT 1").fetchone()
            return row is not None

    def resolve_course(
        self, *, course_id: UUID | None = None, course_code: str | None = None
    ) -> sqlite3.Row | None:
        with self._connect() as conn:
            if course_id is not None:
                row = conn.execute(
                    "SELECT * FROM local_courses WHERE id = ?", (str(course_id),)
                ).fetchone()
                if row is not None:
                    return row
                pkg_row = conn.execute(
                    "SELECT * FROM installed_shared_packages WHERE course_id = ?",
                    (str(course_id),),
                ).fetchone()
                if pkg_row is not None:
                    by_code = conn.execute(
                        "SELECT * FROM local_courses WHERE LOWER(code) = LOWER(?)",
                        (str(pkg_row["course_code"]),),
                    ).fetchone()
                    if by_code is not None:
                        return by_code
            if course_code:
                return conn.execute(
                    "SELECT * FROM local_courses WHERE LOWER(code) = LOWER(?)",
                    (course_code.strip(),),
                ).fetchone()
        return None

    def resolve_shared_package(
        self, *, course_id: UUID | None = None, course_code: str | None = None
    ) -> sqlite3.Row | None:
        with self._connect() as conn:
            if course_id is not None:
                row = conn.execute(
                    "SELECT * FROM installed_shared_packages WHERE course_id = ?",
                    (str(course_id),),
                ).fetchone()
                if row is not None:
                    return row
                local_row = conn.execute(
                    "SELECT code FROM local_courses WHERE id = ?", (str(course_id),)
                ).fetchone()
                if local_row is not None:
                    return conn.execute(
                        "SELECT * FROM installed_shared_packages "
                        "WHERE LOWER(course_code) = LOWER(?)",
                        (str(local_row["code"]),),
                    ).fetchone()
            if course_code:
                return conn.execute(
                    "SELECT * FROM installed_shared_packages WHERE LOWER(course_code) = LOWER(?)",
                    (course_code.strip(),),
                ).fetchone()
        return None

    def _ensure_local_course_for_personal(
        self,
        *,
        course_id: UUID | None = None,
        course_code: str | None = None,
        course_title: str | None = None,
    ) -> LocalCourseRead:
        """Resolve or create local course, sharing ID & metadata with installed package if any."""
        shared_pkg = self.resolve_shared_package(course_id=course_id, course_code=course_code)
        effective_code = (
            course_code.strip().upper()
            if course_code
            else (str(shared_pkg["course_code"]) if shared_pkg is not None else "")
        )
        if not effective_code and course_id is not None:
            local_existing = self.resolve_course(course_id=course_id)
            if local_existing is not None:
                effective_code = str(local_existing["code"])
        if not effective_code:
            raise ValueError("Provide a valid course_code or installed shared course_id")

        with self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM local_courses WHERE LOWER(code) = LOWER(?)",
                (effective_code,),
            ).fetchone()
            if existing is not None:
                return self._course_row_to_read(conn, existing)

            resolved_id = (
                str(shared_pkg["course_id"])
                if shared_pkg is not None
                else (str(course_id) if course_id is not None else str(uuid.uuid4()))
            )
            now = datetime.now(UTC).isoformat()
            resolved_title = (
                course_title.strip()
                if course_title
                else (
                    str(shared_pkg["course_title"])
                    if shared_pkg is not None
                    else effective_code
                )
            )
            conn.execute(
                """
                INSERT INTO local_courses (
                    id, code, title, university_name, program_name, branch_code, branch_name,
                    academic_year_label, semester_number, semester_label, academic_session,
                    description, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    resolved_id,
                    effective_code,
                    resolved_title,
                    shared_pkg["university_name"] if shared_pkg is not None else None,
                    shared_pkg["program_name"] if shared_pkg is not None else None,
                    shared_pkg["branch_code"] if shared_pkg is not None else None,
                    shared_pkg["branch_name"] if shared_pkg is not None else None,
                    shared_pkg["academic_year_label"] if shared_pkg is not None else None,
                    shared_pkg["semester_number"] if shared_pkg is not None else None,
                    shared_pkg["semester_label"] if shared_pkg is not None else None,
                    shared_pkg["academic_session"] if shared_pkg is not None else None,
                    None,
                    now,
                ),
            )
            conn.commit()
            created = conn.execute(
                "SELECT * FROM local_courses WHERE id = ?", (resolved_id,)
            ).fetchone()
            assert created is not None
            return self._course_row_to_read(conn, created)

    def list_unified_courses(
        self,
        *,
        program: str | None = None,
        branch: str | None = None,
        academic_year: str | None = None,
        semester_number: int | None = None,
        academic_session: str | None = None,
        query: str | None = None,
    ) -> list[dict[str, object]]:
        """List installed shared packages and private local courses unified by course_code."""
        personal_items = self.list_courses(
            program=program,
            branch=branch,
            academic_year=academic_year,
            semester_number=semester_number,
            academic_session=academic_session,
            query=query,
        )
        installed = self.list_installed_packages()
        q_norm = query.strip().lower() if query else ""
        prog_norm = re.sub(r"[^a-z0-9]+", "", program.lower()) if program else ""
        br_norm = re.sub(r"[^a-z0-9]+", "", branch.lower()) if branch else ""

        by_code: dict[str, dict[str, object]] = {}
        for pkg in installed:
            if prog_norm and prog_norm not in re.sub(
                r"[^a-z0-9]+", "", f"{pkg.program_code or ''} {pkg.program_name or ''}".lower()
            ):
                continue
            if br_norm and pkg.branch_code:
                pkg_br = re.sub(
                    r"[^a-z0-9]+", "", f"{pkg.branch_code or ''} {pkg.branch_name or ''}".lower()
                )
                if br_norm not in pkg_br:
                    continue
            if semester_number is not None and pkg.semester_number != semester_number:
                continue
            if academic_year and (pkg.academic_year_label or "").lower() != academic_year.lower():
                continue
            if (
                q_norm
                and q_norm not in pkg.course_code.lower()
                and q_norm not in pkg.course_title.lower()
            ):
                continue
            by_code[pkg.course_code.upper()] = {
                "id": str(pkg.course_id),
                "code": pkg.course_code,
                "title": pkg.course_title,
                "program_name": pkg.program_name,
                "branch_code": pkg.branch_code,
                "branch_name": pkg.branch_name,
                "academic_year_label": pkg.academic_year_label,
                "semester_number": pkg.semester_number,
                "semester_label": pkg.semester_label,
                "academic_session": pkg.academic_session,
                "shared_package_installed": True,
                "shared_version_label": pkg.version_label,
                "shared_documents_count": pkg.documents_count,
                "shared_chunks_count": pkg.chunks_count,
                "personal_documents_count": 0,
                "personal_notes_count": 0,
                "selected_for_mcp": pkg.selected_for_mcp,
            }

        selected_ids = {s.course_id for s in self.get_selected_courses()}
        for lc in personal_items:
            key = lc.code.upper()
            if key in by_code:
                by_code[key]["personal_documents_count"] = lc.document_count
                by_code[key]["personal_notes_count"] = lc.note_count
            else:
                by_code[key] = {
                    "id": str(lc.id),
                    "code": lc.code,
                    "title": lc.title,
                    "program_name": lc.program_name,
                    "branch_code": lc.branch_code,
                    "branch_name": lc.branch_name,
                    "academic_year_label": lc.academic_year_label,
                    "semester_number": lc.semester_number,
                    "semester_label": lc.semester_label,
                    "academic_session": lc.academic_session,
                    "shared_package_installed": False,
                    "shared_version_label": None,
                    "shared_documents_count": 0,
                    "shared_chunks_count": 0,
                    "personal_documents_count": lc.document_count,
                    "personal_notes_count": lc.note_count,
                    "selected_for_mcp": lc.id in selected_ids,
                }
        return [by_code[k] for k in sorted(by_code)]

    # --- Private Local Documents & Notes ---

    def list_documents(self, *, course_id: UUID | None = None) -> list[LocalDocumentRead]:
        with self._connect() as conn:
            sql = """
                SELECT d.*, c.code AS course_code,
                    (
                        SELECT COUNT(*) FROM local_chunks ch WHERE ch.document_id = d.id
                    ) AS chunk_count
                FROM local_documents d
                JOIN local_courses c ON c.id = d.course_id
            """
            params: tuple[str, ...] = ()
            if course_id is not None:
                sql += " WHERE d.course_id = ?"
                params = (str(course_id),)
            sql += " ORDER BY d.created_at DESC"
            rows = conn.execute(sql, params).fetchall()
            return [
                LocalDocumentRead(
                    id=UUID(str(r["id"])),
                    course_id=UUID(str(r["course_id"])),
                    course_code=str(r["course_code"]),
                    title=str(r["title"]),
                    original_filename=str(r["original_filename"]),
                    content_type=cast(DocumentContentType, str(r["content_type"])),
                    chunk_count=int(r["chunk_count"]),
                    file_size_bytes=int(r["file_size_bytes"]),
                    sha256_hash=str(r["sha256_hash"]),
                    created_at=datetime.fromisoformat(str(r["created_at"])),
                )
                for r in rows
            ]

    def ingest_document(
        self,
        *,
        course_id: UUID | None = None,
        course_code: str | None = None,
        course_title: str | None = None,
        filename: str,
        raw_bytes: bytes,
        content_type: DocumentContentType = "lecture_notes",
        title: str | None = None,
        unit_title: str | None = None,
        topic_title: str | None = None,
        embedder: EmbeddingProvider | None = None,
        ocr_provider: OCRProvider | None = None,
    ) -> LocalDocumentRead:
        """Process a private local document locally (Stages 1-5) without touching shared DB."""
        validated = validate_uploaded_file(filename=filename, raw_bytes=raw_bytes)
        active_ocr = ocr_provider if ocr_provider is not None else get_ocr_provider()
        extracted = extract_document(validated.extension, raw_bytes, ocr_provider=active_ocr)
        if not extracted.sections:
            raise ValueError(f"Document '{filename}' yielded zero extractable sections")

        active_embedder = embedder or get_desktop_embedding_provider()
        course = self._ensure_local_course_for_personal(
            course_id=course_id,
            course_code=course_code,
            course_title=course_title,
        )
        cid_str = str(course.id)
        now = datetime.now(UTC).isoformat()

        annotations = structure_sections_in_memory(
            sections=extracted.sections,
            units=[],
            topics=[],
            subtopics=[],
            doc_unit_id=None,
            doc_topic_id=None,
            doc_content_type=content_type,
            embedder=active_embedder,
        )
        semantic_chunks = build_semantic_chunks(extracted.sections, annotations)
        if not semantic_chunks:
            raise ValueError(f"Document '{filename}' yielded zero semantic chunks")

        unique_texts: dict[str, str] = {}
        for ch in semantic_chunks:
            unique_texts.setdefault(ch.chunk_hash, ch.chunk_text)
        ordered_hashes = list(unique_texts.keys())
        vectors = active_embedder.embed_documents([unique_texts[h] for h in ordered_hashes])
        vec_map = dict(zip(ordered_hashes, vectors, strict=True))

        clean_title = (title or filename.rsplit(".", 1)[0]).strip() or filename
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id FROM local_documents WHERE course_id = ? AND sha256_hash = ?",
                (cid_str, validated.sha256_hash),
            ).fetchone()
            if existing is not None:
                doc_id = str(existing["id"])
                old_chunk_ids = [
                    str(r["id"])
                    for r in conn.execute(
                        "SELECT id FROM local_chunks WHERE document_id = ?", (doc_id,)
                    ).fetchall()
                ]
                for ocid in old_chunk_ids:
                    conn.execute(
                        "DELETE FROM local_personal_chunks_fts WHERE chunk_id = ?", (ocid,)
                    )
                conn.execute("DELETE FROM local_chunks WHERE document_id = ?", (doc_id,))
                conn.execute(
                    """
                    UPDATE local_documents
                    SET title = ?, content_type = ?, processing_status = 'completed',
                        error_message = NULL, page_count = ?, slide_count = ?
                    WHERE id = ?
                    """,
                    (
                        clean_title,
                        content_type,
                        extracted.page_count,
                        extracted.slide_count,
                        doc_id,
                    ),
                )
            else:
                doc_id = str(uuid.uuid4())
                local_path = (
                    self.kb_dir
                    / "files"
                    / cid_str
                    / f"{doc_id}_{validated.sha256_hash[:12]}.{validated.extension}"
                )
                local_path.parent.mkdir(parents=True, exist_ok=True)
                local_path.write_bytes(raw_bytes)
                conn.execute(
                    """
                    INSERT INTO local_documents (
                        id, course_id, title, original_filename, content_type,
                        file_extension, file_size_bytes, sha256_hash, local_file_path,
                        processing_status, page_count, slide_count, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'completed', ?, ?, ?)
                    """,
                    (
                        doc_id,
                        cid_str,
                        clean_title,
                        filename,
                        content_type,
                        validated.extension,
                        validated.size_bytes,
                        validated.sha256_hash,
                        str(local_path),
                        extracted.page_count,
                        extracted.slide_count,
                        now,
                    ),
                )

            for sc in semantic_chunks:
                chunk_id = str(uuid.uuid4())
                vec = vec_map[sc.chunk_hash]
                conn.execute(
                    """
                    INSERT INTO local_chunks (
                        id, course_id, document_id, note_id, source_title, chunk_text,
                        chunk_hash, token_count, embedding_json, embedding_blob,
                        embedding_model, embedding_dim, content_type, pedagogical_type,
                        unit_title, topic_title, page_number, slide_number,
                        sequence_number, heading_path, created_at
                    ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk_id,
                        cid_str,
                        doc_id,
                        clean_title,
                        sc.chunk_text,
                        sc.chunk_hash,
                        sc.token_count,
                        json.dumps(vec),
                        _vec_to_blob(vec),
                        active_embedder.model_name,
                        int(active_embedder.dimension),
                        content_type,
                        sc.pedagogical_type,
                        unit_title,
                        topic_title,
                        sc.page_number,
                        sc.slide_number,
                        sc.sequence_number,
                        sc.heading_path,
                        now,
                    ),
                )
                conn.execute(
                    _FTS_INSERT_PERSONAL,
                    (chunk_id, cid_str, sc.heading_path or "", sc.chunk_text),
                )
            conn.commit()
            chunk_count = len(semantic_chunks)

        return LocalDocumentRead(
            id=UUID(doc_id),
            course_id=course.id,
            course_code=course.code,
            title=clean_title,
            original_filename=filename,
            content_type=content_type,
            chunk_count=chunk_count,
            file_size_bytes=validated.size_bytes,
            sha256_hash=validated.sha256_hash,
            created_at=datetime.fromisoformat(now),
        )

    def delete_document(self, doc_id: UUID) -> bool:
        """Delete a personal local document and all its associated chunks, vectors & FTS entries."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT local_file_path FROM local_documents WHERE id = ?", (str(doc_id),)
            ).fetchone()
            if row is None:
                return False
            chunk_ids = [
                str(r["id"])
                for r in conn.execute(
                    "SELECT id FROM local_chunks WHERE document_id = ?", (str(doc_id),)
                ).fetchall()
            ]
            for cid in chunk_ids:
                conn.execute("DELETE FROM local_personal_chunks_fts WHERE chunk_id = ?", (cid,))
            conn.execute("DELETE FROM local_chunks WHERE document_id = ?", (str(doc_id),))
            conn.execute("DELETE FROM local_documents WHERE id = ?", (str(doc_id),))
            conn.commit()
            file_path = Path(str(row["local_file_path"]))
            if file_path.is_file():
                file_path.unlink(missing_ok=True)
            return True

    def reprocess_document(
        self, doc_id: UUID, *, embedder: EmbeddingProvider | None = None
    ) -> LocalDocumentRead:
        """Re-run local Stages 1-5 on an existing personal local document cleanly."""
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT d.*, c.code AS course_code, c.title AS course_title
                FROM local_documents d
                JOIN local_courses c ON c.id = d.course_id
                WHERE d.id = ?
                """,
                (str(doc_id),),
            ).fetchone()
        if row is None:
            raise ValueError("Local document not found")
        file_path = Path(str(row["local_file_path"]))
        if not file_path.is_file():
            raise FileNotFoundError(f"Original local file missing on disk: {file_path}")
        return self.ingest_document(
            course_code=str(row["course_code"]),
            course_title=str(row["course_title"]),
            filename=str(row["original_filename"]),
            raw_bytes=file_path.read_bytes(),
            content_type=cast(DocumentContentType, str(row["content_type"])),
            title=str(row["title"]),
            embedder=embedder,
        )

    def create_note(
        self,
        payload: LocalNoteCreate,
        *,
        embedder: EmbeddingProvider | None = None,
    ) -> LocalNoteRead:
        """Create and FTS5+vector-index a private local note inside local storage."""
        if payload.course_id is None and not payload.course_code:
            raise ValueError("Provide either course_id or course_code for a local note")
        course_read = self._ensure_local_course_for_personal(
            course_id=payload.course_id,
            course_code=payload.course_code,
            course_title=None,
        )
        active_embedder = embedder or get_desktop_embedding_provider()
        note_id = str(uuid.uuid4())
        now = datetime.now(UTC).isoformat()

        sec = ExtractedSection(
            title=payload.title.strip(),
            text=f"{payload.title.strip()}\n\n{payload.content_md.strip()}",
            heading_path=payload.unit_title or payload.topic_title or payload.title.strip(),
        )
        annotations = structure_sections_in_memory(
            sections=[sec],
            units=[],
            topics=[],
            subtopics=[],
            doc_unit_id=None,
            doc_topic_id=None,
            doc_content_type="lecture_notes",
            embedder=active_embedder,
        )
        chunks = build_semantic_chunks([sec], annotations)
        vectors = active_embedder.embed_documents([c.chunk_text for c in chunks])

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO local_notes (
                    id, course_id, title, content_md, unit_title, topic_title, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    note_id,
                    str(course_read.id),
                    payload.title.strip(),
                    payload.content_md.strip(),
                    payload.unit_title,
                    payload.topic_title,
                    now,
                ),
            )
            for sc, vec in zip(chunks, vectors, strict=True):
                chunk_id = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO local_chunks (
                        id, course_id, document_id, note_id, source_title, chunk_text,
                        chunk_hash, token_count, embedding_json, embedding_blob,
                        embedding_model, embedding_dim, content_type, pedagogical_type,
                        unit_title, topic_title, page_number, slide_number,
                        sequence_number, heading_path, created_at
                    ) VALUES (
                        ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        'lecture_notes', ?, ?, ?, NULL, NULL, ?, ?, ?
                    )
                    """,
                    (
                        chunk_id,
                        str(course_read.id),
                        note_id,
                        payload.title.strip(),
                        sc.chunk_text,
                        compute_chunk_hash(sc.chunk_text),
                        sc.token_count,
                        json.dumps(vec),
                        _vec_to_blob(vec),
                        active_embedder.model_name,
                        int(active_embedder.dimension),
                        sc.pedagogical_type,
                        payload.unit_title,
                        payload.topic_title,
                        sc.sequence_number,
                        sc.heading_path,
                        now,
                    ),
                )
                conn.execute(
                    _FTS_INSERT_PERSONAL,
                    (chunk_id, str(course_read.id), sc.heading_path or "", sc.chunk_text),
                )
            conn.commit()

        return LocalNoteRead(
            id=UUID(note_id),
            course_id=course_read.id,
            course_code=course_read.code,
            title=payload.title.strip(),
            content_md=payload.content_md.strip(),
            unit_title=payload.unit_title,
            topic_title=payload.topic_title,
            chunk_count=len(chunks),
            created_at=datetime.fromisoformat(now),
        )

    def list_notes(self, *, course_id: UUID | None = None) -> list[LocalNoteRead]:
        with self._connect() as conn:
            sql = """
                SELECT n.*, c.code AS course_code,
                    (SELECT COUNT(*) FROM local_chunks ch WHERE ch.note_id = n.id) AS chunk_count
                FROM local_notes n
                JOIN local_courses c ON c.id = n.course_id
            """
            params: tuple[str, ...] = ()
            if course_id is not None:
                sql += " WHERE n.course_id = ?"
                params = (str(course_id),)
            sql += " ORDER BY n.created_at DESC"
            rows = conn.execute(sql, params).fetchall()
            return [
                LocalNoteRead(
                    id=UUID(str(r["id"])),
                    course_id=UUID(str(r["course_id"])),
                    course_code=str(r["course_code"]),
                    title=str(r["title"]),
                    content_md=str(r["content_md"]),
                    unit_title=r["unit_title"],
                    topic_title=r["topic_title"],
                    chunk_count=int(r["chunk_count"]),
                    created_at=datetime.fromisoformat(str(r["created_at"])),
                )
                for r in rows
            ]

    def delete_note(self, note_id: UUID) -> bool:
        with self._connect() as conn:
            chunk_ids = [
                str(r["id"])
                for r in conn.execute(
                    "SELECT id FROM local_chunks WHERE note_id = ?", (str(note_id),)
                ).fetchall()
            ]
            for cid in chunk_ids:
                conn.execute("DELETE FROM local_personal_chunks_fts WHERE chunk_id = ?", (cid,))
            conn.execute("DELETE FROM local_chunks WHERE note_id = ?", (str(note_id),))
            cur = conn.execute("DELETE FROM local_notes WHERE id = ?", (str(note_id),))
            conn.commit()
            return cur.rowcount > 0

    # --- Unified Local Hybrid Search (NumPy Cosine Vector + SQLite FTS5 BM25 + RRF + Intent) ---

    def _resolve_query_course_scopes(
        self,
        *,
        course_id: UUID | None,
        course_code: str | None,
        use_selected_scope: bool,
    ) -> tuple[list[str] | None, list[str] | None, UUID | None, str | None]:
        """Resolve scoped (shared_course_ids, local_course_ids, resolved_cid, resolved_code)."""
        if course_id is not None or course_code is not None:
            shared_pkg = self.resolve_shared_package(course_id=course_id, course_code=course_code)
            local_course = self.resolve_course(course_id=course_id, course_code=course_code)
            target_code = course_code
            resolved_cid = course_id
            if shared_pkg is not None:
                target_code = target_code or str(shared_pkg["course_code"])
                resolved_cid = resolved_cid or UUID(str(shared_pkg["course_id"]))
            if local_course is not None:
                target_code = target_code or str(local_course["code"])
                resolved_cid = resolved_cid or UUID(str(local_course["id"]))

            shared_ids: list[str] = []
            local_ids: list[str] = []
            if shared_pkg is not None:
                shared_ids.append(str(shared_pkg["course_id"]))
            if local_course is not None:
                local_ids.append(str(local_course["id"]))
            # Also match sibling personal rows by course_code if IDs differed historically
            if target_code and not local_ids:
                by_code = self.resolve_course(course_code=target_code)
                if by_code is not None:
                    local_ids.append(str(by_code["id"]))
            if target_code and not shared_ids:
                by_pkg_code = self.resolve_shared_package(course_code=target_code)
                if by_pkg_code is not None:
                    shared_ids.append(str(by_pkg_code["course_id"]))

            return shared_ids, local_ids, resolved_cid, target_code

        if use_selected_scope:
            selected = self.get_selected_courses()
            if selected:
                sel_ids = [str(s.course_id) for s in selected]
                sel_codes = {s.course_code.strip().lower() for s in selected if s.course_code}
                with self._connect() as conn:
                    local_rows = conn.execute("SELECT id, code FROM local_courses").fetchall()
                    pkg_rows = conn.execute(
                        "SELECT course_id, course_code FROM installed_shared_packages"
                    ).fetchall()
                matched_local = [
                    str(r["id"])
                    for r in local_rows
                    if str(r["id"]) in sel_ids or str(r["code"]).strip().lower() in sel_codes
                ]
                matched_shared = [
                    str(r["course_id"])
                    for r in pkg_rows
                    if str(r["course_id"]) in sel_ids
                    or str(r["course_code"]).strip().lower() in sel_codes
                ]
                return matched_shared, matched_local, None, None

        return None, None, None, None

    def _hybrid_search_table(
        self,
        *,
        source_table: Literal["shared", "local"],
        query: str,
        course_ids: list[str] | None,
        content_types: list[str] | None,
        top_k: int,
        embedder: EmbeddingProvider,
        intent: str | None = None,
    ) -> list[RetrievedChunkRead]:
        if course_ids is not None and not course_ids:
            return []

        effective_intent, _ = classify_query_intent(query, explicit_intent=intent)
        profile = get_retrieval_profile(effective_intent)

        qvec = np.asarray(embedder.embed_query(query), dtype=np.float32)
        qnorm = float(np.linalg.norm(qvec))
        if qnorm > 0:
            qvec = qvec / qnorm

        fts_plan = build_fts_query_plan(query)
        focused = {t.lower() for t in fts_plan.focused_terms}
        if not focused:
            focused = {
                tok
                for tok in re.findall(r"[a-z0-9_]+", query.lower())
                if len(tok) >= 2
            }
        fts_match_expr = _build_safe_fts5_match(list(focused))

        if source_table == "shared":
            sql = """
                SELECT ch.*,
                       pkg.course_code AS course_code,
                       pkg.course_title AS course_title,
                       u.unit_number AS unit_number
                FROM local_shared_chunks ch
                JOIN installed_shared_packages pkg ON pkg.course_id = ch.course_id
                LEFT JOIN local_shared_units u
                  ON u.course_id = ch.course_id AND u.unit_key = ch.unit_key
                WHERE 1=1
            """
            fts_table = "local_shared_chunks_fts"
        else:
            sql = """
                SELECT ch.*,
                       c.code AS course_code,
                       c.title AS course_title,
                       NULL AS unit_number
                FROM local_chunks ch
                JOIN local_courses c ON c.id = ch.course_id
                WHERE 1=1
            """
            fts_table = "local_personal_chunks_fts"

        params: list[object] = []
        if course_ids is not None:
            placeholders = ",".join("?" for _ in course_ids)
            sql += f" AND ch.course_id IN ({placeholders})"
            params.extend(course_ids)
        if content_types:
            placeholders = ",".join("?" for _ in content_types)
            sql += f" AND ch.content_type IN ({placeholders})"
            params.extend(content_types)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()
            if not rows:
                return []

            fts_scores_by_id: dict[str, tuple[int, float]] = {}
            if fts_match_expr:
                try:
                    fts_sql = (
                        f"SELECT chunk_id, -bm25({fts_table}) AS score "
                        f"FROM {fts_table} WHERE {fts_table} MATCH ?"
                    )
                    fts_params: list[object] = [fts_match_expr]
                    if course_ids:
                        placeholders = ",".join("?" for _ in course_ids)
                        fts_sql += f" AND course_id IN ({placeholders})"
                        fts_params.extend(course_ids)
                    fts_sql += f" ORDER BY bm25({fts_table}) ASC LIMIT 60"
                    fts_rows = conn.execute(fts_sql, fts_params).fetchall()
                    for r_idx, fr in enumerate(fts_rows, start=1):
                        fts_scores_by_id[str(fr["chunk_id"])] = (
                            r_idx,
                            max(0.0, float(fr["score"])),
                        )
                except sqlite3.OperationalError:
                    fts_scores_by_id = {}

        row_by_id = {str(r["id"]): r for r in rows}

        # Vectorized cosine similarity matrix calculation over matching dimensions
        vec_candidates: list[tuple[str, np.ndarray]] = []
        dim = int(embedder.dimension)
        for r in rows:
            if int(r["embedding_dim"]) != dim:
                continue
            r_keys = r.keys()
            json_fb = r["embedding_json"] if "embedding_json" in r_keys else None
            arr = _blob_to_vec(r["embedding_blob"], json_fb)
            if arr is not None and arr.shape == (dim,):
                norm = float(np.linalg.norm(arr))
                if norm > 0:
                    vec_candidates.append((str(r["id"]), arr / norm))

        vec_scores_by_id: dict[str, tuple[int, float]] = {}
        if vec_candidates:
            mat = np.vstack([v for _, v in vec_candidates])
            sims = mat @ qvec
            order = np.argsort(-sims)
            for v_rank, pos in enumerate(order, start=1):
                cid = vec_candidates[int(pos)][0]
                vec_scores_by_id[cid] = (v_rank, max(0.0, float(sims[int(pos)])))

        focused_lower = list(focused)
        unit_hint = fts_plan.unit_number_hint
        scored: list[tuple[float, float, float | None, int | None, int | None, sqlite3.Row]] = []
        for cid, r in row_by_id.items():
            v_entry = vec_scores_by_id.get(cid)
            f_entry = fts_scores_by_id.get(cid)
            rrf = 0.0
            v_score = v_entry[1] if v_entry else 0.0
            v_rank = v_entry[0] if v_entry else None
            f_score = f_entry[1] if f_entry else None
            f_rank = f_entry[0] if f_entry else None

            if v_rank is not None:
                rrf += profile.vector_weight / (_LOCAL_RRF_K + v_rank)
            if f_rank is not None:
                rrf += profile.fts_weight / (_LOCAL_RRF_K + f_rank)
            rrf += 0.025 * v_score

            lowered_chunk = str(r["chunk_text"]).lower()
            if focused_lower:
                exact_hits = sum(
                    1
                    for tok in focused_lower
                    if re.search(rf"(?<![a-z0-9_]){re.escape(tok)}(?![a-z0-9_])", lowered_chunk)
                )
                rrf += 0.018 * (exact_hits / len(focused_lower))

            ped_type = str(r["pedagogical_type"])
            ct = str(r["content_type"])
            rrf += 0.35 * (
                profile.pedagogical_boosts.get(ped_type, 0.0)
                + profile.content_type_boosts.get(ct, 0.0)
            )
            if unit_hint is not None:
                u_num = r["unit_number"]
                u_title = str(r["unit_title"] or "")
                if u_num == unit_hint or re.search(rf"\bunit\s*0*{unit_hint}\b", u_title, re.I):
                    rrf += 0.028

            # Keep meaningful candidates
            if v_score >= 0.15 or f_rank is not None or not focused:
                scored.append((rrf, v_score, f_score, v_rank, f_rank, r))

        # Fallback if strict threshold filtered all rows with matching tokens
        if not scored and rows:
            for cid, r in row_by_id.items():
                v_entry = vec_scores_by_id.get(cid)
                v_score = v_entry[1] if v_entry else 0.0
                v_rank = v_entry[0] if v_entry else None
                c_tokens = set(re.findall(r"[a-z0-9_]+", str(r["chunk_text"]).lower()))
                overlap = (len(focused & c_tokens) / len(focused)) if focused else 0.0
                if v_score > 0.05 or overlap > 0.0:
                    scored.append(
                        (0.03 * v_score + 0.02 * overlap, v_score, overlap, v_rank, None, r)
                    )

        scored.sort(key=lambda item: item[0], reverse=True)
        top_items = scored[: max(1, min(top_k, 20))]

        results: list[RetrievedChunkRead] = []
        is_shared = source_table == "shared"
        for rrf, v_score, f_score, v_rank, f_rank, r in top_items:
            local_cid = UUID(str(r["course_id"]))
            r_keys = r.keys()
            raw_doc_id = (
                r["document_id"]
                if "document_id" in r_keys and r["document_id"]
                else (r["note_id"] if "note_id" in r_keys else None)
            )
            doc_uuid = (
                UUID(str(raw_doc_id))
                if raw_doc_id
                else uuid.uuid5(local_cid, str(r["id"]))
            )
            unit_ref = (
                UnitRef(
                    id=uuid.uuid5(local_cid, str(r["unit_title"])),
                    unit_number=r["unit_number"] if "unit_number" in r_keys else None,
                    title=str(r["unit_title"]),
                )
                if r["unit_title"]
                else None
            )
            topic_ref = (
                TopicRef(
                    id=uuid.uuid5(local_cid, str(r["topic_title"])),
                    title=str(r["topic_title"]),
                )
                if r["topic_title"]
                else None
            )
            contributor = (
                (r["contributor_name"] if "contributor_name" in r_keys else None)
                or "University Contributor"
                if is_shared
                else "Personal Local (Private)"
            )
            knowledge_src: Literal["shared", "local"] = "shared" if is_shared else "local"
            source_origin: Literal["shared_university_library", "personal_local_knowledge"] = (
                "shared_university_library" if is_shared else "personal_local_knowledge"
            )
            results.append(
                RetrievedChunkRead(
                    chunk_id=UUID(str(r["id"])),
                    text=str(r["chunk_text"]),
                    pedagogical_type=str(r["pedagogical_type"]),
                    token_count=int(r["token_count"]),
                    knowledge_source=knowledge_src,
                    is_adjacent_expansion=False,
                    citation=CitationRead(
                        chunk_id=UUID(str(r["id"])),
                        document_id=doc_uuid,
                        document_title=str(r["source_title"]),
                        content_type=str(r["content_type"]),
                        attribution_author=contributor,
                        course=CourseRef(
                            id=local_cid,
                            code=str(r["course_code"]),
                            title=str(r["course_title"]),
                        ),
                        unit=unit_ref,
                        topic=topic_ref,
                        page_number=r["page_number"],
                        slide_number=r["slide_number"],
                        lecture_number=r["lecture_number"] if "lecture_number" in r_keys else None,
                        heading_path=r["heading_path"],
                        asset_ids=[],
                        knowledge_source=knowledge_src,
                        source_origin=source_origin,
                        contributor_name=contributor,
                        local_course_id=None if is_shared else str(local_cid),
                    ),
                    scores=RetrievalScoreBreakdown(
                        vector_score=round(v_score, 4),
                        vector_rank=v_rank,
                        fts_score=round(f_score, 4) if f_score is not None else None,
                        fts_rank=f_rank,
                        rrf_score=round(rrf, 4),
                        rerank_score=None,
                        final_score=round(rrf, 4),
                    ),
                )
            )
        return results

    def query(
        self,
        *,
        query: str,
        course_id: UUID | None = None,
        course_code: str | None = None,
        content_types: list[str] | None = None,
        top_k: int = 6,
        max_chars: int = 10000,
        embedder: EmbeddingProvider | None = None,
        source_scope: KnowledgeSource = "local",
        intent: str | None = None,
        use_selected_scope: bool = True,
    ) -> LocalQueryResponse:
        """Hybrid FTS5 + float32 dense-vector search across shared packages and personal DB."""
        shared_ids, local_ids, resolved_cid, resolved_code = self._resolve_query_course_scopes(
            course_id=course_id,
            course_code=course_code,
            use_selected_scope=use_selected_scope,
        )
        active_embedder = embedder or get_desktop_embedding_provider()

        if source_scope == "local":
            results = self._hybrid_search_table(
                source_table="local",
                query=query,
                course_ids=local_ids,
                content_types=content_types,
                top_k=top_k,
                embedder=active_embedder,
                intent=intent,
            )
            return LocalQueryResponse(
                course_id=resolved_cid,
                course_code=resolved_code,
                query=query,
                source="local",
                sources_searched=["local"],
                total_returned=len(results),
                results=results,
            )

        if source_scope == "shared":
            results = self._hybrid_search_table(
                source_table="shared",
                query=query,
                course_ids=shared_ids,
                content_types=content_types,
                top_k=top_k,
                embedder=active_embedder,
                intent=intent,
            )
            return LocalQueryResponse(
                course_id=resolved_cid,
                course_code=resolved_code,
                query=query,
                source="shared",
                sources_searched=["shared"],
                total_returned=len(results),
                results=results,
            )

        # source_scope == "both": search downloaded university packages + private personal docs
        shared_hits = self._hybrid_search_table(
            source_table="shared",
            query=query,
            course_ids=shared_ids,
            content_types=content_types,
            top_k=top_k,
            embedder=active_embedder,
            intent=intent,
        )
        local_hits = self._hybrid_search_table(
            source_table="local",
            query=query,
            course_ids=local_ids,
            content_types=content_types,
            top_k=top_k,
            embedder=active_embedder,
            intent=intent,
        )
        merged, _ = merge_retrieval_chunks(
            shared_chunks=shared_hits,
            local_chunks=local_hits,
            top_k=top_k,
            max_chars=max_chars,
        )
        return LocalQueryResponse(
            course_id=resolved_cid,
            course_code=resolved_code,
            query=query,
            source="both",
            sources_searched=["shared", "local"],
            total_returned=len(merged),
            results=merged,
        )

    # --- Shared Course Packages (Download / Offline Import / Catalog Cache) ---

    def cache_catalog(self, catalog: StudyOSCatalog) -> None:
        cache_path = self.kb_dir / "catalog_cache.json"
        cache_path.write_text(catalog.model_dump_json(indent=2), encoding="utf-8")

    def load_cached_catalog(self) -> StudyOSCatalog | None:
        cache_path = self.kb_dir / "catalog_cache.json"
        if not cache_path.is_file():
            return None
        try:
            return StudyOSCatalog.model_validate_json(cache_path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def upsert_download_status(
        self,
        *,
        course_id: UUID,
        course_code: str,
        course_title: str,
        status: Literal[
            "queued",
            "downloading",
            "verifying",
            "installing",
            "downloaded",
            "failed",
        ],
        bytes_downloaded: int = 0,
        total_bytes: int = 0,
        resumed_from_bytes: int = 0,
        error_message: str | None = None,
    ) -> PackageDownloadStatusRead:
        pct = (
            round(min(100.0, (bytes_downloaded / total_bytes) * 100.0), 2)
            if total_bytes > 0
            else (100.0 if status == "downloaded" else 0.0)
        )
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO package_download_jobs (
                    course_id, course_code, course_title, status, bytes_downloaded,
                    total_bytes, progress_pct, resumed_from_bytes, error_message, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(course_id) DO UPDATE SET
                    course_code=excluded.course_code,
                    course_title=excluded.course_title,
                    status=excluded.status,
                    bytes_downloaded=excluded.bytes_downloaded,
                    total_bytes=excluded.total_bytes,
                    progress_pct=excluded.progress_pct,
                    resumed_from_bytes=excluded.resumed_from_bytes,
                    error_message=excluded.error_message,
                    updated_at=excluded.updated_at
                """,
                (
                    str(course_id),
                    course_code.strip().upper(),
                    course_title.strip(),
                    status,
                    int(bytes_downloaded),
                    int(total_bytes),
                    float(pct),
                    int(resumed_from_bytes),
                    error_message,
                    now,
                ),
            )
            conn.commit()
        return PackageDownloadStatusRead(
            course_id=course_id,
            course_code=course_code.strip().upper(),
            course_title=course_title.strip(),
            status=status,
            bytes_downloaded=int(bytes_downloaded),
            total_bytes=int(total_bytes),
            progress_pct=float(pct),
            resumed_from_bytes=int(resumed_from_bytes),
            error_message=error_message,
            updated_at=datetime.fromisoformat(now),
        )

    def list_download_statuses(self) -> list[PackageDownloadStatusRead]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM package_download_jobs ORDER BY updated_at DESC"
            ).fetchall()
            return [
                PackageDownloadStatusRead(
                    course_id=UUID(str(r["course_id"])),
                    course_code=str(r["course_code"]),
                    course_title=str(r["course_title"]),
                    status=cast(
                        Literal[
                            "queued",
                            "downloading",
                            "verifying",
                            "installing",
                            "downloaded",
                            "failed",
                        ],
                        str(r["status"]),
                    ),
                    bytes_downloaded=int(r["bytes_downloaded"]),
                    total_bytes=int(r["total_bytes"]),
                    progress_pct=float(r["progress_pct"]),
                    resumed_from_bytes=int(r["resumed_from_bytes"]),
                    error_message=r["error_message"],
                    updated_at=datetime.fromisoformat(str(r["updated_at"])),
                )
                for r in rows
            ]

    def _installed_row_to_read(
        self, conn: sqlite3.Connection, row: sqlite3.Row
    ) -> InstalledSharedPackageRead:
        cid = str(row["course_id"])
        docs_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM local_shared_documents WHERE course_id = ?", (cid,)
            ).fetchone()[0]
        )
        chunks_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM local_shared_chunks WHERE course_id = ?", (cid,)
            ).fetchone()[0]
        )
        units_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM local_shared_units WHERE course_id = ?", (cid,)
            ).fetchone()[0]
        )
        topics_count = int(
            conn.execute(
                "SELECT COUNT(*) FROM local_shared_topics WHERE course_id = ?", (cid,)
            ).fetchone()[0]
        )
        selected = (
            conn.execute(
                "SELECT 1 FROM selected_mcp_courses WHERE course_id = ?", (cid,)
            ).fetchone()
            is not None
        )
        backup_row = conn.execute(
            "SELECT previous_version_label, backup_archive_path FROM installed_package_backups "
            "WHERE course_id = ?",
            (cid,),
        ).fetchone()
        has_backup = bool(
            backup_row is not None and Path(str(backup_row["backup_archive_path"])).is_file()
        )
        return InstalledSharedPackageRead(
            course_id=UUID(cid),
            package_id=str(row["package_id"]),
            course_code=str(row["course_code"]),
            course_title=str(row["course_title"]),
            university_slug=row["university_slug"],
            university_name=row["university_name"],
            program_code=row["program_code"],
            program_name=row["program_name"],
            branch_code=row["branch_code"],
            branch_name=row["branch_name"],
            academic_year_label=row["academic_year_label"],
            semester_number=row["semester_number"],
            semester_label=row["semester_label"],
            academic_session=row["academic_session"],
            version_label=str(row["version_label"]),
            package_mode=cast(Literal["processed", "full"], str(row["package_mode"])),
            vector_encoding=cast(
                Literal["float32", "float16"], str(row["vector_encoding"] or "float32")
            ),
            embedding_model=str(row["embedding_model"]),
            embedding_dimension=int(row["embedding_dimension"]),
            package_checksum=str(row["package_checksum"]),
            archive_path=row["archive_path"],
            archive_size_bytes=int(row["archive_size_bytes"] or 0),
            documents_count=docs_count,
            chunks_count=chunks_count,
            units_count=units_count,
            topics_count=topics_count,
            selected_for_mcp=selected,
            has_rollback_backup=has_backup,
            backup_version_label=str(backup_row["previous_version_label"])
            if has_backup and backup_row is not None
            else None,
            installed_at=datetime.fromisoformat(str(row["installed_at"])),
        )

    def list_installed_packages(self) -> list[InstalledSharedPackageRead]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM installed_shared_packages ORDER BY course_code ASC"
            ).fetchall()
            return [self._installed_row_to_read(conn, r) for r in rows]

    def get_installed_package(self, course_id: UUID) -> InstalledSharedPackageRead | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM installed_shared_packages WHERE course_id = ?",
                (str(course_id),),
            ).fetchone()
            return self._installed_row_to_read(conn, row) if row is not None else None

    def install_shared_package(
        self,
        package_source: Path | bytes,
        *,
        course_id_override: UUID | None = None,
        expected_archive_sha256: str | None = None,
        select_for_mcp: bool = True,
        check_model_compatibility: bool = True,
        save_backup: bool = True,
    ) -> InstalledSharedPackageRead:
        """Verify and atomically install a shared *.studyos.zip package into SQLite."""
        raw_bytes = (
            Path(package_source).read_bytes()
            if isinstance(package_source, Path)
            else package_source
        )
        archive_sha = hashlib.sha256(raw_bytes).hexdigest()
        if expected_archive_sha256 and archive_sha != expected_archive_sha256.strip().lower():
            raise ValueError(
                f"Archive SHA-256 mismatch: expected {expected_archive_sha256}, got {archive_sha}"
            )

        loaded = _load_package_archive(raw_bytes)
        issues = _validate_archive_vectors_and_integrity(loaded)
        errors = [i for i in issues if i.severity == "error"]
        if errors:
            raise ValueError(f"Invalid course package: {errors[0].message}")

        manifest = loaded.manifest
        cls = manifest.academic_classification
        prov = manifest.embedding_provenance

        if check_model_compatibility:
            settings = get_settings()
            if (
                prov.model_name != settings.embedding_model_name
                or int(prov.dimension) != int(settings.embedding_dimension)
                or bool(prov.normalize_embeddings) != bool(settings.embedding_normalize)
            ):
                raise ValueError(
                    f"Package embedding model '{prov.model_name}' ({prov.dimension}d) "
                    f"is incompatible with local runtime '{settings.embedding_model_name}' "
                    f"({settings.embedding_dimension}d)."
                )

        pkg_ns = uuid.UUID("8b2d5f4a-6e44-4d0e-9401-43b59086e811")
        resolved_course_id = (
            course_id_override
            or cls.course_id
            or uuid.uuid5(
                pkg_ns,
                (
                    f"course:{cls.university_slug.lower()}:{cls.program_code.lower()}:"
                    f"{(cls.branch_code or 'common').lower()}:{cls.course_code.lower()}"
                ),
            )
        )
        cid_str = str(resolved_course_id)
        now = datetime.now(UTC).isoformat()

        code_slug = re.sub(r"[^a-z0-9]+", "-", cls.course_code.strip().lower()).strip("-") or "pkg"
        ver_slug = (
            re.sub(r"[^a-z0-9]+", "-", cls.course_version_label.strip().lower()).strip("-") or "v1"
        )
        archive_dest = self.kb_dir / "packages" / f"{code_slug}_{ver_slug}.studyos.zip"
        archive_dest.parent.mkdir(parents=True, exist_ok=True)
        archive_dest.write_bytes(raw_bytes)

        unit_title_by_key = {u.unit_key: u.title for u in manifest.hierarchy.units}
        topic_title_by_key = {t.topic_key: t.title for t in manifest.hierarchy.topics}

        orig_local_paths: dict[str, str] = {}
        for d in manifest.documents:
            if (
                d.include_original
                and d.original_archive_path
                and d.original_archive_path in loaded.file_blobs
            ):
                out_orig = (
                    self.kb_dir
                    / "packages"
                    / cid_str
                    / "originals"
                    / f"{d.doc_key}_{Path(d.original_filename).name}"
                )
                out_orig.parent.mkdir(parents=True, exist_ok=True)
                out_orig.write_bytes(loaded.file_blobs[d.original_archive_path])
                orig_local_paths[d.doc_key] = str(out_orig)

        with self._connect() as conn:
            # 1. Snapshot prior package for rollback + capture learning progress before cascade
            existing_pkg = conn.execute(
                "SELECT * FROM installed_shared_packages "
                "WHERE course_id = ? OR LOWER(course_code) = LOWER(?)",
                (cid_str, cls.course_code.strip()),
            ).fetchone()

            saved_progress: list[dict[str, object]] = []
            if existing_pkg is not None:
                old_cid_main = str(existing_pkg["course_id"])
                prog_rows = conn.execute(
                    """
                    SELECT p.*, t.topic_key, t.slug, t.title
                    FROM local_learning_progress p
                    LEFT JOIN local_shared_topics t
                      ON t.course_id = p.course_id AND t.id = p.topic_id
                    WHERE p.course_id = ?
                    """,
                    (old_cid_main,),
                ).fetchall()
                for pr in prog_rows:
                    saved_progress.append(
                        {
                            "topic_id": str(pr["topic_id"]),
                            "topic_key": str(pr["topic_key"]) if pr["topic_key"] else None,
                            "slug": str(pr["slug"]) if pr["slug"] else None,
                            "title": str(pr["title"]) if pr["title"] else None,
                            "status": str(pr["status"]),
                            "difficulty": pr["difficulty"],
                            "marked_for_revision": int(pr["marked_for_revision"]),
                            "revision_count": int(pr["revision_count"]),
                            "updated_at": str(pr["updated_at"]),
                        }
                    )

                is_upgrade = (
                    str(existing_pkg["package_checksum"]) != manifest.package_checksum
                    or str(existing_pkg["version_label"]) != cls.course_version_label
                )
                prev_archive = (
                    Path(str(existing_pkg["archive_path"]))
                    if existing_pkg["archive_path"]
                    else None
                )
                if save_backup and is_upgrade and prev_archive and prev_archive.is_file():
                    prev_ver_slug = (
                        re.sub(
                            r"[^a-z0-9]+",
                            "-",
                            str(existing_pkg["version_label"]).strip().lower(),
                        ).strip("-")
                        or "prev"
                    )
                    backup_dest = (
                        self.kb_dir
                        / "packages"
                        / "backups"
                        / f"{cid_str}_{prev_ver_slug}.studyos.zip"
                    )
                    backup_dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(prev_archive, backup_dest)
                    was_selected = (
                        conn.execute(
                            "SELECT 1 FROM selected_mcp_courses WHERE course_id = ?",
                            (old_cid_main,),
                        ).fetchone()
                        is not None
                    )
                    conn.execute(
                        """
                        INSERT INTO installed_package_backups (
                            course_id, previous_package_id, previous_version_label,
                            previous_checksum, backup_archive_path,
                            previous_selected_for_mcp, backed_up_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(course_id) DO UPDATE SET
                            previous_package_id=excluded.previous_package_id,
                            previous_version_label=excluded.previous_version_label,
                            previous_checksum=excluded.previous_checksum,
                            backup_archive_path=excluded.backup_archive_path,
                            previous_selected_for_mcp=excluded.previous_selected_for_mcp,
                            backed_up_at=excluded.backed_up_at
                        """,
                        (
                            cid_str,
                            str(existing_pkg["package_id"]),
                            str(existing_pkg["version_label"]),
                            str(existing_pkg["package_checksum"]),
                            str(backup_dest),
                            1 if was_selected else 0,
                            now,
                        ),
                    )

            # Remove prior shared package rows for same course_id/code (leaves personal intact)
            prior_ids = [
                str(r["course_id"])
                for r in conn.execute(
                    "SELECT course_id FROM installed_shared_packages "
                    "WHERE course_id = ? OR LOWER(course_code) = LOWER(?)",
                    (cid_str, cls.course_code.strip()),
                ).fetchall()
            ]
            for old_cid in prior_ids:
                conn.execute("DELETE FROM local_shared_chunks_fts WHERE course_id = ?", (old_cid,))
                conn.execute(
                    "DELETE FROM installed_shared_packages WHERE course_id = ?", (old_cid,)
                )
                if old_cid != cid_str:
                    conn.execute(
                        "DELETE FROM selected_mcp_courses WHERE course_id = ?", (old_cid,)
                    )

            conn.execute(
                """
                INSERT INTO installed_shared_packages (
                    course_id, package_id, course_code, course_title,
                    university_slug, university_name, program_code, program_name,
                    branch_code, branch_name, academic_year_label, semester_number,
                    semester_label, academic_session, version_label, package_mode,
                    vector_encoding, archive_size_bytes,
                    embedding_provider, embedding_model, embedding_version,
                    embedding_dimension, normalize_embeddings, package_checksum,
                    archive_path, installed_at, manifest_json
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    cid_str,
                    manifest.package_id,
                    cls.course_code.strip().upper(),
                    cls.course_title.strip(),
                    cls.university_slug,
                    cls.university_name,
                    cls.program_code,
                    cls.program_name,
                    cls.branch_code,
                    cls.branch_name,
                    cls.academic_year_label,
                    int(cls.semester_number),
                    cls.semester_label,
                    cls.academic_session,
                    cls.course_version_label,
                    manifest.package_mode,
                    prov.vector_encoding,
                    len(raw_bytes),
                    prov.provider,
                    prov.model_name,
                    prov.model_version,
                    int(prov.dimension),
                    1 if prov.normalize_embeddings else 0,
                    manifest.package_checksum,
                    str(archive_dest),
                    now,
                    manifest.model_dump_json(),
                ),
            )

            for u in manifest.hierarchy.units:
                uid = str(uuid.uuid5(pkg_ns, f"{cid_str}:unit:{u.unit_key}"))
                conn.execute(
                    """
                    INSERT INTO local_shared_units (
                        id, course_id, unit_key, unit_number, title, description, sequence_order
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        uid,
                        cid_str,
                        u.unit_key,
                        u.unit_number,
                        u.title,
                        u.description,
                        u.sequence_order,
                    ),
                )

            for t in manifest.hierarchy.topics:
                tid = str(uuid.uuid5(pkg_ns, f"{cid_str}:topic:{t.topic_key}"))
                conn.execute(
                    """
                    INSERT INTO local_shared_topics (
                        id, course_id, unit_key, topic_key, title, slug,
                        description, summary_text, difficulty_level, sequence_order
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        tid,
                        cid_str,
                        t.unit_key,
                        t.topic_key,
                        t.title,
                        t.slug,
                        t.description,
                        t.summary_text,
                        t.difficulty_level,
                        t.sequence_order,
                    ),
                )

            doc_id_by_key: dict[str, str] = {}
            doc_entry_by_key = {d.doc_key: d for d in manifest.documents}
            for d in manifest.documents:
                did = str(uuid.uuid5(pkg_ns, f"{cid_str}:doc:{d.doc_key}"))
                doc_id_by_key[d.doc_key] = did
                conn.execute(
                    """
                    INSERT INTO local_shared_documents (
                        id, course_id, doc_key, title, original_filename, content_type,
                        instructor_name, course_section, attribution_author,
                        attribution_source, license_type, chunk_count, sha256_hash,
                        original_local_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        did,
                        cid_str,
                        d.doc_key,
                        d.title,
                        d.original_filename,
                        d.content_type,
                        d.instructor_name,
                        d.course_section,
                        d.attribution_author or manifest.created_by_name,
                        d.attribution_source or f"package:{manifest.package_id}",
                        d.license_type,
                        d.chunk_count,
                        d.sha256_hash,
                        orig_local_paths.get(d.doc_key),
                    ),
                )

            fts_batch: list[tuple[str, str, str, str]] = []
            for ch in loaded.chunks:
                ch_id = str(uuid.uuid5(pkg_ns, f"{cid_str}:chunk:{ch.chunk_key}"))
                d_entry = doc_entry_by_key[ch.doc_key]
                heading_path = str(ch.source_metadata.get("heading_path") or "")
                contributor = (
                    d_entry.attribution_author
                    or d_entry.instructor_name
                    or manifest.created_by_name
                )
                unit_title = unit_title_by_key.get(ch.unit_key) if ch.unit_key else None
                topic_title = topic_title_by_key.get(ch.topic_key) if ch.topic_key else None
                conn.execute(
                    """
                    INSERT INTO local_shared_chunks (
                        id, course_id, document_id, source_title, contributor_name,
                        chunk_text, chunk_hash, token_count, embedding_blob,
                        embedding_model, embedding_dim, content_type, pedagogical_type,
                        unit_key, unit_title, topic_key, topic_title,
                        page_number, slide_number, lecture_number, sequence_number, heading_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ch_id,
                        cid_str,
                        doc_id_by_key[ch.doc_key],
                        d_entry.title,
                        contributor,
                        ch.chunk_text,
                        ch.chunk_hash,
                        ch.token_count,
                        _vec_to_blob(ch.vector),
                        prov.model_name,
                        int(prov.dimension),
                        d_entry.content_type,
                        ch.pedagogical_type,
                        ch.unit_key,
                        unit_title,
                        ch.topic_key,
                        topic_title,
                        ch.page_number,
                        ch.slide_number,
                        ch.lecture_number,
                        ch.sequence_number,
                        heading_path or None,
                    ),
                )
                fts_batch.append((ch_id, cid_str, heading_path, ch.chunk_text))

            conn.executemany(_FTS_INSERT_SHARED, fts_batch)
            # Re-link preserved learning progress onto new deterministic topic IDs
            if saved_progress:
                new_topics = conn.execute(
                    "SELECT id, topic_key, slug, title FROM local_shared_topics "
                    "WHERE course_id = ?",
                    (cid_str,),
                ).fetchall()
                by_key = {str(r["topic_key"]): str(r["id"]) for r in new_topics}
                by_slug = {str(r["slug"]).lower(): str(r["id"]) for r in new_topics if r["slug"]}
                by_title = {str(r["title"]).strip().lower(): str(r["id"]) for r in new_topics}
                for sp in saved_progress:
                    target_tid = (
                        by_key.get(str(sp["topic_key"]))
                        if sp["topic_key"]
                        else None
                    )
                    if target_tid is None and sp["slug"]:
                        target_tid = by_slug.get(str(sp["slug"]).lower())
                    if target_tid is None and sp["title"]:
                        target_tid = by_title.get(str(sp["title"]).strip().lower())
                    if target_tid is not None:
                        conn.execute(
                            """
                            INSERT INTO local_learning_progress (
                                course_id, topic_id, status, difficulty,
                                marked_for_revision, revision_count, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT(course_id, topic_id) DO UPDATE SET
                                status=excluded.status,
                                difficulty=excluded.difficulty,
                                marked_for_revision=excluded.marked_for_revision,
                                revision_count=excluded.revision_count,
                                updated_at=excluded.updated_at
                            """,
                            (
                                cid_str,
                                target_tid,
                                sp["status"],
                                sp["difficulty"],
                                sp["marked_for_revision"],
                                sp["revision_count"],
                                sp["updated_at"],
                            ),
                        )

            if select_for_mcp:
                conn.execute(
                    """
                    INSERT INTO selected_mcp_courses (
                        course_id, course_code, course_title, knowledge_source, selected_at
                    ) VALUES (?, ?, ?, 'shared', ?)
                    ON CONFLICT(course_id) DO UPDATE SET
                        course_code=excluded.course_code,
                        course_title=excluded.course_title
                    """,
                    (cid_str, cls.course_code.strip().upper(), cls.course_title.strip(), now),
                )
            conn.commit()

        installed = self.get_installed_package(resolved_course_id)
        assert installed is not None
        return installed

    def remove_installed_package(
        self, course_id: UUID, *, delete_archive: bool = True
    ) -> bool:
        """Remove a downloaded shared package without touching personal documents or notes."""
        cid_str = str(course_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT archive_path FROM installed_shared_packages WHERE course_id = ?",
                (cid_str,),
            ).fetchone()
            if row is None:
                return False
            archive_path_str = row["archive_path"]
            conn.execute("DELETE FROM local_shared_chunks_fts WHERE course_id = ?", (cid_str,))
            conn.execute("DELETE FROM selected_mcp_courses WHERE course_id = ?", (cid_str,))
            conn.execute("DELETE FROM installed_shared_packages WHERE course_id = ?", (cid_str,))
            conn.commit()
        if delete_archive and archive_path_str:
            p = Path(str(archive_path_str))
            if p.is_file():
                p.unlink()
        return True

    def rollback_installed_package(self, course_id: UUID) -> InstalledSharedPackageRead:
        """Roll back an upgraded course package to its saved prior snapshot."""
        cid_str = str(course_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM installed_package_backups WHERE course_id = ?",
                (cid_str,),
            ).fetchone()
        if row is None:
            raise ValueError("No rollback backup snapshot found for this course.")
        backup_path = Path(str(row["backup_archive_path"]))
        if not backup_path.is_file():
            raise ValueError("Rollback backup archive is missing on disk.")
        was_selected = bool(row["previous_selected_for_mcp"])
        restored = self.install_shared_package(
            backup_path,
            course_id_override=course_id,
            select_for_mcp=was_selected,
            check_model_compatibility=False,
            save_backup=False,
        )
        with self._connect() as conn:
            conn.execute("DELETE FROM installed_package_backups WHERE course_id = ?", (cid_str,))
            conn.commit()
        backup_path.unlink(missing_ok=True)
        return self.get_installed_package(course_id) or restored

    # --- Local Course Hierarchy & Learning Progress (MCP Parity) ---

    def _load_manifest_for_course(
        self, conn: sqlite3.Connection, course_id: UUID
    ) -> tuple[sqlite3.Row | None, dict[str, object] | None]:
        row = conn.execute(
            "SELECT * FROM installed_shared_packages WHERE course_id = ?",
            (str(course_id),),
        ).fetchone()
        if row is None:
            return None, None
        try:
            manifest = json.loads(str(row["manifest_json"]))
        except Exception:
            manifest = None
        return row, manifest

    def get_local_course_details(self, course_id: UUID) -> dict[str, object] | None:
        cid_str = str(course_id)
        with self._connect() as conn:
            pkg_row = conn.execute(
                "SELECT * FROM installed_shared_packages WHERE course_id = ?",
                (cid_str,),
            ).fetchone()
            local_row = conn.execute(
                "SELECT * FROM local_courses WHERE id = ?",
                (cid_str,),
            ).fetchone()
            if pkg_row is None and local_row is None:
                return None

            code = str(pkg_row["course_code"] if pkg_row else local_row["code"])
            title = str(pkg_row["course_title"] if pkg_row else local_row["title"])
            program = (
                pkg_row["program_name"]
                if pkg_row is not None
                else (local_row["program_name"] if local_row is not None else None)
            )
            semester = (
                pkg_row["semester_label"]
                if pkg_row is not None
                else (local_row["semester_label"] if local_row is not None else None)
            )
            branch = (
                pkg_row["branch_code"]
                if pkg_row is not None
                else (local_row["branch_code"] if local_row is not None else None)
            )
            selected = (
                conn.execute(
                    "SELECT 1 FROM selected_mcp_courses WHERE course_id = ?", (cid_str,)
                ).fetchone()
                is not None
            )

            ct_rows = conn.execute(
                """
                SELECT DISTINCT content_type FROM local_shared_documents WHERE course_id = ?
                UNION
                SELECT DISTINCT content_type FROM local_documents WHERE course_id = ?
                """,
                (cid_str, cid_str),
            ).fetchall()
            units = conn.execute(
                "SELECT * FROM local_shared_units WHERE course_id = ? ORDER BY sequence_order ASC",
                (cid_str,),
            ).fetchall()
            topic_counts = {
                str(r["unit_key"]): int(r["cnt"])
                for r in conn.execute(
                    "SELECT unit_key, COUNT(*) AS cnt FROM local_shared_topics "
                    "WHERE course_id = ? AND unit_key IS NOT NULL GROUP BY unit_key",
                    (cid_str,),
                ).fetchall()
            }
            return {
                "id": cid_str,
                "code": code,
                "title": title,
                "description": local_row["description"] if local_row else None,
                "program": program,
                "branch": branch,
                "semester": semester,
                "selected_for_mcp": selected,
                "shared_package_installed": pkg_row is not None,
                "version_label": pkg_row["version_label"] if pkg_row else None,
                "available_content_types": sorted(str(r[0]) for r in ct_rows if r[0]),
                "units_summary": [
                    {
                        "id": str(u["id"]),
                        "unit_number": u["unit_number"],
                        "title": str(u["title"]),
                        "topic_count": topic_counts.get(str(u["unit_key"]), 0),
                    }
                    for u in units
                ],
            }

    def get_local_course_outline(
        self, course_id: UUID, *, include_subtopics: bool = False
    ) -> dict[str, object] | None:
        cid_str = str(course_id)
        with self._connect() as conn:
            pkg_row, manifest = self._load_manifest_for_course(conn, course_id)
            local_row = conn.execute(
                "SELECT * FROM local_courses WHERE id = ?", (cid_str,)
            ).fetchone()
            if pkg_row is None and local_row is None:
                return None

            subtopics_by_key: dict[str, list[dict[str, str]]] = {}
            if include_subtopics and isinstance(manifest, dict):
                hier = manifest.get("hierarchy") or {}
                if isinstance(hier, dict):
                    for t_entry in hier.get("topics") or []:
                        tkey = str(t_entry.get("topic_key") or "")
                        subs = []
                        for idx, st in enumerate(t_entry.get("subtopics") or [], start=1):
                            st_title = str(st.get("title") or "")
                            subs.append(
                                {
                                    "id": str(
                                        uuid.uuid5(
                                            uuid.UUID("8b2d5f4a-6e44-4d0e-9401-43b59086e811"),
                                            f"{cid_str}:subtopic:{tkey}:{idx}:{st_title}",
                                        )
                                    ),
                                    "title": st_title,
                                }
                            )
                        subtopics_by_key[tkey] = subs

            units = conn.execute(
                "SELECT * FROM local_shared_units WHERE course_id = ? ORDER BY sequence_order ASC",
                (cid_str,),
            ).fetchall()
            topics = conn.execute(
                "SELECT * FROM local_shared_topics WHERE course_id = ? ORDER BY sequence_order ASC",
                (cid_str,),
            ).fetchall()

            topics_by_unit: dict[str | None, list[dict[str, object]]] = {}
            for t in topics:
                t_obj: dict[str, object] = {
                    "id": str(t["id"]),
                    "title": str(t["title"]),
                    "difficulty_level": t["difficulty_level"],
                    "sequence_order": int(t["sequence_order"]),
                }
                if include_subtopics:
                    t_obj["subtopics"] = subtopics_by_key.get(str(t["topic_key"]), [])
                topics_by_unit.setdefault(t["unit_key"], []).append(t_obj)

            return {
                "course_id": cid_str,
                "code": str(pkg_row["course_code"] if pkg_row else local_row["code"]),
                "course_title": str(pkg_row["course_title"] if pkg_row else local_row["title"]),
                "units": [
                    {
                        "id": str(u["id"]),
                        "unit_number": u["unit_number"],
                        "title": str(u["title"]),
                        "description": u["description"],
                        "topics": topics_by_unit.get(str(u["unit_key"]), []),
                    }
                    for u in units
                ],
            }

    def get_local_unit_outline(
        self, course_id: UUID, unit_id: UUID
    ) -> dict[str, object] | None:
        outline = self.get_local_course_outline(course_id, include_subtopics=True)
        if outline is None:
            return None
        uid_str = str(unit_id)
        for u in outline["units"]:  # type: ignore[attr-defined]
            if str(u["id"]) == uid_str:
                return {
                    "course_id": str(course_id),
                    "unit": {
                        "id": u["id"],
                        "unit_number": u["unit_number"],
                        "title": u["title"],
                        "description": u.get("description"),
                    },
                    "topics": u["topics"],
                }
        return None

    def get_local_topic_outline(
        self, course_id: UUID, topic_id: UUID
    ) -> dict[str, object] | None:
        cid_str = str(course_id)
        tid_str = str(topic_id)
        with self._connect() as conn:
            topic = conn.execute(
                "SELECT * FROM local_shared_topics WHERE course_id = ? AND id = ?",
                (cid_str, tid_str),
            ).fetchone()
            if topic is None:
                return None

            _, manifest = self._load_manifest_for_course(conn, course_id)
            subtopics: list[dict[str, str]] = []
            if isinstance(manifest, dict):
                for t_entry in (manifest.get("hierarchy") or {}).get("topics") or []:
                    if str(t_entry.get("topic_key")) == str(topic["topic_key"]):
                        for idx, st in enumerate(t_entry.get("subtopics") or [], start=1):
                            st_title = str(st.get("title") or "")
                            subtopics.append(
                                {
                                    "id": str(
                                        uuid.uuid5(
                                            uuid.UUID("8b2d5f4a-6e44-4d0e-9401-43b59086e811"),
                                            f"{cid_str}:subtopic:{topic['topic_key']}:{idx}:{st_title}",
                                        )
                                    ),
                                    "title": st_title,
                                }
                            )
                        break

            ped_rows = conn.execute(
                "SELECT DISTINCT pedagogical_type FROM local_shared_chunks "
                "WHERE course_id = ? AND topic_key = ?",
                (cid_str, str(topic["topic_key"])),
            ).fetchall()
            doc_rows = conn.execute(
                """
                SELECT DISTINCT d.id, d.title, d.content_type
                FROM local_shared_documents d
                JOIN local_shared_chunks ch ON ch.document_id = d.id
                WHERE ch.course_id = ? AND ch.topic_key = ?
                """,
                (cid_str, str(topic["topic_key"])),
            ).fetchall()
            unit_row = (
                conn.execute(
                    "SELECT title FROM local_shared_units WHERE course_id = ? AND unit_key = ?",
                    (cid_str, str(topic["unit_key"])),
                ).fetchone()
                if topic["unit_key"]
                else None
            )
            return {
                "topic": {
                    "id": str(topic["id"]),
                    "title": str(topic["title"]),
                    "unit_title": str(unit_row["title"]) if unit_row else None,
                    "description": topic["description"],
                    "summary_text": topic["summary_text"],
                    "difficulty_level": topic["difficulty_level"],
                },
                "subtopics": subtopics,
                "available_material_types": sorted(str(r[0]) for r in ped_rows if r[0]),
                "source_documents": [
                    {
                        "id": str(r["id"]),
                        "title": str(r["title"]),
                        "content_type": str(r["content_type"]),
                    }
                    for r in doc_rows
                ],
            }

    def get_local_topic_prerequisites(
        self, course_id: UUID, topic_id: UUID, *, recursive_depth: int = 1
    ) -> dict[str, object] | None:
        cid_str = str(course_id)
        tid_str = str(topic_id)
        max_depth = max(1, min(recursive_depth, 3))
        with self._connect() as conn:
            topic_rows = conn.execute(
                "SELECT * FROM local_shared_topics WHERE course_id = ?", (cid_str,)
            ).fetchall()
            by_id = {str(r["id"]): r for r in topic_rows}
            by_key = {str(r["topic_key"]): r for r in topic_rows}
            target = by_id.get(tid_str)
            if target is None:
                return None

            unit_by_key = {
                str(u["unit_key"]): u
                for u in conn.execute(
                    "SELECT * FROM local_shared_units WHERE course_id = ?", (cid_str,)
                ).fetchall()
            }
            status_map = {
                str(r["topic_id"]): str(r["status"])
                for r in conn.execute(
                    "SELECT topic_id, status FROM local_learning_progress WHERE course_id = ?",
                    (cid_str,),
                ).fetchall()
            }
            _, manifest = self._load_manifest_for_course(conn, course_id)
            prereq_keys_by_key: dict[str, list[str]] = {}
            if isinstance(manifest, dict):
                for t_entry in (manifest.get("hierarchy") or {}).get("topics") or []:
                    prereq_keys_by_key[str(t_entry.get("topic_key"))] = list(
                        t_entry.get("prerequisite_topic_keys") or []
                    )

            prereqs_out: list[dict[str, object]] = []
            visited = {str(target["topic_key"])}
            queue: list[tuple[str, int]] = [(str(target["topic_key"]), 0)]
            while queue:
                curr_key, depth = queue.pop(0)
                if depth >= max_depth:
                    continue
                for pkey in prereq_keys_by_key.get(curr_key, []):
                    if pkey in visited or pkey not in by_key:
                        continue
                    visited.add(pkey)
                    pr = by_key[pkey]
                    pr_id = str(pr["id"])
                    unit_obj = unit_by_key.get(str(pr["unit_key"])) if pr["unit_key"] else None
                    prereqs_out.append(
                        {
                            "topic_id": pr_id,
                            "title": str(pr["title"]),
                            "unit_title": str(unit_obj["title"]) if unit_obj else None,
                            "strength": "required",
                            "depth": depth + 1,
                            "student_status": status_map.get(pr_id, "not_started"),
                        }
                    )
                    queue.append((pkey, depth + 1))

            return {
                "course_id": cid_str,
                "topic_id": tid_str,
                "topic_title": str(target["title"]),
                "prerequisites": prereqs_out,
            }

    def get_local_learning_progress(self, course_id: UUID) -> dict[str, object] | None:
        cid_str = str(course_id)
        with self._connect() as conn:
            pkg_row = conn.execute(
                "SELECT course_code, course_title FROM installed_shared_packages "
                "WHERE course_id = ?",
                (cid_str,),
            ).fetchone()
            local_row = conn.execute(
                "SELECT code, title FROM local_courses WHERE id = ?", (cid_str,)
            ).fetchone()
            if pkg_row is None and local_row is None:
                return None

            topics = conn.execute(
                "SELECT * FROM local_shared_topics WHERE course_id = ? ORDER BY sequence_order ASC",
                (cid_str,),
            ).fetchall()
            prog_map = {
                str(r["topic_id"]): r
                for r in conn.execute(
                    "SELECT * FROM local_learning_progress WHERE course_id = ?", (cid_str,)
                ).fetchall()
            }
            items: list[dict[str, object]] = []
            completed = 0
            in_progress = 0
            for t in topics:
                tid = str(t["id"])
                p = prog_map.get(tid)
                st = str(p["status"]) if p else "not_started"
                if st == "completed":
                    completed += 1
                elif st == "in_progress":
                    in_progress += 1
                items.append(
                    {
                        "topic_id": tid,
                        "title": str(t["title"]),
                        "status": st,
                        "difficulty": p["difficulty"] if p else None,
                        "marked_for_revision": bool(p["marked_for_revision"]) if p else False,
                        "revision_count": int(p["revision_count"]) if p else 0,
                        "updated_at": p["updated_at"] if p else None,
                    }
                )
            total = len(items)
            pct = round((completed / total) * 100.0, 2) if total > 0 else 0.0
            return {
                "course_id": cid_str,
                "course_code": str(pkg_row["course_code"] if pkg_row else local_row["code"]),
                "course_title": str(pkg_row["course_title"] if pkg_row else local_row["title"]),
                "total_topics": total,
                "completed_count": completed,
                "in_progress_count": in_progress,
                "not_started_count": max(0, total - completed - in_progress),
                "completion_percentage": pct,
                "topics": items,
            }

    def update_local_learning_progress(
        self,
        *,
        course_id: UUID,
        topic_id: UUID,
        status: str | None = None,
        difficulty: str | None = None,
        marked_for_revision: bool | None = None,
        increment_revision_count: bool = False,
        confirm_explicit: bool = True,
    ) -> dict[str, object]:
        if status == "completed" and not confirm_explicit:
            raise ValueError(
                "CONFIRM_EXPLICIT_REQUIRED: Marking a topic completed requires "
                "confirm_explicit=True."
            )
        if status is not None and status not in {"not_started", "in_progress", "completed"}:
            raise ValueError(f"Invalid learning status '{status}'")
        if difficulty is not None and difficulty not in {"easy", "medium", "hard"}:
            raise ValueError(f"Invalid difficulty '{difficulty}'")

        cid_str = str(course_id)
        tid_str = str(topic_id)
        now = datetime.now(UTC).isoformat()
        with self._connect() as conn:
            topic = conn.execute(
                "SELECT * FROM local_shared_topics WHERE course_id = ? AND id = ?",
                (cid_str, tid_str),
            ).fetchone()
            if topic is None:
                raise ValueError("Topic not found in this local course")

            existing = conn.execute(
                "SELECT * FROM local_learning_progress WHERE course_id = ? AND topic_id = ?",
                (cid_str, tid_str),
            ).fetchone()
            new_status = (
                status
                if status is not None
                else (str(existing["status"]) if existing else "not_started")
            )
            new_diff = (
                difficulty
                if difficulty is not None
                else (existing["difficulty"] if existing else None)
            )
            new_rev = (
                (1 if marked_for_revision else 0)
                if marked_for_revision is not None
                else (int(existing["marked_for_revision"]) if existing else 0)
            )
            new_count = (int(existing["revision_count"]) if existing else 0) + (
                1 if increment_revision_count else 0
            )
            conn.execute(
                """
                INSERT INTO local_learning_progress (
                    course_id, topic_id, status, difficulty,
                    marked_for_revision, revision_count, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(course_id, topic_id) DO UPDATE SET
                    status=excluded.status,
                    difficulty=excluded.difficulty,
                    marked_for_revision=excluded.marked_for_revision,
                    revision_count=excluded.revision_count,
                    updated_at=excluded.updated_at
                """,
                (cid_str, tid_str, new_status, new_diff, new_rev, new_count, now),
            )
            conn.commit()
            return {
                "course_id": cid_str,
                "topic_id": tid_str,
                "topic_title": str(topic["title"]),
                "status": new_status,
                "difficulty": new_diff,
                "marked_for_revision": bool(new_rev),
                "revision_count": new_count,
                "updated_at": now,
            }

    def get_local_next_learning_topic(self, course_id: UUID) -> dict[str, object] | None:
        cid_str = str(course_id)
        with self._connect() as conn:
            topics = conn.execute(
                "SELECT * FROM local_shared_topics WHERE course_id = ? ORDER BY sequence_order ASC",
                (cid_str,),
            ).fetchall()
            if not topics:
                return None
            status_map = {
                str(r["topic_id"]): str(r["status"])
                for r in conn.execute(
                    "SELECT topic_id, status FROM local_learning_progress WHERE course_id = ?",
                    (cid_str,),
                ).fetchall()
            }
            _, manifest = self._load_manifest_for_course(conn, course_id)
            by_key = {str(t["topic_key"]): t for t in topics}
            prereq_keys_by_key: dict[str, list[str]] = {}
            if isinstance(manifest, dict):
                for t_entry in (manifest.get("hierarchy") or {}).get("topics") or []:
                    prereq_keys_by_key[str(t_entry.get("topic_key"))] = list(
                        t_entry.get("prerequisite_topic_keys") or []
                    )

            for t in topics:
                tid = str(t["id"])
                if status_map.get(tid, "not_started") == "completed":
                    continue
                tkey = str(t["topic_key"])
                unmet = [
                    str(by_key[pk]["title"])
                    for pk in prereq_keys_by_key.get(tkey, [])
                    if pk in by_key
                    and status_map.get(str(by_key[pk]["id"]), "not_started") != "completed"
                ]
                if not unmet:
                    return {
                        "course_id": cid_str,
                        "recommended_topic": {
                            "topic_id": tid,
                            "title": str(t["title"]),
                            "status": status_map.get(tid, "not_started"),
                        },
                        "reason": "All prerequisites satisfied.",
                    }

            # Fallback to first incomplete topic
            for t in topics:
                tid = str(t["id"])
                if status_map.get(tid, "not_started") != "completed":
                    return {
                        "course_id": cid_str,
                        "recommended_topic": {
                            "topic_id": tid,
                            "title": str(t["title"]),
                            "status": status_map.get(tid, "not_started"),
                        },
                        "reason": "Next incomplete topic in syllabus order.",
                    }
            return {
                "course_id": cid_str,
                "recommended_topic": None,
                "reason": "All course topics are completed!",
            }

    def get_local_revision_topics(
        self, course_id: UUID, *, include_hard_topics: bool = True
    ) -> dict[str, object]:
        cid_str = str(course_id)
        with self._connect() as conn:
            topics = {
                str(r["id"]): r
                for r in conn.execute(
                    "SELECT * FROM local_shared_topics WHERE course_id = ? "
                    "ORDER BY sequence_order ASC",
                    (cid_str,),
                ).fetchall()
            }
            prog_rows = conn.execute(
                "SELECT * FROM local_learning_progress WHERE course_id = ?", (cid_str,)
            ).fetchall()
            items: list[dict[str, object]] = []
            for p in prog_rows:
                tid = str(p["topic_id"])
                if tid not in topics:
                    continue
                is_rev = bool(p["marked_for_revision"])
                is_hard = str(p["difficulty"] or "") == "hard"
                if is_rev or (include_hard_topics and is_hard):
                    items.append(
                        {
                            "topic_id": tid,
                            "title": str(topics[tid]["title"]),
                            "status": str(p["status"]),
                            "difficulty": p["difficulty"],
                            "marked_for_revision": is_rev,
                            "revision_count": int(p["revision_count"]),
                        }
                    )
            return {
                "course_id": cid_str,
                "total": len(items),
                "topics": items,
            }
