from __future__ import annotations

from datetime import date

from app.schemas.documents import DocumentUpdate
from app.services.academic_progression import compute_student_progression
from app.services.ingestion.chunker import get_chunking_config


def test_student_progression_separates_batch_from_academic_year() -> None:
    # Section 6 canonical example: Batch 2024 during 2026-27 (Dec) -> Third Year, Semester 5
    odd_res = compute_student_progression(
        admission_batch_year=2024,
        academic_year_start_date=date(2026, 7, 15),
        academic_year_label="2026-27",
        reference_date=date(2026, 12, 8),
        duration_years=4,
    )
    assert odd_res.admission_batch_year == 2024
    assert odd_res.computed_year_of_study == 3
    assert odd_res.effective_year_of_study == 3
    assert odd_res.year_label == "Third Year"
    assert odd_res.computed_semester_number == 5
    assert odd_res.effective_semester_number == 5
    assert odd_res.is_overridden is False

    # Same 2026-27 academic session in Feb 2027 -> Third Year, Semester 6
    even_res = compute_student_progression(
        admission_batch_year=2024,
        academic_year_label="2026-27",
        reference_date=date(2027, 2, 10),
        duration_years=4,
    )
    assert even_res.effective_year_of_study == 3
    assert even_res.effective_semester_number == 6

    # Manual correction overrides computed values cleanly
    override_res = compute_student_progression(
        admission_batch_year=2024,
        academic_year_label="2026-27",
        reference_date=date(2026, 12, 8),
        manual_year_of_study=2,
        manual_semester_number=4,
    )
    assert override_res.computed_year_of_study == 3
    assert override_res.effective_year_of_study == 2
    assert override_res.effective_semester_number == 4
    assert override_res.year_label == "Second Year"
    assert override_res.is_overridden is True


def test_chunking_config_and_document_types() -> None:
    cfg = get_chunking_config()
    assert cfg["soft_target_tokens"] == 340
    assert cfg["overlap_words"] == 35

    upd_assign = DocumentUpdate(content_type="assignment", instructor_name="Prof. Rao")
    assert upd_assign.content_type == "assignment"
    upd_other = DocumentUpdate(content_type="other", course_section="CSE-B")
    assert upd_other.content_type == "other"
