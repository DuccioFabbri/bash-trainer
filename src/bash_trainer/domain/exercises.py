"""Core exercise identity, independent of YAML and UI adapters."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TypeAlias


_EXERCISE_ID = re.compile(r"^BASH-[0-9]{4}$")


@dataclass(frozen=True, slots=True)
class ExerciseRef:
    exercise_id: str
    schema_version: int

    def __post_init__(self) -> None:
        if not _EXERCISE_ID.fullmatch(self.exercise_id):
            raise ValueError("exercise_id must match BASH-NNNN.")
        if type(self.schema_version) is not int or self.schema_version < 1:
            raise ValueError("schema_version must be a positive integer.")


JsonScalar: TypeAlias = str | int | float | bool | None


@dataclass(frozen=True, slots=True)
class ExerciseMetadata:
    category: str
    enabled: bool
    estimated_duration_seconds: int
    tags: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ExerciseText:
    title: str
    description: str


@dataclass(frozen=True, slots=True)
class SetupItem:
    path: str
    kind: str
    content: str | None = None


@dataclass(frozen=True, slots=True)
class UserInputDefinition:
    input_type: str
    label: str
    expected: JsonScalar
    comparison: str = "exact"


@dataclass(frozen=True, slots=True)
class EvaluationDefinition:
    mode: str
    user_input: UserInputDefinition | None = None
    checks: tuple[dict[str, JsonScalar | tuple[str, ...]], ...] = ()


@dataclass(frozen=True, slots=True)
class FeedbackDefinition:
    success: str
    failure: str
    suggested_solution: str


@dataclass(frozen=True, slots=True)
class ExerciseDefinition:
    ref: ExerciseRef
    metadata: ExerciseMetadata
    exercise: ExerciseText
    setup: tuple[SetupItem, ...]
    evaluation: EvaluationDefinition
    feedback: FeedbackDefinition

    @property
    def enabled(self) -> bool:
        return self.metadata.enabled
