"""SunSentry upload service for Vercel (serverless).

Each request is independent, so one call does everything: read the uploaded files, check them, write a
temporary site config, run the pipeline (daily -> train -> alerts) and return the dashboard results.
Nothing is stored after the request ends. The demo sites are served as static JSON by the website itself.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parent.parent / "_server"
sys.path.insert(0, str(SERVER_DIR))
os.environ.setdefault("MPLCONFIGDIR", str(Path(tempfile.gettempdir()) / "mpl"))

import typer  # noqa: E402
from fastapi import FastAPI, File, Form, HTTPException, UploadFile  # noqa: E402

from ingest_upload import ROLES, UploadError, build_site, extract_zip, guess_mapping, headers, preview, write_config  # noqa: E402
from results import build_results  # noqa: E402

app = FastAPI(title="SunSentry API (serverless)")
TMP_ROOT = Path(tempfile.gettempdir()) / "sunsentry"
MAX_BYTES = 4_400_000  # Vercel's request body limit is about 4.5 MB


async def _save(files: list[UploadFile], work: Path) -> list[Path]:
    raw, csv_dir = work / "raw", work / "csv"
    raw.mkdir(parents=True)
    csv_dir.mkdir(parents=True)
    total = 0
    for f in files:
        name = Path(f.filename or "file").name
        if not name.lower().endswith((".csv", ".zip")):
            raise UploadError(f"{name}: only .csv and .zip files are accepted.")
        data = await f.read()
        total += len(data)
        if total > MAX_BYTES:
            raise UploadError("The online version accepts up to about 4 MB per upload. Zip your CSV files, or upload a shorter period.")
        (raw / name).write_bytes(data)
        if name.lower().endswith(".zip"):
            extract_zip(raw / name, csv_dir)
        else:
            shutil.copy2(raw / name, csv_dir / name)
    found = sorted(csv_dir.glob("*.csv"))
    if not found:
        raise UploadError("No CSV files found in the upload.")
    return found


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "mode": "serverless"}


@app.post("/api/inspect")
async def inspect(files: list[UploadFile] = File(...)) -> dict:
    work = TMP_ROOT / uuid.uuid4().hex[:12]
    try:
        csvs = await _save(files, work)
        cols_by_file = headers(csvs)
        all_cols: list[str] = []
        for cols in cols_by_file.values():
            all_cols += [c for c in cols if c not in all_cols]
        size = sum(p.stat().st_size for p in (work / "raw").iterdir())
        return {
            "upload_id": work.name, "files": len(csvs), "size_mb": round(size / 1e6, 2), "columns": all_cols,
            "guess": guess_mapping(all_cols), "preview": preview(csvs),
            "roles": {k: {"label": v[2], "required": v[1]} for k, v in ROLES.items()},
        }
    except UploadError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)


@app.post("/api/analyze")
async def analyze(files: list[UploadFile] = File(...), site: str = Form(...)) -> dict:
    try:
        body = json.loads(site)
        mapping = body.get("mapping") or {}
        for key in ("name", "latitude", "longitude", "capacity_kw"):
            if body.get(key) in (None, ""):
                raise UploadError(f"Missing site detail: {key}")
    except (ValueError, UploadError) as exc:
        raise HTTPException(400, str(exc)) from exc

    sid = "90001"
    work = TMP_ROOT / uuid.uuid4().hex[:12]
    try:
        csvs = await _save(files, work)
        data_dir = work / "data"
        prefix = f"site_{sid}"
        check = build_site(csvs, mapping, data_dir, prefix, float(body["latitude"]), float(body["longitude"]),
                           body.get("timezone") or None)
        check["site_id"] = sid
        if not check["ok"]:
            return {"check": check}
        units = {"ac_power_kw": body["power_unit"]} if body.get("power_unit") in ("kW", "W", "MW") else None
        cfg_path = work / "config.yaml"
        write_config(cfg_path, {**body, "system_id": int(sid)}, {**mapping, "timestamp": check["timestamp_column"]}, data_dir, prefix, check["summary"]["years"], units,
                     feature_set="basic")  # online: no pvlib clear-sky model

        from solarcheck import cli  # imported here: heavy

        out = work / "outputs"
        log = io.StringIO()
        stopped_at = None
        steps = [
            ("daily", lambda: cli.daily(cfg_path, out)),
            ("train", lambda: cli.train(cfg_path, out, None, None)),
            ("alerts", lambda: cli.alerts(cfg_path, out, None, "global", None)),
        ]
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            for name, step in steps:
                try:
                    step()
                except typer.Exit as exc:
                    if getattr(exc, "exit_code", 0):
                        stopped_at = name
                        break
        site_out = out / f"system_{sid}"
        if not (site_out / "daily.csv").is_file():
            tail = "\n".join(log.getvalue().strip().splitlines()[-8:])
            raise HTTPException(422, f"The pipeline could not build daily totals from this data.\n{tail}")
        results = build_results(site_out, cfg_path)
        results["cleaning"] = check.get("notes", [])
        results["run"] = {"stopped_at": stopped_at, "log_tail": log.getvalue().strip().splitlines()[-30:]}
        return {"check": check, "results": results}
    except UploadError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        shutil.rmtree(work, ignore_errors=True)
