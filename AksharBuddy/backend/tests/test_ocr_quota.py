"""Unit tests for Phase 6 persistent SQLite quota reservation ledger."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import threading
import unittest

from ocr_providers import OCRQuotaExceededError, OCRQuotaLedger


class OCRQuotaLedgerTests(unittest.TestCase):
    def test_daily_and_separate_engine_monthly_caps_persist_across_restart(self):
        t0 = datetime(2026, 12, 17, 10, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "quota.sqlite3"
            ledger = OCRQuotaLedger(
                db,
                daily_budget=3,
                engine2_monthly_budget=10,
                engine3_monthly_budget=1,
            )

            r1 = ledger.reserve("2", now=t0)
            self.assertEqual((r1.daily_used, r1.monthly_used), (1, 1))

            r2 = ledger.reserve("3", now=t0)
            self.assertEqual((r2.daily_used, r2.monthly_used), (2, 1))

            # Engine 3 monthly cap (1) is now exhausted, while Engine 2 still has budget
            with self.assertRaises(OCRQuotaExceededError):
                ledger.reserve("3", now=t0)

            # Simulate backend restart by opening a fresh ledger instance on the same DB
            restarted = OCRQuotaLedger(
                db,
                daily_budget=3,
                engine2_monthly_budget=10,
                engine3_monthly_budget=1,
            )
            usage = restarted.get_usage(now=t0)
            self.assertEqual(usage["dailyUsed"], 2)
            self.assertEqual(usage["engine2MonthlyUsed"], 1)
            self.assertEqual(usage["engine3MonthlyUsed"], 1)

            r3 = restarted.reserve("2", now=t0)
            self.assertEqual((r3.daily_used, r3.monthly_used), (3, 2))

            # Daily budget (3) exhausted -> both engines denied
            with self.assertRaises(OCRQuotaExceededError):
                restarted.reserve("2", now=t0)

            # Next UTC calendar day resets daily budget while monthly persists
            next_day = t0 + timedelta(days=1)
            r4 = restarted.reserve("2", now=next_day)
            self.assertEqual((r4.daily_used, r4.monthly_used), (1, 3))

    def test_concurrent_reservations_never_overrun_budget(self):
        t0 = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "race.sqlite3"
            ledger = OCRQuotaLedger(
                db,
                daily_budget=5,
                engine2_monthly_budget=5,
                engine3_monthly_budget=5,
            )

            barrier = threading.Barrier(20)
            successes = 0
            denials = 0
            count_lock = threading.Lock()

            def worker():
                nonlocal successes, denials
                barrier.wait()
                try:
                    ledger.reserve("2", now=t0)
                    with count_lock:
                        successes += 1
                except OCRQuotaExceededError:
                    with count_lock:
                        denials += 1

            with ThreadPoolExecutor(max_workers=20) as pool:
                futures = [pool.submit(worker) for _ in range(20)]
                for f in futures:
                    f.result()

            self.assertEqual(successes, 5)
            self.assertEqual(denials, 15)
            usage = ledger.get_usage(now=t0)
            self.assertEqual(usage["dailyUsed"], 5)
            self.assertEqual(usage["engine2MonthlyUsed"], 5)

    def test_429_cooldown_persists_and_blocks_until_expiry(self):
        t0 = datetime(2026, 12, 17, 14, 0, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "cooldown.sqlite3"
            ledger = OCRQuotaLedger(db, daily_budget=10, engine2_monthly_budget=10)
            ledger.record_rate_limit_cooldown(60.0, now=t0)

            restarted = OCRQuotaLedger(db, daily_budget=10, engine2_monthly_budget=10)
            self.assertTrue(restarted.get_usage(now=t0 + timedelta(seconds=10))["inCooldown"])
            with self.assertRaises(OCRQuotaExceededError):
                restarted.reserve("2", now=t0 + timedelta(seconds=30))

            # After cooldown expires, reservation succeeds
            after = t0 + timedelta(seconds=61)
            self.assertFalse(restarted.get_usage(now=after)["inCooldown"])
            r = restarted.reserve("2", now=after)
            self.assertEqual(r.daily_used, 1)


if __name__ == "__main__":
    unittest.main()
