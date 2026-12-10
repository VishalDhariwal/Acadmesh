from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse
from uuid import UUID

import httpx
from fastapi import HTTPException, status

from app.schemas.local_kb import (
    AddToMCPResponse,
    DownloadAllSelectedResponse,
    LocalCatalogCourseStatusRead,
    PackageUpdateInfoRead,
    PackageUpdatesCheckResponse,
    PackageUpgradeResponse,
)
from app.schemas.packages import CatalogCourseEntry, StudyOSCatalog
from app.services.catalog_service import filter_catalog_courses
from app.services.local_knowledge_service import LocalKnowledgeStore
from app.services.starter_catalog_service import ensure_starter_catalog, get_starter_catalog_path


def _is_local_filesystem_source(source: str) -> Path | None:
    stripped = source.strip()
    if stripped.startswith("file://"):
        return Path(urlparse(stripped).path).expanduser().resolve()
    if "://" not in stripped and stripped:
        p = Path(stripped).expanduser().resolve()
        if p.exists():
            return p
    return None


def _resolve_catalog_file_url(catalog_source: str) -> tuple[str | None, Path | None]:
    fs_path = _is_local_filesystem_source(catalog_source)
    if fs_path is not None:
        cat_file = fs_path / "catalog.json" if fs_path.is_dir() else fs_path
        return None, cat_file
    clean = catalog_source.strip().rstrip("/")
    if clean.endswith(".json"):
        return clean, None
    if clean.endswith("/catalog") or clean.endswith("/api/v1/catalog"):
        return clean, None
    return f"{clean}/catalog.json", None


def _resolve_package_download_url(
    package_url: str, *, catalog_source: str | None
) -> tuple[str | None, Path | None]:
    local_pkg = _is_local_filesystem_source(package_url)
    if local_pkg is not None and local_pkg.is_file():
        return None, local_pkg

    if catalog_source:
        fs_cat = _is_local_filesystem_source(catalog_source)
        if fs_cat is not None:
            cat_root = fs_cat if fs_cat.is_dir() else fs_cat.parent
            candidate = (cat_root / package_url).resolve()
            if candidate.is_file():
                return None, candidate

    if package_url.startswith("http://") or package_url.startswith("https://"):
        return package_url, None

    if catalog_source:
        parsed = urlparse(catalog_source.strip())
        if parsed.scheme in {"http", "https"}:
            if package_url.startswith("/"):
                return f"{parsed.scheme}://{parsed.netloc}{package_url}", None
            base = catalog_source.strip()
            if not base.endswith("/"):
                if base.endswith(".json"):
                    base = base.rsplit("/", 1)[0] + "/"
                else:
                    base = base + "/"
            return urljoin(base, package_url), None

    return package_url, None


async def fetch_and_cache_catalog(
    store: LocalKnowledgeStore,
    *,
    catalog_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> StudyOSCatalog:
    """Fetch static/live StudyOSCatalog and cache it locally; fallback to cache offline."""
    if catalog_url:
        http_url, fs_file = _resolve_catalog_file_url(catalog_url)
        if fs_file is not None:
            if not fs_file.is_file():
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail={
                        "code": "CATALOG_NOT_FOUND",
                        "message": f"Static catalog file not found: {fs_file}",
                    },
                )
            catalog = StudyOSCatalog.model_validate_json(fs_file.read_text(encoding="utf-8"))
            store.cache_catalog(catalog)
            return catalog

        if http_url:
            try:
                parsed = urlparse(http_url)
                base_url = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme else ""
                rel_path = parsed.path + (f"?{parsed.query}" if parsed.query else "")
                async with httpx.AsyncClient(
                    base_url=base_url,
                    transport=transport,
                    timeout=15.0,
                ) as client:
                    res = await client.get(rel_path)
                    res.raise_for_status()
                    catalog = StudyOSCatalog.model_validate(res.json())
                    store.cache_catalog(catalog)
                    return catalog
            except Exception as exc:
                cached = store.load_cached_catalog()
                if cached is not None:
                    return cached
                raise HTTPException(
                    status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                    detail={
                        "code": "CATALOG_UNREACHABLE",
                        "message": f"Could not fetch academic catalog from '{http_url}': {exc}",
                    },
                ) from exc

    cached = store.load_cached_catalog()
    if cached is not None:
        return cached

    starter_path = ensure_starter_catalog(store.kb_dir)
    starter_catalog = StudyOSCatalog.model_validate_json(
        starter_path.read_text(encoding="utf-8")
    )
    store.cache_catalog(starter_catalog)
    return starter_catalog


