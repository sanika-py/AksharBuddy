"""Standalone real-model verification script for AksharBuddy IndicBART V2.

Loads the actual extracted fine-tuned IndicBART V2 weights and the local
SentenceTransformer semantic validator, runs Test Cases 1-4 plus long-text
and numeric preservation checks, and prints measured latency, memory,
similarity scores, and validation outcomes.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from services.text_simplifier import TextSimplifierService  # noqa: E402


def _rss_mb() -> float | None:
    try:
        import ctypes
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        if ctypes.windll.psapi.GetProcessMemoryInfo(
            handle, ctypes.byref(counters), counters.cb
        ):
            return round(counters.WorkingSetSize / (1024 * 1024), 1)
    except Exception:
        return None
    return None


TEST_CASES = [
    (
        "Test Case 1 - English",
        "en",
        "The experiment yielded different results because the conditions were not identical.",
    ),
    (
        "Test Case 2 - Hindi",
        "hi",
        "स्वस्थ जीवन के लिए संतुलित आहार का सेवन करना आवश्यक है।",
    ),
    (
        "Test Case 3 - Marathi (known semantic change)",
        "mr",
        "विद्यार्थ्यांनी उपलब्ध संसाधनांचा योग्य वापर करणे आवश्यक आहे.",
    ),
    (
        "Test Case 4 - Hallucination detection",
        "en",
        "Although the weather conditions were unfavorable, the participants continued their journey.",
    ),
    (
        "Test Case 5 - Numbers, currency, date, percentage",
        "en",
        "Submit the registration fee of ₹1,500.00 before 15/08/2026 to receive a 10% discount.",
    ),
    (
        "Test Case 6 - Multi-paragraph English",
        "en",
        (
            "The experiment yielded different results because the conditions were not identical.\n\n"
            "Although the weather conditions were unfavorable, the participants continued their journey."
        ),
    ),
]


def main() -> int:
    service = TextSimplifierService()
    mem_before = _rss_mb()
    t_load0 = time.perf_counter()
    service.load()
    load_sec = round(time.perf_counter() - t_load0, 3)

    report = {
        "model_dir": str(service.model_dir),
        "model_version": service.inference_config.get("version"),
        "similarity_threshold": service.inference_config.get("similarity_threshold"),
        "load_time_seconds": load_sec,
        "rss_mb_before_load": mem_before,
        "rss_mb_after_indicbart_load": _rss_mb(),
        "cases": [],
    }

    for idx, (label, lang, text) in enumerate(TEST_CASES):
        t0 = time.perf_counter()
        raw_candidate, truncated = service._generate_segment(text.splitlines()[0], lang)
        t_gen = round(time.perf_counter() - t0, 3)

        t1 = time.perf_counter()
        res = service.simplify(text, language=lang)
        t_total = round(time.perf_counter() - t1, 3)

        report["cases"].append(
            {
                "case": label,
                "language": lang,
                "input": text,
                "raw_first_segment_candidate": raw_candidate,
                "truncated": truncated,
                "final_output": res.simplified_text,
                "status": res.status,
                "changed": res.changed,
                "semantic_similarity": res.semantic_similarity,
                "numbers_preserved": res.numbers_preserved,
                "fallback_reasons": res.fallback_reasons,
                "raw_gen_seconds": t_gen,
                "full_simplify_seconds": t_total,
                "is_first_inference": idx == 0,
            }
        )

    report["rss_mb_after_all_cases"] = _rss_mb()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
