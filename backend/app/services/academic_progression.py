from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

_YEAR_PREFIX_RE = re.compile(r"^\s*(20\d{2})\b")


@dataclass(frozen=True)
class ProgressionRules:
    """University-configurable rules mapping admission batch + session to year/semester."""

    odd_semester_start_month: int = 7
    even_semester_start_month: int = 1
    semesters_per_year: int = 2
    default_duration_years: int = 4

    @classmethod
    def from_university_settings(cls, settings_json: dict[str, Any] | None) -> ProgressionRules:
        if not settings_json:
            return cls()
        raw = settings_json.get("progression_rules", settings_json)
        if not isinstance(raw, dict):
            return cls()
        return cls(
            odd_semester_start_month=max(1, min(12, int(raw.get("odd_semester_start_month", 7)))),
            even_semester_start_month=max(1, min(12, int(raw.get("even_semester_start_month", 1)))),
            semesters_per_year=max(1, min(4, int(raw.get("semesters_per_year", 2)))),
            default_duration_years=max(1, min(10, int(raw.get("default_duration_years", 4)))),
        )


@dataclass(frozen=True)
class ProgressionResult:
    """Resolved academic progression keeping cohort batch distinct from current study year."""

    admission_batch_year: int | None
    computed_year_of_study: int | None
    computed_semester_number: int | None
    effective_year_of_study: int | None
    effective_semester_number: int | None
    is_overridden: bool
    year_label: str | None


def format_year_of_study_label(year_of_study: int | None) -> str | None:
    if year_of_study is None:
        return None
    ordinals = {
        1: "First Year",
        2: "Second Year",
        3: "Third Year",
        4: "Fourth Year",
        5: "Fifth Year",
    }
    return ordinals.get(year_of_study, f"Year {year_of_study}")


def _resolve_session_start_year(
    *,
    academic_year_start_date: date | None,
    academic_year_label: str | None,
    reference_date: date,
    odd_start_month: int,
) -> int:
    if academic_year_start_date is not None:
        return academic_year_start_date.year
    if academic_year_label:
        m = _YEAR_PREFIX_RE.match(academic_year_label)
        if m:
            return int(m.group(1))
    # Fallback using academic calendar boundary: e.g. Dec 2026 -> 2026-27; Feb 2027 -> 2026-27
    if reference_date.month >= odd_start_month:
        return reference_date.year
    return reference_date.year - 1


def compute_student_progression(
    *,
    admission_batch_year: int | None,
    reference_date: date | None = None,
    academic_year_start_date: date | None = None,
    academic_year_label: str | None = None,
    duration_years: int | None = None,
    university_settings: dict[str, Any] | None = None,
    manual_year_of_study: int | None = None,
    manual_semester_number: int | None = None,
) -> ProgressionResult:
    """Compute academic year of study & current semester independently of cohort batch year.

    Example: admission_batch_year=2024 with session 2026-27 (Dec 2026) -> Year 3, Semester 5.
    Manual overrides always take precedence when a student follows a custom progression.
    """
    rules = ProgressionRules.from_university_settings(university_settings)
    max_years = duration_years or rules.default_duration_years
    ref = reference_date or date.today()

    computed_year: int | None = None
    computed_sem: int | None = None

    if admission_batch_year is not None:
        session_start_year = _resolve_session_start_year(
            academic_year_start_date=academic_year_start_date,
            academic_year_label=academic_year_label,
            reference_date=ref,
            odd_start_month=rules.odd_semester_start_month,
        )
        raw_year = (session_start_year - admission_batch_year) + 1
        computed_year = max(1, min(max_years, raw_year))

        is_odd_term = (
            ref.month >= rules.odd_semester_start_month
            or ref.month < rules.even_semester_start_month
        )
        term_offset = 1 if is_odd_term else min(2, rules.semesters_per_year)
        raw_sem = (computed_year - 1) * rules.semesters_per_year + term_offset
        computed_sem = max(1, min(max_years * rules.semesters_per_year, raw_sem))

    eff_year = manual_year_of_study if manual_year_of_study is not None else computed_year
    eff_sem = manual_semester_number if manual_semester_number is not None else computed_sem
    is_overridden = (
        manual_year_of_study is not None and manual_year_of_study != computed_year
    ) or (manual_semester_number is not None and manual_semester_number != computed_sem)

    return ProgressionResult(
        admission_batch_year=admission_batch_year,
        computed_year_of_study=computed_year,
        computed_semester_number=computed_sem,
        effective_year_of_study=eff_year,
        effective_semester_number=eff_sem,
        is_overridden=is_overridden,
        year_label=format_year_of_study_label(eff_year),
    )
