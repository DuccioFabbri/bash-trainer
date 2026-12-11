"""Pure exercise evaluation over server-side definitions and manager snapshots."""

from __future__ import annotations

import fnmatch
import math
import re
from decimal import Decimal, InvalidOperation
from typing import Any

from bash_trainer.application.ports import WorkspaceEntry, WorkspaceObservation
from bash_trainer.domain.evaluation import EvaluationResult, SubmissionOutcome
from bash_trainer.domain.exercises import ExerciseDefinition, UserInputDefinition


class EvaluationTechnicalError(RuntimeError):
    """An evaluation could not be completed for a technical or invalid-state reason."""


class ExerciseEvaluator:
    """Evaluate attempts without Docker, persistence, UI, or command-history access."""

    def evaluate(
        self,
        definition: ExerciseDefinition,
        *,
        answer: object = None,
        observation: WorkspaceObservation | None = None,
    ) -> EvaluationResult:
        mode = definition.evaluation.mode
        if mode == "self_assessment":
            # Calling this method for this mode represents the user's explicit confirmation.
            return EvaluationResult(SubmissionOutcome.SUCCESS)
        if mode == "user_input":
            if definition.evaluation.user_input is None:
                raise EvaluationTechnicalError("User-input exercise has no input definition.")
            if _user_answer_matches(definition.evaluation.user_input, answer):
                return EvaluationResult(SubmissionOutcome.SUCCESS)
            return EvaluationResult(SubmissionOutcome.FAILED, ("user_input",))
        if mode == "automatic":
            if observation is None:
                raise EvaluationTechnicalError("Automatic evaluation requires a Docker workspace observation.")
            return _evaluate_checks(definition, observation)
        raise EvaluationTechnicalError("Exercise has an unsupported evaluation mode.")


def _user_answer_matches(input_definition: UserInputDefinition, answer: object) -> bool:
    input_type = input_definition.input_type
    expected = input_definition.expected

    if input_type == "string":
        if not isinstance(expected, str):
            raise EvaluationTechnicalError("User-input string definition is invalid.")
        if not isinstance(answer, str):
            return False
        if input_definition.comparison == "exact":
            return answer == expected
        if input_definition.comparison == "normalized":
            return _normalize_user_text(answer) == _normalize_user_text(expected)
        raise EvaluationTechnicalError("User-input string comparison is unsupported.")

    if input_type == "integer":
        if type(expected) is not int:
            raise EvaluationTechnicalError("User-input integer definition is invalid.")
        parsed = _parse_integer(answer)
        return parsed is not None and parsed == expected

    if input_type == "decimal":
        if type(expected) not in (int, float) or (type(expected) is float and not math.isfinite(expected)):
            raise EvaluationTechnicalError("User-input decimal definition is invalid.")
        expected_decimal = _parse_decimal(expected)
        answer_decimal = _parse_decimal(answer)
        return answer_decimal is not None and expected_decimal is not None and answer_decimal == expected_decimal

    if input_type == "boolean":
        if type(expected) is not bool:
            raise EvaluationTechnicalError("User-input boolean definition is invalid.")
        parsed = _parse_boolean(answer)
        return parsed is not None and parsed is expected

    raise EvaluationTechnicalError("User-input type is unsupported.")


def _normalize_user_text(value: str) -> str:
    return value.replace("\r\n", "\n").strip()


def _parse_integer(value: object) -> int | None:
    if type(value) is int:
        return value
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not re.fullmatch(r"[+-]?[0-9]+", text):
        return None
    try:
        return int(text, 10)
    except ValueError:
        return None


def _parse_decimal(value: object) -> Decimal | None:
    if type(value) is bool or value is None:
        return None
    if type(value) not in (str, int, float):
        return None
    text = str(value).strip()
    if not re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
        return None
    try:
        parsed = Decimal(text)
    except InvalidOperation:
        return None
    return parsed if parsed.is_finite() else None


def _parse_boolean(value: object) -> bool | None:
    if type(value) is bool:
        return value
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized == "true":
            return True
        if normalized == "false":
            return False
    return None


def _evaluate_checks(
    definition: ExerciseDefinition, observation: WorkspaceObservation
) -> EvaluationResult:
    entries = _validated_entries(observation)
    checks = definition.evaluation.checks
    if not checks:
        raise EvaluationTechnicalError("Automatic evaluation has no checks.")

    failed: list[str] = []
    for index, check in enumerate(checks, start=1):
        if not isinstance(check, dict):
            raise EvaluationTechnicalError("Automatic evaluation contains an invalid check.")
        if check.get("type") != "filesystem":
            raise EvaluationTechnicalError("Automatic evaluation contains an unsupported check type.")
        path = check.get("path")
        condition = check.get("condition")
        if not isinstance(path, str) or not _is_workspace_path(path):
            raise EvaluationTechnicalError("Automatic evaluation contains an invalid workspace path.")
        if not isinstance(condition, str):
            raise EvaluationTechnicalError("Automatic evaluation contains an invalid filesystem condition.")
        try:
            passed = _evaluate_filesystem_check(check, entries)
        except (KeyError, TypeError, ValueError) as exc:
            raise EvaluationTechnicalError("Automatic evaluation check definition is invalid.") from exc
        if not passed:
            failed.append(f"check-{index}")

    outcome = SubmissionOutcome.FAILED if failed else SubmissionOutcome.SUCCESS
    return EvaluationResult(outcome, tuple(failed))


