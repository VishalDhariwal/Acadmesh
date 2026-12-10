from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import sys
from pathlib import Path
from typing import cast
from uuid import UUID

import httpx
import uvicorn
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.local_app import create_local_app
from app.local_mcp import create_local_mcp_server
from app.models.academic import AcademicProgram, AcademicYear, Semester
from app.schemas.documents import DocumentContentType
from app.schemas.local_kb import LocalNoteCreate
from app.schemas.packages import (
    LocalDocumentInput,
    PackageAcademicClassification,
    PackageCourseOffering,
    PackageHierarchy,
    PackageMode,
    VectorEncoding,
)
from app.schemas.retrieval import KnowledgeSource
from app.services.auth_service import create_or_promote_admin, ensure_default_university
from app.services.catalog_service import publish_static_catalog
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.package_service import (
    build_course_package,
    export_db_course_package,
    inspect_and_self_check_package,
)
from app.services.source_router import execute_local_runtime_retrieval


async def _seed_admin(email: str, password: str, full_name: str) -> None:
    async with AsyncSessionLocal() as db:
        user = await create_or_promote_admin(
            db, email=email, password=password, full_name=full_name
        )
        print(f"Admin ready: {user.email} (id={user.id}, roles={[r.role for r in user.roles]})")


async def _seed_demo_hierarchy() -> None:
    async with AsyncSessionLocal() as db:
        uni = await ensure_default_university(db)
        program = await db.scalar(
            select(AcademicProgram).where(
                AcademicProgram.university_id == uni.id, AcademicProgram.code == "BTECH-CSE"
            )
        )
        if program is None:
            program = AcademicProgram(
                university_id=uni.id,
                name="B.Tech Computer Science and Engineering",
                code="BTECH-CSE",
                degree_type="B.Tech",
                duration_years=4,
            )
            db.add(program)
            await db.flush()

        year = await db.scalar(
            select(AcademicYear).where(
                AcademicYear.university_id == uni.id, AcademicYear.label == "2026-27"
            )
        )
        if year is None:
            year = AcademicYear(
                university_id=uni.id,
                label="2026-27",
                is_current=True,
            )
            db.add(year)
            await db.flush()

        sem = await db.scalar(
            select(Semester).where(
                Semester.program_id == program.id,
                Semester.academic_year_id == year.id,
                Semester.number == 5,
            )
        )
        if sem is None:
            sem = Semester(
                program_id=program.id,
                academic_year_id=year.id,
                number=5,
                label="Semester 5",
            )
            db.add(sem)

        await db.commit()
        print(
            f"Seeded university '{uni.name}', program '{program.code}', "
            f"year '{year.label}', semester 5."
        )


def _parse_doc_arg(raw_spec: str, default_type: str = "professor_ppt") -> LocalDocumentInput:
    """Parse `--doc path[:content_type[:title]]` cleanly (preserving Windows drive prefixes)."""
    path_str = raw_spec
    content_type = default_type
    title: str | None = None
    if "::" in raw_spec:
        parts = raw_spec.split("::", 2)
        path_str = parts[0]
        if len(parts) >= 2 and parts[1].strip():
            content_type = parts[1].strip()
        if len(parts) >= 3 and parts[2].strip():
            title = parts[2].strip()
    elif ":" in raw_spec and not Path(raw_spec).exists():
        # Support `path:content_type[:title]` when POSIX path uses colon separators
        candidate_parts = raw_spec.split(":", 2)
        if len(candidate_parts[0]) > 2:
            path_str = candidate_parts[0]
            if len(candidate_parts) >= 2 and candidate_parts[1].strip():
                content_type = candidate_parts[1].strip()
            if len(candidate_parts) >= 3 and candidate_parts[2].strip():
                title = candidate_parts[2].strip()
    return LocalDocumentInput(
        file_path=path_str,
        content_type=cast(DocumentContentType, content_type),
        title=title,
    )


