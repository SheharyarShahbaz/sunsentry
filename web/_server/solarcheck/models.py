"""Expected daily energy models and a leak-free expanding-window evaluation.

Training/evaluation rows are days labelled 'usable' in daily.csv. Target: energy_kwh.
Features are taken from what the site actually measures (see select_features): a feature whose
column is missing or empty on every usable day is dropped. POA irradiation is always required.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.linear_model import LinearRegression

from .features import BASIC_FEATURES, DEFAULT_FEATURE_SET, add_calendar, add_extended_features, feature_list

FEATURES = list(BASIC_FEATURES)   # the original ("basic") feature set
REQUIRED_FEATURE = "poa_irradiation_kwh_m2"
TARGET = "energy_kwh"
BASELINE = "baseline_7day"
SEASONS = {12: "DJF", 1: "DJF", 2: "DJF", 3: "MAM", 4: "MAM", 5: "MAM",
           6: "JJA", 7: "JJA", 8: "JJA", 9: "SON", 10: "SON", 11: "SON"}
COLDSTART_PR = 0.85


class NoTrainingDataError(ValueError):
    """Raised when a model cannot be trained or evaluated; the message says why."""


# ---------------------------------------------------------------- data

def load_daily(path: Path | str, site=None) -> pd.DataFrame:
    """Read daily.csv and add calendar features. With `site` (a SiteConfig) the extended features
    (sun position, clear-sky index, temperature-corrected POA, lagged PR) are added too."""
    df = pd.read_csv(path)
    df["date"] = pd.to_datetime(df["date"])
    df = add_calendar(df.sort_values("date").reset_index(drop=True))
    if site is not None:
        df = add_extended_features(df, site.latitude, site.longitude, site.capacity_kw,
                                   site.tilt_deg, site.azimuth_deg, site.timezone)
    return df


def select_features(df: pd.DataFrame, feature_set: str = DEFAULT_FEATURE_SET) -> tuple[list[str], list[str]]:
    """(features to use, features dropped). Drops a feature that is missing or all-NaN on usable days."""
    usable = df[(df["day_label"] == "usable") & df[TARGET].notna()] if "day_label" in df else df
    used, dropped = [], []
    for f in feature_list(feature_set):
        if f in usable.columns and usable[f].notna().any():
            used.append(f)
        else:
            dropped.append(f)
    if REQUIRED_FEATURE not in used:
        n_usable = len(usable)
        reason = (f"no usable days ({n_usable} rows labelled usable)" if n_usable == 0
                  else "the site has no POA irradiance data")
        raise NoTrainingDataError(f"Cannot build an expected-energy model: {reason}. "
                                  "An irradiance source (sensor or weather fallback) is required.")
    return used, dropped


def has_features(df: pd.DataFrame, features: list[str] | None = None) -> pd.Series:
    features = features or select_features(df)[0]
    return df[features].notna().all(axis=1) & df[TARGET].notna()


def usable_rows(df: pd.DataFrame, features: list[str] | None = None) -> pd.DataFrame:
    return df[(df["day_label"] == "usable") & has_features(df, features)]


# ---------------------------------------------------------------- models

def baseline_7day(history: pd.DataFrame, dates: pd.Series, window: int = 7) -> pd.Series:
    """Mean energy of the `window` most recent usable days strictly before each date (NaN if fewer exist)."""
    hist = history.sort_values("date")
    h_dates = hist["date"].to_numpy()
    h_energy = hist[TARGET].to_numpy(dtype=float)
    out = []
    for d in pd.to_datetime(dates).to_numpy():
        end = np.searchsorted(h_dates, d, side="left")  # strictly before d
        out.append(h_energy[end - window:end].mean() if end >= window else np.nan)
    return pd.Series(out, index=dates.index, dtype=float)


class PhysicsColdstart:
    """E = 0.85 x capacity_kw x H. Needs only the DC rating; nothing is fitted."""

    name = "physics_coldstart"

    def __init__(self, capacity_kw: float):
        self.capacity_kw = capacity_kw

    def fit(self, df: pd.DataFrame) -> "PhysicsColdstart":
        return self

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        return COLDSTART_PR * self.capacity_kw * df["poa_irradiation_kwh_m2"].to_numpy(dtype=float)


class PhysicsFitted:
    """E = k*H + k*gamma*H*(Tmod - 25), fitted by least squares (no intercept).

    Without module temperature it reduces to E = k*H (gamma = 0).
    """

    name = "physics_fitted"

    def __init__(self, use_temperature: bool = True):
        self.k: float | None = None
        self.gamma: float | None = None
        self.use_temperature = use_temperature

    def _design(self, df: pd.DataFrame) -> np.ndarray:
        h = df["poa_irradiation_kwh_m2"].to_numpy(dtype=float)
        if not self.use_temperature:
            return h[:, None]
        t = df["module_daylight_mean_c"].to_numpy(dtype=float)
        return np.column_stack([h, h * (t - 25.0)])

    def fit(self, df: pd.DataFrame) -> "PhysicsFitted":
        if self.use_temperature and ("module_daylight_mean_c" not in df or df["module_daylight_mean_c"].isna().all()):
            self.use_temperature = False
        coef, *_ = np.linalg.lstsq(self._design(df), df[TARGET].to_numpy(dtype=float), rcond=None)
        self.k = float(coef[0])
        self.gamma = float(coef[1] / coef[0]) if (self.use_temperature and coef[0]) else 0.0
        return self

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        coefs = np.array([self.k, self.k * self.gamma]) if self.use_temperature else np.array([self.k])
        return self._design(df) @ coefs


class SklearnModel:
    def __init__(self, name: str, estimator, features: list[str] | None = None):
        self.name = name
        self.estimator = estimator
        self.features = list(features or FEATURES)

    def fit(self, df: pd.DataFrame) -> "SklearnModel":
        self.estimator.fit(df[self.features].to_numpy(dtype=float), df[TARGET].to_numpy(dtype=float))
        return self

    def predict(self, df: pd.DataFrame) -> np.ndarray:
        return self.estimator.predict(df[self.features].to_numpy(dtype=float))


def model_factories(capacity_kw: float, features: list[str] | None = None) -> dict[str, Callable[[], object]]:
    features = list(features or FEATURES)
    use_temp = "module_daylight_mean_c" in features
    return {
        "physics_coldstart": lambda: PhysicsColdstart(capacity_kw),
        "physics_fitted": lambda: PhysicsFitted(use_temperature=use_temp),
        "linear_regression": lambda: SklearnModel("linear_regression", LinearRegression(), features),
        "random_forest": lambda: SklearnModel(
            "random_forest", RandomForestRegressor(n_estimators=300, random_state=42, n_jobs=-1), features),
        "hist_gradient_boosting": lambda: SklearnModel(
            "hist_gradient_boosting", HistGradientBoostingRegressor(random_state=42), features),
    }


# ---------------------------------------------------------------- metrics

def total_abs_error_pct(actual, pred) -> float:
    actual, pred = np.asarray(actual, float), np.asarray(pred, float)
    return float(np.abs(actual - pred).sum() / actual.sum() * 100.0)


def metrics(actual, pred) -> dict:
    actual, pred = np.asarray(actual, float), np.asarray(pred, float)
    err = actual - pred
    ss_tot = ((actual - actual.mean()) ** 2).sum()
    return {
        "total_abs_error_pct": total_abs_error_pct(actual, pred),
        "mae_kwh": float(np.abs(err).mean()),
        "rmse_kwh": float(np.sqrt((err ** 2).mean())),
        "r2": float(1 - (err ** 2).sum() / ss_tot) if ss_tot > 0 else float("nan"),
    }


# ---------------------------------------------------------------- evaluation

@dataclass
class Fold:
    month: pd.Period
    train_start: pd.Timestamp
    train_end: pd.Timestamp
    test_start: pd.Timestamp
    test_end: pd.Timestamp
    n_train: int
    n_test: int
    models: dict = field(default_factory=dict)  # name -> fitted model


@dataclass
class Evaluation:
    folds: list[Fold]
    test_predictions: pd.DataFrame   # date, actual, one column per model (incl. baseline), season
    comparison: pd.DataFrame
    best_model: str
    features: list[str] = field(default_factory=lambda: list(FEATURES))
    dropped_features: list[str] = field(default_factory=list)


def evaluate(df: pd.DataFrame, capacity_kw: float, eval_year: int, features: list[str] | None = None) -> Evaluation:
    """Expanding window: for each month of eval_year, train on usable days before the month's first day."""
    dropped: list[str] = []
    if features is None:
        features, dropped = select_features(df)
    usable = usable_rows(df, features)
    factories = model_factories(capacity_kw, features)
    folds: list[Fold] = []
    pieces = []
    for month in pd.period_range(f"{eval_year}-01", f"{eval_year}-12", freq="M"):
        start = month.start_time
        train = usable[usable["date"] < start]
        test = usable[usable["date"].dt.to_period("M") == month]
        if train.empty or test.empty:
            continue
        assert train["date"].max() < test["date"].min(), "expanding window leaked future data"
        fold = Fold(month, train["date"].min(), train["date"].max(), test["date"].min(), test["date"].max(),
                    len(train), len(test))
        pred = pd.DataFrame({"date": test["date"].to_numpy(), "actual": test[TARGET].to_numpy()})
        pred[BASELINE] = baseline_7day(usable, test["date"]).to_numpy()
        for name, make in factories.items():
            model = make().fit(train)
            fold.models[name] = model
            pred[name] = model.predict(test)
        folds.append(fold)
        pieces.append(pred)

    if not pieces:
        raise NoTrainingDataError(
            f"No {eval_year} month has usable test days with earlier usable training days "
            f"({len(usable)} usable days with features in total)"
        )
    preds = pd.concat(pieces, ignore_index=True)
    preds = preds[preds[BASELINE].notna()].reset_index(drop=True)   # same test days for every model
    if preds.empty:
        raise NoTrainingDataError(f"Too few usable days in {eval_year} to compute the 7-day baseline")
    preds["season"] = preds["date"].dt.month.map(SEASONS)

    names = [BASELINE] + list(factories)
    base_tae = total_abs_error_pct(preds["actual"], preds[BASELINE])
    rows = []
    for name in names:
        row = {"model": name, "test_days": len(preds), **metrics(preds["actual"], preds[name])}
        row["improvement_vs_baseline_pct"] = (base_tae - row["total_abs_error_pct"]) / base_tae * 100.0
        for season in ("DJF", "MAM", "JJA", "SON"):
            s = preds[preds["season"] == season]
            row[f"tae_pct_{season}"] = total_abs_error_pct(s["actual"], s[name]) if len(s) else float("nan")
        rows.append(row)
    comparison = pd.DataFrame(rows).sort_values("total_abs_error_pct").reset_index(drop=True)
    best = str(comparison.iloc[0]["model"])
    return Evaluation(folds, preds, comparison, best, list(features), dropped)


