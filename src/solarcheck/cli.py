"""Command-line entry point: `solarcheck ...`."""

from __future__ import annotations

from pathlib import Path

import typer

from .config import ConfigError, load_config
from .ingest import column_report, find_files

app = typer.Typer(add_completion=False, help="Solar PV data-check and performance pipeline.")


@app.callback()
def main() -> None:
    """Solar PV data-check and performance pipeline."""


def describe_unit(info: dict) -> str:
    """One line describing a site-wide unit decision (from checks.units.site_unit_profile)."""
    site_max = info.get("site_max")
    max_txt = "n/a" if site_max is None else f"{site_max:,.1f}"
    action = "unchanged" if info.get("scale", 1.0) == 1.0 and info.get("offset", 0.0) == 0.0 else "converted"
    return f"{info['unit']:<7} {action:<9} (site max {max_txt}; {info.get('basis', 'auto')})"


def timezone_summary_lines(tz) -> list[str]:
    """Printable timezone check; safe when no offset could be estimated."""
    lines = ["Timezone check (sunniest 20% of days per month; offset = POA centre - solar noon UTC):"]
    if tz.overall_offset_h is None:
        lines.append("  Suggested timezone: not enough data (needs days with >= 95% coverage and POA irradiance)")
        return lines
    lines.append(f"  {'month':<8} {'days':>4} {'median_h':>9} {'rounded_h':>9}")
    for row in tz.monthly.itertuples():
        lines.append(f"  {row.month:<8} {row.days_used:>4} {row.median_offset_h:>9.3f} {row.rounded_offset_h:>9.1f}")
    lines.append(
        f"  overall median {tz.overall_median_h} h; summer (Apr-Oct) {tz.summer_median_h} h; "
        f"winter (Nov-Mar) {tz.winter_median_h} h; DST detected: {tz.dst_detected}"
    )
    lines.append(f"  Suggested timezone: {tz.suggested_timezone} (UTC{tz.overall_offset_h:+g}) "
                 "- suggestion only, config not changed")
    return lines


def _feature_set(cfg, override: str | None) -> str:
    """CLI --feature-set if given, else the config's model.feature_set; exits on an unknown name."""
    from .features import FEATURE_SETS

    name = override or getattr(cfg, "feature_set", "basic")
    if name not in FEATURE_SETS:
        typer.echo(f"--feature-set must be one of {sorted(FEATURE_SETS)}, got {name!r}", err=True)
        raise typer.Exit(code=2)
    return name


@app.command()
def load(config: Path = typer.Argument(..., help="Path to the site YAML config.")) -> None:
    """Find a site's raw files and report which mapped columns they contain. Writes nothing."""
    try:
        cfg = load_config(config)
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(code=2)

    files = find_files(cfg)
    dates = sorted({day for day, _ in files})

    required_seen: set[str] = set()
    optional_seen: set[str] = set()
    missing_required: list[tuple[Path, tuple[str, ...]]] = []
    for _day, path in files:
        report = column_report(cfg, path)
        required_seen.update(report.required_present)
        optional_seen.update(report.optional_present)
        if report.required_missing:
            missing_required.append((path, report.required_missing))

    years = ", ".join(str(y) for y in cfg.years) if cfg.years else "all"
    typer.echo(f"Site:            {cfg.system_id} - {cfg.name}")
    typer.echo(f"Data path:       {cfg.data_path}")
    typer.echo(f"Years:           {years}")
    typer.echo(f"Files found:     {len(files)}")
    typer.echo(f"Unique dates:    {len(dates)}")
    if dates:
        typer.echo(f"Date range:      {dates[0]} to {dates[-1]}")
    else:
        typer.echo("Date range:      (no files)")
    typer.echo(f"Required mapped: {len(required_seen)}/{len(cfg.required_columns)}")
    typer.echo(f"Optional mapped: {len(optional_seen)}/{len(cfg.optional_columns)}")
    if missing_required:
        typer.echo(f"Files missing a required column: {len(missing_required)}")
        for path, cols in missing_required:
            typer.echo(f"  {path}  missing: {', '.join(cols)}")
    else:
        typer.echo("Files missing a required column: none")


