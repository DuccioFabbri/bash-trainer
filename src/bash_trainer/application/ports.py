"""Application-facing ports implemented by infrastructure adapters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol

from bash_trainer.domain.exercises import ExerciseDefinition
from bash_trainer.domain.attempts import AttemptOutcome, AttemptStatus, OperationalAttempt
from bash_trainer.domain.statistics import ExerciseStatistics


@dataclass(frozen=True, slots=True)
class CatalogDiagnostic:
    source: Path
    message: str
    exercise_id: str | None = None


@dataclass(frozen=True, slots=True)
class CatalogLoadResult:
    exercises: tuple[ExerciseDefinition, ...]
    diagnostics: tuple[CatalogDiagnostic, ...]


class ExerciseSource(Protocol):
    def load_all(self) -> CatalogLoadResult: ...


class ExerciseCatalogPort(Protocol):
    def all_exercises(self) -> tuple[ExerciseDefinition, ...]: ...

    def enabled_exercises(self) -> tuple[ExerciseDefinition, ...]: ...

    def diagnostics(self) -> tuple[CatalogDiagnostic, ...]: ...


class AttemptRepository(Protocol):
    def create(self, attempt: OperationalAttempt) -> None: ...

    def get(self, attempt_id: str) -> OperationalAttempt | None: ...

    def transition(
        self,
        attempt_id: str,
        expected_status: AttemptStatus,
        new_status: AttemptStatus,
        *,
        updated_at: datetime,
    ) -> OperationalAttempt: ...

    def set_runtime_fields(
        self,
        attempt_id: str,
        expected_status: AttemptStatus,
        *,
        container_id: str | None,
        deadline_at: datetime | None,
        updated_at: datetime,
    ) -> OperationalAttempt: ...

    def mark_cleanup_pending(self, attempt_id: str) -> OperationalAttempt: ...

    def mark_cleanup_completed(self, attempt_id: str) -> OperationalAttempt: ...

    def delete_completed(self, attempt_id: str) -> None: ...

    def find_open(self) -> tuple[OperationalAttempt, ...]: ...

    def find_cleanup_pending(self) -> tuple[OperationalAttempt, ...]: ...


class ExerciseStatisticsRepository(Protocol):
    def get(self, exercise_id: str) -> ExerciseStatistics: ...

    def get_all(self) -> tuple[ExerciseStatistics, ...]: ...


class AttemptUnitOfWork(Protocol):
    def finalize(
        self,
        attempt_id: str,
        expected_status: AttemptStatus,
        outcome: AttemptOutcome,
        *,
        finished_at: datetime,
    ) -> OperationalAttempt: ...
