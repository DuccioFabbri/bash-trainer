"""Safe recursive YAML loader with strict V1 schema validation."""

from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import Any

import yaml
from yaml.constructor import ConstructorError

from bash_trainer.application.ports import CatalogDiagnostic, CatalogLoadResult
from bash_trainer.domain.exercises import (
    EvaluationDefinition,
    ExerciseDefinition,
    ExerciseMetadata,
    ExerciseRef,
    ExerciseText,
    FeedbackDefinition,
    SetupItem,
    UserInputDefinition,
)


MAX_YAML_BYTES = 1 * 1024 * 1024
MAX_SETUP_FILES = 100
MAX_SETUP_BYTES = 10 * 1024 * 1024
_EVALUATION_MODES = {"self_assessment", "user_input", "automatic"}
_CHECK_CONDITIONS = {
    "exists",
    "not_exists",
    "contains_all",
    "contains_count",
    "permissions",
    "content_equals",
}
_INPUT_TYPES = {"integer", "decimal", "string", "boolean"}


class _UniqueKeySafeLoader(yaml.SafeLoader):
    """SafeLoader variant that rejects ambiguous duplicate mapping keys."""


def _construct_unique_mapping(loader: _UniqueKeySafeLoader, node: yaml.MappingNode, deep: bool = False) -> dict:
    loader.flatten_mapping(node)
    mapping = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        try:
            duplicate = key in mapping
        except TypeError as exc:
            raise ConstructorError("while constructing a mapping", node.start_mark,
                                   "found an unhashable key", key_node.start_mark) from exc
        if duplicate:
            raise ConstructorError("while constructing a mapping", node.start_mark,
                                   f"found duplicate key {key!r}", key_node.start_mark)
        mapping[key] = loader.construct_object(value_node, deep=deep)
    return mapping


_UniqueKeySafeLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG,
    _construct_unique_mapping,
)


class ExerciseDefinitionError(ValueError):
    """A file parsed as YAML but did not satisfy the supported schema."""


