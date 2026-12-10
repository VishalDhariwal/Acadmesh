from __future__ import annotations

import hashlib
import os
import re
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.academic import (
    AcademicBranch,
    AcademicProgram,
    AcademicYear,
    Course,
    CourseUnit,
    CourseVersion,
    Semester,
    Topic,
    University,
)
from app.models.documents import Document
from app.schemas.packages import (
    CatalogAcademicYearEntry,
    CatalogBranchEntry,
    CatalogCourseEntry,
    CatalogProgramEntry,
    CatalogSemesterEntry,
    CatalogUniversityEntry,
    PackageCourseOffering,
    StudyOSCatalog,
    VectorEncoding,
)
from app.services.package_service import (
    _load_package_archive,
    _validate_archive_vectors_and_integrity,
    export_db_course_package,
)


def _slug_part(value: str, fallback: str = "item") -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return (slug or fallback)[:120]


def deterministic_package_course_id(
    *,
    university_slug: str,
    program_code: str,
    branch_code: str | None,
    course_code: str,
) -> UUID:
    key = (
        f"course:{university_slug.strip().lower()}:{program_code.strip().lower()}:"
        f"{(branch_code or 'common').strip().lower()}:{course_code.strip().lower()}"
    )
    return uuid.uuid5(uuid.UUID("8b2d5f4a-6e44-4d0e-9401-43b59086e811"), key)


def resolve_catalog_cache_dir(cache_dir: str | Path | None = None) -> Path:
    if cache_dir is not None:
        base = Path(cache_dir).expanduser().resolve()
    else:
        env = os.environ.get("STUDYOS_CATALOG_CACHE_DIR")
        if env:
            base = Path(env).expanduser().resolve()
        else:
            settings = get_settings()
            storage_parent = Path(settings.local_storage_path).expanduser().resolve().parent
            base = storage_parent / "catalog_cache"
    base.mkdir(parents=True, exist_ok=True)
    return base


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def build_catalog_university_index(
    courses: list[CatalogCourseEntry],
) -> list[CatalogUniversityEntry]:
    """Assemble university -> program -> branch -> academic_year -> semester tree from courses."""
    uni_map: dict[str, dict[str, object]] = {}

    for c in courses:
        u_bucket = uni_map.setdefault(
            c.university_slug,
            {"slug": c.university_slug, "name": c.university_name, "programs": {}},
        )
        progs: dict[str, dict[str, object]] = u_bucket["programs"]  # type: ignore[assignment]

        offerings = [
            PackageCourseOffering(
                program_code=c.program_code,
                program_name=c.program_name,
                branch_code=c.branch_code,
                branch_name=c.branch_name,
                academic_year_label=c.academic_year_label,
                semester_number=c.semester_number,
                semester_label=c.semester_label,
            ),
            *c.offerings,
        ]
        for off in offerings:
            p_key = off.program_code.upper()
            p_bucket = progs.setdefault(
                p_key,
                {
                    "code": off.program_code,
                    "name": off.program_name,
                    "degree_type": c.degree_type if p_key == c.program_code.upper() else None,
                    "duration_years": c.duration_years if p_key == c.program_code.upper() else None,
                    "branches": {},
                    "years": {},
                },
            )
            if off.branch_code:
                br_map: dict[str, CatalogBranchEntry] = p_bucket["branches"]  # type: ignore[assignment]
                br_map.setdefault(
                    off.branch_code.upper(),
                    CatalogBranchEntry(
                        code=off.branch_code.upper(),
                        name=off.branch_name or off.branch_code.upper(),
                    ),
                )
            yr_map: dict[str, dict[int, CatalogSemesterEntry]] = p_bucket["years"]  # type: ignore[assignment]
            sems = yr_map.setdefault(off.academic_year_label, {})
            sems.setdefault(
                int(off.semester_number),
                CatalogSemesterEntry(
                    number=int(off.semester_number),
                    label=off.semester_label or f"Semester {off.semester_number}",
                ),
            )

    universities: list[CatalogUniversityEntry] = []
    for u_slug in sorted(uni_map):
        u_data = uni_map[u_slug]
        progs = u_data["programs"]  # type: ignore[assignment]
        prog_entries: list[CatalogProgramEntry] = []
        for p_key in sorted(progs):
            p_data = progs[p_key]
            branches = sorted(
                list(p_data["branches"].values()),  # type: ignore[attr-defined]
                key=lambda b: b.code,
            )
            yr_map = p_data["years"]  # type: ignore[assignment]
            yr_entries: list[CatalogAcademicYearEntry] = []
            for idx, yr_label in enumerate(sorted(yr_map), start=1):
                sems = sorted(yr_map[yr_label].values(), key=lambda s: s.number)  # type: ignore[attr-defined]
                yr_entries.append(
                    CatalogAcademicYearEntry(
                        label=yr_label,
                        progression_order=idx,
                        semesters=sems,
                    )
                )
            prog_entries.append(
                CatalogProgramEntry(
                    code=str(p_data["code"]),
                    name=str(p_data["name"]),
                    degree_type=p_data.get("degree_type"),  # type: ignore[arg-type]
                    duration_years=p_data.get("duration_years"),  # type: ignore[arg-type]
                    branches=branches,
                    academic_years=yr_entries,
                )
            )
        universities.append(
            CatalogUniversityEntry(
                slug=str(u_data["slug"]),
                name=str(u_data["name"]),
                programs=prog_entries,
            )
        )
    return universities


