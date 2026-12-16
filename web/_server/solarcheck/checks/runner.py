"""Run all checks over a site's files and collect results."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Callable

import pandas as pd

from ..config import SiteConfig
from ..ingest import find_files, read_day
from . import day as d
from .base import FAILED, FLAGGED, OK, CheckResult
from .files import DuplicateRecord, check_duplicate_files
from .metrics import compute_day_metrics
from .units import site_unit_profile


@dataclass
class DayReport:
    date: date
    file: Path
    results: list[CheckResult] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    def result(self, check: str) -> CheckResult | None:
        return next((r for r in self.results if r.check == check), None)

    @property
    def usable(self) -> bool:
        req = self.result("required_columns")
        ts = self.result("timestamps")
        cov = self.result("coverage")
        if req is None or req.status != OK or ts is None or ts.status == FAILED:
            return False
        return cov is not None and cov.data.get("power_pct", 0) > 0


@dataclass
class SiteReport:
    files_found: int
    duplicates: list[DuplicateRecord]
    duplicate_result: CheckResult
    site_interval_s: float | None
    days: list[DayReport]
    unit_profile: dict[str, dict] = field(default_factory=dict)


def estimate_site_interval(cfg: SiteConfig, files: list[tuple[date, Path]], sample: int = 25) -> float | None:
    """Most common median spacing across an even sample of files (reads only the timestamp column)."""
    ts_source = next(src for src, std in cfg.required_columns.items() if std == "timestamp")
    if not files:
        return None
    step = max(1, len(files) // sample)
    intervals = []
    for _day, path in files[::step]:
        try:
            ts = pd.read_csv(path, usecols=[ts_source])[ts_source]
        except ValueError:
            continue
        interval = d.median_interval_seconds(pd.to_datetime(ts, errors="coerce").dropna())
        if interval is not None:
            intervals.append(round(interval, 3))
    return Counter(intervals).most_common(1)[0][0] if intervals else None


def check_day(
    frame: pd.DataFrame,
    cfg: SiteConfig,
    site_interval_s: float | None,
    day: date,
    path: Path,
    site_units: dict[str, dict] | None = None,
) -> DayReport:
    """Apply all per-day checks in order to one standardised frame, then compute day metrics."""
    report = DayReport(day, path)
    result, frame = d.check_required_columns(frame, cfg)
    report.results.append(result)

    result, frame = d.check_timestamps(frame, cfg)
    report.results.append(result)
    if result.status == FAILED:
        return report

    steps: list[Callable[..., tuple[CheckResult, pd.DataFrame]]] = [
        lambda f: d.check_interval(f, cfg, site_interval_s),
        lambda f: d.check_sentinels(f, cfg),
        lambda f: d.check_units(f, cfg, site_units),
        lambda f: d.check_physical_limits(f, cfg),
        lambda f: d.check_outage(f, cfg, site_interval_s),
        lambda f: d.check_frozen_sensors(f, cfg, site_interval_s),
        lambda f: d.check_dead_channels(f, cfg),
        lambda f: d.check_coverage(f, cfg, site_interval_s),
    ]
    for step in steps:
        result, frame = step(frame)
        report.results.append(result)
    report.metrics = compute_day_metrics(frame, cfg, site_interval_s)
    return report


def run_checks(cfg: SiteConfig, progress: Callable[[int, int], None] | None = None) -> SiteReport:
    """Dedupe files, then read and check each day one at a time. Raw files are never modified."""
    files = find_files(cfg)
    kept, duplicates, dup_result = check_duplicate_files(files)
    site_interval = estimate_site_interval(cfg, kept)
    unit_profile = site_unit_profile(cfg, kept)

    days: list[DayReport] = []
    for i, (day, path) in enumerate(kept, start=1):
        frame = read_day(cfg, path)
        days.append(check_day(frame, cfg, site_interval, day, path, unit_profile))
        if progress:
            progress(i, len(kept))
    return SiteReport(len(files), duplicates, dup_result, site_interval, days, unit_profile)


def flagged_reasons(report: DayReport) -> list[str]:
    return [r.check for r in report.results if r.status in (FLAGGED, FAILED)]
