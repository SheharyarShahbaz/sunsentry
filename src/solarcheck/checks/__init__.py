"""Automated data checks. Raw files are never modified; fixes apply to in-memory copies."""

from .base import FAILED, FIXED, FLAGGED, OK, CheckResult
from .files import DuplicateConflictError, DuplicateRecord, check_duplicate_files
from .runner import DayReport, SiteReport, check_day, run_checks

__all__ = [
    "OK", "FIXED", "FLAGGED", "FAILED", "CheckResult",
    "DuplicateConflictError", "DuplicateRecord", "check_duplicate_files",
    "DayReport", "SiteReport", "check_day", "run_checks",
]
