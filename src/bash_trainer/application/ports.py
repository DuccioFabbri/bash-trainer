"""Application-facing ports implemented by infrastructure adapters."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol
from uuid import UUID

from bash_trainer.config import ContainerPolicy
from bash_trainer.domain.exercises import ExerciseDefinition, SetupItem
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


@dataclass(frozen=True, slots=True)
class ContainerRef:
    attempt_id: UUID
    container_id: str


@dataclass(frozen=True, slots=True)
class WorkspaceEntry:
    path: str
    kind: str
    size: int
    mode: int
    content: bytes | None = None
    link_target: str | None = None


@dataclass(frozen=True, slots=True)
class WorkspaceObservation:
    entries: tuple[WorkspaceEntry, ...]
    total_file_bytes: int


@dataclass(frozen=True, slots=True)
class CleanupResult:
    removed: bool


class TerminalSession(Protocol):
    """Opaque PTY handle for the later presentation-layer terminal adapter."""

    def read(self, size: int = 4096) -> bytes: ...

    def write(self, data: bytes) -> None: ...

    def resize(self, columns: int, rows: int) -> None: ...

    def is_running(self) -> bool: ...

    def close(self) -> None: ...


class DockerSessionPort(Protocol):
    def create(self, attempt_id: UUID, policy: ContainerPolicy) -> ContainerRef: ...

    def apply_setup(self, ref: ContainerRef, setup: tuple[SetupItem, ...]) -> None: ...

    def open_shell(self, ref: ContainerRef) -> TerminalSession: ...

    def inspect_workspace(self, ref: ContainerRef) -> WorkspaceObservation: ...

    def close_and_remove(self, ref: ContainerRef) -> CleanupResult: ...


class OwnedContainerCleanupPort(Protocol):
    """Recovery-only access to containers positively labelled as ours."""

    def remove_owned_containers(self) -> tuple[str, ...]: ...

    def remove_owned_container(self, ref: ContainerRef) -> bool: ...
