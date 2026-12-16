"""Daily performance alerts from actual / expected energy, plus an evaluation of the alert rules.

Thresholds are calibrated WITHOUT the evaluation year: the main model (random forest) is trained on the
evaluation year and predicts the earlier year(s) (a reverse fold); the warning threshold is the 2.5th
percentile of actual/expected on those earlier usable days.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from . import models as m

CRITICAL_THRESHOLD = 0.5
WARNING_PERCENTILE = 2.5
SUSTAINED_RATIO = 0.9
SUSTAINED_DAYS = 5
SNOW_MODULE_TEMP_C = 2.0
MAIN_MODEL = "random_forest"
SIM_SCALES = (0.9, 0.8, 0.7, 0.5)
SIM_FRACTION = 0.30
SIM_SEED = 42
SOILING_WINDOW_DAYS = 60
SOILING_RAMP_DAYS = 30
SOILING_MAX_LOSS = 0.15

NONE, WARNING, CRITICAL, DATA_QUALITY = "none", "warning", "critical", "data_quality"


# ---------------------------------------------------------------- calibration

THRESHOLD_MODES = ("global", "seasonal")
DEFAULT_THRESHOLD_MODE = "global"   # seasonal tested worse on 2014 (more winter false alarms)
SEASON_MIN_DAYS = 30


@dataclass
class Calibration:
    warning_threshold: float               # global warning threshold
    critical_threshold: float
    calibration_days: int
    calibration_years: list[int]
    model_train_years: list[int]
    predictions: pd.DataFrame  # reverse-fold predictions for the calibration years (all days with features)
    seasonal: dict = None      # season -> {"threshold", "days", "fallback"}
    basis: str = "calibrated"  # or DEFAULT_BASIS when there is no history to calibrate on


DEFAULT_WARNING_THRESHOLD = 0.8
DEFAULT_BASIS = "default threshold, no history"
_PRED_COLUMNS = ["date", "day_label", "actual_kwh", "expected_kwh", "ratio"]


def default_calibration(reason: str = "") -> Calibration:
    """No earlier year to calibrate on: fixed 0.8 warning / 0.5 critical."""
    seasonal = {s: {"threshold": DEFAULT_WARNING_THRESHOLD, "days": 0, "fallback": True}
                for s in ("DJF", "MAM", "JJA", "SON")}
    return Calibration(
        warning_threshold=DEFAULT_WARNING_THRESHOLD, critical_threshold=CRITICAL_THRESHOLD,
        calibration_days=0, calibration_years=[], model_train_years=[],
        predictions=pd.DataFrame(columns=_PRED_COLUMNS), seasonal=seasonal,
        basis=DEFAULT_BASIS + (f" ({reason})" if reason else ""),
    )


def seasonal_thresholds(ratios: pd.DataFrame, eval_year: int, global_threshold: float,
                        min_days: int = SEASON_MIN_DAYS) -> dict:
    """Per-season 2.5th percentile of ratios >= critical; falls back to global if a season has < min_days."""
    years = set(pd.to_datetime(ratios["date"]).dt.year)
    assert eval_year not in years, f"calibration must not use {eval_year} data"
    r = ratios.copy()
    r["season"] = pd.to_datetime(r["date"]).dt.month.map(m.SEASONS)
    r = r[r["ratio"].replace([np.inf, -np.inf], np.nan).notna() & (r["ratio"] >= CRITICAL_THRESHOLD)]
    out = {}
    for season in ("DJF", "MAM", "JJA", "SON"):
        values = r.loc[r["season"] == season, "ratio"]
        if len(values) < min_days:
            out[season] = {"threshold": global_threshold, "days": int(len(values)), "fallback": True}
        else:
            out[season] = {"threshold": float(np.percentile(values, WARNING_PERCENTILE)),
                           "days": int(len(values)), "fallback": False}
    return out


def threshold_from_ratios(ratios: pd.DataFrame, eval_year: int) -> float:
    """2.5th percentile of actual/expected on 'normal' days (ratio >= the critical line).

    Days already below the critical threshold are faults, not normal behaviour, so they do not
    define the warning level. Refuses any row from the evaluation year.
    """
    years = set(pd.to_datetime(ratios["date"]).dt.year)
    assert eval_year not in years, f"calibration must not use {eval_year} data"
    values = ratios["ratio"].replace([np.inf, -np.inf], np.nan).dropna()
    values = values[values >= CRITICAL_THRESHOLD]
    return float(np.percentile(values, WARNING_PERCENTILE))


def calibrate(df: pd.DataFrame, eval_year: int, features: list[str] | None = None,
              allow_default: bool = True) -> Calibration:
    """Reverse fold: train the main model on eval_year usable days, predict the earlier years.

    Without an earlier year (or without enough normal days in it) this falls back to the default
    0.8 / 0.5 thresholds when allow_default is True, and raises ValueError otherwise.
    """
    try:
        features = features or m.select_features(df)[0]
    except m.NoTrainingDataError as exc:
        if allow_default:
            return default_calibration(str(exc))
        raise
    usable = m.usable_rows(df, features)
    train = usable[usable["date"].dt.year == eval_year]
    target = df[(df["date"].dt.year < eval_year) & m.has_features(df, features)].copy()
    if train.empty or target.empty:
        if allow_default:
            return default_calibration(f"no usable days before {eval_year}" if target.empty
                                       else f"no usable days in {eval_year}")
        raise ValueError("Need usable days in the evaluation year and feature days before it")
    model = m.model_factories(0.0, features)[MAIN_MODEL]().fit(train)
    target["expected_kwh"] = model.predict(target)
    with np.errstate(divide="ignore", invalid="ignore"):
        target["ratio"] = target[m.TARGET] / target["expected_kwh"]
    usable_cal = target[target["day_label"] == "usable"][["date", "ratio"]]
    normal = usable_cal["ratio"].replace([np.inf, -np.inf], np.nan) >= CRITICAL_THRESHOLD
    if normal.sum() < 2:
        if allow_default:
            return default_calibration(f"too few normal days before {eval_year}")
        raise ValueError(f"Too few normal usable days before {eval_year} to calibrate")
    warning = threshold_from_ratios(usable_cal, eval_year)
    cal_rows = usable_cal[usable_cal["ratio"] >= CRITICAL_THRESHOLD]
    preds = pd.DataFrame({
        "date": target["date"].dt.date.to_numpy(),
        "day_label": target["day_label"].to_numpy(),
        "actual_kwh": target[m.TARGET].to_numpy(dtype=float),
        "expected_kwh": target["expected_kwh"].to_numpy(dtype=float),
        "ratio": target["ratio"].to_numpy(dtype=float),
    })
    return Calibration(
        warning_threshold=warning,
        critical_threshold=CRITICAL_THRESHOLD,
        calibration_days=int(len(cal_rows)),
        calibration_years=sorted(set(cal_rows["date"].dt.year)),
        model_train_years=sorted(set(train["date"].dt.year)),
        predictions=preds,
        seasonal=seasonal_thresholds(usable_cal, eval_year, warning),
    )


# ---------------------------------------------------------------- rules

def classify(ratio: float, day_label: str, warning: float, critical: float = CRITICAL_THRESHOLD) -> tuple[str, str]:
    """(severity, type) for one day."""
    if day_label == "excluded":
        return DATA_QUALITY, "data_quality"
    if ratio is None or pd.isna(ratio):
        return NONE, ""
    if ratio < critical:
        severity = CRITICAL
    elif ratio < warning:
        severity = WARNING
    else:
        return NONE, ""
    return severity, ("outage" if day_label == "outage" else "underperformance")


def sustained_flags(ratios, usable, threshold: float = SUSTAINED_RATIO, run: int = SUSTAINED_DAYS) -> list[bool]:
    """True on the day a run of `run` consecutive usable days with ratio < threshold completes.

    Non-usable days are skipped (they neither extend nor break a run); a usable day at or above the
    threshold resets the run. After an alert the counter restarts.
    """
    flags, count = [], 0
    for ratio, ok in zip(ratios, usable):
        flag = False
        if ok and pd.notna(ratio):
            if ratio < threshold:
                count += 1
                if count >= run:
                    flag, count = True, 0
            else:
                count = 0
        flags.append(flag)
    return flags


def warning_series(dates, warning: float | dict) -> np.ndarray:
    """Warning threshold per date. `warning` is one number (global) or {season: threshold}."""
    dates = pd.to_datetime(pd.Series(dates)).reset_index(drop=True)
    if isinstance(warning, dict):
        return dates.dt.month.map(lambda mo: warning[m.SEASONS[mo]]).to_numpy(dtype=float)
    return np.full(len(dates), float(warning))


def thresholds_for_mode(cal: Calibration, mode: str) -> float | dict:
    if mode not in THRESHOLD_MODES:
        raise ValueError(f"threshold_mode must be one of {THRESHOLD_MODES}, got {mode!r}")
    if mode == "global":
        return cal.warning_threshold
    return {s: v["threshold"] for s, v in cal.seasonal.items()}


def build_alerts(predictions: pd.DataFrame, daily: pd.DataFrame, warning: float | dict) -> pd.DataFrame:
    """predictions: date, day_label, actual_kwh, expected_kwh, ratio (all days with features).

    warning: one global threshold, or {season: threshold} for seasonal mode.
    """
    p = predictions.copy()
    p["date"] = pd.to_datetime(p["date"])
    p = p.sort_values("date").reset_index(drop=True)
    module = daily.assign(date=pd.to_datetime(daily["date"])).set_index("date")["module_daylight_mean_c"]
    p["module_daylight_mean_c"] = p["date"].map(module)
    p["warning_threshold"] = warning_series(p["date"], warning)

    severities, types, notes = [], [], []
    for row in p.itertuples():
        sev, typ = classify(row.ratio, row.day_label, row.warning_threshold)
        note = []
        if pd.notna(row.module_daylight_mean_c) and row.module_daylight_mean_c < SNOW_MODULE_TEMP_C and sev in (WARNING, CRITICAL):
            note.append("possible snow")
        severities.append(sev)
        types.append(typ)
        notes.append(note)

    sustained = sustained_flags(p["ratio"], p["day_label"] == "usable")
    for i, flag in enumerate(sustained):
        if not flag:
            continue
        msg = f"sustained underperformance ({SUSTAINED_DAYS} usable days < {SUSTAINED_RATIO:g})"
        if severities[i] == NONE:
            severities[i], types[i] = WARNING, "sustained_underperformance"
        notes[i].append(msg)
    p["severity"] = severities
    p["type"] = types
    p["note"] = ["; ".join(n) for n in notes]
    p["sustained"] = sustained
    p["date"] = p["date"].dt.date
    return p[["date", "day_label", "actual_kwh", "expected_kwh", "ratio", "warning_threshold",
              "severity", "type", "note", "sustained"]]


# ---------------------------------------------------------------- evaluation helpers

def season(month: int) -> str:
    return m.SEASONS[month]


def apply_scaling(ratios: pd.Series, scale: float, fraction: float = SIM_FRACTION, seed: int = SIM_SEED):
    """Multiply a random `fraction` of days by `scale`. Returns (new_ratios, sampled_mask)."""
    rng = np.random.default_rng(seed)
    n = int(round(len(ratios) * fraction))
    idx = rng.choice(len(ratios), size=n, replace=False)
    mask = np.zeros(len(ratios), dtype=bool)
    mask[idx] = True
    out = ratios.to_numpy(dtype=float).copy()
    out[mask] *= scale
    return pd.Series(out, index=ratios.index), pd.Series(mask, index=ratios.index)


def simulate_soiling(dates: pd.Series, ratios: pd.Series, year: int, seed: int = SIM_SEED):
    """Linear loss 0 -> 15% over 30 days, then held, inside a random 60-day window of `year`.

    Returns (start_date, days_to_first_sustained_alert or None).
    """
    rng = np.random.default_rng(seed)
    first = pd.Timestamp(f"{year}-01-01")
    last_start = pd.Timestamp(f"{year}-12-31") - pd.Timedelta(days=SOILING_WINDOW_DAYS - 1)
    start = first + pd.Timedelta(days=int(rng.integers(0, (last_start - first).days + 1)))
    dates = pd.to_datetime(dates).reset_index(drop=True)
    t = (dates - start).dt.days
    in_window = (t >= 0) & (t < SOILING_WINDOW_DAYS)
    loss = np.where(in_window, SOILING_MAX_LOSS * np.minimum(t.clip(lower=0), SOILING_RAMP_DAYS) / SOILING_RAMP_DAYS, 0.0)
    soiled = ratios.reset_index(drop=True).to_numpy(dtype=float) * (1 - loss)
    flags = sustained_flags(soiled, [True] * len(soiled))
    for flag, day_offset, inside in zip(flags, t, in_window):
        if flag and inside:
            return start.date(), int(day_offset)
    return start.date(), None


def evaluate_alerts(alerts: pd.DataFrame, warning: float | dict, eval_year: int) -> tuple[pd.DataFrame, dict]:
    a = alerts.copy()
    a["date"] = pd.to_datetime(a["date"])
    a["year"] = a["date"].dt.year
    alerting = a["severity"].isin([WARNING, CRITICAL])
    rows: list[dict] = []
    summary: dict = {}

    # a) recall on labelled outage days
    out = a[a["day_label"] == "outage"]
    for label, g in [("all", out)] + [(str(y), gg) for y, gg in out.groupby("year")]:
        caught = g["severity"].isin([WARNING, CRITICAL])
        crit = g["severity"] == CRITICAL
        recall = float(caught.mean()) if len(g) else float("nan")
        crit_share = float(crit.mean()) if len(g) else float("nan")
        rows += [
            {"section": "a_outage_recall", "group": label, "metric": "outage_days", "value": len(g)},
            {"section": "a_outage_recall", "group": label, "metric": "recall", "value": recall},
            {"section": "a_outage_recall", "group": label, "metric": "share_critical", "value": crit_share},
        ]
        summary[f"recall_{label}"] = (len(g), int(caught.sum()), recall, crit_share)

    # b) false alarms on eval-year usable days
    usable_y = a[(a["day_label"] == "usable") & (a["year"] == eval_year)]
    fa = usable_y["severity"].isin([WARNING, CRITICAL])
    rows.append({"section": "b_false_alarms", "group": "all", "metric": "rate", "value": float(fa.mean())})
    rows.append({"section": "b_false_alarms", "group": "all", "metric": "days", "value": len(usable_y)})
    summary["false_alarm_all"] = (len(usable_y), int(fa.sum()), float(fa.mean()))
    for s in ("DJF", "MAM", "JJA", "SON"):
        g = usable_y[usable_y["date"].dt.month.map(season) == s]
        gfa = g["severity"].isin([WARNING, CRITICAL])
        rate = float(gfa.mean()) if len(g) else float("nan")
        rows.append({"section": "b_false_alarms", "group": s, "metric": "rate", "value": rate})
        rows.append({"section": "b_false_alarms", "group": s, "metric": "days", "value": len(g)})
        summary[f"false_alarm_{s}"] = (len(g), int(gfa.sum()), rate)

    # c) simulated faults on eval-year usable days
    base = usable_y.reset_index(drop=True)
    base_warning = pd.Series(warning_series(base["date"], warning))
    base_season = base["date"].dt.month.map(season)
    for s in SIM_SCALES:
        scaled, mask = apply_scaling(base["ratio"], s)
        hit = scaled < base_warning
        detected = float(hit[mask].mean())
        rows.append({"section": "c_simulated_faults", "group": f"scale_{s:g}", "metric": "detection_rate", "value": detected})
        rows.append({"section": "c_simulated_faults", "group": f"scale_{s:g}", "metric": "days", "value": int(mask.sum())})
        summary[f"sim_{s:g}"] = (int(mask.sum()), detected)
        for sea in ("DJF", "MAM", "JJA", "SON"):
            sel = mask & (base_season == sea)
            rate = float(hit[sel].mean()) if sel.any() else float("nan")
            rows.append({"section": "c_simulated_faults", "group": f"scale_{s:g}_{sea}", "metric": "detection_rate", "value": rate})
            rows.append({"section": "c_simulated_faults", "group": f"scale_{s:g}_{sea}", "metric": "days", "value": int(sel.sum())})
            summary[f"sim_{s:g}_{sea}"] = (int(sel.sum()), rate)

    # d) simulated soiling
    start, days = simulate_soiling(base["date"], base["ratio"], eval_year)
    rows.append({"section": "d_soiling", "group": "window_start", "metric": "date", "value": str(start)})
    rows.append({"section": "d_soiling", "group": "detection", "metric": "days_to_first_sustained_alert",
                 "value": "not detected" if days is None else days})
    summary["soiling"] = (start, days)

    # sustained alerts in the real (unmodified) data, for context
    real_sustained = int(a.loc[a["year"] == eval_year, "sustained"].sum())
    rows.append({"section": "context", "group": str(eval_year), "metric": "real_sustained_alerts", "value": real_sustained})
    summary["real_sustained"] = real_sustained
    return pd.DataFrame(rows), summary
