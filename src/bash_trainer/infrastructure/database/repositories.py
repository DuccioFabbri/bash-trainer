"""SQLite implementations of operational and aggregate repositories."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from uuid import UUID

from bash_trainer.domain.attempts import (
    AttemptOutcome,
    AttemptStatus,
    OperationalAttempt,
)
from bash_trainer.domain.statistics import ExerciseStatistics
from bash_trainer.infrastructure.database.sqlite import SQLiteDatabase


_OPEN_STATUSES = (
    AttemptStatus.STARTING.value,
    AttemptStatus.RUNNING.value,
    AttemptStatus.EVALUATING.value,
)
_TERMINAL_STATUS = {
    AttemptOutcome.SUCCESS: AttemptStatus.COMPLETED,
    AttemptOutcome.ABANDONED: AttemptStatus.ABANDONED,
    AttemptOutcome.INTERRUPTED: AttemptStatus.INTERRUPTED,
    AttemptOutcome.ERROR: AttemptStatus.ERROR,
}
_ALLOWED_TRANSITIONS = {
    AttemptStatus.STARTING: {AttemptStatus.RUNNING},
    AttemptStatus.RUNNING: {AttemptStatus.EVALUATING},
    AttemptStatus.EVALUATING: {AttemptStatus.RUNNING},
}


class AttemptNotFound(LookupError):
    pass


class AttemptStateConflict(RuntimeError):
    pass


class AttemptRepositoryError(RuntimeError):
    pass


class SQLiteAttemptRepository:
    def __init__(self, database: SQLiteDatabase) -> None:
        self.database = database

    def create(self, attempt: OperationalAttempt) -> None:
        if (
            attempt.status is not AttemptStatus.STARTING
            or attempt.outcome is not None
            or attempt.was_started
            or attempt.statistics_applied
            or attempt.cleanup_pending
        ):
            raise ValueError("An operational attempt must be created in its initial STARTING state.")
        with self.database.transaction() as connection:
            connection.execute(
                """INSERT INTO operational_attempts (
                    attempt_id, exercise_id, status, created_at, updated_at,
                    deadline_at, container_id, outcome, was_started,
                    statistics_applied, cleanup_pending
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    str(attempt.attempt_id),
                    attempt.exercise_id,
                    attempt.status.value,
                    _timestamp(attempt.created_at),
                    _timestamp(attempt.updated_at),
                    _timestamp(attempt.deadline_at),
                    attempt.container_id,
                    attempt.outcome.value if attempt.outcome else None,
                    int(attempt.was_started),
                    int(attempt.statistics_applied),
                    int(attempt.cleanup_pending),
                ),
            )

    def get(self, attempt_id: UUID | str) -> OperationalAttempt | None:
        with self.database.connection() as connection:
            row = connection.execute(
                "SELECT * FROM operational_attempts WHERE attempt_id = ?",
                (str(attempt_id),),
            ).fetchone()
        return _attempt_from_row(row) if row is not None else None

    def transition(
        self,
        attempt_id: UUID | str,
        expected_status: AttemptStatus,
        new_status: AttemptStatus,
        *,
        updated_at: datetime,
    ) -> OperationalAttempt:
        if new_status not in _ALLOWED_TRANSITIONS.get(expected_status, set()):
            raise ValueError(f"Transition {expected_status.value} -> {new_status.value} is not allowed.")
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """UPDATE operational_attempts
                   SET status = ?, updated_at = ?,
                       was_started = CASE WHEN ? = 'RUNNING' THEN 1 ELSE was_started END
                   WHERE attempt_id = ? AND status = ? AND outcome IS NULL""",
                (new_status.value, _timestamp(updated_at), new_status.value,
                 str(attempt_id), expected_status.value),
            )
            if cursor.rowcount != 1:
                _raise_transition_conflict(connection, attempt_id, expected_status)
            row = connection.execute(
                "SELECT * FROM operational_attempts WHERE attempt_id = ?", (str(attempt_id),)
            ).fetchone()
        return _attempt_from_row(row)

    def set_runtime_fields(
        self,
        attempt_id: UUID | str,
        expected_status: AttemptStatus,
        *,
        container_id: str | None,
        deadline_at: datetime | None,
        updated_at: datetime,
    ) -> OperationalAttempt:
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """UPDATE operational_attempts
                   SET container_id = ?, deadline_at = ?, updated_at = ?
                   WHERE attempt_id = ? AND status = ? AND outcome IS NULL""",
                (container_id, _timestamp(deadline_at), _timestamp(updated_at),
                 str(attempt_id), expected_status.value),
            )
            if cursor.rowcount != 1:
                _raise_transition_conflict(connection, attempt_id, expected_status)
            row = connection.execute(
                "SELECT * FROM operational_attempts WHERE attempt_id = ?", (str(attempt_id),)
            ).fetchone()
        return _attempt_from_row(row)

    def mark_cleanup_pending(self, attempt_id: UUID | str) -> OperationalAttempt:
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """UPDATE operational_attempts SET cleanup_pending = 1
                   WHERE attempt_id = ? AND outcome IS NOT NULL AND statistics_applied = 1""",
                (str(attempt_id),),
            )
            if cursor.rowcount != 1:
                _raise_transition_conflict(connection, attempt_id, None)
            row = connection.execute(
                "SELECT * FROM operational_attempts WHERE attempt_id = ?", (str(attempt_id),)
            ).fetchone()
        return _attempt_from_row(row)

    def mark_cleanup_completed(self, attempt_id: UUID | str) -> OperationalAttempt:
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """UPDATE operational_attempts SET cleanup_pending = 0
                   WHERE attempt_id = ? AND outcome IS NOT NULL AND statistics_applied = 1""",
                (str(attempt_id),),
            )
            if cursor.rowcount != 1:
                _raise_transition_conflict(connection, attempt_id, None)
            row = connection.execute(
                "SELECT * FROM operational_attempts WHERE attempt_id = ?", (str(attempt_id),)
            ).fetchone()
        return _attempt_from_row(row)

    def delete_completed(self, attempt_id: UUID | str) -> None:
        with self.database.transaction() as connection:
            cursor = connection.execute(
                """DELETE FROM operational_attempts
                   WHERE attempt_id = ? AND outcome IS NOT NULL
                     AND statistics_applied = 1 AND cleanup_pending = 0""",
                (str(attempt_id),),
            )
            if cursor.rowcount != 1:
                _raise_transition_conflict(connection, attempt_id, None)

    def find_open(self) -> tuple[OperationalAttempt, ...]:
        with self.database.connection() as connection:
            rows = connection.execute(
                """SELECT * FROM operational_attempts
                   WHERE status IN (?, ?, ?) AND outcome IS NULL ORDER BY created_at, attempt_id""",
                _OPEN_STATUSES,
            ).fetchall()
        return tuple(_attempt_from_row(row) for row in rows)

    def find_cleanup_pending(self) -> tuple[OperationalAttempt, ...]:
        with self.database.connection() as connection:
            rows = connection.execute(
                """SELECT * FROM operational_attempts WHERE cleanup_pending = 1
                   ORDER BY updated_at, attempt_id"""
            ).fetchall()
        return tuple(_attempt_from_row(row) for row in rows)


