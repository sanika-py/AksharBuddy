"""Incremental native-text extraction, with bounded raster OCR for scanned pages."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pymupdf as fitz
from PIL import Image

from modules.performance import span, report
from ocr_providers.base import OCRCancelledError, OCRError, OCRNoTextError
from ocr_providers.router import OCRRequestPolicy

from .ocr_service import extract_document_from_pil, extract_text_from_pil
from .response import build_response, build_error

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


def process_pdf(file_storage, language: str = "en", ocr_policy=None) -> dict:
    if file_storage is None or not (file_storage.filename or "").lower().endswith(".pdf"):
        return build_error("pdf", "Choose a PDF file.")
    data = file_storage.read(MAX_SIZE_MB * 1024 * 1024 + 1)
    if not data or len(data) > MAX_SIZE_MB * 1024 * 1024:
        return build_error("pdf", "Choose a non-empty PDF smaller than 20 MB.")

    parts: list[str] = []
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

                try:
                    if ocr_policy is not None:
                        page_policy = replace(
                            ocr_policy,
                            filename=f"page-{page_number}.png",
                            cloud_pages_used_in_job=cloud_pages,
                        )
                        ocr_doc = extract_document_from_pil(
                            image, language, policy=page_policy
                        )
                        text = (ocr_doc.get("text") or "").strip()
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
    return build_response("pdf", combined, ocr_metadata=ocr_metadata)
