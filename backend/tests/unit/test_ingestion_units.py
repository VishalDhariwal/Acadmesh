from __future__ import annotations

import io

import docx
import pptx
import pymupdf as fitz
import pytest
from fastapi import HTTPException
from PIL import Image
from pptx.util import Inches

from app.services.ingestion.chunker import build_semantic_chunks
from app.services.ingestion.extractors import ExtractedSection, extract_document
from app.services.ingestion.structurer import StructuredAnnotation
from app.services.ingestion.validator import validate_uploaded_file
from app.services.storage.base import LocalFSStorage


def _make_png_bytes(width: int = 160, height: int = 120) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (width, height), color=(24, 90, 180)).save(buf, format="PNG")
    return buf.getvalue()


def _make_sample_pptx() -> bytes:
    prs = pptx.Presentation()
    # Slide 1: Definition & Speaker Notes
    s1 = prs.slides.add_slide(prs.slide_layouts[1])
    s1.shapes.title.text = "Lecture 4: DFA Minimization"
    s1.placeholders[1].text = (
        "Definition: DFA minimization reduces states using equivalence classes.\n"
        "Algorithm: Step 1 mark distinguishable pairs (p, q)."
    )
    s1.notes_slide.notes_text_frame.text = (
        "Professor note: Always separate accepting and non-accepting states first."
    )

    # Slide 2: Table + Diagram Image
    s2 = prs.slides.add_slide(prs.slide_layouts[5])
    s2.shapes.title.text = "Transition Table & Diagram"
    tbl = s2.shapes.add_table(2, 3, Inches(0.5), Inches(1.5), Inches(5.0), Inches(1.2)).table
    tbl.cell(0, 0).text = "State"
    tbl.cell(0, 1).text = "Input 0"
    tbl.cell(0, 2).text = "Input 1"
    tbl.cell(1, 0).text = "q0"
    tbl.cell(1, 1).text = "q1"
    tbl.cell(1, 2).text = "q0"

    png_stream = io.BytesIO(_make_png_bytes(200, 160))
    s2.shapes.add_picture(png_stream, Inches(6.0), Inches(1.5), width=Inches(2.0))

    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


def _make_sample_pdf() -> bytes:
    doc = fitz.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Unit 3: Context-Free Grammars", fontsize=18)
    page.insert_text(
        (72, 110),
        "A context-free grammar G = (V, Sigma, R, S) generates context-free languages.",
        fontsize=11,
    )
    page.insert_image(fitz.Rect(72, 150, 272, 310), stream=_make_png_bytes(200, 160))
    return doc.tobytes()


def _make_sample_docx() -> bytes:
    d = docx.Document()
    d.add_heading("Unit 1: Finite Automata", level=1)
    d.add_paragraph("Deterministic finite automata accept regular languages.")
    tbl = d.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Symbol"
    tbl.cell(0, 1).text = "Meaning"
    tbl.cell(1, 0).text = "delta"
    tbl.cell(1, 1).text = "Transition function"
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def test_validator_rejects_invalid_and_accepts_valid_formats() -> None:
    with pytest.raises(HTTPException) as exc_empty:
        validate_uploaded_file(filename="notes.txt", raw_bytes=b"")
    assert exc_empty.value.detail["code"] == "EMPTY_FILE"

    with pytest.raises(HTTPException) as exc_ext:
        validate_uploaded_file(filename="malware.exe", raw_bytes=b"MZ123")
    assert exc_ext.value.detail["code"] == "UNSUPPORTED_FILE_TYPE"

    with pytest.raises(HTTPException) as exc_corrupt:
        validate_uploaded_file(filename="broken.pdf", raw_bytes=b"not a pdf")
    assert exc_corrupt.value.detail["code"] == "CORRUPTED_FILE"

    ok_pptx = validate_uploaded_file(filename="automata.pptx", raw_bytes=_make_sample_pptx())
    assert ok_pptx.extension == "pptx"
    assert len(ok_pptx.sha256_hash) == 64

    ok_pdf = validate_uploaded_file(filename="syllabus.pdf", raw_bytes=_make_sample_pdf())
    assert ok_pdf.extension == "pdf"

    ok_docx = validate_uploaded_file(filename="notes.docx", raw_bytes=_make_sample_docx())
    assert ok_docx.extension == "docx"


