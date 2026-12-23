"""
Response helpers — every processor returns the exact same shape so callers
never need to check for different dict structures.
"""


def build_response(
    source_type: str,
    extracted_text: str,
    structured_content=None,
    ocr_metadata=None,
) -> dict:
    """Build a successful standard response with optional additive OCR metadata."""
    response = {
        "status": "success",
        "sourceType": source_type,
        "extractedText": extracted_text,
        "characterCount": len(extracted_text),
        "wordCount": len(extracted_text.split()),
    }
    if structured_content is not None:
        response["structuredContent"] = structured_content
    if ocr_metadata is not None:
        response["ocrMetadata"] = ocr_metadata
    return response


def build_error(source_type: str, message: str) -> dict:
    """Build a failed standard response."""
    return {
        "status": "error",
        "sourceType": source_type,
        "extractedText": "",
        "characterCount": 0,
        "wordCount": 0,
        "error": message,
    }
