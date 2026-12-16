"""Daily model features.

Two feature sets (chosen with `model.feature_set` in the site config or `--feature-set` on the CLI):

* basic     - the original six features (irradiation, temperatures, wind, day-of-year sin/cos).
* extended  - basic plus physics-based and history-based features:
    clearsky_poa_kwh_m2        clear-sky plane-of-array irradiation for the site and day (pvlib, Ineichen)
    clear_sky_index            measured POA irradiation / clear-sky POA irradiation (1 = cloudless day)
    max_solar_elevation_deg    highest sun elevation of the day
    day_length_h               hours with the sun above the horizon
    poa_temp_corrected_kwh_m2  POA x (1 + gamma x (T_cell - 25)), gamma = -0.004 /degC
    pr_lag1                    performance ratio of the most recent earlier usable day
    pr_roll7                   mean performance ratio of usable days in the 7 days before
    month_sin, month_cos       cyclical month
* extended_no_lag - extended without the two lagged performance-ratio features (ablation).

Every history feature uses only days strictly before the day it describes (no leakage), and
outage / excluded days never feed the lags.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

BASIC_FEATURES = [
    "poa_irradiation_kwh_m2", "ambient_daylight_mean_c", "module_daylight_mean_c",
    "wind_daylight_mean_m_s", "doy_sin", "doy_cos",
]
SOLAR_FEATURES = ["clearsky_poa_kwh_m2", "clear_sky_index", "max_solar_elevation_deg", "day_length_h"]
TEMP_FEATURES = ["poa_temp_corrected_kwh_m2"]
LAG_FEATURES = ["pr_lag1", "pr_roll7"]
CALENDAR_FEATURES = ["month_sin", "month_cos"]

FEATURE_SETS = {
    "basic": BASIC_FEATURES,
    "extended": BASIC_FEATURES + SOLAR_FEATURES + TEMP_FEATURES + LAG_FEATURES + CALENDAR_FEATURES,
    "extended_no_lag": BASIC_FEATURES + SOLAR_FEATURES + TEMP_FEATURES + CALENDAR_FEATURES,
}
DEFAULT_FEATURE_SET = "basic"

DEFAULT_TIMEZONE = "Etc/GMT+7"   # UTC-7 all year (no DST), as found by the timezone check for 1283
GAMMA_PER_C = -0.004             # power temperature coefficient of crystalline silicon
NOCT_C = 45.0                    # nominal operating cell temperature for the fallback estimate
PR_FALLBACK = 0.85               # prior PR used before any usable day exists (same as the cold-start model)
STEP_MIN = 5                     # time step of the clear-sky / sun-position integration


def feature_list(feature_set: str) -> list[str]:
    if feature_set not in FEATURE_SETS:
        raise ValueError(f"feature_set must be one of {sorted(FEATURE_SETS)}, got {feature_set!r}")
    return list(FEATURE_SETS[feature_set])


# ---------------------------------------------------------------- calendar

def add_calendar(df: pd.DataFrame) -> pd.DataFrame:
    doy = df["date"].dt.day_of_year
    month = df["date"].dt.month
    df["doy_sin"] = np.sin(2 * np.pi * doy / 365.25)
    df["doy_cos"] = np.cos(2 * np.pi * doy / 365.25)
    df["month_sin"] = np.sin(2 * np.pi * (month - 1) / 12)
    df["month_cos"] = np.cos(2 * np.pi * (month - 1) / 12)
    return df


# ---------------------------------------------------------------- sun / clear sky

def solar_daily(dates, latitude: float, longitude: float, tilt_deg: float | None = None,
                azimuth_deg: float | None = None, timezone: str | None = None) -> pd.DataFrame:
    """Per local day: clear-sky POA (or GHI when tilt is unknown) in kWh/m2, max sun elevation, day length.

    Uses pvlib's Ineichen clear-sky model (Linke turbidity climatology, altitude looked up from lat/lon)
    on a 5-minute grid in the site's local standard time.
    """
    import pvlib

    tz = timezone or DEFAULT_TIMEZONE
    days = pd.DatetimeIndex(pd.to_datetime(pd.Series(dates)).dt.normalize().unique()).sort_values()
    if len(days) == 0:
        return pd.DataFrame(columns=["date"] + SOLAR_FEATURES[:1] + SOLAR_FEATURES[2:])
    times = pd.date_range(days.min(), days.max() + pd.Timedelta(days=1), freq=f"{STEP_MIN}min",
                          inclusive="left", tz=tz)
    loc = pvlib.location.Location(latitude, longitude, tz=tz)
    sp = loc.get_solarposition(times)
    cs = loc.get_clearsky(times, model="ineichen", solar_position=sp)
    if tilt_deg is not None and azimuth_deg is not None:
        poa = pvlib.irradiance.get_total_irradiance(
            tilt_deg, azimuth_deg, sp["apparent_zenith"], sp["azimuth"],
            cs["dni"], cs["ghi"], cs["dhi"], albedo=0.2, model="isotropic")["poa_global"]
    else:
        poa = cs["ghi"]
    step_h = STEP_MIN / 60.0
    frame = pd.DataFrame({
        "cs": poa.fillna(0).clip(lower=0).to_numpy() * step_h / 1000.0,
        "elev": sp["elevation"].to_numpy(),
        "up": (sp["elevation"] > 0).to_numpy() * step_h,
    }, index=times.tz_localize(None).normalize())
    g = frame.groupby(level=0)
    out = pd.DataFrame({
        "clearsky_poa_kwh_m2": g["cs"].sum(),
        "max_solar_elevation_deg": g["elev"].max(),
        "day_length_h": g["up"].sum(),
    })
    out.index.name = "date"
    return out.reset_index()


def add_solar(df: pd.DataFrame, latitude: float, longitude: float, tilt_deg: float | None = None,
              azimuth_deg: float | None = None, timezone: str | None = None) -> pd.DataFrame:
    sol = solar_daily(df["date"], latitude, longitude, tilt_deg, azimuth_deg, timezone)
    key = df["date"].dt.normalize()
    for col in ("clearsky_poa_kwh_m2", "max_solar_elevation_deg", "day_length_h"):
        df[col] = key.map(sol.set_index("date")[col]).to_numpy(dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        df["clear_sky_index"] = df["poa_irradiation_kwh_m2"] / df["clearsky_poa_kwh_m2"]
    return df


# ---------------------------------------------------------------- temperature

def cell_temperature(df: pd.DataFrame) -> pd.Series:
    """Measured module temperature where present; otherwise a NOCT estimate from ambient and mean POA."""
    module = df["module_daylight_mean_c"] if "module_daylight_mean_c" in df else pd.Series(np.nan, index=df.index)
    ambient = df["ambient_daylight_mean_c"] if "ambient_daylight_mean_c" in df else pd.Series(np.nan, index=df.index)
    hours = df["day_length_h"] if "day_length_h" in df else pd.Series(12.0, index=df.index)
    mean_poa_w_m2 = df["poa_irradiation_kwh_m2"] * 1000.0 / hours.where(hours > 0)
    noct = ambient + (NOCT_C - 20.0) / 800.0 * mean_poa_w_m2
    return module.where(module.notna(), noct)


def add_temperature(df: pd.DataFrame, gamma: float = GAMMA_PER_C) -> pd.DataFrame:
    df["poa_temp_corrected_kwh_m2"] = df["poa_irradiation_kwh_m2"] * (1 + gamma * (cell_temperature(df) - 25.0))
    return df


# ---------------------------------------------------------------- lagged performance ratio

def add_lagged_pr(df: pd.DataFrame, capacity_kw: float | None = None, fallback: float = PR_FALLBACK) -> pd.DataFrame:
    """pr_lag1 / pr_roll7 from earlier usable days only.

    PR on non-usable days (outage, excluded) is set to NaN before lagging, so faults never feed the lags.
    pr_lag1 is the PR of the most recent earlier usable day; pr_roll7 is the mean PR of usable days within
    the 7 calendar days before (carried forward over longer gaps). Before the first usable day both use
    `fallback`.
    """
    d = df.sort_values("date")
    if "performance_ratio" in d and d["performance_ratio"].notna().any():
        pr = d["performance_ratio"].astype(float)
    elif capacity_kw:
        with np.errstate(divide="ignore", invalid="ignore"):
            pr = d["energy_kwh"] / (d["poa_irradiation_kwh_m2"] * capacity_kw)
    else:
        pr = pd.Series(np.nan, index=d.index)
    valid = (d["day_label"] == "usable") if "day_label" in d else pd.Series(True, index=d.index)
    pr = pr.where(valid & np.isfinite(pr))

    # work on a continuous calendar so "7 days" means 7 calendar days
    series = pd.Series(pr.to_numpy(), index=pd.DatetimeIndex(d["date"]))
    series = series.groupby(level=0).mean()
    cal = series.reindex(pd.date_range(series.index.min(), series.index.max(), freq="D"))
    past = cal.shift(1)                                   # strictly before the day
    lag1 = past.ffill().fillna(fallback)
    roll7 = past.rolling(7, min_periods=1).mean().ffill().fillna(fallback)
    df["pr_lag1"] = df["date"].map(lag1).to_numpy(dtype=float)
    df["pr_roll7"] = df["date"].map(roll7).to_numpy(dtype=float)
    return df


# ---------------------------------------------------------------- all together

def add_extended_features(df: pd.DataFrame, latitude: float, longitude: float, capacity_kw: float | None = None,
                          tilt_deg: float | None = None, azimuth_deg: float | None = None,
                          timezone: str | None = None) -> pd.DataFrame:
    df = add_calendar(df)
    df = add_solar(df, latitude, longitude, tilt_deg, azimuth_deg, timezone)
    df = add_temperature(df)
    df = add_lagged_pr(df, capacity_kw)
    return df
