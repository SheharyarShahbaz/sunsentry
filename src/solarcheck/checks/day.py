"""Per-day checks on a standardised DataFrame (from ingest.read_day / iter_days).

Each check takes (frame, cfg, ...) and returns (CheckResult, frame). When a check fixes
something, the returned frame is a corrected copy; the input frame and raw files are never
modified.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

from ..config import SiteConfig
from .base import FAILED, FIXED, FLAGGED, OK, CheckResult

SENTINEL_VALUES = (-7999.0, -9999.0, 9999.0)
UNIT_FACTOR_THRESHOLD = 20.0       # daytime max > 20 x capacity_kw -> column is in W
DAYTIME_POA_W_M2 = 50.0            # readings above this POA count as daytime
POWER_LIMIT_FACTOR = 1.2           # no AC rating: ac_power_kw above 1.2 x DC capacity is implausible
AC_POWER_LIMIT_FACTOR = 1.05       # with an AC rating: above 1.05 x AC capacity is implausible
POA_MAX_W_M2 = 1500.0
POA_MIN_W_M2 = -10.0
DEAD_CHANNEL_SITE_KW = 10.0        # site is producing above this
DEAD_CHANNEL_MAX_KW = 0.5          # channel max below this while producing -> dead
COVERAGE_MIN_PCT = 95.0

_PER_UNIT_POWER = re.compile(r"^(meter|inverter)\d+_power_kw$")
_NON_MEASUREMENT = {"timestamp", "source_file", "system_id"}


def power_columns(frame: pd.DataFrame, cfg: SiteConfig) -> list[str]:
    """ac_power_kw plus any optional mapped column whose name contains 'power'."""
    names = ["ac_power_kw"] + [std for std in cfg.optional_columns.values() if "power" in std]
    return [n for n in names if n in frame.columns]


def per_unit_power_columns(frame: pd.DataFrame, cfg: SiteConfig) -> list[str]:
    return [std for std in cfg.optional_columns.values() if _PER_UNIT_POWER.match(std) and std in frame.columns]


def _measurement_columns(frame: pd.DataFrame) -> list[str]:
    return [
        c for c in frame.columns
        if c not in _NON_MEASUREMENT and pd.api.types.is_numeric_dtype(frame[c])
    ]


def check_required_columns(frame: pd.DataFrame, cfg: SiteConfig) -> tuple[CheckResult, pd.DataFrame]:
    missing = [std for std in cfg.required_columns.values() if std not in frame.columns]
    if missing:
        return CheckResult(
            "required_columns", FLAGGED, len(frame),
            f"day unusable, missing required column(s): {', '.join(missing)}",
            {"missing": missing},
        ), frame
    return CheckResult("required_columns", OK, 0, "all required columns present", {"missing": []}), frame


def check_timestamps(frame: pd.DataFrame, cfg: SiteConfig) -> tuple[CheckResult, pd.DataFrame]:
    if "timestamp" not in frame.columns:
        return CheckResult("timestamps", FAILED, len(frame), "no timestamp column"), frame
    ts = frame["timestamp"]
    unparseable = int(ts.isna().sum())
    out = frame[ts.notna()]
    dup_mask = out["timestamp"].duplicated(keep="first")
    duplicated = int(dup_mask.sum())
    out = out[~dup_mask]
    unsorted = not out["timestamp"].is_monotonic_increasing
    if unsorted:
        out = out.sort_values("timestamp", kind="stable")
    out = out.reset_index(drop=True)

    fixes = unparseable + duplicated
    parts = []
    if unparseable:
        parts.append(f"{unparseable} unparseable dropped")
    if duplicated:
        parts.append(f"{duplicated} duplicate timestamps dropped")
    if unsorted:
        parts.append("re-sorted")
    if out.empty:
        return CheckResult("timestamps", FAILED, fixes, "no valid timestamps", {"fixes": fixes}), out
    status = FIXED if (fixes or unsorted) else OK
    return CheckResult(
        "timestamps", status, fixes, "; ".join(parts) or "timestamps clean",
        {"fixes": fixes, "unparseable": unparseable, "duplicates": duplicated, "resorted": unsorted},
    ), out


def median_interval_seconds(timestamps: pd.Series) -> float | None:
    diffs = timestamps.sort_values().diff().dt.total_seconds().dropna()
    diffs = diffs[diffs > 0]
    return float(diffs.median()) if len(diffs) else None


def check_interval(frame: pd.DataFrame, cfg: SiteConfig, site_interval_s: float | None) -> tuple[CheckResult, pd.DataFrame]:
    interval = median_interval_seconds(frame["timestamp"]) if "timestamp" in frame.columns else None
    if interval is None:
        return CheckResult("interval", FAILED, 0, "fewer than two readings", {"interval_s": None}), frame
    data = {"interval_s": interval, "site_interval_s": site_interval_s}
    if site_interval_s is not None and abs(interval - site_interval_s) > 1e-6:
        return CheckResult(
            "interval", FLAGGED, len(frame),
            f"median spacing {interval:g}s differs from site's usual {site_interval_s:g}s", data,
        ), frame
    return CheckResult("interval", OK, 0, f"median spacing {interval:g}s", data), frame


def check_sentinels(frame: pd.DataFrame, cfg: SiteConfig) -> tuple[CheckResult, pd.DataFrame]:
    cols = _measurement_columns(frame)
    mask = frame[cols].isin(SENTINEL_VALUES)
    total = int(mask.to_numpy().sum())
    if not total:
        return CheckResult("sentinels", OK, 0, "no sentinel values", {"count": 0, "by_column": {}}), frame
    by_column = {c: int(n) for c, n in mask.sum().items() if n}
    out = frame.copy()
    out[cols] = out[cols].mask(mask)
    detail = "set to NaN: " + ", ".join(f"{c}={n}" for c, n in by_column.items())
    return CheckResult("sentinels", FIXED, total, detail, {"count": total, "by_column": by_column}), out


def _daytime_mask(frame: pd.DataFrame) -> pd.Series:
    if "poa_irradiance_w_m2" in frame.columns and frame["poa_irradiance_w_m2"].notna().any():
        return frame["poa_irradiance_w_m2"] > DAYTIME_POA_W_M2
    return pd.Series(True, index=frame.index)


def check_units(
    frame: pd.DataFrame, cfg: SiteConfig, site_units: dict[str, dict] | None = None,
) -> tuple[CheckResult, pd.DataFrame]:
    """Convert columns to standard units (power kW, temperature °C, wind m/s, POA W/m²).

    With site_units (from checks.units.site_unit_profile) the decision is made once for the
    whole site and applied to every day. Without it, falls back to a per-day W/kW decision for power.
    """
    conversions: dict[str, tuple[float, float, str]] = {}   # col -> (scale, offset, from_unit)
    if site_units is not None:
        for col, info in site_units.items():
            scale, offset = info.get("scale", 1.0), info.get("offset", 0.0)
            if col in frame.columns and (scale != 1.0 or offset != 0.0):
                conversions[col] = (scale, offset, info.get("unit", "?"))
        basis = "site"
    else:
        daytime = _daytime_mask(frame)
        threshold = UNIT_FACTOR_THRESHOLD * cfg.capacity_kw
        for col in power_columns(frame, cfg):
            day_max = frame.loc[daytime, col].max()
            if pd.notna(day_max) and day_max > threshold:
                conversions[col] = (0.001, 0.0, "W")
        basis = "day"
    if not conversions:
        return CheckResult("units", OK, 0, "all columns in standard units", {"converted": [], "basis": basis}), frame
    out = frame.copy()
    affected = 0
    for col, (scale, offset, _unit) in conversions.items():
        out[col] = out[col] * scale + offset
        affected += int(out[col].notna().sum())
    detail = ", ".join(f"{c} ({u} -> standard)" for c, (_, _, u) in conversions.items())
    return CheckResult(
        "units", FIXED, affected, f"unit conversion ({basis} decision): {detail}",
        {"converted": list(conversions), "basis": basis},
    ), out


FROZEN_DAYLIGHT_POA_W_M2 = 20.0
FROZEN_MIN_SECONDS = 3600.0
FROZEN_COLUMNS = ("ac_power_kw", "poa_irradiance_w_m2", "ambient_temp_c", "module_temp_c")


OUTAGE_MAX_KW = 0.5               # site output at or below this counts as "no production"
OUTAGE_POA_W_M2 = 200.0           # ...while the sun is clearly up
OUTAGE_MIN_SECONDS = 3600.0
OUTAGE_DAYLIGHT_POA_W_M2 = 20.0         # rule 2: daylight definition
OUTAGE_DAYLIGHT_FRACTION = 0.80         # rule 2: zero output in >= 80% of daylight readings...
OUTAGE_MIN_IRRADIATION_KWH_M2 = 0.5     # ...on a day with at least this much sun


def _long_runs(mask: pd.Series, min_len: float) -> pd.Series:
    """True for readings inside a contiguous run of True values at least min_len readings long."""
    run_id = (mask != mask.shift()).cumsum()
    lengths = mask.groupby(run_id).transform("size")
    return mask & (lengths >= min_len)


def check_outage(frame: pd.DataFrame, cfg: SiteConfig, interval_s: float | None) -> tuple[CheckResult, pd.DataFrame]:
    """Flag lost production. Either rule makes the day an outage:

    1. ac_power_kw <= 0.5 kW for >= 1 h (contiguous) while POA > 200 W/m2;
    2. ac_power_kw <= 0.5 kW in >= 80% of daylight readings (POA > 20 W/m2) and daily POA >= 0.5 kWh/m2.
    """
    if not interval_s or "poa_irradiance_w_m2" not in frame or "ac_power_kw" not in frame:
        return CheckResult("outage", OK, 0, "skipped (no interval, POA or power)", {"outage_readings": 0, "outage_hours": 0.0}), frame
    power, poa = frame["ac_power_kw"], frame["poa_irradiance_w_m2"]
    zero = power <= OUTAGE_MAX_KW

    # rule 1: >= 1 h contiguous zero output while the sun is clearly up
    cond = zero & (poa > OUTAGE_POA_W_M2)
    in_outage = _long_runs(cond.fillna(False), OUTAGE_MIN_SECONDS / interval_s)

    # rule 2: zero output for most of a low-sun day (e.g. snow cover, overcast + system down)
    daylight = poa > OUTAGE_DAYLIGHT_POA_W_M2
    zero_daylight = (zero & daylight).fillna(False)
    n_daylight = int(daylight.sum())
    zero_frac = float(zero_daylight.sum() / n_daylight) if n_daylight else 0.0
    irradiation = float(poa.clip(lower=0).sum() * interval_s / 3600.0 / 1000.0)
    rule2 = zero_frac >= OUTAGE_DAYLIGHT_FRACTION and irradiation >= OUTAGE_MIN_IRRADIATION_KWH_M2

    rules = []
    if in_outage.any():
        rules.append("zero_1h_sunny")
    if rule2:
        rules.append("zero_most_of_daylight")
        in_outage = in_outage | zero_daylight
    n = int(in_outage.sum())
    hours = round(n * interval_s / 3600.0, 2)
    data = {"outage_readings": n, "outage_hours": hours, "zero_daylight_fraction": round(zero_frac, 3),
            "rules": rules}
    if rules:
        recovered = bool((frame.loc[in_outage[::-1].cumsum()[::-1] == 0, "ac_power_kw"] > 10).any())
        data["recovered_later"] = recovered
        parts = []
        if "zero_1h_sunny" in rules:
            parts.append(f"no production >= 1 h while POA > {OUTAGE_POA_W_M2:g} W/m2")
        if rule2:
            parts.append(f"no production in {zero_frac:.0%} of daylight (irradiation {irradiation:.2f} kWh/m2)")
        return CheckResult(
            "outage", FLAGGED, n,
            "; ".join(parts) + f"; {hours:g} h lost" + ("; recovered later in the day" if recovered else ""),
            data,
        ), frame
    return CheckResult("outage", OK, 0, "no outage", data), frame


FROZEN_MIN_READINGS = 12          # ...and at least this many identical readings (coarse data repeats naturally)
FROZEN_POA_CHANGE = 0.10          # ...while POA changed by more than 10% (the conditions changed, the sensor didn't)


def check_frozen_sensors(frame: pd.DataFrame, cfg: SiteConfig, interval_s: float | None) -> tuple[CheckResult, pd.DataFrame]:
    """Flag a sensor stuck at the same NON-ZERO value in daylight (POA > 20 W/m2).

    A run is flagged when it lasts >= 1 h AND >= 12 consecutive readings AND, for sensors other than
    POA itself, POA changed by more than 10% during the run. A value that stays constant while the
    sun is also steady (or that repeats because the data is coarse/rounded) is not a stuck sensor.
    Zero power runs are outages (see check_outage), not frozen sensors.
    """
    if not interval_s or "poa_irradiance_w_m2" not in frame:
        return CheckResult("frozen_sensor", OK, 0, "skipped (no interval or POA)", {"frozen": {}}), frame
    poa = frame["poa_irradiance_w_m2"]
    daylight = poa > FROZEN_DAYLIGHT_POA_W_M2
    min_run = max(FROZEN_MIN_SECONDS / interval_s, FROZEN_MIN_READINGS)
    frozen: dict[str, int] = {}
    for col in FROZEN_COLUMNS:
        if col not in frame:
            continue
        s = frame[col].where(daylight)
        zero = s.abs() <= (OUTAGE_MAX_KW if col == "ac_power_kw" else 0.0)
        s = s.mask(zero)                            # zero values never count as "stuck"
        run_id = (s != s.shift()).cumsum()          # NaN never equals NaN, so night/NaN/zero breaks runs
        lengths = s.groupby(run_id).transform("size")
        candidate = s.notna() & (lengths >= min_run)
        if col != "poa_irradiance_w_m2" and candidate.any():
            run_poa = poa.where(candidate).groupby(run_id)
            change = (run_poa.transform("max") - run_poa.transform("min")) / run_poa.transform("max")
            candidate &= change > FROZEN_POA_CHANGE
        count = int(candidate.sum())
        if count:
            frozen[col] = count
    if frozen:
        return CheckResult(
            "frozen_sensor", FLAGGED, sum(frozen.values()),
            "constant >= 1 h / 12 readings in daylight while POA changed: "
            + ", ".join(f"{c}={n}" for c, n in frozen.items()),
            {"frozen": frozen},
        ), frame
    return CheckResult("frozen_sensor", OK, 0, "no frozen sensors", {"frozen": {}}), frame


def check_physical_limits(frame: pd.DataFrame, cfg: SiteConfig) -> tuple[CheckResult, pd.DataFrame]:
    if cfg.ac_capacity_kw:
        power_limit, limit_txt = AC_POWER_LIMIT_FACTOR * cfg.ac_capacity_kw, f"{AC_POWER_LIMIT_FACTOR:g} x AC capacity"
    else:
        power_limit, limit_txt = POWER_LIMIT_FACTOR * cfg.capacity_kw, f"{POWER_LIMIT_FACTOR:g} x capacity"
    over_power = int((frame["ac_power_kw"] > power_limit).sum()) if "ac_power_kw" in frame else 0
    if "poa_irradiance_w_m2" in frame:
        poa = frame["poa_irradiance_w_m2"]
        over_poa = int(((poa > POA_MAX_W_M2) | (poa < POA_MIN_W_M2)).sum())
    else:
        over_poa = 0
    data = {"over_limit_power": over_power, "over_limit_poa": over_poa}
    if over_power or over_poa:
        parts = []
        if over_power:
            parts.append(f"{over_power} ac_power_kw > {limit_txt} ({power_limit:g} kW)")
        if over_poa:
            parts.append(f"{over_poa} poa outside [{POA_MIN_W_M2:g}, {POA_MAX_W_M2:g}]")
        return CheckResult("physical_limits", FLAGGED, over_power + over_poa, "; ".join(parts), data), frame
    return CheckResult("physical_limits", OK, 0, "within limits", data), frame


def check_dead_channels(frame: pd.DataFrame, cfg: SiteConfig) -> tuple[CheckResult, pd.DataFrame]:
    channels = per_unit_power_columns(frame, cfg)
    if "ac_power_kw" not in frame or not channels:
        return CheckResult("dead_channel", OK, 0, "no per-unit channels to check", {"dead": []}), frame
    producing = frame["ac_power_kw"] > DEAD_CHANNEL_SITE_KW
    n_producing = int(producing.sum())
    if not n_producing:
        return CheckResult("dead_channel", OK, 0, "site not producing; skipped", {"dead": []}), frame
    dead = []
    for col in channels:
        values = frame.loc[producing, col]
        if values.notna().sum() == 0 or values.max() < DEAD_CHANNEL_MAX_KW:
            dead.append(col)
    if dead:
        return CheckResult(
            "dead_channel", FLAGGED, n_producing * len(dead),
            f"~0 kW while site > {DEAD_CHANNEL_SITE_KW:g} kW: {', '.join(dead)}", {"dead": dead},
        ), frame
    return CheckResult("dead_channel", OK, 0, "all per-unit channels active", {"dead": []}), frame


COVERAGE_DAYLIGHT_MARGIN_H = 1.0   # shrink the daylight window by 1 h at each end (absorbs clock/DST offsets)


def clock_offset_hours(cfg: SiteConfig, day: pd.Timestamp) -> float:
    """Site clock offset from UTC: from cfg.timezone if set, else the standard offset round(longitude / 15)."""
    if cfg.timezone:
        try:
            return pd.Timestamp(day).tz_localize(cfg.timezone).utcoffset().total_seconds() / 3600.0
        except Exception:  # noqa: BLE001 - unknown zone name: fall back to longitude
            pass
    return float(round(cfg.longitude / 15.0))


def daylight_window(cfg: SiteConfig, day: pd.Timestamp) -> tuple[float, float]:
    """(start, end) in local clock hours of the period with the sun above the horizon (pvlib solar geometry)."""
    from pvlib.solarposition import declination_spencer71, equation_of_time_spencer71

    doy = pd.Timestamp(day).day_of_year
    decl = float(declination_spencer71(doy))
    lat = np.radians(cfg.latitude)
    cos_w0 = float(np.clip(-np.tan(lat) * np.tan(decl), -1.0, 1.0))
    half_day_h = np.degrees(np.arccos(cos_w0)) / 15.0
    noon_utc = 12.0 - cfg.longitude / 15.0 - float(equation_of_time_spencer71(doy)) / 60.0
    noon_local = noon_utc + clock_offset_hours(cfg, day)
    return noon_local - half_day_h, noon_local + half_day_h


def check_coverage(frame: pd.DataFrame, cfg: SiteConfig, interval_s: float | None) -> tuple[CheckResult, pd.DataFrame]:
    """Share of expected readings present while the sun is up (core daylight window).

    Measured against daylight rather than 24 h, so loggers that only record in daylight are not
    penalised; the window is shrunk by 1 h at each end to tolerate clock/DST offsets.
    """
    if not interval_s:
        return CheckResult("coverage", FAILED, 0, "unknown interval", {"power_pct": 0.0, "poa_pct": 0.0}), frame
    in_window = pd.Series(True, index=frame.index)
    window_h = 24.0
    expected = 86400.0 / interval_s
    if "timestamp" in frame and frame["timestamp"].notna().any():
        day = frame["timestamp"].dropna().iloc[0].normalize()
        start, end = daylight_window(cfg, day)
        start, end = start + COVERAGE_DAYLIGHT_MARGIN_H, end - COVERAGE_DAYLIGHT_MARGIN_H
        if end - start >= 1.0:
            clock_h = (frame["timestamp"] - day).dt.total_seconds() / 3600.0
            in_window = (clock_h >= start) & (clock_h < end)
            window_h = end - start
            slots_h = np.arange(0.0, 86400.0, interval_s) / 3600.0       # nominal reading slots of the day
            expected = float(((slots_h >= start) & (slots_h < end)).sum())
    n_power = int(frame.loc[in_window, "ac_power_kw"].notna().sum()) if "ac_power_kw" in frame else 0
    n_poa = int(frame.loc[in_window, "poa_irradiance_w_m2"].notna().sum()) if "poa_irradiance_w_m2" in frame else 0
    power_pct = min(100.0, 100.0 * n_power / expected)
    poa_pct = min(100.0, 100.0 * n_poa / expected)
    data = {"power_pct": round(power_pct, 2), "poa_pct": round(poa_pct, 2), "window_h": round(window_h, 2)}
    if power_pct < COVERAGE_MIN_PCT or poa_pct < COVERAGE_MIN_PCT:
        missing = int(round(expected - min(n_power, n_poa)))
        return CheckResult(
            "coverage", FLAGGED, max(missing, 0),
            f"daylight coverage power {power_pct:.1f}%, poa {poa_pct:.1f}% (< {COVERAGE_MIN_PCT:g}%)", data,
        ), frame
    return CheckResult("coverage", OK, 0, f"daylight coverage power {power_pct:.1f}%, poa {poa_pct:.1f}%", data), frame