def _cmd_export_package(args: argparse.Namespace) -> int:
    hierarchy: PackageHierarchy | None = None
    if args.hierarchy_json:
        hierarchy = PackageHierarchy.model_validate_json(
            Path(args.hierarchy_json).read_text(encoding="utf-8")
        )

    docs: list[LocalDocumentInput] = [_parse_doc_arg(d) for d in (args.doc or [])]
    if args.docs_json:
        raw_docs = json.loads(Path(args.docs_json).read_text(encoding="utf-8"))
        docs.extend(LocalDocumentInput.model_validate(item) for item in raw_docs)

    offerings: list[PackageCourseOffering] = []
    if args.offerings_json:
        raw_offs = json.loads(Path(args.offerings_json).read_text(encoding="utf-8"))
        offerings = [PackageCourseOffering.model_validate(item) for item in raw_offs]

    classification = PackageAcademicClassification(
        university_slug=args.university_slug,
        university_name=args.university_name,
        program_code=args.program_code,
        program_name=args.program_name,
        branch_code=args.branch_code,
        branch_name=args.branch_name,
        academic_year_label=args.academic_year,
        semester_number=args.semester,
        semester_label=f"Semester {args.semester}",
        course_code=args.course_code,
        course_title=args.course_title,
        academic_session=args.academic_session,
        course_section=args.course_section,
        course_version_label=args.version_label,
        additional_offerings=offerings,
    )

    output_path = Path(args.output)
    manifest = build_course_package(
        classification=classification,
        documents=docs,
        output_path=output_path,
        hierarchy=hierarchy,
        package_mode=cast(PackageMode, args.package_mode),
        vector_encoding=cast(VectorEncoding, args.vector_encoding),
        created_by_email=args.contributor_email,
        created_by_name=args.contributor_name,
        unpacked=bool(args.unpacked),
    )
    summary = {
        "package_id": manifest.package_id,
        "package_mode": manifest.package_mode,
        "output": str(output_path),
        "course_code": manifest.academic_classification.course_code,
        "documents": len(manifest.documents),
        "total_chunks": manifest.total_chunks,
        "embedding_model": manifest.embedding_provenance.model_name,
        "embedding_dimension": manifest.embedding_provenance.dimension,
    }
    if args.self_check_query:
        check = inspect_and_self_check_package(
            output_path,
            query=args.self_check_query,
            top_k=args.top_k,
        )
        summary["self_check"] = check.model_dump(mode="json")
    print(json.dumps(summary, indent=2))
    return 0


def _cmd_check_package(args: argparse.Namespace) -> int:
    result = inspect_and_self_check_package(
        Path(args.package),
        query=args.query,
        top_k=args.top_k,
    )
    print(json.dumps(result.model_dump(mode="json"), indent=2))
    return 0 if result.valid else 1


def _cmd_export_db_package(args: argparse.Namespace) -> int:
    async def _run() -> dict[str, object]:
        async with AsyncSessionLocal() as db:
            manifest = await export_db_course_package(
                db,
                course_id=UUID(args.course_id),
                output_path=Path(args.output),
                package_mode=cast(PackageMode, args.package_mode),
                vector_encoding=cast(VectorEncoding, args.vector_encoding),
                version_label=args.version_label,
                changelog=args.changelog,
                unpacked=bool(args.unpacked),
            )
            return {
                "package_id": manifest.package_id,
                "course_code": manifest.academic_classification.course_code,
                "version_label": manifest.academic_classification.course_version_label,
                "vector_encoding": manifest.embedding_provenance.vector_encoding,
                "total_chunks": manifest.total_chunks,
                "output": str(args.output),
            }

    print(json.dumps(asyncio.run(_run()), indent=2))
    return 0


