"""Standalone real-model verification and evaluation script for AksharBuddy IndicBART V5.1.

Loads the verified local IndicBART V5.1 Epoch 1 weights and the local
SentenceTransformer semantic validator (strictly offline), runs:
1. The 6-case V2-vs-V5.1 comparison suite
2. The 6-case build-book critical-value & negation challenge set
3. A 30-sample unseen multilingual evaluation set (10 EN, 10 HI, 10 MR)
4. Live Flask endpoint contract checks (/api/simplify-text, /simplify, /process/text-format)

Distinguishes neural-model changes from coordination-split / lexical-fallback
changes, and reports latency, RAM, copy rate, acceptance rate, and fallback reasons.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import statistics
import sys
import time

os.environ["HF_HUB_OFFLINE"] = "1"
os.environ["TRANSFORMERS_OFFLINE"] = "1"

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app import app  # noqa: E402
from services.indicbart_v51 import V51TextSimplifierService, verify_v51  # noqa: E402
from services.indicbart_v51_guards import problems  # noqa: E402
from services.text_simplifier import reset_text_simplifier  # noqa: E402


def _rss_mb() -> float | None:
    try:
        import psutil  # type: ignore

        return round(psutil.Process().memory_info().rss / (1024 * 1024), 1)
    except Exception:
        pass
    try:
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
        if ctypes.windll.kernel32.K32GetProcessMemoryInfo(
            handle, ctypes.byref(counters), counters.cb
        ):
            return round(counters.WorkingSetSize / (1024 * 1024), 1)
    except Exception:
        return None
    return None


COMPARISON_CASES = [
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

CHALLENGE_CASES = [
    ("EN obligation + date", "en", "The meeting will commence on 15 January."),
    ("HI obligation + 30 min", "hi", "विद्यार्थियों को 30 मिनट पहले आना अनिवार्य है।"),
    ("MR obligation + 30 min", "mr", "विद्यार्थ्यांनी 30 मिनिटे आधी येणे बंधनकारक आहे."),
    ("EN negation + currency + date", "en", "Do not pay ₹500 before 12 May."),
    ("HI negation", "hi", "कल परीक्षा नहीं होगी।"),
    ("MR negation", "mr", "उद्या परीक्षा होणार नाही."),
]

UNSEEN_EVAL_SET = {
    "en": [
        "The library will remain closed until 18 March due to electrical maintenance.",
        "Applicants must submit two photographs along with their original identity card.",
        "Do not consume this medicine without consulting a qualified doctor.",
        "The workshop commences at 10:30 am and concludes at 4:00 pm.",
        "Students who score at least 75% attendance are eligible for the final examination.",
        "The committee decided to postpone the cultural festival until next month.",
        "You may borrow at most four books for a duration of 14 days.",
        "The municipal office will distribute free saplings to residents on Sunday.",
        "Please retain your payment receipt of ₹250 for future verification.",
        "Although the road was flooded, the ambulance reached the hospital on time.",
    ],
    "hi": [
        "पुस्तकालय 18 मार्च तक बिजली मरम्मत के कारण बंद रहेगा।",
        "आवेदकों को अपने मूल पहचान पत्र के साथ दो फोटो जमा करना अनिवार्य है।",
        "डॉक्टर की सलाह के बिना यह दवा न लें।",
        "कार्यशाला सुबह 10:30 बजे प्रारंभ होगी और शाम 4:00 बजे समाप्त होगी।",
        "जिन छात्रों की उपस्थिति कम से कम 75% है, वे अंतिम परीक्षा के लिए पात्र हैं।",
        "समिति ने सांस्कृतिक कार्यक्रम को अगले महीने तक स्थगित करने का निर्णय लिया है।",
        "आप 14 दिनों की अवधि के लिए अधिकतम चार पुस्तकें ले सकते हैं।",
        "नगरपालिका कार्यालय रविवार को निवासियों को निःशुल्क पौधे वितरित करेगा।",
        "कृपया भविष्य के सत्यापन के लिए ₹250 की भुगतान रसीद सुरक्षित रखें।",
        "बारिश अधिक होने के बावजूद एंबुलेंस समय पर अस्पताल पहुंच गई।",
    ],
    "mr": [
        "वीज दुरुस्तीमुळे ग्रंथालय 18 मार्चपर्यंत बंद राहील.",
        "अर्जदारांनी मूळ ओळखपत्रासोबत दोन छायाचित्रे सादर करणे बंधनकारक आहे.",
        "डॉक्टरांच्या सल्ल्याशिवाय हे औषध घेऊ नका.",
        "कार्यशाळा सकाळी 10:30 वाजता सुरू होईल आणि संध्याकाळी 4:00 वाजता संपेल.",
        "ज्या विद्यार्थ्यांची उपस्थिती किमान 75% आहे, ते अंतिम परीक्षेसाठी पात्र आहेत.",
        "समितीने सांस्कृतिक कार्यक्रम पुढील महिन्यापर्यंत पुढे ढकलण्याचा निर्णय घेतला आहे.",
        "तुम्ही 14 दिवसांच्या कालावधीसाठी जास्तीत जास्त चार पुस्तके घेऊ शकता.",
        "नगरपालिका कार्यालय रविवारी रहिवाशांना मोफत रोपे वितरित करेल.",
        "कृपया भविष्यातील पडताळणीसाठी ₹250 ची पावती जपून ठेवा.",
        "मुसळधार पाऊस असूनही रुग्णवाहिका वेळेत रुग्णालयात पोहोचली.",
    ],
}


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 3)


def main() -> int:
    reset_text_simplifier()
    service = V51TextSimplifierService()
    mem_before = _rss_mb()

    t_verify0 = time.perf_counter()
    verified_cfg = verify_v51(service.model_dir)
    verify_sec = round(time.perf_counter() - t_verify0, 3)

    t_load0 = time.perf_counter()
    service.load()
    load_sec = round(time.perf_counter() - t_load0, 3)
    mem_after_load = _rss_mb()

    report: dict = {
        "model_dir": str(service.model_dir),
        "model_version": verified_cfg.get("version"),
        "model_status": verified_cfg.get("model_status"),
        "similarity_threshold": verified_cfg.get("similarity_threshold"),
        "verify_time_seconds": verify_sec,
        "load_time_seconds": load_sec,
        "rss_mb_before_load": mem_before,
        "rss_mb_after_load": mem_after_load,
        "comparison_cases": [],
        "challenge_cases": [],
        "unseen_metrics": {},
        "unseen_samples": {},
        "endpoint_checks": {},
    }

    for label, lang, text in COMPARISON_CASES:
        raw_cands = service._generate_candidates(text.splitlines()[0], lang)
        t0 = time.perf_counter()
        res = service.simplify(text, language=lang)
        elapsed = round(time.perf_counter() - t0, 3)
        report["comparison_cases"].append(
            {
                "case": label,
                "language": lang,
                "input": text,
                "raw_first_segment_candidates": [c for c, _ in raw_cands],
                "final_output": res.simplified_text,
                "status": res.status,
                "changed": res.changed,
                "semantic_similarity": res.semantic_similarity,
                "numbers_preserved": res.numbers_preserved,
                "fallback_reasons": res.fallback_reasons,
                "latency_seconds": elapsed,
            }
        )

    for label, lang, text in CHALLENGE_CASES:
        raw_cands = service._generate_candidates(text, lang)
        t0 = time.perf_counter()
        res = service.simplify(text, language=lang)
        elapsed = round(time.perf_counter() - t0, 3)
        guard_issues = problems(text, res.simplified_text, lang)
        report["challenge_cases"].append(
            {
                "case": label,
                "language": lang,
                "input": text,
                "raw_candidates": [c for c, _ in raw_cands],
                "final_output": res.simplified_text,
                "status": res.status,
                "changed": res.changed,
                "semantic_similarity": res.semantic_similarity,
                "numbers_preserved": res.numbers_preserved,
                "guard_issues_on_final": guard_issues,
                "fallback_reasons": res.fallback_reasons,
                "latency_seconds": elapsed,
            }
        )

    for lang, samples in UNSEEN_EVAL_SET.items():
        latencies: list[float] = []
        rows = []
        neural_changed = 0
        accepted_total = 0
        accepted_neural = 0
        accepted_non_neural = 0
        partial_count = 0
        fallback_count = 0
        copy_count = 0
        semantic_failures = 0
        critical_failures = 0
        unsafe_final = 0

        for text in samples:
            raw_cands = [c for c, _ in service._generate_candidates(text, lang)]
            any_neural_diff = any(" ".join(c.split()) != " ".join(text.split()) for c in raw_cands)
            if any_neural_diff:
                neural_changed += 1

            t0 = time.perf_counter()
            res = service.simplify(text, language=lang)
            elapsed = round(time.perf_counter() - t0, 3)
            latencies.append(elapsed)

            if res.status == "accepted":
                accepted_total += 1
                if res.simplified_text in raw_cands and res.changed:
                    accepted_neural += 1
                    provenance = "neural"
                elif res.changed:
                    accepted_non_neural += 1
                    provenance = "lexical_or_split"
                else:
                    provenance = "unchanged"
            elif res.status == "partial":
                partial_count += 1
                provenance = "partial"
            else:
                fallback_count += 1
                provenance = "fallback"

            if not res.changed:
                copy_count += 1
            if "below_similarity_threshold" in res.fallback_reasons:
                semantic_failures += 1
            if any(
                r in res.fallback_reasons
                for r in ("numbers_changed", "negation_or_obligation_changed", "instruction_changed", "name_changed")
            ):
                critical_failures += 1
            if problems(text, res.simplified_text, lang):
                unsafe_final += 1

            rows.append(
                {
                    "input": text,
                    "raw_candidates": raw_cands,
                    "final_output": res.simplified_text,
                    "status": res.status,
                    "changed": res.changed,
                    "provenance": provenance,
                    "semantic_similarity": res.semantic_similarity,
                    "fallback_reasons": res.fallback_reasons,
                    "latency_seconds": elapsed,
                }
            )

        n = len(samples)
        report["unseen_metrics"][lang] = {
            "requests_total": n,
            "error_rate": 0.0,
            "model_generated_change_rate": round(neural_changed / n, 3),
            "validated_accept_rate": round(accepted_total / n, 3),
            "accepted_neural_count": accepted_neural,
            "accepted_lexical_or_split_count": accepted_non_neural,
            "partial_rate": round(partial_count / n, 3),
            "fallback_rate": round(fallback_count / n, 3),
            "copy_rate": round(copy_count / n, 3),
            "semantic_failures": semantic_failures,
            "critical_value_failures": critical_failures,
            "unsafe_final_changes": unsafe_final,
            "median_latency_seconds": round(statistics.median(latencies), 3),
            "p95_latency_seconds": _percentile(latencies, 95),
        }
        report["unseen_samples"][lang] = rows

    # Live Flask test_client checks across all 3 endpoints
    from services import text_simplifier as ts_mod

    ts_mod._service_singleton = service
    with app.test_client() as client:
        for lang, text in [
            ("en", "The meeting will commence on 15 January."),
            ("hi", "विद्यार्थियों को 30 मिनट पहले आना अनिवार्य है।"),
            ("mr", "विद्यार्थ्यांनी 30 मिनिटे आधी येणे बंधनकारक आहे."),
        ]:
            r1 = client.post("/api/simplify-text", json={"text": text, "language": lang})
            r2 = client.post("/simplify", json={"text": text, "language": lang})
            r3 = client.post("/process/text-format", json={"text": text, "language": lang})
            report["endpoint_checks"][lang] = {
                "api_simplify_text": {"status_code": r1.status_code, "body": r1.get_json()},
                "simplify": {"status_code": r2.status_code, "body": r2.get_json()},
                "process_text_format": {"status_code": r3.status_code, "body": r3.get_json()},
            }

        # Structured document live check
        structure = {
            "type": "document",
            "blocks": [
                {"type": "paragraph", "text": "The meeting will commence on 15 January."},
                {"type": "table", "headers": ["Fee", "Due Date"], "rows": [["₹500", "12 May"]]},
            ],
        }
        r_struct = client.post(
            "/api/simplify-text",
            json={
                "text": "The meeting will commence on 15 January.",
                "language": "en",
                "structured_content": structure,
            },
        )
        report["endpoint_checks"]["structured"] = {
            "status_code": r_struct.status_code,
            "body": r_struct.get_json(),
        }

    report["rss_mb_after_all"] = _rss_mb()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
