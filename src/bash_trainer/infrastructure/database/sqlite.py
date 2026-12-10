"""SQLite connection management and versioned, transactional migrations."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


CURRENT_SCHEMA_VERSION = 1
CONNECTION_TIMEOUT_SECONDS = 5.0

_MIGRATIONS: dict[int, tuple[str, ...]] = {
    1: (
        """CREATE TABLE exercise_statistics (
            exercise_id TEXT PRIMARY KEY NOT NULL,
            total_attempts INTEGER NOT NULL DEFAULT 0 CHECK(total_attempts >= 0),
            first_attempt_at TEXT,
            last_attempt_at TEXT,
            total_completions INTEGER NOT NULL DEFAULT 0 CHECK(total_completions >= 0),
            last_completed_at TEXT,
            CHECK(total_completions <= total_attempts)
        )""",
        """CREATE TABLE operational_attempts (
            attempt_id TEXT PRIMARY KEY NOT NULL,
            exercise_id TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN (
                'STARTING', 'RUNNING', 'EVALUATING', 'COMPLETED',
                'ABANDONED', 'INTERRUPTED', 'ERROR'
            )),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            deadline_at TEXT,
            container_id TEXT,
            outcome TEXT CHECK(outcome IS NULL OR outcome IN (
                'SUCCESS', 'ABANDONED', 'INTERRUPTED', 'ERROR'
            )),
            was_started INTEGER NOT NULL DEFAULT 0 CHECK(was_started IN (0, 1)),
            statistics_applied INTEGER NOT NULL DEFAULT 0 CHECK(statistics_applied IN (0, 1)),
            cleanup_pending INTEGER NOT NULL DEFAULT 0 CHECK(cleanup_pending IN (0, 1)),
            CHECK(
                (status IN ('STARTING', 'RUNNING', 'EVALUATING') AND outcome IS NULL)
                OR (status = 'COMPLETED' AND outcome IS NOT NULL AND outcome = 'SUCCESS')
                OR (status = 'ABANDONED' AND outcome IS NOT NULL AND outcome = 'ABANDONED')
                OR (status = 'INTERRUPTED' AND outcome IS NOT NULL AND outcome = 'INTERRUPTED')
                OR (status = 'ERROR' AND outcome IS NOT NULL AND outcome = 'ERROR')
            )
        )""",
        "CREATE INDEX idx_operational_attempts_status ON operational_attempts(status)",
        "CREATE INDEX idx_operational_attempts_cleanup ON operational_attempts(cleanup_pending)",
    ),
}


class UnsupportedSchemaVersion(RuntimeError):
    """Database schema is newer than this application supports."""


class SQLiteDatabase:
    def __init__(self, path: Path, timeout: float = CONNECTION_TIMEOUT_SECONDS) -> None:
        if timeout <= 0:
            raise ValueError("SQLite timeout must be positive.")
        self.path = Path(path)
        self.timeout = timeout

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(
            self.path,
            timeout=self.timeout,
            isolation_level=None,
        )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute(f"PRAGMA busy_timeout = {int(self.timeout * 1000)}")
        return connection

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            yield connection
        finally:
            connection.close()

    def initialize(self) -> None:
        with self.connection() as connection:
            version = int(connection.execute("PRAGMA user_version").fetchone()[0])
            if version > CURRENT_SCHEMA_VERSION:
                raise UnsupportedSchemaVersion(
                    f"Database schema version {version} is newer than supported version "
                    f"{CURRENT_SCHEMA_VERSION}."
                )
            if version < 0:
                raise UnsupportedSchemaVersion(f"Invalid database schema version {version}.")
            for next_version in range(version + 1, CURRENT_SCHEMA_VERSION + 1):
                self._apply_migration(connection, next_version)

    @staticmethod
    def _apply_migration(connection: sqlite3.Connection, version: int) -> None:
        statements = _MIGRATIONS.get(version)
        if statements is None:
            raise UnsupportedSchemaVersion(f"No migration is available for schema version {version}.")
        connection.execute("BEGIN IMMEDIATE")
        try:
            for statement in statements:
                connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {version}")
            connection.commit()
        except Exception:
            connection.rollback()
            raise

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            connection.execute("BEGIN IMMEDIATE")
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()
