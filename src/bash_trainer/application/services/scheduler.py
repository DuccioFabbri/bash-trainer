"""Deterministic sequential and uniform random exercise selection."""

from __future__ import annotations

import random
from enum import StrEnum

from bash_trainer.application.ports import ExerciseCatalogPort
from bash_trainer.domain.exercises import ExerciseDefinition


class SelectionMode(StrEnum):
    SEQUENTIAL = "SEQUENTIAL"
    RANDOM = "RANDOM"


class NoEnabledExercisesError(LookupError):
    """The catalog has no exercises currently enabled for selection."""


class ExerciseScheduler:
    """Select enabled exercises, keeping all selection state per instance."""

    def __init__(self, catalog: ExerciseCatalogPort, seed: int | None = None) -> None:
        self._catalog = catalog
        self._last_sequential_id: str | None = None
        self._random = random.Random(seed)

    def select(self, mode: SelectionMode | str) -> ExerciseDefinition:
        try:
            selection_mode = mode if isinstance(mode, SelectionMode) else SelectionMode(mode)
        except (TypeError, ValueError) as exc:
            allowed = ", ".join(item.value for item in SelectionMode)
            raise ValueError(f"Unsupported selection mode {mode!r}; expected one of: {allowed}.") from exc

        enabled = tuple(self._catalog.enabled_exercises())
        if not enabled:
            raise NoEnabledExercisesError("No enabled exercises are available in the catalog.")

        if selection_mode is SelectionMode.RANDOM:
            return self._random.choice(enabled)

        ordered = tuple(sorted(enabled, key=lambda exercise: exercise.ref.exercise_id))
        next_exercise = next(
            (
                exercise
                for exercise in ordered
                if self._last_sequential_id is None
                or exercise.ref.exercise_id > self._last_sequential_id
            ),
            ordered[0],
        )
        self._last_sequential_id = next_exercise.ref.exercise_id
        return next_exercise