def _notes(days: pd.DataFrame, out: pd.DataFrame) -> list[str]:
    notes = []
    for label, note, ratio in zip(out["day_label"], days["note"].astype(object).where(days["note"].notna(), "").astype(str).to_numpy(), out["ratio"]):
        parts = [] if label == "usable" else [f"{label}"]
        if note:
            parts.append(note)
        if pd.notna(ratio) and ratio < 0.8:
            parts.append("below 80% of expected")
        notes.append("; ".join(parts))
    return notes


def predict_year(df: pd.DataFrame, evaluation: Evaluation, eval_year: int) -> pd.DataFrame:
    """Expected energy for every eval_year day that has features (any label), using that month's fold model."""
    features = evaluation.features
    usable = usable_rows(df, features)
    days = df[(df["date"].dt.year == eval_year) & has_features(df, features)].copy()
    folds = {f.month: f for f in evaluation.folds}
    best = evaluation.best_model
    expected = []
    for _, row in days.iterrows():
        fold = folds.get(row["date"].to_period("M"))
        if fold is None:
            expected.append(np.nan)
        elif best == BASELINE:
            expected.append(float(baseline_7day(usable, pd.Series([row["date"]])).iloc[0]))
        else:
            expected.append(float(fold.models[best].predict(row.to_frame().T)[0]))
    out = pd.DataFrame({
        "date": days["date"].dt.date.to_numpy(),
        "day_label": days["day_label"].to_numpy(),
        "actual_kwh": days[TARGET].to_numpy(dtype=float),
        "expected_kwh": expected,
    })
    with np.errstate(divide="ignore", invalid="ignore"):
        out["ratio"] = out["actual_kwh"] / out["expected_kwh"]
    out["note"] = _notes(days, out)
    out["model"] = best
    return out


