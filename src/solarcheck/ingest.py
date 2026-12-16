"""Read a site's raw daily files and standardise column names. Read-only.

No deduplication, unit fixes, sentinel handling or timezone work happens here (that is P2).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterator

import pandas as pd

from .config import SiteConfig

_FORMAT_TOKENS = {"%Y": r"\d{4}", "%m": r"\d{2}", "%d": r"\d{2}"}


def _date_regex(fmt: str) -> re.Pattern[str]:
    pattern = re.escape(fmt)
    for token, rx in _FORMAT_TOKENS.items():
        pattern = pattern.replace(re.escape(token), rx)
    return re.compile(pattern)


def date_from_filename(name: str, fmt: str) -> date | None:
    """Extract the file's date from its name using a strftime-style format, e.g. '%Y_%m_%d'."""
    for match in _date_regex(fmt).finditer(name):
        try:
            return datetime.strptime(match.group(0), fmt).date()
        except ValueError:
            continue
    return None


def find_files(cfg: SiteConfig) -> list[tuple[date, Path]]:
    """All matching files under data_path (recursive), as (date, path), filtered by cfg.years.

    Files whose name carries no parsable date are skipped. Duplicates are NOT removed.
    """
    found: list[tuple[date, Path]] = []
    for path in cfg.data_path.rglob(cfg.file_pattern):
        if not path.is_file():
            continue
        day = date_from_filename(path.name, cfg.date_from_filename)
        if day is None:
            continue
        if cfg.years and day.year not in cfg.years:
            continue
        found.append((day, path))
    found.sort(key=lambda item: (item[0], str(item[1])))
    return found


@dataclass(frozen=True)
class ColumnReport:
    path: Path
    required_present: tuple[str, ...]   # standard names
    required_missing: tuple[str, ...]   # standard names
    optional_present: tuple[str, ...]   # standard names

    @property
    def ok(self) -> bool:
        return not self.required_missing


def column_report(cfg: SiteConfig, path: Path, header: list[str] | None = None) -> ColumnReport:
    """Which mapped columns a file has. Reads only the header row unless one is given."""
    if header is None:
        header = list(pd.read_csv(path, nrows=0).columns)
    present = set(header)
    return ColumnReport(
        path=path,
        required_present=tuple(std for src, std in cfg.required_columns.items() if src in present),
        required_missing=tuple(std for src, std in cfg.required_columns.items() if src not in present),
        optional_present=tuple(std for src, std in cfg.optional_columns.items() if src in present),
    )


def read_day(cfg: SiteConfig, path: Path) -> pd.DataFrame:
    """Read one file and return a standardised frame (mapped columns only)."""
    raw = pd.read_csv(path, low_memory=False)
    report = column_report(cfg, path, header=list(raw.columns))
    mapping = {src: std for src, std in cfg.column_mapping.items() if src in raw.columns}
    frame = raw[list(mapping)].rename(columns=mapping)
    if "timestamp" in frame.columns:
        frame["timestamp"] = pd.to_datetime(frame["timestamp"], errors="coerce")
    frame["source_file"] = str(path)
    frame["system_id"] = cfg.system_id
    frame.attrs["column_report"] = report
    return frame


def iter_days(cfg: SiteConfig) -> Iterator[pd.DataFrame]:
    """Yield one standardised DataFrame per file, reading one file at a time.

    Each frame's .attrs['column_report'] holds that file's ColumnReport.
    """
    for _day, path in find_files(cfg):
        yield read_day(cfg, path)
