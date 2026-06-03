"""
MiroFish Dashboard Routes — 独立模块，避免 app.py 过长
在 app.py 中 import 并注册
"""
import json
import re
import subprocess
import sys
import threading
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import FileResponse

router = APIRouter(prefix="/api/mirofish", tags=["mirofish"])

APP_DIR = Path(__file__).parent.parent
LOGS_DIR = APP_DIR / "data" / "logs"
MIROFISH_DIR = APP_DIR / "data" / "mirofish"
MIROFISH_UPLOADS = MIROFISH_DIR / "uploads"
MIROFISH_HISTORY = MIROFISH_DIR / "history.jsonl"

_mf_process: subprocess.Popen | None = None
_mf_lock = threading.Lock()


def _log_event(event: dict):
    """追加 MiroFish 运行历史"""
    MIROFISH_DIR.mkdir(parents=True, exist_ok=True)
    event["ts"] = datetime.now().isoformat()
    with open(MIROFISH_HISTORY, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


# ── 上传 ───────────────────────────────────────────────────

@router.post("/upload")
async def upload_bundle(manifest: UploadFile, simulation: UploadFile = None):
    """上传 manifest（必填）+ 对话 JSON（可选）"""
    MIROFISH_UPLOADS.mkdir(parents=True, exist_ok=True)

    sim_info = {}
    sim_filename = ""

    # 1. 保存对话 JSON（可选）
    if simulation:
        sim_content = await simulation.read()
        try:
            sim_data = json.loads(sim_content)
        except Exception:
            raise HTTPException(400, "Invalid simulation JSON")

        sim_filename = simulation.filename
        sim_dest = MIROFISH_UPLOADS / sim_filename
        sim_dest.write_bytes(sim_content)

        sim_id = sim_data.get("simulation_id", "unknown")
        agents = sim_data.get("agent_names", {})
        n_posts = sum(
            len(sim_data.get(p, {}).get("posts", []))
            for p in ("twitter", "reddit")
        )
        sim_info = {"filename": sim_filename, "simulation_id": sim_id, "agents": len(agents), "posts": n_posts}

    # 2. 保存 manifest
    manifest_content = await manifest.read()
    try:
        manifest_data = json.loads(manifest_content)
    except Exception:
        raise HTTPException(400, "Invalid manifest JSON")

    if sim_filename:
        manifest_data["simulation_json"] = str(Path("/app/data/mirofish/uploads") / sim_filename)

    series = manifest_data.get("series", "untitled")
    n_eps = len(manifest_data.get("episodes", []))

    safe_name = re.sub(r'[^\w]', '_', series)[:30]
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    manifest_filename = f"manifest_{safe_name}_{ts}.json"
    manifest_dest = MIROFISH_UPLOADS / manifest_filename
    manifest_dest.write_text(json.dumps(manifest_data, ensure_ascii=False, indent=2), encoding="utf-8")

    _log_event({
        "event": "upload_bundle",
        "simulation_file": sim_filename or "(none)",
        "manifest_file": manifest_filename,
        "series": series,
        "episodes": n_eps,
    })

    return {
        "status": "uploaded",
        "simulation": sim_info or "(none - manifest only)",
        "manifest": {"filename": manifest_filename, "series": series, "episodes": n_eps, "path": str(manifest_dest)},
    }


# ── 列表查询 ──────────────────────────────────────────────

@router.get("/simulations")
def list_simulations():
    """列出已上传的对话 JSON"""
    sims = []
    for d in [MIROFISH_UPLOADS, APP_DIR.parent / "resources" / "mirofish"]:
        if not d or not d.exists():
            continue
        for f in sorted(d.glob("sim_*.json")):
            try:
                raw = f.read_text(encoding="utf-8")
                data = json.loads(raw)
                sims.append({
                    "path": str(f),
                    "filename": f.name,
                    "simulation_id": data.get("simulation_id", ""),
                    "agents": len(data.get("agent_names", {})),
                    "size_kb": f.stat().st_size // 1024,
                })
            except Exception:
                pass
    return {"simulations": sims}


@router.get("/manifests")
def list_manifests():
    """列出所有剧本 manifest"""
    manifests = []
    for d in [MIROFISH_UPLOADS, APP_DIR.parent / "resources" / "mirofish"]:
        if not d or not d.exists():
            continue
        for f in sorted(d.glob("manifest*.json")):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                manifests.append({
                    "path": str(f),
                    "filename": f.name,
                    "series": data.get("series", ""),
                    "episodes": len(data.get("episodes", [])),
                    "voice": data.get("voice", ""),
                })
            except Exception:
                pass
    return {"manifests": manifests}


@router.get("/voices")
def list_voices():
    """可选 TTS 语音列表"""
    return {"voices": [
        {"value": "zh-CN-YunjianNeural",            "label": "云健 · 纪录片男声 (免费)"},
        {"value": "zh-CN-YunxiNeural",              "label": "云希 · 年轻男声 (免费)"},
        {"value": "zh-CN-XiaoyiNeural",             "label": "晓伊 · 女声 (免费)"},
        {"value": "minimax:audiobook_male_1:neutral:0", "label": "MiniMax 有声书男声 · 沉稳"},
        {"value": "minimax:audiobook_male_1:sad:-2", "label": "MiniMax 有声书男声 · 低沉"},
        {"value": "minimax:narrator_male_1:calm:0",  "label": "MiniMax 旁白男声"},
    ]}


@router.get("/episodes")
def list_episodes():
    """列出所有已生成的集，优先读取 ep_state.json"""
    episodes = []
    if not MIROFISH_DIR.exists():
        return {"episodes": []}
    for ep_dir in sorted(MIROFISH_DIR.iterdir()):
        if not ep_dir.is_dir() or not ep_dir.name.startswith("ep_"):
            continue

        ep_state_file = ep_dir / "ep_state.json"
        video_candidates = sorted(ep_dir.glob("*.mp4"))
        video = video_candidates[0] if video_candidates else None

        if ep_state_file.exists():
            # Rich state from driver
            try:
                state = json.loads(ep_state_file.read_text(encoding="utf-8"))
            except Exception:
                state = {}
            ep = {
                "id": ep_dir.name,
                "status": state.get("status", "unknown"),
                "title": state.get("title", ""),
                "video": state.get("video", video.name if video else None),
                "duration_s": state.get("duration_s"),
                "size_mb": state.get("size_mb"),
                "started_at": state.get("started_at"),
                "finished_at": state.get("finished_at"),
                "error": state.get("error"),
                "has_video": video is not None,
                "video_url": f"/media/mirofish/{ep_dir.name}/{video.name}" if video else None,
                "video_size_mb": round(video.stat().st_size / 1024 / 1024, 1) if video else 0,
            }
        else:
            # Fallback: no ep_state.json, build basic entry from files on disk
            ep = {
                "id": ep_dir.name,
                "status": "done" if video else "partial",
                "title": "",
                "video": video.name if video else None,
                "duration_s": None,
                "size_mb": round(video.stat().st_size / 1024 / 1024, 2) if video else None,
                "started_at": None,
                "finished_at": None,
                "error": None,
                "has_video": video is not None,
                "video_url": f"/media/mirofish/{ep_dir.name}/{video.name}" if video else None,
                "video_size_mb": round(video.stat().st_size / 1024 / 1024, 1) if video else 0,
            }
            # Try episode_meta.json as legacy fallback for title
            meta_file = ep_dir / "episode_meta.json"
            if meta_file.exists():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    ep["title"] = meta.get("title", "")
                except Exception:
                    pass

        episodes.append(ep)
    return {"episodes": episodes}


@router.get("/episodes/{ep_id}/media")
def get_episode_media(ep_id: str):
    """列出某集目录下的所有媒体文件（slides, audio, video, srt 等）"""
    if ".." in ep_id or "/" in ep_id or "\\" in ep_id:
        raise HTTPException(400, "invalid episode id")
    ep_dir = MIROFISH_DIR / ep_id
    if not ep_dir.exists() or not ep_dir.is_dir():
        raise HTTPException(404, f"episode not found: {ep_id}")

    files = []
    for f in sorted(ep_dir.iterdir()):
        if not f.is_file():
            continue
        suffix = f.suffix.lower()
        if suffix in (".png", ".jpg", ".jpeg", ".webp"):
            category = "slide"
        elif suffix in (".mp3", ".wav", ".ogg"):
            category = "audio"
        elif suffix in (".mp4", ".mkv", ".webm"):
            category = "video"
        elif suffix in (".srt", ".ass", ".vtt"):
            category = "subtitle"
        elif suffix == ".json":
            category = "metadata"
        else:
            category = "other"
        files.append({
            "name": f.name,
            "category": category,
            "size_kb": round(f.stat().st_size / 1024, 1),
            "url": f"/media/mirofish/{ep_id}/{f.name}",
        })
    return {"episode_id": ep_id, "files": files}


# ── 运行控制 ──────────────────────────────────────────────

@router.post("/run")
def run_driver(
    manifest: str = None,
    voice: str = None,
    episodes: str = None,
    no_video: bool = False,
):
    """启动 MiroFish driver"""
    global _mf_process
    with _mf_lock:
        if _mf_process and _mf_process.poll() is None:
            return {"status": "already_running", "pid": _mf_process.pid}

        if not manifest or not Path(manifest).exists():
            raise HTTPException(400, f"manifest not found: {manifest}")

        cmd = [sys.executable, "-m", "mirofish.driver", manifest]
        if voice:
            cmd += ["--voice", voice]
        if episodes:
            cmd += ["--episodes", episodes]
        if no_video:
            cmd += ["--no-video"]

        LOGS_DIR.mkdir(parents=True, exist_ok=True)
        log_file = LOGS_DIR / "mirofish.log"
        with open(log_file, "a") as lf:
            lf.write(f"\n{'='*50}\n[{datetime.now().isoformat()}] {' '.join(cmd)}\n{'='*50}\n")

        _mf_process = subprocess.Popen(
            cmd, cwd=str(APP_DIR),
            stdout=open(log_file, "a"), stderr=subprocess.STDOUT,
        )

        _log_event({
            "event": "run_start",
            "manifest": manifest, "voice": voice, "episodes": episodes,
            "pid": _mf_process.pid,
        })
        return {"status": "started", "pid": _mf_process.pid, "manifest": manifest}


@router.post("/stop")
def stop_driver():
    """停止 MiroFish driver"""
    global _mf_process
    with _mf_lock:
        if _mf_process and _mf_process.poll() is None:
            _mf_process.terminate()
            _log_event({"event": "run_stop", "pid": _mf_process.pid})
            return {"status": "terminated"}
        return {"status": "not_running"}


@router.get("/status")
def get_status():
    """运行状态 — 检查本地进程 + 扫描 /proc 找 driver 进程 + 读 run_state.json"""
    with _mf_lock:
        local_running = _mf_process is not None and _mf_process.poll() is None
        local_pid = _mf_process.pid if local_running else None

    # 扫描 /proc 找所有 mirofish.driver 进程（不依赖 ps/pgrep）
    driver_pid = None
    try:
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            try:
                cmdline = (entry / "cmdline").read_bytes().decode("utf-8", errors="replace")
                if "mirofish.driver" in cmdline:
                    driver_pid = int(entry.name)
                    break
            except (PermissionError, FileNotFoundError, OSError):
                continue
    except Exception:
        pass

    running = local_running or driver_pid is not None
    pid = local_pid or driver_pid

    # Read run_state.json for richer status info
    run_state = None
    run_state_file = MIROFISH_DIR / "run_state.json"
    try:
        if run_state_file.exists():
            run_state = json.loads(run_state_file.read_text(encoding="utf-8"))
    except Exception:
        pass

    return {"running": running, "pid": pid, "run_state": run_state}


@router.get("/logs")
def get_logs(lines: int = 100):
    """查看日志"""
    log_file = LOGS_DIR / "mirofish.log"
    if not log_file.exists():
        return {"logs": ""}
    all_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
    return {"logs": "\n".join(all_lines[-lines:])}


@router.get("/history")
def get_history(limit: int = 20):
    """运行历史"""
    if not MIROFISH_HISTORY.exists():
        return {"history": []}
    events = []
    for line in MIROFISH_HISTORY.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except Exception:
            pass
    return {"history": events[-limit:]}


# ── 下载 ──────────────────────────────────────────────────

@router.get("/download/episode/{ep_id}/{filename}")
def download_episode_file(ep_id: str, filename: str):
    """下载生成的视频/图片/音频 (带 Content-Disposition)"""
    # 安全检查
    if ".." in ep_id or ".." in filename or "/" in ep_id or "\\" in ep_id:
        raise HTTPException(400, "invalid path")
    f = MIROFISH_DIR / ep_id / filename
    if not f.exists():
        raise HTTPException(404, f"not found: {ep_id}/{filename}")
    return FileResponse(f, filename=filename,
                        media_type="application/octet-stream")


@router.get("/download/simulation/{filename}")
def download_simulation(filename: str):
    """下载已上传的对话 JSON"""
    if ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(400, "invalid path")
    for d in [MIROFISH_UPLOADS, APP_DIR.parent / "resources" / "mirofish"]:
        f = d / filename
        if f.exists():
            return FileResponse(f, filename=filename,
                                media_type="application/json")
    raise HTTPException(404, f"not found: {filename}")


@router.get("/download/manifest/{filename}")
def download_manifest(filename: str):
    """下载已上传的剧本 manifest"""
    if ".." in filename or "/" in filename or "\\" in filename:
        raise HTTPException(400, "invalid path")
    for d in [MIROFISH_UPLOADS, APP_DIR.parent / "resources" / "mirofish"]:
        f = d / filename
        if f.exists():
            return FileResponse(f, filename=filename,
                                media_type="application/json")
    raise HTTPException(404, f"not found: {filename}")


@router.get("/download/all-episodes")
def download_all_episodes(prefix: str = ""):
    """打包下载所有（或指定前缀的）剧集为 tar.gz

    Query params:
        prefix: 可选，过滤剧集前缀 (e.g. "ep_mf_v2")
    """
    import tarfile, io, tempfile

    if not MIROFISH_DIR.exists():
        raise HTTPException(404, "no episodes")

    ep_dirs = sorted([
        d for d in MIROFISH_DIR.iterdir()
        if d.is_dir() and d.name.startswith("ep_") and (not prefix or d.name.startswith(prefix))
    ])
    if not ep_dirs:
        raise HTTPException(404, f"no episodes matching prefix '{prefix}'")

    # Create tar.gz in temp file
    tmp = tempfile.NamedTemporaryFile(suffix=".tar.gz", delete=False)
    with tarfile.open(tmp.name, "w:gz") as tar:
        for ep_dir in ep_dirs:
            for f in sorted(ep_dir.iterdir()):
                if f.is_file():
                    tar.add(str(f), arcname=f"{ep_dir.name}/{f.name}")

    archive_name = f"episodes_{prefix or 'all'}.tar.gz"
    return FileResponse(
        tmp.name, filename=archive_name,
        media_type="application/gzip",
        background=None,
    )


@router.delete("/episode/{ep_id}")
def delete_episode(ep_id: str):
    """删除一集的所有生成文件"""
    if ".." in ep_id or "/" in ep_id or "\\" in ep_id:
        raise HTTPException(400, "invalid path")
    import shutil
    ep_dir = MIROFISH_DIR / ep_id
    if not ep_dir.exists():
        raise HTTPException(404, f"not found: {ep_id}")
    shutil.rmtree(ep_dir)
    _log_event({"event": "delete_episode", "episode_id": ep_id})
    return {"status": "deleted", "episode_id": ep_id}
