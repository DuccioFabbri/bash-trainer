from __future__ import annotations

import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.domain.attempts import AttemptOutcome, AttemptStatus, OperationalAttempt
from bash_trainer.infrastructure.database.repositories import (
    AttemptNotFound,
    AttemptStateConflict,
    SQLiteAttemptRepository,
    SQLiteAttemptUnitOfWork,
    SQLiteExerciseStatisticsRepository,
)
from bash_trainer.infrastructure.database.sqlite import (
    CURRENT_SCHEMA_VERSION,
    SQLiteDatabase,
    UnsupportedSchemaVersion,
)


BASE_TIME = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def database(tmp_path: Path) -> SQLiteDatabase:
    db = SQLiteDatabase(tmp_path / "data" / "bash-trainer.sqlite3")
    db.initialize()
    return db


def new_record(
    *,
    status: AttemptStatus = AttemptStatus.STARTING,
    attempt_id=None,
    exercise_id: str = "BASH-0001",
    at: datetime = BASE_TIME,
) -> OperationalAttempt:
    return OperationalAttempt(
        attempt_id=attempt_id or uuid4(),
        exercise_id=exercise_id,
        status=status,
        created_at=at,
        updated_at=at,
        deadline_at=at + timedelta(minutes=30),
        container_id=None,
        outcome=None,
        was_started=status is not AttemptStatus.STARTING,
        statistics_applied=False,
        cleanup_pending=False,
    )


def start_attempt(repo: SQLiteAttemptRepository, exercise_id: str = "BASH-0001", at: datetime = BASE_TIME):
    record = new_record(exercise_id=exercise_id, at=at)
    repo.create(record)
    return repo.transition(record.attempt_id, AttemptStatus.STARTING, AttemptStatus.RUNNING, updated_at=at)


def test_database_creation_creates_parent_directory_and_initial_schema(tmp_path: Path) -> None:
    path = tmp_path / "created" / "nested" / "trainer.sqlite3"
    database = SQLiteDatabase(path)
    database.initialize()
    assert path.is_file()
    with database.connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == CURRENT_SCHEMA_VERSION
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"operational_attempts", "exercise_statistics"} <= tables


def test_reopen_and_repeated_initialize_preserve_data_and_do_not_repeat_migration(database: SQLiteDatabase) -> None:
    repo = SQLiteAttemptRepository(database)
    record = new_record()
    repo.create(record)
    database.initialize()
    reopened = SQLiteAttemptRepository(SQLiteDatabase(database.path))
    assert reopened.get(record.attempt_id) == record
    with reopened.database.connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 1
        assert connection.execute("SELECT count(*) FROM operational_attempts").fetchone()[0] == 1


def test_migration_rolls_back_partial_ddl_on_error(tmp_path: Path) -> None:
    path = tmp_path / "migration-failure.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE operational_attempts (conflict TEXT)")
    database = SQLiteDatabase(path)
    with pytest.raises(sqlite3.OperationalError):
        database.initialize()
    with database.connection() as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 0
        tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "exercise_statistics" not in tables


def test_newer_schema_version_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "future.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("PRAGMA user_version = 999")
    with pytest.raises(UnsupportedSchemaVersion, match="newer than supported"):
        SQLiteDatabase(path).initialize()


def test_foreign_keys_are_enabled_on_each_connection(database: SQLiteDatabase) -> None:
    with database.connection() as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1


