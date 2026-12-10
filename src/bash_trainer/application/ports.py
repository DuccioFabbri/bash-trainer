"""Application-facing ports implemented by infrastructure adapters."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from bash_trainer.domain.exercises import ExerciseDefinition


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