def _cmd_publish_static_catalog(args: argparse.Namespace) -> int:
    inputs: list[Path] = [Path(p) for p in (args.package or [])]
    if args.packages_dir:
        src_dir = Path(args.packages_dir).expanduser().resolve()
        inputs.extend(sorted(src_dir.glob("*.zip")))
    catalog = publish_static_catalog(
        package_paths=inputs,
        output_dir=Path(args.output_dir),
        base_url=args.base_url,
        catalog_id=args.catalog_id,
        catalog_version=args.catalog_version,
    )
    print(
        json.dumps(
            {
                "catalog_id": catalog.catalog_id,
                "courses_count": len(catalog.courses),
                "output": str(Path(args.output_dir) / "catalog.json"),
            },
            indent=2,
        )
    )
    return 0


def _cmd_publish_package(args: argparse.Namespace) -> int:
    pkg_path = Path(args.package)
    if not pkg_path.is_file():
        print(json.dumps({"error": f"Package file not found: {pkg_path}"}))
        return 1

    endpoint = "/api/v1/packages/validate" if args.dry_run else "/api/v1/packages/import"
    url = f"{args.server_url.rstrip('/')}{endpoint}"
    form_data: dict[str, str] = {
        "create_course_if_missing": "true" if args.create_course_if_missing else "false",
    }
    if args.target_course_id:
        form_data["target_course_id"] = args.target_course_id
    if not args.dry_run:
        form_data["publish_now"] = "true" if args.publish_now else "false"
        if args.version_label:
            form_data["version_label"] = args.version_label
        if args.changelog:
            form_data["changelog"] = args.changelog

    headers = {"Authorization": f"Bearer {args.token}"}
    with pkg_path.open("rb") as fh:
        response = httpx.post(
            url,
            headers=headers,
            data=form_data,
            files={"package_file": (pkg_path.name, fh, "application/zip")},
            timeout=120.0,
        )
    print(json.dumps(response.json(), indent=2))
    return 0 if response.status_code < 400 else 1


def _cmd_local_init(args: argparse.Namespace) -> int:
    store = LocalKnowledgeStore(kb_dir=args.kb_dir)
    print(json.dumps(store.get_health().model_dump(mode="json"), indent=2))
    return 0


def _cmd_local_ingest(args: argparse.Namespace) -> int:
    store = LocalKnowledgeStore(kb_dir=args.kb_dir)
    file_path = Path(args.file).expanduser().resolve()
    res = store.ingest_document(
        course_code=args.course_code,
        course_title=args.course_title,
        filename=file_path.name,
        raw_bytes=file_path.read_bytes(),
        content_type=cast(DocumentContentType, args.content_type),
        title=args.title,
        unit_title=args.unit_title,
        topic_title=args.topic_title,
    )
    print(json.dumps(res.model_dump(mode="json"), indent=2))
    return 0


def _cmd_local_note(args: argparse.Namespace) -> int:
    store = LocalKnowledgeStore(kb_dir=args.kb_dir)
    note = store.create_note(
        LocalNoteCreate(
            course_code=args.course_code,
            title=args.title,
            content_md=args.content,
            unit_title=args.unit_title,
            topic_title=args.topic_title,
        )
    )
    print(json.dumps(note.model_dump(mode="json"), indent=2))
    return 0


def _cmd_local_query(args: argparse.Namespace) -> int:
    store = LocalKnowledgeStore(kb_dir=args.kb_dir)
    res = asyncio.run(
        execute_local_runtime_retrieval(
            store,
            query=args.query,
            source=cast(KnowledgeSource, args.source),
            course_code=args.course_code,
            top_k=args.top_k,
            shared_url=args.shared_url,
            shared_token=args.shared_token,
        )
    )
    print(json.dumps(res.model_dump(mode="json"), indent=2))
    return 0


def _cmd_local_serve(args: argparse.Namespace) -> int:
    local_app = create_local_app(
        kb_dir=args.kb_dir,
        shared_url=args.shared_url,
        shared_token=args.shared_token,
        catalog_url=args.catalog_url,
    )
    uvicorn.run(local_app, host=args.host, port=args.port, log_level="info")
    return 0


