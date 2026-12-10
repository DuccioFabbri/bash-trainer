from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.application.services.scheduler import (
    ExerciseScheduler,
    NoEnabledExercisesError,
    SelectionMode,
)
from bash_trainer.domain.exercises import (
    EvaluationDefinition,
    ExerciseDefinition,
    ExerciseMetadata,
    ExerciseRef,
    ExerciseText,
    FeedbackDefinition,
)


def exercise(exercise_id: str, enabled: bool = True) -> ExerciseDefinition:
    return ExerciseDefinition(
        ref=ExerciseRef(exercise_id, 1),
        metadata=ExerciseMetadata("readline", enabled, 30, ()),
        exercise=ExerciseText(exercise_id, "Description"),
        setup=(),
        evaluation=EvaluationDefinition("self_assessment"),
        feedback=FeedbackDefinition("Success", "Failure", "Solution"),
    )


class FakeCatalog:
    def __init__(self, exercises: list[ExerciseDefinition]) -> None:
        self.exercises = exercises

    def all_exercises(self) -> tuple[ExerciseDefinition, ...]:
        return tuple(self.exercises)

    def enabled_exercises(self) -> tuple[ExerciseDefinition, ...]:
        return tuple(item for item in self.exercises if item.enabled)

    def diagnostics(self):
        return ()


def test_sequential_selection_sorts_by_id_and_advances() -> None:
    catalog = FakeCatalog([exercise("BASH-0003"), exercise("BASH-0001"), exercise("BASH-0002")])
    scheduler = ExerciseScheduler(catalog)
    assert [scheduler.select(SelectionMode.SEQUENTIAL).ref.exercise_id for _ in range(3)] == [
        "BASH-0001", "BASH-0002", "BASH-0003"
    ]


def test_sequential_selection_restarts_after_exhausting_cycle() -> None:
    scheduler = ExerciseScheduler(FakeCatalog([exercise("BASH-0002"), exercise("BASH-0001")]))
    assert [scheduler.select("SEQUENTIAL").ref.exercise_id for _ in range(3)] == [
        "BASH-0001", "BASH-0002", "BASH-0001"
    ]


def test_disabled_exercises_are_excluded() -> None:
    scheduler = ExerciseScheduler(
        FakeCatalog([exercise("BASH-0001", enabled=False), exercise("BASH-0002")])
    )
    assert scheduler.select(SelectionMode.SEQUENTIAL).ref.exercise_id == "BASH-0002"
    assert scheduler.select(SelectionMode.RANDOM).ref.exercise_id == "BASH-0002"


def test_random_selection_uses_only_enabled_candidates() -> None:
    catalog = FakeCatalog([exercise("BASH-0001", enabled=False), exercise("BASH-0002"), exercise("BASH-0003")])
    scheduler = ExerciseScheduler(catalog, seed=17)
    for _ in range(50):
        assert scheduler.select(SelectionMode.RANDOM).ref.exercise_id in {"BASH-0002", "BASH-0003"}


def test_random_selection_is_reproducible_with_same_seed() -> None:
    catalog = FakeCatalog([exercise("BASH-0001"), exercise("BASH-0002"), exercise("BASH-0003")])
    first = ExerciseScheduler(catalog, seed=42)
    second = ExerciseScheduler(catalog, seed=42)
    sequence_one = [first.select(SelectionMode.RANDOM).ref.exercise_id for _ in range(20)]
    sequence_two = [second.select(SelectionMode.RANDOM).ref.exercise_id for _ in range(20)]
    assert sequence_one == sequence_two


def test_random_selection_uses_instance_local_generator_state() -> None:
    catalog = FakeCatalog([exercise("BASH-0001"), exercise("BASH-0002")])
    first = ExerciseScheduler(catalog, seed=9)
    second = ExerciseScheduler(catalog, seed=9)
    control = ExerciseScheduler(catalog, seed=9)
    for _ in range(5):
        second.select(SelectionMode.RANDOM)
    assert [first.select(SelectionMode.RANDOM).ref.exercise_id for _ in range(10)] == [
        control.select(SelectionMode.RANDOM).ref.exercise_id for _ in range(10)
    ]


def test_sequential_state_is_instance_local_and_random_does_not_move_cursor() -> None:
    catalog = FakeCatalog([exercise("BASH-0001"), exercise("BASH-0002"), exercise("BASH-0003")])
    first = ExerciseScheduler(catalog, seed=1)
    second = ExerciseScheduler(catalog, seed=1)
    assert first.select(SelectionMode.SEQUENTIAL).ref.exercise_id == "BASH-0001"
    first.select(SelectionMode.RANDOM)
    assert first.select(SelectionMode.SEQUENTIAL).ref.exercise_id == "BASH-0002"
    assert second.select(SelectionMode.SEQUENTIAL).ref.exercise_id == "BASH-0001"


def test_catalog_changes_are_reflected_between_selections() -> None:
    catalog = FakeCatalog([exercise("BASH-0001"), exercise("BASH-0002")])
    scheduler = ExerciseScheduler(catalog)
    assert scheduler.select(SelectionMode.SEQUENTIAL).ref.exercise_id == "BASH-0001"
    catalog.exercises = [exercise("BASH-0001"), exercise("BASH-0003"), exercise("BASH-0004")]
    assert scheduler.select(SelectionMode.SEQUENTIAL).ref.exercise_id == "BASH-0003"
    catalog.exercises = [exercise("BASH-0001"), exercise("BASH-0004")]
    assert scheduler.select(SelectionMode.SEQUENTIAL).ref.exercise_id == "BASH-0004"
    catalog.exercises = [exercise("BASH-0001"), exercise("BASH-0002")]
    assert scheduler.select(SelectionMode.SEQUENTIAL).ref.exercise_id == "BASH-0001"


@pytest.mark.parametrize("items", [[], [exercise("BASH-0001", enabled=False)]])
def test_empty_or_all_disabled_catalog_raises(items: list[ExerciseDefinition]) -> None:
    scheduler = ExerciseScheduler(FakeCatalog(items))
    with pytest.raises(NoEnabledExercisesError):
        scheduler.select(SelectionMode.SEQUENTIAL)
    with pytest.raises(NoEnabledExercisesError):
        scheduler.select(SelectionMode.RANDOM)


def test_single_enabled_exercise_is_always_selected() -> None:
    scheduler = ExerciseScheduler(FakeCatalog([exercise("BASH-0004")]), seed=3)
    for mode in SelectionMode:
        assert [scheduler.select(mode).ref.exercise_id for _ in range(3)] == [
            "BASH-0004", "BASH-0004", "BASH-0004"
        ]


@pytest.mark.parametrize("mode", ["adaptive", "sequential", "", None])
def test_invalid_selection_mode_raises_value_error(mode: object) -> None:
    scheduler = ExerciseScheduler(FakeCatalog([exercise("BASH-0001")]))
    with pytest.raises(ValueError, match="Unsupported selection mode"):
        scheduler.select(mode)  # type: ignore[arg-type]
