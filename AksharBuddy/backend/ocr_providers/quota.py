"""Persistent, thread-safe SQLite quota reservation ledger for cloud OCR budgets.

Protects free-tier OCR.space caps with conservative UTC calendar daily and
monthly budgets, atomic pre-submission reservations, persistent 429 cooldowns,
and zero refunds on uncertain timeouts.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import threading
from typing import Any

from .base import OCRQuotaExceededError


DEFAULT_QUOTA_DB_PATH = Path(__file__).resolve().parents[1] / ".ocr_quota.sqlite3"
DEFAULT_COOLDOWN_SECONDS = 60.0


@dataclass(frozen=True)
class QuotaReservation:
    """Receipt for one atomically reserved cloud OCR request unit."""

    engine: str
    day_key: str
    month_key: str
    daily_used: int
    daily_budget: int
    monthly_used: int
    monthly_budget: int


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


class OCRQuotaLedger:
    """Thread-safe, restart-persistent SQLite reservation ledger."""

    def __init__(
        self,
        db_path: Path | str = DEFAULT_QUOTA_DB_PATH,
        *,
        daily_budget: int = 400,
        engine2_monthly_budget: int = 20_000,
        engine3_monthly_budget: int = 800,
    ) -> None:
        self.db_path = Path(db_path)
        self.daily_budget = int(daily_budget)
        self.engine2_monthly_budget = int(engine2_monthly_budget)
        self.engine3_monthly_budget = int(engine3_monthly_budget)
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(
            str(self.db_path),
            timeout=30.0,
            isolation_level=None,  # Explicit BEGIN IMMEDIATE transactions
        )
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("PRAGMA journal_mode = WAL")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS quota_counters (
                        scope_key TEXT PRIMARY KEY,
                        count INTEGER NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS provider_state (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    )
                    """
                )
            finally:
                conn.close()

    def _monthly_budget_for(self, engine: str) -> int:
        if engine == "2":
            return self.engine2_monthly_budget
        if engine == "3":
            return self.engine3_monthly_budget
        raise ValueError(f"Unsupported engine for quota tracking: {engine!r}")

    def _scope_keys(self, engine: str, ts: datetime) -> tuple[str, str]:
        day_key = f"daily:{ts.strftime('%Y-%m-%d')}"
        month_key = f"monthly:engine{engine}:{ts.strftime('%Y-%m')}"
        return day_key, month_key

    def reserve(
        self,
        engine: str = "2",
        *,
        now: datetime | None = None,
    ) -> QuotaReservation:
        """Atomically reserve one cloud OCR request unit BEFORE HTTP submission.

        Raises ``OCRQuotaExceededError`` if in 429 cooldown or if either the
        daily global budget or the engine-specific monthly budget is exhausted.
        Reservations are never refunded on uncertain outcomes or timeouts.
        """
        engine_str = str(engine).strip()
        monthly_budget = self._monthly_budget_for(engine_str)
        ts = _utc_now(now)
        day_key, month_key = self._scope_keys(engine_str, ts)
        now_epoch = ts.timestamp()
        now_iso = ts.isoformat()

        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")

                row = conn.execute(
                    "SELECT value FROM provider_state WHERE key = 'cooldown_until'"
                ).fetchone()
                if row is not None:
                    try:
                        cooldown_until = float(row[0])
                    except ValueError:
                        cooldown_until = 0.0
                    if cooldown_until > now_epoch:
                        conn.execute("ROLLBACK")
                        raise OCRQuotaExceededError(
                            "Cloud OCR is temporarily paused after a rate limit."
                        )

                daily_row = conn.execute(
                    "SELECT count FROM quota_counters WHERE scope_key = ?",
                    (day_key,),
                ).fetchone()
                daily_used = int(daily_row[0]) if daily_row is not None else 0

                if daily_used + 1 > self.daily_budget:
                    conn.execute("ROLLBACK")
                    raise OCRQuotaExceededError(
                        "Daily cloud OCR budget has been reached."
                    )

                month_row = conn.execute(
                    "SELECT count FROM quota_counters WHERE scope_key = ?",
                    (month_key,),
                ).fetchone()
                monthly_used = int(month_row[0]) if month_row is not None else 0

                if monthly_used + 1 > monthly_budget:
                    conn.execute("ROLLBACK")
                    raise OCRQuotaExceededError(
                        f"Monthly cloud OCR Engine {engine_str} budget has been reached."
                    )

                new_daily = daily_used + 1
                new_monthly = monthly_used + 1

                conn.execute(
                    """
                    INSERT INTO quota_counters (scope_key, count, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(scope_key) DO UPDATE SET
                        count = excluded.count,
                        updated_at = excluded.updated_at
                    """,
                    (day_key, new_daily, now_iso),
                )
                conn.execute(
                    """
                    INSERT INTO quota_counters (scope_key, count, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(scope_key) DO UPDATE SET
                        count = excluded.count,
                        updated_at = excluded.updated_at
                    """,
                    (month_key, new_monthly, now_iso),
                )
                conn.execute("COMMIT")

                return QuotaReservation(
                    engine=engine_str,
                    day_key=day_key,
                    month_key=month_key,
                    daily_used=new_daily,
                    daily_budget=self.daily_budget,
                    monthly_used=new_monthly,
                    monthly_budget=monthly_budget,
                )
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()

    def record_rate_limit_cooldown(
        self,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        *,
        now: datetime | None = None,
    ) -> float:
        """Persist a cooldown period after HTTP 429 so jobs fall back locally."""
        ts = _utc_now(now)
        until = ts.timestamp() + max(1.0, float(cooldown_seconds))
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    INSERT INTO provider_state (key, value)
                    VALUES ('cooldown_until', ?)
                    ON CONFLICT(key) DO UPDATE SET value = excluded.value
                    """,
                    (str(until),),
                )
                conn.execute("COMMIT")
            except Exception:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            finally:
                conn.close()
        return until

    def get_usage(self, *, now: datetime | None = None) -> dict[str, Any]:
        """Return safe non-secret quota counts and cooldown status."""
        ts = _utc_now(now)
        day_key, e2_key = self._scope_keys("2", ts)
        _, e3_key = self._scope_keys("3", ts)
        now_epoch = ts.timestamp()

        with self._lock:
            conn = self._connect()
            try:
                rows = dict(
                    conn.execute(
                        "SELECT scope_key, count FROM quota_counters WHERE scope_key IN (?, ?, ?)",
                        (day_key, e2_key, e3_key),
                    ).fetchall()
                )
                cd_row = conn.execute(
                    "SELECT value FROM provider_state WHERE key = 'cooldown_until'"
                ).fetchone()
                cooldown_until = float(cd_row[0]) if cd_row is not None else 0.0
            finally:
                conn.close()

        return {
            "dailyUsed": int(rows.get(day_key, 0)),
            "dailyBudget": self.daily_budget,
            "engine2MonthlyUsed": int(rows.get(e2_key, 0)),
            "engine2MonthlyBudget": self.engine2_monthly_budget,
            "engine3MonthlyUsed": int(rows.get(e3_key, 0)),
            "engine3MonthlyBudget": self.engine3_monthly_budget,
            "inCooldown": cooldown_until > now_epoch,
        }
