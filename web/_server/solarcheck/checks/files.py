"""File-level checks that run before any data is read."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .base import FIXED, OK, CheckResult


class DuplicateConflictError(RuntimeError):
    """Two files claim the same date but have different contents."""


@dataclass(frozen=True)
class DuplicateRecord:
    date: date
    kept: Path
    skipped: Path
    sha256: str


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def check_duplicate_files(
    files: list[tuple[date, Path]],
) -> tuple[list[tuple[date, Path]], list[DuplicateRecord], CheckResult]:
    """Hash every file; keep one copy per date.

    Identical copies of the same date are skipped and logged. If two files for the same
    date differ in content, raise DuplicateConflictError (a human must decide which is right).
    The kept copy is the first by sorted path.
    """
    by_date: dict[date, list[tuple[Path, str]]] = {}
    for day, path in sorted(files, key=lambda item: (item[0], str(item[1]))):
        by_date.setdefault(day, []).append((path, sha256_file(path)))

    kept: list[tuple[date, Path]] = []
    duplicates: list[DuplicateRecord] = []
    conflicts: list[str] = []
    for day, entries in by_date.items():
        first_path, first_hash = entries[0]
        if len({h for _, h in entries}) > 1:
            listing = ", ".join(f"{p} (sha256 {h[:12]})" for p, h in entries)
            conflicts.append(f"{day}: {listing}")
            continue
        kept.append((day, first_path))
        for path, digest in entries[1:]:
            duplicates.append(DuplicateRecord(day, first_path, path, digest))

    if conflicts:
        raise DuplicateConflictError(
            "Files for the same date have different contents; resolve manually before checking:\n  "
            + "\n  ".join(conflicts)
        )

    result = CheckResult(
        check="duplicate_files",
        status=FIXED if duplicates else OK,
        affected_readings=0,
        detail=f"{len(duplicates)} identical duplicate file(s) skipped" if duplicates else "no duplicate files",
        data={"files": len(files), "kept": len(kept), "duplicates_skipped": len(duplicates)},
    )
    return kept, duplicates, result