def test_extractors_preserve_slides_notes_tables_and_assets() -> None:
    pptx_doc = extract_document("pptx", _make_sample_pptx())
    assert pptx_doc.slide_count == 2
    assert len(pptx_doc.sections) == 2
    assert pptx_doc.sections[0].slide_number == 1
    assert pptx_doc.sections[0].lecture_number == 4
    assert "[Speaker Notes]" in pptx_doc.sections[0].text
    assert "| State | Input 0 | Input 1 |" in pptx_doc.sections[1].text
    assert len(pptx_doc.assets) == 1
    assert pptx_doc.assets[0].slide_number == 2

    pdf_doc = extract_document("pdf", _make_sample_pdf())
    assert pdf_doc.page_count == 1
    assert any(s.page_number == 1 for s in pdf_doc.sections)
    assert len(pdf_doc.assets) == 1
    assert pdf_doc.assets[0].page_number == 1

    docx_doc = extract_document("docx", _make_sample_docx())
    assert any("Finite Automata" in s.heading_path for s in docx_doc.sections)
    assert any(s.is_table for s in docx_doc.sections)

    txt_doc = extract_document("txt", b"# Unit 2\n\nRegular expressions define regular sets.")
    assert len(txt_doc.sections) == 1
    assert txt_doc.sections[0].title == "Unit 2"


def test_semantic_chunker_keeps_slides_separate_and_preserves_metadata() -> None:
    sections = [
        ExtractedSection(
            title="Slide 1: DFA Minimization",
            text="DFA minimization removes unreachable and equivalent states.",
            heading_path="Slide 1: DFA Minimization",
            slide_number=1,
            lecture_number=4,
            asset_hashes=["abc123"],
        ),
        ExtractedSection(
            title="Slide 2: Myhill-Nerode Theorem",
            text="Myhill-Nerode characterizes minimal DFA states.",
            heading_path="Slide 2: Myhill-Nerode Theorem",
            slide_number=2,
            lecture_number=4,
        ),
    ]
    anns = [
        StructuredAnnotation(
            unit_id=None,
            topic_id=None,
            subtopic_id=None,
            pedagogical_type="concept",
            confidence=0.9,
            match_method="topic_title_match",
        )
        for _ in sections
    ]
    chunks = build_semantic_chunks(sections, anns)
    assert len(chunks) == 2
    assert chunks[0].slide_number == 1
    assert chunks[0].asset_hashes == ["abc123"]
    assert chunks[1].slide_number == 2
    assert chunks[0].sequence_number == 1
    assert chunks[1].sequence_number == 2


@pytest.mark.asyncio
async def test_local_fs_storage_prevents_traversal(tmp_path) -> None:
    storage = LocalFSStorage(tmp_path)
    with pytest.raises(ValueError):
        await storage.put(None, storage_key="../../escape.txt", data=b"x", mime_type="text/plain")  # type: ignore[arg-type]

    await storage.put(
        None, storage_key="courses/c1/test.txt", data=b"hello", mime_type="text/plain"
    )  # type: ignore[arg-type]
    assert await storage.exists(None, storage_key="courses/c1/test.txt")  # type: ignore[arg-type]
    assert await storage.get_bytes(None, storage_key="courses/c1/test.txt") == b"hello"  # type: ignore[arg-type]
    await storage.delete(None, storage_key="courses/c1/test.txt")  # type: ignore[arg-type]
    assert not await storage.exists(None, storage_key="courses/c1/test.txt")  # type: ignore[arg-type]
