from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.application.services.catalog import ExerciseCatalog
from bash_trainer.config import Settings
from bash_trainer.domain.evaluation import EvaluationMode
from bash_trainer.infrastructure.exercises.yaml_repository import YamlExerciseSource


VALID_EXERCISE = """\
id: BASH-0001
version: 1
metadata:
  category: filesystem
  enabled: true
  estimated_duration_seconds: 45
  tags: [files, paths]
exercise:
  title: Create a directory
  description: Create the requested directory.
setup:
  filesystem:
    - path: /workspace/start
      type: directory
evaluation:
  mode: automatic
  checks:
    - type: filesystem
      path: /workspace/result
      condition: exists
      object_type: directory
feedback:
  success: Correct.
  failure: Try again.
  suggested_solution: mkdir result
"""


def write_exercise(root: Path, relative: str, content: str = VALID_EXERCISE) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def catalog_for(root: Path) -> ExerciseCatalog:
    settings = Settings(
        project_root=root.parent,
        database_path=root.parent / "data.sqlite3",
        exercise_root=root,
    )
    return ExerciseCatalog(settings, YamlExerciseSource)


def test_discovers_yaml_recursively_from_settings_exercise_root(tmp_path: Path) -> None:
    write_exercise(tmp_path, "readline/one.yaml")
    write_exercise(tmp_path, "nested/files/two.YML", VALID_EXERCISE.replace("BASH-0001", "BASH-0002"))
    catalog = catalog_for(tmp_path)
    assert {exercise.ref.exercise_id for exercise in catalog.all_exercises()} == {"BASH-0001", "BASH-0002"}
    assert catalog.exercise_root == tmp_path


def test_loads_valid_definition_and_setup(tmp_path: Path) -> None:
    write_exercise(tmp_path, "exercise.yaml")
    exercise = catalog_for(tmp_path).all_exercises()[0]
    assert exercise.ref.exercise_id == "BASH-0001"
    assert exercise.ref.schema_version == 1
    assert exercise.metadata.tags == ("files", "paths")
    assert exercise.setup[0].path == "/workspace/start"
    assert exercise.evaluation.mode == EvaluationMode.AUTOMATIC.value
    assert exercise.evaluation.checks[0]["condition"] == "exists"


def test_invalid_yaml_is_diagnosed_without_blocking_valid_files(tmp_path: Path) -> None:
    write_exercise(tmp_path, "valid.yaml")
    broken = write_exercise(tmp_path, "bad.yaml", "id: [unterminated")
    catalog = catalog_for(tmp_path)
    assert [item.ref.exercise_id for item in catalog.all_exercises()] == ["BASH-0001"]
    assert len(catalog.diagnostics()) == 1
    assert catalog.diagnostics()[0].source == broken
    assert "while parsing" in catalog.diagnostics()[0].message.lower()


def test_duplicate_yaml_mapping_key_is_diagnosed_and_other_files_load(tmp_path: Path) -> None:
    write_exercise(tmp_path, "valid.yaml")
    duplicate = write_exercise(
        tmp_path,
        "duplicate.yaml",
        VALID_EXERCISE.replace("  enabled: true\n", "  enabled: true\n  enabled: false\n"),
    )
    catalog = catalog_for(tmp_path)
    assert [exercise.ref.exercise_id for exercise in catalog.all_exercises()] == ["BASH-0001"]
    assert len(catalog.diagnostics()) == 1
    assert catalog.diagnostics()[0].source == duplicate
    assert "duplicate key" in catalog.diagnostics()[0].message.lower()


