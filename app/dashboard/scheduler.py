"""
Cron Scheduler — 后台定时执行 pipeline 任务
任务通过 dashboard 的任务队列执行，保证选故事串行、生成并行。
"""
import json
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

from croniter import croniter

JOBS_FILE = Path(__file__).parent.parent / "data" / "logs" / "cron_jobs.json"

_jobs: list[dict] = []
_lock = threading.Lock()
_running_jobs: set[str] = set()

# Will be set by app.py on startup
_enqueue_fn = None


def set_enqueue(fn):
    """Set the function to enqueue pipeline tasks (provided by app.py)."""
    global _enqueue_fn
    _enqueue_fn = fn


def _load():
    global _jobs
    if JOBS_FILE.exists():
        try:
            _jobs = json.loads(JOBS_FILE.read_text(encoding="utf-8"))
        except Exception:
            _jobs = []
    for job in _jobs:
        job.setdefault("enabled", True)
        job.setdefault("last_run", None)
        job.setdefault("next_run", None)
        job.setdefault("last_status", None)
        job.setdefault("lang", "cn")
        job.setdefault("tts_voice", "")
        job.setdefault("ratio", "16:9")
        _update_next_run(job)


def _save():
    JOBS_FILE.parent.mkdir(parents=True, exist_ok=True)
    JOBS_FILE.write_text(
        json.dumps(_jobs, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def _update_next_run(job: dict):
    if not job.get("enabled"):
        job["next_run"] = None
        return
    try:
        cron = croniter(job["cron"], datetime.now())
        job["next_run"] = cron.get_next(datetime).isoformat()
    except Exception:
        job["next_run"] = None


def list_jobs() -> list[dict]:
    with _lock:
        return [j.copy() for j in _jobs]


def add_job(cron: str, count: int = 1, style: str = "epic",
            dry_run: bool = False, provider: str = None,
            model: str = None, name: str = "",
            video_model: str = None, lang: str = "cn",
            tts_voice: str = "", ratio: str = "16:9") -> dict:
    if not croniter.is_valid(cron):
        raise ValueError(f"Invalid cron expression: {cron}")

    job = {
        "id": uuid.uuid4().hex[:8],
        "name": name or f"{style} x{count}",
        "cron": cron,
        "count": count,
        "style": style,
        "dry_run": dry_run,
        "provider": provider,
        "model": model,
        "video_model": video_model,
        "lang": lang,
        "tts_voice": tts_voice,
        "ratio": ratio,
        "enabled": True,
        "created": datetime.now().isoformat(),
        "last_run": None,
        "next_run": None,
        "last_status": None,
    }
    _update_next_run(job)
    with _lock:
        _jobs.append(job)
        _save()
    return job


def remove_job(job_id: str) -> bool:
    with _lock:
        for i, j in enumerate(_jobs):
            if j["id"] == job_id:
                _jobs.pop(i)
                _save()
                return True
    return False


def toggle_job(job_id: str) -> dict | None:
    with _lock:
        for j in _jobs:
            if j["id"] == job_id:
                j["enabled"] = not j["enabled"]
                _update_next_run(j)
                _save()
                return j.copy()
    return None


def update_last_job_status(status: str):
    """Update the most recently run job's status (called by queue worker / recovery)."""
    with _lock:
        # Find the job with the most recent last_run
        latest = None
        for j in _jobs:
            if j.get("last_run"):
                if latest is None or j["last_run"] > latest["last_run"]:
                    latest = j
        if latest and latest.get("last_status") == "queued":
            latest["last_status"] = status
            _save()


def _execute_job(job: dict):
    """Enqueue pipeline tasks via the shared task queue."""
    if not _enqueue_fn:
        with _lock:
            job["last_status"] = "error: queue not ready"
            _save()
        return

    try:
        _enqueue_fn(
            count=job["count"],
            style=job["style"],
            dry_run=job.get("dry_run", False),
            provider=job.get("provider"),
            model=job.get("model"),
            video_model=job.get("video_model"),
            lang=job.get("lang", "cn"),
            tts_voice=job.get("tts_voice", ""),
            ratio=job.get("ratio", "16:9"),
        )
        with _lock:
            job["last_run"] = datetime.now().isoformat()
            job["last_status"] = "queued"
            _update_next_run(job)
            _save()
    except Exception as e:
        with _lock:
            job["last_status"] = f"error: {str(e)[:80]}"
            _save()
    finally:
        _running_jobs.discard(job["id"])


def _scheduler_loop():
    """Background thread: check every 30s if any job is due."""
    while True:
        now = datetime.now()
        with _lock:
            due_jobs = [
                j for j in _jobs
                if j.get("enabled")
                and j.get("next_run")
                and j["id"] not in _running_jobs
                and datetime.fromisoformat(j["next_run"]) <= now
            ]

        for job in due_jobs:
            _running_jobs.add(job["id"])
            t = threading.Thread(target=_execute_job, args=(job,), daemon=True)
            t.start()

        time.sleep(30)


def start():
    """Load jobs and start the background scheduler."""
    _load()
    t = threading.Thread(target=_scheduler_loop, daemon=True, name="cron-scheduler")
    t.start()
