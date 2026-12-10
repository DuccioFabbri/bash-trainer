"""Exercise-level aggregate history used by future exercise selection."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class ExerciseStatistics:
    exercise_id: str
    total_attempts: int = 0
    first_attempt_at: datetime | None = None
    last_attempt_at: datetime | None = None
    total_completions: int = 0
    last_completed_at: datetime | None = None
