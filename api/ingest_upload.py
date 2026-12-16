"""Turn a company's uploaded CSV/ZIP files into the per-day files and YAML config the pipeline reads.

Works with one long multi-day CSV, many daily CSVs, or several CSVs that each hold different
columns for the same timestamps (for example a meter file and a weather-station file).
"""

from __future__ import annotations

import re
import zipfile
from pathlib import Path, PurePosixPath

import pandas as pd
import yaml

ROLES = {
    # role: (standard pipeline name, required?, label)
    "timestamp": ("timestamp", True, "Timestamp"),
    "ac_power": ("ac_power_kw", True, "AC power"),
    "poa": ("poa_irradiance_w_m2", True, "Plane-of-array irradiance (sunlight on the panels)"),
    "ambient_temp": ("ambient_temp_c", False, "Ambient temperature"),
    "module_temp": ("module_temp_c", False, "Module temperature"),
    "wind": ("wind_m_s", False, "Wind speed"),
}

_GUESS = {
    "timestamp": [r"measured_on", r"timestamp", r"date_?time", r"^time", r"^date"],
    "ac_power": [r"ac_power_metered", r"ac_power", r"meter.*power", r"power.*kw", r"^power", r"power"],
    "poa": [r"poa", r"plane.of.array", r"irradiance_poa", r"irradiance"],
    "ambient_temp": [r"ambient", r"air_temp", r"outdoor"],
    "module_temp": [r"module_temp", r"panel_temp", r"back.?of.?module", r"module"],
    "wind": [r"wind_speed", r"wind"],
}

MAX_ROWS = 3_000_000  # safety limit for the in-memory merge


class UploadError(ValueError):
    pass


def extract_zip(zip_path: Path, dest: Path) -> list[Path]:
    """Extract only .csv members, flattening paths, refusing anything that escapes dest."""
    out: list[Path] = []
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = PurePosixPath(info.filename).name
            if not name.lower().endswith(".csv") or name.startswith("."):
                continue
            target = dest / name
            i = 1
            while target.exists():
                target = dest / f"{target.stem}_{i}{target.suffix}"
                i += 1
            with zf.open(info) as src, open(target, "wb") as dst:
                while chunk := src.read(1 << 20):
                    dst.write(chunk)
            out.append(target)
    return out


def headers(csv_files: list[Path]) -> dict[str, list[str]]:
    """Column names per file (header row only)."""
    result = {}
    for path in csv_files:
        try:
            result[path.name] = [str(c) for c in pd.read_csv(path, nrows=0).columns]
        except Exception as exc:  # noqa: BLE001 - report unreadable files to the user
            raise UploadError(f"Could not read {path.name} as CSV: {exc}") from exc
    return result


def guess_mapping(columns: list[str]) -> dict[str, str | None]:
    lowered = {c: c.lower() for c in columns}
    used: set[str] = set()
    mapping: dict[str, str | None] = {}
    for role, patterns in _GUESS.items():
        choice = None
        for pattern in patterns:
            for col, low in lowered.items():
                if col in used:
                    continue
                if role == "ac_power" and ("dc" in low or "inv" in low):
                    continue
                if role == "poa" and ("ghi" in low or "global_horiz" in low):
                    continue
                if re.search(pattern, low):
                    choice = col
                    break
            if choice:
                break
        if choice:
            used.add(choice)
        mapping[role] = choice
    return mapping


def preview(csv_files: list[Path], rows: int = 5) -> list[dict]:
    first = csv_files[0]
    df = pd.read_csv(first, nrows=rows)
    return [{k: (None if pd.isna(v) else str(v)) for k, v in r.items()} for r in df.to_dict(orient="records")]