@app.command()
def check(
    config: Path = typer.Argument(..., help="Path to the site YAML config."),
    out: Path = typer.Option(Path("outputs"), help="Folder for reports (a per-site subfolder is created)."),
) -> None:
    """Run automated data checks and write a per-day quality report. Raw files are never modified."""
    from .checks import DuplicateConflictError, run_checks
    from .checks.report import summary_lines, write_reports

    try:
        cfg = load_config(config)
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(code=2)

    def progress(i: int, total: int) -> None:
        if i == total or i % 100 == 0:
            typer.echo(f"  checked {i}/{total} days", err=True)

    try:
        report = run_checks(cfg, progress=progress)
    except DuplicateConflictError as exc:
        typer.echo(f"Stopped: {exc}", err=True)
        raise typer.Exit(code=3)

    quality_path, dup_path = write_reports(report, out / f"system_{cfg.system_id}")
    typer.echo(f"Site: {cfg.system_id} - {cfg.name}")
    for line in summary_lines(report):
        typer.echo(line)
    typer.echo(f"Wrote: {quality_path}")
    typer.echo(f"Wrote: {dup_path}")


@app.command()
def daily(
    config: Path = typer.Argument(..., help="Path to the site YAML config."),
    out: Path = typer.Option(Path("outputs"), help="Folder for reports (a per-site subfolder is created)."),
) -> None:
    """Run checks, build the per-day table and suggest a timezone. Raw files and config are never modified."""
    import numpy as np

    from .checks import DuplicateConflictError, run_checks
    from .daily import build_daily
    from .timezone import detect_timezone, timezone_table

    try:
        cfg = load_config(config)
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(code=2)

    def progress(i: int, total: int) -> None:
        if i == total or i % 100 == 0:
            typer.echo(f"  checked {i}/{total} days", err=True)

    try:
        report = run_checks(cfg, progress=progress)
    except DuplicateConflictError as exc:
        typer.echo(f"Stopped: {exc}", err=True)
        raise typer.Exit(code=3)

    table = build_daily(cfg, report)
    tz = detect_timezone(table, cfg)

    site_dir = out / f"system_{cfg.system_id}"
    site_dir.mkdir(parents=True, exist_ok=True)
    daily_path = site_dir / "daily.csv"
    tz_path = site_dir / "timezone_check.csv"
    table.to_csv(daily_path, index=False)
    timezone_table(tz).to_csv(tz_path, index=False)

    usable = table[table["usable"]]
    reasons: dict[str, int] = {}
    for text in table.loc[~table["usable"], "exclude_reason"]:
        for reason in filter(None, str(text).split(";")):
            reasons[reason] = reasons.get(reason, 0) + 1
    r = (
        float(np.corrcoef(usable["energy_kwh"], usable["poa_irradiation_kwh_m2"])[0, 1])
        if len(usable) > 2 else float("nan")
    )

    typer.echo(f"Site: {cfg.system_id} - {cfg.name}")
    typer.echo(f"Calendar days:          {len(table)}")
    typer.echo(f"Days with file:         {int(table['file_present'].sum())}")
    typer.echo(f"Usable days:            {len(usable)}")
    labels = table["day_label"].value_counts()
    typer.echo(
        "Day labels:             "
        + ", ".join(f"{k}={int(labels.get(k, 0))}" for k in ("usable", "outage", "excluded"))
    )
    outage_days = table[table["day_label"] == "outage"]
    snow = int(outage_days["note"].fillna("").str.contains("possible snow").sum())
    typer.echo(f"Outage days:            {len(outage_days)} ({snow} 'possible snow')")
    typer.echo(f"Days with a frozen (non-zero) sensor: {int((table['frozen_sensors'].fillna('') != '').sum())}")
    typer.echo("Excluded days by reason (a day can have several):")
    for reason, count in sorted(reasons.items(), key=lambda kv: -kv[1]):
        typer.echo(f"  {reason:<26} {count}")
    typer.echo(f"Total usable energy:    {usable['energy_kwh'].sum():,.0f} kWh")
    typer.echo(f"Median usable energy:   {usable['energy_kwh'].median():,.0f} kWh/day")
    typer.echo(f"Pearson r (energy vs POA irradiation, usable days): {r:.3f}")
    typer.echo("Unit decisions (site-wide):")
    for col, info in report.unit_profile.items():
        typer.echo(f"  {col:<26} {describe_unit(info)}")
    for line in timezone_summary_lines(tz):
        typer.echo(line)
    typer.echo(f"Wrote: {daily_path}")
    typer.echo(f"Wrote: {tz_path}")


