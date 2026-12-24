"""Run local upload and polling with no reference data passed to OCR."""
import argparse
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.verify_live_reader import extract
from scripts.benchmark_offline_ocr import (
    compute_cer, extract_table_cells, normalize_for_cer, validate_manifest_path,
)


def score(case, result):
    actual = normalize_for_cer(result["originalText"])
    doc = result.get("structuredContent") or {}
    record = {key: case[key] for key in ("file", "category", "variant", "language")}
    record["cer"] = round(compute_cer(case["text"], actual), 5)
    record["field_hits"] = {
        key: normalize_for_cer(value) in actual for key, value in case.get("fields", {}).items()
    }
    if "cells" in case:
        predicted = set(extract_table_cells(doc))
        expected = set(map(tuple, case["cells"]))
        record.update(correct=len(expected & predicted), expected=len(expected), returned=len(predicted))
    if "columns" in case:
        detected = sum(len(b.get("columns", [])) for b in doc.get("blocks", []))
        record["column_count_match"] = (detected or 1) == case["columns"] and bool(actual)
    return record


def cases_for_run(manifest, phone):
    cases = json.loads(manifest.read_text(encoding="utf8"))
    if not phone:
        return cases
    # Only include explicitly named photos of the clean originals. Do not
    # crawl a gallery or infer a reference transcription from OCR itself.
    photos = []
    for case in cases:
        if case["variant"] != "clean":
            continue
        key = case["source_id"]
        for suffix in (".jpg", ".jpeg", ".png", ".webp"):
            name = f"phone/{key}{suffix}"
            if validate_manifest_path(manifest.parent, name).is_file():
                photos.append(dict(case, file=name, variant="phone", synthetic=False))
    if not photos:
        raise ValueError("No matching captures in phone/ next to the manifest")
    return photos


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("manifest", type=Path)
    parser.add_argument("report", type=Path)
    parser.add_argument("--phone", action="store_true",
                        help="Only score matching photos of printed pages in phone/")
    parser.add_argument("--live", action="store_true",
                        help="Verify and score the desktop server already listening on port 5000")
    args = parser.parse_args()
    from runtime_build import BUILD
    from scripts.reader_client import reader_client
    client = reader_client(args.live)
    failures = 0
    cases = cases_for_run(args.manifest, args.phone)
    with args.report.open("x", encoding="utf8") as out:
        for case in cases:
            path = validate_manifest_path(args.manifest.parent, case["file"])
            try:
                record = score(case, extract(client, path, case["language"]))
                record["inputHash"] = hashlib.sha256(path.read_bytes()).hexdigest()
                record["referenceHash"] = hashlib.sha256(json.dumps(case, sort_keys=True).encode()).hexdigest()
            except Exception as exc:
                record = dict(file=case["file"], error=type(exc).__name__)
                failures += 1
            record["build"] = BUILD
            print(json.dumps(record, ensure_ascii=False), file=out, flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