@pytest.mark.parametrize(
    "content, diagnostic",
    [
        (VALID_EXERCISE.replace("  title: Create a directory\n", ""), "missing required field"),
        (VALID_EXERCISE.replace("  title: Create a directory\n", "  title: Create a directory\n  surprise: yes\n"), "unknown field"),
        (VALID_EXERCISE.replace("version: 1", "version: 2"), "only version 1"),
        (VALID_EXERCISE.replace("mode: automatic", "mode: shell_script"), "evaluation.mode"),
        (VALID_EXERCISE.replace("      path: /workspace/result", "      path: /workspace/../outside"), "path components"),
        (VALID_EXERCISE.replace("      path: /workspace/result", "      path: /workspace/result/"), "trailing slash"),
    ],
)
def test_schema_errors_are_reported_and_file_is_skipped(
    tmp_path: Path, content: str, diagnostic: str
) -> None:
    path = write_exercise(tmp_path, "invalid.yaml", content)
    catalog = catalog_for(tmp_path)
    assert catalog.all_exercises() == ()
    assert len(catalog.diagnostics()) == 1
    assert catalog.diagnostics()[0].source == path
    assert diagnostic in catalog.diagnostics()[0].message.lower()


@pytest.mark.parametrize("mode", ["self_assessment", "user_input", "automatic"])
def test_all_approved_evaluation_modes_are_supported(tmp_path: Path, mode: str) -> None:
    if mode == "self_assessment":
        evaluation = "mode: self_assessment"
    elif mode == "user_input":
        evaluation = """mode: user_input
  input:
    type: integer
    label: How many files?
    validation:
      expected: 2"""
    else:
        evaluation = """mode: automatic
  checks:
    - type: filesystem
      path: /workspace/result.txt
      condition: content_equals
      expected: exact text"""
    content = VALID_EXERCISE.replace(
        "mode: automatic\n  checks:\n    - type: filesystem\n      path: /workspace/result\n      condition: exists\n      object_type: directory",
        evaluation,
    )
    write_exercise(tmp_path, f"{mode}.yaml", content)
    exercise = catalog_for(tmp_path).all_exercises()[0]
    assert exercise.evaluation.mode == mode


@pytest.mark.parametrize("comparison", ["exact", "normalized"])
def test_string_input_comparison_mode_is_validated(tmp_path: Path, comparison: str) -> None:
    evaluation = f"""mode: user_input
  input:
    type: string
    label: Enter the name
    validation:
      expected: notes.txt
      comparison: {comparison}"""
    content = VALID_EXERCISE.replace(
        "mode: automatic\n  checks:\n    - type: filesystem\n      path: /workspace/result\n      condition: exists\n      object_type: directory",
        evaluation,
    )
    write_exercise(tmp_path, "string-input.yaml", content)
    exercise = catalog_for(tmp_path).all_exercises()[0]
    assert exercise.evaluation.user_input is not None
    assert exercise.evaluation.user_input.comparison == comparison


@pytest.mark.parametrize("condition", ["contains_all", "contains_count"])
def test_pattern_is_preserved_for_supported_directory_conditions(tmp_path: Path, condition: str) -> None:
    expected = "expected: [a.txt, b.txt]" if condition == "contains_all" else "expected: 5"
    check = f"""type: filesystem
      path: /workspace/documenti
      condition: {condition}
      pattern: "*.txt"
      {expected}"""
    original = """type: filesystem
      path: /workspace/result
      condition: exists
      object_type: directory"""
    write_exercise(tmp_path, "pattern.yaml", VALID_EXERCISE.replace(original, check))
    catalog = catalog_for(tmp_path)
    assert len(catalog.all_exercises()) == 1
    assert catalog.all_exercises()[0].evaluation.checks[0]["pattern"] == "*.txt"


def test_pattern_must_be_nonempty_and_only_used_for_supported_conditions(tmp_path: Path) -> None:
    original = """type: filesystem
      path: /workspace/result
      condition: exists
      object_type: directory"""
    with_pattern = original + '\n      pattern: "*.txt"'
    write_exercise(tmp_path, "unsupported.yaml", VALID_EXERCISE.replace(original, with_pattern))
    write_exercise(
        tmp_path,
        "empty.yaml",
        VALID_EXERCISE.replace(
            original,
            'type: filesystem\n      path: /workspace/result\n      condition: contains_count\n      pattern: " "\n      expected: 2',
        ),
    )
    catalog = catalog_for(tmp_path)
    assert catalog.all_exercises() == ()
    assert len(catalog.diagnostics()) == 2
    assert any("unknown field" in diagnostic.message.lower() for diagnostic in catalog.diagnostics())
    assert any("pattern" in diagnostic.message.lower() for diagnostic in catalog.diagnostics())


