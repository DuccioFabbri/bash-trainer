from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.application.services.catalog import ExerciseCatalog
from bash_trainer.config import Settings
from bash_trainer.infrastructure.exercises.yaml_repository import YamlExerciseSource


def test_starter_catalog_loads_enabled_exercises_and_all_modes() -> None:
    root = Path(__file__).resolve().parents[2]
    settings = Settings.for_project(root)
    catalog = ExerciseCatalog(settings, YamlExerciseSource)

    exercises = catalog.enabled_exercises()
    assert {item.ref.exercise_id for item in exercises} == {"BASH-0001", "BASH-0002", "BASH-0003"}
    assert {item.evaluation.mode for item in exercises} == {
        "automatic", "user_input", "self_assessment",
    }
    assert catalog.diagnostics() == ()
