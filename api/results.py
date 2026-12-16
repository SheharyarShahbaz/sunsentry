"""Turn a site's pipeline output folder into one JSON-friendly results dict for the dashboard.

Read-only: it only reads the CSV/JSON files the pipeline already wrote.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pandas as pd
import yaml


def _clean(value: Any) -> Any:
    """NaN/inf -> None so the result is valid JSON."""
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value


def _round(value: Any, digits: int = 2) -> Any:
    value = _clean(value)
    if isinstance(value, (int, float)) and value is not None:
        return round(float(value), digits)
    return value


def _eval_metric(ev: pd.DataFrame, section: str, group: str, metric: str, mode: str = "global") -> float | None:
    rows = ev[(ev["mode"] == mode) & (ev["section"] == section) & (ev["group"] == group) & (ev["metric"] == metric)]
    if rows.empty:
        return None
    try:
        return float(rows.iloc[0]["value"])
    except (TypeError, ValueError):
        return None


def site_info(config_path: Path | None) -> dict:
    if not config_path or not config_path.is_file():
        return {}
    raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    site = raw.get("site", {}) or {}
    data = raw.get("data", {}) or {}
    return {
        "system_id": site.get("system_id"),
        "name": site.get("name"),
        "latitude": site.get("latitude"),
        "longitude": site.get("longitude"),
        "capacity_kw": site.get("capacity_kw"),
        "tilt_deg": site.get("tilt_deg"),
        "azimuth_deg": site.get("azimuth_deg"),
        "years": data.get("years") or [],
    }


def build_results(out_dir: Path, config_path: Path | None = None, extra: dict | None = None) -> dict:
    """Collect everything the dashboard shows from one per-site output folder."""
    result: dict[str, Any] = {"site": site_info(config_path), "available": {}}
    if extra:
        result["site"].update({k: v for k, v in extra.items() if v is not None})

    # --- data quality (daily.csv) ---
    daily_path = out_dir / "daily.csv"
    if daily_path.is_file():
        daily = pd.read_csv(daily_path)
        labels = daily["day_label"].value_counts().to_dict() if "day_label" in daily else {}
        reasons: dict[str, int] = {}
        if "exclude_reason" in daily:
            for value in daily["exclude_reason"].dropna():
                for part in str(value).split(";"):
                    part = part.strip()
                    if part:
                        reasons[part] = reasons.get(part, 0) + 1
        result["quality"] = {
            "days": int(len(daily)),
            "first_day": str(daily["date"].min()) if len(daily) else None,
            "last_day": str(daily["date"].max()) if len(daily) else None,
            "usable": int(labels.get("usable", 0)),
            "outage": int(labels.get("outage", 0)),
            "excluded": int(labels.get("excluded", 0)),
            "exclude_reasons": sorted(
                ({"reason": k, "days": v} for k, v in reasons.items()), key=lambda r: -r["days"]
            ),
            "total_energy_mwh": _round(daily.get("energy_kwh", pd.Series(dtype=float)).sum() / 1000.0, 1),
            "mean_quality_score": _round(daily["quality_score"].mean(), 1) if "quality_score" in daily else None,
        }
        result["available"]["quality"] = True

    # --- model (model.json) ---
    model_path = out_dir / "model.json"
    if model_path.is_file():
        model = json.loads(model_path.read_text(encoding="utf-8"))
        metrics = model.get("evaluation_metrics", {}) or {}
        result["model"] = {
            "name": model.get("model"),
            "feature_set": model.get("feature_set"),
            "features": model.get("features", []),
            "dropped_features": model.get("dropped_features", []),
            "training_rows": model.get("training_rows"),
            "training_start": model.get("training_start"),
            "training_end": model.get("training_end"),
            "test_days": _round(metrics.get("test_days"), 0),
            "error_pct": _round(metrics.get("total_abs_error_pct")),
            "r2": _round(metrics.get("r2"), 3),
            "mae_kwh": _round(metrics.get("mae_kwh"), 1),
            "improvement_vs_baseline_pct": _round(metrics.get("improvement_vs_baseline_pct"), 1),
            "seasonal_error_pct": {
                s: _round(metrics.get(f"tae_pct_{s}")) for s in ("DJF", "MAM", "JJA", "SON")
            },
        }
        result["available"]["model"] = True

    # --- expected vs actual + alerts (alerts.csv covers every day; predictions.csv is the test year) ---
    alerts_path = out_dir / "alerts.csv"
    pred_path = out_dir / "predictions.csv"
    series_src = alerts_path if alerts_path.is_file() else (pred_path if pred_path.is_file() else None)
    if series_src is not None:
        df = pd.read_csv(series_src)
        series = []
        for row in df.itertuples(index=False):
            series.append({
                "date": str(row.date),
                "actual": _round(getattr(row, "actual_kwh", None), 1),
                "expected": _round(getattr(row, "expected_kwh", None), 1),
                "severity": _clean(getattr(row, "severity", None)) if "severity" in df else None,
                "type": _clean(getattr(row, "type", None)) if "type" in df else None,
            })
        result["series"] = series
        result["available"]["series"] = True

    if alerts_path.is_file():
        al = pd.read_csv(alerts_path)
        flagged = al[al["severity"].fillna("none") != "none"].copy()
        # energy lost on real alert days (outage / underperformance); data-quality days are unknown, not lost
        flagged["lost_kwh"] = (flagged["expected_kwh"] - flagged["actual_kwh"]).clip(lower=0)
        flagged.loc[flagged["type"] == "data_quality", "lost_kwh"] = float("nan")
        real = flagged[flagged["type"].isin(["outage", "underperformance"])]
        expected_total = pd.to_numeric(al.get("expected_kwh"), errors="coerce").sum()
        result["lost"] = {
            "total_kwh": _round(real["lost_kwh"].sum(), 0),
            "by_type": {t: _round(g["lost_kwh"].sum(), 0) for t, g in real.groupby("type")},
            "days": int(len(real)),
            "share_of_expected_pct": _round(real["lost_kwh"].sum() / expected_total * 100, 2) if expected_total else None,
            "by_month": [
                {"month": m, "outage": _round(g.loc[g["type"] == "outage", "lost_kwh"].sum(), 0),
                 "underperformance": _round(g.loc[g["type"] == "underperformance", "lost_kwh"].sum(), 0)}
                for m, g in real.assign(month=real["date"].astype(str).str[:7]).groupby("month")
            ],
            "top_days": [
                {"date": str(r.date), "type": r.type, "lost_kwh": _round(r.lost_kwh, 0), "ratio": _round(r.ratio, 2)}
                for r in real.sort_values("lost_kwh", ascending=False).head(5).itertuples(index=False)
            ],
        }
        result["alerts"] = {
            "by_severity": {k: int(v) for k, v in flagged["severity"].value_counts().items()},
            "by_type": {k: int(v) for k, v in flagged["type"].fillna("other").value_counts().items()},
            "days": [
                {
                    "date": str(r.date),
                    "severity": r.severity,
                    "type": _clean(r.type),
                    "actual_kwh": _round(r.actual_kwh, 1),
                    "expected_kwh": _round(r.expected_kwh, 1),
                    "ratio": _round(r.ratio, 2),
                    "lost_kwh": _round(r.lost_kwh, 0),
                }
                for r in flagged.sort_values("date", ascending=False).itertuples(index=False)
            ],
        }
        result["available"]["alerts"] = True

    # --- alert evaluation ---
    ev_path = out_dir / "alert_evaluation.csv"
    if ev_path.is_file():
        ev = pd.read_csv(ev_path)
        recall = _eval_metric(ev, "a_outage_recall", "all", "recall")
        outage_days = _eval_metric(ev, "a_outage_recall", "all", "outage_days")
        far = _eval_metric(ev, "b_false_alarms", "all", "rate")
        result["evaluation"] = {
            "outage_days": int(outage_days) if outage_days is not None else None,
            "outages_caught": round(recall * outage_days) if recall is not None and outage_days else None,
            "outage_recall_pct": _round(recall * 100, 1) if recall is not None else None,
            "false_alarm_pct": _round(far * 100, 1) if far is not None else None,
            "simulated_faults": [
                {
                    "drop_pct": round((1 - float(scale)) * 100),
                    "detection_pct": _round(
                        (_eval_metric(ev, "c_simulated_faults", f"scale_{scale}", "detection_rate") or 0) * 100, 1
                    ),
                }
                for scale in ("0.9", "0.8", "0.7", "0.5")
                if _eval_metric(ev, "c_simulated_faults", f"scale_{scale}", "detection_rate") is not None
            ],
        }
        result["available"]["evaluation"] = True

    rescore_path = out_dir / "alert_rescore.csv"
    if rescore_path.is_file():
        rs = pd.read_csv(rescore_path)
        result["rescore"] = [
            {k: _clean(v) for k, v in row.items()} for row in rs.to_dict(orient="records")
        ]

    # --- model comparison: every model tried, feature sets compared, feature importance ---
    mc_path = out_dir / "model_comparison.csv"
    mc = pd.read_csv(mc_path) if mc_path.is_file() else None
    if mc is not None and {"model", "total_abs_error_pct"} <= set(mc.columns):
        result["model_comparison"] = [
            {
                "model": r.model,
                "error_pct": _round(r.total_abs_error_pct),
                "r2": _round(getattr(r, "r2", None), 3),
                "mae_kwh": _round(getattr(r, "mae_kwh", None), 1),
                "winter_error_pct": _round(getattr(r, "tae_pct_DJF", None)),
            }
            for r in mc.sort_values("total_abs_error_pct").itertuples(index=False)
        ]
    fc_path = out_dir / "feature_comparison.csv"
    if fc_path.is_file():
        fc = pd.read_csv(fc_path)
        result["feature_sets"] = [
            {
                "feature_set": r.feature_set,
                "n_features": int(r.n_features),
                "rf_error_pct": _round(r.rf_error_pct),
                "rf_winter_error_pct": _round(r.rf_winter_error_pct),
                "rf_r2": _round(r.rf_r2, 3),
                "best_model": r.best_model,
                "best_error_pct": _round(r.best_error_pct),
                "outages": f"{int(r.outage_caught)}/{int(r.outage_days)}",
                "false_alarm_pct": _round(r.false_alarm_pct, 1),
                "sim_20pct_detected_pct": _round(r.sim_20pct_loss_detected_pct, 1),
            }
            for r in fc.itertuples(index=False)
        ]
    fi_path = out_dir / "feature_importance.csv"
    if fi_path.is_file():
        fi = pd.read_csv(fi_path).sort_values("importance", ascending=False)
        result["feature_importance"] = [
            {"feature": r.feature, "importance": _round(r.importance * 100, 1)} for r in fi.itertuples(index=False)
        ]

    notes_path = out_dir / "site_notes.md"
    if notes_path.is_file():
        result["notes"] = notes_path.read_text(encoding="utf-8")

    return result