@app.command()
def train(
    config: Path = typer.Argument(..., help="Path to the site YAML config."),
    out: Path = typer.Option(Path("outputs"), help="Folder holding the per-site outputs (daily.csv)."),
    eval_year: int = typer.Option(None, help="Year evaluated month by month (default: last year in daily.csv)."),
    feature_set: str = typer.Option(None, help="Feature set: basic, extended or extended_no_lag "
                                               "(default: model.feature_set in the config, else basic)."),
) -> None:
    """Compare expected-energy models with an expanding window, write predictions and save the best model."""
    import pandas as pd

    from . import models as m

    try:
        cfg = load_config(config)
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(code=2)

    site_dir = out / f"system_{cfg.system_id}"
    daily_path = site_dir / "daily.csv"
    if not daily_path.is_file():
        typer.echo(f"Missing {daily_path}; run `solarcheck daily` first.", err=True)
        raise typer.Exit(code=2)

    fset = _feature_set(cfg, feature_set)
    df = m.load_daily(daily_path, cfg if fset != "basic" else None)
    year = eval_year or int(df["date"].dt.year.max())
    comparison_path = site_dir / "model_comparison.csv"
    predictions_path = site_dir / "predictions.csv"
    typer.echo(f"Site: {cfg.system_id} - {cfg.name}   feature set: {fset}")

    try:
        features, dropped = m.select_features(df, fset)
    except m.NoTrainingDataError as exc:
        typer.echo(f"Stopped: {exc}", err=True)
        raise typer.Exit(code=2)
    typer.echo(f"Features used: {', '.join(features)}")
    if dropped:
        typer.echo(f"Features dropped (missing at this site): {', '.join(dropped)}")

    try:
        evaluation = m.evaluate(df, cfg.capacity_kw, year, features)
    except m.NoTrainingDataError as exc:
        # no-history fallback: physics cold-start needs only the DC rating and POA irradiation
        typer.echo(f"No model evaluation possible: {exc}")
        predictions = m.predict_coldstart(df, cfg.capacity_kw, year)
        if predictions.empty:
            typer.echo(f"Stopped: no {year} days with POA irradiation to predict", err=True)
            raise typer.Exit(code=2)
        predictions["note"] = predictions["note"].where(predictions["note"] == "", predictions["note"] + "; ") \
            + "default model, no history"
        predictions.to_csv(predictions_path, index=False)
        pd.DataFrame([{"model": "physics_coldstart", "note": "default model, no history (not evaluated)"}]) \
            .to_csv(comparison_path, index=False)
        model_path, meta_path = m.save_model(
            m.PhysicsColdstart(cfg.capacity_kw), "physics_coldstart", m.usable_rows(df, features),
            pd.DataFrame(columns=["model"]), site_dir, features,
            {"note": "default model, no history", "feature_set": fset},
        )
        typer.echo(f"Fallback: physics_coldstart for {len(predictions)} days (default model, no history)")
        for p in (comparison_path, predictions_path, model_path, meta_path):
            typer.echo(f"Wrote: {p}")
        return

    evaluation.comparison.to_csv(comparison_path, index=False)
    predictions = m.predict_year(df, evaluation, year)
    predictions.to_csv(predictions_path, index=False)

    model, usable = m.fit_final(df, evaluation.best_model, cfg.capacity_kw, features)
    model_path, meta_path = m.save_model(model, evaluation.best_model, usable, evaluation.comparison, site_dir,
                                         features, {"dropped_features": dropped, "feature_set": fset})

    first, last = evaluation.folds[0], evaluation.folds[-1]
    typer.echo(
        f"Expanding window over {year}: {len(evaluation.folds)} monthly folds; first fold trains on "
        f"{first.n_train} days ({first.train_start.date()}..{first.train_end.date()}), last on {last.n_train}."
    )
    typer.echo(f"Test days (same for every model): {len(evaluation.test_predictions)}")
    cols = ["model", "total_abs_error_pct", "mae_kwh", "rmse_kwh", "r2", "improvement_vs_baseline_pct",
            "tae_pct_DJF", "tae_pct_MAM", "tae_pct_JJA", "tae_pct_SON"]
    with pd.option_context("display.width", 200, "display.max_columns", 20, "display.float_format", "{:,.3f}".format):
        typer.echo(evaluation.comparison[cols].to_string(index=False))
    typer.echo(f"Best model: {evaluation.best_model}")

    ratios = predictions.groupby("day_label")["ratio"].agg(["count", "median"])
    typer.echo(f"Actual / expected by day label ({year} days with features):")
    for label, row in ratios.iterrows():
        typer.echo(f"  {label:<9} days={int(row['count']):>4}  median ratio={row['median']:.3f}")
    typer.echo(f"Wrote: {comparison_path}")
    typer.echo(f"Wrote: {predictions_path}")
    typer.echo(f"Wrote: {model_path}")
    typer.echo(f"Wrote: {meta_path}")