def _offering_matches(
    *,
    program_code: str,
    branch_code: str | None,
    academic_year_label: str,
    semester_number: int,
    filter_program: str | None,
    filter_branch: str | None,
    filter_year: str | None,
    filter_semester: int | None,
) -> bool:
    if filter_program and program_code.strip().lower() != filter_program.strip().lower():
        return False
    if filter_branch:
        target_br = filter_branch.strip().lower()
        # A branch_code of None means core/shared across branches in that program & semester.
        if branch_code is not None and branch_code.strip().lower() != target_br:
            return False
    if filter_year and academic_year_label.strip().lower() != filter_year.strip().lower():
        return False
    if filter_semester is not None and int(semester_number) != int(filter_semester):
        return False
    return True


def filter_catalog_courses(
    catalog: StudyOSCatalog,
    *,
    university_slug: str | None = None,
    program_code: str | None = None,
    branch_code: str | None = None,
    academic_year_label: str | None = None,
    semester_number: int | None = None,
    academic_session: str | None = None,
    query: str | None = None,
) -> list[CatalogCourseEntry]:
    """Filter catalog courses across primary and cross-listed branch/semester offerings."""
    q = query.strip().lower() if query else None
    sess = academic_session.strip().lower() if academic_session else None
    uni = university_slug.strip().lower() if university_slug else None

    matched: list[CatalogCourseEntry] = []
    for c in catalog.courses:
        if uni and c.university_slug.strip().lower() != uni:
            continue
        if sess and sess not in (c.academic_session or "").lower():
            continue
        if q and q not in c.course_code.lower() and q not in c.course_title.lower():
            if q not in (c.description or "").lower():
                continue

        candidates = [
            (
                c.program_code,
                c.branch_code,
                c.academic_year_label,
                c.semester_number,
            ),
            *[
                (o.program_code, o.branch_code, o.academic_year_label, o.semester_number)
                for o in c.offerings
            ],
        ]
        if any(
            _offering_matches(
                program_code=pc,
                branch_code=bc,
                academic_year_label=ay,
                semester_number=sn,
                filter_program=program_code,
                filter_branch=branch_code,
                filter_year=academic_year_label,
                filter_semester=semester_number,
            )
            for pc, bc, ay, sn in candidates
        ):
            matched.append(c)

    matched.sort(key=lambda item: (item.semester_number, item.course_code.lower()))
    return matched


