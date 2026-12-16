"""SunSentry web API: a thin FastAPI layer around the unchanged solarcheck pipeline.

Run from the solar_pipeline folder:
    uv run uvicorn api.main:app --port 8000
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .ingest_upload import UploadError, build_site, extract_zip, guess_mapping, headers, preview, write_config, ROLES
from .results import build_results

ROOT = Path(__file__).resolve().parent.parent          # solar_pipeline/
DEMO_DIR = Path(__file__).resolve().parent / "demo"     # preloaded results for 1283 / 1433
WORK = ROOT / "webapp_data"                             # everything the web app writes
UPLOADS = WORK / "uploads"
SITES = WORK / "sites"
OUTPUTS = WORK / "outputs"
WEB_DIST = ROOT / "web" / "dist"
MAX_UPLOAD_BYTES = 300 * 1024 * 1024

for d in (UPLOADS, SITES, OUTPUTS):
    d.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="SunSentry API", version="1.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                   allow_methods=["*"], allow_headers=["*"])

DEMOS = {
    "1283": {"title": "Office campus, Golden CO", "blurb": "408 kW rooftop, 2013-2014, 15-second data. Random forest model."},
    "1433": {"title": "Research building, Golden CO", "blurb": "449 kW rooftop, 2015, 15-minute data. Hidden July half-array fault."},
}

JOBS: dict[str, dict] = {}
JOB_LOCK = threading.Lock()
STEPS = ["load", "check", "daily", "train", "alerts", "report"]


# ---------------------------------------------------------------- helpers
def _safe_id(value: str) -> str:
    if not value.isalnum():
        raise HTTPException(400, "Invalid id")
    return value


def _upload_files(upload_id: str) -> list[Path]:
    folder = UPLOADS / _safe_id(upload_id) / "csv"
    if not folder.is_dir():
        raise HTTPException(404, "Upload not found. Upload the files again.")
    files = sorted(folder.glob("*.csv"))
    if not files:
        raise HTTPException(400, "The upload holds no CSV files.")
    return files


# ---------------------------------------------------------------- endpoints
@app.get("/api/health")
def health() -> dict:
    return {"ok": True}


@app.get("/api/sites")
def list_sites() -> dict:
    demos = []
    for sid, meta in DEMOS.items():
        res = build_results(DEMO_DIR / f"system_{sid}", DEMO_DIR / f"system_{sid}.yaml")
        demos.append({
            "id": sid, "kind": "demo", **meta,
            "name": res["site"].get("name"),
            "error_pct": res.get("model", {}).get("error_pct"),
            "model": res.get("model", {}).get("name"),
        })
    uploaded = []
    for cfg in sorted(SITES.glob("*/config.yaml")):
        sid = cfg.parent.name
        has_results = (OUTPUTS / f"system_{sid}" / "daily.csv").is_file()
        res = build_results(OUTPUTS / f"system_{sid}", cfg) if has_results else {"site": {}}
        uploaded.append({"id": sid, "kind": "uploaded", "name": res["site"].get("name") or f"Site {sid}",
                         "has_results": has_results, "error_pct": res.get("model", {}).get("error_pct")})
    return {"demos": demos, "uploaded": uploaded}


@app.get("/api/results/{kind}/{site_id}")
def results(kind: str, site_id: str) -> dict:
    site_id = _safe_id(site_id)
    if kind == "demo":
        if site_id not in DEMOS:
            raise HTTPException(404, "Unknown demo site")
        res = build_results(DEMO_DIR / f"system_{site_id}", DEMO_DIR / f"system_{site_id}.yaml", DEMOS[site_id])
    elif kind == "uploaded":
        out = OUTPUTS / f"system_{site_id}"
        if not out.is_dir():
            raise HTTPException(404, "No results yet for this site. Run the pipeline first.")
        res = build_results(out, SITES / site_id / "config.yaml")
    else:
        raise HTTPException(404, "Unknown kind")
    res["kind"] = kind
    res["id"] = site_id
    return res


@app.post("/api/upload")
async def upload(files: list[UploadFile] = File(...)) -> dict:
    upload_id = uuid.uuid4().hex[:12]
    raw = UPLOADS / upload_id / "raw"
    csv_dir = UPLOADS / upload_id / "csv"
    raw.mkdir(parents=True)
    csv_dir.mkdir(parents=True)
    total = 0
    try:
        for f in files:
            name = Path(f.filename or "file").name
            if not name.lower().endswith((".csv", ".zip")):
                raise UploadError(f"{name}: only .csv and .zip files are accepted.")
            target = raw / name
            with open(target, "wb") as out:
                while chunk := await f.read(1 << 20):
                    total += len(chunk)
                    if total > MAX_UPLOAD_BYTES:
                        raise UploadError("Upload is larger than 300 MB. Upload a shorter period.")
                    out.write(chunk)
            if name.lower().endswith(".zip"):
                extract_zip(target, csv_dir)
            else:
                shutil.copy2(target, csv_dir / name)
        csv_files = sorted(csv_dir.glob("*.csv"))
        if not csv_files:
            raise UploadError("No CSV files found in the upload.")
        cols_by_file = headers(csv_files)
    except UploadError as exc:
        shutil.rmtree(UPLOADS / upload_id, ignore_errors=True)
        raise HTTPException(400, str(exc)) from exc

    all_cols: list[str] = []
    for cols in cols_by_file.values():
        all_cols += [c for c in cols if c not in all_cols]
    return {
        "upload_id": upload_id,
        "files": len(csv_files),
        "size_mb": round(total / 1e6, 2),
        "columns": all_cols,
        "guess": guess_mapping(all_cols),
        "preview": preview(csv_files),
        "roles": {k: {"label": v[2], "required": v[1]} for k, v in ROLES.items()},
    }


class SiteIn(BaseModel):
    upload_id: str
    name: str = Field(min_length=1, max_length=80)
    system_id: int | None = None
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    capacity_kw: float = Field(gt=0)
    tilt_deg: float | None = None
    azimuth_deg: float | None = None
    timezone: str | None = None
    power_unit: str = "auto"   # auto | kW | W | MW
    mapping: dict[str, str | None]


@app.post("/api/sites")
def create_site(body: SiteIn) -> dict:
    files = _upload_files(body.upload_id)
    sid = str(body.system_id) if body.system_id else str(90000 + len(list(SITES.glob("*"))) + 1)
    if sid in DEMOS:
        raise HTTPException(400, "That system id is used by a demo site. Pick another.")
    sid = _safe_id(sid)
    site_dir = SITES / sid
    data_dir = site_dir / "data"
    prefix = f"site_{sid}"
    try:
        check = build_site(files, body.mapping, data_dir, prefix, body.latitude, body.longitude, body.timezone)
    except UploadError as exc:
        raise HTTPException(400, str(exc)) from exc
    if check["ok"]:
        units = {"ac_power_kw": body.power_unit} if body.power_unit in ("kW", "W", "MW") else None
        site = body.model_dump()
        site["system_id"] = int(sid)
        write_config(site_dir / "config.yaml", site, {**body.mapping, "timestamp": check["timestamp_column"]}, data_dir, prefix,
                     check["summary"]["years"], units)
    check["site_id"] = sid
    return check


def _run_job(job_id: str, sid: str) -> None:
    job = JOBS[job_id]
    cmd = [sys.executable, "-m", "solarcheck.cli", "run", str(SITES / sid / "config.yaml"), "--out", str(OUTPUTS)]
    try:
        proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace")
        for line in proc.stdout:  # type: ignore[union-attr]
            line = line.rstrip()
            job["log"].append(line)
            job["log"] = job["log"][-300:]
            if line.startswith("=====") and "/" in line:
                parts = line.strip("= ").split()
                if len(parts) >= 2:
                    job["step"] = parts[1]
                    try:
                        job["step_index"] = int(parts[0].split("/")[0])
                    except ValueError:
                        pass
        proc.wait()
        job["exit_code"] = proc.returncode
        job["status"] = "done" if proc.returncode == 0 else "stopped"
        if proc.returncode != 0:
            stop = [l for l in job["log"] if "stopped at" in l.lower() or "Stopped" in l]
            job["message"] = stop[-1] if stop else "The pipeline stopped early; see the log."
    except Exception as exc:  # noqa: BLE001
        job["status"] = "failed"
        job["message"] = str(exc)
    finally:
        job["finished"] = time.time()


@app.post("/api/run/{site_id}")
def run(site_id: str) -> dict:
    sid = _safe_id(site_id)
    if not (SITES / sid / "config.yaml").is_file():
        raise HTTPException(404, "Site not found. Create it first.")
    with JOB_LOCK:
        if any(j["status"] == "running" for j in JOBS.values()):
            raise HTTPException(409, "Another site is being processed. Try again in a minute.")
        job_id = uuid.uuid4().hex[:12]
        JOBS[job_id] = {"id": job_id, "site_id": sid, "status": "running", "step": "starting",
                        "step_index": 0, "steps": STEPS, "log": [], "started": time.time(), "message": None}
    threading.Thread(target=_run_job, args=(job_id, sid), daemon=True).start()
    return {"job_id": job_id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str) -> dict:
    job = JOBS.get(_safe_id(job_id))
    if not job:
        raise HTTPException(404, "Job not found")
    return {**job, "log": job["log"][-40:], "elapsed_s": round(time.time() - job["started"], 1)}


# ---------------------------------------------------------------- front-end
if WEB_DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        file = (WEB_DIST / path).resolve()
        if path and file.is_file() and WEB_DIST.resolve() in file.parents:
            return FileResponse(file)
        return FileResponse(WEB_DIST / "index.html")
