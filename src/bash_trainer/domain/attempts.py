"""Attempt lifecycle rules without persistence or infrastructure dependencies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import StrEnum
from uuid import UUID

from bash_trainer.domain.evaluation import EvaluationResult, SubmissionOutcome
from bash_trainer.domain.exercises import ExerciseRef


class AttemptStatus(StrEnum):
    STARTING = "STARTING"
    RUNNING = "RUNNING"
    EVALUATING = "EVALUATING"
    COMPLETED = "COMPLETED"
    ABANDONED = "ABANDONED"
    INTERRUPTED = "INTERRUPTED"
    ERROR = "ERROR"


class AttemptOutcome(StrEnum):
    SUCCESS = "SUCCESS"
    ABANDONED = "ABANDONED"
    INTERRUPTED = "INTERRUPTED"
    ERROR = "ERROR"


@dataclass(slots=True)
class Attempt:
    attempt_id: UUID
    exercise: ExerciseRef
    started_at: datetime
    status: AttemptStatus = AttemptStatus.STARTING
    finished_at: datetime | None = None
    cleanup_pending: bool = False
    solution_viewed: bool = False

    def __post_init__(self) -> None:
        if self.started_at.tzinfo is None:
            raise ValueError("started_at must be timezone-aware.")
        if self.finished_at is not None and self.finished_at.tzinfo is None:
            raise ValueError("finished_at must be timezone-aware.")
        if self.status in _TERMINAL and self.finished_at is None:
            raise ValueError("Terminal attempts require finished_at.")
        if self.status not in _TERMINAL and self.finished_at is not None:
            raise ValueError("Active attempts cannot have finished_at.")

    @property
    def is_terminal(self) -> bool:
        return self.status in _TERMINAL

    def mark_running(self) -> None:
        self._require(AttemptStatus.STARTING)
        self.status = AttemptStatus.RUNNING

    def begin_evaluation(self) -> None:
        self._require(AttemptStatus.RUNNING)
        self.status = AttemptStatus.EVALUATING

    def record_evaluation(self, result: EvaluationResult, now: datetime | None = None) -> None:
        self._require(AttemptStatus.EVALUATING)
        if result.outcome is SubmissionOutcome.FAILED:
            self.status = AttemptStatus.RUNNING
            return
        self._finish(AttemptStatus.COMPLETED, now)

    def abandon(self, now: datetime | None = None) -> None:
        self._finish(
            AttemptStatus.ABANDONED,
            now,
            allowed={AttemptStatus.STARTING, AttemptStatus.RUNNING, AttemptStatus.EVALUATING},
        )

    def interrupt(self, now: datetime | None = None) -> None:
        self._finish(AttemptStatus.INTERRUPTED, now, allowed={AttemptStatus.STARTING, AttemptStatus.RUNNING, AttemptStatus.EVALUATING})

    def fail_technically(self, now: datetime | None = None) -> None:
        self._finish(AttemptStatus.ERROR, now, allowed={AttemptStatus.STARTING, AttemptStatus.RUNNING, AttemptStatus.EVALUATING})

    def mark_cleanup_pending(self) -> None:
        if not self.is_terminal:
            raise ValueError("Only a terminal attempt can have pending cleanup.")
        self.cleanup_pending = True

    def mark_cleanup_done(self) -> None:
        self.cleanup_pending = False

    def mark_solution_viewed(self) -> None:
        self.solution_viewed = True

    def _finish(
        self,
        status: AttemptStatus,
        now: datetime | None = None,
        allowed: set[AttemptStatus] | None = None,
    ) -> None:
        if allowed is None:
            allowed = {AttemptStatus.EVALUATING}
        self._require(*allowed)
        timestamp = now or datetime.now(timezone.utc)
        if timestamp.tzinfo is None:
            raise ValueError("finished_at must be timezone-aware.")
        self.status = status
        self.finished_at = timestamp

    def _require(self, *expected: AttemptStatus) -> None:
        if self.status not in expected:
            expected_values = ", ".join(item.value for item in expected)
            raise ValueError(f"Cannot transition {self.status.value}; expected {expected_values}.")


_TERMINAL = {
    AttemptStatus.COMPLETED,
    AttemptStatus.ABANDONED,
    AttemptStatus.INTERRUPTED,
    AttemptStatus.ERROR,
}


@dataclass(frozen=True, slots=True)
class OperationalAttempt:
    """Minimal persisted lifecycle record; not an analytical history item."""

    attempt_id: UUID
    exercise_id: str
    status: AttemptStatus
    created_at: datetime
    updated_at: datetime
    deadline_at: datetime | None
    container_id: str | None
    outcome: AttemptOutcome | None
    was_started: bool
    statistics_applied: bool
    cleanup_pending: bool
