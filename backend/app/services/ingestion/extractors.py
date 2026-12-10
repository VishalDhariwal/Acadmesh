from __future__ import annotations

import hashlib
import io
import re
import statistics
from dataclasses import dataclass, field

import docx
import pptx
import pymupdf as fitz
from charset_normalizer import from_bytes
from docx.oxml.table import CT_Tbl
from docx.oxml.text.paragraph import CT_P
from docx.table import Table
from docx.text.paragraph import Paragraph
from PIL import Image
from pptx.enum.shapes import MSO_SHAPE_TYPE

from app.core.config import get_settings
from app.services.ml.ocr import OCRProvider, get_ocr_provider

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff]")
_LECTURE_RE = re.compile(r"\b(?:lecture|lec)\s*[-:#]?\s*(\d+)\b", re.IGNORECASE)
_MIN_ASSET_DIMENSION = 80


def clean_extracted_text(value: str) -> str:
    """Strip invisible control chars and normalize horizontal whitespace."""
    cleaned = _ZERO_WIDTH_RE.sub("", value or "")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _detect_lecture_number(text_value: str) -> int | None:
    match = _LECTURE_RE.search(text_value)
    if match:
        try:
            num = int(match.group(1))
            if 1 <= num <= 200:
                return num
        except ValueError:
            return None
    return None


@dataclass
class ExtractedAsset:
    asset_type: str  # image | diagram | table_snapshot
    page_number: int | None
    slide_number: int | None
    caption_text: str | None
    ocr_text: str | None
    width: int
    height: int
    image_bytes: bytes
    mime_type: str
    sha256_hash: str


@dataclass
class ExtractedSection:
    title: str
    text: str
    heading_level: int = 0
    heading_path: str = ""
    page_number: int | None = None
    slide_number: int | None = None
    lecture_number: int | None = None
    is_table: bool = False
    is_notes: bool = False
    asset_hashes: list[str] = field(default_factory=list)


@dataclass
class ExtractedDocument:
    sections: list[ExtractedSection]
    assets: list[ExtractedAsset]
    page_count: int = 0
    slide_count: int = 0
    ocr_pages_count: int = 0
    extractor_name: str = ""


def _table_rows_to_markdown(rows: list[list[str]]) -> str:
    cleaned_rows = [
        [clean_extracted_text(cell).replace("|", "\\|").replace("\n", " ") for cell in row]
        for row in rows
        if any(str(c or "").strip() for c in row)
    ]
    if not cleaned_rows:
        return ""
    col_count = max(len(r) for r in cleaned_rows)
    padded = [r + [""] * (col_count - len(r)) for r in cleaned_rows]
    header = "| " + " | ".join(padded[0]) + " |"
    sep = "| " + " | ".join(["---"] * col_count) + " |"
    body = ["| " + " | ".join(row) + " |" for row in padded[1:]]
    return "\n".join([header, sep, *body])


def _process_image_asset(
    *,
    raw_bytes: bytes,
    page_number: int | None,
    slide_number: int | None,
    caption_text: str | None,
    ocr_provider: OCRProvider,
) -> ExtractedAsset | None:
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            width, height = img.size
            fmt = (img.format or "PNG").lower()
    except Exception:
        return None

    if width < _MIN_ASSET_DIMENSION or height < _MIN_ASSET_DIMENSION:
        return None

    mime_type = f"image/{'jpeg' if fmt in ('jpg', 'jpeg') else 'png'}"
    ocr_text = ocr_provider.extract_text(raw_bytes) if width >= 160 and height >= 160 else ""
    return ExtractedAsset(
        asset_type="diagram" if ocr_text else "image",
        page_number=page_number,
        slide_number=slide_number,
        caption_text=caption_text,
        ocr_text=ocr_text or None,
        width=width,
        height=height,
        image_bytes=raw_bytes,
        mime_type=mime_type,
        sha256_hash=hashlib.sha256(raw_bytes).hexdigest(),
    )


