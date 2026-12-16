"""Detect a site's clock offset from UTC by comparing the irradiance centre of sunny days with solar noon.

Output is a suggestion only; the site config is never edited.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from pvlib.solarposition import equation_of_time_spencer71

from .config import SiteConfig

MIN_COVERAGE_PCT = 95.0
SUNNY_FRACTION = 0.20          # sunniest 20% of days per month
DST_THRESHOLD_H = 0.5
SUMMER_MONTHS = range(4, 11)   # Apr-Oct
US_DST_ZONES = {-5.0: "America/New_York", -6.0: "America/Chicago", -7.0: "America/Denver", -8.0: "America/Los_Angeles"}


@dataclass
class TimezoneResult:
    monthly: pd.DataFrame            # month, days_used, median_offset_h, rounded_offset_h
    overall_offset_h: float | None   # rounded to 0.5 h
    overall_median_h: float | None
    summer_median_h: float | None
    winter_median_h: float | None
    dst_detected: bool
    suggested_timezone: str | None
    days_used: int


def solar_transit_utc_hours(dates: pd.Series, longitude: float) -> pd.Series:
    """Solar noon (transit) in UTC hours for each date: 12 - lon/15 - EoT/60."""
    doy = pd.to_datetime(dates).dt.day_of_year.to_numpy()
    eot_min = equation_of_time_spencer71(doy)
    return pd.Series(12.0 - longitude / 15.0 - np.asarray(eot_min) / 60.0, index=dates.index)


def round_half(x: float) -> float:
    return float(np.round(x * 2) / 2)


def _zone_name(offset_h: float) -> str:
    if float(offset_h).is_integer():
        n = int(offset_h)
        return "Etc/UTC" if n == 0 else f"Etc/GMT{-n:+d}"   # POSIX sign is inverted: UTC-7 -> Etc/GMT+7
    return f"UTC{offset_h:+g}"


def suggest_timezone(standard_offset_h: float, dst: bool) -> str:
    if dst:
        return US_DST_ZONES.get(standard_offset_h, f"UTC{standard_offset_h:+g} with DST")
    return _zone_name(standard_offset_h)


def detect_timezone(daily: pd.DataFrame, cfg: SiteConfig) -> TimezoneResult:
    """daily needs columns: date, coverage_power_pct, coverage_poa_pct, poa_irradiation_kwh_m2, poa_centre_hour."""
    df = daily.copy()
    df["date"] = pd.to_datetime(df["date"])
    ok = (
        (df["coverage_power_pct"] >= MIN_COVERAGE_PCT)
        & (df["coverage_poa_pct"] >= MIN_COVERAGE_PCT)
        & df["poa_centre_hour"].notna()
        & (df["poa_irradiation_kwh_m2"] > 0)
    )
    df = df[ok].copy()
    empty_monthly = pd.DataFrame(columns=["month", "days_used", "median_offset_h", "rounded_offset_h"])
    if df.empty:
        return TimezoneResult(empty_monthly, None, None, None, None, False, None, 0)

    df["offset_h"] = df["poa_centre_hour"] - solar_transit_utc_hours(df["date"], cfg.longitude)
    df["month"] = df["date"].dt.strftime("%Y-%m")

    # keep the sunniest 20% of days in each month (at least one)
    selected = []
    for _month, g in df.groupby("month"):
        n = max(1, int(np.ceil(len(g) * SUNNY_FRACTION)))
        selected.append(g.nlargest(n, "poa_irradiation_kwh_m2"))
    sunny = pd.concat(selected)

    monthly = (
        sunny.groupby("month")
        .agg(days_used=("offset_h", "size"), median_offset_h=("offset_h", "median"))
        .reset_index()
    )
    monthly["median_offset_h"] = monthly["median_offset_h"].round(3)
    monthly["rounded_offset_h"] = monthly["median_offset_h"].map(round_half)

    cal_month = sunny["date"].dt.month
    summer = sunny.loc[cal_month.isin(SUMMER_MONTHS), "offset_h"]
    winter = sunny.loc[~cal_month.isin(SUMMER_MONTHS), "offset_h"]
    summer_med = float(summer.median()) if len(summer) else None
    winter_med = float(winter.median()) if len(winter) else None
    dst = summer_med is not None and winter_med is not None and (summer_med - winter_med) > DST_THRESHOLD_H

    overall_median = float(sunny["offset_h"].median())
    standard = round_half(winter_med) if (dst and winter_med is not None) else round_half(overall_median)
    return TimezoneResult(
        monthly=monthly,
        overall_offset_h=standard,
        overall_median_h=round(overall_median, 3),
        summer_median_h=None if summer_med is None else round(summer_med, 3),
        winter_median_h=None if winter_med is None else round(winter_med, 3),
        dst_detected=dst,
        suggested_timezone=suggest_timezone(standard, dst),
        days_used=int(len(sunny)),
    )


def timezone_table(result: TimezoneResult) -> pd.DataFrame:
    """Monthly rows plus a final 'overall' row, for timezone_check.csv."""
    overall = pd.DataFrame([{
        "month": "overall",
        "days_used": result.days_used,
        "median_offset_h": result.overall_median_h,
        "rounded_offset_h": result.overall_offset_h,
        "summer_median_h": result.summer_median_h,
        "winter_median_h": result.winter_median_h,
        "dst_detected": result.dst_detected,
        "suggested_timezone": result.suggested_timezone,
    }])
    return pd.concat([result.monthly, overall], ignore_index=True)
