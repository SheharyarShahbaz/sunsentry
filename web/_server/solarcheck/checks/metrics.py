"""Per-day energy and weather metrics, computed on the checked (fixed) frame."""

from __future__ import annotations

import numpy as np
import pandas as pd

from ..config import SiteConfig

DAYLIGHT_POA_W_M2 = 20.0


def _mean_or_nan(s: pd.Series) -> float:
    return float(s.mean()) if s.notna().any() else np.nan


def compute_day_metrics(frame: pd.DataFrame, cfg: SiteConfig, interval_s: float | None) -> dict:
    hours = (interval_s or np.nan) / 3600.0
    out: dict = {"readings": int(len(frame))}

    if "ac_power_kw" in frame:
        p = frame["ac_power_kw"]
        out["energy_kwh"] = float(p.clip(lower=0).sum() * hours)
        out["night_draw_kwh"] = float(p.clip(upper=0).sum() * hours)
        out["peak_power_kw"] = float(p.max()) if p.notna().any() else np.nan
    else:
        out.update(energy_kwh=np.nan, night_draw_kwh=np.nan, peak_power_kw=np.nan)

    if "poa_irradiance_w_m2" in frame:
        poa = frame["poa_irradiance_w_m2"]
        poa_pos = poa.clip(lower=0)
        out["poa_irradiation_kwh_m2"] = float(poa_pos.sum() * hours / 1000.0)
        daylight = poa > DAYLIGHT_POA_W_M2
        # irradiance-weighted centre of the day, in naive local clock hours (for timezone detection)
        if "timestamp" in frame and poa_pos.sum() > 0:
            ts = frame["timestamp"]
            clock_h = ts.dt.hour + ts.dt.minute / 60 + ts.dt.second / 3600
            out["poa_centre_hour"] = float((poa_pos * clock_h).sum() / poa_pos.sum())
        else:
            out["poa_centre_hour"] = np.nan
    else:
        out.update(poa_irradiation_kwh_m2=np.nan, poa_centre_hour=np.nan)
        daylight = pd.Series(False, index=frame.index)

    for col, key in (("ambient_temp_c", "ambient_daylight_mean_c"),
                     ("module_temp_c", "module_daylight_mean_c"),
                     ("wind_m_s", "wind_daylight_mean_m_s")):
        out[key] = _mean_or_nan(frame.loc[daylight, col]) if col in frame else np.nan

    irr = out["poa_irradiation_kwh_m2"]
    out["performance_ratio"] = (
        float(out["energy_kwh"] / (irr * cfg.capacity_kw)) if irr and irr > 0 and pd.notna(out["energy_kwh"]) else np.nan
    )
    return out
