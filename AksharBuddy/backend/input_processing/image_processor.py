"""
Image Processor — handles JPG, JPEG, PNG, and WEBP uploads as well as
images captured from the device camera (which arrive as the same file
types, so no extra handling is needed on the backend).
"""

from dataclasses import replace

from ocr_providers.base import (
    OCRCancelledError,
    OCRError,
    OCRNoTextError,
)
from ocr_providers.router import OCRRequestPolicy

from .ocr_service import extract_document_from_bytes
from .response import build_response, build_error

ALLOWED_MIME_TYPES = {"image/jpeg", "image/jpg", "image/png", "image/webp"}
ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
MAX_SIZE_MB = 10
MAX_SIZE_BYTES = MAX_SIZE_MB * 1024 * 1024


def process_image(file_storage, language: str = "en", ocr_policy=None) -> dict:
    """
    Accept a Werkzeug FileStorage object (from Flask's request.files),
    validate it, read the bytes, and run OCR through the configured router.

    Works identically for both uploaded images and camera captures.
    """
    if file_storage is None or not file_storage.filename:
        return build_error("image", "No image file provided.")

    filename = file_storage.filename.lower()
    if not any(filename.endswith(ext) for ext in ALLOWED_EXTENSIONS):
        return build_error(
            "image",
            f"Unsupported file type. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )

    image_bytes = file_storage.read(MAX_SIZE_BYTES + 1)

    if not image_bytes:
        return build_error("image", "Uploaded image file is empty.")

    if len(image_bytes) > MAX_SIZE_BYTES:
        size_mb = len(image_bytes) / (1024 * 1024)
        return build_error("image", f"File too large ({size_mb:.1f} MB). Max is {MAX_SIZE_MB} MB.")

    effective_policy = ocr_policy
    if effective_policy is not None and not effective_policy.filename:
        effective_policy = replace(effective_policy, filename=file_storage.filename)

    try:
        if effective_policy is not None:
            extracted = extract_document_from_bytes(
                image_bytes, language, policy=effective_policy
            )
        else:
            extracted = extract_document_from_bytes(image_bytes, language)
    except OCRCancelledError:
        raise
    except OCRNoTextError:
        return build_error("image", "No text could be detected in the image.")
    except OCRError as exc:
        return build_error("image", str(exc))
    except Exception as exc:
        if "cancelled" in str(exc).lower():
            raise OCRCancelledError(str(exc)) from exc
        return build_error("image", f"OCR failed: {str(exc)}")

    if not extracted.get("text"):
        return build_error("image", "No text could be detected in the image.")

    provider = extracted.get("provider", "local")
    engine = extracted.get("engine", "tesseract")
    fallback_used = bool(extracted.get("fallbackUsed", False))
    warnings = list(extracted.get("warnings") or [])
    is_cloud = provider == "ocrspace"

    ocr_metadata = {
        "provider": provider,
        "engine": engine,
        "fallbackUsed": fallback_used,
        "warnings": warnings,
        "cloudPages": 1 if is_cloud else 0,
        "localPages": 0 if is_cloud else 1,
        "failedPageNumbers": [],
    }

    return build_response(
        "image",
        extracted["text"],
        extracted.get("structure"),
        ocr_metadata=ocr_metadata,
    )
