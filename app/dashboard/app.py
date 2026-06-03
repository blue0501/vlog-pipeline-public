"""
Vlog Pipeline Dashboard — FastAPI (MiroFish / MiniMax workflow)
"""
import json
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

app = FastAPI(title="Vlog Pipeline Dashboard")

APP_DIR = Path(__file__).parent.parent
DATA_DIR = APP_DIR / "data"
LOGS_DIR = DATA_DIR / "logs"

# Path validation helpers (used by /media/mirofish/ route)
_SAFE_NAME_RE = re.compile(r"^[a-zA-Z0-9_.\-]+$")


def _validate_path_params(*parts: str):
    """Validate path params to prevent traversal attacks."""
    for p in parts:
        if not _SAFE_NAME_RE.match(p):
            raise HTTPException(400, f"Invalid path parameter: {p}")


def _safe_file(base: Path, *parts: str) -> Path:
    """Resolve a file path safely under DATA_DIR."""
    _validate_path_params(*parts)
    path = base.joinpath(*parts).resolve()
    if not str(path).startswith(str(DATA_DIR.resolve())):
        raise HTTPException(403, "Access denied")
    return path


# ── API ───────────────────────────────────────────────────────────────────────

@app.get("/api/status")
def get_status():
    """Overview: disk usage, MiroFish run state, manifest count."""
    disk = shutil.disk_usage("/")
    disk_info = {
        "total_gb": round(disk.total / 1e9, 1),
        "used_gb": round(disk.used / 1e9, 1),
        "free_gb": round(disk.free / 1e9, 1),
        "used_pct": round(disk.used / disk.total * 100, 1),
    }

    # MiroFish run state (written by driver.py during generation)
    run_state = None
    run_state_file = DATA_DIR / "mirofish" / "run_state.json"
    if run_state_file.exists():
        try:
            run_state = json.loads(run_state_file.read_text(encoding="utf-8"))
        except Exception:
            pass

    # Count manifests in uploads dir
    uploads_dir = DATA_DIR / "mirofish" / "uploads"
    manifest_count = 0
    if uploads_dir.exists():
        manifest_count = len(list(uploads_dir.glob("manifest*.json")))

    # Count generated episodes
    mirofish_dir = DATA_DIR / "mirofish"
    episode_count = 0
    if mirofish_dir.exists():
        episode_count = sum(1 for d in mirofish_dir.iterdir()
                           if d.is_dir() and d.name.startswith("ep_"))

    return {
        "time": datetime.now().isoformat(),
        "disk": disk_info,
        "run_state": run_state,
        "manifests": manifest_count,
        "episodes": episode_count,
    }


@app.get("/api/logs")
def get_logs(lines: int = 200):
    """View recent log lines (mirofish.log preferred, falls back to pipeline.log)."""
    log_file = LOGS_DIR / "mirofish.log"
    if not log_file.exists():
        log_file = LOGS_DIR / "pipeline.log"
    if not log_file.exists():
        return {"lines": [], "total": 0}
    all_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    return {"lines": all_lines[-lines:], "total": len(all_lines)}


# ── MiroFish routes ──────────────────────────────────────────────────────────

from dashboard._mirofish_routes import router as mf_router, MIROFISH_DIR
app.include_router(mf_router)


@app.get("/media/mirofish/{ep_id}/{filename}")
def serve_mf_media(ep_id: str, filename: str):
    """Serve MiroFish episode media (slides, audio, video)."""
    _validate_path_params(ep_id, filename)
    f = _safe_file(MIROFISH_DIR, ep_id, filename)
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    media_types = {"png": "image/png", "jpg": "image/jpeg", "mp4": "video/mp4", "mp3": "audio/mpeg"}
    mt = media_types.get(ext, "application/octet-stream")
    return FileResponse(f, media_type=mt,
                        headers={"Content-Disposition": f"inline; filename={filename}"})


# ── Scriptgen 资源上传 ──────────────────────────────────────────────────────

SCRIPTGEN_DIR = DATA_DIR / "scriptgen"
SCRIPTGEN_DIR.mkdir(parents=True, exist_ok=True)


@app.get("/api/scriptgen/series")
def list_scriptgen_series():
    """列出所有系列资源目录"""
    series = []
    if SCRIPTGEN_DIR.exists():
        for d in sorted(SCRIPTGEN_DIR.iterdir()):
            if d.is_dir():
                files = [f.name for f in d.iterdir() if f.is_file()]
                series.append({"id": d.name, "files": files})
    return {"series": series}


@app.post("/api/scriptgen/upload/{series_id}")
async def upload_scriptgen_file(series_id: str, file: UploadFile = File(...)):
    """上传资源文件到 /app/data/scriptgen/{series_id}/

    支持: outline.json, bible.md, outline_enriched.json, manifest.json 等
    """
    _validate_path_params(series_id)
    series_dir = SCRIPTGEN_DIR / series_id
    series_dir.mkdir(parents=True, exist_ok=True)

    # 安全文件名
    filename = file.filename or "unknown"
    if not _SAFE_NAME_RE.match(filename.replace(".", "_").replace("-", "_")):
        raise HTTPException(400, f"Invalid filename: {filename}")

    dest = series_dir / filename
    content = await file.read()
    dest.write_bytes(content)

    return {"ok": True, "path": f"/app/data/scriptgen/{series_id}/{filename}", "size": len(content)}