class SQLiteExerciseStatisticsRepository:
    def __init__(self, database: SQLiteDatabase) -> None:
        self.database = database

    def get(self, exercise_id: str) -> ExerciseStatistics:
        with self.database.connection() as connection:
            row = connection.execute(
                "SELECT * FROM exercise_statistics WHERE exercise_id = ?", (exercise_id,)
            ).fetchone()
        return _statistics_from_row(row, exercise_id) if row is not None else ExerciseStatistics(exercise_id)

    def get_all(self) -> tuple[ExerciseStatistics, ...]:
        with self.database.connection() as connection:
            rows = connection.execute(
                "SELECT * FROM exercise_statistics ORDER BY exercise_id"
            ).fetchall()
        return tuple(_statistics_from_row(row, row["exercise_id"]) for row in rows)


class SQLiteAttemptUnitOfWork:
    """Atomically records terminal outcome and its once-only aggregate update."""

    def __init__(self, database: SQLiteDatabase) -> None:
        self.database = database

    def finalize(
        self,
        attempt_id: UUID | str,
        expected_status: AttemptStatus,
        outcome: AttemptOutcome,
        *,
        finished_at: datetime,
    ) -> OperationalAttempt:
        terminal_status = _TERMINAL_STATUS[outcome]
        with self.database.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM operational_attempts WHERE attempt_id = ?", (str(attempt_id),)
            ).fetchone()
            if row is None:
                raise AttemptNotFound(f"Attempt {attempt_id} does not exist.")
            if row["statistics_applied"]:
                if row["outcome"] == outcome.value:
                    return _attempt_from_row(row)
                raise AttemptStateConflict("The attempt was already finalized with another outcome.")
            if row["status"] != expected_status.value:
                raise AttemptStateConflict(
                    f"Expected status {expected_status.value}, found {row['status']}."
                )
            if expected_status not in {
                AttemptStatus.STARTING,
                AttemptStatus.RUNNING,
                AttemptStatus.EVALUATING,
            }:
                raise AttemptStateConflict(f"Cannot finalize from {expected_status.value}.")

            updated = _timestamp(finished_at)
            cursor = connection.execute(
                """UPDATE operational_attempts
                   SET status = ?, outcome = ?, updated_at = ?, cleanup_pending = 1
                   WHERE attempt_id = ? AND status = ? AND statistics_applied = 0""",
                (terminal_status.value, outcome.value, updated,
                 str(attempt_id), expected_status.value),
            )
            if cursor.rowcount != 1:
                raise AttemptStateConflict("Attempt changed during finalization.")

            if outcome is AttemptOutcome.SUCCESS and not row["was_started"]:
                raise AttemptStateConflict("An attempt must reach RUNNING before it can succeed.")
            if row["was_started"]:
                _increment_statistics(
                    connection,
                    row["exercise_id"],
                    row["created_at"],
                    updated,
                    outcome is AttemptOutcome.SUCCESS,
                )

            connection.execute(
                "UPDATE operational_attempts SET statistics_applied = 1 WHERE attempt_id = ?",
                (str(attempt_id),),
            )
            finalized = connection.execute(
                "SELECT * FROM operational_attempts WHERE attempt_id = ?", (str(attempt_id),)
            ).fetchone()
        return _attempt_from_row(finalized)


