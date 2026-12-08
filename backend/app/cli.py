from __future__ import annotations

import argparse
import asyncio
import getpass
import json
from pathlib import Path
from typing import cast

import httpx
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.models.academic import AcademicProgram, AcademicYear, Semester
from app.schemas.documents import DocumentContentType
from app.schemas.packages import (
    LocalDocumentInput,
    PackageAcademicClassification,
    PackageHierarchy,
    PackageMode,
)
from app.services.auth_service import create_or_promote_admin, ensure_default_university
from app.services.package_service import build_course_package, inspect_and_self_check_package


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

    classification = PackageAcademicClassification(
        university_slug=args.university_slug,
        university_name=args.university_name,
        program_code=args.program_code,
        program_name=args.program_name,
        academic_year_label=args.academic_year,
        semester_number=args.semester,
        semester_label=f"Semester {args.semester}",
        course_code=args.course_code,
        course_title=args.course_title,
        academic_session=args.academic_session,
        course_section=args.course_section,
        course_version_label=args.version_label,
    )

    output_path = Path(args.output)
    manifest = build_course_package(
        classification=classification,
        documents=docs,
        output_path=output_path,
        hierarchy=hierarchy,
        package_mode=cast(PackageMode, args.package_mode),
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
    exp.add_argument("--academic-year", required=True)
    exp.add_argument("--semester", type=int, required=True)
    exp.add_argument("--course-code", required=True)
    exp.add_argument("--course-title", required=True)
    exp.add_argument("--academic-session", default="Monsoon 2026")
    exp.add_argument("--course-section", default=None)
    exp.add_argument("--version-label", default="v1.0")
    exp.add_argument("--package-mode", choices=["processed", "full"], default="processed")
    exp.add_argument("--hierarchy-json", default=None)
    exp.add_argument("--docs-json", default=None)
    exp.add_argument("--doc", action="append", default=[])
    exp.add_argument("--contributor-email", default=None)
    exp.add_argument("--contributor-name", default=None)
    exp.add_argument("--unpacked", action="store_true")
    exp.add_argument("--output", required=True)
    exp.add_argument("--self-check-query", default=None)
    exp.add_argument("--top-k", type=int, default=5)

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
    if args.command == "check-package":
        return _cmd_check_package(args)
    if args.command == "publish-package":
        return _cmd_publish_package(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
