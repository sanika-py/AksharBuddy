"""
Simplify Text Routes — POST /api/simplify-text and POST /simplify

Takes already-extracted or user-typed text and simplifies it using the local
fine-tuned IndicBART V5.1 Epoch 1 model with local semantic validation and
conservative fallback to the original text.

This endpoint does NOT do OCR or document extraction.
"""

from flask import Blueprint, request, jsonify
from modules.simplifier import (
    process_text as local_simplify,
    process_text_detailed,
    process_structured_content,
)
from input_processing.structure_analyzer import render_structure
from services.text_simplifier import (
    InferenceTimeoutError,
    ModelBusyError,
    ModelUnavailableError,
    SimplificationResult,
)

simplify_text_bp = Blueprint("simplify_text", __name__)

_DEFAULT_LOCAL_SIMPLIFY = local_simplify


def _notice_for_status(validation_status: str, changed: bool) -> str:
    if validation_status == "accepted" and changed:
        return (
            "Experimental simplification generated locally. "
            "Check important details against the original text."
        )
    if validation_status == "partial":
        return (
            "Some segments were simplified while others kept the original text "
            "after semantic validation. Check important details against the original."
        )
    return (
        "Model output needs review. Unchanged text is not evidence of "
        "successful simplification."
    )


@simplify_text_bp.route("/api/simplify-text", methods=["POST"])
def simplify_text():
    """
    Simplify text using the local IndicBART V5.1 model.
    ---
    tags:
      - Dyslexia Formatter
    consumes:
      - application/json
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - text
          properties:
            text:
              type: string
              description: The extracted or typed text to simplify
              example: The experiment yielded different results because the conditions were not identical.
            language:
              type: string
              enum: [en, hi, mr]
              default: en
              description: Language of the text (en, hi, or mr)
            structured_content:
              type: object
              description: Optional document layout model; returned with tables and positions preserved
    responses:
      200:
        description: Text processed successfully (accepted, partial, or fallback)
      400:
        description: Invalid JSON, missing/empty text, or unsupported language
      413:
        description: Request text exceeds character limit
      422:
        description: Validation error
      503:
        description: Local model unavailable or busy
      504:
        description: Local inference timed out
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(status="error", error="Send a JSON object containing text."), 400

    text = data.get("text", "")
    if not isinstance(text, str):
        return jsonify(status="error", error="Text must be a string."), 400
    text = text.strip()
    language = data.get("language", "en")

    if not text:
        return jsonify({
            "status": "error",
            "error": "Missing required field: text",
        }), 400

    if not isinstance(language, str) or language not in ("en", "hi", "mr"):
        return jsonify(status="error", error="Choose English, Hindi, or Marathi."), 400

    structure = data.get("structured_content")
    if structure is not None:
        if (
            not isinstance(structure, dict)
            or structure.get("type") != "document"
            or not isinstance(structure.get("blocks"), list)
            or any(not isinstance(block, dict) for block in structure["blocks"])
        ):
            return jsonify(status="error", error="Invalid document structure."), 400
        try:
            render_structure(structure)
        except (TypeError, ValueError, KeyError, AttributeError):
            return jsonify(status="error", error="Invalid document structure."), 400

    result_obj: SimplificationResult | None = None
    try:
        if structure is None:
            if local_simplify is _DEFAULT_LOCAL_SIMPLIFY:
                result_obj = process_text_detailed(text, language)
                simplified = result_obj.simplified_text
            else:
                simplified = local_simplify(text, language)
        else:
            outcomes = []
            structure = process_structured_content(structure, language, outcomes=outcomes)
            simplified = render_structure(structure)
            accepted = sum(r.segments_accepted for r in outcomes)
            fallback = sum(r.segments_fallback for r in outcomes)
            scores = [r.semantic_similarity for r in outcomes if r.semantic_similarity is not None]
            result_obj = SimplificationResult(
                original_text=text, simplified_text=simplified, language=language,
                status=("partial" if fallback else "accepted") if accepted else "fallback",
                changed=any(r.changed for r in outcomes),
                semantic_similarity=min(scores, default=None),
                numbers_preserved=all(r.numbers_preserved for r in outcomes),
                model_version="5.1",
                experimental=True,
                segments_total=accepted + fallback, segments_accepted=accepted,
                segments_fallback=fallback,
                fallback_reasons=sorted({reason for r in outcomes for reason in r.fallback_reasons})
                if outcomes else ["no_eligible_prose"],
            )
    except ValueError as exc:
        msg = str(exc)
        code = 413 if "exceeds the maximum limit" in msg.lower() else 422
        return jsonify(status="error", error=msg), code
    except InferenceTimeoutError:
        return jsonify({
            "status": "error",
            "error": "Simplification timed out. Please try shorter text.",
        }), 504
    except (ModelUnavailableError, ModelBusyError):
        return jsonify({
            "status": "error",
            "error": "Simplification is unavailable. Please try again later.",
        }), 503
    except Exception:
        return jsonify({
            "status": "error",
            "error": "Simplification is unavailable. Please try again later.",
        }), 503

    changed = result_obj.changed if result_obj else " ".join(text.split()) != " ".join(simplified.split())
    validation_status = (
        result_obj.status
        if result_obj is not None
        else ("accepted" if changed else "fallback")
    )

    response_payload = {
        "status": "success",
        "validation_status": validation_status,
        "provider": "local-indicbart",
        "model_version": result_obj.model_version if result_obj else "5.1",
        "experimental": result_obj.experimental if result_obj else True,
        "changed": changed,
        "semantic_similarity": result_obj.semantic_similarity if result_obj else None,
        "numbers_preserved": result_obj.numbers_preserved if result_obj else True,
        "segments_total": result_obj.segments_total if result_obj else 1,
        "segments_accepted": (
            result_obj.segments_accepted if result_obj else (1 if changed else 0)
        ),
        "segments_fallback": (
            result_obj.segments_fallback if result_obj else (0 if changed else 1)
        ),
        "notice": _notice_for_status(validation_status, changed),
        "language": language,
        "originalText": text,
        "simplifiedText": simplified,
        **({"structured_content": structure} if structure is not None else {}),
    }
    if result_obj and result_obj.fallback_reasons:
        response_payload["fallback_reasons"] = result_obj.fallback_reasons

    return jsonify(response_payload), 200


@simplify_text_bp.route("/simplify", methods=["POST"])
def simplify_v2():
    """
    Simplify text using the local IndicBART V5.1 model (canonical schema).
    ---
    tags:
      - Simplification
    consumes:
      - application/json
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - text
            - language
          properties:
            text:
              type: string
            language:
              type: string
              enum: [en, hi, mr]
    responses:
      200:
        description: Simplification result (accepted, partial, or fallback)
      400:
        description: Invalid JSON, missing/empty text, or missing/unsupported language
      413:
        description: Request text exceeds character limit
      503:
        description: Local model unavailable or busy
      504:
        description: Local inference timed out
    """
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(status="error", error="Invalid JSON request body."), 400

    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        return jsonify(status="error", error="Field 'text' must be a non-empty string."), 400
    text = text.strip()

    if "language" not in data or not isinstance(data.get("language"), str) or not data["language"].strip():
        return jsonify(status="error", error="Missing required field: language."), 400
    language = data["language"].strip().lower()
    if language not in ("en", "hi", "mr"):
        return jsonify(
            status="error",
            error="Unsupported language. Supported languages: en, hi, mr.",
        ), 400

    try:
        result = process_text_detailed(text, language)
    except ValueError as exc:
        msg = str(exc)
        code = 413 if "exceeds the maximum limit" in msg.lower() else 422
        return jsonify(status="error", error=msg), code
    except InferenceTimeoutError:
        return jsonify(
            status="error",
            error="Simplification timed out. Please try shorter text.",
        ), 504
    except (ModelUnavailableError, ModelBusyError):
        return jsonify(
            status="error",
            error="Local simplification model is currently unavailable.",
        ), 503
    except Exception:
        return jsonify(
            status="error",
            error="Simplification failed. Please try again later.",
        ), 503

    return jsonify(result.to_api_dict()), 200
