"""
Pipeline State Tracker — 实时进度写入 JSON，供 dashboard 轮询
历史记录追加写入 run_history.jsonl，供 dashboard 展示历史
"""
import json
import time
import uuid
from datetime import datetime
from pathlib import Path
from threading import Lock

_STATE_FILE = Path(__file__).parent.parent / "data" / "logs" / "state.json"
_HISTORY_FILE = Path(__file__).parent.parent / "data" / "logs" / "run_history.jsonl"
_lock = Lock()
_current_run_id: str | None = None


def _read() -> dict:
    if _STATE_FILE.exists():
        try:
            return json.loads(_STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _write(data: dict):
    _STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    _STATE_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _append_history(event: dict):
    """Append an event to run_history.jsonl for persistent history."""
    _HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    event["ts"] = datetime.now().isoformat()
    with open(_HISTORY_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")


def get_state() -> dict:
    with _lock:
        return _read()


def update_pipeline(phase: str, detail: str = "", **extra):
    """Update top-level pipeline state."""
    global _current_run_id
    with _lock:
        s = _read()
        s["pipeline"] = {
            "phase": phase,
            "detail": detail,
            "updated": datetime.now().isoformat(),
            **extra,
        }
        # Generate run_id on first pipeline update
        if _current_run_id is None:
            _current_run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
        s["pipeline"]["run_id"] = _current_run_id
        _write(s)
    # Log to history
    _append_history({
        "type": "pipeline",
        "run_id": _current_run_id,
        "phase": phase,
        "detail": detail,
        **extra,
    })


def update_episode(ep_id: str, phase: str, detail: str = "", **extra):
    """Update current episode progress."""
    with _lock:
        s = _read()
        s["episode"] = {
            "ep_id": ep_id,
            "phase": phase,
            "detail": detail,
            "updated": datetime.now().isoformat(),
            **extra,
        }
        _write(s)
    _append_history({
        "type": "episode",
        "run_id": _current_run_id,
        "ep_id": ep_id,
        "phase": phase,
        "detail": detail,
        **extra,
    })


def update_task(task_id: str, task_type: str, status: str, **extra):
    """
    Track a generation task (image or video).
    task_type: "image" | "video"
    status:    "submitted" | "polling" | "done" | "failed"
    """
    with _lock:
        s = _read()
        tasks = s.setdefault("tasks", {})
        tasks[task_id] = {
            "type": task_type,
            "status": status,
            "updated": datetime.now().isoformat(),
            **extra,
        }
        _write(s)
    # Log terminal states to history
    if status in ("done", "failed"):
        _append_history({
            "type": "task",
            "run_id": _current_run_id,
            "task_id": task_id,
            "task_type": task_type,
            "status": status,
            **extra,
        })


def remove_task(task_id: str):
    with _lock:
        s = _read()
        s.get("tasks", {}).pop(task_id, None)
        _write(s)


def clear():
    """Clear all state (called at pipeline start)."""
    global _current_run_id
    _current_run_id = None
    with _lock:
        _write({})


def get_run_history(limit: int = 20) -> list:
    """Reconstruct pipeline runs from run_history.jsonl.

    Returns a list of run dicts, newest first, each containing:
      run_id, started, finished, phase, detail, provider, model, style,
      episodes: [{ep_id, title, phase, tasks: [{task_id, task_type, status, label}]}]
    """
    if not _HISTORY_FILE.exists():
        return []

    # Group events by run_id
    runs: dict[str, dict] = {}
    with open(_HISTORY_FILE, encoding="utf-8") as f:
        for line in f:
            try:
                ev = json.loads(line)
            except Exception:
                continue
            rid = ev.get("run_id")
            if not rid:
                continue
            run = runs.setdefault(rid, {
                "run_id": rid, "started": None, "finished": None,
                "phase": None, "detail": "", "provider": None,
                "model": None, "style": None, "episodes": {},
            })
            ts = ev.get("ts")

            if ev["type"] == "pipeline":
                if run["started"] is None:
                    run["started"] = ts
                run["phase"] = ev["phase"]
                run["detail"] = ev.get("detail", "")
                for k in ("provider", "model", "style", "count"):
                    if k in ev:
                        run[k] = ev[k]
                if ev["phase"] in ("finished",):
                    run["finished"] = ts

            elif ev["type"] == "episode":
                ep_id = ev["ep_id"]
                ep = run["episodes"].setdefault(ep_id, {
                    "ep_id": ep_id, "title": ev.get("detail", ""),
                    "phase": ev["phase"], "tasks": [],
                })
                ep["phase"] = ev["phase"]
                # Only set title from "started" event (detail = story name).
                # Later events have detail like "act1: 0/3 frames" which is NOT the title.
                if ev["phase"] == "started" and ev.get("detail"):
                    ep["title"] = ev["detail"]

            elif ev["type"] == "task":
                ep_id = ev.get("ep_id", "")
                ep = run["episodes"].setdefault(ep_id, {
                    "ep_id": ep_id, "title": "", "phase": "", "tasks": [],
                })
                ep["tasks"].append({
                    "task_id": ev.get("task_id", ""),
                    "task_type": ev.get("task_type", ""),
                    "status": ev.get("status", ""),
                    "label": ev.get("label", ""),
                    "ts": ts,
                })

    # Convert episodes dict to list, detect stale/failed runs
    now = datetime.now()
    result = []
    for run in runs.values():
        run["episodes"] = list(run["episodes"].values())
        # If run has no finished event and last update > 20min ago, mark as failed
        if not run["finished"] and run["phase"] not in ("finished",):
            last_ts = run.get("started", "")
            # Find the latest timestamp in all events
            for ep in run["episodes"]:
                for t in ep.get("tasks", []):
                    if t.get("ts", "") > last_ts:
                        last_ts = t["ts"]
            if last_ts:
                try:
                    last = datetime.fromisoformat(last_ts)
                    if (now - last).total_seconds() > 20 * 60:
                        run["phase"] = "failed"
                        run["detail"] = "No update for 20+ min (crashed or stopped)"
                except Exception:
                    pass
        result.append(run)
    result.sort(key=lambda r: r["started"] or "", reverse=True)
    return result[:limit]


def check_stale(timeout_minutes: int = None) -> dict:
    if timeout_minutes is None:
        from core.constants import STALE_TIMEOUT_MINUTES
        timeout_minutes = STALE_TIMEOUT_MINUTES
    """Return state with stale detection.

    If the pipeline state hasn't been updated in timeout_minutes,
    mark it as stale so the dashboard can show accurate info.
    """
    with _lock:
        s = _read()
    if not s:
        return s

    now = datetime.now()

    # Check pipeline staleness
    pipeline = s.get("pipeline", {})
    if pipeline and pipeline.get("phase") not in ("finished", "idle", ""):
        updated = pipeline.get("updated", "")
        if updated:
            try:
                last = datetime.fromisoformat(updated)
                if (now - last).total_seconds() > timeout_minutes * 60:
                    s["pipeline"]["phase"] = "stale"
                    s["pipeline"]["detail"] = f"No update for {timeout_minutes}+ min (crashed or redeployed?)"
            except Exception:
                pass

    # Mark stale tasks
    tasks = s.get("tasks", {})
    for tid, task in tasks.items():
        if task.get("status") in ("polling", "submitted"):
            updated = task.get("updated", "")
            if updated:
                try:
                    last = datetime.fromisoformat(updated)
                    if (now - last).total_seconds() > timeout_minutes * 60:
                        task["status"] = "stale"
                except Exception:
                    pass

    return s
