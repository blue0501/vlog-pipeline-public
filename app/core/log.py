"""
统一日志输出 — 同时写 stdout + 文件
"""
import time
import logging
from datetime import datetime
from contextlib import contextmanager
from pathlib import Path

# 文件日志（持久化到 data/logs/pipeline.log，volume 挂载不会丢）
_file_handler = None


def _get_logger() -> logging.Logger:
    global _file_handler
    logger = logging.getLogger("vlog")
    if not logger.handlers:
        logger.setLevel(logging.DEBUG)

        # stdout
        sh = logging.StreamHandler()
        sh.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", datefmt="%H:%M:%S"))
        logger.addHandler(sh)

        # file (lazy init, data/logs may not exist at import time)
        try:
            log_dir = Path(__file__).parent.parent / "data" / "logs"
            log_dir.mkdir(parents=True, exist_ok=True)
            fh = logging.FileHandler(log_dir / "pipeline.log", encoding="utf-8")
            fh.setFormatter(logging.Formatter(
                "[%(asctime)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
            ))
            logger.addHandler(fh)
            _file_handler = fh
        except Exception:
            pass  # volume not mounted yet, stdout only

    return logger


def log(step: str, msg: str):
    _get_logger().info(f"[{step}] {msg}")


@contextmanager
def log_duration(step: str, action: str):
    """用法: with log_duration("LLM", "generating act 1"): ..."""
    log(step, f"START {action}")
    t0 = time.time()
    try:
        yield
    finally:
        elapsed = time.time() - t0
        log(step, f"DONE  {action} ({elapsed:.1f}s)")
