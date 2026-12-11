from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from bash_trainer.application.services.evaluator import ExerciseEvaluator
from bash_trainer.application.services.feedback import EvaluationFeedback, FeedbackEngine
from bash_trainer.domain.evaluation import EvaluationResult, SubmissionOutcome
from bash_trainer.domain.exercises import (
    EvaluationDefinition,
    ExerciseDefinition,
    ExerciseMetadata,
    ExerciseRef,
    ExerciseText,
    FeedbackDefinition,
    UserInputDefinition,
)


def definition() -> ExerciseDefinition:
    return ExerciseDefinition(
        ExerciseRef("BASH-0001", 1),
        ExerciseMetadata("readline", True, 60, ()),
        ExerciseText("Titolo", "Descrizione"),
        (),
        EvaluationDefinition("self_assessment"),
        FeedbackDefinition("Testo di successo", "Testo di errore", "SOLUZIONE-PRIVATA"),
    )


def test_feedback_engine_selects_static_success_message() -> None:
    result = FeedbackEngine().for_result(definition(), EvaluationResult(SubmissionOutcome.SUCCESS))
    assert result == EvaluationFeedback("Testo di successo")


def test_feedback_engine_selects_failure_and_preserves_failed_check_ids_without_solution() -> None:
    result = FeedbackEngine().for_result(
        definition(), EvaluationResult(SubmissionOutcome.FAILED, ("check-2",))
    )
    assert result == EvaluationFeedback("Testo di errore", ("check-2",))
    assert "SOLUZIONE-PRIVATA" not in repr(result)


def test_feedback_after_user_input_failure_does_not_expose_expected_answer() -> None:
    exercise = replace(
        definition(),
        evaluation=EvaluationDefinition(
            "user_input", user_input=UserInputDefinition("string", "Answer", "expected-private-value")
        ),
    )
    result = ExerciseEvaluator().evaluate(exercise, answer="some submitted answer")
    feedback = FeedbackEngine().for_result(exercise, result)
    assert result.outcome is SubmissionOutcome.FAILED
    assert "SOLUZIONE-PRIVATA" not in repr(feedback)
    assert "some submitted answer" not in repr(feedback)
    assert "expected-private-value" not in repr(feedback)
