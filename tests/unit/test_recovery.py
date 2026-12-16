from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.application.ports import ContainerRef
from bash_trainer.application.services.recovery import (
    StartupRecovery, create_attempt_service, initialize_attempt_service,
)
from bash_trainer.domain.attempts import AttemptOutcome, AttemptStatus, OperationalAttempt
from bash_trainer.infrastructure.database.repositories import (
    SQLiteAttemptRepository, SQLiteAttemptUnitOfWork, SQLiteExerciseStatisticsRepository,
)
from bash_trainer.infrastructure.database.sqlite import SQLiteDatabase


class Cleanup:
    def __init__(self): self.calls = 0; self.removed = set(); self.fail_ids = set()
    def remove_owned_containers(self): self.calls += 1; return tuple(self.removed)
    def remove_owned_container(self, ref: ContainerRef):
        if ref.container_id in self.fail_ids: raise RuntimeError("remove failed")
        self.removed.add(ref.container_id)
        return True


def test_recovery_interrupts_open_attempts_and_is_repeatable(tmp_path):
    db = SQLiteDatabase(tmp_path / "recovery.db")
    db.initialize()
    repo = SQLiteAttemptRepository(db)
    uow = SQLiteAttemptUnitOfWork(db)
    now = datetime(2026, 12, 16, tzinfo=timezone.utc)
    record = OperationalAttempt(
        __import__("uuid").uuid4(), "BASH-0001", AttemptStatus.RUNNING,
        now, now, None, "old-container", None, True, False, False,
    )
    repo.create(OperationalAttempt(
        record.attempt_id, record.exercise_id, AttemptStatus.STARTING, now, now,
        None, None, None, False, False, False,
    ))
    repo.transition(record.attempt_id, AttemptStatus.STARTING, AttemptStatus.RUNNING, updated_at=now)
    docker = Cleanup()
    recovery = StartupRecovery(repo, uow, docker, clock=lambda: now)
    recovery.recover()
    assert repo.get(record.attempt_id).outcome is AttemptOutcome.INTERRUPTED
    stats = SQLiteExerciseStatisticsRepository(db).get("BASH-0001")
    assert stats.total_attempts == 1 and stats.total_completions == 0
    recovery.recover()
    assert docker.calls == 2


def test_initialization_runs_recovery_before_constructing_service_and_continues_on_failure():
    events = []
    class BrokenRecovery:
        def recover(self):
            events.append("recovery")
            raise RuntimeError("historical recovery failed")
    result = initialize_attempt_service(BrokenRecovery(), lambda: events.append("service") or "ready")
    assert result == "ready"
    assert events == ["recovery", "service"]


def test_concrete_initializer_recovers_before_returning_service_and_continues_on_failure(tmp_path):
    from bash_trainer.application.services.evaluator import ExerciseEvaluator

    db = SQLiteDatabase(tmp_path / "initializer.db")
    db.initialize()
    repo = SQLiteAttemptRepository(db)
    uow = SQLiteAttemptUnitOfWork(db)
    now = datetime.now(timezone.utc)
    attempt_id = __import__("uuid").uuid4()
    repo.create(OperationalAttempt(attempt_id, "BASH-0001", AttemptStatus.STARTING,
                                    now, now, None, None, None, False, False, False))
    repo.transition(attempt_id, AttemptStatus.STARTING, AttemptStatus.RUNNING, updated_at=now)

    docker = Cleanup()
    repo.find_open = lambda: (_ for _ in ()).throw(RuntimeError("historical database error"))
    app = create_attempt_service(repo, uow, docker, ExerciseEvaluator(), start_supervisor=False)

    assert app is not None
    assert docker.calls == 1
    app.shutdown()


def test_recovery_keeps_pending_record_when_its_container_removal_fails(tmp_path):
    db = SQLiteDatabase(tmp_path / "pending.db")
    db.initialize()
    repo = SQLiteAttemptRepository(db)
    uow = SQLiteAttemptUnitOfWork(db)
    now = datetime.now(timezone.utc)
    attempt_id = __import__("uuid").uuid4()
    repo.create(OperationalAttempt(attempt_id, "BASH-0001", AttemptStatus.STARTING,
                                    now, now, None, None, None, False, False, False))
    repo.transition(attempt_id, AttemptStatus.STARTING, AttemptStatus.RUNNING, updated_at=now)
    repo.set_runtime_fields(attempt_id, AttemptStatus.RUNNING, container_id="skip-me",
                            deadline_at=now, updated_at=now)
    uow.finalize(attempt_id, AttemptStatus.RUNNING, AttemptOutcome.ABANDONED, finished_at=now)
    repo.mark_cleanup_pending(attempt_id)
    cleanup = Cleanup()
    cleanup.fail_ids.add("skip-me")
    StartupRecovery(repo, uow, cleanup).recover()
    pending = repo.get(attempt_id)
    assert pending is not None and pending.cleanup_pending


def test_recovery_logs_unconfirmed_pending_removal_and_keeps_record(tmp_path, caplog):
    db = SQLiteDatabase(tmp_path / "unconfirmed.db")
    db.initialize()
    repo = SQLiteAttemptRepository(db)
    uow = SQLiteAttemptUnitOfWork(db)
    now = datetime.now(timezone.utc)
    attempt_id = __import__("uuid").uuid4()
    repo.create(OperationalAttempt(attempt_id, "BASH-0001", AttemptStatus.STARTING,
                                    now, now, None, None, None, False, False, False))
    repo.transition(attempt_id, AttemptStatus.STARTING, AttemptStatus.RUNNING, updated_at=now)
    repo.set_runtime_fields(attempt_id, AttemptStatus.RUNNING, container_id="unconfirmed",
                            deadline_at=now, updated_at=now)
    uow.finalize(attempt_id, AttemptStatus.RUNNING, AttemptOutcome.ABANDONED, finished_at=now)
    repo.mark_cleanup_pending(attempt_id)
    cleanup = Cleanup()
    cleanup.remove_owned_container = lambda ref: False

    StartupRecovery(repo, uow, cleanup).recover()

    pending = repo.get(attempt_id)
    assert pending is not None and pending.cleanup_pending
    assert "did not confirm removal" in caplog.text


def test_recovery_database_failure_does_not_prevent_container_cleanup(tmp_path):
    db = SQLiteDatabase(tmp_path / "broken.db")
    db.initialize()
    repo = SQLiteAttemptRepository(db)
    uow = SQLiteAttemptUnitOfWork(db)
    docker = Cleanup()
    repo.find_open = lambda: (_ for _ in ()).throw(RuntimeError("db unavailable"))
    StartupRecovery(repo, uow, docker).recover()
    assert docker.calls == 1
