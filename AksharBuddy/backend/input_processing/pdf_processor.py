"""Incremental native-text extraction, with bounded raster OCR for scanned pages."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pymupdf as fitz
from PIL import Image

from modules.performance import span, report
from ocr_providers.base import OCRCancelledError, OCRError, OCRNoTextError
from ocr_providers.router import OCRRequestPolicy

from .ocr_service import extract_document_from_pil, extract_text_from_pil, get_ocr_router
from .response import build_response, build_error
from .structure_analyzer import analyze_structure

MAX_SIZE_MB = 20
MAX_PAGES = 100
_BLANK_STD_THRESHOLD = 2.0


def _is_truly_blank_page(pil_image: Image.Image) -> bool:
    """Return True when a rasterized page has near-zero tonal variance (blank page)."""
    gray = np.asarray(pil_image.convert("L"), dtype=np.float32)
    return float(np.std(gray)) < _BLANK_STD_THRESHOLD


def _report_or_cancel(stage: str, **details) -> None:
    try:
        report(stage, **details)
    except OCRCancelledError:
        raise
    except RuntimeError as exc:
        if "cancelled" in str(exc).lower():
            raise OCRCancelledError(str(exc)) from exc
        raise


def _native_page_blocks(page: fitz.Page, fallback_text: str) -> list[dict]:
    """Build layout_v1 blocks from PyMuPDF native word coordinates without raster OCR."""
    try:
        raw_words = page.get_text("words") or []
    except Exception:
        raw_words = []

    detections = []
    for order, item in enumerate(raw_words):
        if len(item) < 5:
            continue
        x0, y0, x1, y1, word_text = item[:5]
        word_text = str(word_text).strip()
        if not word_text:
            continue
        block_no = int(item[5]) if len(item) > 5 else 0
        line_no = int(item[6]) if len(item) > 6 else 0
        detections.append(
            {
                "text": word_text,
                "left": int(round(x0)),
                "top": int(round(y0)),
                "width": max(1, int(round(x1 - x0))),
                "height": max(1, int(round(y1 - y0))),
                "confidence": 100.0,
                "lineKey": (block_no, 0, line_no),
                "order": order,
            }
        )

    if not detections:
        return [{"type": "paragraph", "text": fallback_text}]

    image_shape = (
        max(1, int(round(page.rect.height))),
        max(1, int(round(page.rect.width))),
    )
    doc_struct = analyze_structure(
        image_shape,
        detections,
        None,
        fallback_text,
        pipeline="layout_v1",
    )
    blocks = list(doc_struct.get("blocks") or [])
    return blocks or [{"type": "paragraph", "text": fallback_text}]


def _extract_blocks_or_paragraph(structure: dict | None, text: str) -> list[dict]:
    if isinstance(structure, dict) and isinstance(structure.get("blocks"), list):
        valid = [b for b in structure["blocks"] if isinstance(b, dict) and b.get("type")]
        if valid:
            return valid
    return [{"type": "paragraph", "text": text}]


def process_pdf(
    file_storage,
    language: str = "en",
    ocr_policy=None,
    *,
    pipeline: str | None = None,
) -> dict:
    if file_storage is None or not (file_storage.filename or "").lower().endswith(".pdf"):
        return build_error("pdf", "Choose a PDF file.")
    data = file_storage.read(MAX_SIZE_MB * 1024 * 1024 + 1)
    if not data or len(data) > MAX_SIZE_MB * 1024 * 1024:
        return build_error("pdf", "Choose a non-empty PDF smaller than 20 MB.")

    effective_pipeline = pipeline
    if effective_pipeline is None:
        try:
            effective_pipeline = get_ocr_router().config.ocr_pipeline
        except Exception:
            effective_pipeline = "legacy"
    retain_structure = effective_pipeline == "layout_v1"

    parts: list[str] = []
    combined_blocks: list[dict] = []
    page_provenance: list[tuple[int, int]] = []  # (page_number, block_count)
    native_pages = 0
    cloud_pages = 0
    local_pages = 0
    blank_pages: list[int] = []
    failed_pages: list[int] = []
    warnings: list[str] = []
    seen_warnings: set[str] = set()
    engines_used: set[str] = set()
    fallback_used = False

    def add_warning(message: str) -> None:
        if message and message not in seen_warnings:
            seen_warnings.add(message)
            warnings.append(message)

    try:
        with fitz.open(stream=data, filetype="pdf") as doc:
            if doc.needs_pass:
                return build_error("pdf", "Unlock the PDF before opening it.")
            if not 0 < doc.page_count <= MAX_PAGES:
                return build_error("pdf", f"Choose a PDF with 1 to {MAX_PAGES} pages.")

            for index, page in enumerate(doc):
                page_number = index + 1
                _report_or_cancel("Reading page", page=page_number, pages=doc.page_count)

                with span("pdf_native_text"):
                    text = page.get_text().strip()

                # A short native-text page is still native text, not a scan.
                if text and "\ufffd" not in text:
                    native_pages += 1
                    parts.append(text)
                    if retain_structure:
                        p_blocks = _native_page_blocks(page, text)
                        combined_blocks.extend(p_blocks)
                        page_provenance.append((page_number, len(p_blocks)))
                    _report_or_cancel(
                        "Page complete",
                        page=page_number,
                        pages=doc.page_count,
                        completedPages=page_number,
                    )
                    continue

                with span("pdf_rasterize"):
                    max_side = max(page.rect.width, page.rect.height, 1.0)
                    scale = min(200 / 72, 2400 / max_side)
                    pix = page.get_pixmap(
                        matrix=fitz.Matrix(scale, scale),
                        colorspace=fitz.csRGB,
                        alpha=False,
                    )
                    image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

                if _is_truly_blank_page(image):
                    blank_pages.append(page_number)
                    parts.append("")
                    _report_or_cancel(
                        "Page complete",
                        page=page_number,
                        pages=doc.page_count,
                        completedPages=page_number,
                    )
                    continue

                page_structure = None
                try:
                    if ocr_policy is not None or retain_structure:
                        page_policy = (
                            replace(
                                ocr_policy,
                                filename=f"page-{page_number}.png",
                                cloud_pages_used_in_job=cloud_pages,
                            )
                            if ocr_policy is not None
                            else None
                        )
                        ocr_doc = extract_document_from_pil(
                            image, language, policy=page_policy
                        )
                        text = (ocr_doc.get("text") or "").strip()
                        page_structure = ocr_doc.get("structure")
                        page_provider = ocr_doc.get("provider", "local")
                        page_engine = ocr_doc.get("engine", "tesseract")
                        engines_used.add(page_engine)
                        if page_provider == "ocrspace":
                            cloud_pages += 1
                        else:
                            local_pages += 1
                        if ocr_doc.get("fallbackUsed"):
                            fallback_used = True
                        for w in ocr_doc.get("warnings") or []:
                            add_warning(w)
                    else:
                        text = (extract_text_from_pil(image, language) or "").strip()
                        local_pages += 1
                        engines_used.add("tesseract")
                except OCRCancelledError:
                    raise
                except OCRNoTextError:
                    failed_pages.append(page_number)
                    return build_error(
                        "pdf",
                        f"Page {page_number} could not be read. No incomplete document was saved.",
                    )
                except OCRError as exc:
                    failed_pages.append(page_number)
                    return build_error(
                        "pdf",
                        f"Page {page_number} could not be read. No incomplete document was saved. {exc}",
                    )

                if not text:
                    failed_pages.append(page_number)
                    return build_error(
                        "pdf",
                        f"Page {page_number} could not be read. No incomplete document was saved.",
                    )

                parts.append(text)
                if retain_structure:
                    p_blocks = _extract_blocks_or_paragraph(page_structure, text)
                    combined_blocks.extend(p_blocks)
                    page_provenance.append((page_number, len(p_blocks)))
                _report_or_cancel(
                    "Page complete",
                    page=page_number,
                    pages=doc.page_count,
                    completedPages=page_number,
                )
    except OCRCancelledError:
        raise
    except RuntimeError as exc:
        if "cancelled" in str(exc).lower():
            raise OCRCancelledError(str(exc)) from exc
        return build_error(
            "pdf",
            f"Page {len(parts) + 1} could not be read. No incomplete document was saved. {exc}",
        )
    except Exception:
        return build_error(
            "pdf",
            f"Could not read page {len(parts) + 1}. Check that the PDF is valid.",
        )

    combined = "\n\n".join(p for p in parts if p).strip()
    if not combined:
        return build_error("pdf", "No text found. Try a clearer scan.")

    if cloud_pages > 0 and local_pages > 0:
        provider_label = "hybrid"
    elif cloud_pages > 0:
        provider_label = "ocrspace"
    elif local_pages > 0:
        provider_label = "local"
    else:
        provider_label = "native"

    if len(engines_used) > 1:
        engine_label = "mixed"
    elif len(engines_used) == 1:
        engine_label = next(iter(engines_used))
    else:
        engine_label = "pymupdf"

    ocr_metadata = {
        "provider": provider_label,
        "engine": engine_label,
        "fallbackUsed": fallback_used,
        "warnings": warnings,
        "cloudPages": cloud_pages,
        "localPages": local_pages,
        "nativePages": native_pages,
        "blankPages": blank_pages,
        "failedPageNumbers": failed_pages,
    }
    structured_content = (
        {"type": "document", "blocks": combined_blocks}
        if (retain_structure and combined_blocks)
        else None
    )
    return build_response(
        "pdf",
        combined,
        structured_content=structured_content,
        ocr_metadata=ocr_metadata,
    )