def build_site(
    csv_files: list[Path],
    mapping: dict[str, str | None],
    data_dir: Path,
    file_prefix: str,
) -> dict:
    """Merge the uploaded files on timestamp and write one CSV per day. Returns the requirement check."""
    ts_col = mapping.get("timestamp")
    if not ts_col:
        raise UploadError("Choose which column holds the timestamp.")
    wanted = {role: col for role, col in mapping.items() if col}

    frames = []
    for path in csv_files:
        cols = [str(c) for c in pd.read_csv(path, nrows=0).columns]
        if ts_col not in cols:
            continue
        use = [c for c in set(wanted.values()) if c in cols]
        if len(use) <= 1:
            continue
        frames.append(pd.read_csv(path, usecols=use, low_memory=False))
    if not frames:
        raise UploadError(f"No uploaded file has the timestamp column '{ts_col}' plus a measurement column.")

    df = pd.concat(frames, ignore_index=True)
    if len(df) > MAX_ROWS:
        raise UploadError(f"Too many rows ({len(df):,}). Upload at most about one year of 1-15 minute data.")
    df[ts_col] = pd.to_datetime(df[ts_col], errors="coerce", utc=False)
    if getattr(df[ts_col].dt, "tz", None) is not None:
        df[ts_col] = df[ts_col].dt.tz_localize(None)
    df = df.dropna(subset=[ts_col])
    if df.empty:
        raise UploadError(f"The timestamp column '{ts_col}' could not be read as dates.")
    # rows from different files with the same timestamp become one row
    df = df.groupby(ts_col, sort=True).first().reset_index()

    def present(role: str) -> float:
        col = wanted.get(role)
        if not col or col not in df:
            return 0.0
        return float(pd.to_numeric(df[col], errors="coerce").notna().mean() * 100)

    checks = []
    ok = True
    for role, (std, required, label) in ROLES.items():
        if role == "timestamp":
            continue
        pct = present(role)
        status = "ok" if pct >= 50 else ("weak" if pct > 0 else "missing")
        if required and status == "missing":
            ok = False
        checks.append({
            "role": role, "label": label, "column": wanted.get(role), "required": required,
            "filled_pct": round(pct, 1), "status": status,
        })

    days = df[ts_col].dt.date
    step = df[ts_col].diff().dt.total_seconds().median()
    summary = {
        "rows": int(len(df)),
        "first": str(df[ts_col].min()),
        "last": str(df[ts_col].max()),
        "days": int(days.nunique()),
        "interval_min": round(step / 60, 2) if step and step == step else None,
        "years": sorted({int(d.year) for d in days.unique()}),
    }
    if summary["days"] < 30:
        checks.append({"role": "history", "label": "History length", "column": None, "required": False,
                       "filled_pct": None, "status": "weak",
                       "note": "Less than 30 days: the model falls back to the physics estimate."})

    if ok:
        data_dir.mkdir(parents=True, exist_ok=True)
        for old in data_dir.glob("*.csv"):
            old.unlink()
        df[ts_col] = df[ts_col].dt.strftime("%Y-%m-%d %H:%M:%S")
        for day, part in df.groupby(days.values):
            part.to_csv(data_dir / f"{file_prefix}__date_{day:%Y_%m_%d}.csv", index=False)

    return {"ok": ok, "checks": checks, "summary": summary,
            "message": "Ready to run." if ok else
            "Power and plane-of-array irradiance are both required. Map those columns, or upload files that contain them."}


def write_config(path: Path, site: dict, mapping: dict[str, str | None], data_dir: Path,
                 file_prefix: str, years: list[int], units: dict[str, str] | None = None,
                 feature_set: str = "extended") -> None:
    required = {mapping["timestamp"]: "timestamp", mapping["ac_power"]: "ac_power_kw",
                mapping["poa"]: "poa_irradiance_w_m2"}
    for role in ("ambient_temp", "module_temp", "wind"):
        if mapping.get(role):
            required[mapping[role]] = ROLES[role][0]
    cfg = {
        "site": {
            "system_id": int(site["system_id"]),
            "name": site.get("name") or f"Site {site['system_id']}",
            "latitude": float(site["latitude"]),
            "longitude": float(site["longitude"]),
            "capacity_kw": float(site["capacity_kw"]),
            "tilt_deg": None if site.get("tilt_deg") in (None, "") else float(site["tilt_deg"]),
            "azimuth_deg": None if site.get("azimuth_deg") in (None, "") else float(site["azimuth_deg"]),
            "timezone": site.get("timezone") or None,
        },
        "data": {
            "path": str(data_dir.resolve()).replace("\\", "/"),
            "file_pattern": f"{file_prefix}__date_*.csv",
            "date_from_filename": "%Y_%m_%d",
            "years": years,
        },
        "columns": {"required": required, "optional": {}},
        "model": {"feature_set": feature_set},
    }
    if units:
        cfg["units"] = units
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Written by the SunSentry web app from an uploaded dataset.\n"
                    + yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