@app.command()
def alerts(
    config: Path = typer.Argument(..., help="Path to the site YAML config."),
    out: Path = typer.Option(Path("outputs"), help="Folder holding the per-site outputs (daily.csv, predictions.csv)."),
    eval_year: int = typer.Option(None, help="Evaluation year (default: last year in daily.csv)."),
    threshold_mode: str = typer.Option("global", help="Warning thresholds: 'global' (default) or 'seasonal'."),
    feature_set: str = typer.Option(None, help="Feature set for the calibration model "
                                               "(default: model.feature_set in the config, else basic)."),
) -> None:
    """Daily performance alerts from actual/expected energy, with an evaluation of the alert rules."""
    import pandas as pd

    from . import alerts as al
    from . import models as m

    try:
        cfg = load_config(config)
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(code=2)

    site_dir = out / f"system_{cfg.system_id}"
    daily_path, pred_path = site_dir / "daily.csv", site_dir / "predictions.csv"
    for p in (daily_path, pred_path):
        if not p.is_file():
            typer.echo(f"Missing {p}; run `solarcheck daily` and `solarcheck train` first.", err=True)
            raise typer.Exit(code=2)

    fset = _feature_set(cfg, feature_set)
    daily = m.load_daily(daily_path, cfg if fset != "basic" else None)
    year = eval_year or int(daily["date"].dt.year.max())
    preds_y = pd.read_csv(pred_path)
    if set(preds_y["model"]) != {al.MAIN_MODEL}:
        typer.echo(f"Note: predictions.csv model is {set(preds_y['model'])}, expected {al.MAIN_MODEL}", err=True)

    try:
        cal_features = m.select_features(daily, fset)[0]
    except m.NoTrainingDataError:
        cal_features = None
    cal = al.calibrate(daily, year, cal_features)
    pieces = [p for p in (cal.predictions, preds_y[["date", "day_label", "actual_kwh", "expected_kwh", "ratio"]])
              if not p.empty]
    if not pieces:
        typer.echo("Stopped: no days with expected energy to evaluate", err=True)
        raise typer.Exit(code=2)
    all_preds = pd.concat(pieces, ignore_index=True)
    if threshold_mode not in al.THRESHOLD_MODES:
        typer.echo(f"--threshold-mode must be one of {al.THRESHOLD_MODES}", err=True)
        raise typer.Exit(code=2)

    # evaluate both modes so they can be compared; write alerts.csv for the chosen mode
    tables, summaries, evaluations = {}, {}, []
    for mode in al.THRESHOLD_MODES:
        warning = al.thresholds_for_mode(cal, mode)
        tables[mode] = al.build_alerts(all_preds, daily, warning)
        ev, summaries[mode] = al.evaluate_alerts(tables[mode], warning, year)
        ev = pd.concat([ev, pd.DataFrame([{"section": "context", "group": "thresholds",
                                           "metric": "threshold_basis", "value": cal.basis}])], ignore_index=True)
        evaluations.append(ev.assign(mode=mode))
    table = tables[threshold_mode]
    if cal.basis != "calibrated":
        table = table.assign(note=[f"{n}; {cal.basis}" if n else cal.basis for n in table["note"].fillna("")])

    alerts_path, eval_path = site_dir / "alerts.csv", site_dir / "alert_evaluation.csv"
    table.drop(columns=["sustained"]).to_csv(alerts_path, index=False)
    pd.concat(evaluations, ignore_index=True)[["mode", "section", "group", "metric", "value"]].to_csv(eval_path, index=False)

    g, se = summaries["global"], summaries["seasonal"]
    typer.echo(f"Site: {cfg.system_id} - {cfg.name}   model: {', '.join(sorted(set(preds_y['model'])))}   "
               f"alerts.csv mode: {threshold_mode}")
    if cal.basis == "calibrated":
        typer.echo(
            f"Global warning: ratio < {cal.warning_threshold:.3f} (2.5th pct of {cal.calibration_days} normal usable "
            f"days in {cal.calibration_years}; model trained on {cal.model_train_years}); "
            f"critical < {cal.critical_threshold:g}"
        )
    else:
        typer.echo(f"Warning: ratio < {cal.warning_threshold:.3f}, critical < {cal.critical_threshold:g} "
                   f"[{cal.basis}]")
    typer.echo("Seasonal warning thresholds:")
    for season, info in cal.seasonal.items():
        fb = "  (fallback to global: too few days)" if info["fallback"] else ""
        typer.echo(f"   {season}: < {info['threshold']:.3f}  from {info['days']} days{fb}")

    def pct(x):
        return "  n/a " if x != x else f"{x:6.1%}"

    typer.echo(f"{'':44}{'global':>9}{'seasonal':>10}")
    for key in [k for k in g if k.startswith("recall_")]:
        n, c1, r1, _ = g[key]
        _, c2, r2, _ = se[key]
        typer.echo(f"a) outage recall {key[7:]:<5} (n={n:>3}){'':16}{pct(r1):>9}{pct(r2):>10}")
    for key in ["false_alarm_all"] + [f"false_alarm_{x}" for x in ("DJF", "MAM", "JJA", "SON")]:
        n, k1, r1 = g[key]
        _, k2, r2 = se[key]
        label = key.replace("false_alarm_", "")
        typer.echo(f"b) false alarms {label:<4} (n={n:>3}) {k1:>3} vs {k2:<3}{'':10}{pct(r1):>9}{pct(r2):>10}")
    for scale in al.SIM_SCALES:
        for suffix in [""] + [f"_{x}" for x in ("DJF", "MAM", "JJA", "SON")]:
            key = f"sim_{scale:g}{suffix}"
            n, r1 = g[key]
            _, r2 = se[key]
            label = f"{100 - scale * 100:.0f}% loss {suffix[1:] or 'all'}"
            typer.echo(f"c) detected {label:<14} (n={n:>3}){'':12}{pct(r1):>9}{pct(r2):>10}")
    for mode, s in (("global", g), ("seasonal", se)):
        start, days = s["soiling"]
        typer.echo(
            f"d) soiling [{mode}] window from {start}: "
            + ("not detected" if days is None else f"first sustained alert after {days} days")
            + f"; real-data sustained alerts in {year}: {s['real_sustained']}"
        )

    for mode in al.THRESHOLD_MODES:
        counts = tables[mode].groupby(["severity", "type"]).size().reset_index(name="days")
        typer.echo(f"Alert counts [{mode}] (all years):")
        for row in counts.itertuples():
            typer.echo(f"   {row.severity:<13} {row.type or '-':<27} {row.days}")

    worst = table[table["severity"].isin([al.WARNING, al.CRITICAL])].copy()
    worst["shortfall_kwh"] = worst["expected_kwh"] - worst["actual_kwh"]
    worst = worst.sort_values("shortfall_kwh", ascending=False).head(10)
    typer.echo("Top 10 worst days (largest energy shortfall):")
    with pd.option_context("display.width", 200, "display.max_colwidth", 60, "display.float_format", "{:,.2f}".format):
        typer.echo(worst[["date", "day_label", "actual_kwh", "expected_kwh", "ratio", "severity", "type", "note"]]
                   .to_string(index=False))
    typer.echo(f"Wrote: {alerts_path}")
    typer.echo(f"Wrote: {eval_path}")


