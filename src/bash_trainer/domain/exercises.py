"""Core exercise identity, independent of YAML and UI adapters."""

from __future__ import annotations

import re
from dataclasses import dataclass


_EXERCISE_ID = re.compile(r"^BASH-[0-9]{4}$")


@dataclass(frozen=True, slots=True)
class ExerciseRef:
    exercise_id: str
    schema_version: int

    def __post_init__(self) -> None:
        if not _EXERCISE_ID.fullmatch(self.exercise_id):
            raise ValueError("exercise_id must match BASH-NNNN.")
        if self.schema_version < 1:
            raise ValueError("schema_version must be a positive integer.")