@app.get("/api/scriptgen/files/{series_id}")
def list_scriptgen_files(series_id: str):
    """列出某系列的所有资源文件"""
    _validate_path_params(series_id)
    series_dir = SCRIPTGEN_DIR / series_id
    if not series_dir.exists():
        raise HTTPException(404, f"Series not found: {series_id}")
    files = []
    for f in sorted(series_dir.iterdir()):
        if f.is_file():
            files.append({"name": f.name, "size": f.stat().st_size})
    return {"series_id": series_id, "files": files}


import subprocess
import os

@app.post("/api/scriptgen/run_pipeline/{series_id}")
async def run_full_pipeline(series_id: str, topic: str = Form(...),
                             era: str = Form(""), characters: int = Form(10),
                             episodes: int = Form(20)):
    """启动全流程 pipeline: topic → outline → bible → enrich → manifest

    后台运行，日志写到 /app/data/scriptgen/{series_id}/pipeline.log
    """
    _validate_path_params(series_id)
    series_dir = SCRIPTGEN_DIR / series_id
    series_dir.mkdir(parents=True, exist_ok=True)

    # 检查是否已有进程在跑
    pid_file = series_dir / "pipeline.pid"
    if pid_file.exists():
        try:
            old_pid = int(pid_file.read_text().strip())
            if Path(f"/proc/{old_pid}").exists():
                raise HTTPException(409, f"Pipeline already running (PID {old_pid})")
        except (ValueError, FileNotFoundError):
            pass

    # 启动后台进程
    scriptgen_dir = APP_DIR / "scriptgen"
    log_path = series_dir / "pipeline.log"
    cmd = [
        "python", str(scriptgen_dir / "gen_full_pipeline.py"),
        topic,
        "--output-dir", str(series_dir),
        "--characters", str(characters),
        "--episodes", str(episodes),
    ]
    if era:
        cmd.extend(["--era", era])

    log_path.write_text(f"=== Pipeline started ===\nTopic: {topic}\nCmd: {' '.join(cmd)}\n\n", encoding="utf-8")

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    with open(log_path, "a", encoding="utf-8") as logf:
        proc = subprocess.Popen(
            cmd, stdout=logf, stderr=subprocess.STDOUT,
            env=env, start_new_session=True,
        )
    pid_file.write_text(str(proc.pid))

    return {"ok": True, "pid": proc.pid, "log": f"/api/scriptgen/pipeline_log/{series_id}"}


@app.get("/api/scriptgen/pipeline_log/{series_id}")
def get_pipeline_log(series_id: str, lines: int = 100):
    """读取 pipeline 日志尾部 N 行"""
    _validate_path_params(series_id)
    log_path = SCRIPTGEN_DIR / series_id / "pipeline.log"
    if not log_path.exists():
        return {"running": False, "lines": [], "total": 0}

    all_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()

    # 检查进程是否还活着
    pid_file = SCRIPTGEN_DIR / series_id / "pipeline.pid"
    running = False
    pid = None
    if pid_file.exists():
        try:
            pid = int(pid_file.read_text().strip())
            running = Path(f"/proc/{pid}").exists()
        except (ValueError, FileNotFoundError):
            pass

    # 确定当前 stage
    stage = "unknown"
    for line in reversed(all_lines):
        if "[PIPELINE] Stage:" in line:
            stage = line.split("Stage:")[1].strip()
            break
        if "Pipeline DONE" in line:
            stage = "done"
            break

    return {
        "running": running,
        "pid": pid,
        "stage": stage,
        "lines": all_lines[-lines:],
        "total": len(all_lines),
    }


@app.post("/api/scriptgen/pipeline_stop/{series_id}")
def stop_pipeline(series_id: str):
    """停止正在运行的 pipeline"""
    _validate_path_params(series_id)
    pid_file = SCRIPTGEN_DIR / series_id / "pipeline.pid"
    if not pid_file.exists():
        raise HTTPException(404, "No pipeline running")
    try:
        pid = int(pid_file.read_text().strip())
        os.kill(pid, 15)  # SIGTERM
        # Also kill child python processes
        time.sleep(1)
        if Path(f"/proc/{pid}").exists():
            os.kill(pid, 9)
        pid_file.unlink(missing_ok=True)
        return {"ok": True, "pid": pid}
    except (ValueError, ProcessLookupError) as e:
        pid_file.unlink(missing_ok=True)
        return {"ok": False, "error": str(e)}


# ── Static / HTML ────────────────────────────────────────────────────────────

_STATIC_DIR = Path(__file__).parent / "static"
_HTML_PATH = _STATIC_DIR / "index.html"
app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")


@app.get("/", response_class=HTMLResponse)
def web_ui():
    return _HTML_PATH.read_text(encoding="utf-8")
