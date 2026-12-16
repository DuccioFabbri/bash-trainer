"""Best-effort startup cleanup; no terminal session is resumed."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Callable
from bash_trainer.application.ports import AttemptRepository, AttemptUnitOfWork, ContainerRef, OwnedContainerCleanupPort
from bash_trainer.domain.attempts import AttemptOutcome

logger = logging.getLogger(__name__)


class StartupRecovery:
    def __init__(
        self,
        repository: AttemptRepository,
        unit_of_work: AttemptUnitOfWork,
        docker_cleanup: OwnedContainerCleanupPort,
        *,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.repository = repository
        self.unit_of_work = unit_of_work
        self.docker_cleanup = docker_cleanup
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def recover(self) -> None:
        try:
            for attempt in self.repository.find_open():
                try:
                    self.unit_of_work.finalize(
                        attempt.attempt_id, attempt.status, AttemptOutcome.INTERRUPTED,
                        finished_at=self._clock(),
                    )
                except Exception:
                    logger.exception("Could not mark incomplete attempt %s interrupted", attempt.attempt_id)
        except Exception:
            logger.exception("Could not list incomplete attempts during startup recovery")

        removed_ids: set[str] = set()
        try:
            removed_ids.update(self.docker_cleanup.remove_owned_containers())
        except Exception:
            logger.exception("Could not remove stale Bash Trainer containers during startup recovery")

        try:
            for attempt in self.repository.find_cleanup_pending():
                try:
                    confirmed = attempt.container_id in removed_ids if attempt.container_id else False
                    if not confirmed and attempt.container_id:
                        confirmed = self.docker_cleanup.remove_owned_container(
                            ContainerRef(attempt.attempt_id, attempt.container_id)
                        )
                    if confirmed:
                        self.repository.mark_cleanup_completed(attempt.attempt_id)
                        self.repository.delete_completed(attempt.attempt_id)
                    elif attempt.container_id:
                        logger.error(
                            "Docker did not confirm removal of pending Bash Trainer container %s for attempt %s",
                            attempt.container_id, attempt.attempt_id,
                        )
                except Exception:
                    logger.exception("Could not complete recovered cleanup record %s", attempt.attempt_id)
        except Exception:
            logger.exception("Could not list cleanup-pending attempts during startup recovery")


def recover_on_startup(
    repository: AttemptRepository,
    unit_of_work: AttemptUnitOfWork,
    docker_cleanup: OwnedContainerCleanupPort,
) -> None:
    """Convenient application-initialization hook."""
    StartupRecovery(repository, unit_of_work, docker_cleanup).recover()


def initialize_attempt_service(recovery: StartupRecovery, service_factory: Callable[[], object]):
    """Run best-effort recovery before constructing a service that accepts attempts."""
    try:
        recovery.recover()
    except Exception:
        # Recovery is intentionally non-blocking, including custom recovery adapters.
        logger.exception("Startup recovery failed; continuing application initialization")
    return service_factory()


def create_attempt_service(
    repository: AttemptRepository,
    unit_of_work: AttemptUnitOfWork,
    docker: OwnedContainerCleanupPort,
    evaluator,
    policy=None,
    feedback=None,
    *,
    clock: Callable[[], datetime] | None = None,
    supervisor_interval: float = 1.0,
    start_supervisor: bool = True,
):
    """Concrete Phase 6 initializer: recover before accepting new attempts."""
    from bash_trainer.application.services.attempts import AttemptService

    return initialize_attempt_service(
        StartupRecovery(repository, unit_of_work, docker, clock=clock),
        lambda: AttemptService(
            repository, unit_of_work, docker, evaluator, policy, feedback,
            clock=clock, supervisor_interval=supervisor_interval,
            start_supervisor=start_supervisor,
        ),
    )