def publish_static_catalog(
    *,
    package_paths: list[Path],
    output_dir: Path,
    base_url: str | None = None,
    catalog_id: str = "studyos-public",
    catalog_version: int = 1,
) -> StudyOSCatalog:
    """Publish verified *.studyos.zip packages + catalog.json into a static host directory."""
    if not package_paths:
        raise ValueError("At least one course package archive is required to publish catalog")

    output_dir = Path(output_dir).expanduser().resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    clean_base = base_url.rstrip("/") if base_url else None

    entries: list[CatalogCourseEntry] = []
    seen_course_ids: set[UUID] = set()

    for pkg_path in sorted(package_paths):
        src = Path(pkg_path).expanduser().resolve()
        if not src.is_file():
            raise FileNotFoundError(f"Package archive not found: {pkg_path}")
        loaded = _load_package_archive(src)
        issues = _validate_archive_vectors_and_integrity(loaded)
        errors = [i for i in issues if i.severity == "error"]
        if errors:
            raise ValueError(f"Package '{src.name}' failed validation: {errors[0].message}")

        manifest = loaded.manifest
        cls = manifest.academic_classification
        prov = manifest.embedding_provenance

        course_id = cls.course_id or deterministic_package_course_id(
            university_slug=cls.university_slug,
            program_code=cls.program_code,
            branch_code=cls.branch_code,
            course_code=cls.course_code,
        )
        if course_id in seen_course_ids:
            raise ValueError(
                f"Duplicate course_id {course_id} ('{cls.course_code}') in static catalog input"
            )
        seen_course_ids.add(course_id)

        version_slug = _slug_part(cls.course_version_label, "v1")
        course_slug = _slug_part(f"{cls.course_code}-{cls.course_title}", "course")
        rel_path = f"packages/{course_slug}/{version_slug}/{course_slug}-{version_slug}.studyos.zip"
        dest_zip = output_dir / rel_path
        dest_zip.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest_zip)

        archive_sha = _file_sha256(dest_zip)
        archive_size = dest_zip.stat().st_size
        pkg_url = f"{clean_base}/{rel_path}" if clean_base else rel_path

        contributors: list[str] = []
        if manifest.created_by_name:
            contributors.append(manifest.created_by_name)
        for d in manifest.documents:
            for person in (d.attribution_author, d.instructor_name):
                if person and person not in contributors:
                    contributors.append(person)

        version_match = re.search(r"(\d+)", cls.course_version_label)
        ver_num = int(version_match.group(1)) if version_match else 1

        entries.append(
            CatalogCourseEntry(
                course_id=course_id,
                course_code=cls.course_code,
                course_title=cls.course_title,
                description=cls.course_description,
                university_slug=cls.university_slug,
                university_name=cls.university_name,
                program_code=cls.program_code,
                program_name=cls.program_name,
                degree_type=cls.degree_type,
                duration_years=cls.duration_years,
                branch_code=cls.branch_code,
                branch_name=cls.branch_name,
                academic_year_label=cls.academic_year_label,
                semester_number=cls.semester_number,
                semester_label=cls.semester_label,
                academic_session=cls.academic_session,
                offerings=list(cls.additional_offerings),
                latest_version_label=cls.course_version_label,
                version_number=ver_num,
                package_id=manifest.package_id,
                package_mode=manifest.package_mode,
                vector_encoding=prov.vector_encoding,
                package_checksum=manifest.package_checksum,
                archive_sha256=archive_sha,
                archive_size_bytes=archive_size,
                package_url=pkg_url,
                documents_count=len(manifest.documents),
                chunks_count=manifest.total_chunks,
                units_count=len(manifest.hierarchy.units),
                topics_count=len(manifest.hierarchy.topics),
                embedding_model=prov.model_name,
                embedding_dimension=prov.dimension,
                changelog=cls.changelog,
                contributors=contributors,
                updated_at=manifest.created_at,
            )
        )

    catalog = StudyOSCatalog(
        catalog_id=catalog_id,
        catalog_version=catalog_version,
        generated_at=datetime.now(UTC),
        universities=build_catalog_university_index(entries),
        courses=sorted(entries, key=lambda c: (c.semester_number, c.course_code.lower())),
    )
    (output_dir / "catalog.json").write_text(
        catalog.model_dump_json(indent=2),
        encoding="utf-8",
    )
    return catalog


