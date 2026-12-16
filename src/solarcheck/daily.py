"""One row per calendar day: energy, irradiation, weather, quality score and usability."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from .checks.day import FROZEN_COLUMNS
from .checks.runner import DayReport, SiteReport
from .config import SiteConfig

DAILY_COLUMNS = [
    "date", "file_present", "readings", "coverage_power_pct", "coverage_poa_pct",
    "energy_kwh", "night_draw_kwh", "peak_power_kw", "poa_irradiation_kwh_m2",
    "ambient_daylight_mean_c", "module_daylight_mean_c", "wind_daylight_mean_m_s",
    "performance_ratio", "over_limit_power", "over_limit_poa", "outage_hours", "frozen_sensors",
    "sentinel_count", "quality_score", "usable", "day_label", "exclude_reason", "note", "poa_centre_hour",
]
USABLE_MIN_COVERAGE = 95.0
SNOW_MODULE_TEMP_C = 2.0


def _calendar(cfg: SiteConfig, report: SiteReport) -> pd.DatetimeIndex:
    if cfg.years:
        return pd.date_range(f"{min(cfg.years)}-01-01", f"{max(cfg.years)}-12-31", freq="D")
    dates = [d.date for d in report.days]
    if not dates:
        return pd.DatetimeIndex([])
    return pd.date_range(min(dates), max(dates), freq="D")


def _row(day: DayReport, cfg: SiteConfig) -> dict:
    def data(check: str, key: str, default=None):
        r = day.result(check)
        return r.data.get(key, default) if r else default

    m = day.metrics
    missing_required = data("required_columns", "missing", []) or []
    cov_p = data("coverage", "power_pct", 0.0) or 0.0
    cov_poa = data("coverage", "poa_pct", 0.0) or 0.0
    over_p = data("physical_limits", "over_limit_power", 0) or 0
    over_poa = data("physical_limits", "over_limit_poa", 0) or 0
    frozen = data("frozen_sensor", "frozen", {}) or {}
    required_std = set(cfg.required_columns.values())
    frozen_required = [c for c in frozen if c in required_std and c in FROZEN_COLUMNS]
    ts = day.result("timestamps")
    outage_hours = data("outage", "outage_hours", 0.0) or 0.0
    is_outage = outage_hours > 0

    score = round(min(cov_p, cov_poa))
    if over_p or over_poa:
        score -= 10
    score -= 15 * len(frozen_required)
    if is_outage:
        score -= 15
    score = int(min(100, max(0, score)))

    reasons = []
    if is_outage:
        reasons.append("outage")
    if missing_required:
        reasons.append("missing_required_columns")
    if ts is None or ts.status == "failed":
        reasons.append("no_valid_timestamps")
    if cov_p < USABLE_MIN_COVERAGE:
        reasons.append("low_power_coverage")
    if cov_poa < USABLE_MIN_COVERAGE:
        reasons.append("low_poa_coverage")
    if frozen_required:
        reasons.append("frozen_sensor")

    notes = []
    module_mean = m.get("module_daylight_mean_c", np.nan)
    if is_outage:
        if pd.notna(module_mean) and module_mean < SNOW_MODULE_TEMP_C:
            notes.append("possible snow")
        if data("outage", "recovered_later", False):
            notes.append("recovered later in day")
    label = "usable" if not reasons else ("outage" if is_outage else "excluded")

    return {
        "date": day.date,
        "file_present": True,
        "readings": m.get("readings", 0),
        "coverage_power_pct": cov_p,
        "coverage_poa_pct": cov_poa,
        "energy_kwh": m.get("energy_kwh", np.nan),
        "night_draw_kwh": m.get("night_draw_kwh", np.nan),
        "peak_power_kw": m.get("peak_power_kw", np.nan),
        "poa_irradiation_kwh_m2": m.get("poa_irradiation_kwh_m2", np.nan),
        "ambient_daylight_mean_c": m.get("ambient_daylight_mean_c", np.nan),
        "module_daylight_mean_c": m.get("module_daylight_mean_c", np.nan),
        "wind_daylight_mean_m_s": m.get("wind_daylight_mean_m_s", np.nan),
        "performance_ratio": m.get("performance_ratio", np.nan),
        "over_limit_power": over_p,
        "over_limit_poa": over_poa,
        "outage_hours": outage_hours,
        "frozen_sensors": ";".join(f"{c}={n}" for c, n in frozen.items()),
        "sentinel_count": data("sentinels", "count", 0) or 0,
        "quality_score": score,
        "usable": not reasons,
        "day_label": label,
        "exclude_reason": ";".join(reasons),
        "note": "; ".join(notes),
        "poa_centre_hour": m.get("poa_centre_hour", np.nan),
    }


def build_daily(cfg: SiteConfig, report: SiteReport) -> pd.DataFrame:
    rows = {day.date: _row(day, cfg) for day in report.days}
    out = []
    for ts in _calendar(cfg, report):
        d: date = ts.date()
        if d in rows:
            out.append(rows[d])
        else:
            out.append({
                "date": d, "file_present": False, "readings": 0,
                "coverage_power_pct": 0.0, "coverage_poa_pct": 0.0,
                "over_limit_power": 0, "over_limit_poa": 0, "outage_hours": 0.0, "frozen_sensors": "",
                "sentinel_count": 0, "quality_score": 0, "usable": False, "day_label": "excluded",
                "exclude_reason": "no_file", "note": "",
            })
    df = pd.DataFrame(out, columns=DAILY_COLUMNS)
    df["date"] = pd.to_datetime(df["date"]).dt.date
    return df
