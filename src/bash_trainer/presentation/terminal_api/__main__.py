"""Run the local API with ``python -m bash_trainer.presentation.terminal_api``."""

from pathlib import Path

import uvicorn

from bash_trainer.application.services.catalog import ExerciseCatalog
from bash_trainer.application.services.evaluator import ExerciseEvaluator
from bash_trainer.application.services.recovery import create_attempt_service
from bash_trainer.config import Settings
from bash_trainer.infrastructure.database.repositories import SQLiteAttemptRepository, SQLiteAttemptUnitOfWork
from bash_trainer.infrastructure.database.sqlite import SQLiteDatabase
from bash_trainer.infrastructure.docker.session_manager import DockerSessionManager
from bash_trainer.infrastructure.exercises.yaml_repository import YamlExerciseSource
from bash_trainer.presentation.terminal_api.app import create_app


def main() -> None:
    settings = Settings.for_project(Path.cwd())
    database = SQLiteDatabase(settings.database_path)
    database.initialize()
    repository = SQLiteAttemptRepository(database)
    unit_of_work = SQLiteAttemptUnitOfWork(database)
    docker = DockerSessionManager()
    attempts = create_attempt_service(repository, unit_of_work, docker, ExerciseEvaluator(), settings.container_policy)
    catalog = ExerciseCatalog(settings, YamlExerciseSource)
    app = create_app(attempts, catalog, settings, attempt_repository=repository)
    # WebSocket tokens are carried in the query string for browser compatibility.
    # Keep handshake URLs out of the default access log.
    uvicorn.run(app, host=settings.api_host, port=settings.api_port, workers=1, access_log=False)


if __name__ == "__main__":
    main()
