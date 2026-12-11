"""Static feedback selection that does not affect evaluation outcomes."""

from __future__ import annotations

from dataclasses import dataclass

from bash_trainer.domain.evaluation import EvaluationResult, SubmissionOutcome
from bash_trainer.domain.exercises import ExerciseDefinition


@dataclass(frozen=True, slots=True)
class EvaluationFeedback:
    message: str
    failed_check_ids: tuple[str, ...] = ()


class FeedbackEngine:
    def for_result(
        self, definition: ExerciseDefinition, result: EvaluationResult
    ) -> EvaluationFeedback:
        if result.outcome is SubmissionOutcome.SUCCESS:
            return EvaluationFeedback(definition.feedback.success)
        return EvaluationFeedback(definition.feedback.failure, result.failed_check_ids)
