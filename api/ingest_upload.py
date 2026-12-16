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
    "ac_power": [r"ac_power_metered", r"ac_power", r"meter.*power", r"power.*kw", r"^power", r"power", r"ac_output", r"meter"],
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


_TS_NAMES = [r"utc_measured_on", r"measured_on", r"timestamp", r"date_?time", r"utc", r"^time", r"^date"]


def _guess_timezone(lat: float | None, lon: float | None, given: str | None) -> str:
    """IANA time zone for converting UTC readings to local clock time (rough lookup from the site's location)."""
    if given:
        return given
    if lat is None or lon is None:
        return "UTC"
    if 24 <= lat <= 50 and -125 <= lon <= -66:          # contiguous US
        if lon < -114.5:
            return "America/Los_Angeles"
        if lon < -101:
            return "America/Denver"
        if lon < -86.5:
            return "America/Chicago"
        return "America/New_York"
    if 23.5 <= lat <= 37.5 and 60.5 <= lon <= 75.5:     # Pakistan
        return "Asia/Karachi"
    if 6 <= lat <= 36 and 68 <= lon <= 97.5:            # India
        return "Asia/Kolkata"
    offset = int(round(lon / 15.0))                      # elsewhere: fixed offset, no daylight saving
    return "UTC" if offset == 0 else f"Etc/GMT{'-' if offset > 0 else '+'}{abs(offset)}"


def _file_time_column(cols: list[str], preferred: str | None) -> str | None:
    if preferred and preferred in cols:
        return preferred
    lowered = {c: c.lower() for c in cols}
    for pattern in _TS_NAMES:
        for col, low in lowered.items():
            if re.search(pattern, low):
                return col
    return None


def _clean_units(df: pd.DataFrame, wanted: dict[str, str], notes: list[str]) -> None:
    """Convert clearly-Fahrenheit temperatures to Celsius and mph / km/h wind to m/s, in place."""
    for role, limit in (("ambient_temp", 50.0), ("module_temp", 90.0)):
        col = wanted.get(role)
        if not col or col not in df:
            continue
        vals = pd.to_numeric(df[col], errors="coerce")
        named_f = bool(re.search(r"(_f$|degf|fahrenheit|_f_)", col.lower()))
        if vals.notna().any() and (named_f or vals.quantile(0.95) > limit):
            df[col] = ((vals - 32.0) * 5.0 / 9.0).round(2)
            notes.append(f"{ROLES[role][2]} ({col}) looked like °F, so it was converted to °C.")
    col = wanted.get("wind")
    if col and col in df:
        low = col.lower()
        if "mph" in low:
            df[col] = (pd.to_numeric(df[col], errors="coerce") * 0.44704).round(2)
            notes.append(f"Wind speed ({col}) was in mph and was converted to m/s.")
        elif "kmh" in low or "km_h" in low:
            df[col] = (pd.to_numeric(df[col], errors="coerce") / 3.6).round(2)
            notes.append(f"Wind speed ({col}) was in km/h and was converted to m/s.")


def build_site(
    csv_files: list[Path],
    mapping: dict[str, str | None],
    data_dir: Path,
    file_prefix: str,
    latitude: float | None = None,
    longitude: float | None = None,
    timezone: str | None = None,
) -> dict:
    """Clean and merge the uploaded files, write one CSV per day, and return the requirement check.

    Cleaning done automatically:
      - each file may have its own time column (e.g. measured_on in one, utc_measured_on in another);
      - UTC time columns are converted to the site's local clock time;
      - files with different reading intervals (e.g. 5 and 15 min) are averaged onto one common grid;
      - Fahrenheit temperatures and mph wind are converted to SI units.
    """
    ts_out = mapping.get("timestamp") or "timestamp"
    wanted = {role: col for role, col in mapping.items() if col and role != "timestamp"}
    measure_cols = set(wanted.values())
    tz_name = _guess_timezone(latitude, longitude, timezone)
    notes: list[str] = []

    pieces: list[tuple[pd.DataFrame, float]] = []
    utc_files: list[str] = []
    for path in csv_files:
        cols = [str(c) for c in pd.read_csv(path, nrows=0).columns]
        use = [c for c in measure_cols if c in cols]
        if not use:
            continue
        tcol = _file_time_column(cols, mapping.get("timestamp"))
        if not tcol:
            notes.append(f"{path.name}: no time column found, so the file was skipped.")
            continue
        part = pd.read_csv(path, usecols=list({tcol, *use}), low_memory=False)
        is_utc = "utc" in tcol.lower()
        t = pd.to_datetime(part[tcol], errors="coerce", utc=is_utc)
        if getattr(t.dt, "tz", None) is not None:
            if is_utc or str(t.dt.tz) == "UTC":
                t = t.dt.tz_convert(tz_name)
                utc_files.append(path.name)
            t = t.dt.tz_localize(None)
        part = part.drop(columns=[tcol]).apply(pd.to_numeric, errors="coerce")
        part.index = t
        part = part[part.index.notna()]
        if part.empty:
            continue
        part = part[~part.index.duplicated(keep="first")].sort_index()
        step = pd.Series(part.index).diff().dt.total_seconds().median()
        pieces.append((part, float(step) if step == step and step else 900.0))
    if not pieces:
        raise UploadError("No uploaded file has a readable time column plus one of the mapped measurement columns.")
    if utc_files:
        notes.append(f"Times in {', '.join(sorted(set(utc_files)))} were in UTC and were converted to local time ({tz_name}).")

    # one common time grid: the coarsest reading interval among the files (at most 1 hour)
    steps = sorted({round(s) for _, s in pieces})
    grid = int(min(max(steps), 3600))
    frames = []
    for part, step in pieces:
        if len(steps) > 1 and round(step) < grid:
            part = part.resample(f"{grid}s", label="right", closed="right").mean()
        frames.append(part)
    if len(steps) > 1:
        notes.append(f"Files had different reading intervals ({', '.join(f'{s/60:g} min' for s in steps)}), "
                     f"so they were averaged onto one {grid/60:g}-minute grid.")

    df = pd.concat(frames)
    df = df.groupby(level=0, sort=True).first()
    if len(df) > MAX_ROWS:
        raise UploadError(f"Too many rows ({len(df):,}). Upload at most about one year of 1-15 minute data.")
    df.index.name = ts_out
    df = df.reset_index()
    _clean_units(df, wanted, notes)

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

    days = df[ts_out].dt.date
    step = df[ts_out].diff().dt.total_seconds().median()
    summary = {
        "rows": int(len(df)),
        "first": str(df[ts_out].min()),
        "last": str(df[ts_out].max()),
        "days": int(days.nunique()),
        "interval_min": round(step / 60, 2) if step and step == step else None,
        "years": sorted({int(d.year) for d in days.unique()}),
        "timezone": tz_name,
    }
    if summary["days"] < 30:
        checks.append({"role": "history", "label": "History length", "column": None, "required": False,
                       "filled_pct": None, "status": "weak",
                       "note": "Less than 30 days: the model falls back to the physics estimate."})

    if ok:
        data_dir.mkdir(parents=True, exist_ok=True)
        for old in data_dir.glob("*.csv"):
            old.unlink()
        out = df.copy()
        out[ts_out] = out[ts_out].dt.strftime("%Y-%m-%d %H:%M:%S")
        for day, part in out.groupby(days.values):
            part.to_csv(data_dir / f"{file_prefix}__date_{day:%Y_%m_%d}.csv", index=False)

    return {"ok": ok, "checks": checks, "summary": summary, "notes": notes, "timestamp_column": ts_out,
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