def extract_pdf(
    raw_bytes: bytes, *, ocr_provider: OCRProvider, force_ocr: bool = False
) -> ExtractedDocument:
    """Extract structured blocks, headings, tables, images, and selective OCR from PDF."""
    settings = get_settings()
    sections: list[ExtractedSection] = []
    assets: list[ExtractedAsset] = []
    seen_asset_hashes: set[str] = set()
    ocr_pages = 0

    with fitz.open(stream=raw_bytes, filetype="pdf") as pdf_doc:
        # Estimate median body font size across first up to 15 pages
        sample_sizes: list[float] = []
        for idx in range(min(15, pdf_doc.page_count)):
            page_dict = pdf_doc[idx].get_text("dict")
            for block in page_dict.get("blocks", []):
                for line in block.get("lines", []):
                    for span in line.get("spans", []):
                        txt = str(span.get("text", "")).strip()
                        if len(txt) >= 3:
                            sample_sizes.append(float(span.get("size", 11.0)))
        median_size = statistics.median(sample_sizes) if sample_sizes else 11.0
        heading_stack: list[str] = []
        active_lecture: int | None = None

        for page_idx in range(pdf_doc.page_count):
            page = pdf_doc[page_idx]
            page_num = page_idx + 1
            page_asset_hashes: list[str] = []

            # Extract embedded images/diagrams
            for img_info in page.get_images(full=True):
                xref = img_info[0]
                try:
                    extracted_img = pdf_doc.extract_image(xref)
                    img_bytes = extracted_img.get("image")
                    if not img_bytes:
                        continue
                    asset = _process_image_asset(
                        raw_bytes=img_bytes,
                        page_number=page_num,
                        slide_number=None,
                        caption_text=heading_stack[-1] if heading_stack else None,
                        ocr_provider=ocr_provider,
                    )
                    if asset is not None:
                        page_asset_hashes.append(asset.sha256_hash)
                        if asset.sha256_hash not in seen_asset_hashes:
                            seen_asset_hashes.add(asset.sha256_hash)
                            assets.append(asset)
                except Exception:
                    continue

            page_dict = page.get_text("dict")
            page_text_blocks: list[tuple[bool, str]] = []
            alnum_count = 0

            for block in page_dict.get("blocks", []):
                if block.get("type", 0) != 0:
                    continue
                lines_text: list[str] = []
                max_span_size = 0.0
                is_bold = False
                for line in block.get("lines", []):
                    span_parts: list[str] = []
                    for span in line.get("spans", []):
                        s_text = str(span.get("text", ""))
                        if s_text.strip():
                            span_parts.append(s_text)
                            max_span_size = max(max_span_size, float(span.get("size", 0.0)))
                            if int(span.get("flags", 0)) & 16:
                                is_bold = True
                    joined = clean_extracted_text(" ".join(span_parts))
                    if joined:
                        lines_text.append(joined)
                block_text = "\n".join(lines_text).strip()
                if not block_text:
                    continue
                alnum_count += sum(1 for ch in block_text if ch.isalnum())
                looks_like_heading = (
                    len(block_text) <= 140
                    and "\n" not in block_text
                    and (max_span_size >= median_size * 1.18 or (is_bold and len(block_text) <= 80))
                )
                page_text_blocks.append((looks_like_heading, block_text))

            # Selective OCR for scanned/low-text PDF pages
            if alnum_count < settings.ocr_min_text_chars and (force_ocr or settings.ocr_enabled):
                pix = page.get_pixmap(dpi=180)
                ocr_text = clean_extracted_text(ocr_provider.extract_text(pix.tobytes("png")))
                if ocr_text:
                    ocr_pages += 1
                    page_text_blocks.append((False, ocr_text))

            # Build structured sections for the page
            current_body: list[str] = []
            for is_heading, blk_text in page_text_blocks:
                detected_lec = _detect_lecture_number(blk_text)
                if detected_lec is not None:
                    active_lecture = detected_lec
                if is_heading:
                    if current_body:
                        body_joined = "\n\n".join(current_body)
                        sections.append(
                            ExtractedSection(
                                title=heading_stack[-1] if heading_stack else f"Page {page_num}",
                                text=body_joined,
                                heading_level=len(heading_stack),
                                heading_path=" > ".join(heading_stack) or f"Page {page_num}",
                                page_number=page_num,
                                lecture_number=active_lecture,
                                asset_hashes=list(page_asset_hashes),
                            )
                        )
                        current_body.clear()
                    heading_stack = [blk_text]
                else:
                    current_body.append(blk_text)

            if current_body:
                sections.append(
                    ExtractedSection(
                        title=heading_stack[-1] if heading_stack else f"Page {page_num}",
                        text="\n\n".join(current_body),
                        heading_level=len(heading_stack),
                        heading_path=" > ".join(heading_stack) or f"Page {page_num}",
                        page_number=page_num,
                        lecture_number=active_lecture,
                        asset_hashes=list(page_asset_hashes),
                    )
                )
            elif page_asset_hashes:
                # Preserve pure diagram pages (with optional OCR text from diagram)
                diagram_ocr = "\n".join(
                    a.ocr_text for a in assets if a.sha256_hash in page_asset_hashes and a.ocr_text
                )
                sections.append(
                    ExtractedSection(
                        title=heading_stack[-1] if heading_stack else f"Page {page_num} Diagram",
                        text=diagram_ocr
                        or f"[Visual diagram or figure preserved from page {page_num}]",
                        heading_level=len(heading_stack),
                        heading_path=" > ".join(heading_stack) or f"Page {page_num}",
                        page_number=page_num,
                        lecture_number=active_lecture,
                        asset_hashes=list(page_asset_hashes),
                    )
                )

            # Extract tables safely via PyMuPDF
            try:
                tables_finder = page.find_tables()
                for tbl in getattr(tables_finder, "tables", []):
                    md_table = _table_rows_to_markdown(tbl.extract())
                    if md_table:
                        sections.append(
                            ExtractedSection(
                                title=(heading_stack[-1] if heading_stack else f"Page {page_num}")
                                + " (Table)",
                                text=md_table,
                                heading_level=len(heading_stack),
                                heading_path=" > ".join(heading_stack) or f"Page {page_num}",
                                page_number=page_num,
                                lecture_number=active_lecture,
                                is_table=True,
                                asset_hashes=list(page_asset_hashes),
                            )
                        )
            except Exception:
                pass

        return ExtractedDocument(
            sections=sections,
            assets=assets,
            page_count=pdf_doc.page_count,
            ocr_pages_count=ocr_pages,
            extractor_name="pymupdf",
        )


