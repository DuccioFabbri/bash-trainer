from __future__ import annotations

import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from threading import Event, Thread
from uuid import UUID

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.application.ports import CleanupResult, ContainerRef
from bash_trainer.application.services.attempts import AttemptService, AttemptServiceError
from bash_trainer.application.services.evaluator import ExerciseEvaluator
from bash_trainer.config import ContainerPolicy
from bash_trainer.domain.attempts import AttemptOutcome, AttemptStatus
from bash_trainer.domain.exercises import (
    EvaluationDefinition, ExerciseDefinition, ExerciseMetadata, ExerciseRef,
    ExerciseText, FeedbackDefinition, UserInputDefinition,
)
from bash_trainer.infrastructure.database.repositories import SQLiteAttemptRepository, SQLiteAttemptUnitOfWork
from bash_trainer.infrastructure.database.sqlite import SQLiteDatabase


def exercise() -> ExerciseDefinition:
    return ExerciseDefinition(
        ExerciseRef("BASH-0001", 1), ExerciseMetadata("test", True, 60, ()),
        ExerciseText("Test", "Try"), (),
        EvaluationDefinition("user_input", UserInputDefinition("string", "answer", "yes")),
        FeedbackDefinition("ok", "again", "solution"),
    )


class Terminal:
    def __init__(self, fails_close=False): self.closed = False; self.fails_close = fails_close
    def close(self):
        self.closed = True
        if self.fails_close: raise RuntimeError("terminal close failed")
    def read(self, size=4096): return b""
    def write(self, data): pass
    def resize(self, columns, rows): pass
    def is_running(self): return True


class FakeDocker:
    def __init__(self): self.removed = []; self.ref = None; self.removal_event = Event()
    def create(self, attempt_id, policy):
        self.ref = ContainerRef(attempt_id, "owned-container")
        return self.ref
    def apply_setup(self, ref, setup): pass
    def open_shell(self, ref): return Terminal()
    def inspect_workspace(self, ref): raise AssertionError("not automatic")
    def close_and_remove(self, ref):
        self.removed.append(ref)
        self.removal_event.set()
        return CleanupResult(True)


@pytest.fixture
def components(tmp_path):
    db = SQLiteDatabase(tmp_path / "attempts.db")
    db.initialize()
    repo = SQLiteAttemptRepository(db)
    uow = SQLiteAttemptUnitOfWork(db)
    docker = FakeDocker()
    return repo, uow, docker


def service(components, *, clock=None, timeout=1800, supervisor=False):
    repo, uow, docker = components
    return AttemptService(repo, uow, docker, ExerciseEvaluator(), ContainerPolicy(timeout_seconds=timeout),
                          clock=clock, start_supervisor=supervisor, supervisor_interval=.01)


def test_start_failed_retry_success_solution_and_cleanup(components):
    repo, _, docker = components
    app = service(components)
    started = app.start(exercise())
    assert repo.get(started.attempt_id).status is AttemptStatus.RUNNING
    assert app.show_solution(started.attempt_id) == "solution"
    assert app.submit(started.attempt_id, answer="no").result.outcome.value == "FAILED"
    assert repo.get(started.attempt_id).status is AttemptStatus.RUNNING
    assert docker.removed == []
    assert app.submit(started.attempt_id, answer="yes").result.outcome.value == "SUCCESS"
    assert repo.get(started.attempt_id).outcome is AttemptOutcome.SUCCESS
    assert len(docker.removed) == 1 and started.terminal.closed
    with pytest.raises(AttemptServiceError): app.submit(started.attempt_id, answer="yes")
    app.shutdown()


def test_abandonment_and_cleanup_failure_keeps_saved_outcome(components):
    repo, _, docker = components
    app = service(components)
    started = app.start(exercise())
    original = docker.close_and_remove
    docker.close_and_remove = lambda ref: (_ for _ in ()).throw(RuntimeError("docker down"))
    with pytest.raises(AttemptServiceError, match="outcome was saved"):
        app.abandon(started.attempt_id)
    assert repo.get(started.attempt_id).outcome is AttemptOutcome.ABANDONED
    assert repo.get(started.attempt_id).cleanup_pending
    docker.close_and_remove = original
    app.shutdown()


def test_success_response_survives_cleanup_failure_and_reports_it(components):
    repo, _, docker = components
    app = service(components)
    started = app.start(exercise())
    docker.close_and_remove = lambda ref: (_ for _ in ()).throw(RuntimeError("docker down"))

    response = app.submit(started.attempt_id, answer="yes")

    assert response.result.outcome.value == "SUCCESS"
    assert response.feedback is not None
    assert "removal was not confirmed" in response.cleanup_error
    assert repo.get(started.attempt_id).outcome is AttemptOutcome.SUCCESS
    assert repo.get(started.attempt_id).cleanup_pending
    app.shutdown()


