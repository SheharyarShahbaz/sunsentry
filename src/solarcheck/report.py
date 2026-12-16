"""Self-contained HTML report built from the per-site output files (charts embedded as PNG).

Reads only files in the site's output folder. Optional extras, shown when present:
  * alert_rescore.csv - alerts re-scored with known fault periods
  * site_notes.md     - free-text findings for the site (plain paragraphs)
  * feature_comparison.csv / feature_importance.csv - basic vs extended features
    (written by scripts/compare_feature_sets.py)
"""

from __future__ import annotations

import base64
import io
import json
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from jinja2 import Environment  # noqa: E402

LABEL_COLORS = {"usable": "#2a7ab9", "outage": "#d1495b", "excluded": "#9a9a9a"}
SEVERITY_COLORS = {"critical": "#d1495b", "warning": "#e09f1f"}


def _png(fig) -> str:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def _read(site_dir: Path, name: str) -> pd.DataFrame | None:
    path = site_dir / name
    return pd.read_csv(path) if path.is_file() else None


def _text(series: pd.Series) -> pd.Series:
    return series.astype(object).where(series.notna(), "").astype(str)


# ---------------------------------------------------------------- charts

def chart_daily_energy(daily: pd.DataFrame) -> str:
    d = daily.assign(date=pd.to_datetime(daily["date"]))
    fig, ax = plt.subplots(figsize=(10, 3.2))
    for label, color in LABEL_COLORS.items():
        g = d[(d["day_label"] == label) & d["energy_kwh"].notna()]
        ax.scatter(g["date"], g["energy_kwh"], s=8, color=color, label=f"{label} ({len(g)})")
    ax.set_ylabel("Energy (kWh/day)")
    ax.set_title("Daily energy by day label")
    ax.legend(loc="upper right", fontsize=8)
    ax.grid(alpha=0.3)
    return _png(fig)


def chart_monthly_pr(daily: pd.DataFrame, capacity_kw: float) -> str:
    d = daily[(daily["day_label"] == "usable") & (daily["poa_irradiation_kwh_m2"] > 0)].copy()
    if d.empty or not capacity_kw:
        return ""
    d["month"] = pd.to_datetime(d["date"]).dt.to_period("M").astype(str)
    d["pr"] = d["energy_kwh"] / (d["poa_irradiation_kwh_m2"] * capacity_kw)
    pr = d.groupby("month")["pr"].median()
    typical = pr.median()
    colors = ["#d1495b" if v < 0.75 * typical else "#2a7ab9" for v in pr]
    fig, ax = plt.subplots(figsize=(10, 3.0))
    ax.bar(pr.index, pr.values, color=colors)
    ax.axhline(typical, color="#555", lw=1, ls="--", label=f"site median {typical:.2f}")
    ax.set_ylabel("Performance ratio")
    ax.set_title("Monthly performance ratio (usable days; red = below 75% of the site median)")
    ax.tick_params(axis="x", rotation=60, labelsize=7)
    ax.legend(fontsize=8)
    ax.grid(axis="y", alpha=0.3)
    return _png(fig)


def chart_energy_vs_irradiation(daily: pd.DataFrame) -> str:
    fig, ax = plt.subplots(figsize=(5, 3.6))
    for label, color in LABEL_COLORS.items():
        g = daily[daily["day_label"] == label]
        ax.scatter(g["poa_irradiation_kwh_m2"], g["energy_kwh"], s=8, color=color, label=label, alpha=0.8)
    ax.set_xlabel("POA irradiation (kWh/m²/day)")
    ax.set_ylabel("Energy (kWh/day)")
    ax.set_title("Energy vs irradiation")
    ax.legend(fontsize=8)
    ax.grid(alpha=0.3)
    return _png(fig)


def chart_model_comparison(comparison: pd.DataFrame) -> str:
    c = comparison.dropna(subset=["total_abs_error_pct"]).sort_values("total_abs_error_pct", ascending=False)
    fig, ax = plt.subplots(figsize=(6, 3.2))
    ax.barh(c["model"], c["total_abs_error_pct"], color="#2a7ab9")
    for y, v in enumerate(c["total_abs_error_pct"]):
        ax.text(v + 0.3, y, f"{v:.1f}%", va="center", fontsize=8)
    ax.set_xlabel("Total absolute error (% of actual energy)")
    ax.set_title("Model comparison (lower is better)")
    ax.grid(axis="x", alpha=0.3)
    return _png(fig)


