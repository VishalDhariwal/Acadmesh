from __future__ import annotations

import json
import math
import os
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import cast
from uuid import UUID

from app.core.config import get_settings
from app.schemas.documents import DocumentContentType
from app.schemas.local_kb import (
    LocalCourseCreate,
    LocalCourseRead,
    LocalDocumentRead,
    LocalHealthResponse,
    LocalNoteCreate,
    LocalNoteRead,
    LocalQueryResponse,
)
from app.schemas.retrieval import (
    CitationRead,
    CourseRef,
    RetrievalScoreBreakdown,
    RetrievedChunkRead,
    UnitRef,
)
from app.services.ingestion.chunker import build_semantic_chunks, compute_chunk_hash
from app.services.ingestion.extractors import ExtractedSection, extract_document
from app.services.ingestion.structurer import structure_sections_in_memory
from app.services.ingestion.validator import validate_uploaded_file
from app.services.ml.embeddings import EmbeddingProvider, get_embedding_provider
from app.services.retrieval.fts import build_fts_query_plan


def resolve_local_kb_dir(kb_dir: str | Path | None = None) -> Path:
    """Resolve Mode B private local knowledge base directory cleanly."""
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
    return base


def _cosine_sim(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


class LocalKnowledgeStore:
    """Strictly private SQLite-backed Mode B store isolated from central shared PostgreSQL."""

    def __init__(self, kb_dir: str | Path | None = None) -> None:
        self.kb_dir = resolve_local_kb_dir(kb_dir)
        self.db_path = self.kb_dir / "studyos_local.db"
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
                CREATE TABLE IF NOT EXISTS local_courses (
                    id TEXT PRIMARY KEY,
                    code TEXT NOT NULL,
                    title TEXT NOT NULL,
                    university_name TEXT,
                    program_name TEXT,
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
                """
            )
            conn.commit()

    def get_health(self, *, shared_bridge_configured: bool = False) -> LocalHealthResponse:
        settings = get_settings()
        with self._connect() as conn:
            courses_count = int(conn.execute("SELECT COUNT(*) FROM local_courses").fetchone()[0])
            docs_count = int(conn.execute("SELECT COUNT(*) FROM local_documents").fetchone()[0])
            notes_count = int(conn.execute("SELECT COUNT(*) FROM local_notes").fetchone()[0])
            chunks_count = int(conn.execute("SELECT COUNT(*) FROM local_chunks").fetchone()[0])
        return LocalHealthResponse(
            kb_dir=str(self.kb_dir),
            courses_count=courses_count,
            documents_count=docs_count,
            notes_count=notes_count,
            chunks_count=chunks_count,
            embedding_model=settings.embedding_model_name,
            embedding_dimension=int(settings.embedding_dimension),
            shared_bridge_configured=shared_bridge_configured,
        )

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
                        id, code, title, university_name, program_name, academic_year_label,
                        semester_number, semester_label, academic_session, description, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        code_norm,
                        payload.title.strip(),
                        payload.university_name,
                        payload.program_name,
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

    def _course_row_to_read(self, conn: sqlite3.Connection, row: sqlite3.Row) -> LocalCourseRead:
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
            return items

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
            if course_code:
                return conn.execute(
                    "SELECT * FROM local_courses WHERE LOWER(code) = LOWER(?)",
                    (course_code.strip(),),
                ).fetchone()
        return None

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
        course_code: str,
        course_title: str | None = None,
        filename: str,
        raw_bytes: bytes,
        content_type: DocumentContentType = "lecture_notes",
        title: str | None = None,
        unit_title: str | None = None,
        topic_title: str | None = None,
        embedder: EmbeddingProvider | None = None,
    ) -> LocalDocumentRead:
        """Process a private local document locally (Stages 1-5) without touching central server."""
        validated = validate_uploaded_file(filename=filename, raw_bytes=raw_bytes)
        extracted = extract_document(validated.extension, raw_bytes)
        if not extracted.sections:
            raise ValueError(f"Document '{filename}' yielded zero extractable sections")

        active_embedder = embedder or get_embedding_provider()
        course = self.create_or_get_course(
            LocalCourseCreate(code=course_code, title=course_title or course_code)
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
                conn.execute("DELETE FROM local_chunks WHERE document_id = ?", (doc_id,))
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
                        file_extension, file_size_bytes, sha256_hash, local_file_path, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        now,
                    ),
                )

            for sc in semantic_chunks:
                conn.execute(
                    """
                    INSERT INTO local_chunks (
                        id, course_id, document_id, note_id, source_title, chunk_text,
                        chunk_hash, token_count, embedding_json, embedding_model, embedding_dim,
                        content_type, pedagogical_type, unit_title, topic_title,
                        page_number, slide_number, sequence_number, heading_path, created_at
                    ) VALUES (?, ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        cid_str,
                        doc_id,
                        clean_title,
                        sc.chunk_text,
                        sc.chunk_hash,
                        sc.token_count,
                        json.dumps(vec_map[sc.chunk_hash]),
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

    def create_note(
        self,
        payload: LocalNoteCreate,
        *,
        embedder: EmbeddingProvider | None = None,
    ) -> LocalNoteRead:
        """Create and vector-index a private local note inside Mode B storage."""
        if payload.course_id is not None:
            row = self.resolve_course(course_id=payload.course_id)
            if row is None:
                raise ValueError("Target local course not found")
            course = LocalCourseCreate(code=str(row["code"]), title=str(row["title"]))
            course_read = self.create_or_get_course(course)
        elif payload.course_code:
            course_read = self.create_or_get_course(
                LocalCourseCreate(code=payload.course_code, title=payload.course_code)
            )
        else:
            raise ValueError("Provide either course_id or course_code for a local note")

        active_embedder = embedder or get_embedding_provider()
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
                conn.execute(
                    """
                    INSERT INTO local_chunks (
                        id, course_id, document_id, note_id, source_title, chunk_text,
                        chunk_hash, token_count, embedding_json, embedding_model, embedding_dim,
                        content_type, pedagogical_type, unit_title, topic_title,
                        page_number, slide_number, sequence_number, heading_path, created_at
                    ) VALUES (
                        ?, ?, NULL, ?, ?, ?, ?, ?, ?, ?, ?,
                        'lecture_notes', ?, ?, ?, NULL, NULL, ?, ?, ?
                    )
                    """,
                    (
                        str(uuid.uuid4()),
                        str(course_read.id),
                        note_id,
                        payload.title.strip(),
                        sc.chunk_text,
                        compute_chunk_hash(sc.chunk_text),
                        sc.token_count,
                        json.dumps(vec),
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
            conn.execute("DELETE FROM local_chunks WHERE note_id = ?", (str(note_id),))
            cur = conn.execute("DELETE FROM local_notes WHERE id = ?", (str(note_id),))
            conn.commit()
            return cur.rowcount > 0

    def query(
        self,
        *,
        query: str,
        course_id: UUID | None = None,
        course_code: str | None = None,
        content_types: list[str] | None = None,
        top_k: int = 6,
        embedder: EmbeddingProvider | None = None,
    ) -> LocalQueryResponse:
        """Hybrid dense-vector + lexical search strictly inside private local SQLite storage."""
        course_row = self.resolve_course(course_id=course_id, course_code=course_code)
        if course_row is None and (course_id is not None or course_code is not None):
            return LocalQueryResponse(
                course_id=course_id,
                course_code=course_code,
                query=query,
                source="local",
                sources_searched=["local"],
                total_returned=0,
                results=[],
            )

        active_embedder = embedder or get_embedding_provider()
        qvec = active_embedder.embed_query(query)
        fts_plan = build_fts_query_plan(query)
        focused = {t.lower() for t in fts_plan.focused_terms}
        if not focused:
            focused = {tok for tok in re.findall(r"[a-z0-9_]+", query.lower()) if len(tok) >= 2}

        sql = """
            SELECT ch.*, c.code AS course_code, c.title AS course_title
            FROM local_chunks ch
            JOIN local_courses c ON c.id = ch.course_id
            WHERE 1=1
        """
        params: list[object] = []
        if course_row is not None:
            sql += " AND ch.course_id = ?"
            params.append(str(course_row["id"]))
        if content_types:
            placeholders = ",".join("?" for _ in content_types)
            sql += f" AND ch.content_type IN ({placeholders})"
            params.extend(content_types)

        with self._connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        scored: list[tuple[float, float, float, sqlite3.Row]] = []
        for r in rows:
            v_score = 0.0
            if int(r["embedding_dim"]) == int(active_embedder.dimension):
                vec = json.loads(str(r["embedding_json"]))
                v_score = max(0.0, _cosine_sim(qvec, vec))
            c_tokens = set(re.findall(r"[a-z0-9_]+", str(r["chunk_text"]).lower()))
            l_score = (len(focused & c_tokens) / len(focused)) if focused else 0.0
            final_score = 0.72 * v_score + 0.28 * l_score
            if final_score > 0.05 or l_score > 0.0:
                scored.append((final_score, v_score, l_score, r))

        scored.sort(key=lambda item: item[0], reverse=True)
        top_items = scored[: max(1, min(top_k, 20))]

        results: list[RetrievedChunkRead] = []
        for idx, (final_score, v_score, l_score, r) in enumerate(top_items, start=1):
            local_cid = UUID(str(r["course_id"]))
            raw_doc_id = r["document_id"] or r["note_id"]
            doc_uuid = UUID(str(raw_doc_id)) if raw_doc_id else uuid.uuid5(local_cid, str(r["id"]))
            unit_ref = (
                UnitRef(
                    id=uuid.uuid5(local_cid, str(r["unit_title"])),
                    unit_number=None,
                    title=str(r["unit_title"]),
                )
                if r["unit_title"]
                else None
            )
            results.append(
                RetrievedChunkRead(
                    chunk_id=UUID(str(r["id"])),
                    text=str(r["chunk_text"]),
                    pedagogical_type=str(r["pedagogical_type"]),
                    token_count=int(r["token_count"]),
                    knowledge_source="local",
                    is_adjacent_expansion=False,
                    citation=CitationRead(
                        chunk_id=UUID(str(r["id"])),
                        document_id=doc_uuid,
                        document_title=str(r["source_title"]),
                        content_type=str(r["content_type"]),
                        attribution_author="Personal Local (Private)",
                        course=CourseRef(
                            id=local_cid,
                            code=str(r["course_code"]),
                            title=str(r["course_title"]),
                        ),
                        unit=unit_ref,
                        topic=None,
                        page_number=r["page_number"],
                        slide_number=r["slide_number"],
                        lecture_number=None,
                        heading_path=r["heading_path"],
                        asset_ids=[],
                        knowledge_source="local",
                        source_origin="personal_local_knowledge",
                        contributor_name="Personal Local (Private)",
                        local_course_id=str(local_cid),
                    ),
                    scores=RetrievalScoreBreakdown(
                        vector_score=round(v_score, 4),
                        vector_rank=idx,
                        fts_score=round(l_score, 4),
                        fts_rank=idx if l_score > 0 else None,
                        rrf_score=round(final_score, 4),
                        rerank_score=None,
                        final_score=round(final_score, 4),
                    ),
                )
            )

        resolved_cid = UUID(str(course_row["id"])) if course_row is not None else course_id
        resolved_code = str(course_row["code"]) if course_row is not None else course_code
        return LocalQueryResponse(
            course_id=resolved_cid,
            course_code=resolved_code,
            query=query,
            source="local",
            sources_searched=["local"],
            total_returned=len(results),
            results=results,
        )
