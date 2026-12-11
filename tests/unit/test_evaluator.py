from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.application.ports import WorkspaceEntry, WorkspaceObservation
from bash_trainer.application.services.evaluator import EvaluationTechnicalError, ExerciseEvaluator
from bash_trainer.domain.evaluation import EvaluationResult, SubmissionOutcome
from bash_trainer.domain.exercises import (
    EvaluationDefinition,
    ExerciseDefinition,
    ExerciseMetadata,
    ExerciseRef,
    ExerciseText,
    FeedbackDefinition,
    UserInputDefinition,
)


def make_exercise(
    mode: str,
    *,
    user_input: UserInputDefinition | None = None,
    checks: tuple[dict, ...] = (),
) -> ExerciseDefinition:
    return ExerciseDefinition(
        ref=ExerciseRef("BASH-0001", 1),
        metadata=ExerciseMetadata("readline", True, 60, ()),
        exercise=ExerciseText("Test", "Description"),
        setup=(),
        evaluation=EvaluationDefinition(mode, user_input=user_input, checks=checks),
        feedback=FeedbackDefinition("Completato", "Riprova", "RISPOSTA-SEGRETA"),
    )


def file(path: str, content: bytes, mode: int = 0o644) -> WorkspaceEntry:
    return WorkspaceEntry(path, "file", len(content), mode, content)


def directory(path: str, mode: int = 0o755) -> WorkspaceEntry:
    return WorkspaceEntry(path, "directory", 0, mode)


def symlink(path: str, target: str) -> WorkspaceEntry:
    return WorkspaceEntry(path, "symlink", len(target.encode()), 0o777, link_target=target)


def snapshot(*entries: WorkspaceEntry) -> WorkspaceObservation:
    return WorkspaceObservation(tuple(entries), sum(item.size for item in entries if item.kind == "file"))


def check(condition: str, path: str = "/workspace/docs", **fields: object) -> dict:
    return {"type": "filesystem", "path": path, "condition": condition, **fields}


def test_self_assessment_call_is_explicit_confirmation_and_never_uses_workspace() -> None:
    result = ExerciseEvaluator().evaluate(make_exercise("self_assessment"), observation=object())  # type: ignore[arg-type]
    assert result == EvaluationResult(SubmissionOutcome.SUCCESS)
    assert result.failed_check_ids == ()


@pytest.mark.parametrize(
    ("answer", "expected", "comparison", "outcome"),
    [
        ("notes.txt", "notes.txt", "exact", SubmissionOutcome.SUCCESS),
        ("Notes.txt", "notes.txt", "exact", SubmissionOutcome.FAILED),
        ("  Notes.txt\r\n", "Notes.txt", "normalized", SubmissionOutcome.SUCCESS),
        ("notes.txt", "Notes.txt", "normalized", SubmissionOutcome.FAILED),
        (None, "notes.txt", "exact", SubmissionOutcome.FAILED),
    ],
)
def test_string_user_input_comparison(answer, expected, comparison, outcome) -> None:
    definition = make_exercise(
        "user_input",
        user_input=UserInputDefinition("string", "File name", expected, comparison),
    )
    result = ExerciseEvaluator().evaluate(definition, answer=answer, observation=object())  # type: ignore[arg-type]
    assert result.outcome is outcome
    assert result.failed_check_ids == (() if outcome is SubmissionOutcome.SUCCESS else ("user_input",))


@pytest.mark.parametrize(
    ("answer", "expected", "outcome"),
    [
        ("+005", 5, SubmissionOutcome.SUCCESS),
        (5, 5, SubmissionOutcome.SUCCESS),
        ("5.0", 5, SubmissionOutcome.FAILED),
        (True, 1, SubmissionOutcome.FAILED),
        ("5x", 5, SubmissionOutcome.FAILED),
        ("  -2  ", -2, SubmissionOutcome.SUCCESS),
    ],
)
def test_integer_user_input_is_strict_and_excludes_bool(answer, expected, outcome) -> None:
    definition = make_exercise("user_input", user_input=UserInputDefinition("integer", "Count", expected))
    assert ExerciseEvaluator().evaluate(definition, answer=answer).outcome is outcome


@pytest.mark.parametrize(
    ("answer", "expected", "outcome"),
    [
        ("1.20", 1.2, SubmissionOutcome.SUCCESS),
        ("1.2e1", 12, SubmissionOutcome.SUCCESS),
        ("1,2", 1.2, SubmissionOutcome.FAILED),
        ("NaN", 1.2, SubmissionOutcome.FAILED),
        (True, 1, SubmissionOutcome.FAILED),
        ("0.30000000000000004", 0.3, SubmissionOutcome.FAILED),
    ],
)
def test_decimal_user_input_uses_finite_decimal_comparison(answer, expected, outcome) -> None:
    definition = make_exercise("user_input", user_input=UserInputDefinition("decimal", "Value", expected))
    assert ExerciseEvaluator().evaluate(definition, answer=answer).outcome is outcome


