"""Site-level unit detection: decide once per column (for the whole site) which unit it is stored in.

Standard units: power kW, temperature °C, wind m/s, POA irradiance W/m².
A unit declared in the config (`units:` mapping standard name -> unit) always wins; otherwise:
  * power:       site max > 20 x capacity_kw          -> W   (/1000)
  * temperature: site median > 200                    -> K   (-273.15)
  * wind:        source column name mentions mph/kmh  -> mph (x0.44704) / km/h (/3.6)
  * POA:         typical sunny-day max between 20 and 200 -> mW/cm² (x10)
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from ..config import SiteConfig
from .day import SENTINEL_VALUES, UNIT_FACTOR_THRESHOLD

# kind -> unit -> (scale, offset): standard = raw * scale + offset
CONVERSIONS: dict[str, dict[str, tuple[float, float]]] = {
    "power": {"kW": (1.0, 0.0), "W": (0.001, 0.0), "MW": (1000.0, 0.0)},
    "temperature": {"C": (1.0, 0.0), "K": (1.0, -273.15), "F": (5.0 / 9.0, -160.0 / 9.0)},
    "wind": {"m/s": (1.0, 0.0), "mph": (0.44704, 0.0), "km/h": (1.0 / 3.6, 0.0), "knots": (0.514444, 0.0)},
    "irradiance": {"W/m2": (1.0, 0.0), "mW/cm2": (10.0, 0.0), "kW/m2": (1000.0, 0.0)},
}
STANDARD_UNIT = {"power": "kW", "temperature": "C", "wind": "m/s", "irradiance": "W/m2"}
TEMP_KELVIN_MEDIAN = 200.0
POA_SMALL_UNIT_RANGE = (20.0, 200.0)
POA_SUNNY_DAY_QUANTILE = 0.9


def column_kind(std: str) -> str | None:
    if std == "ac_power_kw" or "power" in std:
        return "power"
    if std in ("ambient_temp_c", "module_temp_c"):
        return "temperature"
    if std == "wind_m_s":
        return "wind"
    if std == "poa_irradiance_w_m2":
        return "irradiance"
    return None


def _sources(cfg: SiteConfig) -> dict[str, str]:
    """standard name -> source column for every column whose unit we decide."""
    by_std = {std: src for src, std in cfg.column_mapping.items()}
    return {std: src for std, src in by_std.items() if column_kind(std) is not None}


def _entry(kind: str, unit: str, basis: str, **extra) -> dict:
    scale, offset = CONVERSIONS[kind][unit]
    return {"kind": kind, "unit": unit, "scale": scale, "offset": offset, "basis": basis, **extra}


def site_unit_profile(cfg: SiteConfig, files: list[tuple[date, Path]]) -> dict[str, dict]:
    """Scan all files once (relevant columns only) and decide each column's unit for the whole site."""
    sources = _sources(cfg)
    wanted = set(sources.values())
    maxima = {std: [] for std in sources}     # per-file maxima
    medians = {std: [] for std in sources}    # per-file medians
    for _day, path in files:
        df = pd.read_csv(path, usecols=lambda c: c in wanted)
        for std, src in sources.items():
            if src not in df:
                continue
            s = pd.to_numeric(df[src], errors="coerce")
            s = s.mask(s.isin(SENTINEL_VALUES)).dropna()
            if len(s):
                maxima[std].append(float(s.max()))
                medians[std].append(float(s.median()))

    declared = getattr(cfg, "units", None) or {}
    profile: dict[str, dict] = {}
    for std, src in sources.items():
        kind = column_kind(std)
        site_max = max(maxima[std]) if maxima[std] else None
        extra = {"site_max": site_max}
        if kind == "power":
            extra["threshold"] = UNIT_FACTOR_THRESHOLD * cfg.capacity_kw
        if std in declared:
            profile[std] = _entry(kind, declared[std], "config", **extra)
            continue
        unit = STANDARD_UNIT[kind]
        if kind == "power" and site_max is not None and site_max > extra["threshold"]:
            unit = "W"
        elif kind == "temperature" and medians[std] and float(np.median(medians[std])) > TEMP_KELVIN_MEDIAN:
            unit = "K"
        elif kind == "wind":
            name = src.lower()
            if "mph" in name:
                unit = "mph"
            elif any(tag in name for tag in ("kmh", "km_h", "kph")):
                unit = "km/h"
        elif kind == "irradiance" and maxima[std]:
            sunny_max = float(np.quantile(maxima[std], POA_SUNNY_DAY_QUANTILE))
            extra["sunny_day_max"] = sunny_max
            lo, hi = POA_SMALL_UNIT_RANGE
            if lo < sunny_max < hi:
                unit = "mW/cm2"
        profile[std] = _entry(kind, unit, "auto", **extra)
    return profile
