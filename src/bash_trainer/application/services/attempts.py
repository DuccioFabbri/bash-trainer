"""Application coordinator for an exercise attempt and its Docker session."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable
from uuid import UUID, uuid4

from bash_trainer.application.ports import (
    AttemptRepository, AttemptUnitOfWork, ContainerRef, DockerSessionPort, TerminalSession,
)
from bash_trainer.application.services.evaluator import ExerciseEvaluator
from bash_trainer.application.services.feedback import EvaluationFeedback, FeedbackEngine
from bash_trainer.config import ContainerPolicy
from bash_trainer.domain.attempts import AttemptOutcome, AttemptStatus, OperationalAttempt
from bash_trainer.domain.evaluation import EvaluationResult, SubmissionOutcome
from bash_trainer.domain.exercises import ExerciseDefinition

logger = logging.getLogger(__name__)


class AttemptServiceError(RuntimeError):
    """The requested attempt operation could not be completed."""


@dataclass(frozen=True, slots=True)
class StartedAttempt:
    attempt_id: UUID
    exercise: ExerciseDefinition
    terminal: TerminalSession
    started_at: datetime
    deadline_at: datetime


@dataclass(frozen=True, slots=True)
class SubmissionResponse:
    result: EvaluationResult
    feedback: EvaluationFeedback
    cleanup_error: str | None = None


class AttemptService:
    """Coordinates persistence, evaluation, timeout, and Docker cleanup.

    Evaluation holds the service lock; if it overlaps expiry, the operation that
    acquired the lock first completes before the other lifecycle operation.
    """

    def __init__(
        self,
        repository: AttemptRepository,
        unit_of_work: AttemptUnitOfWork,
        docker: DockerSessionPort,
        evaluator: ExerciseEvaluator,
        policy: ContainerPolicy | None = None,
        feedback: FeedbackEngine | None = None,
        *,
        clock: Callable[[], datetime] | None = None,
        supervisor_interval: float = 1.0,
        start_supervisor: bool = True,
    ) -> None:
        self.repository = repository
        self.unit_of_work = unit_of_work
        self.docker = docker
        self.evaluator = evaluator
        self.policy = policy or ContainerPolicy()
        self.feedback = feedback or FeedbackEngine()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._lock = threading.RLock()
        self._active: dict[UUID, tuple[OperationalAttempt, ExerciseDefinition, ContainerRef, TerminalSession]] = {}
        self._closing = False
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        if start_supervisor:
            self._thread = threading.Thread(
                target=self._supervise, args=(max(0.01, supervisor_interval),),
                name="bash-trainer-timeout", daemon=True,
            )
            self._thread.start()

    def start(self, exercise: ExerciseDefinition) -> StartedAttempt:
        with self._lock:
            if self._closing:
                raise AttemptServiceError("Attempt service is shutting down.")
            now = self._now()
            attempt_id = uuid4()
            record = OperationalAttempt(
                attempt_id, exercise.ref.exercise_id, AttemptStatus.STARTING,
                now, now, None, None, None, False, False, False,
            )
            try:
                self.repository.create(record)
                ref = self.docker.create(attempt_id, self.policy)
                self.docker.apply_setup(ref, exercise.setup)
                terminal = self.docker.open_shell(ref)
                ready_at = self._now()
                deadline = ready_at + timedelta(seconds=self.policy.timeout_seconds)
                self.repository.set_runtime_fields(
                    attempt_id, AttemptStatus.STARTING, container_id=ref.container_id,
                    deadline_at=deadline, updated_at=ready_at,
                )
                running = self.repository.transition(
                    attempt_id, AttemptStatus.STARTING, AttemptStatus.RUNNING, updated_at=ready_at,
                )
            except Exception as exc:
                logger.exception("Attempt startup failed for %s", attempt_id)
                cleanup_errors: list[str] = []
                if 'terminal' in locals():
                    try:
                        terminal.close()
                    except Exception:
                        logger.exception("Could not close terminal for failed startup %s", attempt_id)
                        cleanup_errors.append("could not close terminal")
                if 'ref' in locals():
                    try:
                        cleanup_result = self.docker.close_and_remove(ref)
                        if not cleanup_result.removed:
                            logger.error("Docker did not confirm removal of failed startup container for %s", attempt_id)
                            cleanup_errors.append("container removal was not confirmed")
                    except Exception as cleanup_exc:
                        logger.exception("Could not remove failed startup container %s", attempt_id)
                        cleanup_errors.append(f"container cleanup failed: {cleanup_exc}")
                try:
                    current = self.repository.get(attempt_id)
                    if current and current.outcome is None:
                        self.unit_of_work.finalize(
                            attempt_id, current.status, AttemptOutcome.ERROR, finished_at=self._now(),
                        )
                except Exception:
                    logger.exception("Could not finalize failed startup %s", attempt_id)
                message = "Could not start the exercise attempt."
                if cleanup_errors:
                    message += " Cleanup also failed: " + "; ".join(cleanup_errors) + "."
                raise AttemptServiceError(message) from exc
            self._active[attempt_id] = (running, exercise, ref, terminal)
            return StartedAttempt(attempt_id, exercise, terminal, ready_at, deadline)

    def submit(self, attempt_id: UUID, *, answer: object = None) -> SubmissionResponse:
        with self._lock:
            item = self._require_active(attempt_id)
            record, exercise, ref, terminal = item
            if self._now() >= (record.deadline_at or self._now()):
                self._finalize(attempt_id, AttemptOutcome.ABANDONED, record.status)
                raise AttemptServiceError("The attempt has expired.")
            try:
                evaluating = self.repository.transition(
                    attempt_id, AttemptStatus.RUNNING, AttemptStatus.EVALUATING, updated_at=self._now(),
                )
            except Exception as exc:
                logger.exception("Could not begin evaluation for %s", attempt_id)
                raise AttemptServiceError("Could not update the attempt state.") from exc
            self._active[attempt_id] = (evaluating, exercise, ref, terminal)
            try:
                observation = self.docker.inspect_workspace(ref) if exercise.evaluation.mode == "automatic" else None
                result = self.evaluator.evaluate(exercise, answer=answer, observation=observation)
            except Exception as exc:
                logger.exception("Technical error evaluating attempt %s", attempt_id)
                self._finalize(attempt_id, AttemptOutcome.ERROR, AttemptStatus.EVALUATING)
                raise AttemptServiceError("Exercise evaluation failed for technical reasons.") from exc
            if result.outcome is SubmissionOutcome.FAILED:
                try:
                    running = self.repository.transition(
                        attempt_id, AttemptStatus.EVALUATING, AttemptStatus.RUNNING, updated_at=self._now(),
                    )
                except Exception as exc:
                    logger.exception("Could not save failed submission state for %s", attempt_id)
                    self._finalize(attempt_id, AttemptOutcome.ERROR, AttemptStatus.EVALUATING)
                    raise AttemptServiceError("Could not save the submission result.") from exc
                self._active[attempt_id] = (running, exercise, ref, terminal)
            else:
                cleanup_error = self._finalize(
                    attempt_id, AttemptOutcome.SUCCESS, AttemptStatus.EVALUATING,
                    report_cleanup_error=False,
                )
                return SubmissionResponse(
                    result, self.feedback.for_result(exercise, result), cleanup_error,
                )
            return SubmissionResponse(result, self.feedback.for_result(exercise, result))

    def show_solution(self, attempt_id: UUID) -> str:
        with self._lock:
            item = self._require_active(attempt_id)
            return item[1].feedback.suggested_solution

    def abandon(self, attempt_id: UUID) -> None:
        with self._lock:
            record = self._require_active(attempt_id)[0]
            self._finalize(attempt_id, AttemptOutcome.ABANDONED, record.status)

    def handle_technical_error(self, attempt_id: UUID) -> None:
        with self._lock:
            record = self._require_active(attempt_id)[0]
            self._finalize(attempt_id, AttemptOutcome.ERROR, record.status)

    def shutdown(self) -> None:
        with self._lock:
            self._closing = True
        self._stop.set()
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=5)
        with self._lock:
            for attempt_id in tuple(self._active):
                try:
                    record = self._active[attempt_id][0]
                    self._finalize(attempt_id, AttemptOutcome.ABANDONED, record.status)
                except Exception:
                    logger.exception("Shutdown could not finalize attempt %s", attempt_id)

    def _supervise(self, interval: float) -> None:
        while not self._stop.wait(interval):
            with self._lock:
                now = self._now()
                for attempt_id, item in tuple(self._active.items()):
                    deadline = item[0].deadline_at
                    if deadline is not None and now >= deadline:
                        try:
                            self._finalize(attempt_id, AttemptOutcome.ABANDONED, item[0].status)
                        except Exception:
                            logger.exception("Timeout finalization failed for %s", attempt_id)

    def _finalize(
        self, attempt_id: UUID, outcome: AttemptOutcome, expected: AttemptStatus,
        *, report_cleanup_error: bool = True,
    ) -> str | None:
        item = self._active.get(attempt_id)
        try:
            finalized = self.unit_of_work.finalize(
                attempt_id, expected, outcome, finished_at=self._now(),
            )
        except Exception as exc:
            logger.exception("Could not persist final outcome for %s", attempt_id)
            if outcome in {AttemptOutcome.SUCCESS, AttemptOutcome.ABANDONED, AttemptOutcome.ERROR}:
                self._active.pop(attempt_id, None)
                if item:
                    self._close_terminal(item[3], attempt_id)
                    self._cleanup(item[2])
            raise AttemptServiceError("Could not save the attempt outcome.") from exc
        self._active.pop(attempt_id, None)
        terminal_closed = True
        if item:
            terminal_closed = self._close_terminal(item[3], attempt_id)
            _, cleanup_error = self._cleanup(item[2])
        elif finalized.container_id:
            _, cleanup_error = self._cleanup(ContainerRef(attempt_id, finalized.container_id))
        else:
            cleanup_error = None
        errors = [e for e in ("Could not close the terminal." if not terminal_closed else None, cleanup_error) if e]
        message = "; ".join(errors) or None
        if message and report_cleanup_error:
            raise AttemptServiceError(f"Attempt outcome was saved, but cleanup failed: {message}")
        return message

    def _close_terminal(self, terminal: TerminalSession, attempt_id: UUID) -> bool:
        try:
            terminal.close()
            return True
        except Exception:
            logger.exception("Could not close terminal for finalized attempt %s", attempt_id)
            return False

    def _cleanup(self, ref: ContainerRef) -> tuple[bool, str | None]:
        try:
            result = self.docker.close_and_remove(ref)
            if not result.removed:
                raise RuntimeError("Docker did not confirm container removal or absence.")
        except Exception as exc:
            logger.exception("Container cleanup failed for attempt %s", ref.attempt_id)
            try:
                self.repository.mark_cleanup_pending(ref.attempt_id)
            except Exception:
                logger.exception("Could not record pending cleanup for %s", ref.attempt_id)
                return False, "Could not save cleanup status after container removal failed."
            return False, "Container removal was not confirmed."
        try:
            self.repository.mark_cleanup_completed(ref.attempt_id)
        except Exception:
            logger.exception("Container was removed, but cleanup status could not be saved for %s", ref.attempt_id)
            return False, "Container was removed, but cleanup status could not be saved."
        return True, None

    def _require_active(self, attempt_id: UUID):
        if self._closing:
            raise AttemptServiceError("Attempt service is shutting down.")
        item = self._active.get(attempt_id)
        if item is None:
            raise AttemptServiceError("Attempt is not active.")
        return item

    def _now(self) -> datetime:
        value = self._clock()
        if value.tzinfo is None:
            raise ValueError("Injected clock must return timezone-aware datetimes.")
        return value