@pytest.mark.parametrize(
    ("answer", "expected", "outcome"),
    [
        (True, True, SubmissionOutcome.SUCCESS),
        (" TRUE ", True, SubmissionOutcome.SUCCESS),
        ("false", False, SubmissionOutcome.SUCCESS),
        ("yes", True, SubmissionOutcome.FAILED),
        (1, True, SubmissionOutcome.FAILED),
    ],
)
def test_boolean_user_input_accepts_only_boolean_values(answer, expected, outcome) -> None:
    definition = make_exercise("user_input", user_input=UserInputDefinition("boolean", "Confirm", expected))
    assert ExerciseEvaluator().evaluate(definition, answer=answer).outcome is outcome


def test_user_input_result_does_not_contain_answer_or_expected_value() -> None:
    private_value = "answer-must-not-leak"
    definition = make_exercise("user_input", user_input=UserInputDefinition("string", "Secret", private_value))
    result = ExerciseEvaluator().evaluate(definition, answer="wrong")
    assert private_value not in repr(result)
    assert "wrong" not in repr(result)
    assert not hasattr(result, "answer") and not hasattr(result, "expected")


def test_automatic_requires_manager_observation_and_rejects_bad_mode() -> None:
    evaluator = ExerciseEvaluator()
    with pytest.raises(EvaluationTechnicalError, match="requires a Docker workspace observation"):
        evaluator.evaluate(make_exercise("automatic"))
    with pytest.raises(EvaluationTechnicalError, match="unsupported evaluation mode"):
        evaluator.evaluate(make_exercise("unknown"))


def test_all_automatic_conditions_use_snapshot_and_stable_check_ids() -> None:
    observation = snapshot(
        directory("/workspace/docs"),
        file("/workspace/docs/a.txt", b"One\r\n", 0o644),
        file("/workspace/docs/sub/b.txt", b"Two", 0o600),
        directory("/workspace/docs/sub"),
        symlink("/workspace/docs/link", "/workspace/docs/a.txt"),
        directory("/workspace/empty"),
        file("/workspace/run.sh", b"#!/bin/sh", 0o755),
    )
    checks = (
        check("exists", object_type="directory"),
        check("not_exists", "/workspace/missing"),
        check("contains_all", expected=("a.txt",), pattern="*.txt"),
        check("contains_count", expected=1, pattern="*.txt"),
        check("contains_count", "/workspace/empty", expected=0),
        check("permissions", "/workspace/run.sh", expected="755"),
        check("content_equals", "/workspace/docs/a.txt", expected="One\n"),
        check("exists", "/workspace/docs/link"),
        check("exists", "/workspace/docs/link", object_type="file"),
    )
    result = ExerciseEvaluator().evaluate(
        make_exercise("automatic", checks=checks), observation=observation
    )
    assert result.outcome is SubmissionOutcome.FAILED
    assert result.failed_check_ids == ("check-9",)


def test_automatic_all_six_condition_types_can_succeed_together() -> None:
    observation = snapshot(
        directory("/workspace/docs"),
        file("/workspace/docs/note.txt", b"ok\r\n", 0o644),
        directory("/workspace/empty"),
    )
    checks = (
        check("exists", "/workspace/docs", object_type="directory"),
        check("not_exists", "/workspace/missing"),
        check("contains_all", "/workspace/docs", expected=("note.txt",), pattern="*.txt"),
        check("contains_count", "/workspace/docs", expected=1, pattern="*.txt"),
        check("permissions", "/workspace/docs/note.txt", expected="644"),
        check("content_equals", "/workspace/docs/note.txt", expected="ok\n"),
    )
    result = ExerciseEvaluator().evaluate(make_exercise("automatic", checks=checks), observation=observation)
    assert result.outcome is SubmissionOutcome.SUCCESS
    assert result.failed_check_ids == ()


def test_contains_checks_are_direct_case_sensitive_and_count_all_entry_kinds() -> None:
    observation = snapshot(
        directory("/workspace/docs"),
        file("/workspace/docs/a.txt", b"a"),
        directory("/workspace/docs/nested"),
        file("/workspace/docs/nested/b.txt", b"b"),
        symlink("/workspace/docs/link", "/workspace/docs/a.txt"),
    )
    checks = (
        check("contains_count", expected=1, pattern="*.txt"),
        check("contains_count", expected=3),
        check("contains_count", expected=1, pattern="A.TXT"),
    )
    result = ExerciseEvaluator().evaluate(make_exercise("automatic", checks=checks), observation=observation)
    assert result.failed_check_ids == ("check-3",)