def chart_actual_vs_expected(alerts: pd.DataFrame, year: int) -> str:
    a = alerts.assign(date=pd.to_datetime(alerts["date"]))
    a = a[a["date"].dt.year == year].sort_values("date")
    fig, ax = plt.subplots(figsize=(10, 3.4))
    ax.plot(a["date"], a["expected_kwh"], color="#555", lw=1, label="expected")
    ax.scatter(a["date"], a["actual_kwh"], s=7, color="#2a7ab9", label="actual")
    for sev, color in SEVERITY_COLORS.items():
        g = a[a["severity"] == sev]
        ax.scatter(g["date"], g["actual_kwh"], s=30, facecolors="none", edgecolors=color, lw=1.4,
                   label=f"{sev} ({len(g)})")
    ax.set_ylabel("Energy (kWh/day)")
    ax.set_title(f"{year}: actual vs expected energy, with alerts")
    ax.legend(loc="upper right", fontsize=8, ncol=4)
    ax.grid(alpha=0.3)
    return _png(fig)


# ---------------------------------------------------------------- template

TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Solar Report {{ site_id }}</title>
<style>
 :root { --fg:#1d2733; --muted:#5b6876; --line:#dde3ea; --bg:#ffffff; --card:#f5f7fa; --bad:#c23b4c; --warn:#9a6a0c; }
 body { font-family: system-ui, Segoe UI, Arial, sans-serif; color: var(--fg); background: var(--bg); margin: 0; }
 main { max-width: 1080px; margin: 0 auto; padding: 24px 16px 48px; }
 h1 { margin: 0 0 4px; font-size: 26px; } h2 { margin-top: 36px; border-bottom: 1px solid var(--line); padding-bottom: 6px; font-size: 19px; }
 h3 { font-size: 16px; margin-top: 22px; }
 .muted { color: var(--muted); font-size: 14px; }
 .kpis { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 12px; margin: 18px 0; }
 .kpi { background: var(--card); border: 1px solid var(--line); border-radius: 8px; padding: 12px 14px; }
 .kpi b { display: block; font-size: 22px; margin-top: 2px; }
 table { border-collapse: collapse; width: 100%; font-size: 13px; margin: 8px 0; }
 th, td { border-bottom: 1px solid var(--line); padding: 5px 8px; text-align: right; }
 th:first-child, td:first-child { text-align: left; }
 th { background: var(--card); }
 .wrap { overflow-x: auto; }
 img { max-width: 100%; height: auto; }
 .two { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; align-items: start; }
 @media (max-width: 760px) { .two { grid-template-columns: 1fr; } }
 .critical { color: var(--bad); font-weight: 600; } .warning { color: var(--warn); font-weight: 600; }
 .note { background: #fff8e6; border-left: 4px solid #e09f1f; padding: 10px 14px; margin: 10px 0; }
 td.left { text-align: left; }
</style></head><body><main>
<h1>Solar performance report: system {{ site_id }}</h1>
<div class="muted">{{ site_name }} · generated {{ generated }} · data {{ first_date }} to {{ last_date }}</div>

<div class="kpis">
 <div class="kpi">Usable days<b>{{ labels.usable }}</b><span class="muted">of {{ n_days }} calendar days</span></div>
 <div class="kpi">Outage days<b>{{ labels.outage }}</b><span class="muted">{{ snow_days }} possible snow</span></div>
 <div class="kpi">Best model<b>{{ best_model }}</b><span class="muted">{{ best_tae }} total error</span></div>
 <div class="kpi">Outages caught<b>{{ recall }}</b><span class="muted">{{ false_alarm }} false alarms</span></div>
 <div class="kpi">Clock / timezone<b>{{ tz_name }}</b><span class="muted">DST detected: {{ tz_dst }}</span></div>
</div>

{% if stopped %}<div class="note"><b>Pipeline stopped before modelling because:</b> {{ stopped }}</div>{% endif %}

{% if notes %}<h2>Key findings for this site</h2>
{% for p in notes %}<div class="note">{{ p }}</div>{% endfor %}{% endif %}

<h2>1. Data quality</h2>
<p class="muted">Every raw file is checked automatically (duplicates, timestamps, sentinel codes, units, physical limits,
frozen sensors, dead channels, daylight coverage, outages). Days are labelled <b>usable</b> (used to train the model),
<b>outage</b> (no production while the sun was up) or <b>excluded</b> (too little or unreliable data).</p>
<img src="data:image/png;base64,{{ chart_daily }}" alt="Daily energy by label">
{% if chart_pr %}<img src="data:image/png;base64,{{ chart_pr }}" alt="Monthly performance ratio">{% endif %}
<div class="two">
 <div class="wrap"><table>
  <tr><th>Exclusion reason</th><th>Days</th></tr>
  {% for r, n in reasons %}<tr><td>{{ r }}</td><td>{{ n }}</td></tr>{% else %}<tr><td>none</td><td>0</td></tr>{% endfor %}
 </table></div>
 <div class="wrap"><table>
  <tr><th>Column</th><th>Unit found</th><th>Action</th></tr>
  {% for c, u, act in units %}<tr><td>{{ c }}</td><td>{{ u }}</td><td>{{ act }}</td></tr>{% endfor %}
 </table></div>
</div>

<h2>2. Expected-energy model</h2>
{% if models %}
<div class="two">
 <div>{% if chart_models %}<img src="data:image/png;base64,{{ chart_models }}" alt="Model comparison">{% endif %}</div>
 <div><img src="data:image/png;base64,{{ chart_scatter }}" alt="Energy vs irradiation"></div>
</div>
<p class="muted">Evaluated month by month over {{ eval_year }}: each month is predicted by a model trained only on
earlier days. Error = total absolute error as % of actual energy. Features: {{ features }}.</p>
<div class="wrap"><table>
 <tr><th>Model</th><th>Error %</th><th>MAE kWh</th><th>RMSE kWh</th><th>R²</th><th>vs baseline</th><th>DJF %</th><th>MAM %</th><th>JJA %</th><th>SON %</th></tr>
 {% for r in models %}<tr><td>{{ r.model }}</td><td>{{ r.tae }}</td><td>{{ r.mae }}</td><td>{{ r.rmse }}</td><td>{{ r.r2 }}</td>
 <td>{{ r.imp }}</td><td>{{ r.djf }}</td><td>{{ r.mam }}</td><td>{{ r.jja }}</td><td>{{ r.son }}</td></tr>{% endfor %}
</table></div>
{% else %}<p class="muted">No model results for this site{% if model_note %}: {{ model_note }}{% endif %}.</p>{% endif %}
{% if fcomp %}<h3>Feature sets: basic vs extended (same monthly folds and test days)</h3>
<p class="muted">basic = the original 6 features. extended adds the clear-sky index, sun position (max elevation, day length),
temperature-corrected POA, yesterday's and 7-day mean performance ratio (earlier usable days only) and cyclical month.
extended_no_lag = extended without the two lagged-PR features. Model used for alerts: {{ fcomp[0].alert_model }}.</p>
<div class="wrap"><table>
 <tr><th>Feature set</th><th>RF error %</th><th>RF winter (DJF) %</th><th>RF MAE kWh</th><th>RF R²</th><th>Best model (error %)</th>
 <th>Warning threshold</th><th>Outages caught</th><th>False alarms</th><th>Winter false alarms</th></tr>
 {% for r in fcomp %}<tr><td>{{ r.feature_set }}</td><td>{{ r.err }}</td><td>{{ r.djf }}</td><td>{{ r.mae }}</td><td>{{ r.r2 }}</td>
 <td>{{ r.best }}</td><td>{{ r.thr }}</td><td>{{ r.rec }}</td><td>{{ r.fa }}</td><td>{{ r.fa_djf }}</td></tr>{% endfor %}
</table></div>
{% if fimp %}<div class="wrap"><table>
 <tr><th>Random-forest feature importance (extended set, top 15)</th><th>Share</th></tr>
 {% for f, v in fimp %}<tr><td>{{ f }}</td><td>{{ v }}</td></tr>{% endfor %}
</table></div>{% endif %}{% endif %}

<h2>3. Alerts</h2>
{% if chart_alerts %}<img src="data:image/png;base64,{{ chart_alerts }}" alt="Actual vs expected with alerts">
<p class="muted">Critical: actual below {{ critical }} × expected. Warning: below {{ warning }} × expected{% if threshold_basis %} ({{ threshold_basis }}){% endif %}.
Sustained: 5 usable days in a row below 0.9 × expected (gradual loss such as soiling).</p>
<div class="two">
 <div class="wrap"><table>
  <tr><th>How well the alerts work</th><th>Value</th></tr>
  {% for k, v in eval_rows %}<tr><td>{{ k }}</td><td>{{ v }}</td></tr>{% endfor %}
 </table></div>
 <div class="wrap"><table>
  <tr><th>Severity / type</th><th>Days</th></tr>
  {% for k, n in alert_counts %}<tr><td>{{ k }}</td><td>{{ n }}</td></tr>{% endfor %}
 </table></div>
</div>
{% if rescore %}<h3>Alerts re-scored with known fault periods</h3>
<div class="wrap"><table>
 <tr><th>Group</th><th>Measure</th><th>Flagged days</th><th>Days</th><th>Rate %</th></tr>
 {% for r in rescore %}<tr><td>{{ r.group }}</td><td>{{ r.metric }}</td><td>{{ r.flagged_days }}</td><td>{{ r.days }}</td><td>{{ r.rate_pct }}</td></tr>{% endfor %}
</table></div>{% endif %}
<h3>Worst days (largest energy shortfall)</h3>
<div class="wrap"><table>
 <tr><th>Date</th><th>Label</th><th>Actual kWh</th><th>Expected kWh</th><th>Ratio</th><th>Severity</th><th>Type</th><th>Note</th></tr>
 {% for r in worst %}<tr><td>{{ r.date }}</td><td>{{ r.day_label }}</td><td>{{ "%.0f"|format(r.actual_kwh) }}</td><td>{{ "%.0f"|format(r.expected_kwh) }}</td>
 <td>{{ "%.2f"|format(r.ratio) }}</td><td class="{{ r.severity }}">{{ r.severity }}</td><td>{{ r.type }}</td><td class="left">{{ r.note }}</td></tr>{% endfor %}
</table></div>
{% else %}<p class="muted">No alerts for this site (alerts need expected energy, i.e. a model).</p>{% endif %}

<h2>4. Timezone check</h2>
<p class="muted">The irradiance-weighted centre of the sunniest days is compared with solar noon.
Overall offset {{ tz_offset }} h from UTC. This is a suggestion only; the config is not changed.</p>

<h2>5. Limitations</h2>
<ul class="muted">
 <li>Winter (DJF) error and false alarms are higher than other seasons: partial snow cover that melts during the day is not fully separated from faults.</li>
 <li>Sites with one year of data use the physics model and default 0.8 / 0.5 thresholds ("no history"); accuracy improves with a second year.</li>
 <li>An irradiance sensor is required; there is no weather-data fallback yet.</li>
 <li>The timezone check reports a single offset; drifting logger clocks are not corrected.</li>
 <li>Daily resolution: short (sub-daily) faults are only visible through their effect on daily energy.</li>
</ul>
</main></body></html>
"""


CROSS_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Cross-Site Test</title>
<style>
 :root { --fg:#1d2733; --muted:#5b6876; --line:#dde3ea; --bg:#ffffff; --card:#f5f7fa; }
 body { font-family: system-ui, Segoe UI, Arial, sans-serif; color: var(--fg); background: var(--bg); margin: 0; }
 main { max-width: 1080px; margin: 0 auto; padding: 24px 16px 48px; }
 h1 { margin: 0 0 4px; font-size: 26px; } h2 { margin-top: 36px; border-bottom: 1px solid var(--line); padding-bottom: 6px; font-size: 19px; }
 .muted { color: var(--muted); font-size: 14px; }
 table { border-collapse: collapse; width: 100%; font-size: 13px; margin: 8px 0; }
 th, td { border-bottom: 1px solid var(--line); padding: 5px 8px; text-align: left; vertical-align: top; }
 th { background: var(--card); }
 .wrap { overflow-x: auto; } img { max-width: 100%; height: auto; }
 .note { background: #fff8e6; border-left: 4px solid #e09f1f; padding: 10px 14px; margin: 10px 0; }
</style></head><body><main>
<h1>Cross-site test: does the pipeline generalise?</h1>
<div class="muted">The pipeline, built on NREL PVDAQ system 1283, was run unchanged on three sites it had never seen,
then again after seven general fixes. Generated {{ generated }}.</div>

<h2>1. Before vs after the fixes</h2>
<div class="wrap"><table>
<tr><th>Site</th><th>Usable / outage / excluded days</th><th>Best model (error %)</th><th>Baseline error %</th>
<th>Outage recall %</th><th>False alarms %</th><th>Failed steps</th></tr>
{% for r in rows %}<tr><td><b>{{ r.site }}</b><br><span class="muted">{{ r.name }}</span></td>
<td>{{ r.days_b }} → <b>{{ r.days_a }}</b></td><td>{{ r.model_b }} → <b>{{ r.model_a }}</b></td>
<td>{{ r.base_b }} → <b>{{ r.base_a }}</b></td><td>{{ r.rec_b }} → <b>{{ r.rec_a }}</b></td>
<td>{{ r.fa_b }} → <b>{{ r.fa_a }}</b></td><td>{{ r.fail_b }} → <b>{{ r.fail_a }}</b></td></tr>{% endfor %}
</table></div>

<h2>2. What each fix did</h2>
<div class="wrap"><table>
<tr><th>Fix</th><th>Hidden assumption removed</th><th>Effect</th></tr>
<tr><td>1</td><td>A timezone can always be estimated</td><td>1367/1199 no longer crash ("not enough data")</td></tr>
<tr><td>2</td><td>Every site has a wind sensor</td><td>1433 trains with the features it has; 1283 unchanged</td></tr>
<tr><td>3</td><td>Loggers record 24 h a day</td><td>Coverage measured in daylight: 1199 failing days 365 → 42; 1433 excluded 55 → 11; 1283 +9 usable days</td></tr>
<tr><td>5</td><td>Units are always °C, m/s, W/m²</td><td>1367: K → °C, mph → m/s, mW/cm² → W/m² detected automatically</td></tr>
<tr><td>6</td><td>Data is high resolution</td><td>Frozen-sensor false alarms at 1433: 48 → 1 days</td></tr>
<tr><td>8</td><td>There is always an earlier year</td><td>1433 runs with the physics model and default thresholds, clearly labelled</td></tr>
<tr><td>9</td><td>Every downloaded file contains power</td><td>Downloader now samples file headers before choosing a year</td></tr>
</table></div>
<p class="muted">1367 (power in 2 of 352 files) and 1199 (no irradiance sensor) still stop before modelling, with a clear
message: no code can recover a measurement that does not exist. A weather-data fallback would be needed.</p>

{% if pr_chart %}
<h2>3. Finding at site 1433: an unlabelled half-array outage</h2>
<div class="note">The site's two inverters are rated 250 + 375 kVA = 625 kW AC, above the 449 kW panel rating, so
clipping cannot explain the summer shortfall. From 1 to 29 July 2015 output stayed at ~0.59 × expected all day
(peaks ~210 kW instead of ~340 kW), recovering on 30 July: one of the two equal array halves was offline.
February mixes normal days with ~10 near-zero (likely snow) days.</div>
<img src="data:image/png;base64,{{ pr_chart }}" alt="1433 monthly performance ratio">
{% if rescore %}<div class="wrap"><table>
<tr><th>Alerts re-scored with Feb and Jul as fault months</th><th>Flagged / days</th><th>Rate %</th></tr>
{% for r in rescore %}<tr><td>{{ r.group }} ({{ r.metric }})</td><td>{{ r.flagged_days }} / {{ r.days }}</td><td>{{ r.rate_pct }}</td></tr>{% endfor %}
</table></div>
<p class="muted">With no history at all, the detector caught 90% of the July outage days; on normal months its
false-alarm rate (10.6%) matches the reference site 1283 (10.7%).</p>{% endif %}
{% endif %}

{% if features %}
<h2>4. Feature engineering: basic vs extended features</h2>
<p class="muted">Same monthly walk-forward folds and test days for every feature set. Error = total absolute error % of
the random forest; "best" is the model the site's alerts use. Details and importances are in each site report.</p>
<div class="wrap"><table>
<tr><th>Site</th><th>Feature set</th><th>RF error %</th><th>RF winter %</th><th>RF MAE kWh</th><th>RF R²</th>
<th>Best model (error %)</th><th>Outages caught</th><th>False alarms %</th></tr>
{% for r in features %}<tr><td>{{ r.site }}</td><td>{{ r.feature_set }}</td><td>{{ r.err }}</td><td>{{ r.djf }}</td>
<td>{{ r.mae }}</td><td>{{ r.r2 }}</td><td>{{ r.best }}</td><td>{{ r.rec }}</td><td>{{ r.fa }}</td></tr>{% endfor %}
</table></div>
{% endif %}
</main></body></html>
"""


def build_cross_site_report(outputs_dir: Path, site_1433_capacity_kw: float = 449.28) -> Path:
    """outputs/cross_site_report.html from cross_site_comparison.csv (+ 1433 daily/rescore if present)."""
    comp = pd.read_csv(outputs_dir / "cross_site_comparison.csv")

    def g(r, key):
        v = r.get(key)
        if v is None or (isinstance(v, float) and v != v):
            return "–"
        return f"{v:g}" if isinstance(v, float) else str(v)

    def short_fail(text: str) -> str:
        return "none" if text in ("–", "none") else ", ".join(p.split(" (")[0] for p in text.split("; "))

    rows = []
    for r in comp.to_dict("records"):
        rows.append({
            "site": r["system_id"], "name": r.get("name", ""),
            "days_b": f"{g(r, 'usable_days_before')}/{g(r, 'outage_days_before')}/{g(r, 'excluded_days_before')}",
            "days_a": f"{g(r, 'usable_days_after')}/{g(r, 'outage_days_after')}/{g(r, 'excluded_days_after')}",
            "model_b": f"{g(r, 'best_model_before')} ({g(r, 'best_error_pct_before')})",
            "model_a": f"{g(r, 'best_model_after')} ({g(r, 'best_error_pct_after')})",
            "base_b": g(r, "baseline_error_pct_before"), "base_a": g(r, "baseline_error_pct_after"),
            "rec_b": g(r, "outage_recall_pct_before"), "rec_a": g(r, "outage_recall_pct_after"),
            "fa_b": g(r, "false_alarm_pct_before"), "fa_a": g(r, "false_alarm_pct_after"),
            "fail_b": short_fail(g(r, "failed_steps_before")), "fail_a": short_fail(g(r, "failed_steps_after")),
        })
    d1433 = _read(outputs_dir / "system_1433", "daily.csv")
    pr_chart = chart_monthly_pr(d1433, site_1433_capacity_kw) if d1433 is not None else ""
    rescore = _read(outputs_dir / "system_1433", "alert_rescore.csv")
    features = []
    for site in comp["system_id"]:
        for r in _feature_tables(outputs_dir / f"system_{site}")[0]:
            features.append({"site": site, **r})
    html = Environment(autoescape=True).from_string(CROSS_TEMPLATE).render(
        generated=datetime.now().strftime("%Y-%m-%d %H:%M"), rows=rows, pr_chart=pr_chart,
        rescore=rescore.to_dict("records") if rescore is not None else [], features=features,
    )
    out = outputs_dir / "cross_site_report.html"
    out.write_text(html, encoding="utf-8")
    return out


def _fmt_pct(v) -> str:
    try:
        return f"{float(v):.1%}"
    except (TypeError, ValueError):
        return "n/a" if v is None else str(v)


def _num(v, fmt: str) -> str:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return ""
    return "" if f != f else format(f, fmt)


def _feature_tables(site_dir: Path) -> tuple[list[dict], list[tuple[str, str]]]:
    """Rows for the basic-vs-extended table (feature_comparison.csv) and the importance table, if present."""
    comp = _read(site_dir, "feature_comparison.csv")
    rows = []
    if comp is not None:
        for r in comp.to_dict("records"):
            rows.append({
                "feature_set": r["feature_set"], "alert_model": r.get("alert_model", ""),
                "err": _num(r.get("rf_error_pct"), ".2f"), "djf": _num(r.get("rf_winter_error_pct"), ".1f"),
                "mae": _num(r.get("rf_mae_kwh"), ".0f"), "r2": _num(r.get("rf_r2"), ".3f"),
                "best": f"{r.get('best_model')} ({_num(r.get('best_error_pct'), '.2f')})",
                "thr": _num(r.get("warning_threshold"), ".3f"),
                "rec": f"{r.get('outage_caught')}/{r.get('outage_days')}",
                "fa": f"{_num(r.get('false_alarm_pct'), '.1f')}% ({r.get('false_alarm_days')}/{r.get('usable_eval_days')})",
                "fa_djf": f"{_num(r.get('false_alarm_winter_pct'), '.1f')}% "
                          f"({r.get('false_alarm_winter_days')}/{r.get('winter_eval_days')})",
            })
    imp = _read(site_dir, "feature_importance.csv")
    top = [] if imp is None else [(f, f"{v:.1%}") for f, v in imp.head(15)[["feature", "importance"]].itertuples(index=False)]
    return rows, top


def _notes(site_dir: Path) -> list[str]:
    path = site_dir / "site_notes.md"
    if not path.is_file():
        return []
    paragraphs = [p.strip() for p in path.read_text(encoding="utf-8").split("\n\n")]
    return [" ".join(p.split()) for p in paragraphs if p and not p.startswith("#")]


def build_report(site_dir: Path, site_id: int, site_name: str, capacity_kw: float | None = None,
                 mode: str = "global") -> Path:
    daily = _read(site_dir, "daily.csv")
    if daily is None:
        raise FileNotFoundError(f"{site_dir / 'daily.csv'} not found; run `solarcheck daily` first")
    for col in ("note", "exclude_reason", "day_label"):
        if col in daily:
            daily[col] = _text(daily[col])
    comparison = _read(site_dir, "model_comparison.csv")
    alerts = _read(site_dir, "alerts.csv")
    evaluation = _read(site_dir, "alert_evaluation.csv")
    tz = _read(site_dir, "timezone_check.csv")
    rescore = _read(site_dir, "alert_rescore.csv")
    meta_path = site_dir / "model.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.is_file() else {}

    labels = daily["day_label"].value_counts().to_dict()
    reasons: dict[str, int] = {}
    for text in daily.loc[daily["day_label"] != "usable", "exclude_reason"]:
        for r in filter(None, str(text).split(";")):
            reasons[r] = reasons.get(r, 0) + 1
    snow = int(daily.loc[daily["day_label"] == "outage", "note"].str.contains("snow").sum())

    ctx = {
        "site_id": site_id, "site_name": site_name,
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "first_date": daily["date"].min(), "last_date": daily["date"].max(), "n_days": len(daily),
        "labels": {k: labels.get(k, 0) for k in ("usable", "outage", "excluded")},
        "snow_days": snow, "notes": _notes(site_dir),
        "reasons": sorted(reasons.items(), key=lambda kv: -kv[1]),
        "units": [], "chart_daily": chart_daily_energy(daily),
        "chart_pr": chart_monthly_pr(daily, capacity_kw) if capacity_kw else "",
        "chart_scatter": chart_energy_vs_irradiation(daily),
        "best_model": meta.get("model", "n/a"), "best_tae": "n/a", "models": [], "model_note": "",
        "features": ", ".join(meta.get("features", [])) or "n/a",
        "chart_models": "", "chart_alerts": "", "eval_year": "", "recall": "n/a", "false_alarm": "n/a",
        "eval_rows": [], "alert_counts": [], "worst": [], "critical": 0.5, "warning": "n/a", "threshold_basis": "",
        "rescore": rescore.to_dict("records") if rescore is not None else [],
        "tz_name": "n/a", "tz_dst": "n/a", "tz_offset": "n/a", "stopped": "",
    }
    if comparison is None and alerts is None:
        n_usable = labels.get("usable", 0)
        has_poa = "poa_irradiation_kwh_m2" in daily and daily["poa_irradiation_kwh_m2"].fillna(0).gt(0).any()
        if not has_poa:
            ctx["stopped"] = "the site has no usable POA irradiance data, so no expected-energy model can be built."
        elif n_usable == 0:
            top = ", ".join(f"{r} ({n} days)" for r, n in sorted(reasons.items(), key=lambda kv: -kv[1])[:3])
            ctx["stopped"] = f"no day passed the data checks (main reasons: {top})."
        else:
            ctx["stopped"] = "the model step has not been run yet (run `solarcheck train`)."

    qr = _read(site_dir, "quality_report.csv")
    if qr is not None and "unit_fixes" in qr:
        fixed = sorted({c for s in _text(qr["unit_fixes"]) for c in s.split(";") if c})
        ctx["units"] = [(c, "non-standard", "converted") for c in fixed]

    if comparison is not None and "total_abs_error_pct" in comparison:
        rows = []
        for r in comparison.sort_values("total_abs_error_pct").to_dict("records"):
            rows.append({"model": r["model"], "tae": _num(r.get("total_abs_error_pct"), ".1f"),
                         "mae": _num(r.get("mae_kwh"), ".0f"), "rmse": _num(r.get("rmse_kwh"), ".0f"),
                         "r2": _num(r.get("r2"), ".3f"), "imp": _num(r.get("improvement_vs_baseline_pct"), "+.0f"),
                         "djf": _num(r.get("tae_pct_DJF"), ".1f"), "mam": _num(r.get("tae_pct_MAM"), ".1f"),
                         "jja": _num(r.get("tae_pct_JJA"), ".1f"), "son": _num(r.get("tae_pct_SON"), ".1f")})
        ctx["models"] = rows
        ctx["chart_models"] = chart_model_comparison(comparison)
        ctx["best_tae"] = f"{rows[0]['tae']}%" if rows else "n/a"
    elif comparison is not None and "note" in comparison:
        ctx["model_note"] = str(comparison["note"].iloc[0])

    if alerts is not None and len(alerts):
        for col in ("type", "note"):
            alerts[col] = _text(alerts[col])
        year = int(pd.to_datetime(alerts["date"]).dt.year.max())
        ctx["eval_year"] = year
        ctx["chart_alerts"] = chart_actual_vs_expected(alerts, year)
        if "warning_threshold" in alerts:
            ctx["warning"] = f"{alerts['warning_threshold'].median():.3f}"
        counts = alerts.groupby(["severity", alerts["type"].replace("", "-")]).size()
        ctx["alert_counts"] = [(f"{s} / {t}", int(n)) for (s, t), n in counts.items()]
        worst = alerts[alerts["severity"].isin(["critical", "warning"])].copy()
        worst["shortfall"] = worst["expected_kwh"] - worst["actual_kwh"]
        ctx["worst"] = worst.sort_values("shortfall", ascending=False).head(10).to_dict("records")

    if evaluation is not None:
        ev = evaluation[evaluation["mode"] == mode] if "mode" in evaluation else evaluation

        def val(section, group, metric):
            r = ev[(ev["section"] == section) & (ev["group"] == group) & (ev["metric"] == metric)]["value"]
            return r.iloc[0] if len(r) else None

        ctx["recall"] = _fmt_pct(val("a_outage_recall", "all", "recall"))
        ctx["false_alarm"] = _fmt_pct(val("b_false_alarms", "all", "rate"))
        basis = val("context", "thresholds", "threshold_basis")
        ctx["threshold_basis"] = "" if basis in (None, "calibrated") else str(basis)
        rows = [("Outage days caught", ctx["recall"]), ("False alarms on usable days", ctx["false_alarm"])]
        for s in ("DJF", "MAM", "JJA", "SON"):
            rows.append((f"False alarms {s}", _fmt_pct(val("b_false_alarms", s, "rate"))))
        for scale in ("0.9", "0.8", "0.7", "0.5"):
            loss = round((1 - float(scale)) * 100)
            rows.append((f"Simulated {loss}% loss detected",
                         _fmt_pct(val("c_simulated_faults", f"scale_{scale}", "detection_rate"))))
        soil = val("d_soiling", "detection", "days_to_first_sustained_alert")
        rows.append(("Simulated soiling: days to detection", soil if soil is not None else "n/a"))
        ctx["eval_rows"] = rows

    ctx["fcomp"], ctx["fimp"] = _feature_tables(site_dir)

    if tz is not None and (tz["month"] == "overall").any():
        o = tz[tz["month"] == "overall"].iloc[0]
        name = o.get("suggested_timezone")
        ctx["tz_name"] = name if isinstance(name, str) and name else "not enough data"
        ctx["tz_dst"] = o.get("dst_detected", "n/a")
        ctx["tz_offset"] = o.get("rounded_offset_h", "n/a")

    html = Environment(autoescape=True).from_string(TEMPLATE).render(**ctx)
    out = site_dir / "report.html"
    out.write_text(html, encoding="utf-8")
    return out
