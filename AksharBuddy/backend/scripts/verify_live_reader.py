"""Run the real local Flask job pipeline. Never print private source text."""

import argparse
import io
import json
import os
from pathlib import Path
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

SAMPLES = {
    "en": "Students are required to obtain prior authorization before entering the laboratory.",
    "hi": "विद्यार्थियों को प्रयोगशाला में प्रवेश करने से पहले अनुमति प्राप्त करना अनिवार्य है।",
    "mr": "विद्यार्थ्यांनी प्रयोगशाळेत प्रवेश करण्यापूर्वी परवानगी घेणे अनिवार्य आहे.",
}


def extract(client, path, language):
    started = time.monotonic()
    created = client.post(
        "/api/extraction-jobs",
        data={
            "file": (io.BytesIO(path.read_bytes()), "scan" + path.suffix),
            "language": language,
        },
    )
    if created.status_code != 202:
        raise RuntimeError(f"upload returned {created.status_code}")
    url = "/api/extraction-jobs/" + created.json["jobId"]
    while time.monotonic() - started < 180:
        job = client.get(url).json
        if job["state"] == "complete":
            client.delete(url)  # Release our result before the bounded job cache fills.
            return job["result"]
        if job["state"] in {"failed", "cancelled"}:
            client.delete(url)
            raise RuntimeError(job["state"])
        time.sleep(0.05)
    client.delete(url)
    raise TimeoutError("job exceeded 180 seconds")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--model", action="store_true")
    args = parser.parse_args()
    if not args.manifest and not args.model:
        parser.error("supply --manifest or --model")
    os.environ.update(
        OCR_PROVIDER="local",
        AKSHARBUDDY_OCR_PIPELINE="layout_v1",
        HF_HUB_OFFLINE="1",
        AKSHARBUDDY_SEMANTIC_LOCAL_ONLY="true",
    )
    from app import app
    from scripts.benchmark_offline_ocr import (
        compute_cer,
        extract_menu_pairs,
        extract_table_cells,
        multiset_prf1,
        validate_manifest_path,
    )

    client = app.test_client()
    failed = False
    if args.manifest:
        for index, case in enumerate(json.loads(args.manifest.read_text(encoding="utf-8"))):
            path = validate_manifest_path(args.manifest.parent, case["file"])
            start = time.monotonic()
            result = extract(client, path, case["language"])
            doc = result.get("structuredContent") or {}
            blocks = doc.get("blocks", [])
            report = dict(
                index=index,
                ms=round((time.monotonic() - start) * 1000),
                blocks=[b["type"] for b in blocks],
                columns=[len(b["columns"]) for b in blocks if b["type"] == "columns"],
            )
            if "text" in case:
                report["cer"] = compute_cer(case["text"], result["originalText"])
            for name, fn in [("pairs", extract_menu_pairs), ("cells", extract_table_cells)]:
                if name in case:
                    report[name + "_f1"] = multiset_prf1([tuple(x) for x in case[name]], fn(doc))[2]
            print(json.dumps(report))
    if args.model:
        from services.text_simplifier import (
            resolve_model_dir,
            verify_model_files,
            ModelUnavailableError,
        )

        try:
            verify_model_files(resolve_model_dir())
        except ModelUnavailableError as exc:
            print(json.dumps({"model_preflight": str(exc)}))
            failed = True
        for language, text in SAMPLES.items():
            response = client.post("/api/simplify-text", json=dict(text=text, language=language))
            fields = ("changed", "validation_status", "segments_accepted", "fallback_reasons")
            report = {k: response.json.get(k) for k in fields}
            print(json.dumps(dict(language=language, http=response.status_code, **report)))
            failed |= response.status_code != 200 or not report["changed"]
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
