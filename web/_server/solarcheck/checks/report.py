"""Turn a SiteReport into CSV files and a printable summary."""

from __future__ import annotations

from collections import Counter
from pathlib import Path

import pandas as pd

from .base import OK
from .runner import SiteReport, flagged_reasons

REPORT_COLUMNS = [
    "date", "file", "usable", "coverage_power_pct", "coverage_poa_pct", "interval_s",
    "sentinel_count", "unit_fixes", "over_limit_power", "over_limit_poa", "dead_channels",
    "timestamp_fixes", "notes",
]


def quality_table(report: SiteReport) -> pd.DataFrame:
    rows = []
    for day in report.days:
        def data(check: str, key: str, default=None):
            r = day.result(check)
            return r.data.get(key, default) if r else default

        rows.append({
            "date": day.date.isoformat(),
            "file": str(day.file),
            "usable": day.usable,
            "coverage_power_pct": data("coverage", "power_pct"),
            "coverage_poa_pct": data("coverage", "poa_pct"),
            "interval_s": data("interval", "interval_s"),
            "sentinel_count": data("sentinels", "count", 0),
            "unit_fixes": ";".join(data("units", "converted", []) or []),
            "over_limit_power": data("physical_limits", "over_limit_power", 0),
            "over_limit_poa": data("physical_limits", "over_limit_poa", 0),
            "dead_channels": ";".join(data("dead_channel", "dead", []) or []),
            "timestamp_fixes": data("timestamps", "fixes", 0),
            "notes": " | ".join(f"{r.check}: {r.detail}" for r in day.results if r.status != OK),
        })
    return pd.DataFrame(rows, columns=REPORT_COLUMNS)


def duplicates_table(report: SiteReport) -> pd.DataFrame:
    return pd.DataFrame(
        [{"date": r.date.isoformat(), "kept": str(r.kept), "skipped": str(r.skipped), "sha256": r.sha256}
         for r in report.duplicates],
        columns=["date", "kept", "skipped", "sha256"],
    )


def write_reports(report: SiteReport, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    quality_path = out_dir / "quality_report.csv"
    dup_path = out_dir / "duplicate_files.csv"
    quality_table(report).to_csv(quality_path, index=False)
    duplicates_table(report).to_csv(dup_path, index=False)
    return quality_path, dup_path


def summary_lines(report: SiteReport) -> list[str]:
    usable = sum(d.usable for d in report.days)
    reasons = Counter(reason for d in report.days for reason in flagged_reasons(d))
    sentinels = sum((d.result("sentinels").data.get("count", 0) if d.result("sentinels") else 0) for d in report.days)
    unit_days = Counter(
        col for d in report.days if d.result("units") for col in d.result("units").data.get("converted", [])
    )
    ts_fixes = sum((d.result("timestamps").data.get("fixes", 0) if d.result("timestamps") else 0) for d in report.days)

    lines = [
        f"Files found:            {report.files_found}",
        f"Duplicates skipped:     {len(report.duplicates)}",
        f"Days checked:           {len(report.days)}",
        f"Usable days:            {usable}",
        f"Unusable days:          {len(report.days) - usable}",
        f"Site interval:          {report.site_interval_s:g}s" if report.site_interval_s else "Site interval:          unknown",
        "Flagged days by reason:",
    ]
    if reasons:
        lines += [f"  {reason:<20} {count}" for reason, count in sorted(reasons.items(), key=lambda kv: -kv[1])]
    else:
        lines.append("  (none)")
    lines.append(f"Total sentinels -> NaN: {sentinels}")
    lines.append(f"Timestamp fixes:        {ts_fixes}")
    lines.append("Unit fixes (W -> kW), days per column:")
    if unit_days:
        lines += [f"  {col:<20} {count}" for col, count in sorted(unit_days.items())]
    else:
        lines.append("  (none)")
    return lines