@pytest.mark.parametrize(
    "status,outcome",
    [
        ("COMPLETED", "ABANDONED"),
        ("ABANDONED", "SUCCESS"),
        ("RUNNING", "ERROR"),
        ("ERROR", None),
    ],
)
def test_schema_rejects_incoherent_status_and_outcome(database: SQLiteDatabase, status: str, outcome: str | None) -> None:
    with database.transaction() as connection:
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO operational_attempts (
                    attempt_id, exercise_id, status, created_at, updated_at, outcome
                ) VALUES (?, ?, ?, ?, ?, ?)""",
                (str(uuid4()), "BASH-0001", status, BASE_TIME.isoformat(),
                 BASE_TIME.isoformat(), outcome),
            )
    with database.connection() as connection:
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_attempt_create_read_update_and_expected_state_guard(database: SQLiteDatabase) -> None:
    repo = SQLiteAttemptRepository(database)
    record = new_record()
    repo.create(record)
    assert repo.get(record.attempt_id) == record
    running = repo.transition(record.attempt_id, AttemptStatus.STARTING, AttemptStatus.RUNNING, updated_at=BASE_TIME)
    assert running.status is AttemptStatus.RUNNING and running.was_started
    with pytest.raises(AttemptStateConflict, match="expected EVALUATING"):
        repo.transition(record.attempt_id, AttemptStatus.EVALUATING, AttemptStatus.RUNNING, updated_at=BASE_TIME)
    with pytest.raises(ValueError, match="not allowed"):
        repo.transition(record.attempt_id, AttemptStatus.RUNNING, AttemptStatus.COMPLETED, updated_at=BASE_TIME)


def test_operational_fields_open_and_cleanup_queries(database: SQLiteDatabase) -> None:
    attempts = SQLiteAttemptRepository(database)
    uow = SQLiteAttemptUnitOfWork(database)
    record = start_attempt(attempts)
    updated = attempts.set_runtime_fields(
        record.attempt_id,
        AttemptStatus.RUNNING,
        container_id="container-abc",
        deadline_at=BASE_TIME + timedelta(minutes=30),
        updated_at=BASE_TIME,
    )
    assert updated.container_id == "container-abc"
    assert updated.deadline_at == BASE_TIME + timedelta(minutes=30)
    assert [item.attempt_id for item in attempts.find_open()] == [record.attempt_id]
    uow.finalize(record.attempt_id, AttemptStatus.RUNNING, AttemptOutcome.ABANDONED, finished_at=BASE_TIME)
    pending = attempts.find_cleanup_pending()
    assert [item.attempt_id for item in pending] == [record.attempt_id]
    with pytest.raises(AttemptStateConflict):
        attempts.delete_completed(record.attempt_id)
    attempts.mark_cleanup_completed(record.attempt_id)
    assert attempts.find_cleanup_pending() == ()
    attempts.delete_completed(record.attempt_id)
    assert attempts.get(record.attempt_id) is None
    with pytest.raises(AttemptNotFound):
        uow.finalize(record.attempt_id, AttemptStatus.RUNNING, AttemptOutcome.ABANDONED, finished_at=BASE_TIME)


def test_empty_statistics_and_unstarted_error_do_not_create_aggregate(database: SQLiteDatabase) -> None:
    stats = SQLiteExerciseStatisticsRepository(database)
    attempts = SQLiteAttemptRepository(database)
    uow = SQLiteAttemptUnitOfWork(database)
    assert stats.get("BASH-0099").total_attempts == 0
    record = new_record()
    attempts.create(record)
    finalized = uow.finalize(
        record.attempt_id, AttemptStatus.STARTING, AttemptOutcome.ERROR, finished_at=BASE_TIME
    )
    assert not finalized.was_started and finalized.statistics_applied
    assert stats.get("BASH-0001").total_attempts == 0
    assert stats.get_all() == ()


@pytest.mark.parametrize(
    "outcome,completions",
    [
        (AttemptOutcome.SUCCESS, 1),
        (AttemptOutcome.ABANDONED, 0),
        (AttemptOutcome.INTERRUPTED, 0),
        (AttemptOutcome.ERROR, 0),
    ],
)
def test_terminal_outcomes_increment_only_approved_aggregates(
    database: SQLiteDatabase, outcome: AttemptOutcome, completions: int
) -> None:
    attempts = SQLiteAttemptRepository(database)
    uow = SQLiteAttemptUnitOfWork(database)
    stats = SQLiteExerciseStatisticsRepository(database)
    record = start_attempt(attempts)
    finalized = uow.finalize(record.attempt_id, AttemptStatus.RUNNING, outcome, finished_at=BASE_TIME)
    assert finalized.outcome is outcome
    aggregate = stats.get("BASH-0001")
    assert aggregate.total_attempts == 1
    assert aggregate.total_completions == completions
    assert aggregate.first_attempt_at == aggregate.last_attempt_at == BASE_TIME
    assert aggregate.last_completed_at == (BASE_TIME if completions else None)


def test_repeated_finalize_does_not_double_count_and_cleanup_error_preserves_outcome(database: SQLiteDatabase) -> None:
    attempts = SQLiteAttemptRepository(database)
    uow = SQLiteAttemptUnitOfWork(database)
    stats = SQLiteExerciseStatisticsRepository(database)
    record = start_attempt(attempts)
    first = uow.finalize(record.attempt_id, AttemptStatus.RUNNING, AttemptOutcome.SUCCESS, finished_at=BASE_TIME)
    retry = uow.finalize(record.attempt_id, AttemptStatus.RUNNING, AttemptOutcome.SUCCESS, finished_at=BASE_TIME)
    assert first == retry
    assert retry.cleanup_pending and retry.statistics_applied
    aggregate = stats.get("BASH-0001")
    assert aggregate.total_attempts == aggregate.total_completions == 1
    with pytest.raises(AttemptStateConflict, match="another outcome"):
        uow.finalize(record.attempt_id, AttemptStatus.RUNNING, AttemptOutcome.ABANDONED, finished_at=BASE_TIME)


def test_aggregate_dates_and_counts_for_multiple_attempts(database: SQLiteDatabase) -> None:
    attempts = SQLiteAttemptRepository(database)
    uow = SQLiteAttemptUnitOfWork(database)
    stats = SQLiteExerciseStatisticsRepository(database)
    later = BASE_TIME + timedelta(days=2)
    earlier = BASE_TIME - timedelta(days=1)
    first = start_attempt(attempts, at=later)
    uow.finalize(first.attempt_id, AttemptStatus.RUNNING, AttemptOutcome.ABANDONED, finished_at=later)
    second = start_attempt(attempts, at=earlier)
    uow.finalize(second.attempt_id, AttemptStatus.RUNNING, AttemptOutcome.SUCCESS, finished_at=earlier)
    aggregate = stats.get("BASH-0001")
    assert aggregate.total_attempts == 2
    assert aggregate.total_completions == 1
    assert aggregate.first_attempt_at == earlier
    assert aggregate.last_attempt_at == later
    assert aggregate.last_completed_at == earlier
    assert [item.exercise_id for item in stats.get_all()] == ["BASH-0001"]


def test_attempt_dates_use_creation_time_and_completion_date_uses_terminal_time(database: SQLiteDatabase) -> None:
    attempts = SQLiteAttemptRepository(database)
    uow = SQLiteAttemptUnitOfWork(database)
    stats = SQLiteExerciseStatisticsRepository(database)
    started_at = BASE_TIME
    completed_at = BASE_TIME + timedelta(minutes=4)
    record = start_attempt(attempts, at=started_at)
    uow.finalize(
        record.attempt_id,
        AttemptStatus.RUNNING,
        AttemptOutcome.SUCCESS,
        finished_at=completed_at,
    )
    aggregate = stats.get("BASH-0001")
    assert aggregate.first_attempt_at == started_at
    assert aggregate.last_attempt_at == started_at
    assert aggregate.last_completed_at == completed_at


def test_finalize_rolls_back_outcome_aggregate_and_marker_together(database: SQLiteDatabase) -> None:
    attempts = SQLiteAttemptRepository(database)
    uow = SQLiteAttemptUnitOfWork(database)
    stats = SQLiteExerciseStatisticsRepository(database)
    record = start_attempt(attempts)
    with database.transaction() as connection:
        connection.execute(
            """CREATE TRIGGER reject_statistics_marker
               BEFORE UPDATE OF statistics_applied ON operational_attempts
               BEGIN SELECT RAISE(ABORT, 'triggered failure'); END"""
        )
    with pytest.raises(sqlite3.IntegrityError, match="triggered failure"):
        uow.finalize(record.attempt_id, AttemptStatus.RUNNING, AttemptOutcome.SUCCESS, finished_at=BASE_TIME)
    unchanged = attempts.get(record.attempt_id)
    assert unchanged is not None
    assert unchanged.status is AttemptStatus.RUNNING
    assert unchanged.outcome is None
    assert not unchanged.statistics_applied
    assert stats.get("BASH-0001").total_attempts == 0


def test_schema_has_no_submission_response_or_transcript_storage(database: SQLiteDatabase) -> None:
    with database.connection() as connection:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        columns = {row[1] for row in connection.execute("PRAGMA table_info(operational_attempts)")}
    assert "submissions" not in tables
    assert not any("transcript" in column or "response" in column for column in columns)
    assert not any("submission" in column or "command" in column for column in columns)