def _iter_pptx_shapes(shapes):
    for shape in shapes:
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from _iter_pptx_shapes(shape.shapes)
        else:
            yield shape


def extract_pptx(raw_bytes: bytes, *, ocr_provider: OCRProvider) -> ExtractedDocument:
    """Extract slide titles, bullets, tables, speaker notes, and diagrams from PPTX."""
    prs = pptx.Presentation(io.BytesIO(raw_bytes))
    sections: list[ExtractedSection] = []
    assets: list[ExtractedAsset] = []
    seen_hashes: set[str] = set()
    active_lecture: int | None = None

    for slide_num, slide in enumerate(prs.slides, start=1):
        title_text = ""
        if slide.shapes.title and slide.shapes.title.has_text_frame:
            title_text = clean_extracted_text(slide.shapes.title.text_frame.text)
        slide_title = title_text or f"Slide {slide_num}"
        detected_lec = _detect_lecture_number(slide_title)
        if detected_lec is not None:
            active_lecture = detected_lec

        body_parts: list[str] = []
        table_parts: list[str] = []
        slide_asset_hashes: list[str] = []

        for shape in _iter_pptx_shapes(slide.shapes):
            if shape == slide.shapes.title:
                continue
            if shape.has_text_frame:
                para_lines: list[str] = []
                for p in shape.text_frame.paragraphs:
                    p_txt = clean_extracted_text(p.text)
                    if not p_txt:
                        continue
                    indent = "  " * int(p.level or 0)
                    para_lines.append(f"{indent}- {p_txt}" if p.level else p_txt)
                if para_lines:
                    body_parts.append("\n".join(para_lines))
            elif shape.has_table:
                rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                md = _table_rows_to_markdown(rows)
                if md:
                    table_parts.append(md)
            elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                try:
                    img_bytes = shape.image.blob
                    asset = _process_image_asset(
                        raw_bytes=img_bytes,
                        page_number=None,
                        slide_number=slide_num,
                        caption_text=slide_title,
                        ocr_provider=ocr_provider,
                    )
                    if asset is not None:
                        slide_asset_hashes.append(asset.sha256_hash)
                        if asset.sha256_hash not in seen_hashes:
                            seen_hashes.add(asset.sha256_hash)
                            assets.append(asset)
                except Exception:
                    continue

        notes_text = ""
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes_text = clean_extracted_text(slide.notes_slide.notes_text_frame.text)

        combined_parts = []
        if title_text:
            combined_parts.append(title_text)
        combined_parts.extend(body_parts)
        combined_parts.extend(table_parts)
        if notes_text:
            combined_parts.append(f"[Speaker Notes]\n{notes_text}")

        diagram_ocr = "\n".join(
            a.ocr_text for a in assets if a.sha256_hash in slide_asset_hashes and a.ocr_text
        )
        if diagram_ocr and not body_parts and not notes_text:
            combined_parts.append(f"[Diagram Text]\n{diagram_ocr}")
        elif not combined_parts and slide_asset_hashes:
            combined_parts.append(f"[Visual diagram preserved on slide {slide_num}: {slide_title}]")

        full_slide_text = "\n\n".join(p for p in combined_parts if p.strip())
        if full_slide_text:
            if active_lecture is None:
                active_lecture = _detect_lecture_number(full_slide_text)
            sections.append(
                ExtractedSection(
                    title=slide_title,
                    text=full_slide_text,
                    heading_level=1,
                    heading_path=slide_title,
                    slide_number=slide_num,
                    lecture_number=active_lecture,
                    is_table=bool(table_parts and not body_parts),
                    is_notes=bool(notes_text and not body_parts),
                    asset_hashes=slide_asset_hashes,
                )
            )

    return ExtractedDocument(
        sections=sections,
        assets=assets,
        slide_count=len(prs.slides),
        extractor_name="python-pptx",
    )