async def list_local_catalog_with_status(
    store: LocalKnowledgeStore,
    *,
    catalog_url: str | None = None,
    university_slug: str | None = None,
    program_code: str | None = None,
    branch_code: str | None = None,
    academic_year_label: str | None = None,
    semester_number: int | None = None,
    academic_session: str | None = None,
    query: str | None = None,
    use_profile_defaults: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[LocalCatalogCourseStatusRead]:
    """Return catalog subjects enriched with download, update, and MCP selection status."""
    catalog = await fetch_and_cache_catalog(
        store,
        catalog_url=catalog_url,
        transport=transport,
    )
    if use_profile_defaults:
        profile = store.get_student_profile()
        university_slug = university_slug or profile.university_slug
        program_code = program_code or profile.program_code
        branch_code = branch_code or profile.branch_code
        academic_year_label = academic_year_label or profile.academic_year_label
        if semester_number is None:
            semester_number = profile.current_semester_number

    filtered = filter_catalog_courses(
        catalog,
        university_slug=university_slug,
        program_code=program_code,
        branch_code=branch_code,
        academic_year_label=academic_year_label,
        semester_number=semester_number,
        academic_session=academic_session,
        query=query,
    )

    installed_by_id = {pkg.course_id: pkg for pkg in store.list_installed_packages()}
    installed_by_code = {pkg.course_code.upper(): pkg for pkg in installed_by_id.values()}
    selected_ids = {s.course_id for s in store.get_selected_courses()}
    download_jobs = {j.course_id: j for j in store.list_download_statuses()}
    local_courses = {c.code.upper(): c for c in store.list_courses()}

    out: list[LocalCatalogCourseStatusRead] = []
    for entry in filtered:
        inst = installed_by_id.get(entry.course_id) or installed_by_code.get(
            entry.course_code.upper()
        )
        job = download_jobs.get(entry.course_id)
        local_c = local_courses.get(entry.course_code.upper())

        pkg_status = "available"
        if job and job.status in {"queued", "downloading", "verifying", "installing"}:
            pkg_status = "downloading"
        elif inst is not None:
            if (
                inst.package_checksum != entry.package_checksum
                or inst.version_label != entry.latest_version_label
            ):
                pkg_status = "update_available"
            else:
                pkg_status = "downloaded"

        out.append(
            LocalCatalogCourseStatusRead(
                course_id=entry.course_id,
                course_code=entry.course_code,
                course_title=entry.course_title,
                description=entry.description,
                university_slug=entry.university_slug,
                university_name=entry.university_name,
                program_code=entry.program_code,
                program_name=entry.program_name,
                branch_code=entry.branch_code,
                branch_name=entry.branch_name,
                academic_year_label=entry.academic_year_label,
                semester_number=entry.semester_number,
                semester_label=entry.semester_label,
                academic_session=entry.academic_session,
                latest_version_label=entry.latest_version_label,
                changelog=entry.changelog,
                package_mode=entry.package_mode,
                vector_encoding=entry.vector_encoding,
                archive_size_bytes=entry.archive_size_bytes,
                documents_count=entry.documents_count,
                chunks_count=entry.chunks_count,
                package_url=entry.package_url,
                package_status=pkg_status,  # type: ignore[arg-type]
                installed_version_label=inst.version_label if inst else None,
                selected_for_mcp=(entry.course_id in selected_ids)
                or (inst.course_id in selected_ids if inst else False),
                personal_documents_count=local_c.document_count if local_c else 0,
                personal_notes_count=local_c.note_count if local_c else 0,
            )
        )
    return out


async def download_and_install_catalog_entry(
    store: LocalKnowledgeStore,
    *,
    entry: CatalogCourseEntry,
    catalog_url: str | None = None,
    force_redownload: bool = False,
    select_for_mcp: bool = True,
    check_model_compatibility: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AddToMCPResponse:
    """Download with HTTP Range resume, verify SHA-256, and install atomically into SQLite."""
    existing = store.get_installed_package(entry.course_id)
    if (
        existing is not None
        and not force_redownload
        and existing.package_checksum == entry.package_checksum
        and existing.version_label == entry.latest_version_label
    ):
        selected = (
            store.add_selected_course(
                course_id=entry.course_id,
                course_code=entry.course_code,
                course_title=entry.course_title,
                knowledge_source="shared",
            )
            if select_for_mcp
            else store.get_selected_courses()
        )
        return AddToMCPResponse(
            course_id=entry.course_id,
            course_code=entry.course_code,
            course_title=entry.course_title,
            already_installed=True,
            resumed_from_bytes=0,
            bytes_downloaded=0,
            installed_package=store.get_installed_package(entry.course_id) or existing,
            selected_courses=selected,
        )

    staging_dir = store.kb_dir / "packages" / "staging"
    staging_dir.mkdir(parents=True, exist_ok=True)
    part_path = staging_dir / f"{entry.course_id}.studyos.zip.part"

    if force_redownload and part_path.is_file():
        part_path.unlink()

    resumed_from = part_path.stat().st_size if part_path.is_file() else 0
    if entry.archive_size_bytes > 0 and resumed_from > entry.archive_size_bytes:
        part_path.unlink(missing_ok=True)
        resumed_from = 0

    store.upsert_download_status(
        course_id=entry.course_id,
        course_code=entry.course_code,
        course_title=entry.course_title,
        status="downloading",
        bytes_downloaded=resumed_from,
        total_bytes=entry.archive_size_bytes,
        resumed_from_bytes=resumed_from,
    )

    try:
        starter_path = get_starter_catalog_path(store.kb_dir)
        effective_catalog_source = catalog_url or (str(starter_path) if starter_path else None)
        http_pkg_url, fs_pkg_path = _resolve_package_download_url(
            entry.package_url, catalog_source=effective_catalog_source
        )
        bytes_downloaded_now = 0

        if fs_pkg_path is not None:
            raw_bytes = fs_pkg_path.read_bytes()
            bytes_downloaded_now = len(raw_bytes)
            part_path.write_bytes(raw_bytes)
        else:
            assert http_pkg_url is not None
            parsed = urlparse(http_pkg_url)
            base_url = f"{parsed.scheme}://{parsed.netloc}" if parsed.scheme else ""
            rel_path = parsed.path + (f"?{parsed.query}" if parsed.query else "")

            async with httpx.AsyncClient(
                base_url=base_url,
                transport=transport,
                timeout=60.0,
            ) as client:
                if resumed_from > 0 and resumed_from == entry.archive_size_bytes:
                    # Already downloaded entire .part payload previously; verify directly.
                    raw_bytes = part_path.read_bytes()
                else:
                    headers = {"Range": f"bytes={resumed_from}-"} if resumed_from > 0 else {}
                    res = await client.get(rel_path, headers=headers)
                    if res.status_code == 416 and resumed_from > 0:
                        part_path.unlink(missing_ok=True)
                        resumed_from = 0
                        res = await client.get(rel_path)
                    res.raise_for_status()

                    chunk = res.content
                    bytes_downloaded_now = len(chunk)
                    if res.status_code == 206 and resumed_from > 0:
                        with part_path.open("ab") as fh:
                            fh.write(chunk)
                    else:
                        resumed_from = 0
                        part_path.write_bytes(chunk)
                    raw_bytes = part_path.read_bytes()

        store.upsert_download_status(
            course_id=entry.course_id,
            course_code=entry.course_code,
            course_title=entry.course_title,
            status="verifying",
            bytes_downloaded=len(raw_bytes),
            total_bytes=entry.archive_size_bytes or len(raw_bytes),
            resumed_from_bytes=resumed_from,
        )

        actual_sha = hashlib.sha256(raw_bytes).hexdigest()
        if entry.archive_sha256 and actual_sha != entry.archive_sha256.strip().lower():
            part_path.unlink(missing_ok=True)
            raise ValueError(
                f"Downloaded archive checksum mismatch for {entry.course_code}: "
                f"expected {entry.archive_sha256}, got {actual_sha}"
            )

        store.upsert_download_status(
            course_id=entry.course_id,
            course_code=entry.course_code,
            course_title=entry.course_title,
            status="installing",
            bytes_downloaded=len(raw_bytes),
            total_bytes=entry.archive_size_bytes or len(raw_bytes),
            resumed_from_bytes=resumed_from,
        )

        installed = store.install_shared_package(
            raw_bytes,
            course_id_override=entry.course_id,
            expected_archive_sha256=entry.archive_sha256,
            select_for_mcp=select_for_mcp,
            check_model_compatibility=check_model_compatibility,
        )
        part_path.unlink(missing_ok=True)
        store.upsert_download_status(
            course_id=entry.course_id,
            course_code=entry.course_code,
            course_title=entry.course_title,
            status="downloaded",
            bytes_downloaded=len(raw_bytes),
            total_bytes=len(raw_bytes),
            resumed_from_bytes=resumed_from,
        )
        return AddToMCPResponse(
            course_id=entry.course_id,
            course_code=entry.course_code,
            course_title=entry.course_title,
            already_installed=False,
            resumed_from_bytes=resumed_from,
            bytes_downloaded=bytes_downloaded_now,
            installed_package=installed,
            selected_courses=store.get_selected_courses(),
        )
    except Exception as exc:
        store.upsert_download_status(
            course_id=entry.course_id,
            course_code=entry.course_code,
            course_title=entry.course_title,
            status="failed",
            bytes_downloaded=part_path.stat().st_size if part_path.is_file() else 0,
            total_bytes=entry.archive_size_bytes,
            resumed_from_bytes=resumed_from,
            error_message=str(exc),
        )
        raise


async def add_course_to_mcp(
    store: LocalKnowledgeStore,
    *,
    course_id: UUID,
    catalog_url: str | None = None,
    force_redownload: bool = False,
    check_model_compatibility: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AddToMCPResponse:
    """Unified 'Add to MCP': use installed course if up-to-date, else download & install."""
    existing = store.get_installed_package(course_id)
    if existing is not None and not force_redownload and not catalog_url:
        selected = store.add_selected_course(
            course_id=existing.course_id,
            course_code=existing.course_code,
            course_title=existing.course_title,
            knowledge_source="shared",
        )
        return AddToMCPResponse(
            course_id=existing.course_id,
            course_code=existing.course_code,
            course_title=existing.course_title,
            already_installed=True,
            installed_package=store.get_installed_package(existing.course_id) or existing,
            selected_courses=selected,
        )

    catalog = await fetch_and_cache_catalog(
        store,
        catalog_url=catalog_url,
        transport=transport,
    )
    entry = next((c for c in catalog.courses if c.course_id == course_id), None)
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "CATALOG_COURSE_NOT_FOUND",
                "message": f"Course {course_id} not found in catalog.",
            },
        )
    return await download_and_install_catalog_entry(
        store,
        entry=entry,
        catalog_url=catalog_url,
        force_redownload=force_redownload,
        select_for_mcp=True,
        check_model_compatibility=check_model_compatibility,
        transport=transport,
    )


async def download_all_selected_courses(
    store: LocalKnowledgeStore,
    *,
    course_ids: list[UUID],
    catalog_url: str | None = None,
    force_redownload: bool = False,
    check_model_compatibility: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> DownloadAllSelectedResponse:
    """Batch download, verify, install, and activate multiple courses in MCP."""
    catalog = await fetch_and_cache_catalog(
        store,
        catalog_url=catalog_url,
        transport=transport,
    )
    by_id = {c.course_id: c for c in catalog.courses}

    items: list[AddToMCPResponse] = []
    errors: dict[str, str] = {}
    for cid in course_ids:
        entry = by_id.get(cid)
        if entry is None:
            errors[str(cid)] = f"Course {cid} not found in catalog."
            continue
        try:
            res = await download_and_install_catalog_entry(
                store,
                entry=entry,
                catalog_url=catalog_url,
                force_redownload=force_redownload,
                select_for_mcp=True,
                check_model_compatibility=check_model_compatibility,
                transport=transport,
            )
            items.append(res)
        except Exception as exc:
            errors[str(cid)] = str(exc)

    return DownloadAllSelectedResponse(
        total_requested=len(course_ids),
        succeeded_count=len(items),
        failed_count=len(errors),
        items=items,
        errors=errors,
        selected_courses=store.get_selected_courses(),
    )


async def check_for_package_updates(
    store: LocalKnowledgeStore,
    *,
    catalog_url: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> PackageUpdatesCheckResponse:
    """Compare installed shared packages against latest remote/static catalog."""
    catalog = await fetch_and_cache_catalog(
        store,
        catalog_url=catalog_url,
        transport=transport,
    )
    cat_by_id = {c.course_id: c for c in catalog.courses}
    cat_by_code = {c.course_code.upper(): c for c in catalog.courses}

    updates: list[PackageUpdateInfoRead] = []
    for pkg in store.list_installed_packages():
        entry = cat_by_id.get(pkg.course_id) or cat_by_code.get(pkg.course_code.upper())
        if entry is None:
            continue
        if (
            pkg.package_checksum != entry.package_checksum
            or pkg.version_label != entry.latest_version_label
        ):
            updates.append(
                PackageUpdateInfoRead(
                    course_id=pkg.course_id,
                    course_code=pkg.course_code,
                    course_title=entry.course_title,
                    installed_version_label=pkg.version_label,
                    latest_version_label=entry.latest_version_label,
                    installed_checksum=pkg.package_checksum,
                    latest_checksum=entry.package_checksum,
                    archive_size_bytes=entry.archive_size_bytes,
                    changelog=entry.changelog,
                    has_rollback_backup=pkg.has_rollback_backup,
                    backup_version_label=pkg.backup_version_label,
                )
            )
    return PackageUpdatesCheckResponse(
        checked_at=datetime.now(UTC),
        updates_available_count=len(updates),
        updates=updates,
    )


async def upgrade_course_package(
    store: LocalKnowledgeStore,
    *,
    course_id: UUID,
    catalog_url: str | None = None,
    check_model_compatibility: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> AddToMCPResponse:
    """Download and atomically upgrade one outdated course package preserving personal notes."""
    installed = store.get_installed_package(course_id)
    if installed is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "PACKAGE_NOT_INSTALLED", "message": "Course package is not installed."},
        )
    catalog = await fetch_and_cache_catalog(
        store,
        catalog_url=catalog_url,
        transport=transport,
    )
    entry = next(
        (
            c
            for c in catalog.courses
            if c.course_id == course_id or c.course_code.upper() == installed.course_code.upper()
        ),
        None,
    )
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "code": "CATALOG_COURSE_NOT_FOUND",
                "message": f"Course {installed.course_code} not found in catalog.",
            },
        )
    return await download_and_install_catalog_entry(
        store,
        entry=entry,
        catalog_url=catalog_url,
        force_redownload=False,
        select_for_mcp=installed.selected_for_mcp,
        check_model_compatibility=check_model_compatibility,
        transport=transport,
    )


async def upgrade_all_packages(
    store: LocalKnowledgeStore,
    *,
    catalog_url: str | None = None,
    check_model_compatibility: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> PackageUpgradeResponse:
    """Download and upgrade only installed courses that have newer versions available."""
    check = await check_for_package_updates(
        store, catalog_url=catalog_url, transport=transport
    )
    items: list[AddToMCPResponse] = []
    errors: dict[str, str] = {}
    for upd in check.updates:
        try:
            res = await upgrade_course_package(
                store,
                course_id=upd.course_id,
                catalog_url=catalog_url,
                check_model_compatibility=check_model_compatibility,
                transport=transport,
            )
            items.append(res)
        except Exception as exc:
            errors[str(upd.course_id)] = str(exc)
    return PackageUpgradeResponse(
        upgraded_count=len(items),
        failed_count=len(errors),
        items=items,
        errors=errors,
    )