def test_unconfirmed_cleanup_is_not_marked_complete(components):
    repo, _, docker = components
    app = service(components)
    started = app.start(exercise())
    docker.close_and_remove = lambda ref: CleanupResult(False)

    with pytest.raises(AttemptServiceError, match="cleanup failed"):
        app.abandon(started.attempt_id)

    record = repo.get(started.attempt_id)
    assert record.outcome is AttemptOutcome.ABANDONED
    assert record.cleanup_pending
    app.shutdown()


def test_terminal_close_failure_does_not_skip_docker_cleanup(components):
    app = service(components)
    started = app.start(exercise())
    started.terminal.fails_close = True
    with pytest.raises(AttemptServiceError, match="Could not close the terminal"):
        app.abandon(started.attempt_id)
    assert components[0].get(started.attempt_id).outcome is AttemptOutcome.ABANDONED
    assert len(components[2].removed) == 1
    app.shutdown()


def test_technical_error_finalizes_and_removes_container(components):
    repo, _, docker = components
    app = service(components)
    started = app.start(exercise())
    app.handle_technical_error(started.attempt_id)
    assert repo.get(started.attempt_id).outcome is AttemptOutcome.ERROR
    assert len(docker.removed) == 1
    app.shutdown()


def test_autonomous_timeout_and_shutdown_stops_supervisor(components):
    now = [datetime(2026, 12, 16, tzinfo=timezone.utc)]
    app = service(components, clock=lambda: now[0], timeout=1, supervisor=True)
    started = app.start(exercise())
    now[0] = started.deadline_at
    deadline = time.monotonic() + 1
    while time.monotonic() < deadline:
        if components[2].removal_event.wait(.01):
            break
    assert components[0].get(started.attempt_id).outcome is AttemptOutcome.ABANDONED
    assert len(components[2].removed) == 1
    app.shutdown()
    assert app._thread is not None and not app._thread.is_alive()


def test_submit_and_abandon_overlap_has_one_serialized_outcome(components):
    app = service(components)
    started = app.start(exercise())
    evaluating = Event()
    continue_evaluation = Event()
    original_evaluate = app.evaluator.evaluate

    def blocking_evaluate(*args, **kwargs):
        evaluating.set()
        assert continue_evaluation.wait(2)
        return original_evaluate(*args, **kwargs)

    app.evaluator.evaluate = blocking_evaluate
    submit_responses = []
    abandon_errors = []
    submit_thread = Thread(
        target=lambda: submit_responses.append(app.submit(started.attempt_id, answer="yes"))
    )
    submit_thread.start()
    assert evaluating.wait(1)

    def abandon():
        try:
            app.abandon(started.attempt_id)
        except Exception as exc:
            abandon_errors.append(exc)

    abandon_thread = Thread(target=abandon)
    abandon_thread.start()
    continue_evaluation.set()
    submit_thread.join(2)
    abandon_thread.join(2)

    assert not submit_thread.is_alive() and not abandon_thread.is_alive()
    assert submit_responses[0].result.outcome.value == "SUCCESS"
    assert len(abandon_errors) == 1 and isinstance(abandon_errors[0], AttemptServiceError)
    assert components[0].get(started.attempt_id).outcome is AttemptOutcome.SUCCESS
    assert len(components[2].removed) == 1
    app.shutdown()


def test_database_failure_does_not_claim_success(components):
    app = service(components)
    started = app.start(exercise())
    app.unit_of_work.finalize = lambda *args, **kwargs: (_ for _ in ()).throw(RuntimeError("db down"))
    with pytest.raises(AttemptServiceError, match="save"):
        app.submit(started.attempt_id, answer="yes")
    app.shutdown()


def test_startup_rollback_reports_unconfirmed_container_removal(components, caplog):
    repo, _, docker = components
    original_setup = docker.apply_setup
    startup_error = RuntimeError("setup failed")

    def fail_setup(ref, setup):
        raise startup_error

    docker.apply_setup = fail_setup
    docker.close_and_remove = lambda ref: CleanupResult(False)
    app = service(components)

    with pytest.raises(AttemptServiceError, match="removal was not confirmed") as raised:
        app.start(exercise())

    assert raised.value.__cause__ is startup_error
    assert "did not confirm removal" in caplog.text
    assert repo.find_open() == ()
    docker.apply_setup = original_setup
    app.shutdown()