def extract_docx(raw_bytes: bytes, *, ocr_provider: OCRProvider) -> ExtractedDocument:
    """Extract headings, paragraphs, tables, and embedded images from DOCX in reading order."""
    doc = docx.Document(io.BytesIO(raw_bytes))
    sections: list[ExtractedSection] = []
    assets: list[ExtractedAsset] = []
    seen_hashes: set[str] = set()

    for rel in doc.part.related_parts.values():
        ctype = getattr(rel, "content_type", "")
        if ctype.startswith("image/"):
            asset = _process_image_asset(
                raw_bytes=rel.blob,
                page_number=None,
                slide_number=None,
                caption_text=None,
                ocr_provider=ocr_provider,
            )
            if asset is not None and asset.sha256_hash not in seen_hashes:
                seen_hashes.add(asset.sha256_hash)
                assets.append(asset)

    heading_stack: list[str] = []
    current_blocks: list[str] = []
    active_lecture: int | None = None

    def flush_section(is_table: bool = False) -> None:
        if not current_blocks:
            return
        text_joined = "\n\n".join(current_blocks)
        title = heading_stack[-1] if heading_stack else "Document Body"
        sections.append(
            ExtractedSection(
                title=title,
                text=text_joined,
                heading_level=len(heading_stack),
                heading_path=" > ".join(heading_stack) or title,
                lecture_number=active_lecture,
                is_table=is_table,
            )
        )
        current_blocks.clear()

    for child in doc.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, doc)
            p_text = clean_extracted_text(para.text)
            if not p_text:
                continue
            lec = _detect_lecture_number(p_text)
            if lec is not None:
                active_lecture = lec
            style_name = (para.style.name or "").lower() if para.style else ""
            if style_name.startswith("heading"):
                flush_section()
                try:
                    lvl = max(1, min(4, int(style_name.split()[-1])))
                except ValueError:
                    lvl = 1
                heading_stack = heading_stack[: lvl - 1] + [p_text]
            else:
                current_blocks.append(p_text)
        elif isinstance(child, CT_Tbl):
            tbl = Table(child, doc)
            rows = [[cell.text for cell in row.cells] for row in tbl.rows]
            md = _table_rows_to_markdown(rows)
            if md:
                flush_section()
                title = heading_stack[-1] if heading_stack else "Table"
                sections.append(
                    ExtractedSection(
                        title=title,
                        text=md,
                        heading_level=len(heading_stack),
                        heading_path=" > ".join(heading_stack) or title,
                        lecture_number=active_lecture,
                        is_table=True,
                    )
                )

    flush_section()
    return ExtractedDocument(sections=sections, assets=assets, extractor_name="python-docx")


