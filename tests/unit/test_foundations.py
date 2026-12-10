from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.config import ContainerPolicy, Settings
from bash_trainer.domain.attempts import Attempt, AttemptStatus
from bash_trainer.domain.evaluation import EvaluationMode, EvaluationResult, SubmissionOutcome
from bash_trainer.domain.exercises import ExerciseRef


def new_attempt() -> Attempt:
    return Attempt(
        attempt_id=uuid4(),
        exercise=ExerciseRef("BASH-0001", 1),
        started_at=datetime.now(timezone.utc),
    )


def test_policy_contains_approved_v1_limits() -> None:
    policy = ContainerPolicy()
    assert policy.image == "ubuntu:24.04"
    assert policy.timeout_seconds == 1800
    assert policy.memory_bytes == 256 * 1024 * 1024
    assert policy.nano_cpus == 1_000_000_000
    assert policy.pids_limit == 64
    assert policy.workspace_file_limit == 100
    assert policy.workspace_bytes_limit == 10 * 1024 * 1024
    assert policy.terminal_output_bytes_limit == 1024 * 1024
    assert policy.workspace_tmpfs_bytes == 64 * 1024 * 1024
    assert policy.temp_tmpfs_bytes == 16 * 1024 * 1024
    assert policy.network_disabled and policy.read_only_rootfs
    assert "ALL" in policy.cap_drop and policy.no_new_privileges


def test_policy_limits_can_be_configured_centrally() -> None:
    policy = ContainerPolicy(timeout_seconds=900, memory_bytes=512 * 1024 * 1024, pids_limit=128)
    assert policy.timeout_seconds == 900
    assert policy.memory_bytes == 512 * 1024 * 1024
    assert policy.pids_limit == 128


@pytest.mark.parametrize("field,value", [("timeout_seconds", 0), ("memory_bytes", -1), ("pids_limit", 0), ("network_disabled", False), ("read_only_rootfs", False), ("user", "0:0"), ("user", "root"), ("cap_drop", ())])
def test_policy_rejects_invalid_values_or_weaker_security(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        ContainerPolicy(**{field: value})


def test_settings_bind_servers_only_to_loopback() -> None:
    project = Path(".").resolve()
    settings = Settings.for_project(project)
    assert settings.api_host == settings.streamlit_host == "127.0.0.1"
    assert settings.database_path == project / "data" / "bash-trainer.sqlite3"
    assert settings.exercise_root == project / "exercises"
    with pytest.raises(ValueError):
        Settings(project, project / "db.sqlite3", project / "exercises", api_host="0.0.0.0")


@pytest.mark.parametrize("exercise_id", ["BASH-0001", "BASH-9999"])
def test_exercise_id_is_stable_format(exercise_id: str) -> None:
    assert ExerciseRef(exercise_id, 1).exercise_id == exercise_id


@pytest.mark.parametrize("exercise_id", ["bash-0001", "BASH-001", "BASH-10000", "OTHER-0001"])
def test_invalid_exercise_id_is_rejected(exercise_id: str) -> None:
    with pytest.raises(ValueError):
        ExerciseRef(exercise_id, 1)


@pytest.mark.parametrize("schema_version", [True, False, "1", 1.0, 0, -1])
def test_invalid_schema_version_is_rejected(schema_version: object) -> None:
    with pytest.raises(ValueError):
        ExerciseRef("BASH-0001", schema_version)  # type: ignore[arg-type]


def test_failed_submission_leaves_attempt_open_for_retry() -> None:
    attempt = new_attempt()
    attempt.mark_running()
    attempt.begin_evaluation()
    attempt.record_evaluation(EvaluationResult(SubmissionOutcome.FAILED, ("check-1",)))
    assert attempt.status is AttemptStatus.RUNNING
    assert not attempt.is_terminal
    attempt.begin_evaluation()
    attempt.record_evaluation(EvaluationResult(SubmissionOutcome.SUCCESS))
    assert attempt.status is AttemptStatus.COMPLETED
    assert attempt.is_terminal
    assert attempt.finished_at is not None


def test_attempt_can_be_abandoned_during_evaluation_and_cannot_reopen() -> None:
    attempt = new_attempt()
    attempt.mark_running()
    attempt.begin_evaluation()

    attempt.abandon()

    assert attempt.status is AttemptStatus.ABANDONED
    assert attempt.finished_at is not None
    with pytest.raises(ValueError):
        attempt.begin_evaluation()
    with pytest.raises(ValueError):
        attempt.record_evaluation(EvaluationResult(SubmissionOutcome.SUCCESS))


@pytest.mark.parametrize("terminal", [AttemptStatus.ABANDONED, AttemptStatus.INTERRUPTED, AttemptStatus.ERROR])
def test_terminal_outcomes_cannot_be_reopened(terminal: AttemptStatus) -> None:
    attempt = new_attempt()
    attempt.mark_running()
    if terminal is AttemptStatus.ABANDONED:
        attempt.abandon()
    elif terminal is AttemptStatus.INTERRUPTED:
        attempt.interrupt()
    else:
        attempt.fail_technically()
    assert attempt.status is terminal
    with pytest.raises(ValueError):
        attempt.begin_evaluation()


def test_cleanup_retry_does_not_change_terminal_outcome() -> None:
    attempt = new_attempt()
    attempt.mark_running()
    attempt.abandon()
    attempt.mark_cleanup_pending()
    assert attempt.status is AttemptStatus.ABANDONED
    attempt.mark_cleanup_done()
    assert attempt.status is AttemptStatus.ABANDONED
    assert not attempt.cleanup_pending


def test_evaluation_modes_are_the_approved_three() -> None:
    assert {mode.value for mode in EvaluationMode} == {"self_assessment", "user_input", "automatic"}


@pytest.mark.parametrize(
    "field",
    [
        "timeout_seconds",
        "memory_bytes",
        "nano_cpus",
        "pids_limit",
        "workspace_file_limit",
        "workspace_bytes_limit",
        "terminal_output_bytes_limit",
        "workspace_tmpfs_bytes",
        "temp_tmpfs_bytes",
    ],
)
@pytest.mark.parametrize("value", [True, 1.5, 0, -1])
def test_policy_numeric_limits_require_positive_plain_integers(field: str, value: object) -> None:
    with pytest.raises(ValueError, match="positive integer"):
        ContainerPolicy(**{field: value})


@pytest.mark.parametrize("user", ["0:1000", "1000:0", "1000", "1000:", ":1000", "one:1000", "1000:-1", "1000:1000:1000", 1000])
def test_policy_rejects_invalid_uid_gid(user: object) -> None:
    with pytest.raises(ValueError, match="UID:GID|non-root"):
        ContainerPolicy(user=user)  # type: ignore[arg-type]