async def ensure_cached_db_course_package(
    db: AsyncSession,
    *,
    course: Course,
    cache_dir: Path | None = None,
    vector_encoding: VectorEncoding = "float16",
) -> tuple[Path, str, str]:
    """Return cached .studyos.zip path, archive_sha256, and package_checksum for an open course."""
    cache_root = resolve_catalog_cache_dir(cache_dir)
    active_ver = (
        await db.get(CourseVersion, course.active_version_id) if course.active_version_id else None
    )
    doc_sig = await db.scalar(
        select(func.max(Document.updated_at)).where(
            Document.course_id == course.id,
            Document.visibility == "shared_course",
            Document.verification_status == "approved",
            Document.is_deleted.is_(False),
        )
    )
    sig_input = f"{course.id}:{course.active_version_id}:{doc_sig}:{vector_encoding}"
    cache_key = hashlib.sha256(sig_input.encode("utf-8")).hexdigest()[:16]
    ver_slug = _slug_part(active_ver.label if active_ver else "v1", "v1")
    course_dir = cache_root / str(course.id)
    course_dir.mkdir(parents=True, exist_ok=True)
    zip_path = course_dir / f"{_slug_part(course.code)}_{ver_slug}_{cache_key}.studyos.zip"
    meta_path = course_dir / f"{_slug_part(course.code)}_{ver_slug}_{cache_key}.meta.txt"

    if zip_path.is_file() and meta_path.is_file():
        parts = meta_path.read_text(encoding="utf-8").splitlines()
        if len(parts) >= 2:
            return zip_path, parts[0].strip(), parts[1].strip()

    manifest = await export_db_course_package(
        db,
        course_id=course.id,
        output_path=zip_path,
        package_mode="processed",
        vector_encoding=vector_encoding,
        version_label=active_ver.label if active_ver else "v1.0",
        changelog=active_ver.changelog if active_ver else None,
    )
    archive_sha = _file_sha256(zip_path)
    meta_path.write_text(f"{archive_sha}\n{manifest.package_checksum}\n", encoding="utf-8")
    return zip_path, archive_sha, manifest.package_checksum


async def build_live_catalog_from_db(
    db: AsyncSession,
    *,
    base_url_prefix: str = "/api/v1/catalog",
    cache_dir: Path | None = None,
    vector_encoding: VectorEncoding = "float16",
) -> StudyOSCatalog:
    """Build live public StudyOSCatalog across published university_open courses."""
    courses = list(
        await db.scalars(
            select(Course).where(
                Course.is_published.is_(True),
                Course.approval_status == "approved",
                Course.is_local_personal.is_(False),
                Course.access_policy == "university_open",
            )
        )
    )
    entries: list[CatalogCourseEntry] = []
    for course in courses:
        approved_docs = await db.scalar(
            select(func.count(Document.id)).where(
                Document.course_id == course.id,
                Document.visibility == "shared_course",
                Document.verification_status == "approved",
                Document.is_deleted.is_(False),
            )
        )
        if not approved_docs:
            continue

        zip_path, archive_sha, _ = await ensure_cached_db_course_package(
            db,
            course=course,
            cache_dir=cache_dir,
            vector_encoding=vector_encoding,
        )
        loaded = _load_package_archive(zip_path)
        manifest = loaded.manifest
        cls = manifest.academic_classification
        prov = manifest.embedding_provenance

        university = await db.get(University, course.university_id)
        program = await db.get(AcademicProgram, course.program_id) if course.program_id else None
        branch = await db.get(AcademicBranch, course.branch_id) if course.branch_id else None
        semester = await db.get(Semester, course.semester_id) if course.semester_id else None
        academic_year = (
            await db.get(AcademicYear, semester.academic_year_id) if semester else None
        )
        active_ver = (
            await db.get(CourseVersion, course.active_version_id)
            if course.active_version_id
            else None
        )
        units_count = int(
            await db.scalar(
                select(func.count(CourseUnit.id)).where(CourseUnit.course_id == course.id)
            )
            or 0
        )
        topics_count = int(
            await db.scalar(select(func.count(Topic.id)).where(Topic.course_id == course.id)) or 0
        )

        ver_num = int(active_ver.version_number) if active_ver else 1
        contributors: list[str] = []
        for d in manifest.documents:
            for person in (d.attribution_author, d.instructor_name):
                if person and person not in contributors:
                    contributors.append(person)

        entries.append(
            CatalogCourseEntry(
                course_id=course.id,
                course_code=course.code,
                course_title=course.title,
                description=course.description,
                university_slug=university.slug if university else cls.university_slug,
                university_name=university.name if university else cls.university_name,
                program_code=program.code if program else cls.program_code,
                program_name=program.name if program else cls.program_name,
                degree_type=program.degree_type if program else cls.degree_type,
                duration_years=program.duration_years if program else cls.duration_years,
                branch_code=branch.code if branch else cls.branch_code,
                branch_name=branch.name if branch else cls.branch_name,
                academic_year_label=(
                    academic_year.label if academic_year else cls.academic_year_label
                ),
                semester_number=int(semester.number) if semester else cls.semester_number,
                semester_label=semester.label if semester else cls.semester_label,
                academic_session=course.academic_session,
                latest_version_label=active_ver.label if active_ver else cls.course_version_label,
                version_number=ver_num,
                package_id=manifest.package_id,
                package_mode=manifest.package_mode,
                vector_encoding=prov.vector_encoding,
                package_checksum=manifest.package_checksum,
                archive_sha256=archive_sha,
                archive_size_bytes=zip_path.stat().st_size,
                package_url=f"{base_url_prefix.rstrip('/')}/courses/{course.id}/package",
                documents_count=len(manifest.documents),
                chunks_count=manifest.total_chunks,
                units_count=units_count or len(manifest.hierarchy.units),
                topics_count=topics_count or len(manifest.hierarchy.topics),
                embedding_model=prov.model_name,
                embedding_dimension=prov.dimension,
                changelog=active_ver.changelog if active_ver else cls.changelog,
                contributors=contributors,
                updated_at=(
                    active_ver.published_at or course.updated_at
                    if active_ver
                    else course.updated_at
                ),
            )
        )

    return StudyOSCatalog(
        catalog_id=f"live:{get_settings().default_university_slug}",
        catalog_version=1,
        generated_at=datetime.now(UTC),
        universities=build_catalog_university_index(entries),
        courses=sorted(entries, key=lambda c: (c.semester_number, c.course_code.lower())),
    )