def _increment_statistics(
    connection: sqlite3.Connection,
    exercise_id: str,
    attempted_at: str,
    completed_at: str,
    completed: bool,
) -> None:
    completed_increment = int(completed)
    last_completed = completed_at if completed else None
    connection.execute(
        """INSERT INTO exercise_statistics (
               exercise_id, total_attempts, first_attempt_at, last_attempt_at,
               total_completions, last_completed_at
        ) VALUES (?, 1, ?, ?, ?, ?)
           ON CONFLICT(exercise_id) DO UPDATE SET
               total_attempts = exercise_statistics.total_attempts + 1,
               first_attempt_at = CASE
                   WHEN exercise_statistics.first_attempt_at IS NULL THEN excluded.first_attempt_at
                   ELSE MIN(exercise_statistics.first_attempt_at, excluded.first_attempt_at)
               END,
               last_attempt_at = CASE
                   WHEN exercise_statistics.last_attempt_at IS NULL THEN excluded.last_attempt_at
                   ELSE MAX(exercise_statistics.last_attempt_at, excluded.last_attempt_at)
               END,
               total_completions = exercise_statistics.total_completions + excluded.total_completions,
               last_completed_at = CASE
                   WHEN excluded.last_completed_at IS NULL THEN exercise_statistics.last_completed_at
                   WHEN exercise_statistics.last_completed_at IS NULL THEN excluded.last_completed_at
                   ELSE MAX(exercise_statistics.last_completed_at, excluded.last_completed_at)
               END""",
        (exercise_id, attempted_at, attempted_at, completed_increment, last_completed),
    )


def _attempt_from_row(row: sqlite3.Row) -> OperationalAttempt:
    return OperationalAttempt(
        attempt_id=UUID(row["attempt_id"]),
        exercise_id=row["exercise_id"],
        status=AttemptStatus(row["status"]),
        created_at=_datetime(row["created_at"]),
        updated_at=_datetime(row["updated_at"]),
        deadline_at=_datetime(row["deadline_at"]) if row["deadline_at"] else None,
        container_id=row["container_id"],
        outcome=AttemptOutcome(row["outcome"]) if row["outcome"] else None,
        was_started=bool(row["was_started"]),
        statistics_applied=bool(row["statistics_applied"]),
        cleanup_pending=bool(row["cleanup_pending"]),
    )


def _statistics_from_row(row: sqlite3.Row, exercise_id: str) -> ExerciseStatistics:
    return ExerciseStatistics(
        exercise_id=exercise_id,
        total_attempts=row["total_attempts"],
        first_attempt_at=_datetime(row["first_attempt_at"]) if row["first_attempt_at"] else None,
        last_attempt_at=_datetime(row["last_attempt_at"]) if row["last_attempt_at"] else None,
        total_completions=row["total_completions"],
        last_completed_at=_datetime(row["last_completed_at"]) if row["last_completed_at"] else None,
    )


def _timestamp(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        raise ValueError("SQLite timestamps must be timezone-aware.")
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed


def _raise_transition_conflict(
    connection: sqlite3.Connection,
    attempt_id: UUID | str,
    expected_status: AttemptStatus | None,
) -> None:
    row = connection.execute(
        "SELECT status FROM operational_attempts WHERE attempt_id = ?", (str(attempt_id),)
    ).fetchone()
    if row is None:
        raise AttemptNotFound(f"Attempt {attempt_id} does not exist.")
    expected = expected_status.value if expected_status else "a terminal cleanup state"
    raise AttemptStateConflict(f"Attempt {attempt_id} is {row['status']}; expected {expected}.")