def test_content_equals_requires_regular_utf8_file_and_normalizes_only_crlf() -> None:
    evaluator = ExerciseEvaluator()
    definition = make_exercise(
        "automatic",
        checks=(check("content_equals", "/workspace/file.txt", expected="line 1\nline 2"),),
    )
    assert evaluator.evaluate(definition, observation=snapshot(file("/workspace/file.txt", b"line 1\r\nline 2"))).outcome is SubmissionOutcome.SUCCESS
    assert evaluator.evaluate(definition, observation=snapshot(file("/workspace/file.txt", b"Line 1\nline 2"))).outcome is SubmissionOutcome.FAILED
    assert evaluator.evaluate(definition, observation=snapshot(file("/workspace/file.txt", b"\xff"))).outcome is SubmissionOutcome.FAILED
    assert evaluator.evaluate(definition, observation=snapshot(symlink("/workspace/file.txt", "/workspace/target"))).outcome is SubmissionOutcome.FAILED


@pytest.mark.parametrize(
    ("expected", "actual_mode"),
    [("755", 0o755), ("0755", 0o755), ("4755", 0o4755), ("2755", 0o2755), ("1755", 0o1755)],
)
def test_permissions_accept_three_and_four_digit_octal_modes(expected: str, actual_mode: int) -> None:
    definition = make_exercise(
        "automatic", checks=(check("permissions", "/workspace/run", expected=expected),)
    )
    result = ExerciseEvaluator().evaluate(
        definition, observation=snapshot(file("/workspace/run", b"x", actual_mode))
    )
    assert result.outcome is SubmissionOutcome.SUCCESS


@pytest.mark.parametrize(
    ("expected", "actual_mode"),
    [("4755", 0o755), ("2755", 0o1755), ("1755", 0o4755)],
)
def test_permissions_require_exact_special_bits(expected: str, actual_mode: int) -> None:
    definition = make_exercise(
        "automatic", checks=(check("permissions", "/workspace/run", expected=expected),)
    )
    result = ExerciseEvaluator().evaluate(
        definition, observation=snapshot(file("/workspace/run", b"x", actual_mode))
    )
    assert result.outcome is SubmissionOutcome.FAILED


def test_permissions_apply_to_directories_but_not_symlinks() -> None:
    evaluator = ExerciseEvaluator()
    directory_check = make_exercise("automatic", checks=(check("permissions", "/workspace/dir", expected="2750"),))
    assert evaluator.evaluate(directory_check, observation=snapshot(directory("/workspace/dir", 0o2750))).outcome is SubmissionOutcome.SUCCESS
    symlink_check = make_exercise("automatic", checks=(check("permissions", "/workspace/dir", expected="777"),))
    assert evaluator.evaluate(symlink_check, observation=snapshot(symlink("/workspace/dir", "/workspace/target"))).outcome is SubmissionOutcome.FAILED


def test_unsafe_or_inconsistent_symlink_observations_are_technical_errors() -> None:
    definition = make_exercise("automatic", checks=(check("exists", "/workspace/link"),))
    with pytest.raises(EvaluationTechnicalError, match="symlink outside"):
        ExerciseEvaluator().evaluate(
            definition,
            observation=snapshot(symlink("/workspace/link", "/etc/passwd")),
        )
    with pytest.raises(EvaluationTechnicalError, match="beneath a non-directory"):
        ExerciseEvaluator().evaluate(
            definition,
            observation=snapshot(
                symlink("/workspace/link", "/workspace/target"),
                file("/workspace/link/child", b"x"),
            ),
        )


def test_failed_checks_are_didactic_and_do_not_leak_expected_values() -> None:
    private_expected = "do-not-show-this-answer"
    definition = make_exercise(
        "automatic",
        checks=(check("content_equals", "/workspace/file", expected=private_expected),),
    )
    result = ExerciseEvaluator().evaluate(definition, observation=snapshot(file("/workspace/file", b"wrong")))
    assert result.outcome is SubmissionOutcome.FAILED
    assert result.failed_check_ids == ("check-1",)
    assert private_expected not in repr(result)


def test_malformed_observation_and_definition_raise_technical_error_without_values() -> None:
    definition = make_exercise("automatic", checks=(check("exists", "/workspace/x"),))
    with pytest.raises(EvaluationTechnicalError, match="inconsistent workspace size"):
        ExerciseEvaluator().evaluate(definition, observation=WorkspaceObservation((), 1))
    bad = make_exercise("automatic", checks=({"type": "filesystem", "path": "/outside", "condition": "exists"},))
    with pytest.raises(EvaluationTechnicalError, match="invalid workspace path"):
        ExerciseEvaluator().evaluate(bad, observation=snapshot())