def _validated_entries(observation: WorkspaceObservation) -> dict[str, WorkspaceEntry]:
    if not isinstance(observation, WorkspaceObservation) or not isinstance(observation.entries, tuple):
        raise EvaluationTechnicalError("Docker returned an invalid workspace observation.")
    entries: dict[str, WorkspaceEntry] = {}
    total_file_bytes = 0
    for entry in observation.entries:
        if not isinstance(entry, WorkspaceEntry) or not _is_workspace_path(entry.path):
            raise EvaluationTechnicalError("Docker returned an invalid workspace entry.")
        if entry.kind not in {"file", "directory", "symlink"}:
            raise EvaluationTechnicalError("Docker returned an unsupported workspace entry type.")
        if type(entry.size) is not int or entry.size < 0:
            raise EvaluationTechnicalError("Docker returned an invalid workspace entry size.")
        if type(entry.mode) is not int or not 0 <= entry.mode <= 0o7777:
            raise EvaluationTechnicalError("Docker returned an invalid workspace permission mode.")
        if entry.path in entries:
            raise EvaluationTechnicalError("Docker returned duplicate workspace paths.")
        if entry.kind == "file":
            if not isinstance(entry.content, bytes) or len(entry.content) != entry.size:
                raise EvaluationTechnicalError("Docker returned incomplete workspace file content.")
            total_file_bytes += entry.size
        elif entry.kind == "symlink":
            if not isinstance(entry.link_target, str) or not _is_workspace_path(entry.link_target, allow_root=True):
                raise EvaluationTechnicalError("Docker returned a symlink outside /workspace.")
        elif entry.content is not None:
            raise EvaluationTechnicalError("Docker returned unexpected content for a directory.")
        entries[entry.path] = entry

    if type(observation.total_file_bytes) is not int or observation.total_file_bytes != total_file_bytes:
        raise EvaluationTechnicalError("Docker returned an inconsistent workspace size.")

    for path in entries:
        components = path.split("/")[2:]
        for depth in range(1, len(components)):
            parent = "/workspace/" + "/".join(components[:depth])
            parent_entry = entries.get(parent)
            if parent_entry is not None and parent_entry.kind != "directory":
                raise EvaluationTechnicalError("Workspace observation contains paths beneath a non-directory entry.")
    return entries


def _is_workspace_path(path: str, *, allow_root: bool = False) -> bool:
    if allow_root and path == "/workspace":
        return True
    if not isinstance(path, str) or not path.startswith("/workspace/") or "\\" in path:
        return False
    relative = path[len("/workspace/"):]
    if not relative or path.endswith("/"):
        return False
    return all(component not in {"", ".", ".."} and "\x00" not in component for component in relative.split("/"))


def _evaluate_filesystem_check(
    check: dict[str, Any], entries: dict[str, WorkspaceEntry]
) -> bool:
    path = check["path"]
    condition = check["condition"]
    allowed = {"type", "path", "condition"}
    if condition in {"exists", "not_exists"}:
        allowed.add("object_type")
    elif condition in {"contains_all", "contains_count"}:
        allowed.update({"expected", "pattern"})
    elif condition in {"permissions", "content_equals"}:
        allowed.add("expected")
    else:
        raise ValueError("unsupported filesystem condition")
    required = {"type", "path", "condition"}
    if condition in {"contains_all", "contains_count", "permissions", "content_equals"}:
        required.add("expected")
    if set(check) - allowed or required - set(check):
        raise ValueError("filesystem check fields are invalid")

    entry = entries.get(path)
    object_type = check.get("object_type")
    if object_type is not None and object_type not in {"file", "directory"}:
        raise ValueError("unsupported object_type")

    if condition in {"exists", "not_exists"}:
        exists = entry is not None and (object_type is None or entry.kind == object_type)
        return exists if condition == "exists" else not exists

    if condition in {"contains_all", "contains_count"}:
        if entry is None or entry.kind != "directory":
            return False
        expected_names = check.get("expected")
        pattern = check.get("pattern")
        if condition == "contains_all":
            if not isinstance(expected_names, tuple) or any(not isinstance(name, str) for name in expected_names):
                raise ValueError("invalid contains_all expected names")
        else:
            if type(expected_names) is not int or expected_names < 0:
                raise ValueError("invalid contains_count expected value")
        if pattern is not None and (not isinstance(pattern, str) or not pattern.strip()):
            raise ValueError("invalid filename pattern")
        prefix = path.rstrip("/") + "/"
        children = [
            child.path[len(prefix):]
            for child in entries.values()
            if child.path.startswith(prefix) and "/" not in child.path[len(prefix):]
        ]
        if pattern is not None:
            children = [name for name in children if fnmatch.fnmatchcase(name, pattern)]
        if condition == "contains_all":
            return all(name in children for name in expected_names)
        return len(children) == expected_names

    if condition == "permissions":
        if entry is None or entry.kind not in {"file", "directory"}:
            return False
        expected_mode = check.get("expected")
        if not isinstance(expected_mode, str) or not re.fullmatch(r"[0-7]{3,4}", expected_mode):
            raise ValueError("invalid permission expectation")
        return entry.mode == int(expected_mode, 8)

    if condition == "content_equals":
        if entry is None or entry.kind != "file":
            return False
        expected_content = check.get("expected")
        if not isinstance(expected_content, str):
            raise ValueError("invalid expected file content")
        try:
            actual_text = entry.content.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            return False
        return _normalize_file_text(actual_text) == _normalize_file_text(expected_content)

    raise ValueError("unsupported filesystem condition")


def _normalize_file_text(value: str) -> str:
    return value.replace("\r\n", "\n")
