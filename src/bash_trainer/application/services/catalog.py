"""Application interface for the loaded exercise catalog."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from bash_trainer.application.ports import CatalogDiagnostic, ExerciseSource
from bash_trainer.config import Settings
from bash_trainer.domain.exercises import ExerciseDefinition


class ExerciseCatalog:
    """Loads YAML definitions from the root configured in Settings."""

    def __init__(
        self,
        settings: Settings,
        source_factory: Callable[[Path], ExerciseSource],
    ) -> None:
        self._settings = settings
        self._source = source_factory(settings.exercise_root)
        self._exercises: tuple[ExerciseDefinition, ...] = ()
        self._diagnostics: tuple[CatalogDiagnostic, ...] = ()
        self.reload()

    @property
    def exercise_root(self):
        return self._settings.exercise_root

    def reload(self) -> None:
        result = self._source.load_all()
        self._exercises = result.exercises
        self._diagnostics = result.diagnostics

    def all_exercises(self) -> tuple[ExerciseDefinition, ...]:
        return self._exercises

    def enabled_exercises(self) -> tuple[ExerciseDefinition, ...]:
        return tuple(exercise for exercise in self._exercises if exercise.enabled)

    def diagnostics(self) -> tuple[CatalogDiagnostic, ...]:
        return self._diagnostics