def extract_txt(raw_bytes: bytes) -> ExtractedDocument:
    """Extract Markdown/plain-text sections from TXT documents."""
    match = from_bytes(raw_bytes).best()
    decoded = str(match) if match is not None else raw_bytes.decode("utf-8", errors="ignore")
    text_clean = clean_extracted_text(decoded)
    sections: list[ExtractedSection] = []
    heading_stack: list[str] = []
    current_lines: list[str] = []
    active_lecture: int | None = None

    def flush() -> None:
        if not current_lines:
            return
        body = "\n".join(current_lines).strip()
        if body:
            title = heading_stack[-1] if heading_stack else "Notes"
            sections.append(
                ExtractedSection(
                    title=title,
                    text=body,
                    heading_level=len(heading_stack),
                    heading_path=" > ".join(heading_stack) or title,
                    lecture_number=active_lecture,
                )
            )
        current_lines.clear()

    for line in text_clean.splitlines():
        lec = _detect_lecture_number(line)
        if lec is not None:
            active_lecture = lec
        heading_match = re.match(r"^(#{1,4})\s+(.+)$", line.strip())
        if heading_match:
            flush()
            lvl = len(heading_match.group(1))
            title = heading_match.group(2).strip()
            heading_stack = heading_stack[: lvl - 1] + [title]
        else:
            current_lines.append(line)

    flush()
    return ExtractedDocument(sections=sections, assets=[], extractor_name="text")


def extract_document(
    extension: str,
    raw_bytes: bytes,
    *,
    ocr_provider: OCRProvider | None = None,
    force_ocr: bool = False,
) -> ExtractedDocument:
    """Dispatch content extraction for PDF, PPTX, DOCX, or TXT."""
    ext = extension.lower()
    active_ocr = ocr_provider if ocr_provider is not None else get_ocr_provider()
    if ext == "pdf":
        return extract_pdf(
            raw_bytes,
            ocr_provider=active_ocr,
            force_ocr=force_ocr or (ocr_provider is not None),
        )
    if ext == "pptx":
        return extract_pptx(raw_bytes, ocr_provider=active_ocr)
    if ext == "docx":
        return extract_docx(raw_bytes, ocr_provider=active_ocr)
    if ext == "txt":
        return extract_txt(raw_bytes)
    raise ValueError(f"Unsupported extension '{extension}'")