def _cmd_local_mcp_stdio(args: argparse.Namespace) -> int:
    # MCP stdio requires stdout exclusively for JSON-RPC frames; direct logs to stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, force=True)
    server = create_local_mcp_server(
        kb_dir=args.kb_dir,
        shared_url=args.shared_url,
        shared_token=args.shared_token,
    )
    asyncio.run(server.run_stdio_async())
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="StudyOS administrative & contributor CLI")
    subparsers = parser.add_subparsers(dest="command", required=True)

    admin_parser = subparsers.add_parser("seed-admin", help="Create or promote an admin user")
    admin_parser.add_argument("--email", required=True)
    admin_parser.add_argument("--name", required=True)
    admin_parser.add_argument("--password", required=False)

    subparsers.add_parser("seed-demo-hierarchy", help="Seed default program, year, and semester")

    exp = subparsers.add_parser(
        "export-package",
        help="Run local ingestion Stages 2-5 offline and export a portable StudyOS course package",
    )
    exp.add_argument("--university-slug", default="bennett-university")
    exp.add_argument("--university-name", default="Bennett University")
    exp.add_argument("--program-code", required=True)
    exp.add_argument("--program-name", required=True)
    exp.add_argument("--branch-code", default=None)
    exp.add_argument("--branch-name", default=None)
    exp.add_argument("--academic-year", required=True)
    exp.add_argument("--semester", type=int, required=True)
    exp.add_argument("--course-code", required=True)
    exp.add_argument("--course-title", required=True)
    exp.add_argument("--academic-session", default="Monsoon 2026")
    exp.add_argument("--course-section", default=None)
    exp.add_argument("--version-label", default="v1.0")
    exp.add_argument("--package-mode", choices=["processed", "full"], default="processed")
    exp.add_argument("--vector-encoding", choices=["float32", "float16"], default="float16")
    exp.add_argument("--offerings-json", default=None)
    exp.add_argument("--hierarchy-json", default=None)
    exp.add_argument("--docs-json", default=None)
    exp.add_argument("--doc", action="append", default=[])
    exp.add_argument("--contributor-email", default=None)
    exp.add_argument("--contributor-name", default=None)
    exp.add_argument("--unpacked", action="store_true")
    exp.add_argument("--output", required=True)
    exp.add_argument("--self-check-query", default=None)
    exp.add_argument("--top-k", type=int, default=5)

    edb = subparsers.add_parser(
        "export-db-package",
        help="Export approved DB course to a portable package without re-embedding",
    )
    edb.add_argument("--course-id", required=True)
    edb.add_argument("--package-mode", choices=["processed", "full"], default="processed")
    edb.add_argument("--vector-encoding", choices=["float32", "float16"], default="float16")
    edb.add_argument("--version-label", default=None)
    edb.add_argument("--changelog", default=None)
    edb.add_argument("--unpacked", action="store_true")
    edb.add_argument("--output", required=True)

    pcat = subparsers.add_parser(
        "publish-static-catalog",
        help="Build static catalog.json + versioned *.studyos.zip bundles for Releases / CDN",
    )
    pcat.add_argument("--packages-dir", default=None)
    pcat.add_argument("--package", action="append", default=[])
    pcat.add_argument("--output-dir", required=True)
    pcat.add_argument("--base-url", default=None)
    pcat.add_argument("--catalog-id", default="studyos-public")
    pcat.add_argument("--catalog-version", type=int, default=1)

    chk = subparsers.add_parser(
        "check-package",
        help="Validate a local course package and run an offline retrieval self-check",
    )
    chk.add_argument("--package", required=True)
    chk.add_argument("--query", default=None)
    chk.add_argument("--top-k", type=int, default=5)

    pub = subparsers.add_parser(
        "publish-package",
        help="Validate or import a local course package into a central StudyOS server",
    )
    pub.add_argument("--package", required=True)
    pub.add_argument("--server-url", default="http://localhost:8000")
    pub.add_argument("--token", required=True)
    pub.add_argument("--target-course-id", default=None)
    pub.add_argument("--create-course-if-missing", action="store_true")
    pub.add_argument("--publish-now", action="store_true")
    pub.add_argument("--version-label", default=None)
    pub.add_argument("--changelog", default=None)
    pub.add_argument("--dry-run", action="store_true")

    linit = subparsers.add_parser("local-init", help="Initialize private Mode B local KB store")
    linit.add_argument("--kb-dir", default=None)

    ling = subparsers.add_parser(
        "local-ingest", help="Ingest personal PDF/PPTX/DOCX/TXT into private Mode B storage"
    )
    ling.add_argument("--kb-dir", default=None)
    ling.add_argument("--course-code", required=True)
    ling.add_argument("--course-title", default=None)
    ling.add_argument("--file", required=True)
    ling.add_argument("--content-type", default="lecture_notes")
    ling.add_argument("--title", default=None)
    ling.add_argument("--unit-title", default=None)
    ling.add_argument("--topic-title", default=None)

    lnote = subparsers.add_parser(
        "local-note", help="Create and index a personal Markdown note in Mode B storage"
    )
    lnote.add_argument("--kb-dir", default=None)
    lnote.add_argument("--course-code", required=True)
    lnote.add_argument("--title", required=True)
    lnote.add_argument("--content", required=True)
    lnote.add_argument("--unit-title", default=None)
    lnote.add_argument("--topic-title", default=None)

    lq = subparsers.add_parser(
        "local-query", help="Query private local or bridged Mode C knowledge"
    )
    lq.add_argument("--kb-dir", default=None)
    lq.add_argument("--course-code", default=None)
    lq.add_argument("--query", required=True)
    lq.add_argument("--source", choices=["local", "shared", "both"], default="local")
    lq.add_argument("--top-k", type=int, default=6)
    lq.add_argument("--shared-url", default=None)
    lq.add_argument("--shared-token", default=None)

    lsrv = subparsers.add_parser(
        "local-serve", help="Run Mode B local HTTP + Streamable HTTP MCP runtime"
    )
    lsrv.add_argument("--kb-dir", default=None)
    lsrv.add_argument("--host", default="127.0.0.1")
    lsrv.add_argument("--port", type=int, default=8765)
    lsrv.add_argument("--catalog-url", default=None)
    lsrv.add_argument("--shared-url", default=None)
    lsrv.add_argument("--shared-token", default=None)

    lstdio = subparsers.add_parser(
        "local-mcp-stdio", help="Run Mode B local MCP server over stdio transport"
    )
    lstdio.add_argument("--kb-dir", default=None)
    lstdio.add_argument("--shared-url", default=None)
    lstdio.add_argument("--shared-token", default=None)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "seed-admin":
        password = args.password or getpass.getpass("Admin password: ")
        asyncio.run(_seed_admin(args.email, password, args.name))
        return 0
    if args.command == "seed-demo-hierarchy":
        asyncio.run(_seed_demo_hierarchy())
        return 0
    if args.command == "export-package":
        return _cmd_export_package(args)
    if args.command == "export-db-package":
        return _cmd_export_db_package(args)
    if args.command == "publish-static-catalog":
        return _cmd_publish_static_catalog(args)
    if args.command == "check-package":
        return _cmd_check_package(args)
    if args.command == "publish-package":
        return _cmd_publish_package(args)
    if args.command == "local-init":
        return _cmd_local_init(args)
    if args.command == "local-ingest":
        return _cmd_local_ingest(args)
    if args.command == "local-note":
        return _cmd_local_note(args)
    if args.command == "local-query":
        return _cmd_local_query(args)
    if args.command == "local-serve":
        return _cmd_local_serve(args)
    if args.command == "local-mcp-stdio":
        return _cmd_local_mcp_stdio(args)
    return 1


def main_mcp_stdio(argv: list[str] | None = None) -> int:
    """Direct entrypoint for `studyos-mcp` stdio MCP server."""
    extra = list(argv) if argv is not None else sys.argv[1:]
    return main(["local-mcp-stdio", *extra])


if __name__ == "__main__":
    raise SystemExit(main())