def predict_coldstart(df: pd.DataFrame, capacity_kw: float, eval_year: int) -> pd.DataFrame:
    """No-history fallback: physics cold-start expected energy for every eval_year day with POA irradiation."""
    days = df[(df["date"].dt.year == eval_year) & df[REQUIRED_FEATURE].notna() & df[TARGET].notna()].copy()
    out = pd.DataFrame({
        "date": days["date"].dt.date.to_numpy(),
        "day_label": days["day_label"].to_numpy(),
        "actual_kwh": days[TARGET].to_numpy(dtype=float),
        "expected_kwh": PhysicsColdstart(capacity_kw).predict(days),
    })
    with np.errstate(divide="ignore", invalid="ignore"):
        out["ratio"] = out["actual_kwh"] / out["expected_kwh"]
    out["note"] = _notes(days, out)
    out["model"] = "physics_coldstart"
    return out


def fit_final(df: pd.DataFrame, best: str, capacity_kw: float, features: list[str] | None = None):
    features = features or select_features(df)[0]
    usable = usable_rows(df, features)
    if best == BASELINE:
        return None, usable
    return model_factories(capacity_kw, features)[best]().fit(usable), usable


def save_model(model, best: str, usable: pd.DataFrame, comparison: pd.DataFrame, out_dir: Path,
               features: list[str] | None = None, extra: dict | None = None) -> tuple[Path, Path]:
    features = list(features or FEATURES)
    model_path = out_dir / "model.joblib"
    meta_path = out_dir / "model.json"
    joblib.dump({"model": model, "name": best, "features": features}, model_path)
    best_rows = comparison[comparison["model"] == best]
    best_row = best_rows.iloc[0].to_dict() if len(best_rows) else {}
    meta = {
        "model": best,
        "features": features,
        "target": TARGET,
        "training_rows": int(len(usable)),
        "training_start": str(usable["date"].min().date()) if len(usable) else None,
        "training_end": str(usable["date"].max().date()) if len(usable) else None,
        "evaluation_metrics": {k: (float(v) if isinstance(v, (int, float, np.floating)) else v) for k, v in best_row.items()},
    }
    if isinstance(model, PhysicsFitted):
        meta["physics"] = {"k": model.k, "gamma": model.gamma}
    meta.update(extra or {})
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return model_path, meta_path
