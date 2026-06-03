"""
Tests for EpisodeLogger
"""
import json
import tempfile
from pathlib import Path

import pytest

logger_module = pytest.importorskip(
    "core.logger",
    reason="legacy EpisodeLogger module is not present in the current public package",
)
EpisodeLogger = logger_module.EpisodeLogger


class TestEpisodeLogger:
    def setup_method(self):
        self.tmp = tempfile.mkdtemp()
        self.logger = EpisodeLogger(Path(self.tmp))

    def test_log_creates_file(self):
        self.logger.log("ep_001", "Test Episode", "done")
        log_file = Path(self.tmp) / "episodes.jsonl"
        assert log_file.exists()

    def test_log_content(self):
        record = self.logger.log("ep_001", "Test", "done", today="2026-04-03")
        assert record["episode_id"] == "ep_001"
        assert record["status"] == "done"
        assert record["date"] == "2026-04-03"

    def test_log_extra_fields(self):
        record = self.logger.log("ep_001", "Test", "done", output="/path/to/file.mp4")
        assert record["output"] == "/path/to/file.mp4"

    def test_get_all(self):
        self.logger.log("ep_001", "First", "done")
        self.logger.log("ep_002", "Second", "failed")
        records = self.logger.get_all()
        assert len(records) == 2

    def test_get_all_with_filter(self):
        self.logger.log("ep_001", "First", "done")
        self.logger.log("ep_002", "Second", "failed")
        done = self.logger.get_all(status_filter="done")
        assert len(done) == 1
        assert done[0]["episode_id"] == "ep_001"

    def test_get_all_deduplicates(self):
        self.logger.log("ep_001", "First", "generating")
        self.logger.log("ep_001", "First", "done")
        records = self.logger.get_all()
        assert len(records) == 1
        assert records[0]["status"] == "done"

    def test_daily_summary(self):
        self.logger.log("ep_001", "A", "done", today="2026-04-03")
        self.logger.log("ep_002", "B", "failed", today="2026-04-03")
        summary = self.logger.daily_summary("2026-04-03")
        assert summary["total"] == 2
        assert summary["done"] == 1
        assert summary["failed"] == 1