@app.command()
def report(
    config: Path = typer.Argument(..., help="Path to the site YAML config."),
    out: Path = typer.Option(Path("outputs"), help="Folder holding the per-site outputs."),
) -> None:
    """Build a self-contained HTML report from the existing per-site outputs (nothing is recomputed)."""
    from .report import build_report

    try:
        cfg = load_config(config)
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(code=2)
    try:
        path = build_report(out / f"system_{cfg.system_id}", cfg.system_id, cfg.name, cfg.capacity_kw)
    except FileNotFoundError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=2)
    typer.echo(f"Wrote: {path}")


@app.command("cross-site-report")
def cross_site_report(
    out: Path = typer.Option(Path("outputs"), help="Folder holding cross_site_comparison.csv and site outputs."),
) -> None:
    """Build outputs/cross_site_report.html from cross_site_comparison.csv (nothing is recomputed)."""
    from .report import build_cross_site_report

    if not (out / "cross_site_comparison.csv").is_file():
        typer.echo(f"Missing {out / 'cross_site_comparison.csv'}", err=True)
        raise typer.Exit(code=2)
    typer.echo(f"Wrote: {build_cross_site_report(out)}")


@app.command()
def run(
    config: Path = typer.Argument(..., help="Path to the site YAML config."),
    out: Path = typer.Option(Path("outputs"), help="Folder for results (a per-site subfolder is created)."),
    feature_set: str = typer.Option(None, help="Feature set: basic, extended or extended_no_lag "
                                               "(default: model.feature_set in the config, else basic)."),
) -> None:
    """Run the whole pipeline: load -> check -> daily -> train -> alerts -> report.

    Stops at the first step that cannot continue (with its message) and still writes the report
    for whatever exists. Exit code 0 if every step ran, 1 if the pipeline stopped early.
    """
    steps = [
        ("load", lambda: load(config)),
        ("check", lambda: check(config, out)),
        ("daily", lambda: daily(config, out)),
        ("train", lambda: train(config, out, None, feature_set)),
        ("alerts", lambda: alerts(config, out, None, "global", feature_set)),
    ]
    stopped_at = None
    for i, (name, step) in enumerate(steps, start=1):
        typer.echo(f"\n===== {i}/{len(steps) + 1} {name} =====")
        try:
            step()
        except typer.Exit as exc:
            if getattr(exc, "exit_code", 0):
                stopped_at = name
                typer.echo(f"Pipeline stopped at '{name}' (see message above); remaining steps skipped.")
                break
    typer.echo(f"\n===== {len(steps) + 1}/{len(steps) + 1} report =====")
    try:
        report(config, out)
    except typer.Exit:
        typer.echo("Report not written (no daily table yet).")
    if stopped_at:
        typer.echo(f"\nPipeline finished early: stopped at '{stopped_at}'.")
        raise typer.Exit(code=1)
    typer.echo("\nPipeline finished: all steps ran.")


if __name__ == "__main__":
    app()