class YamlExerciseSource:
    """Loads `.yaml` and `.yml` files below one configured exercise directory."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()

    def load_all(self) -> CatalogLoadResult:
        if not self.root.exists():
            return CatalogLoadResult((), (CatalogDiagnostic(self.root, "Exercise directory does not exist."),))
        if not self.root.is_dir():
            return CatalogLoadResult((), (CatalogDiagnostic(self.root, "Exercise root is not a directory."),))

        diagnostics: list[CatalogDiagnostic] = []
        candidates: list[tuple[Path, ExerciseDefinition]] = []
        try:
            paths = sorted(
                path for path in self.root.rglob("*")
                if path.suffix.lower() in {".yaml", ".yml"}
            )
        except OSError as exc:
            return CatalogLoadResult((), (CatalogDiagnostic(self.root, f"Unable to scan exercise directory: {exc}"),))

        for path in paths:
            try:
                if path.is_symlink() or not path.resolve().is_relative_to(self.root):
                    diagnostics.append(CatalogDiagnostic(path, "YAML file symlinks outside the exercise catalog are not loaded."))
                    continue
                if not path.is_file():
                    continue
                size = path.stat().st_size
                if size > MAX_YAML_BYTES:
                    raise ExerciseDefinitionError(f"YAML file exceeds the {MAX_YAML_BYTES}-byte limit.")
                with path.open("r", encoding="utf-8-sig") as stream:
                    data = yaml.load(stream, Loader=_UniqueKeySafeLoader)
                definition = parse_exercise(data)
                candidates.append((path, definition))
            except (OSError, UnicodeError, yaml.YAMLError, ExerciseDefinitionError, ValueError) as exc:
                diagnostics.append(CatalogDiagnostic(path, str(exc)))

        by_id: dict[str, list[tuple[Path, ExerciseDefinition]]] = defaultdict(list)
        for candidate in candidates:
            by_id[candidate[1].ref.exercise_id].append(candidate)

        duplicates = {exercise_id: items for exercise_id, items in by_id.items() if len(items) > 1}
        for exercise_id, items in duplicates.items():
            sources = ", ".join(str(path.relative_to(self.root)) for path, _ in items)
            for path, _ in items:
                diagnostics.append(CatalogDiagnostic(
                    path,
                    f"Duplicate exercise ID {exercise_id}; all definitions with this ID were ignored ({sources}).",
                    exercise_id,
                ))

        exercises = tuple(
            definition
            for path, definition in candidates
            if definition.ref.exercise_id not in duplicates
        )
        diagnostics.sort(key=lambda item: (str(item.source).casefold(), item.message))
        return CatalogLoadResult(exercises, tuple(diagnostics))


def parse_exercise(data: Any) -> ExerciseDefinition:
    root = _mapping(data, "document")
    _keys(root, {"id", "version", "metadata", "exercise", "setup", "evaluation", "feedback"},
          {"id", "version", "metadata", "exercise", "evaluation", "feedback"}, "document")
    exercise_id = _string(root["id"], "id")
    version = _integer(root["version"], "version", minimum=1)
    if version != 1:
        raise ExerciseDefinitionError(f"Unsupported schema version {version}; only version 1 is supported.")

    metadata_data = _mapping(root["metadata"], "metadata")
    _keys(metadata_data, {"category", "enabled", "estimated_duration_seconds", "tags"},
          {"category", "enabled", "estimated_duration_seconds", "tags"}, "metadata")
    metadata = ExerciseMetadata(
        category=_string(metadata_data["category"], "metadata.category"),
        enabled=_boolean(metadata_data["enabled"], "metadata.enabled"),
        estimated_duration_seconds=_integer(metadata_data["estimated_duration_seconds"],
                                             "metadata.estimated_duration_seconds", minimum=1),
        tags=_string_tuple(metadata_data["tags"], "metadata.tags"),
    )

    exercise_data = _mapping(root["exercise"], "exercise")
    _keys(exercise_data, {"title", "description"}, {"title", "description"}, "exercise")
    exercise = ExerciseText(
        title=_string(exercise_data["title"], "exercise.title"),
        description=_string(exercise_data["description"], "exercise.description", allow_empty=True),
    )

    setup = _parse_setup(root.get("setup", {}))
    evaluation = _parse_evaluation(root["evaluation"])

    feedback_data = _mapping(root["feedback"], "feedback")
    feedback_fields = {"success", "failure", "suggested_solution"}
    _keys(feedback_data, feedback_fields, feedback_fields, "feedback")
    feedback = FeedbackDefinition(
        success=_string(feedback_data["success"], "feedback.success", allow_empty=True),
        failure=_string(feedback_data["failure"], "feedback.failure", allow_empty=True),
        suggested_solution=_string(feedback_data["suggested_solution"],
                                   "feedback.suggested_solution", allow_empty=True),
    )

    try:
        ref = ExerciseRef(exercise_id, version)
    except ValueError as exc:
        raise ExerciseDefinitionError(str(exc)) from exc
    return ExerciseDefinition(ref, metadata, exercise, setup, evaluation, feedback)


def _parse_setup(value: Any) -> tuple[SetupItem, ...]:
    if value is None:
        value = {}
    setup = _mapping(value, "setup")
    _keys(setup, {"filesystem"}, set(), "setup")
    entries = setup.get("filesystem", [])
    if not isinstance(entries, list):
        raise ExerciseDefinitionError("setup.filesystem must be a list.")
    items: list[SetupItem] = []
    seen_paths: set[str] = set()
    content_bytes = 0
    file_count = 0
    for index, value in enumerate(entries):
        where = f"setup.filesystem[{index}]"
        item = _mapping(value, where)
        _keys(item, {"path", "type", "content"}, {"path", "type"}, where)
        path = _workspace_path(item["path"], f"{where}.path")
        if path in seen_paths:
            raise ExerciseDefinitionError(f"{where}.path duplicates {path!r}.")
        seen_paths.add(path)
        kind = _string(item["type"], f"{where}.type")
        if kind not in {"directory", "file"}:
            raise ExerciseDefinitionError(f"{where}.type must be 'directory' or 'file'.")
        content = None
        if "content" in item:
            content = _string(item["content"], f"{where}.content", allow_empty=True)
        if kind == "directory" and content is not None:
            raise ExerciseDefinitionError(f"{where}.content is only valid for a file.")
        if kind == "file":
            file_count += 1
            content = content or ""
            content_bytes += len(content.encode("utf-8"))
        items.append(SetupItem(path, kind, content))
    if file_count > MAX_SETUP_FILES:
        raise ExerciseDefinitionError(f"Setup exceeds the {MAX_SETUP_FILES}-file workspace limit.")
    if content_bytes > MAX_SETUP_BYTES:
        raise ExerciseDefinitionError(f"Setup file contents exceed the {MAX_SETUP_BYTES}-byte workspace limit.")
    return tuple(items)


def _parse_evaluation(value: Any) -> EvaluationDefinition:
    evaluation = _mapping(value, "evaluation")
    mode = _string(evaluation.get("mode"), "evaluation.mode")
    if mode not in _EVALUATION_MODES:
        raise ExerciseDefinitionError(f"evaluation.mode must be one of: {', '.join(sorted(_EVALUATION_MODES))}.")

    if mode == "self_assessment":
        _keys(evaluation, {"mode"}, {"mode"}, "evaluation")
        return EvaluationDefinition(mode)
    if mode == "user_input":
        _keys(evaluation, {"mode", "input"}, {"mode", "input"}, "evaluation")
        input_data = _mapping(evaluation["input"], "evaluation.input")
        _keys(input_data, {"type", "label", "validation"},
              {"type", "label", "validation"}, "evaluation.input")
        input_type = _string(input_data["type"], "evaluation.input.type")
        if input_type not in _INPUT_TYPES:
            raise ExerciseDefinitionError(f"evaluation.input.type must be one of: {', '.join(sorted(_INPUT_TYPES))}.")
        label = _string(input_data["label"], "evaluation.input.label")
        validation = _mapping(input_data["validation"], "evaluation.input.validation")
        _keys(validation, {"expected", "comparison"}, {"expected"}, "evaluation.input.validation")
        expected = validation["expected"]
        _validate_expected(expected, input_type)
        comparison = validation.get("comparison", "exact")
        if input_type == "string":
            comparison = _string(comparison, "evaluation.input.validation.comparison")
            if comparison not in {"exact", "normalized"}:
                raise ExerciseDefinitionError("String comparison must be 'exact' or 'normalized'.")
        elif "comparison" in validation:
            raise ExerciseDefinitionError("comparison is only supported for string user input.")
        return EvaluationDefinition(mode, UserInputDefinition(input_type, label, expected, comparison))

    _keys(evaluation, {"mode", "checks"}, {"mode", "checks"}, "evaluation")
    checks_value = evaluation["checks"]
    if not isinstance(checks_value, list) or not checks_value:
        raise ExerciseDefinitionError("evaluation.checks must be a non-empty list.")
    checks = tuple(_parse_check(value, index) for index, value in enumerate(checks_value))
    return EvaluationDefinition(mode, checks=checks)


def _parse_check(value: Any, index: int) -> dict[str, Any]:
    where = f"evaluation.checks[{index}]"
    check = _mapping(value, where)
    condition = _string(check.get("condition"), f"{where}.condition")
    if condition not in _CHECK_CONDITIONS:
        raise ExerciseDefinitionError(f"{where}.condition must be one of: {', '.join(sorted(_CHECK_CONDITIONS))}.")
    allowed = {"type", "path", "condition"}
    required = {"type", "path", "condition"}
    if condition in {"exists", "not_exists"}:
        allowed.add("object_type")
    elif condition == "contains_all":
        allowed.update({"expected", "pattern"})
        required.add("expected")
    elif condition == "contains_count":
        allowed.update({"expected", "pattern"})
        required.add("expected")
    elif condition == "permissions":
        allowed.add("expected")
        required.add("expected")
    elif condition == "content_equals":
        allowed.add("expected")
        required.add("expected")
    _keys(check, allowed, required, where)
    if _string(check["type"], f"{where}.type") != "filesystem":
        raise ExerciseDefinitionError(f"{where}.type must be 'filesystem'.")
    result: dict[str, Any] = {
        "type": "filesystem",
        "path": _workspace_path(check["path"], f"{where}.path"),
        "condition": condition,
    }
    if "object_type" in check:
        object_type = _string(check["object_type"], f"{where}.object_type")
        if object_type not in {"file", "directory"}:
            raise ExerciseDefinitionError(f"{where}.object_type must be 'file' or 'directory'.")
        result["object_type"] = object_type
    if "expected" in check:
        expected = check["expected"]
        if condition == "contains_all":
            expected = _string_tuple(expected, f"{where}.expected")
        elif condition == "contains_count":
            expected = _integer(expected, f"{where}.expected", minimum=0)
        elif condition == "permissions":
            expected = _permission_mode(expected, f"{where}.expected")
        elif condition == "content_equals":
            expected = _string(expected, f"{where}.expected", allow_empty=True)
        result["expected"] = expected
    if "pattern" in check:
        if condition not in {"contains_all", "contains_count"}:
            raise ExerciseDefinitionError(f"{where}.pattern is only valid for contains_all and contains_count.")
        result["pattern"] = _string(check["pattern"], f"{where}.pattern")
    return result


def _validate_expected(value: Any, input_type: str) -> None:
    valid = {
        "integer": lambda v: type(v) is int,
        "decimal": lambda v: type(v) in (int, float) and math.isfinite(v),
        "string": lambda v: isinstance(v, str),
        "boolean": lambda v: type(v) is bool,
    }[input_type](value)
    if not valid:
        raise ExerciseDefinitionError(f"Expected value does not match input type {input_type!r}.")


def _permission_mode(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise ExerciseDefinitionError(f"{where} must be an octal permission string such as '755'.")
    mode = value[1:] if len(value) == 4 and value.startswith("0") else value
    if not mode or any(char not in "01234567" for char in mode) or len(mode) > 4:
        raise ExerciseDefinitionError(f"{where} must be a valid octal permission string such as '755'.")
    if len(mode) != 3:
        raise ExerciseDefinitionError(f"{where} cannot set special permission bits.")
    return mode


def _workspace_path(value: Any, where: str) -> str:
    path = _string(value, where)
    pure = PurePosixPath(path)
    if not pure.is_absolute() or pure.parts[:1] != ("/",) or len(pure.parts) < 3 or pure.parts[1] != "workspace":
        raise ExerciseDefinitionError(f"{where} must be a path below /workspace.")
    if any(part in {".", ".."} for part in pure.parts):
        raise ExerciseDefinitionError(f"{where} cannot contain '.' or '..' path components.")
    if "\x00" in path:
        raise ExerciseDefinitionError(f"{where} cannot contain a NUL character.")
    normalized = str(pure)
    if normalized != path:
        raise ExerciseDefinitionError(f"{where} must be normalized without repeated separators or trailing slash.")
    return normalized


def _mapping(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ExerciseDefinitionError(f"{where} must be a mapping with string keys.")
    return value


def _keys(mapping: dict[str, Any], allowed: set[str], required: set[str], where: str) -> None:
    missing = required - mapping.keys()
    unknown = mapping.keys() - allowed
    if missing:
        raise ExerciseDefinitionError(f"{where} is missing required field(s): {', '.join(sorted(missing))}.")
    if unknown:
        raise ExerciseDefinitionError(f"{where} contains unknown field(s): {', '.join(sorted(unknown))}.")


def _string(value: Any, where: str, allow_empty: bool = False) -> str:
    if not isinstance(value, str) or (not allow_empty and not value.strip()):
        requirement = "a string" if allow_empty else "a non-empty string"
        raise ExerciseDefinitionError(f"{where} must be {requirement}.")
    return value


def _boolean(value: Any, where: str) -> bool:
    if type(value) is not bool:
        raise ExerciseDefinitionError(f"{where} must be a boolean.")
    return value


def _integer(value: Any, where: str, minimum: int) -> int:
    if type(value) is not int or value < minimum:
        raise ExerciseDefinitionError(f"{where} must be an integer >= {minimum}.")
    return value


def _string_tuple(value: Any, where: str) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise ExerciseDefinitionError(f"{where} must be a list of strings.")
    return tuple(_string(item, f"{where}[{index}]") for index, item in enumerate(value))
