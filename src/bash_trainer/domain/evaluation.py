"""Evaluation outcomes; individual submission records are not persisted here."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class EvaluationMode(StrEnum):
    SELF_ASSESSMENT = "self_assessment"
    USER_INPUT = "user_input"
    AUTOMATIC = "automatic"


class SubmissionOutcome(StrEnum):
    FAILED = "FAILED"
    SUCCESS = "SUCCESS"


@dataclass(frozen=True, slots=True)
class EvaluationResult:
    outcome: SubmissionOutcome
    failed_check_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.outcome is SubmissionOutcome.SUCCESS and self.failed_check_ids:
            raise ValueError("A successful evaluation cannot contain failed checks.")