@pytest.mark.parametrize(
    "expected,normalized",
    [
        ("\"755\"", "755"),
        ("\"644\"", "644"),
        ("\"0755\"", "755"),
        ("\"4755\"", "4755"),
        ("\"2755\"", "2755"),
        ("\"1755\"", "1755"),
    ],
)
def test_permission_string_modes_are_unambiguous(
    tmp_path: Path, expected: str, normalized: str
) -> None:
    check = f"""type: filesystem
      path: /workspace/result
      condition: permissions
      expected: {expected}"""
    original = """type: filesystem
      path: /workspace/result
      condition: exists
      object_type: directory"""
    write_exercise(tmp_path, "permissions.yaml", VALID_EXERCISE.replace(original, check))
    exercise = catalog_for(tmp_path).all_exercises()[0]
    assert exercise.evaluation.checks[0]["expected"] == normalized


@pytest.mark.parametrize("expected", ["\"888\"", "\"47555\"", "\"75\"", "755"])
def test_invalid_permission_modes_are_rejected(tmp_path: Path, expected: str) -> None:
    check = f"""type: filesystem
      path: /workspace/result
      condition: permissions
      expected: {expected}"""
    original = """type: filesystem
      path: /workspace/result
      condition: exists
      object_type: directory"""
    write_exercise(tmp_path, "bad-permissions.yaml", VALID_EXERCISE.replace(original, check))
    catalog = catalog_for(tmp_path)
    assert catalog.all_exercises() == ()
    assert len(catalog.diagnostics()) == 1
    assert "permission" in catalog.diagnostics()[0].message.lower() or "special" in catalog.diagnostics()[0].message.lower()


def test_duplicate_ids_exclude_every_conflicting_definition(tmp_path: Path) -> None:
    first = write_exercise(tmp_path, "a.yaml")
    second = write_exercise(tmp_path, "deep/b.yml")
    write_exercise(tmp_path, "c.yaml", VALID_EXERCISE.replace("BASH-0001", "BASH-0002"))
    catalog = catalog_for(tmp_path)
    assert [item.ref.exercise_id for item in catalog.all_exercises()] == ["BASH-0002"]
    duplicates = [diagnostic for diagnostic in catalog.diagnostics() if diagnostic.exercise_id]
    assert {item.source for item in duplicates} == {first, second}
    assert all("duplicate exercise id bash-0001" in item.message.lower() for item in duplicates)


def test_enabled_flag_is_exposed_without_scheduling_logic(tmp_path: Path) -> None:
    write_exercise(tmp_path, "enabled.yaml")
    write_exercise(tmp_path, "disabled.yaml", VALID_EXERCISE.replace("BASH-0001", "BASH-0002").replace("enabled: true", "enabled: false"))
    catalog = catalog_for(tmp_path)
    assert len(catalog.all_exercises()) == 2
    assert [item.ref.exercise_id for item in catalog.enabled_exercises()] == ["BASH-0001"]


def test_empty_and_missing_directories_return_available_empty_catalogs(tmp_path: Path) -> None:
    empty_root = tmp_path / "empty"
    empty_root.mkdir()
    empty = catalog_for(empty_root)
    assert empty.all_exercises() == ()
    assert empty.diagnostics() == ()

    missing = catalog_for(tmp_path / "missing")
    assert missing.all_exercises() == ()
    assert len(missing.diagnostics()) == 1
    assert "does not exist" in missing.diagnostics()[0].message.lower()


def test_yaml_cannot_override_container_policy(tmp_path: Path) -> None:
    write_exercise(tmp_path, "tampered.yaml", VALID_EXERCISE.replace("metadata:", "container_policy:\n  memory_bytes: 999999999\nmetadata:"))
    catalog = catalog_for(tmp_path)
    assert catalog.all_exercises() == ()
    assert "unknown field" in catalog.diagnostics()[0].message.lower()
