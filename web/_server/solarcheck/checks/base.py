"""Shared types for data checks."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

OK = "ok"
FIXED = "fixed"
FLAGGED = "flagged"
FAILED = "failed"


@dataclass
class CheckResult:
    """Outcome of one check on one day (or on the file set)."""

    check: str
    status: str                      # ok | fixed | flagged | failed
    affected_readings: int = 0
    detail: str = ""
    data: dict[str, Any] = field(default_factory=dict)  # machine-readable extras for the report

    @property
    def is_problem(self) -> bool:
        return self.status != OK