def build_ranged_package_response(
    *,
    file_path: Path,
    archive_sha256: str,
    download_filename: str,
    range_header: str | None,
    if_none_match: str | None,
) -> Response:
    """Serve immutable/versioned ZIP packages with ETag (304) and HTTP Range (206) support."""
    etag = f'"{archive_sha256}"'
    common_headers = {
        "ETag": etag,
        "Accept-Ranges": "bytes",
        "Cache-Control": "public, max-age=86400",
        "Content-Disposition": f'attachment; filename="{download_filename}"',
    }
    if if_none_match and if_none_match.strip() == etag:
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=common_headers)

    file_size = file_path.stat().st_size
    if not range_header:
        data = file_path.read_bytes()
        return Response(
            content=data,
            status_code=status.HTTP_200_OK,
            media_type="application/zip",
            headers={**common_headers, "Content-Length": str(file_size)},
        )

    match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
    if not match or (not match.group(1) and not match.group(2)):
        return JSONResponse(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
            content={"error": {"code": "INVALID_RANGE", "message": "Malformed Range header."}},
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    start_str, end_str = match.group(1), match.group(2)
    if not start_str:
        suffix_len = int(end_str)
        start = max(0, file_size - suffix_len)
        end = file_size - 1
    else:
        start = int(start_str)
        end = int(end_str) if end_str else file_size - 1

    if start >= file_size or end < start:
        return JSONResponse(
            status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
            content={
                "error": {
                    "code": "RANGE_NOT_SATISFIABLE",
                    "message": "Requested byte range out of bounds.",
                }
            },
            headers={"Content-Range": f"bytes */{file_size}"},
        )

    end = min(end, file_size - 1)
    length = end - start + 1
    with file_path.open("rb") as fh:
        fh.seek(start)
        slice_bytes = fh.read(length)

    return Response(
        content=slice_bytes,
        status_code=status.HTTP_206_PARTIAL_CONTENT,
        media_type="application/zip",
        headers={
            **common_headers,
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(length),
        },
    )


async def get_public_course_package_for_download(
    db: AsyncSession,
    *,
    course_id: UUID,
    cache_dir: Path | None = None,
) -> tuple[Course, Path, str]:
    course = await db.get(Course, course_id)
    if (
        course is None
        or not course.is_published
        or course.approval_status != "approved"
        or course.is_local_personal
        or course.access_policy != "university_open"
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "CATALOG_COURSE_NOT_FOUND",
                "message": "Published open course package not found in public catalog.",
            },
        )
    try:
        zip_path, archive_sha, _ = await ensure_cached_db_course_package(
            db, course=course, cache_dir=cache_dir
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "COURSE_PACKAGE_EMPTY", "message": str(exc)},
        ) from exc
    return course, zip_path, archive_sha
